"""
axiom_ui_import_wizard_detail
=============================

Step 2 detail for one staged file: what was checked, the imported rows next to
the original file, and the fixes — type the statement balances, mark an
overlap as different transactions, accept with a reason, or drop the file
from the batch. Everything edits the staged item only (nothing is saved).
"""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import streamlit as st

from axiom_dedupe import describe_overlap
from axiom_import_stage import EMPTY, SCREENSHOT, SKIPPED, item_status
from axiom_ui_verify import checks_table, render_figures
from axiom_verify import (
    ACCEPTED,
    MISMATCH,
    NEEDS_INPUT,
    STATUS_LABELS,
    VERIFIED,
    accept_proof,
    apply_statement_balances,
    status_line,
)

STATUS_TEXT = {
    **STATUS_LABELS,
    SCREENSHOT: "📷 Screenshot",
    EMPTY: "⚪ No rows found",
    SKIPPED: "⏭ Skipped",
}
_PREVIEW_PAGES = 3


def bad_dates(proof: dict | None) -> set[str]:
    """Dates of the days that failed the running-balance check."""
    return {d for c in (proof or {}).get("checks") or [] if not c["ok"] for d in c.get("dates") or []}


def rows_with_flags(df: pd.DataFrame, proof: dict | None) -> pd.DataFrame:
    """Imported rows with a ❌ on the days that don't match the bank's running balance."""
    bad = bad_dates(proof)
    out = df.copy()
    out.insert(0, "Check", ["❌" if str(d).strip() in bad else "" for d in out["Date"]])
    return out


def _render_original(item: dict) -> None:
    data, bucket = item.get("data") or b"", item.get("bucket")
    if bucket == "csv" or item["name"].lower().endswith((".tsv", ".txt")):
        text = data.decode("utf-8-sig", errors="replace")
        lines = text.splitlines()
        st.code("\n".join(lines[:400]) + ("\n…" if len(lines) > 400 else ""), language=None)
    elif bucket == "pdf":
        try:
            from axiom_pdf_ocr import render_page_png

            for page in range(1, _PREVIEW_PAGES + 1):
                st.image(render_page_png(data, page, resolution=110), caption=f"Page {page}")
        except IndexError:
            pass  # fewer pages than the preview limit
        except Exception as exc:
            st.caption(f"Preview not available ({exc}).")
    elif bucket == "screenshots":
        st.image(data, caption=item["name"])
    else:
        st.caption("Spreadsheets can't be previewed here — download the original to compare.")
    st.download_button("⬇ Original file", data=data, file_name=item["name"], key=f"wiz_dl_{item['stage_id']}")


def _render_balances(item: dict, key: str) -> None:
    sb = (item.get("proof") or {}).get("statement_balances") or {}
    st.caption("Opening balance + every imported row must equal the statement's closing balance.")
    c1, c2, c3 = st.columns([1, 1, 0.8])
    opening = c1.number_input("Opening balance", value=float(sb.get("opening", 0.0)), step=0.01,
                              format="%.2f", key=f"{key}_open")
    closing = c2.number_input("Closing balance", value=float(sb.get("closing", 0.0)), step=0.01,
                              format="%.2f", key=f"{key}_close")
    if c3.button("Check", key=f"{key}_bal", use_container_width=True):
        item["proof"] = apply_statement_balances(item["proof"], opening, closing)
        st.rerun()


def _render_accept(item: dict, key: str) -> None:
    # (no nested expander: this already renders inside the file's expander)
    if not st.checkbox("☑️ Add anyway — I've checked these figures myself", key=f"{key}_accept_open"):
        return
    reason = st.text_input("Reason (kept with the file and shown to the accountant)", key=f"{key}_reason",
                           placeholder="e.g. Ticked every row against the paper statement")
    if st.button("Accept figures", key=f"{key}_accept", disabled=not reason.strip()):
        accept_proof(item["proof"], item["df"], reason)
        st.rerun()


def _render_overlaps(item: dict, hits: list[dict], key: str) -> None:
    for n, hit in enumerate(hits):
        other = hit["files"][1] if hit["files"][0] == item["name"] else hit["files"][0]
        st.error(f"❌ {describe_overlap(hit)}")
        reason = st.text_input(f"These are different transactions from '{other}' because…",
                               key=f"{key}_ovl{n}", placeholder="e.g. Two separate accounts")
        if st.button("Mark as different", key=f"{key}_ovl{n}_go", disabled=not reason.strip()):
            proof = item["proof"]
            acks = dict(proof.get("overlap_ok") or {})
            acks[other] = {"reason": reason.strip(), "rows": hit["rows"],
                           "at": datetime.now().strftime("%Y-%m-%d %H:%M")}
            proof["overlap_ok"] = acks
            st.rerun()


def render_item_detail(item: dict, items: list[dict], hits: list[dict], key_prefix: str) -> None:
    """Expander for one staged file (opened automatically when it needs attention)."""
    status = item_status(item)
    key = f"{key_prefix}_wiz_{item['stage_id']}"
    needs_you = status in (NEEDS_INPUT, MISMATCH) or bool(hits)
    title = f"{STATUS_TEXT.get(status, status)} · {item['name']}"
    with st.expander(title, expanded=needs_you):
        proof, df = item.get("proof"), item.get("df")
        if status == SKIPPED:
            st.info(item.get("skip_detail") or "Skipped.")
        elif status in (VERIFIED, ACCEPTED):
            st.success(status_line(proof, df))
        elif status in (NEEDS_INPUT, MISMATCH):
            (st.warning if status == NEEDS_INPUT else st.error)(status_line(proof, df))
        elif item.get("note"):
            st.info(str(item["note"]))
        if status != SKIPPED and item.get("bucket") in ("csv", "pdf", "other"):
            account = st.text_input("Bank account", value=item.get("account", ""), key=f"{key}_acct",
                                    help="Read from the file where possible. Statements of different "
                                         "accounts are never treated as repeats of each other.")
            if account != item.get("account", ""):
                item["account"] = account.strip()
                st.rerun()
        if isinstance(proof, dict):
            render_figures(proof)
            table = checks_table(proof)
            if not table.empty:
                st.dataframe(table, hide_index=True, use_container_width=True)
        _render_overlaps(item, hits, key)
        if status == NEEDS_INPUT or (status == MISMATCH and (proof or {}).get("statement_balances")):
            _render_balances(item, key)
        if status in (NEEDS_INPUT, MISMATCH):
            _render_accept(item, key)
        if isinstance(df, pd.DataFrame) and not df.empty:
            tab_rows, tab_orig = st.tabs(["Imported rows", "Original file"])
            with tab_rows:
                st.dataframe(rows_with_flags(df, proof), hide_index=True, use_container_width=True)
            with tab_orig:
                _render_original(item)
        if st.button("Remove from this batch", key=f"{key}_remove"):
            items.remove(item)
            st.rerun()
