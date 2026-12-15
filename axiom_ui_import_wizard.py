"""
axiom_ui_import_wizard
======================

The main way in: **1 Drop files → 2 Check → 3 Add to ledger.**

Dropped files are read and verified straight away but only *staged*
(``axiom_import_stage``) — the ledger, vault and database are untouched until
step 3. Step 3 is only enabled when every file is ✅ verified or ☑️ accepted
with a reason, and no statement repeats another one's rows.

The per-file detail panel lives in ``axiom_ui_import_wizard_detail``.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from axiom_import_stage import (
    EMPTY,
    SCREENSHOT,
    SKIPPED,
    commit_blockers,
    commit_items,
    importable,
    item_status,
    stage_key,
    stage_upload,
    staged_overlaps,
    summarize,
)
from axiom_ingestion import get_entity_uploaded_files
from axiom_ui_import_wizard_detail import STATUS_TEXT, render_item_detail
from axiom_verify import ACCEPTED, MISMATCH, NEEDS_INPUT, VERIFIED

_TYPES = ["csv", "pdf", "png", "jpg", "jpeg", "webp", "xlsx", "xls", "ods", "odt", "tsv"]
_BUCKET_LABELS = {"csv": "Bank CSV", "pdf": "PDF", "screenshots": "Screenshot", "other": "Spreadsheet"}
_TODO = {
    VERIFIED: "Nothing — ready",
    ACCEPTED: "Nothing — accepted",
    NEEDS_INPUT: "Type the statement balances",
    MISMATCH: "Look at the failing check",
    SCREENSHOT: "Check it after adding",
    EMPTY: "Nothing read — saved to vault only",
    SKIPPED: "Nothing — will be skipped",
}


def _money(value: object) -> str:
    return "" if value is None else f"{float(value):,.2f}"


def overview_table(items: list[dict], overlaps: dict[str, list[dict]]) -> pd.DataFrame:
    """One row per dropped file for step 2."""
    rows = []
    for item in items:
        status = item_status(item)
        proof = item.get("proof") or {}
        todo = _TODO.get(status, "")
        if item["stage_id"] in overlaps:
            todo = "Repeats another statement's rows — see below"
        dates = f"{proof.get('first_date', '')} → {proof.get('last_date', '')}" if proof.get("first_date") else ""
        df = item.get("df")
        rows.append({
            "Status": STATUS_TEXT.get(status, status),
            "File": item["name"],
            "Type": _BUCKET_LABELS.get(item.get("bucket", ""), ""),
            "Account": item.get("account") or "",
            "Dates": dates,
            "Rows": len(df) if isinstance(df, pd.DataFrame) else 0,
            "Money in": _money(proof.get("money_in")),
            "Money out": _money(proof.get("money_out")),
            "What to do": todo,
        })
    return pd.DataFrame(rows)


def _render_steps(items: list[dict], blockers: list[str]) -> None:
    step = 1 if not items else (3 if not blockers else 2)
    cols = st.columns(3)
    for idx, (col, label) in enumerate(zip(cols, ("1 · Drop files", "2 · Check figures", "3 · Add to ledger"),
                                           strict=True), start=1):
        mark = "✔" if idx < step else ("▶" if idx == step else "○")
        col.markdown(f"**{mark} {label}**" if idx == step else f"{mark} {label}")


def _render_drop(entity: str, tax_year: str, key_prefix: str, items: list[dict]) -> None:
    nonce_key = f"{stage_key(entity, tax_year)}::nonce"
    nonce = int(st.session_state.get(nonce_key, 0))
    uploads = st.file_uploader(
        "Drop bank CSVs, PDF statements, spreadsheets or screenshots — any mix",
        type=_TYPES,
        accept_multiple_files=True,
        key=f"{key_prefix}_wizard_drop_{entity}_{tax_year}_{nonce}",
    )
    if uploads and st.button(f"🔍 Check {len(uploads)} file(s)", key=f"{key_prefix}_wizard_check_{nonce}",
                             type="primary"):
        files_list = get_entity_uploaded_files(entity, tax_year)
        with st.spinner("Reading every file and checking its figures… nothing is saved yet"):
            for up in uploads:
                items.append(stage_upload(up.name, up.getvalue(), getattr(up, "type", None), entity,
                                          files_list, items))
        st.session_state[nonce_key] = nonce + 1
        st.rerun()


def _render_check(entity: str, tax_year: str, key_prefix: str, items: list[dict],
                  overlaps: dict[str, list[dict]]) -> None:
    counts = summarize(items)
    parts = [f"{STATUS_TEXT[s]}: {n}" for s, n in counts.items() if n]
    st.markdown("**Figures check** · " + " · ".join(parts))
    st.dataframe(overview_table(items, overlaps), hide_index=True, use_container_width=True)
    for item in list(items):
        render_item_detail(item, items, overlaps.get(item["stage_id"], []), key_prefix)


def _render_add(entity: str, tax_year: str, key_prefix: str, items: list[dict], blockers: list[str]) -> None:
    to_add = importable(items)
    if blockers:
        st.warning("Before adding to the ledger:\n\n" + "\n".join(f"- {b}" for b in blockers))
    c1, c2 = st.columns([3, 1])
    if c1.button(f"➕ Add {len(to_add)} file(s) to the ledger", key=f"{key_prefix}_wizard_commit",
                 type="primary", disabled=bool(blockers) or not to_add, use_container_width=True):
        with st.spinner("Saving files and updating the ledger…"):
            done = commit_items(items, entity, tax_year)
        st.session_state[stage_key(entity, tax_year)] = []
        st.session_state[f"{stage_key(entity, tax_year)}::msg"] = (
            f"✅ Added {done['files']} file(s) ({done['rows']:,} rows) to the ledger"
            + (f"; skipped {done['skipped']} duplicate file(s)." if done["skipped"] else ".")
        )
        st.rerun()
    if c2.button("✕ Clear this batch", key=f"{key_prefix}_wizard_clear", use_container_width=True):
        st.session_state[stage_key(entity, tax_year)] = []
        st.rerun()


def render_import_wizard(entity: str, tax_year: str, key_prefix: str = "ing") -> None:
    """Drop → Check → Add to ledger. Nothing reaches the ledger before step 3."""
    key = stage_key(entity, tax_year)
    items: list[dict] = st.session_state.setdefault(key, [])
    flash = st.session_state.pop(f"{key}::msg", None)
    if flash:
        st.success(flash)
    files_list = get_entity_uploaded_files(entity, tax_year)
    blockers = commit_blockers(items, files_list) if items else []
    st.markdown('<div class="axiom-eyebrow">IMPORT FILES</div>', unsafe_allow_html=True)
    _render_steps(items, blockers)
    _render_drop(entity, tax_year, key_prefix, items)
    if items:
        overlaps = staged_overlaps(items, files_list)
        _render_check(entity, tax_year, key_prefix, items, overlaps)
        _render_add(entity, tax_year, key_prefix, items, blockers)
        st.caption("Nothing above is saved until you click Add. Closing the browser tab discards this batch.")
