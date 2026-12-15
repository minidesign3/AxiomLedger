"""Verification engine (Phase 2): proofs, running balance, statement balances, drift, export."""

from __future__ import annotations

import json

import pandas as pd
import pytest

import axiom_dataframe
import axiom_verify_run as run
from axiom_core import STANDARD_COLUMNS, UNASSIGNED_PROPERTY
from axiom_export_checks import _proof_checks
from axiom_verify import (
    ACCEPTED,
    CHANGED,
    MISMATCH,
    NEEDS_INPUT,
    UNCHECKED,
    VERIFIED,
    accept_proof,
    apply_statement_balances,
    build_proof,
    drift,
    effective_status,
)


@pytest.fixture(autouse=True)
def _stub_property_detection(monkeypatch):
    monkeypatch.setattr(axiom_dataframe, "detect_property_from_text", lambda text: UNASSIGNED_PROPERTY)


def _df(rows):
    return pd.DataFrame(rows, columns=["Date", "Amount", "Description"])


GOOD = [["2025-01-01", -10.0, "a"], ["2025-01-02", 50.0, "b"], ["2025-01-03", -5.0, "c"]]
GOOD_BAL = [90.0, 140.0, 135.0]


# --------------------------------------------------------------------------- #
# Running balance
# --------------------------------------------------------------------------- #
def test_running_balance_oldest_first_verifies():
    proof = build_proof(_df(GOOD), source="Bank CSV", balances=GOOD_BAL)
    assert proof["status"] == VERIFIED
    assert (proof["opening"], proof["closing"]) == (100.0, 135.0)
    assert proof["headline"].startswith("✅ Verified (running balance) · 3 rows")
    json.dumps(proof)  # stored as JSON


def test_running_balance_newest_first_verifies():
    proof = build_proof(_df(GOOD[::-1]), source="Bank CSV", balances=GOOD_BAL[::-1])
    assert proof["status"] == VERIFIED
    assert "newest first" in proof["checks"][0]["label"]


@pytest.mark.parametrize("newest_first", [False, True])
def test_misread_amount_is_pinpointed(newest_first):
    rows = [["2025-01-01", -10.0, "a"], ["2025-01-02", 5.0, "b"], ["2025-01-03", -5.0, "c"]]
    bal = GOOD_BAL
    if newest_first:
        rows, bal = rows[::-1], bal[::-1]
    proof = build_proof(_df(rows), source="Bank CSV", balances=bal)
    assert proof["status"] == MISMATCH
    detail = proof["checks"][0]["detail"]
    assert "2025-01-02 (row 2): imported 5.00, running balance moved 50.00 (difference -45.00)" in detail


def test_rows_out_of_order_within_a_day_still_verify():
    rows = [["2025-01-01", -10, "a"], ["2025-01-02", 10, "b"], ["2025-01-02", 20, "c"], ["2025-01-03", -5, "d"]]
    proof = build_proof(_df(rows), source="Bank CSV", balances=[90, 120, 110, 115])
    assert proof["status"] == VERIFIED
    assert "out of order within a day" in proof["checks"][0]["detail"]


def test_wrong_amount_inside_a_shuffled_day_fails_only_that_day():
    rows = [["2025-01-01", -10, "a"], ["2025-01-02", 10, "b"], ["2025-01-02", 21, "c"], ["2025-01-03", -5, "d"]]
    proof = build_proof(_df(rows), source="Bank CSV", balances=[90, 120, 110, 115])
    detail = proof["checks"][0]["detail"]
    assert proof["status"] == MISMATCH
    assert detail.startswith("1 day(s)") and "2025-01-02 (2 rows): imported 31.00" in detail


def test_balance_only_on_some_rows_covers_the_gap():
    rows = [["2025-01-01", -10, "a"], ["2025-01-01", -5, "b"], ["2025-01-02", 50, "c"]]
    assert build_proof(_df(rows), source="Bank CSV", balances=[None, 85, 135])["status"] == VERIFIED
    bad = [["2025-01-01", -10, "a"], ["2025-01-01", -5, "b"], ["2025-01-02", 51, "c"]]
    assert build_proof(_df(bad), source="Bank CSV", balances=[None, 85, 135])["status"] == MISMATCH


# --------------------------------------------------------------------------- #
# Other sources of truth
# --------------------------------------------------------------------------- #
def test_no_totals_needs_statement_balances():
    proof = build_proof(_df(GOOD), source="Bank CSV")
    assert proof["status"] == NEEDS_INPUT and proof["headline"].startswith("🟡")
    assert apply_statement_balances(proof, 100, 135)["status"] == VERIFIED
    wrong = apply_statement_balances(proof, 100, 136)
    assert wrong["status"] == MISMATCH and "closing balance 136.00" in wrong["headline"]
    assert len([c for c in wrong["checks"] if c["label"].startswith("Statement balances")]) == 1


def test_typed_opening_must_match_the_files_running_balance():
    proof = build_proof(_df(GOOD), source="Bank CSV", balances=GOOD_BAL)
    proof = apply_statement_balances(proof, 90, 125)  # 90 + 35 = 125, but the file opens at 100
    assert proof["status"] == MISMATCH
    assert any("rows before this file's first row may be missing" in c["detail"] for c in proof["checks"])


def test_pdf_statement_totals():
    info = {"layout": "expense_report", "checks": 2, "failed": [("Report Total", 40.0, 35.0)],
            "all": [("Property Total", 35.0, 35.0), ("Report Total", 40.0, 35.0)]}
    proof = build_proof(_df(GOOD), source="PM Expense Report", pdf_info=info)
    assert proof["status"] == MISMATCH
    assert [c["ok"] for c in proof["checks"]] == [True, False]
    info["all"] = [("Property Total", 35.0, 35.0)]
    assert build_proof(_df(GOOD), source="PM", pdf_info=info)["status"] == VERIFIED


def test_generic_pdf_tables_without_balance_need_input():
    proof = build_proof(_df(GOOD), source="PDF", pdf_info={"layout": "generic_tables", "checks": 0, "failed": []})
    assert proof["status"] == NEEDS_INPUT


def test_unreadable_amount_fails_even_when_balances_tie():
    issues = [{"raw": "1,2O", "description": "x", "date": ""}]
    proof = build_proof(_df(GOOD), source="Bank CSV", balances=GOOD_BAL, amount_issues=issues)
    assert proof["status"] == MISMATCH and "'1,2O'" in proof["headline"]


# --------------------------------------------------------------------------- #
# Drift / accept / effective status
# --------------------------------------------------------------------------- #
def test_editing_amounts_after_verification_is_caught():
    df = _df(GOOD)
    proof = build_proof(df, source="Bank CSV", balances=GOOD_BAL)
    assert effective_status(proof, df) == VERIFIED
    edited = df.copy()
    edited.loc[1, "Amount"] = 55.0
    assert effective_status(proof, edited) == CHANGED
    assert "was 3 rows netting 35.00, now 3 rows netting 40.00" in drift(proof, edited)
    accept_proof(proof, edited, "Bank corrected this deposit")
    assert effective_status(proof, edited) == ACCEPTED
    assert effective_status(None, edited) == UNCHECKED


# --------------------------------------------------------------------------- #
# App wrapper: re-check against the original file
# --------------------------------------------------------------------------- #
CSV = b"Date,Amount,Description,Balance\n2025-01-01,-10.00,a,90.00\n2025-01-02,50.00,b,140.00\n2025-01-03,-5.00,c,135.00\n"


def _saved(rows):
    return pd.DataFrame([[d, a, desc, UNASSIGNED_PROPERTY, "Uncategorized"] for d, a, desc in rows],
                        columns=STANDARD_COLUMNS)


def test_rebuild_proof_from_original_csv_verifies():
    rec = {"bucket": "csv", "name": "asb.csv", "df": _saved(GOOD)}
    proof = run.rebuild_proof(rec, CSV)
    assert proof["status"] == VERIFIED
    assert proof["checks"][-1]["label"] == "Saved rows match the original file" and proof["checks"][-1]["ok"]


def test_rebuild_proof_flags_saved_rows_that_differ_and_keeps_user_inputs():
    saved = _saved(GOOD[:2])  # a row was deleted after import
    old = build_proof(_df(GOOD), source="Bank CSV")
    old["statement_balances"] = {"opening": 100.0, "closing": 135.0}
    rec = {"bucket": "csv", "name": "asb.csv", "df": saved, "proof": old}
    proof = run.rebuild_proof(rec, CSV)
    assert proof["status"] == MISMATCH
    assert "1 row(s) in the original are not in the saved rows (2025-01-03 -5.00)" in proof["headline"]
    assert proof["rows"] == 2 and proof["net"] == 40.0  # figures describe what is saved
    assert any(c["label"].startswith("Statement balances") for c in proof["checks"])


def test_proof_for_parsed_reads_normaliser_attrs():
    raw = pd.read_csv(__import__("io").BytesIO(CSV))
    norm = axiom_dataframe.normalize_financial_dataframe(raw)
    assert norm.attrs["balances"] == GOOD_BAL
    assert run.proof_for_parsed("csv", raw, norm)["status"] == VERIFIED
    assert run.proof_for_parsed("screenshots", raw, norm) is None


def test_reverify_record_and_user_actions_persist(monkeypatch):
    saved_records = []
    monkeypatch.setattr("axiom_db._save_file_record_to_sqlite", lambda e, y, rec, **k: saved_records.append(rec))
    monkeypatch.setattr("axiom_vault.get_vault_file_bytes", lambda rec: CSV.replace(b",Balance", b"")
                        .replace(b",90.00", b"").replace(b",140.00", b"").replace(b",135.00", b""))
    rec = {"bucket": "csv", "name": "asb.csv", "df": _saved(GOOD)}
    ok, msg = run.reverify_record(rec, "E", "2026")
    assert ok and msg.startswith("🟡") and rec["note"] == msg
    run.set_statement_balances(rec, 100, 135, "E", "2026")
    assert rec["proof"]["status"] == VERIFIED and rec["note"].startswith("✅")
    with pytest.raises(ValueError):
        run.accept_record(rec, "  ", "E", "2026")
    assert len(saved_records) == 2


# --------------------------------------------------------------------------- #
# Export blockers
# --------------------------------------------------------------------------- #
def test_export_proof_checks():
    df = _df(GOOD)
    verified = {"name": "ok.csv", "bucket": "csv", "df": df, "proof": build_proof(df, source="B", balances=GOOD_BAL)}
    needs = {"name": "needs.csv", "bucket": "csv", "df": df, "proof": build_proof(df, source="B")}
    legacy = {"name": "old.csv", "bucket": "csv", "df": df, "note": ""}
    legacy_bad = {"name": "old.pdf", "bucket": "pdf", "df": df, "note": "⚠️ totals don't match"}
    shot = {"name": "s.png", "bucket": "screenshots", "df": df}
    checks = _proof_checks([verified, needs, legacy, legacy_bad, shot])
    by_name = {c.name: c for c in checks}
    assert by_name["Figures check: needs.csv"].level == "blocker"
    assert by_name["File warning: old.pdf"].level == "blocker"
    assert by_name["Files not checked yet"].level == "warning" and "old.csv" in by_name["Files not checked yet"].detail
    assert not any("ok.csv" in c.name for c in checks)


# --------------------------------------------------------------------------- #
# UI helpers (pure parts)
# --------------------------------------------------------------------------- #
def test_checks_table_and_board_counts():
    from axiom_ui_verify import checks_table
    from axiom_ui_verify_summary import verify_counts

    df = _df(GOOD)
    proof = apply_statement_balances(build_proof(df, source="B"), 100, 136)
    table = checks_table(proof)
    assert table.loc[0, ["Result", "Source says", "Imported", "Difference"]].tolist() == ["❌", "136.00", "135.00", "-1.00"]
    counts = verify_counts([
        {"bucket": "csv", "df": df, "proof": proof},
        {"bucket": "csv", "df": df},
        {"bucket": "csv", "df": _df([])},
        {"bucket": "screenshots", "df": df},
    ])
    assert counts == {"mismatch": 1, "unchecked": 1}


# --------------------------------------------------------------------------- #
# Overlap override + repair of rows from the old reader
# --------------------------------------------------------------------------- #
def _stmt(name, rows, proof=None):
    rec = {"name": name, "bucket": "csv", "df": _saved(rows)}
    if proof is not None:
        rec["proof"] = proof
    return rec


def test_overlap_can_be_marked_different_until_it_grows(monkeypatch):
    from axiom_dedupe import open_overlaps

    monkeypatch.setattr("axiom_db._save_file_record_to_sqlite", lambda *a, **k: None)
    shared = [["2025-04-01", -120.0, "AA Insurance"]]
    a = _stmt("acct-a.csv", shared)
    b = _stmt("acct-b.csv", shared)
    still, cleared = open_overlaps([a, b])
    assert len(still) == 1 and not cleared
    with pytest.raises(ValueError):
        run.acknowledge_overlap(b, "acct-a.csv", 1, " ", "E", "2026")
    run.acknowledge_overlap(b, "acct-a.csv", 1, "Two separate accounts", "E", "2026")
    still, cleared = open_overlaps([a, b])
    assert not still and cleared[0][1]["reason"] == "Two separate accounts"
    checks = {c.name: c for c in __import__("axiom_export_checks")._file_checks([a, b], True, _export_rows(a, b))}
    assert "Statements overlap" not in checks and checks["Overlap checked by you"].level == "info"
    more = [*shared, ["2025-04-02", -5.0, "Fee"]]  # the pair now shares more rows -> flagged again
    a2, b2 = _stmt("acct-a.csv", more), _stmt("acct-b.csv", more, b["proof"])
    assert len(open_overlaps([a2, b2])[0]) == 1


def _export_rows(*recs):
    from axiom_ledger_sync import ledger_with_sources

    ledger = pd.concat([r["df"] for r in recs], ignore_index=True)
    rows, _ = ledger_with_sources(ledger, list(recs))
    return rows


def test_carry_coding_keeps_codes_on_identical_rows_only():
    saved = _saved([["2025-01-01", -10.0, "a"], ["2025-01-02", 12.5, "b"]])
    saved.loc[0, ["Property", "Account Code"]] = ["12 Main St", "Repairs"]
    saved.loc[1, ["Property", "Account Code"]] = ["12 Main St", "Rent"]
    fresh = _saved([["2025-01-01", -10.0, "a"], ["2025-01-02", 0.0, "b"]])  # row 2 was misread before
    out, kept = run.carry_coding(saved, fresh)
    assert kept == 1
    assert out.loc[0, "Account Code"] == "Repairs" and out.loc[1, "Account Code"] == "Uncategorized"


def test_replace_with_fresh_read_repairs_rows_from_the_old_reader(monkeypatch):
    calls = []
    monkeypatch.setattr("axiom_db._save_file_record_to_sqlite", lambda *a, **k: None)
    monkeypatch.setattr("axiom_vault.get_vault_file_bytes", lambda rec: CSV)
    monkeypatch.setattr("axiom_categorization.apply_rule_categorization", lambda df, **k: df)
    monkeypatch.setattr("axiom_ingestion.sync_entity_ledger_from_files", lambda e, y: calls.append((e, y)))
    wrong = _saved([["2025-01-01", -10.0, "a"], ["2025-01-02", 5.0, "b"], ["2025-01-03", -5.0, "c"]])
    rec = {"bucket": "csv", "name": "asb.csv", "df": wrong}
    assert run.rebuild_proof(rec, CSV)["status"] == MISMATCH
    ok, msg = run.replace_with_fresh_read(rec, "E", "2026")
    assert ok and "coding kept on 2" in msg
    assert rec["df"]["Amount"].tolist() == [-10.0, 50.0, -5.0]
    assert rec["proof"]["status"] == VERIFIED and calls == [("E", "2026")]
