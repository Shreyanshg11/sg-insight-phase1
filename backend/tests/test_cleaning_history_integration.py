"""Integration (engine level): several cleaning operations, undo/redo/restore, restarts, comparison and exports."""
import io
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from app.core import persistence
from app.core.export_safety import neutralize_formulas
from app.core.session_store import ActionLogEntry, SessionStore
from app.engines.cleaning_engine import apply_action
from app.engines.versioning_engine import compare_versions


class TestPipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sg_int_"))
        self._saved = (persistence.DATA_DIR, persistence.DB_PATH, persistence.VERSIONS_DIR)
        persistence.DATA_DIR, persistence.DB_PATH, persistence.VERSIONS_DIR = self.tmp, self.tmp / "sessions.db", self.tmp / "versions"
        self.store = SessionStore()
        self.df = pd.DataFrame({"Order_ID": [101, 102, 102, 103, 104, 105],
                                "Sales": [5000.0, 7000.0, 7000.0, np.nan, 9000.0, 15000.0]})

    def tearDown(self):
        persistence.DATA_DIR, persistence.DB_PATH, persistence.VERSIONS_DIR = self._saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _apply(self, session, step, action, column=None, params=None):
        new_df, preview = apply_action(session.current, step, action, column, params or {})
        session.push_version(new_df, ActionLogEntry(step=step, action=action, column=column, reason="t", confidence=1.0))
        return preview

    def test_dedupe_then_impute_compare_undo_restore_restart_export(self):
        s = self.store.create("orders.csv", self.df)
        self._apply(s, "duplicate_manager", "drop_duplicates")
        self.assertEqual(len(s.current), 5)
        self._apply(s, "missing_value_center", "impute_median", "Sales")
        self.assertEqual(s.current["Sales"].isna().sum(), 0)
        self.assertEqual(s.current.loc[s.current["Order_ID"] == 103, "Sales"].iloc[0], 8000.0)

        # comparison after row removal attributes the change to Order_ID 103, not to a shifted position
        # (V1 has duplicate Order_IDs, so it is not a usable key there and the comparison is conservative)
        self.assertNotEqual(compare_versions(s.versions[0], s.current)["alignment"], "key:Order_ID")
        v1_vs_v2 = compare_versions(s.versions[1], s.versions[2])
        self.assertEqual(v1_vs_v2["alignment"], "key:Order_ID")
        sample = v1_vs_v2["column_changes"][0]["samples"][0]
        self.assertEqual((sample["key"], sample["after"]), (103, 8000.0))

        # undo, restore to original, restart: nothing lost, redo walks forward
        self.assertTrue(s.undo())
        self.assertTrue(s.restore_to(1))
        s2 = SessionStore().get(s.dataset_id)
        self.assertEqual((s2.version_number, len(s2.current)), (1, 6))
        self.assertTrue(s2.redo() and s2.redo())
        self.assertEqual(len(s2.current), 5)
        self.assertEqual(s2.current["Sales"].isna().sum(), 0)
        self.assertEqual(persistence.audit_sessions(), [])

        # CSV and XLSX exports of any version round-trip
        for n in (1, 2, 3):
            frame = neutralize_formulas(s2.versions[n - 1])
            csv = pd.read_csv(io.StringIO(frame.to_csv(index=False)))
            self.assertEqual(len(csv), len(s2.versions[n - 1]))
            buf = io.BytesIO(); frame.to_excel(buf, index=False, engine="openpyxl")
            back = pd.read_excel(io.BytesIO(buf.getvalue()))
            self.assertEqual(back["Order_ID"].tolist(), s2.versions[n - 1]["Order_ID"].tolist())

    def test_pinned_charts_persist_across_restart_and_switching(self):
        a = self.store.create("same.csv", self.df)
        b = self.store.create("same.csv", self.df)                     # same filename, separate session
        a.add_pinned_chart({"id": "c1", "chart_type": "histogram", "columns": ["Sales"], "title": "t", "pinned_at_version": 1})
        fresh = SessionStore()
        self.assertEqual(fresh.get(a.dataset_id).pinned_charts[0]["id"], "c1")
        self.assertEqual(fresh.get(b.dataset_id).pinned_charts, [])
        a2 = fresh.get(a.dataset_id)
        a2.remove_pinned_chart("c1")
        self.assertEqual(SessionStore().get(a.dataset_id).pinned_charts, [])


if __name__ == "__main__":
    unittest.main()
