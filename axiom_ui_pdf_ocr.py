"""
axiom_ui_pdf_ocr
================

OCR block inside the PDF Source View: for scanned PDFs (pages with no text
layer) it sends those page images to a NanoGPT vision model (default Gemini 4
Hydrogen), rebuilds the source view from the OCR layout and imports the parsed
rows into the file — so OCR'd rows get the same line refs, page highlights,
property headings and totals check as text PDFs.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from axiom_core import STANDARD_COLUMNS
from axiom_ingestion import sync_entity_ledger_from_files
from axiom_nanogpt import (
    PDF_OCR_MODEL_OPTIONS,
    NanoGPTError,
    chat_image_json,
    get_pdf_ocr_model,
    set_pdf_ocr_model,
)
from axiom_pdf_ocr import OCR_PROMPT, pages_without_text
from axiom_pdf_source import ocr_source
from axiom_secrets import load_nanogpt_key, save_nanogpt_key
from axiom_ui_ingestion_common import ReviewContext


def render_pdf_ocr_block(ctx: ReviewContext, source: dict, state_key: str) -> None:
    """Offer OCR for scanned pages, or show what OCR already read."""
    flash = st.session_state.pop(f"{state_key}_flash", None)
    if flash:
        st.warning(flash)
    ocr_meta = source.get("ocr")
    if ocr_meta:
        _render_ocr_done(ctx, source, ocr_meta, state_key)
        return
    empty_pages = pages_without_text(source)
    if empty_pages:
        _render_ocr_offer(ctx, empty_pages, state_key)


def _render_ocr_done(ctx: ReviewContext, source: dict, ocr_meta: dict, state_key: str) -> None:
    from axiom_pdf_source import layout_of_source, source_from_layout

    pages = ", ".join(str(p) for p in ocr_meta.get("pages", []))
    st.info(
        f"📷 Page(s) {pages} were read by OCR ({ocr_meta.get('model') or 'vision model'}). "
        "OCR can misread digits — click rows below to compare them with the page image."
    )
    c1, c2 = st.columns(2)
    rows = len(source.get("rows", []))
    with c1:
        # Rows are re-parsed from the saved OCR text, so this costs nothing.
        if rows and ctx.df.empty and st.button(
            f"⬇ Import the {rows} row(s) read by OCR", key=f"{ctx.key_prefix}_pdfocr_import_{ctx.file_id}", type="primary"
        ):
            _, df = source_from_layout(layout_of_source(source), ctx.active_entity)
            if isinstance(df, pd.DataFrame) and not df.empty:
                import_ocr_rows(ctx, df, str(ocr_meta.get("model") or ""))
                st.rerun()
    with c2:
        api_key = load_nanogpt_key()
        if api_key and st.button("🔁 Re-run OCR & replace rows (paid)", key=f"{ctx.key_prefix}_pdfocr_rerun_{ctx.file_id}"):
            _run_ocr(ctx, api_key, get_pdf_ocr_model(), state_key)


def _render_key_input(ctx: ReviewContext) -> str:
    key = load_nanogpt_key()
    if key:
        return key
    k1, k2 = st.columns([3, 1])
    with k1:
        typed = st.text_input(
            "NanoGPT API key",
            type="password",
            placeholder="Paste your NanoGPT API key (saved to a private file, not the database)",
            key=f"{ctx.key_prefix}_pdfocr_key_{ctx.file_id}",
        )
    with k2:
        st.markdown("<div style='height: 1.65rem;'></div>", unsafe_allow_html=True)
        if st.button("Save key", key=f"{ctx.key_prefix}_pdfocr_savekey_{ctx.file_id}", use_container_width=True):
            save_nanogpt_key(typed)
            st.rerun()
    return ""


def _render_model_select(ctx: ReviewContext) -> str:
    options = list(PDF_OCR_MODEL_OPTIONS)
    current = get_pdf_ocr_model()
    chosen = st.selectbox(
        "OCR model (via NanoGPT)",
        options=options,
        index=options.index(current),
        format_func=lambda m: PDF_OCR_MODEL_OPTIONS[m],
        key=f"{ctx.key_prefix}_pdfocr_model_{ctx.file_id}",
    )
    if chosen != current:
        set_pdf_ocr_model(chosen)
    return chosen


def _render_ocr_offer(ctx: ReviewContext, empty_pages: list[int], state_key: str) -> None:
    with st.container(border=True):
        st.warning(
            f"📷 {len(empty_pages)} page(s) of this PDF are scanned images with no text layer "
            f"(page {', '.join(str(p) for p in empty_pages)}). Run OCR to read them."
        )
        st.caption(
            "OCR sends ONLY those page images to NanoGPT, which forwards them to the chosen model's provider "
            "(Google for Gemini). Nothing is sent until you click the button."
        )
        api_key = _render_key_input(ctx)
        model = _render_model_select(ctx)
        if st.button(
            f"🔍 OCR {len(empty_pages)} scanned page(s)",
            key=f"{ctx.key_prefix}_pdfocr_run_{ctx.file_id}",
            type="primary",
            disabled=not api_key,
        ):
            _run_ocr(ctx, api_key, model, state_key)


def _run_ocr(ctx: ReviewContext, api_key: str, model: str, state_key: str) -> None:
    bar = st.progress(0.0, text="Sending scanned pages for OCR…")

    def call(png: bytes) -> str:
        return chat_image_json(png, OCR_PROMPT, api_key, model=model)

    def progress(done: int, total: int) -> None:
        bar.progress(done / total, text=f"OCR page {done} of {total}…")

    try:
        source, df = ocr_source(
            ctx.file_rec, ctx.vault_file_bytes or b"", call, model=model, entity=ctx.active_entity, progress=progress
        )
    except (NanoGPTError, ValueError) as exc:
        st.error(f"OCR failed: {exc}")
        return
    st.session_state[state_key] = source
    if isinstance(df, pd.DataFrame) and not df.empty:
        import_ocr_rows(ctx, df, model)
    else:
        st.session_state[f"{state_key}_flash"] = "OCR done, but the layout isn't a recognised statement — see the readable extract."
    st.rerun()


def import_ocr_rows(ctx: ReviewContext, df: pd.DataFrame, model: str) -> None:
    """Replace the file's rows with OCR-parsed rows (rules applied) and record the totals check."""
    from axiom_categorization import apply_rule_categorization
    from axiom_pm_statements import describe_pdf_check

    note = describe_pdf_check(df)  # before categorisation: the check lives on df.attrs
    rows = apply_rule_categorization(df.reindex(columns=STANDARD_COLUMNS).copy(), entity=ctx.active_entity)
    ctx.file_rec["df"] = rows
    ctx.file_rec["note"] = f"{note} · read by OCR ({model})"
    sync_entity_ledger_from_files(ctx.active_entity, ctx.active_tax_year)
