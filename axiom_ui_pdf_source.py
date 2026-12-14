"""
axiom_ui_pdf_source
===================

"PDF Source View" panel on the full-page reviewer for PDF files:

* **Rows ↔ PDF** — every imported row with its ``P<page>·L<line>`` source, the
  property heading printed above it and how that heading was matched; selecting
  a row renders the page with the source line (red) and heading (blue) boxed.
* **Properties in this PDF** — each printed heading → property; confirming one
  re-assigns its rows and is remembered for future statements.
* **Readable extract** — the ``.extract.md`` sidecar (every line of every page).
"""

from __future__ import annotations

import io

import pandas as pd
import streamlit as st

from axiom_core import UNASSIGNED_PROPERTY
from axiom_ingestion import sync_entity_ledger_from_files
from axiom_pdf_headings import SURE_METHODS, confirm_heading_property
from axiom_pdf_layout import iter_lines
from axiom_pdf_markdown import method_badge, render_source_markdown
from axiom_pdf_source import (
    align_source_rows,
    apply_heading_property,
    load_or_build_source,
    sidecar_paths,
)
from axiom_ui_ingestion_common import ReviewContext
from axiom_ui_pdf_ocr import render_pdf_ocr_block

_ROW_COLOUR = (230, 40, 40)
_HEADING_COLOUR = (40, 120, 230)


@st.cache_data(show_spinner=False, max_entries=24)
def _page_png(pdf_bytes: bytes, page_no: int, rects: tuple) -> bytes:
    """Render one page with ``rects`` = ((x0, top, x1, bottom), (r, g, b)) boxes drawn on it."""
    import pdfplumber

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        image = pdf.pages[page_no - 1].to_image(resolution=110)
        for (x0, top, x1, bottom), colour in rects:
            image.draw_rect((x0 - 3, top - 2, x1 + 3, bottom + 2), fill=(*colour, 40), stroke=colour, stroke_width=3)
        buf = io.BytesIO()
        image.annotated.save(buf, format="PNG")
    return buf.getvalue()


def _source_state_key(ctx: ReviewContext) -> str:
    return f"{ctx.key_prefix}_pdf_source_{ctx.file_id}"


def _get_source(ctx: ReviewContext, force: bool = False) -> dict:
    key = _source_state_key(ctx)
    if force or key not in st.session_state:
        with st.spinner("Reading PDF layout…"):
            st.session_state[key] = load_or_build_source(
                ctx.file_rec, ctx.vault_file_bytes or b"", entity=ctx.active_entity, force=force
            )
    return st.session_state[key]


def render_pdf_source_panel(ctx: ReviewContext, property_options: list[str]) -> None:
    """Entry point called by the reviewer for PDF files that are still in the vault."""
    if str(ctx.file_rec.get("bucket", "")) != "pdf" or not ctx.vault_file_bytes:
        return
    with st.expander("🔎 PDF SOURCE VIEW — where every row and property came from", expanded=True):
        source = _get_source(ctx)
        _render_summary(ctx, source)
        render_pdf_ocr_block(ctx, source, _source_state_key(ctx))
        tab_rows, tab_props, tab_md = st.tabs(["Rows ↔ PDF", "Properties in this PDF", "Readable extract (.md)"])
        with tab_rows:
            _render_rows_tab(ctx, source)
        with tab_props:
            _render_properties_tab(ctx, source, property_options)
        with tab_md:
            _render_markdown_tab(ctx, source)


def _render_summary(ctx: ReviewContext, source: dict) -> None:
    rows = source.get("rows", [])
    unsure = [r for r in rows if r["method"] not in (*SURE_METHODS, "layout")]
    unpinned = [r for r in rows if not r.get("ref")]
    c1, c2 = st.columns([4, 1])
    with c1:
        st.caption(
            f"{source.get('layout_name', '')} · {len(source.get('pages', []))} page(s) · "
            f"{len(rows)} row(s) traced · {len(source.get('headings', []))} property heading(s)"
        )
        if unsure:
            st.warning(
                f"🟡 {len(unsure)} row(s) got their property from a guessed or missing address match — "
                "confirm them in **Properties in this PDF**."
            )
        if unpinned:
            st.caption(f"⚠️ {len(unpinned)} row(s) couldn't be pinned to a single PDF line.")
    with c2:
        if st.button("🔄 Re-read PDF", key=f"{ctx.key_prefix}_pdfsrc_rebuild_{ctx.file_id}", use_container_width=True):
            _get_source(ctx, force=True)
            st.rerun()


def _rows_table(ctx: ReviewContext, aligned: list[dict | None]) -> pd.DataFrame:
    records = []
    for pos, (rec, src) in enumerate(zip(ctx.df.to_dict("records"), aligned, strict=True), start=1):
        records.append(
            {
                "#": pos,
                "Source": (src or {}).get("ref") or "—",
                "Printed property heading": (src or {}).get("heading", ""),
                "Property": rec.get("Property", ""),
                "How matched": method_badge(src["method"]) if src else "—",
                "Date": rec.get("Date", ""),
                "Amount": rec.get("Amount", 0.0),
                "Description": rec.get("Description", ""),
                "Line on the PDF": (src or {}).get("source_text", ""),
            }
        )
    return pd.DataFrame(records)


def _render_rows_tab(ctx: ReviewContext, source: dict) -> None:
    aligned = align_source_rows(ctx.df, source)
    if ctx.df.empty:
        st.info("No rows were imported from this PDF — see the readable extract tab for its full text.")
        return
    event = st.dataframe(
        _rows_table(ctx, aligned),
        key=f"{ctx.key_prefix}_pdfsrc_rows_{ctx.file_id}",
        hide_index=True,
        use_container_width=True,
        on_select="rerun",
        selection_mode="single-row",
        column_config={"Amount": st.column_config.NumberColumn(format="%.2f")},
    )
    picked = list(getattr(getattr(event, "selection", None), "rows", []) or [])
    if not picked:
        st.caption("👆 Click a row to see it highlighted on the PDF page.")
        return
    _render_row_on_page(ctx, source, aligned[picked[0]])


def _render_row_on_page(ctx: ReviewContext, source: dict, src: dict | None) -> None:
    if not src or not src.get("page") or not src.get("bbox"):
        st.warning("This row couldn't be pinned to a PDF line (edited after import, or the text didn't match).")
        return
    rects = [(tuple(src["bbox"]), _ROW_COLOUR)]
    by_ref = {ln["ref"]: ln for ln in iter_lines(source)}
    heading = next((h for h in source.get("headings", []) if h["text"] == src.get("heading")), None)
    heading_line = by_ref.get(heading["ref"]) if heading else None
    if heading_line and heading_line["page"] == src["page"]:
        rects.append((tuple(heading_line["bbox"]), _HEADING_COLOUR))
    where = f"{src['ref']} · heading {heading['ref']}" if heading else src["ref"]
    try:
        png = _page_png(ctx.vault_file_bytes or b"", int(src["page"]), tuple(rects))
    except Exception as exc:
        st.error(f"Couldn't render page {src['page']}: {exc}")
        return
    st.image(png, caption=f"Page {src['page']} — 🟥 row ({where}) · 🟦 property heading", use_container_width=True)


def _render_properties_tab(ctx: ReviewContext, source: dict, property_options: list[str]) -> None:
    headings = source.get("headings", [])
    if not headings:
        st.info("No property headings were found in this PDF.")
        return
    st.caption("Pick the right property for each address exactly as it's printed. Confirming re-assigns its rows "
               "and is remembered, so the next statement with this heading matches exactly.")
    for idx, heading in enumerate(headings):
        _render_heading_row(ctx, source, heading, idx, property_options)
    sure = [h for h in headings if h["property"] != UNASSIGNED_PROPERTY and h["method"] not in ("confirmed",)]
    if sure and st.button(
        f"✅ Accept all {len(sure)} current match(es) as correct",
        key=f"{ctx.key_prefix}_pdfsrc_accept_all_{ctx.file_id}",
    ):
        for heading in sure:
            confirm_heading_property(heading["text"], heading["property"], ctx.active_entity)
        _get_source(ctx, force=True)
        st.rerun()


def _render_heading_row(ctx: ReviewContext, source: dict, heading: dict, idx: int, options: list[str]) -> None:
    c1, c2, c3, c4 = st.columns([2.4, 1.3, 1.8, 0.9])
    with c1:
        st.markdown(f"**{heading['text']}**  \n`{heading['ref'] or '—'}` · {heading.get('rows', 0)} row(s)")
    with c2:
        st.markdown(method_badge(heading["method"]))
    current = heading["property"] if heading["property"] in options else UNASSIGNED_PROPERTY
    with c3:
        chosen = st.selectbox(
            "Property",
            options=options,
            index=options.index(current) if current in options else 0,
            key=f"{ctx.key_prefix}_pdfsrc_prop_{ctx.file_id}_{idx}",
            label_visibility="collapsed",
        )
    with c4:
        if st.button("Confirm", key=f"{ctx.key_prefix}_pdfsrc_confirm_{ctx.file_id}_{idx}", use_container_width=True):
            _confirm_heading(ctx, source, heading, chosen)


def _confirm_heading(ctx: ReviewContext, source: dict, heading: dict, property_name: str) -> None:
    confirm_heading_property(heading["text"], property_name, ctx.active_entity)
    new_df, changed = apply_heading_property(ctx.df, source, heading["text"], property_name)
    ctx.file_rec["df"] = new_df
    sync_entity_ledger_from_files(ctx.active_entity, ctx.active_tax_year)
    _get_source(ctx, force=True)
    st.success(f"'{heading['text']}' → {property_name} · {changed} row(s) updated and remembered.")
    st.rerun()


def _render_markdown_tab(ctx: ReviewContext, source: dict) -> None:
    paths = sidecar_paths(str(ctx.file_rec.get("vault_path", "")))
    md_text = ""
    if paths and paths[1].is_file():
        md_text = paths[1].read_text(encoding="utf-8")
    md_text = md_text or render_source_markdown(source, ctx.file_name)
    st.download_button(
        "⬇ Download .extract.md",
        data=md_text.encode("utf-8"),
        file_name=f"{ctx.file_name}.extract.md",
        mime="text/markdown",
        key=f"{ctx.key_prefix}_pdfsrc_dl_{ctx.file_id}",
    )
    with st.container(height=520):
        st.markdown(md_text, unsafe_allow_html=False)
