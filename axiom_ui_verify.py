"""
axiom_ui_verify
===============

"Are these figures right?" panel at the top of the full-page file reviewer.

Shows the file's verification status (✅ / 🟡 / ❌ / ☑️), the figures it was
checked on (rows, money in/out, dates, opening → closing), every check with the
source's figure next to ours, and the three ways forward:

* **Re-check against the original** — re-read the vault copy (also verifies
  files imported before verification existed).
* **Type the statement's balances** — opening + imported rows must equal the
  closing balance printed on the bank statement.
* **Accept with a reason** — for figures that can't be checked; recorded on
  the proof and shown to the accountant.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from axiom_dedupe import describe_overlap, overlap_acknowledgement, overlapping_statements
from axiom_ui_ingestion_common import ReviewContext
from axiom_verify import (
    ACCEPTED,
    CHANGED,
    MISMATCH,
    NEEDS_INPUT,
    STATUS_LABELS,
    UNCHECKED,
    VERIFIED,
    effective_status,
    status_line,
)
from axiom_verify_run import (
    VERIFIABLE_BUCKETS,
    accept_record,
    acknowledge_overlap,
    replace_with_fresh_read,
    reverify_record,
    set_statement_balances,
)


def _money(value: object) -> str:
    return "—" if value is None else f"{float(value):,.2f}"


def _banner(status: str, line: str) -> None:
    if status in (VERIFIED, ACCEPTED):
        st.success(line)
    elif status == NEEDS_INPUT:
        st.warning(line)
    elif status in (MISMATCH, CHANGED):
        st.error(line)
    else:
        st.info(line)


def checks_table(proof: dict) -> pd.DataFrame:
    """One row per check: what the source says, what we imported, the difference."""
    rows = []
    for c in proof.get("checks") or []:
        src, imp = c.get("source"), c.get("imported")
        diff = None if src is None or imp is None else round(float(imp) - float(src), 2)
        rows.append({
            "Result": "✅" if c["ok"] else "❌",
            "Check": c["label"],
            "Source says": _money(src),
            "Imported": _money(imp),
            "Difference": _money(diff),
            "Detail": c.get("detail", ""),
        })
    return pd.DataFrame(rows, columns=["Result", "Check", "Source says", "Imported", "Difference", "Detail"])


def render_figures(proof: dict) -> None:
    cols = st.columns(5)
    cols[0].metric("Rows", f"{proof.get('rows', 0):,}")
    cols[1].metric("Money in", _money(proof.get("money_in")))
    cols[2].metric("Money out", _money(proof.get("money_out")))
    cols[3].metric("Net", _money(proof.get("net")))
    dates = f"{proof.get('first_date') or '—'} → {proof.get('last_date') or '—'}"
    cols[4].metric("Dates", dates)
    if proof.get("opening") is not None:
        st.caption(f"Running balance: opening {_money(proof['opening'])} → closing {_money(proof['closing'])}")
    if proof.get("skipped_rows"):
        st.caption(f"{proof['skipped_rows']} line(s) in the file were headings, blank or column-title lines "
                   "with no amount — skipped.")
    accepted = proof.get("accepted")
    if accepted:
        st.caption(f"☑️ Accepted {accepted['at']}: “{accepted['reason']}” "
                   f"({accepted['rows']} rows, net {_money(accepted['net'])})")


def _render_actions(ctx: ReviewContext, proof: dict | None, status: str) -> None:
    rec, key = ctx.file_rec, f"{ctx.key_prefix}_verify_{ctx.file_id}"
    if st.button("🔁 Re-check against the original file", key=f"{key}_recheck"):
        ok, msg = reverify_record(rec, ctx.active_entity, ctx.active_tax_year)
        (st.success if ok else st.error)(msg)
        if ok:
            st.rerun()
    sb = (proof or {}).get("statement_balances") or {}
    with st.expander("🧾 Type the balances from your statement", expanded=status == NEEDS_INPUT):
        st.caption("Opening balance + every imported row must equal the closing balance printed on the "
                   "statement. Use the statement that covers exactly this file's dates.")
        c1, c2, c3 = st.columns([1, 1, 0.8])
        opening = c1.number_input("Opening balance", value=float(sb.get("opening", 0.0)), step=0.01,
                                  format="%.2f", key=f"{key}_open")
        closing = c2.number_input("Closing balance", value=float(sb.get("closing", 0.0)), step=0.01,
                                  format="%.2f", key=f"{key}_close")
        if c3.button("Check", key=f"{key}_check_bal", use_container_width=True):
            if not isinstance(rec.get("proof"), dict):
                reverify_record(rec, ctx.active_entity, ctx.active_tax_year)
            try:
                new = set_statement_balances(rec, opening, closing, ctx.active_entity, ctx.active_tax_year)
                (st.success if new["status"] == VERIFIED else st.error)(new["headline"])
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
    if status in (MISMATCH, NEEDS_INPUT, CHANGED, UNCHECKED):
        with st.expander("☑️ Accept these figures without a full check"):
            st.caption("Only if you've checked them yourself. The reason is kept with the file and shown "
                       "in the accountant export.")
            reason = st.text_input("Reason", key=f"{key}_reason",
                                   placeholder="e.g. Ticked every row against the paper statement")
            if st.button("Accept figures", key=f"{key}_accept", disabled=not reason.strip()):
                accept_record(rec, reason, ctx.active_entity, ctx.active_tax_year)
                st.rerun()


def _render_repair(ctx: ReviewContext, proof: dict | None) -> None:
    """Offer a fresh read when the saved rows no longer match the original file."""
    failed = [c for c in (proof or {}).get("checks") or []
              if c["label"] == "Saved rows match the original file" and not c["ok"]]
    if not failed:
        return
    key = f"{ctx.key_prefix}_repair_{ctx.file_id}"
    with st.expander("🔄 Replace the saved rows with a fresh read of the original", expanded=True):
        st.caption("Use this when the rows were imported by an older version of the reader. Rows identical "
                   "in both keep their Property and Account Code; other rows get your rules. Manual row "
                   "edits that differ from the original are replaced.")
        sure = st.checkbox("I understand the saved rows will be replaced", key=f"{key}_sure")
        if st.button("Replace rows", key=f"{key}_go", disabled=not sure):
            ok, msg = replace_with_fresh_read(ctx.file_rec, ctx.active_entity, ctx.active_tax_year)
            (st.success if ok else st.error)(msg)
            if ok:
                st.rerun()


def _render_overlaps(ctx: ReviewContext) -> None:
    """Rows this file shares with another statement (possible double count) + 'different' override."""
    from axiom_ingestion import get_entity_uploaded_files

    name = ctx.file_name
    records = get_entity_uploaded_files(ctx.active_entity, ctx.active_tax_year)
    for hit in overlapping_statements(records):
        if name not in hit["files"]:
            continue
        other = hit["files"][1] if hit["files"][0] == name else hit["files"][0]
        ack = overlap_acknowledgement(hit, records)
        if ack:
            st.caption(f"☑️ Shares {hit['rows']} row(s) with '{other}' — you marked them as different "
                       f"transactions: {ack['reason']}")
            continue
        st.error(f"❌ {describe_overlap(hit)}")
        key = f"{ctx.key_prefix}_ovl_{ctx.file_id}_{abs(hash(other))}"
        with st.expander(f"These are different transactions from '{other}'"):
            reason = st.text_input("Why?", key=f"{key}_reason",
                                   placeholder="e.g. Two separate accounts that both pay the same insurer")
            if st.button("Mark as different", key=f"{key}_go", disabled=not reason.strip()):
                acknowledge_overlap(ctx.file_rec, other, hit["rows"], reason, ctx.active_entity,
                                    ctx.active_tax_year)
                st.rerun()


def render_verification_panel(ctx: ReviewContext) -> None:
    """Status, figures, checks and actions for one file (no-op for screenshots)."""
    rec = ctx.file_rec
    bucket = str(rec.get("bucket", ""))
    proof = rec.get("proof") if isinstance(rec.get("proof"), dict) else None
    if bucket not in VERIFIABLE_BUCKETS and proof is None:
        return
    df = rec.get("df") if isinstance(rec.get("df"), pd.DataFrame) else pd.DataFrame(columns=["Date", "Amount"])
    status = effective_status(proof, df)
    st.markdown('<div class="axiom-eyebrow">ARE THESE FIGURES RIGHT?</div>', unsafe_allow_html=True)
    line = status_line(proof, df)
    if status == UNCHECKED:
        legacy = str(rec.get("note") or "")
        line = f"{STATUS_LABELS[UNCHECKED]} — imported before checks existed. Click Re-check." + (
            f" (Earlier note: {legacy})" if legacy else "")
    _banner(status, line)
    if proof:
        render_figures(proof)
        table = checks_table(proof)
        if not table.empty:
            st.dataframe(table, hide_index=True, use_container_width=True)
    _render_overlaps(ctx)
    _render_repair(ctx, proof)
    _render_actions(ctx, proof, status)
    st.markdown('<div class="axiom-divider" style="margin: 0.65rem 0;"></div>', unsafe_allow_html=True)
