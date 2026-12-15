"""Phase 4: missing statements per bank account + export checks for edited figures."""

from __future__ import annotations

from datetime import date

import pandas as pd

from axiom_core import STANDARD_COLUMNS, UNASSIGNED_PROPERTY
from axiom_coverage import coverage_report, fy_month_list
from axiom_export_checks import ExportConfig, _changed_checks, _coverage_checks

FY = (date(2025, 4, 1), date(2026, 3, 31))
ASB = "ASB 12-3011-0123456-50"


def _rec(name, dates, account=ASB, opening=None, closing=None, typed=None, bucket="csv"):
    df = pd.DataFrame([[d, -1.0, "x", UNASSIGNED_PROPERTY, ""] for d in dates], columns=STANDARD_COLUMNS)
    proof = {"opening": opening, "closing": closing, "statement_balances": typed}
    return {"name": name, "bucket": bucket, "df": df, "account": account, "proof": proof}


def _months(start_month: int, end_month: int, year: int) -> list[str]:
    return [f"{year}-{m:02d}-15" for m in range(start_month, end_month + 1)]


def test_fy_months_cover_april_to_march():
    months = fy_month_list(FY)
    assert months[0] == (2025, 4) and months[-1] == (2026, 3) and len(months) == 12


def test_full_year_with_continuous_balances_is_clean():
    a = _rec("apr-sep.csv", _months(4, 9, 2025), opening=1000.0, closing=900.0)
    b = _rec("oct-mar.csv", _months(10, 12, 2025) + _months(1, 3, 2026), opening=900.0, closing=800.0)
    report = coverage_report([a, b], FY)
    assert report.findings == []
    assert list(report.grid().loc[ASB]) == ["✅"] * 12


def test_balance_jump_between_statements_is_a_blocker():
    a = _rec("apr-sep.csv", _months(4, 9, 2025), opening=1000.0, closing=900.0)
    b = _rec("nov-mar.csv", _months(11, 12, 2025) + _months(1, 3, 2026), typed={"opening": 650.0, "closing": 500.0})
    report = coverage_report([a, b], FY)
    blocker = next(f for f in report.findings if f["level"] == "blocker")
    assert "closes at 900.00" in blocker["detail"] and "opens at 650.00" in blocker["detail"]
    assert "-250.00 of transactions in between" in blocker["detail"]
    gap = next(f for f in report.findings if f["level"] == "warning")
    assert "Oct 2025" in gap["detail"] and gap["count"] == 1


def test_accounts_are_kept_apart_and_unknown_accounts_reported():
    a = _rec("asb.csv", _months(4, 9, 2025), opening=1000.0, closing=900.0)
    b = _rec("anz.csv", _months(10, 12, 2025), account="ANZ 01-0123-0456789-00", opening=5.0, closing=1.0)
    c = _rec("mystery.csv", ["2025-05-01"], account="")
    pm = _rec("pm.pdf", ["2025-05-01"], account="", bucket="pdf")
    report = coverage_report([a, b, c, pm], FY)
    assert not [f for f in report.findings if f["level"] == "blocker"]  # different accounts: no chain
    assert report.unplaced == ["mystery.csv"]
    assert [a.account for a in report.accounts] == ["ANZ 01-0123-0456789-00", ASB]


def test_export_checks_include_coverage_and_changed_rows():
    a = _rec("apr-sep.csv", _months(4, 9, 2025), opening=1000.0, closing=900.0)
    b = _rec("nov-mar.csv", _months(11, 12, 2025), opening=650.0, closing=600.0)
    names = {c.name: c.level for c in _coverage_checks([a, b], ExportConfig(fy=FY))}
    assert names[f"Missing statement? {ASB}"] == "blocker"
    changed = pd.DataFrame([{"File": "a.csv", "Row": "u1", "Amount (imported)": 50.0, "Amount (now)": 55.0},
                            {"File": "a.csv", "Row": "u2", "Amount (imported)": 1.0, "Amount (now)": 1.0}])
    check = _changed_checks(changed)[0]
    assert check.level == "warning" and "2 row(s)" in check.detail and "1 amount change(s), net $5.00" in check.detail
    assert _changed_checks(None) == [] and _changed_checks(changed.iloc[0:0]) == []
