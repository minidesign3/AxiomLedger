"""
axiom_ui_verify_summary
=======================

One line above the file board: how many files are ✅ verified, 🟡 waiting for a
statement balance, ❌ don't add up, or ⚪ not checked yet — plus a button that
checks every not-yet-checked file against its original in the vault.
"""

from __future__ import annotations

from collections import Counter

import pandas as pd
import streamlit as st

from axiom_verify import STATUS_LABELS, UNCHECKED, effective_status
from axiom_verify_run import VERIFIABLE_BUCKETS, reverify_all

_ORDER = ("verified", "accepted", "needs_input", "mismatch", "changed", "unchecked")


def verify_counts(files_list: list[dict]) -> Counter:
    """Status count over files that hold rows and can be verified."""
    counts: Counter = Counter()
    for rec in files_list:
        df = rec.get("df")
        if str(rec.get("bucket", "")) not in VERIFIABLE_BUCKETS or not isinstance(df, pd.DataFrame) or df.empty:
            continue
        proof = rec.get("proof") if isinstance(rec.get("proof"), dict) else None
        counts[effective_status(proof, df)] += 1
    return counts


def render_verify_summary(files_list: list[dict], entity: str, tax_year: str, key_prefix: str) -> None:
    counts = verify_counts(files_list)
    if not counts:
        return
    parts = [f"{STATUS_LABELS[s]}: {counts[s]}" for s in _ORDER if counts.get(s)]
    left, right = st.columns([4, 1.3])
    left.markdown(f"**Figures check** · {' · '.join(parts)} · open a file to see its checks")
    if counts.get(UNCHECKED) and right.button(
        f"🔁 Check {counts[UNCHECKED]} file(s) now", key=f"{key_prefix}_verify_all_{entity}_{tax_year}",
        use_container_width=True,
    ):
        with st.spinner("Re-reading the originals and checking every figure…"):
            done = reverify_all(files_list, entity, tax_year)
        st.toast(f"Checked {done['checked']} file(s)" + (f", {done['failed']} couldn't be read" if done["failed"] else ""))
        st.rerun()
    render_coverage(files_list, entity, tax_year)


def render_coverage(files_list: list[dict], entity: str, tax_year: str) -> None:
    """📅 Which months each bank account has statements for, and any balance jumps between them."""
    from axiom_coverage import coverage_report
    from axiom_dates import fy_bounds
    from axiom_state import get_entity_jurisdiction

    jurisdiction = get_entity_jurisdiction(entity)
    try:
        fy = fy_bounds(tax_year, jurisdiction)
    except ValueError:
        fy = None
    report = coverage_report(files_list, fy, jurisdiction)
    if not report.accounts and not report.unplaced:
        return
    blockers = [f for f in report.findings if f["level"] == "blocker"]
    gaps = [f for f in report.findings if f["level"] == "warning"]
    label = "📅 Statement coverage by account"
    label += f" — ❌ {len(blockers)} missing statement(s)" if blockers else (
        f" — ⬜ {len(gaps)} account(s) with empty months" if gaps else " — ✅ complete")
    with st.expander(label, expanded=bool(blockers)):
        if report.accounts:
            st.dataframe(report.grid(), use_container_width=True)
            st.caption("✅ = transactions that month · ⬜ = none (missing statement, or a quiet month)")
        for f in report.findings:
            {"blocker": st.error, "warning": st.warning}.get(f["level"], st.info)(f["detail"])
