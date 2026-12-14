"""
axiom_pdf_markdown
==================

Human-readable ``.extract.md`` for a PDF source dict (``axiom_pdf_source``):
the properties found and how each was matched, then every line of every page
with its ``P<page>·L<line>`` reference and what (if anything) it was imported as.
"""

from __future__ import annotations

from datetime import datetime

from axiom_pdf_headings import METHOD_BADGES

_LAYOUT_BADGE = "🟢 statement section"


def method_badge(method: str) -> str:
    return _LAYOUT_BADGE if method == "layout" else METHOD_BADGES.get(method, method)


def _cell(value: object) -> str:
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ").strip()


def _check_line(source: dict) -> str:
    if not source.get("recognised"):
        return "⚠️ Layout not recognised — nothing was imported automatically from this view; read the lines below."
    failed = source.get("failed_checks") or []
    if failed:
        label, expected, actual = failed[0]
        return f"⚠️ Totals DON'T match — {label}: statement {expected:,.2f} vs imported {actual:,.2f}"
    if not source.get("checks"):
        return "⚠️ No printed totals found to verify against."
    return f"✅ Imported rows match the statement's own totals ({source['checks']} checks)"


def _ocr_line(source: dict) -> list[str]:
    ocr = source.get("ocr")
    if not ocr:
        return []
    pages = ", ".join(str(n) for n in ocr.get("pages", []))
    return [f"- **Read by OCR:** page(s) {pages} via `{ocr.get('model', '')}` — compare digits with the page image"]


def _header(source: dict, file_name: str) -> list[str]:
    return [
        f"# PDF Source Extract: {file_name}",
        "",
        f"- **Layout:** {source.get('layout_name', '')}",
        f"- **Pages:** {len(source.get('pages', []))} · **Rows imported:** {len(source.get('rows', []))}",
        f"- **Totals check:** {_check_line(source)}",
        *_ocr_line(source),
        f"- **Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "",
    ]


def _headings_table(source: dict) -> list[str]:
    headings = source.get("headings", [])
    out = ["## Properties found in this PDF", ""]
    if not headings:
        return [*out, "_No property headings detected._", ""]
    out += ["| Printed heading | Where | Matched property | How | Rows |", "| --- | --- | --- | --- | ---: |"]
    for h in headings:
        out.append(
            f"| {_cell(h['text'])} | {_cell(h['ref'])} | {_cell(h['property'])} | {method_badge(h['method'])} | {h.get('rows', 0)} |"
        )
    return [*out, ""]


def _annotations(source: dict) -> dict[str, list[str]]:
    notes: dict[str, list[str]] = {}
    for h in source.get("headings", []):
        if h.get("ref"):
            notes.setdefault(h["ref"], []).append(f"🏠 heading → **{_cell(h['property'])}** ({method_badge(h['method'])})")
    for r in source.get("rows", []):
        if r.get("ref"):
            notes.setdefault(r["ref"], []).append(f"Row {r['row'] + 1}: {r['amount']:,.2f} → {_cell(r['property'])}")
    return notes


def _page_tables(source: dict) -> list[str]:
    notes = _annotations(source)
    out: list[str] = []
    for page in source.get("pages", []):
        out += [f"## Page {page['page']}", "", "| Ref | Text on the page | Imported as |", "| --- | --- | --- |"]
        for line in page.get("lines", []):
            out.append(f"| {line['ref']} | {_cell(line['text'])} | {' · '.join(notes.get(line['ref'], []))} |")
        out.append("")
    return out


def _unlocated(source: dict) -> list[str]:
    missing = [r for r in source.get("rows", []) if not r.get("ref")]
    if not missing:
        return []
    out = ["## ⚠️ Rows whose source line couldn't be pinned", ""]
    out += [f"- Row {r['row'] + 1}: {r['date']} · {r['amount']:,.2f} · {_cell(r['description'])}" for r in missing]
    return [*out, ""]


def render_source_markdown(source: dict, file_name: str = "") -> str:
    lines = _header(source, file_name or "PDF")
    lines += _headings_table(source)
    lines += _unlocated(source)
    if not source.get("has_text"):
        lines += ["_This PDF has no text layer (scanned image) — run OCR from the PDF Source View to read it._", ""]
    lines += _page_tables(source)
    return "\n".join(lines)
