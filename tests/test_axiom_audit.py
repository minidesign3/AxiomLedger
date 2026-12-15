"""Phase 4: permanent row ids, original values and the change log."""

from __future__ import annotations

import threading

import pandas as pd
import pytest

import axiom_db
from axiom_audit import align_rows, diff_rows, row_tuple
from axiom_audit_store import change_log, changed_from_original
from axiom_core import STANDARD_COLUMNS, UNASSIGNED_PROPERTY


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setattr(axiom_db, "DATA_DIR", data_dir)
    monkeypatch.setattr(axiom_db, "SQLITE_DB_PATH", data_dir / "axiom_ledger.db")
    monkeypatch.setattr(axiom_db, "VAULT_ROOT_DIR", data_dir / "vault")
    monkeypatch.setattr(axiom_db, "_SCHEMA_READY", threading.Event())
    monkeypatch.setattr(axiom_db, "_CONN_CACHE", {})
    monkeypatch.setattr("axiom_audit.current_actor", lambda: "tester")
    monkeypatch.setattr("axiom_audit_store.current_actor", lambda: "tester")
    return axiom_db


def _df(rows):
    return pd.DataFrame(
        [[d, a, s, p or UNASSIGNED_PROPERTY, c or "Uncategorized"] for d, a, s, p, c in rows], columns=STANDARD_COLUMNS
    )


ROWS = [
    ["2025-01-01", -10.0, "Power", "", ""],
    ["2025-01-02", 50.0, "Rent", "", ""],
    ["2025-01-03", -5.0, "Fee", "", ""],
]


def _save(db, df, name="a.csv"):
    db._save_file_record_to_sqlite("E", "2026", {"id": "f1", "name": name, "bucket": "csv", "df": df})


def _uids(db):
    with db._get_sqlite_conn() as conn:
        return [r["row_uid"] for r in conn.execute(
            "SELECT row_uid FROM file_transactions WHERE file_id='f1' ORDER BY row_index").fetchall()]


# --------------------------------------------------------------------------- #
# Pure alignment
# --------------------------------------------------------------------------- #
def _t(rows):
    return [row_tuple(*r) for r in rows]


def test_align_handles_edit_insert_delete_and_moves():
    old = _t(ROWS)
    edited = _t([ROWS[0], ["2025-01-02", 55.0, "Rent", "", ""], ROWS[2]])
    assert sorted(align_rows(old, edited)) == [(0, 0), (1, 1), (2, 2)]
    inserted = _t([ROWS[0], ["2025-01-01", -1.0, "New", "", ""], ROWS[1], ROWS[2]])
    assert (None, 1) in align_rows(old, inserted)
    deleted = _t([ROWS[0], ROWS[2]])
    assert (1, None) in align_rows(old, deleted)
    resorted = _t([ROWS[2], ROWS[1], ROWS[0]])
    assert sorted(align_rows(old, resorted)) == [(0, 2), (1, 1), (2, 0)]


def test_first_save_is_one_import_event_and_sets_originals():
    identity, events = diff_rows([], _t(ROWS))
    assert len(events) == 1 and events[0]["action"] == "import" and events[0]["new"] == "3 rows, net 35.00"
    assert identity[1]["orig"] == ("2025-01-02", 50.0, "Rent") and len({i["uid"] for i in identity}) == 3


# --------------------------------------------------------------------------- #
# Through the real save path (temporary database)
# --------------------------------------------------------------------------- #
def test_edits_keep_row_ids_and_are_logged(temp_db):
    _save(temp_db, _df(ROWS))
    first = _uids(temp_db)
    _save(temp_db, _df(ROWS))  # unchanged save: nothing logged
    assert len(change_log("E", "2026")) == 1

    edited = _df([ROWS[0], ["2025-01-02", 55.0, "Rent", "12 Main St", "Rent Income"], ROWS[2]])
    _save(temp_db, edited)
    assert _uids(temp_db) == first
    log = change_log("E", "2026", "f1")
    amount = log[log["Field"] == "Amount"].iloc[0]
    assert (amount["Change"], amount["Old"], amount["New"], amount["Who"]) == ("Edited", "50.00", "55.00", "tester")
    assert set(log["Field"]) >= {"Amount", "Property", "Account Code"}

    changed = changed_from_original(["f1"])
    assert changed[["Amount (imported)", "Amount (now)"]].values.tolist() == [[50.0, 55.0]]


def test_code_only_changes_are_not_changes_from_the_original(temp_db):
    _save(temp_db, _df(ROWS))
    _save(temp_db, _df([[*ROWS[0][:3], "", "Electricity"], ROWS[1], ROWS[2]]))
    assert changed_from_original(["f1"]).empty
    assert change_log("E", "2026").iloc[0]["Field"] == "Account Code"


def test_delete_and_add_rows_and_delete_file(temp_db):
    _save(temp_db, _df(ROWS))
    uids = _uids(temp_db)
    _save(temp_db, _df([ROWS[0], ROWS[2], ["2025-01-04", -2.0, "Bank fee", "", ""]]))
    assert _uids(temp_db)[:2] == [uids[0], uids[2]]
    actions = list(change_log("E", "2026")["Change"])
    assert "Row deleted" in actions and "Row added" in actions
    temp_db._delete_file_record_from_sqlite("f1", delete_vault_file=False)
    top = change_log("E", "2026").iloc[0]
    assert (top["Change"], top["Old"]) == ("File deleted", "3 rows, net -17.00")


def test_rows_saved_before_ids_existed_get_ids_without_log_noise(temp_db):
    temp_db._ensure_sqlite_schema()
    with temp_db._get_sqlite_conn() as conn:  # a legacy row: no id, no originals, 'nan' text
        conn.execute("INSERT INTO file_transactions (file_id, row_index, tx_date, amount, description, property, "
                     "account_code) VALUES ('f1', 0, '2025-01-01', -10.0, 'nan', 'Unassigned', 'Uncategorized')")
    _save(temp_db, _df([["2025-01-01", -10.0, None, "", ""]]))
    assert change_log("E", "2026").empty
    assert _uids(temp_db)[0] != "" and changed_from_original(["f1"]).empty


def test_money_round_trips_exactly(temp_db):
    amounts = [0.1, 0.2, 1234.56, -0.01, 99999999.99, 2.68]
    _save(temp_db, _df([["2025-01-01", a, f"r{i}", "", ""] for i, a in enumerate(amounts)]))
    with temp_db._get_sqlite_conn() as conn:
        stored = [r["amount"] for r in conn.execute(
            "SELECT amount FROM file_transactions WHERE file_id='f1' ORDER BY row_index").fetchall()]
    assert stored == amounts
