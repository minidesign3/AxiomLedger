"""
axiom_verify
============

One verification engine for every imported file. Each file gets a **proof**:
a JSON-able dict of checks that tie the imported rows to numbers printed in the
source itself, and one status:

* ``verified``    ✅ the rows add up to the source's own figures, to the cent.
* ``needs_input`` 🟡 the source has no figures to check against — type the
  statement's opening and closing balance (:func:`apply_statement_balances`).
* ``mismatch``    ❌ something doesn't add up; the failing check says where.

On top of the status, :func:`effective_status` adds ``accepted`` (the user
accepted the figures with a written reason), ``changed`` (rows were edited
after verification, so the verified total no longer matches) and
``unchecked`` (imported before verification existed).

Checks
------
* **Running balance** (bank CSV / spreadsheet / PDF tables with a Balance
  column): for every row with a balance, previous balance + the amounts since
  = this balance. Works oldest-first or newest-first; rows whose balance is
  blank are covered by the next balance. A break names the row and the amount
  the balance implies. Rows listed out of order within one day are tolerated
  when the day's total still ties.
* **Statement totals** (property-manager PDFs): every total printed on the
  statement vs the rows imported under it.
* **Amounts readable**: any amount that couldn't be read fails the proof.
* **Statement balances** (typed by the user): opening + imported rows = closing.

Pure (no Streamlit / DB); the app wrapper is ``axiom_verify_run``.
"""

from __future__ import annotations

from datetime import datetime

import pandas as pd

from axiom_amounts import to_cents
from axiom_dates import parse_any_date

VERIFIED, NEEDS_INPUT, MISMATCH = "verified", "needs_input", "mismatch"
ACCEPTED, CHANGED, UNCHECKED = "accepted", "changed", "unchecked"
BLOCKING = (MISMATCH, NEEDS_INPUT, CHANGED)
_CENT = 0.005
_MAX_LISTED = 5

STATUS_LABELS = {
    VERIFIED: "✅ Verified",
    ACCEPTED: "☑️ Accepted",
    NEEDS_INPUT: "🟡 Needs statement balance",
    MISMATCH: "❌ Doesn't add up",
    CHANGED: "❌ Changed since verified",
    UNCHECKED: "⚪ Not verified yet",
}
STATUS_COLOURS = {
    VERIFIED: "#3A5A48",
    ACCEPTED: "#3A5A48",
    NEEDS_INPUT: "#B4833D",
    MISMATCH: "#B91C1C",
    CHANGED: "#B91C1C",
    UNCHECKED: "#3A3F4B",
}


def _money(value: float | None) -> str:
    return "—" if value is None else f"{value:,.2f}"


def make_check(
    label: str, source: float | None, imported: float | None, ok: bool, detail: str = "", proves: bool = True
) -> dict:
    """One check row: the source's figure, our figure, pass/fail and a plain-English detail.

    ``proves`` = a pass ties the rows to a figure printed in the source (running balance,
    statement total, typed statement balance). Consistency checks (amounts readable, saved
    rows = original) can fail a file but can't verify it on their own.
    """
    return {"label": label, "source": source, "imported": imported, "ok": bool(ok), "detail": detail,
            "proves": proves}


# --------------------------------------------------------------------------- #
# Running balance
# --------------------------------------------------------------------------- #
def _chain_breaks(amounts: list[float], balances: list[float | None]) -> tuple[list[dict], int]:
    """Oldest-first chain: previous balance + amounts since = balance. Returns (breaks, links checked)."""
    breaks: list[dict] = []
    links = 0
    prev_idx: int | None = None
    running = 0.0
    for i, bal in enumerate(balances):
        if prev_idx is not None:
            running = to_cents(running + amounts[i])
        if bal is None:
            continue
        if prev_idx is not None:
            links += 1
            expected = to_cents(bal - balances[prev_idx])
            if abs(expected - running) >= _CENT:
                breaks.append({"row": i, "prev": prev_idx, "expected": expected, "imported": running})
        prev_idx, running = i, 0.0
    return breaks, links


def _day_groups(dates: list[str]) -> list[list[int]]:
    groups: list[list[int]] = []
    for i, d in enumerate(dates):
        if groups and dates[groups[-1][0]] == d:
            groups[-1].append(i)
        else:
            groups.append([i])
    return groups


def _failing_days(amounts: list[float], balances: list, dates: list[str]) -> list[str]:
    """Days whose total doesn't tie to the running balance, ignoring row order within a day.

    Each day must end on one of its own listed balances: start + day total ∈ day balances.
    The opening is tried from every row of the first day that has balances (the bank's
    order within a day is unknown). Days before the first balance can't be checked.
    """
    groups = _day_groups(dates)
    while groups and all(balances[i] is None for i in groups[0]):
        groups = groups[1:]
    if not groups:
        return []
    best: list[str] | None = None
    for cand in (i for i in groups[0] if balances[i] is not None):
        start = to_cents(balances[cand] - amounts[cand])
        failing: list[str] = []
        for grp in groups:
            end = to_cents(start + sum(amounts[i] for i in grp))
            listed = [balances[i] for i in grp if balances[i] is not None]
            if listed and all(abs(end - b) >= _CENT for b in listed):
                failing.append(dates[grp[0]])
                end = min(listed, key=lambda b: abs(b - end))  # best guess at the day's real end
            start = end
        if best is None or len(failing) < len(best):
            best = failing
    return best or []


def _orient(
    amounts: list[float], balances: list, dates: list[str], jurisdiction: str = "NZ"
) -> tuple[bool, list[str], int]:
    """(newest_first, failing days, links) — the reading order that explains the balances best."""
    fwd, links = _chain_breaks(amounts, balances)
    rev, _ = _chain_breaks(amounts[::-1], balances[::-1])
    fwd_days = _failing_days(amounts, balances, dates)
    rev_days = _failing_days(amounts[::-1], balances[::-1], dates[::-1])
    parsed = [d for d in (parse_any_date(x, jurisdiction)[0] for x in dates) if d is not None]
    if len(parsed) >= 2 and parsed[0] != parsed[-1]:
        newest_first = parsed[0] > parsed[-1]  # the dates say which way the file runs
    else:
        newest_first = (len(rev_days), len(rev)) < (len(fwd_days), len(fwd))
    clean = not (rev if newest_first else fwd)
    return newest_first, ([] if clean else (rev_days if newest_first else fwd_days)), links


def _day_problems(amounts: list[float], balances: list, dates: list[str], bad_days: set[str],
                  opening: float, row_no) -> list[str]:
    """Plain-English line per day whose rows don't add up to the running balance."""
    out = []
    prev = opening
    for grp in _day_groups(dates):
        listed = [balances[i] for i in grp if balances[i] is not None]
        total = to_cents(sum(amounts[i] for i in grp))
        if not listed:
            prev = to_cents(prev + total)
            continue
        moved = min((to_cents(b - prev) for b in listed), key=lambda m: abs(m - total))
        if dates[grp[0]] in bad_days:
            where = f"row {row_no(grp[0])}" if len(grp) == 1 else f"{len(grp)} rows"
            out.append(f"{dates[grp[0]]} ({where}): imported {_money(total)}, running balance moved "
                       f"{_money(moved)} (difference {_money(to_cents(total - moved))})")
        prev = to_cents(prev + moved)
    return out


def running_balance_check(
    df: pd.DataFrame, balances: list[float | None] | None, jurisdiction: str = "NZ"
) -> tuple[dict | None, dict]:
    """Check + opening/closing for a file with a running-balance column (None when unusable)."""
    if not balances or len(balances) != len(df) or sum(b is not None for b in balances) < 2:
        return None, {}
    amounts = [to_cents(a) for a in pd.to_numeric(df["Amount"], errors="coerce").fillna(0.0)]
    dates = df["Date"].fillna("").astype(str).str.strip().tolist()
    n = len(df)
    newest_first, bad_days, links = _orient(amounts, balances, dates, jurisdiction)
    if newest_first:
        amounts, balances, dates = amounts[::-1], balances[::-1], dates[::-1]
    known = [i for i, b in enumerate(balances) if b is not None]
    first, last = known[0], known[-1]
    span = {"opening": to_cents(balances[first] - amounts[first]), "closing": balances[last],
            "order": "newest first" if newest_first else "oldest first"}
    label = f"Running balance ({links} links, {span['order']})"
    expected = to_cents(balances[last] - balances[first])
    moved = to_cents(sum(amounts[first + 1 : last + 1]))
    if not bad_days:
        breaks, _ = _chain_breaks(amounts, balances)
        detail = ("Every row's amount matches the change in the bank's running balance." if not breaks else
                  f"{len(breaks)} row(s) are listed out of order within a day, but every day's total "
                  "matches the running balance.")
        # The opening is worked out from the first day's rows, so they are only proven once the
        # statement's opening balance is typed in (step 2) — say so instead of over-claiming.
        detail += " The first day's rows are also checked once you type the statement's opening balance."
        return make_check(label, expected, moved, True, detail), span
    problems = _day_problems(amounts, balances, dates, set(bad_days), span["opening"],
                             (lambda i: n - i) if newest_first else (lambda i: i + 1))
    more = f" (+{len(problems) - _MAX_LISTED} more)" if len(problems) > _MAX_LISTED else ""
    check = make_check(label, expected, moved, False,
                       f"{len(problems)} day(s) don't match the running balance: "
                       + "; ".join(problems[:_MAX_LISTED]) + more)
    check["dates"] = sorted(bad_days)  # lets the UI highlight the rows of those days
    return check, span


# --------------------------------------------------------------------------- #
# Other checks
# --------------------------------------------------------------------------- #
def pdf_total_checks(pdf_info: dict | None) -> list[dict]:
    """Statement-total checks recorded by the property-manager PDF parsers."""
    if not pdf_info or pdf_info.get("layout") == "generic_tables":
        return []
    rows = pdf_info.get("all")
    if rows is None:  # older attrs: only failures were kept
        rows = list(pdf_info.get("failed") or [])
    return [
        make_check(f"Statement total: {label}", to_cents(exp), to_cents(act), abs(exp - act) < _CENT,
                   "Total printed on the statement vs the rows imported under it.")
        for label, exp, act in rows
    ]


def amount_issue_check(issues: list[dict] | None) -> dict | None:
    if not issues:
        return None
    shown = "; ".join(f"'{i['raw']}' ({(i.get('description') or 'no description')[:40]})" for i in issues[:_MAX_LISTED])
    return make_check("All amounts readable", None, None, False,
                      f"{len(issues)} amount(s) couldn't be read and were set to 0.00: {shown}.", proves=False)


def _summary(df: pd.DataFrame, jurisdiction: str = "NZ") -> dict:
    amounts = pd.to_numeric(df["Amount"], errors="coerce").fillna(0.0) if not df.empty else pd.Series(dtype=float)
    raw = [d for d in df["Date"].fillna("").astype(str).str.strip() if d] if not df.empty else []
    parsed = sorted(d for d in (parse_any_date(v, jurisdiction)[0] for v in raw) if d is not None)
    # Real dates, not text order ("16/04/2025" sorts before "02/05/2025" as text)
    dates = [d.isoformat() for d in parsed] if parsed else sorted(raw)
    return {
        "rows": len(df),
        "money_in": to_cents(amounts[amounts > 0].sum()),
        "money_out": to_cents(amounts[amounts < 0].sum()),
        "net": to_cents(amounts.sum()),
        "first_date": dates[0] if dates else "",
        "last_date": dates[-1] if dates else "",
    }


# --------------------------------------------------------------------------- #
# Proof
# --------------------------------------------------------------------------- #
def build_proof(
    df: pd.DataFrame,
    *,
    source: str,
    balances: list[float | None] | None = None,
    pdf_info: dict | None = None,
    amount_issues: list[dict] | None = None,
    skipped_rows: int | None = None,
    jurisdiction: str = "NZ",
) -> dict:
    """Proof for freshly parsed rows. ``source`` is a short label (e.g. 'Bank CSV')."""
    checks: list[dict] = []
    method: list[str] = []
    bad_amounts = amount_issue_check(amount_issues)
    if bad_amounts:
        checks.append(bad_amounts)
    bal_check, span = running_balance_check(df, balances, jurisdiction)
    if bal_check:
        checks.append(bal_check)
        method.append("running balance")
    pdf_checks = pdf_total_checks(pdf_info)
    if pdf_checks:
        checks.extend(pdf_checks)
        method.append("statement totals")
    proof = {
        "version": 1,
        "source": source,
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "method": " + ".join(method),
        "checks": checks,
        "skipped_rows": skipped_rows,
        "opening": span.get("opening"),
        "closing": span.get("closing"),
        "statement_balances": None,
        "accepted": None,
        "jurisdiction": jurisdiction,
        **_summary(df, jurisdiction),
    }
    return finalize(proof)


def finalize(proof: dict) -> dict:
    """(Re)compute ``status`` and ``headline`` from the checks."""
    checks = proof.get("checks") or []
    if any(not c["ok"] for c in checks):
        status = MISMATCH
    elif any(c["ok"] and c.get("proves", True) and c.get("source") is not None for c in checks):
        status = VERIFIED
    else:
        status = NEEDS_INPUT
    proof["status"] = status
    proof["headline"] = _headline(proof)
    return proof


def _headline(proof: dict) -> str:
    rows = f"{proof['rows']} rows · in {_money(proof['money_in'])} · out {_money(proof['money_out'])}"
    status = proof["status"]
    if status == VERIFIED:
        method = " + ".join(m for m in (proof.get("method"), "statement balances" if proof.get(
            "statement_balances") else "") if m)
        return f"✅ Verified ({method}) · {rows}"
    if status == NEEDS_INPUT:
        return (f"🟡 {proof['source']} has no totals to check against · {rows} · "
                "open the file and type the statement's opening & closing balance")
    failed = next(c for c in proof["checks"] if not c["ok"])
    return f"⚠️ Doesn't add up — {failed['label']}: {failed['detail']}"


def apply_statement_balances(proof: dict, opening: float, closing: float) -> dict:
    """Add the user's statement opening/closing balance: opening + imported rows = closing."""
    opening, closing = to_cents(opening), to_cents(closing)
    proof["checks"] = [c for c in proof.get("checks") or [] if not c["label"].startswith("Statement balances")]
    imported_close = to_cents(opening + proof["net"])
    proof["checks"].append(make_check(
        "Statement balances (typed in)", closing, imported_close, abs(imported_close - closing) < _CENT,
        f"Opening {_money(opening)} + imported rows {_money(proof['net'])} = {_money(imported_close)}; "
        f"statement closing balance {_money(closing)}.",
    ))
    if proof.get("opening") is not None and abs(proof["opening"] - opening) >= _CENT:
        proof["checks"].append(make_check(
            "Statement balances: opening vs file", opening, proof["opening"], False,
            f"The file's running balance starts at {_money(proof['opening'])} but the statement says "
            f"{_money(opening)} — rows before this file's first row may be missing.",
        ))
    proof["statement_balances"] = {"opening": opening, "closing": closing}
    return finalize(proof)


def accept_proof(proof: dict, df: pd.DataFrame, reason: str) -> dict:
    """Record that the user accepts the current figures without a full check (reason required)."""
    summary = _summary(df)
    proof["accepted"] = {"reason": reason.strip(), "rows": summary["rows"], "net": summary["net"],
                         "at": datetime.now().strftime("%Y-%m-%d %H:%M")}
    return proof


def drift(proof: dict | None, df: pd.DataFrame) -> str:
    """Message when the rows now differ from what was verified/accepted ('' if unchanged)."""
    if not proof:
        return ""
    base = proof.get("accepted") or proof
    now = _summary(df)
    if now["rows"] == base.get("rows") and abs(now["net"] - (base.get("net") or 0.0)) < _CENT:
        return ""
    return (f"Rows were edited after checking: was {base.get('rows')} rows netting {_money(base.get('net'))}, "
            f"now {now['rows']} rows netting {_money(now['net'])}.")


def effective_status(proof: dict | None, df: pd.DataFrame | None) -> str:
    if not proof:
        return UNCHECKED
    frame = df if isinstance(df, pd.DataFrame) else pd.DataFrame(columns=["Date", "Amount"])
    if drift(proof, frame):
        return CHANGED
    if proof.get("accepted"):
        return ACCEPTED
    return str(proof.get("status") or UNCHECKED)


def status_line(proof: dict | None, df: pd.DataFrame | None) -> str:
    """One line for file cards / export checks."""
    status = effective_status(proof, df)
    if status == CHANGED:
        return f"❌ {drift(proof, df)} Re-check or accept the new figures."
    if status == ACCEPTED:
        return f"☑️ Accepted without full check: {proof['accepted']['reason']}"
    if status == UNCHECKED:
        return STATUS_LABELS[UNCHECKED]
    return str(proof.get("headline") or STATUS_LABELS[status])
