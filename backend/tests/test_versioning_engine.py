import pandas as pd
from app.engines.versioning_engine import compare_versions


class TestCompareVersions:
    def test_detects_added_and_removed_columns(self):
        df_a = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
        df_b = pd.DataFrame({"a": [1, 2], "c": [5, 6]})
        result = compare_versions(df_a, df_b)
        assert result["columns_added"] == ["c"]
        assert result["columns_removed"] == ["b"]

    def test_identical_dataframes_show_no_changes(self):
        df = pd.DataFrame({"a": [1, 2, 3]})
        result = compare_versions(df, df.copy())
        assert result["columns_added"] == []
        assert result["columns_removed"] == []

    def test_row_counts_reported(self):
        df_a = pd.DataFrame({"a": [1, 2, 3, 4, 5]})
        df_b = pd.DataFrame({"a": [1, 2, 3]})
        result = compare_versions(df_a, df_b)
        assert result["rows_a"] == 5
        assert result["rows_b"] == 3

    def test_value_changes_detected_in_common_column(self):
        df_a = pd.DataFrame({"a": [1, 2, 3]})
        df_b = pd.DataFrame({"a": [1, 99, 3]})
        result = compare_versions(df_a, df_b)
        changed = next(c for c in result["column_changes"] if c["column"] == "a")
        assert changed["cells_changed"] == 1


class TestKeyedComparison:
    """Row removal / de-duplication must not make the comparison pair different records."""

    def _orders(self):
        return pd.DataFrame({"Order_ID": [101, 102, 103, 104, 105],
                             "Sales": [5000, 7000, 7000, 9000, 15000]})

    def test_deleted_row_does_not_shift_alignment(self):
        a = self._orders()
        b = a[a["Order_ID"] != 102].reset_index(drop=True)          # positions of 103..105 shift up by one
        result = compare_versions(a, b)
        assert result["alignment"] == "key:Order_ID"
        assert result["column_changes"] == []                       # positional comparison would report 3 false changes
        assert result["rows_only_in_a"] == 1 and result["rows_only_in_b"] == 0
        assert result["compared_rows"] == 4

    def test_real_change_is_attributed_to_the_right_record(self):
        a = self._orders()
        b = a[a["Order_ID"] != 101].reset_index(drop=True)
        b.loc[b["Order_ID"] == 104, "Sales"] = 1
        change = compare_versions(a, b)["column_changes"][0]
        assert change["column"] == "Sales" and change["cells_changed"] == 1
        sample = change["samples"][0]
        assert (sample["key"], sample["before"], sample["after"]) == (104, 9000, 1)
        assert sample["row"] == 3                                   # row position in the OLD version

    def test_no_key_same_length_uses_position(self):
        a = pd.DataFrame({"x": [1.5, 2.5, 3.5]})
        b = pd.DataFrame({"x": [1.5, 9.5, 3.5]})
        result = compare_versions(a, b)
        assert result["alignment"] == "positional"
        assert result["column_changes"][0]["cells_changed"] == 1

    def test_no_key_different_length_never_guesses_cells(self):
        a = pd.DataFrame({"x": [1.5, 1.5, 2.5, 3.5]})                # duplicate row, no unique key
        b = pd.DataFrame({"x": [1.5, 2.5, 3.5]})
        result = compare_versions(a, b)
        assert result["alignment"] == "none"
        assert result["column_changes"] == []
        assert (result["rows_only_in_a"], result["rows_only_in_b"]) == (1, 0)

    def test_duplicate_ids_are_not_used_as_a_key(self):
        a = pd.DataFrame({"Order_ID": [1, 1, 2], "v": [1.5, 2.5, 3.5]})
        b = pd.DataFrame({"Order_ID": [1, 1, 2], "v": [1.5, 2.5, 4.5]})
        assert compare_versions(a, b)["alignment"] == "positional"

    def test_missing_key_values_are_not_used_as_a_key(self):
        a = pd.DataFrame({"Order_ID": [1.0, None, 3.0], "v": [1, 2, 3]})
        assert compare_versions(a, a.copy())["key_column"] is None

    def test_int_to_float_dtype_change_is_not_a_row_change(self):
        a = pd.DataFrame({"x": [1, 1, 2, 3], "y": ["a", "a", "b", "c"]})
        b = pd.DataFrame({"x": [1.0, 2.0, 3.0], "y": ["a", "b", "c"]})
        result = compare_versions(a, b)
        assert (result["rows_only_in_a"], result["rows_only_in_b"]) == (1, 0)
