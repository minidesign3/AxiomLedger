"""
axiom_ui_history
================

File reviewer sections for Phase 4:

* **Bank account** — set/correct the account a statement belongs to (used by the
  missing-statement and overlap checks).
* **Change history** — every change made to this file's rows (who, when,
  old → new), and the rows whose date / amount / description no longer match
  what was imported from the statement.
"""

from __future__ import annotations

import streamlit as st

from axiom_audit_store import change_log, changed_from_original
from axiom_ui_ingestion_common import ReviewContext


def render_account_field(ctx: ReviewContext) -> None:
    rec = ctx.file_rec
    if rec.get("bucket") not in ("csv", "pdf", "other"):
        return
    current = str(rec.get("account") or "")
    value = st.text_input(
        "🏦 Bank account for this statement",
        value=current,
        key=f"{ctx.key_prefix}_acct_{ctx.file_id}",
        placeholder="e.g. ASB 12-3011-0123456-50",
        help="Used to find missing statements and to compare statements of the same account only.",
    )
    if value.strip() != current:
        from axiom_db import _save_file_record_to_sqlite

        rec["account"] = value.strip()
        _save_file_record_to_sqlite(ctx.active_entity, ctx.active_tax_year, rec)
        st.toast(f"Account saved for {ctx.file_name}.")


def render_change_history(ctx: ReviewContext) -> None:
    log = change_log(ctx.active_entity, ctx.active_tax_year, ctx.file_id)
    changed = changed_from_original([ctx.file_id])
    edits = int((log["Change"] != "Imported").sum()) if not log.empty else 0
    label = f"🕓 Change history ({edits} change(s)"
    label += f", {len(changed)} row(s) differ from the statement)" if not changed.empty else ")"
    with st.expander(label, expanded=False):
        if not changed.empty:
            st.warning(f"{len(changed)} row(s) no longer match what was imported from the statement. They're "
                       "kept as you edited them, and listed for the accountant in the export.")
            st.dataframe(changed.drop(columns=["File"]), hide_index=True, use_container_width=True)
        if log.empty:
            st.caption("No changes recorded yet (history starts from this version of the app).")
        else:
            st.dataframe(log.drop(columns=["File"]), hide_index=True, use_container_width=True)
