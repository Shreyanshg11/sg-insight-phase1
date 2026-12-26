"""Regression tests: undo/redo/restore never destroy history; restart, archive and legacy-DB safety."""
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from app.core import persistence
from app.core.session_store import ActionLogEntry, SessionStore, frame_fingerprint


def entry(name="a"):
    return ActionLogEntry(step="s", action=name, column=None, reason="r", confidence=0.9)


class HistoryBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sg_hist_"))
        self._saved = (persistence.DATA_DIR, persistence.DB_PATH, persistence.VERSIONS_DIR)
        persistence.DATA_DIR = self.tmp
        persistence.DB_PATH = self.tmp / "sessions.db"
        persistence.VERSIONS_DIR = self.tmp / "versions"
        self.store = SessionStore()

    def tearDown(self):
        persistence.DATA_DIR, persistence.DB_PATH, persistence.VERSIONS_DIR = self._saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build(self, n=4):
        s = self.store.create("d.csv", pd.DataFrame({"a": [0]}))
        for i in range(1, n):
            s.push_version(pd.DataFrame({"a": [i]}), entry(f"a{i}"))
        return s

    def restart(self, did):
        return SessionStore().get(did)


class TestUndoRedoRestore(HistoryBase):
    def test_undo_button_path_works_and_is_redoable(self):
        s = self.build(3)
        self.assertTrue(s.undo())
        self.assertEqual(s.current["a"].tolist(), [1])
        self.assertTrue(s.redo())
        self.assertEqual((s.version_number, s.current["a"].tolist()), (3, [2]))
        self.assertFalse(s.redo())

    def test_restore_original_keeps_later_versions_recoverable(self):
        s = self.build(4)
        self.assertTrue(s.restore_to(1))
        self.assertEqual(s.version_number, 1)
        for expected in (1, 2, 3):                         # V2, V3, V4 come back in order
            self.assertTrue(s.redo())
            self.assertEqual(s.current["a"].tolist(), [expected])
        self.assertEqual(s.version_number, 4)
        self.assertEqual([e.action for e in s.log], ["a1", "a2", "a3"])

    def test_restore_survives_backend_restart(self):
        s = self.build(4)
        did = s.dataset_id
        s.restore_to(1)
        again = self.restart(did)
        self.assertEqual(again.version_number, 1)
        self.assertEqual(len(again.redo_stack), 3)
        again.redo(); again.redo(); again.redo()
        self.assertEqual(self.restart(did).current["a"].tolist(), [3])

    def test_new_action_after_restore_archives_old_branch_and_it_can_be_recovered(self):
        s = self.build(3)                                   # V1..V3
        s.restore_to(1)
        s.push_version(pd.DataFrame({"a": [99]}), entry("new"))   # branches away
        self.assertEqual(s.redo_stack, [])
        self.assertEqual(len(s.archived_branches), 1)
        files = list((persistence.VERSIONS_DIR / s.dataset_id).glob("redo-*.pkl"))
        self.assertEqual(len(files), 2)                     # nothing deleted
        s = self.restart(s.dataset_id)                      # archive persisted
        with self.assertRaises(ValueError):                 # not at the branch point (V1 differs? we are V2)
            s.recover_branch(s.archived_branches[0]["id"])
        s.restore_to(1)
        self.assertTrue(s.recover_branch(s.archived_branches[-1]["id"]) if s.archived_branches else False)
        s.redo(); s.redo()
        self.assertEqual(s.current["a"].tolist(), [2])

    def test_same_version_number_has_different_fingerprint_after_branching(self):
        s = self.build(3)
        before = s.current_fingerprint()
        s.undo()
        s.push_version(pd.DataFrame({"a": [42]}), entry("other"))
        self.assertEqual(s.version_number, 3)
        self.assertNotEqual(s.current_fingerprint(), before)

    def test_fingerprint_is_content_based(self):
        original = pd.DataFrame({"a": [1, 2]})
        self.assertEqual(frame_fingerprint(original.copy(deep=True)), frame_fingerprint(original))
        self.assertNotEqual(frame_fingerprint(pd.DataFrame({"a": [1, 2]})), frame_fingerprint(pd.DataFrame({"a": [1, 3]})))

    def test_multiple_cleanings_undo_restore_restart_consistency(self):
        s = self.build(5)
        s.undo(); s.undo()
        s = self.restart(s.dataset_id)
        self.assertEqual(s.version_number, 3)
        s.restore_to(2)
        s = self.restart(s.dataset_id)
        self.assertEqual((s.version_number, len(s.log), len(s.redo_stack)), (2, 1, 3))
        self.assertEqual(persistence.audit_sessions(), [])

    def test_database_version_count_matches_files_and_log(self):
        s = self.build(4)
        s.undo()
        with sqlite3.connect(persistence.DB_PATH) as c:
            count = c.execute("SELECT version_count FROM sessions").fetchone()[0]
            logs = c.execute("SELECT COUNT(*) FROM log_entries").fetchone()[0]
        self.assertEqual((count, logs), (3, 2))
        self.assertEqual(persistence.audit_sessions(), [])

    def test_failed_persist_rolls_back_without_losing_snapshots(self):
        s = self.build(3)
        original = persistence.save_session
        persistence.save_session = lambda *a, **k: (_ for _ in ()).throw(OSError("disk"))
        try:
            with self.assertRaises(OSError):
                s.restore_to(1)
        finally:
            persistence.save_session = original
        self.assertEqual((s.version_number, s.redo_stack), (3, []))
        self.assertEqual(s.current["a"].tolist(), [2])


class TestLegacyAndAudit(HistoryBase):
    def test_legacy_database_is_migrated_with_backup_and_old_sessions_still_load(self):
        s = self.build(2)
        did = s.dataset_id
        con = sqlite3.connect(persistence.DB_PATH)
        con.execute("ALTER TABLE sessions DROP COLUMN history_extra")      # simulate pre-fix schema
        con.commit(); con.close()
        reopened = SessionStore().get(did)
        self.assertEqual(reopened.version_number, 2)
        self.assertEqual(reopened.redo_stack, [])
        self.assertTrue((self.tmp / "sessions.db.pre-history-extra.bak").is_file())

    def test_log_mismatch_is_repaired_in_memory_not_by_deleting(self):
        s = self.build(3)
        with sqlite3.connect(persistence.DB_PATH) as c:
            c.execute("DELETE FROM log_entries WHERE version_index = 1")
        loaded = self.restart(s.dataset_id)
        self.assertEqual(len(loaded.log), 2)
        self.assertEqual(loaded.log[1].step, "unknown")

    def test_orphan_version_files_are_reported_never_deleted(self):
        s = self.build(2)
        extra = persistence.VERSIONS_DIR / s.dataset_id / "v9.pkl"
        shutil.copyfile(persistence.VERSIONS_DIR / s.dataset_id / "v1.pkl", extra)
        issues = persistence.audit_sessions()
        self.assertEqual([i["issue"] for i in issues if i.get("version") == 9], ["orphan_version_file"])
        s.undo()
        self.assertTrue(extra.exists())

    def test_list_sessions_is_owner_scoped_metadata_only(self):
        a = self.store.create("same.csv", pd.DataFrame({"a": [1]}))
        b = self.store.create("same.csv", pd.DataFrame({"a": [1]}))
        rows = persistence.list_sessions(a.owner_id)
        self.assertEqual({r["dataset_id"] for r in rows}, {a.dataset_id, b.dataset_id})
        self.assertEqual(persistence.list_sessions("someone-else"), [])


class TestBackupIncludesRecoverableHistory(HistoryBase):
    def test_backup_and_restore_carry_redo_and_archived_snapshots(self):
        from app.core.backup import create_backup, restore_backup
        s = self.build(3)
        s.restore_to(1)
        s.push_version(pd.DataFrame({"a": [7]}), entry("branch"))      # archives V2,V3 as a branch
        s.undo()                                                       # and one redo entry
        archive = create_backup(self.tmp.parent / (self.tmp.name + "_snap.zip"))
        restored = restore_backup(archive, self.tmp.parent / (self.tmp.name + "_restored"))
        try:
            persistence.DATA_DIR, persistence.DB_PATH, persistence.VERSIONS_DIR = restored, restored / "sessions.db", restored / "versions"
            data = persistence.load_session_data(s.dataset_id)
            self.assertEqual(len(data["redo"]), 1)
            self.assertEqual(len(data["archived"]), 1)
            self.assertEqual(persistence.audit_sessions(), [])
        finally:
            archive.unlink(missing_ok=True)
            shutil.rmtree(restored, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
