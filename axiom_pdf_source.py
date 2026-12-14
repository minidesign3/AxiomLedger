"""
axiom_pdf_source
================

Stage ② of PDF import: where every imported row came from.

``build_pdf_source`` reads the PDF's positioned line layout (``axiom_pdf_layout``),
runs the normal PM parsers with a *recording* property resolver, then locates
each parsed row's source line (its amount + any transaction id / period it
carries) and the property heading above it. Parsers are untouched: provenance is
recovered alongside them, so the ledger schema stays ``STANDARD_COLUMNS``.

The result is cached next to the vault PDF as hidden sidecars
(``.<name>.source.json`` + ``.<name>.extract.md``) — hidden so the vault orphan
scanners skip them.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd

from axiom_core import UNASSIGNED_PROPERTY
from axiom_pdf_headings import classify_heading_match
from axiom_pdf_layout import (
    amount_values,
    build_pdf_layout,
    iter_lines,
    layout_page_texts,
    layout_word_lines,
    normalise_text,
)

SOURCE_VERSION = 2
_TXN_ID_RE = re.compile(r"PM Txn (\S+)")
_REF_RE = re.compile(r"\bRef (\S+)")
_PERIOD_RE = re.compile(r"\| (\d{4}) ([A-Za-z]{3})\b")
_GENERIC_WORDS = {"expense", "annual", "total", "summary", "folio", "financial", "year", "end", "pm"}


class RecordingResolver:
    """Property resolver wrapper that remembers each heading -> property decision in order."""

    def __init__(self, base=None) -> None:
        if base is None:
            from axiom_pm_statements import _default_property_resolver

            base = _default_property_resolver
        self.base = base
        self.calls: list[tuple[str, str]] = []

    def __call__(self, heading: str) -> str:
        prop = self.base(heading)
        if not self.calls or self.calls[-1][0] != heading:
            self.calls.append((heading, prop))
        return prop


# ---------------------------------------------------------------- locating

def _find_heading_line(heading: str, lines: list[dict], start: int) -> int | None:
    target = normalise_text(heading)
    if not target:
        return None
    for idx in range(start, len(lines)):
        text = normalise_text(lines[idx]["text"])
        if text == target or text.startswith(target) or target in text:
            return idx
    return None


def locate_headings(calls: list[tuple[str, str]], lines: list[dict]) -> list[dict]:
    """Each recorded heading with the line index/ref where it is printed."""
    out: list[dict] = []
    cursor = 0
    for heading, prop in calls:
        idx = _find_heading_line(heading, lines, cursor)
        if idx is None:
            idx = _find_heading_line(heading, lines, 0)
        if idx is not None:
            cursor = idx
        out.append(
            {"text": heading, "property": prop, "index": idx, "ref": lines[idx]["ref"] if idx is not None else ""}
        )
    return out


def _row_hints(description: str) -> tuple[list[str], set[str]]:
    """(tokens that must be on the source line, label words that make a line more likely)."""
    desc = str(description or "")
    required: list[str] = []
    for rx in (_TXN_ID_RE, _REF_RE):
        match = rx.search(desc)
        if match:
            required.append(match.group(1).lower())
    period = _PERIOD_RE.search(desc)
    if period:
        required.extend([period.group(1).lower(), period.group(2).lower()])
    head = desc.split("|")[0].split(":", 1)[-1]
    label = {w for w in re.findall(r"[a-z]{3,}", head.lower()) if w not in _GENERIC_WORDS}
    return required, label


class _LineIndex:
    """Pre-computed word / amount sets per layout line for fast row matching."""

    def __init__(self, lines: list[dict]) -> None:
        self.lines = lines
        self.words = [{w.lower() for w in ln["words"]} for ln in lines]
        self.amounts = [amount_values(ln["words"]) for ln in lines]

    def locate(self, amount: float, description: str, cursor: int) -> int | None:
        amt = round(abs(float(amount or 0.0)), 2)
        required, label = _row_hints(description)

        def ok(i: int) -> bool:
            return amt in self.amounts[i] and all(t in self.words[i] for t in required)

        def score(i: int) -> int:
            near = self.words[i] | (self.words[i - 1] if i > 0 else set())
            return len(label & near)

        pool = [i for i in range(cursor, len(self.lines)) if ok(i)][:6]
        pool = pool or [i for i in range(len(self.lines)) if ok(i)][:6]
        if not pool:
            return None
        best = max(score(i) for i in pool)
        return next(i for i in pool if score(i) == best)


def _heading_for(idx: int | None, headings: list[dict], prop: str) -> dict | None:
    """Nearest heading printed above line ``idx`` that produced this row's property."""
    if idx is None:
        above = [h for h in headings if h["property"] == prop]
        return above[0] if len(above) == 1 else None
    above = [h for h in headings if h["index"] is not None and h["index"] <= idx]
    if not above:
        return None
    nearest = max(above, key=lambda h: h["index"])
    # A different property means the row came from a non-property section
    # (e.g. Folio 'Account Transactions' -> General / Portfolio).
    return nearest if nearest["property"] == prop else None


def _row_method(heading: dict | None, prop: str) -> str:
    if heading is not None:
        return heading["method"]
    return "none" if not prop or prop == UNASSIGNED_PROPERTY else "layout"


def _row_entry(i: int, rec: dict, line: dict | None, heading: dict | None) -> dict:
    prop = str(rec.get("Property") or UNASSIGNED_PROPERTY)
    return {
        "row": i,
        "date": str(rec.get("Date", "")),
        "amount": round(float(rec.get("Amount") or 0.0), 2),
        "description": str(rec.get("Description", "")),
        "property": prop,
        "ref": line["ref"] if line else "",
        "page": line["page"] if line else None,
        "bbox": line["bbox"] if line else None,
        "source_text": line["text"] if line else "",
        "heading": heading["text"] if heading else "",
        "method": _row_method(heading, prop),
    }


def _unique_headings(headings: list[dict], rows: list[dict]) -> list[dict]:
    seen: dict[str, dict] = {}
    for h in headings:
        key = normalise_text(h["text"])
        if key and key not in seen:
            seen[key] = {k: h[k] for k in ("text", "property", "ref", "method")}
    for entry in seen.values():
        entry["rows"] = sum(1 for r in rows if normalise_text(r["heading"]) == normalise_text(entry["text"]))
    return list(seen.values())


def assemble_source(layout: dict, df: pd.DataFrame | None, calls: list[tuple[str, str]], entity: str | None = None) -> dict:
    """Combine layout + parsed rows + recorded headings into the source dict (pure but for classification)."""
    from axiom_pm_statements import _LAYOUT_NAMES, CHECK_ATTR

    lines = iter_lines(layout)
    headings = locate_headings(calls, lines)
    for h in headings:
        h["method"] = classify_heading_match(h["text"], h["property"], entity)
    index = _LineIndex(lines)
    rows: list[dict] = []
    cursor = 0
    records = df.to_dict("records") if isinstance(df, pd.DataFrame) else []
    for i, rec in enumerate(records):
        idx = index.locate(rec.get("Amount", 0.0), str(rec.get("Description", "")), cursor)
        cursor = idx if idx is not None else cursor
        prop = str(rec.get("Property") or UNASSIGNED_PROPERTY)
        rows.append(_row_entry(i, rec, lines[idx] if idx is not None else None, _heading_for(idx, headings, prop)))
    info = (df.attrs.get(CHECK_ATTR) if isinstance(df, pd.DataFrame) else None) or {}
    layout_key = info.get("layout", "") if df is not None else ""
    return {
        "version": SOURCE_VERSION,
        "recognised": df is not None,
        "layout": layout_key,
        "layout_name": _LAYOUT_NAMES.get(layout_key, "Unrecognised PDF layout"),
        "checks": int(info.get("checks", 0) or 0),
        "failed_checks": [list(c) for c in info.get("failed", [])],
        "has_text": bool(layout.get("has_text")),
        "ocr": layout.get("ocr"),
        "pages": layout.get("pages", []),
        "headings": _unique_headings(headings, rows),
        "rows": rows,
    }


def build_pdf_source(pdf_bytes: bytes, entity: str | None = None) -> dict:
    """Layout + parse (with recorded property decisions) + per-row provenance for one PDF."""
    from axiom_pm_statements import parse_pm_statement_pdf

    layout = build_pdf_layout(pdf_bytes)
    recorder = RecordingResolver()
    try:
        df = parse_pm_statement_pdf(pdf_bytes, recorder)
    except Exception:
        df = None
    return assemble_source(layout, df, recorder.calls, entity)


def parse_layout_statement(layout: dict, resolve_property=None) -> pd.DataFrame | None:
    """Run the PM parsers on a layout (used for OCR'd PDFs, which have no pdfplumber text)."""
    from axiom_pm_annual import parse_annual_statement_lines
    from axiom_pm_statements import parse_pm_statement_pages

    parsed = parse_pm_statement_pages(layout_page_texts(layout), resolve_property)
    if parsed is not None:
        return parsed
    return parse_annual_statement_lines(layout_word_lines(layout), resolve_property)


def source_from_layout(layout: dict, entity: str | None = None) -> tuple[dict, pd.DataFrame | None]:
    recorder = RecordingResolver()
    try:
        df = parse_layout_statement(layout, recorder)
    except Exception:
        df = None
    return assemble_source(layout, df, recorder.calls, entity), df


# ---------------------------------------------------------------- sidecars

def sidecar_paths(vault_path: str | Path) -> tuple[Path, Path] | None:
    raw = str(vault_path or "").strip()
    if not raw:
        return None
    vp = Path(raw)
    if not vp.is_absolute():
        vp = Path(__file__).resolve().parent / vp
    return vp.parent / f".{vp.name}.source.json", vp.parent / f".{vp.name}.extract.md"


def _sidecar_fresh(json_path: Path) -> bool:
    """Sidecar exists and is not older than the PDF it describes."""
    if not json_path.is_file():
        return False
    pdf_path = json_path.parent / json_path.name[1 : -len(".source.json")]
    try:
        return not pdf_path.is_file() or json_path.stat().st_mtime >= pdf_path.stat().st_mtime
    except OSError:
        return False


def _read_cached(json_path: Path) -> dict | None:
    try:
        cached = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return cached if isinstance(cached, dict) else None


def save_source(file_rec: dict, source: dict) -> None:
    """Write the ``.source.json`` + ``.extract.md`` sidecars next to the vault PDF."""
    from axiom_pdf_markdown import render_source_markdown

    paths = sidecar_paths(str(file_rec.get("vault_path", "")))
    if not paths:
        return
    try:
        paths[0].parent.mkdir(parents=True, exist_ok=True)
        paths[0].write_text(json.dumps(source), encoding="utf-8")
        paths[1].write_text(render_source_markdown(source, str(file_rec.get("name", ""))), encoding="utf-8")
    except OSError:
        pass


def load_or_build_source(
    file_rec: dict,
    pdf_bytes: bytes,
    entity: str | None = None,
    force: bool = False,
) -> dict:
    """Cached source dict for a PDF record; rebuilt when missing, stale or ``force``d.

    A forced rebuild of an OCR'd PDF re-parses the saved OCR layout instead of
    discarding it (OCR costs money); only a newer PDF file invalidates OCR.
    """
    paths = sidecar_paths(str(file_rec.get("vault_path", "")))
    fresh = bool(paths) and _sidecar_fresh(paths[0])
    cached = _read_cached(paths[0]) if fresh else None
    if cached and not force and cached.get("version") == SOURCE_VERSION:
        return cached
    if cached and cached.get("ocr"):
        source, _ = source_from_layout(layout_of_source(cached), entity)
    else:
        source = build_pdf_source(pdf_bytes, entity)
    save_source(file_rec, source)
    return source


def layout_of_source(source: dict) -> dict:
    return {"pages": source.get("pages", []), "has_text": source.get("has_text"), "ocr": source.get("ocr")}


def ocr_source(
    file_rec: dict,
    pdf_bytes: bytes,
    call_model,
    model: str = "",
    entity: str | None = None,
    progress=None,
) -> tuple[dict, pd.DataFrame | None]:
    """OCR the PDF's scanned pages, parse the merged layout, save sidecars; return (source, rows)."""
    from axiom_pdf_ocr import ocr_pdf_layout

    layout = ocr_pdf_layout(pdf_bytes, call_model, model=model, progress=progress)
    source, df = source_from_layout(layout, entity)
    save_source(file_rec, source)
    return source, df


def delete_sidecars(vault_path: str | Path) -> None:
    paths = sidecar_paths(vault_path)
    for path in paths or ():
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- df alignment

def _row_key(date: object, amount: object, description: object) -> tuple[str, float, str]:
    try:
        amt = round(float(amount or 0.0), 2)
    except (TypeError, ValueError):
        amt = 0.0
    return str(date or "").strip(), amt, str(description or "").strip()


def align_source_rows(df: pd.DataFrame, source: dict) -> list[dict | None]:
    """Source entry for each ``df`` row (by Date + Amount + Description), or None."""
    pool: dict[tuple, list[dict]] = {}
    for entry in source.get("rows", []):
        pool.setdefault(_row_key(entry["date"], entry["amount"], entry["description"]), []).append(entry)
    out: list[dict | None] = []
    for rec in df.to_dict("records"):
        bucket = pool.get(_row_key(rec.get("Date"), rec.get("Amount"), rec.get("Description")))
        out.append(bucket.pop(0) if bucket else None)
    return out


def apply_heading_property(df: pd.DataFrame, source: dict, heading: str, property_name: str) -> tuple[pd.DataFrame, int]:
    """Set ``Property`` on every df row whose source heading is ``heading``."""
    target = normalise_text(heading)
    aligned = align_source_rows(df, source)
    mask = [bool(e) and normalise_text(e["heading"]) == target for e in aligned]
    out = df.copy()
    out.loc[mask, "Property"] = property_name
    return out, int(sum(mask))
