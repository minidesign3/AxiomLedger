"""
axiom_readiness
===============

"Is everything correct?" — turns the export checks into one verdict and a short,
plain to-do list, grouped into areas the user recognises:

    Files · Bank statements · Double counting · Coding · Dates · Rent check ·
    Transfers · Changes after import

Each area gets ✅ (nothing to do), 🟡 (worth a look) or ❌ (must fix before the
accountant gets it). Every to-do says where in the app to fix it.

Pure apart from the year-end balance helpers at the bottom (memory store).
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from axiom_verify import STATUS_LABELS, effective_status

INBOX, LEDGER, COVERAGE, FILE = (
    "Inbox → click the file",
    "Review & Ledger → Master ledger",
    "Ready page → Bank accounts tab",
    "Inbox → click the file",
)
# (check-name prefix, area, where to fix it, plain title for the to-do)
_AREAS: tuple[tuple[str, str, str, str], ...] = (
    ("Figures check:", "Files", FILE, "A file's figures don't add up or need the statement balance"),
    ("File warning:", "Files", FILE, "A file has a warning"),
    ("Files not checked yet", "Files", "Inbox → 🔁 Check file(s) now", "Some files haven't been checked yet"),
    ("Accepted without full check:", "Files", FILE, "Figures accepted without a full check"),
    ("Missing statement?", "Bank statements", COVERAGE, "A bank statement looks missing"),
    ("Months with no transactions", "Bank statements", COVERAGE, "Months with no bank transactions"),
    ("Year-end balance:", "Bank statements", COVERAGE, "Year-end bank balance doesn't match"),
    ("Files with no bank account", "Bank statements", FILE, "Set the bank account on some files"),
    ("Statements overlap", "Double counting", INBOX, "Two statements repeat the same transactions"),
    ("Same file imported twice", "Double counting", INBOX, "The same file is imported twice"),
    ("Rent counted twice", "Double counting", INBOX, "Rent is counted twice"),
    ("Overlap checked by you", "Double counting", INBOX, "Overlaps you marked as different"),
    ("Uncoded rows", "Coding", LEDGER, "Give every row an Account Code"),
    ("No property", "Coding", LEDGER, "Give every row a Property"),
    ("Codes not on the accountant's list", "Coding", LEDGER, "Some codes aren't on the accountant's list"),
    ("Split-property rows", "Coding", LEDGER, "Some rows need splitting between properties"),
    ("Mixed signs:", "Coding", LEDGER, "A code has both money in and money out"),
    ("Dates:", "Dates", LEDGER, "Fix dates"),
    ("Rent check:", "Rent check", "Ready page → Rent check tab", "Property manager payouts don't match the bank"),
    ("Payouts with no statement", "Rent check", INBOX, "Upload the missing property-manager statement"),
    ("Unmatched manager-like deposits", "Rent check", "Ready page → Rent check tab",
     "Some deposits look like rent but match no manager"),
    ("Transfers don't net to zero", "Transfers", LEDGER, "Transfers don't net to zero"),
    ("Own-account transfers", "Transfers", LEDGER, "Transfers between your own accounts are coded as income/expense"),
    ("Figures changed after import", "Changes after import", "Inbox → file → 🕓 Change history",
     "Some figures were changed after import"),
    ("Ledger out of sync", "Ledger", LEDGER, "The ledger is out of sync with the files"),
    ("Rows not linked to a file", "Ledger", LEDGER, "Some ledger rows aren't linked to a file"),
)
AREA_ORDER = ("Files", "Bank statements", "Double counting", "Coding", "Dates", "Rent check", "Transfers",
              "Changes after import", "Ledger")


@dataclass
class Todo:
    level: str  # 'blocker' | 'warning'
    area: str
    title: str
    detail: str
    where: str
    count: int


@dataclass
class Readiness:
    todos: list[Todo]
    areas: list[tuple[str, str, str]]  # (area, '✅'/'🟡'/'❌', one-line summary)
    rows: int

    @property
    def blockers(self) -> list[Todo]:
        return [t for t in self.todos if t.level == "blocker"]

    @property
    def ready(self) -> bool:
        return not self.blockers

    @property
    def headline(self) -> str:
        if self.ready:
            extra = f" ({len(self.todos)} thing(s) worth a look)" if self.todos else ""
            return f"✅ Ready for the accountant — {self.rows:,} transactions, every check passes{extra}."
        return f"❌ Not ready yet — {len(self.blockers)} thing(s) to fix first."


def classify(name: str) -> tuple[str, str, str]:
    """(area, where to fix, plain title) for an export check name."""
    for prefix, area, where, title in _AREAS:
        if name.startswith(prefix):
            return area, where, title
    return "Ledger", LEDGER, name


def assess(checks: list, rows: int) -> Readiness:
    """Verdict + to-do list from the export checks (``axiom_export_checks.Check`` items)."""
    todos = []
    for c in checks:
        if c.level not in ("blocker", "warning"):
            continue
        area, where, title = classify(c.name)
        todos.append(Todo(c.level, area, title, c.detail, where, c.count))
    todos.sort(key=lambda t: (t.level != "blocker", AREA_ORDER.index(t.area) if t.area in AREA_ORDER else 99))
    areas = []
    for area in AREA_ORDER:
        mine = [t for t in todos if t.area == area]
        if any(t.level == "blocker" for t in mine):
            areas.append((area, "❌", f"{sum(t.level == 'blocker' for t in mine)} to fix"))
        elif mine:
            areas.append((area, "🟡", f"{len(mine)} worth a look"))
        else:
            areas.append((area, "✅", "All good"))
    return Readiness(todos, areas, rows)


def files_table(records: list[dict]) -> pd.DataFrame:
    """Every imported file with its figures-check status (Ready page + 'Figures Check' pack sheet)."""
    out = []
    for rec in records:
        df = rec.get("df")
        frame = df if isinstance(df, pd.DataFrame) else pd.DataFrame(columns=["Date", "Amount"])
        proof = rec.get("proof") if isinstance(rec.get("proof"), dict) else None
        status = effective_status(proof, frame) if rec.get("bucket") != "screenshots" else "screenshot"
        detail = ""
        if proof:
            detail = (proof.get("accepted") or {}).get("reason") or proof.get("headline", "")
        out.append({
            "File": rec.get("name", ""),
            "Type": {"csv": "Bank CSV", "pdf": "PDF", "screenshots": "Screenshot", "other": "Spreadsheet"}.get(
                str(rec.get("bucket")), ""),
            "Account": rec.get("account") or "",
            "Status": STATUS_LABELS.get(status, "📷 Screenshot (not checked)"),
            "Checked by": (proof or {}).get("method") or ("typed statement balances"
                                                          if (proof or {}).get("statement_balances") else ""),
            "Rows": len(frame),
            "Net": round(float(pd.to_numeric(frame["Amount"], errors="coerce").fillna(0).sum()), 2) if len(frame) else 0.0,
            "Detail": detail,
        })
    return pd.DataFrame(out, columns=["File", "Type", "Account", "Status", "Checked by", "Rows", "Net", "Detail"])


def property_totals(rows: pd.DataFrame) -> pd.DataFrame:
    """Income / expenses / net per property from the export rows (P&L only)."""
    if rows is None or rows.empty:
        return pd.DataFrame(columns=["Property", "Income", "Expenses", "Net", "Rows"])
    pl = rows[rows["Type"] == "P&L"]
    grouped = pl.groupby("Property")["Amount"]
    out = pd.DataFrame({
        "Income": grouped.apply(lambda s: s[s > 0].sum()),
        "Expenses": grouped.apply(lambda s: s[s < 0].sum()),
        "Net": grouped.sum(),
        "Rows": grouped.count(),
    }).round(2).reset_index()
    return out.sort_values("Property").reset_index(drop=True)


# --------------------------------------------------------------------------- #
# Year-end bank balances the user types from the bank (memory store)
# --------------------------------------------------------------------------- #
def get_year_end_balances(entity: str, tax_year: str) -> dict[str, float]:
    from axiom_memory import _load_memory_store

    saved = ((_load_memory_store().get("year_end_balances") or {}).get(entity) or {}).get(str(tax_year)) or {}
    return {str(k): float(v) for k, v in saved.items() if v is not None}


def save_year_end_balance(entity: str, tax_year: str, account: str, amount: float | None) -> None:
    from axiom_memory import _load_memory_store, _save_memory_store

    store = _load_memory_store()
    year = store.setdefault("year_end_balances", {}).setdefault(entity, {}).setdefault(str(tax_year), {})
    if amount is None:
        year.pop(account, None)
    else:
        year[account] = round(float(amount), 2)
    _save_memory_store(store)
