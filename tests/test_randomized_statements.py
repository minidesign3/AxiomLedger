"""Randomised statements: thousands of made-up bank CSVs and property-manager PDFs.

For every generated statement the import must give exactly the same number of
rows and the same totals (to the cent) as the source, a statement with a
running balance must verify, and every kind of damage — a wrong amount, a
missing row, a tampered printed total — must be caught. Seeds are fixed, so a
failure is reproducible: the assertion message names the seed.
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal

import pytest

from axiom_fixture_pdf import text_page, write_pdf
from axiom_golden import deterministic
from axiom_verify import MISMATCH, NEEDS_INPUT, VERIFIED, apply_statement_balances
from axiom_verify_run import parse_original, proof_for_parsed

CSV_CASES = 600
PDF_CASES = 30

DATE_FORMATS = {"iso": "%Y-%m-%d", "dmy": "%d/%m/%Y", "ymd": "%Y/%m/%d"}
DATE_HEADERS = ["Date", "Transaction Date", "Posting Date", "Process Date"]
AMOUNT_HEADERS = ["Amount", "Transaction Amount", "Net Amount"]
DEBIT_HEADERS = ["Debit", "Withdrawals", "Money Out", "Debit Amount"]
CREDIT_HEADERS = ["Credit", "Deposits", "Money In", "Credit Amount"]
BALANCE_HEADERS = ["Balance", "Running Balance", "Balance (NZD)"]
PAYEES = ["Sample Power Co", "Acme Rentals, Ltd", "Council Rates 12.50 ref", "Water 3/4", "Rent 1 Test St",
          'Quote "Q" Ltd', "Bank Fee", "Interest", "Loan Repay 0123", "Café Ünïcode"]


def _money(rng: random.Random) -> Decimal:
    cents = rng.choice([rng.randint(1, 999), rng.randint(1000, 99999), rng.randint(100000, 9999999)])
    return Decimal(cents) / 100 * rng.choice([1, -1])


def _fmt(amount: Decimal, style: str) -> str:
    absval = abs(amount)
    plain, thousands = f"{absval:.2f}", f"{absval:,.2f}"
    neg = amount < 0
    return {
        "plain": f"{'-' if neg else ''}{plain}",
        "thousands": f"{'-' if neg else ''}{thousands}",
        "dollar": f"{'-' if neg else ''}${thousands}",
        "parens": f"({thousands})" if neg else thousands,
        "trailing": f"{plain}-" if neg else plain,
        "drcr": f"{plain} {'DR' if neg else 'CR'}",
    }[style]


def _q(cell: str) -> str:
    return '"' + cell.replace('"', '""') + '"'


def make_csv(seed: int, corrupt: str | None = None) -> dict:
    """A random bank CSV; ``corrupt`` = 'amount' | 'drop' damages one row (balances stay as the bank printed)."""
    rng = random.Random(seed)
    n = rng.randint(2, 40)
    day = date(2025, 4, 1) + timedelta(days=rng.randint(0, 200))
    rows, bal = [], Decimal(rng.randint(-500000, 2000000)) / 100
    opening = bal
    for _ in range(n):
        day += timedelta(days=rng.choice([0, 0, 1, 1, 2, 5]))
        amt = _money(rng)
        bal += amt
        rows.append({"date": day, "amount": amt, "balance": bal, "payee": rng.choice(PAYEES)})
    with_balance = rng.random() < 0.6
    split = rng.random() < 0.35
    style = rng.choice(["plain", "thousands", "dollar", "parens", "trailing", "drcr"]) if not split else "plain"
    dfmt = rng.choice(list(DATE_FORMATS))
    newest_first = with_balance and rng.random() < 0.4
    target = None
    if corrupt:
        # The first day can't be proven from the file alone (its opening is derived), and a
        # missing LAST row leaves a consistent but shorter file: both need the typed statement
        # balances — see test_typed_balances_catch_first_day_errors_and_missing_rows.
        later = [i for i in range(n) if rows[i]["date"] != rows[0]["date"]
                 and not (corrupt == "drop" and i == n - 1)]
        if not later:
            return make_csv(seed + 100_000, corrupt)
        target = rng.choice(later)
        if corrupt == "amount":
            rows[target]["amount"] += Decimal(rng.choice([1, -1])) * Decimal(rng.randint(1, 50000)) / 100
    kept = [r for i, r in enumerate(rows) if not (corrupt == "drop" and i == target)]
    order = kept[::-1] if newest_first else kept
    header = [rng.choice(DATE_HEADERS), "Payee", "Reference"]
    header += [rng.choice(DEBIT_HEADERS), rng.choice(CREDIT_HEADERS)] if split else [rng.choice(AMOUNT_HEADERS)]
    if with_balance:
        header.append(rng.choice(BALANCE_HEADERS))
    lines = [f"Statement for Sample Owner {seed}", "Account 12-3011-0123456-50;Branch"][: rng.randint(0, 2)]
    lines.append(",".join(_q(h) for h in header))
    for r in order:
        cells = [r["date"].strftime(DATE_FORMATS[dfmt]), r["payee"], f"REF{rng.randint(1, 99)}"]
        if split:
            cells += [f"{-r['amount']:.2f}", ""] if r["amount"] < 0 else ["", f"{r['amount']:.2f}"]
        else:
            cells.append(_fmt(r["amount"], style))
        if with_balance:
            cells.append(f"{r['balance']:.2f}")
        lines.append(",".join(_q(c) for c in cells))
    return {"bytes": ("\n".join(lines) + "\n").encode("utf-8"), "rows": kept, "opening": opening,
            "closing": rows[-1]["balance"], "with_balance": with_balance, "target": rows[target] if corrupt else None,
            "date_text": lambda d: d.strftime(DATE_FORMATS[dfmt])}


def _import(data: bytes, bucket: str = "csv", name: str = "x.csv"):
    with deterministic():
        raw, norm = parse_original(bucket, name, data)
        return norm, proof_for_parsed(bucket, raw, norm)


@pytest.mark.parametrize("chunk", range(6))
def test_imported_totals_always_equal_the_source(chunk):
    for seed in range(chunk * CSV_CASES // 6, (chunk + 1) * CSV_CASES // 6):
        case = make_csv(seed)
        norm, proof = _import(case["bytes"])
        rows = case["rows"]
        assert len(norm) == len(rows), f"seed {seed}: {len(norm)} rows imported, source has {len(rows)}"
        net = float(sum(r["amount"] for r in rows))
        money_in = float(sum(r["amount"] for r in rows if r["amount"] > 0))
        assert proof["net"] == round(net, 2), f"seed {seed}: net {proof['net']} != {net:.2f}"
        assert proof["money_in"] == round(money_in, 2), f"seed {seed}"
        assert proof["status"] == (VERIFIED if case["with_balance"] else NEEDS_INPUT), f"seed {seed}: {proof['headline']}"


@pytest.mark.parametrize("damage", ["amount", "drop"])
def test_any_damaged_row_is_caught(damage):
    checked = 0
    for seed in range(400):
        case = make_csv(seed, corrupt=damage)
        if not case["with_balance"]:
            continue
        _, proof = _import(case["bytes"])
        assert proof["status"] == MISMATCH, f"seed {seed}: {damage} not caught — {proof['headline']}"
        failing = [c for c in proof["checks"] if not c["ok"]][0]
        hit = case["target"]["date"]
        # A dropped row that was alone on its day shows up on the next day the balance is printed.
        later = sorted(r["date"] for r in case["rows"] if r["date"] > hit)
        allowed = {case["date_text"](hit)} | ({case["date_text"](later[0])} if damage == "drop" and later else set())
        assert allowed & set(failing.get("dates", [])), f"seed {seed}: flagged {failing.get('dates')}, expected {allowed}"
        checked += 1
    assert checked > 150


def test_typed_balances_catch_first_day_errors_and_missing_rows():
    for seed in range(200):
        case = make_csv(seed)
        if case["with_balance"]:
            continue
        _, proof = _import(case["bytes"])
        good = apply_statement_balances(dict(proof, checks=list(proof["checks"])), float(case["opening"]),
                                        float(case["closing"]))
        assert good["status"] == VERIFIED, f"seed {seed}"
        off = apply_statement_balances(dict(proof, checks=list(proof["checks"])), float(case["opening"]),
                                       float(case["closing"]) + 0.01)
        assert off["status"] == MISMATCH, f"seed {seed}: one cent out not caught"


def test_statement_cut_short_is_caught_by_its_closing_balance():
    """A file missing its last row(s) is self-consistent; the printed closing balance exposes it."""
    checked = 0
    for seed in range(300):
        case = make_csv(seed)
        if not case["with_balance"] or len(case["rows"]) < 3:
            continue
        lines = case["bytes"].decode().rstrip("\n").split("\n")
        _, full_proof = _import(case["bytes"])
        is_newest_first = "newest first" in full_proof["checks"][0]["label"]
        cut = [ln for i, ln in enumerate(lines) if i != (len(lines) - len(case["rows"]) if is_newest_first
                                                           else len(lines) - 1)]
        _, proof = _import(("\n".join(cut) + "\n").encode())
        assert proof["status"] == VERIFIED, f"seed {seed}"  # on its own the shorter file looks fine…
        typed = apply_statement_balances(proof, float(case["opening"]), float(case["closing"]))
        assert typed["status"] == MISMATCH, f"seed {seed}: cut-off statement not caught"  # …until checked
        checked += 1
    assert checked > 50


# --------------------------------------------------------------------------- #
# Property-manager expense reports (real PDFs through pdfplumber)
# --------------------------------------------------------------------------- #
def make_expense_report(seed: int, tamper: str | None = None) -> tuple[bytes, list[Decimal]]:
    rng = random.Random(seed)
    lines = ["Sample PM Ltd", "Property Expense Report", "Transactions Between 01/04/2025 and 31/03/2026",
             "Trans. Date Ref. Description Amount", f"Owner: Sample Owner {seed}"]
    amounts, report, txn = [], Decimal(0), 1_000_000 + seed * 100
    for p in range(rng.randint(1, 3)):
        lines.append(f"{p + 1} Test Street {seed}, Sampletown")
        prop_total = Decimal(0)
        for c in range(rng.randint(1, 3)):
            group = Decimal(0)
            for _ in range(rng.randint(1, 4)):
                txn += 1
                amt = -Decimal(rng.randint(100, 500000)) / 100
                d = date(2025, 4, 1) + timedelta(days=rng.randint(0, 360))
                lines.append(f"{txn} {d:%d/%m/%Y} INV-{txn % 997} Vendor {rng.randint(1, 50)} Ltd {amt:,.2f}")
                amounts.append(amt)
                group += amt
            lines.append(f"Category {c + 1} Repairs {group:,.2f}")
            prop_total += group
        lines.append(f"Property Total {prop_total:,.2f}")
        report += prop_total
    lines.append(f"Report Total {report:,.2f}")
    if tamper == "total":
        lines[-1] = f"Report Total {report - Decimal('0.01'):,.2f}"
    elif tamper == "row":
        row = next(i for i, ln in enumerate(lines) if ln.startswith(str(1_000_000 + seed * 100 + 1)))
        head, _, val = lines[row].rpartition(" ")
        lines[row] = f"{head} {Decimal(val.replace(',', '')) - Decimal('10.00'):,.2f}"
    pages = [lines[i:i + 55] for i in range(0, len(lines), 55)]
    return write_pdf([text_page(pg) for pg in pages]), amounts


def test_random_expense_reports_import_exactly():
    for seed in range(PDF_CASES):
        pdf, amounts = make_expense_report(seed)
        norm, proof = _import(pdf, "pdf", "report.pdf")
        assert len(norm) == len(amounts), f"seed {seed}"
        assert proof["net"] == round(float(sum(amounts)), 2), f"seed {seed}"
        assert proof["status"] == VERIFIED, f"seed {seed}: {proof['headline']}"


@pytest.mark.parametrize("tamper", ["total", "row"])
def test_tampered_expense_reports_are_caught(tamper):
    for seed in range(PDF_CASES // 2):
        pdf, _ = make_expense_report(seed, tamper)
        norm, proof = _import(pdf, "pdf", "report.pdf")
        assert proof is not None and proof["status"] == MISMATCH, f"seed {seed}: {tamper} not caught"
