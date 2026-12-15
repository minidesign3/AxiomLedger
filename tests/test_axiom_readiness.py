"""Phase 5: one verdict + to-do list, year-end balances, Figures Check / Bank Accounts pack sheets."""

from __future__ import annotations

import io
from datetime import date

import pandas as pd
from openpyxl import load_workbook

from axiom_accountant_pack import build_pack_bytes
from axiom_core import STANDARD_COLUMNS, UNASSIGNED_PROPERTY
from axiom_coverage import coverage_report
from axiom_export_checks import Check, build_export
from axiom_readiness import assess, classify, files_table, property_totals
from axiom_verify import build_proof

FY = (date(2025, 4, 1), date(2026, 3, 31))
ASB = "ASB 12-3011-0123456-50"


def _df(rows):
    return pd.DataFrame(rows, columns=STANDARD_COLUMNS)


def _stmt(name, rows, balances, account=ASB):
    df = _df(rows)
    return {"id": name, "name": name, "bucket": "csv", "df": df, "account": account,
            "proof": build_proof(df, source="Bank CSV", balances=balances)}


def test_verdict_groups_checks_into_areas_with_where_to_fix():
    checks = [Check("blocker", "Uncoded rows", 3, "3 rows"), Check("warning", "Months with no transactions: X", 2, "Oct"),
              Check("info", "Left out of export", 1, "x"), Check("blocker", "Figures check: a.csv", 1, "bad")]
    r = assess(checks, rows=10)
    assert not r.ready and r.headline.startswith("❌ Not ready yet — 2 thing(s)")
    assert [t.area for t in r.todos] == ["Files", "Coding", "Bank statements"]  # blockers first, by area
    assert r.todos[0].where == "Inbox → click the file"
    areas = {a: icon for a, icon, _ in r.areas}
    assert (areas["Files"], areas["Coding"], areas["Bank statements"], areas["Dates"]) == ("❌", "❌", "🟡", "✅")
    ok = assess([Check("warning", "Transfers don't net to zero", 1, "x")], rows=5)
    assert ok.ready and ok.headline.startswith("✅ Ready for the accountant — 5 transactions")


def test_unknown_check_names_still_land_somewhere():
    assert classify("Something new")[0] == "Ledger"
    assert classify("Year-end balance: ASB")[0] == "Bank statements"


def test_year_end_balance_must_match_the_bank():
    rows = [["2025-04-10", -10.0, "Power", UNASSIGNED_PROPERTY, "Power"], ["2026-03-20", 50.0, "Rent", "A", "Rent"]]
    rec = _stmt("asb.csv", rows, [90.0, 140.0])
    clean = coverage_report([rec], FY, year_end={"12-3011-0123456-50": 140.0})
    assert clean.year_end[0]["Result"] == "✅ Matches the bank"
    assert not [f for f in clean.findings if f["name"].startswith("Year-end")]
    bad = coverage_report([rec], FY, year_end={ASB: 150.0})
    blocker = next(f for f in bad.findings if f["name"].startswith("Year-end balance"))
    assert blocker["level"] == "blocker" and "difference -10.00" in blocker["detail"]
    untyped = coverage_report([rec], FY)
    assert untyped.year_end[0]["Result"].startswith("Type the bank's year-end balance")


def test_statements_ending_early_cant_give_a_year_end_balance():
    rec = _stmt("asb.csv", [["2025-04-10", -10.0, "Power", "A", "Power"], ["2025-06-20", 5.0, "x", "A", "x"]],
                [90.0, 95.0])
    report = coverage_report([rec], FY, year_end={ASB: 95.0})
    assert report.year_end[0]["Closing (imported)"] is None
    assert any(f["level"] == "warning" and f["name"].startswith("Year-end") for f in report.findings)


def test_files_table_and_property_totals():
    rec = _stmt("asb.csv", [["2025-04-10", -10.0, "Power", "A", "Power"]], None)
    shot = {"name": "s.png", "bucket": "screenshots", "df": _df([["2025-04-10", 0.0, "r", "A", "x"]])}
    table = files_table([rec, shot])
    assert table["Status"].tolist() == ["🟡 Needs statement balance", "📷 Screenshot (not checked)"]
    assert table.loc[0, "Account"] == ASB and table.loc[0, "Net"] == -10.0
    rows = pd.DataFrame({"Property": ["A", "A", "B", "A"], "Amount": [100.0, -40.0, 5.0, -1000.0],
                         "Type": ["P&L", "P&L", "P&L", "Not P&L"]})
    totals = property_totals(rows).set_index("Property")
    assert totals.loc["A", ["Income", "Expenses", "Net", "Rows"]].tolist() == [100.0, -40.0, 60.0, 2]


def test_pack_has_figures_check_and_bank_accounts_sheets():
    rows = [["2025-04-10", -10.0, "Power", "A", "Power"], ["2026-03-20", 50.0, "Rent", "A", "Rent"]]
    rec = _stmt("asb.csv", rows, [90.0, 140.0])
    result = build_export(pd.concat([rec["df"]]), [rec], fy=FY, codes=["Power", "Rent"], properties=["A"],
                          year_end={ASB: 140.0})
    result.files = files_table([rec])
    wb = load_workbook(io.BytesIO(build_pack_bytes(result, "E", "2026", "Apr 2025 – Mar 2026")))
    assert {"Figures Check", "Bank Accounts"} <= set(wb.sheetnames)
    summary = {r[0]: r[1] for r in wb["Summary"].iter_rows(min_row=1, max_row=8, values_only=True) if r[0]}
    assert "✅ Verified: 1" in summary["Figures checked"]
    bank = [r for r in wb["Bank Accounts"].iter_rows(values_only=True) if r[0] == ASB]
    assert bank[0][4] == "✅ Matches the bank"
