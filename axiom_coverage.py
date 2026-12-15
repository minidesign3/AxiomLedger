"""
axiom_coverage
==============

Is any bank statement missing? Per bank account (``record["account"]``):

* **Balance chain** — statements of one account follow on from each other: the
  closing balance of one must equal the opening balance of the next (from the
  running balance, or the balances typed in step 2). A jump means transactions
  are missing in between → blocker, with the size of the gap.
* **Months with no transactions** in the financial year → warning (a quiet
  account is possible, a missing statement is likelier).
* **Year-end balance** — the last statement's closing balance vs the balance the
  bank reports at the year end (typed on the Ready page) → blocker if they differ.
* **Files with no account** can't be placed → info asking to set it.

Pure; the export checks and the Inbox coverage grid call :func:`coverage_report`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from axiom_account_detect import account_key
from axiom_amounts import to_cents
from axiom_dates import parse_any_date

_STATEMENT_BUCKETS = ("csv", "other", "pdf")
_CENT = 0.005
_YEAR_END_SLACK_DAYS = 31  # a statement ending within a month of the FY end counts as reaching it


@dataclass
class Statement:
    name: str
    first: date
    last: date
    opening: float | None
    closing: float | None
    months: set[tuple[int, int]]


@dataclass
class AccountCoverage:
    account: str
    statements: list[Statement] = field(default_factory=list)

    @property
    def months(self) -> set[tuple[int, int]]:
        return set().union(*(s.months for s in self.statements)) if self.statements else set()


@dataclass
class CoverageReport:
    accounts: list[AccountCoverage]
    unplaced: list[str]
    findings: list[dict]
    fy_months: list[tuple[int, int]]
    year_end: list[dict] = field(default_factory=list)  # one row per account (see year_end_rows)

    def year_end_table(self) -> pd.DataFrame:
        return pd.DataFrame(self.year_end, columns=["Account", "Last statement ends", "Closing (imported)",
                                                    "Closing (bank says)", "Result"])

    def grid(self) -> pd.DataFrame:
        """Accounts × financial-year months: ✅ transactions, ⬜ none."""
        cols = [date(y, m, 1).strftime("%b %y") for y, m in self.fy_months]
        rows = [["✅" if ym in acc.months else "⬜" for ym in self.fy_months] for acc in self.accounts]
        return pd.DataFrame(rows, columns=cols, index=[a.account for a in self.accounts])


def _balances(proof: dict | None) -> tuple[float | None, float | None]:
    proof = proof or {}
    typed = proof.get("statement_balances") or {}
    opening = typed.get("opening", proof.get("opening"))
    closing = typed.get("closing", proof.get("closing"))
    return opening, closing


def _statement(rec: dict, jurisdiction: str) -> Statement | None:
    df = rec.get("df")
    if not isinstance(df, pd.DataFrame) or df.empty:
        return None
    dates = [d for d in (parse_any_date(v, jurisdiction)[0] for v in df["Date"]) if d is not None]
    if not dates:
        return None
    opening, closing = _balances(rec.get("proof"))
    return Statement(str(rec.get("name", "")), min(dates), max(dates), opening, closing,
                     {(d.year, d.month) for d in dates})


def fy_month_list(fy: tuple[date, date] | None) -> list[tuple[int, int]]:
    if not fy:
        return []
    (y, m), end = (fy[0].year, fy[0].month), (fy[1].year, fy[1].month)
    out = []
    while (y, m) <= end:
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _chain_findings(acc: AccountCoverage) -> list[dict]:
    out = []
    ordered = sorted(acc.statements, key=lambda s: (s.first, s.last))
    for a, b in zip(ordered, ordered[1:], strict=False):
        if b.first < a.last or a.closing is None or b.opening is None:
            continue  # overlapping (handled by the overlap check) or balances unknown
        jump = to_cents(b.opening - a.closing)
        if abs(jump) >= _CENT:
            out.append({"level": "blocker", "name": f"Missing statement? {acc.account}", "count": 1,
                        "detail": f"'{a.name}' closes at {a.closing:,.2f} on {a.last} but '{b.name}' opens at "
                                  f"{b.opening:,.2f} on {b.first} — {jump:,.2f} of transactions in between "
                                  "aren't imported."})
    return out


def _gap_findings(acc: AccountCoverage, fy_months: list[tuple[int, int]]) -> list[dict]:
    missing = [ym for ym in fy_months if ym not in acc.months]
    if not missing or not acc.statements:
        return []
    names = ", ".join(date(y, m, 1).strftime("%b %Y") for y, m in missing)
    return [{"level": "warning", "name": f"Months with no transactions: {acc.account}", "count": len(missing),
             "detail": f"No transactions in {names} — upload the statement(s) unless the account was quiet."}]


def _closing_at_year_end(acc: AccountCoverage, fy: tuple[date, date] | None) -> tuple[date | None, float | None]:
    """Closing balance of the account's last statement, if that statement reaches the year end."""
    if not acc.statements:
        return None, None
    last = max(acc.statements, key=lambda s: s.last)
    if fy and (fy[1] - last.last).days > _YEAR_END_SLACK_DAYS:
        return last.last, None  # statements stop too early to know the year-end balance
    return last.last, last.closing


def year_end_rows(
    accounts: list[AccountCoverage], fy: tuple[date, date] | None, typed: dict[str, float] | None
) -> tuple[list[dict], list[dict]]:
    """(table rows, findings): imported year-end closing vs the balance the bank reports."""
    typed = {account_key(k) or k: float(v) for k, v in (typed or {}).items() if v is not None}
    rows, findings = [], []
    for acc in accounts:
        ends, ours = _closing_at_year_end(acc, fy)
        bank = typed.get(account_key(acc.account) or acc.account)
        if bank is None:
            result = "Type the bank's year-end balance to check"
        elif ours is None:
            result = "Can't compare — no running balance at the year end"
            findings.append({"level": "warning", "name": f"Year-end balance: {acc.account}", "count": 1,
                             "detail": f"The bank says {bank:,.2f} at the year end, but the imported statements "
                                       f"end {ends} without a closing balance — type the statement balances."})
        elif abs(to_cents(ours - bank)) >= _CENT:
            result = f"❌ Differs by {to_cents(ours - bank):,.2f}"
            findings.append({"level": "blocker", "name": f"Year-end balance: {acc.account}", "count": 1,
                             "detail": f"Imported statements close at {ours:,.2f}, the bank says {bank:,.2f} "
                                       f"(difference {to_cents(ours - bank):,.2f}) — a statement or rows are missing."})
        else:
            result = "✅ Matches the bank"
        rows.append({"Account": acc.account, "Last statement ends": ends, "Closing (imported)": ours,
                     "Closing (bank says)": bank, "Result": result})
    return rows, findings


def coverage_report(
    records: list[dict],
    fy: tuple[date, date] | None = None,
    jurisdiction: str = "NZ",
    year_end: dict[str, float] | None = None,
) -> CoverageReport:
    by_account: dict[str, AccountCoverage] = {}
    unplaced: list[str] = []
    for rec in records:
        if rec.get("bucket") not in _STATEMENT_BUCKETS:
            continue
        stmt = _statement(rec, jurisdiction)
        if stmt is None:
            continue
        label = str(rec.get("account") or "").strip()
        if not label:
            if rec.get("bucket") != "pdf":  # PM statements have no bank account
                unplaced.append(stmt.name)
            continue
        acc = by_account.setdefault(account_key(label) or label, AccountCoverage(label))
        acc.statements.append(stmt)
    accounts = sorted(by_account.values(), key=lambda a: a.account)
    fy_months = fy_month_list(fy)
    findings: list[dict] = []
    for acc in accounts:
        findings += _chain_findings(acc) + _gap_findings(acc, fy_months)
    ye_rows, ye_findings = year_end_rows(accounts, fy, year_end)
    findings += ye_findings
    if unplaced:
        findings.append({"level": "info", "name": "Files with no bank account", "count": len(unplaced),
                         "detail": "Set the account on " + ", ".join(unplaced)
                                   + " to include them in the missing-statement check."})
    return CoverageReport(accounts, unplaced, findings, fy_months, ye_rows)
