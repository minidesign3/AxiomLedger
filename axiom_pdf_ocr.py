"""
axiom_pdf_ocr
=============

Phase 5 of PDF import: OCR for scanned pages (no text layer).

Each page without words is rendered to PNG and sent to a vision model
(``axiom_nanogpt``). The model returns every separate text chunk with a
``box_2d`` (``[ymin, xmin, ymax, xmax]`` normalised 0–1000). Chunks are turned
into word dicts in PDF points, so the result is the *same* layout format as a
text PDF: line refs, bboxes and per-word right edges (which the column-aware
annual parsers rely on) all keep working.

``ocr_layout_from_pages`` is pure so tests feed synthetic chunks; nothing here
reads real statements.
"""

from __future__ import annotations

import io
import json
import re
from collections.abc import Callable
from statistics import median

from axiom_pdf_layout import layout_from_word_pages

OCR_RESOLUTION = 150
OCR_PROMPT = (
    "You are an OCR engine for a scanned financial statement page. Transcribe EVERY piece of printed "
    "text exactly as shown (keep $, commas, minus signs, dates and spelling; never compute or fix numbers).\n"
    "Return ONLY a JSON object: {\"chunks\": [{\"text\": \"...\", \"box_2d\": [ymin, xmin, ymax, xmax]}]}\n"
    "- A chunk is one contiguous run of text on a single line. Text separated by a clear horizontal gap "
    "(e.g. a label and the amounts in other columns) MUST be separate chunks, each with its own box.\n"
    "- box_2d is normalised to 0-1000 relative to the page height (y) and width (x).\n"
    "- Order chunks top-to-bottom, then left-to-right. Include headings, column headers, totals and footers."
)

# (page_png_bytes) -> model reply text
ModelCall = Callable[[bytes], str]


def parse_ocr_chunks(raw: str) -> list[dict]:
    """Extract ``[{"text", "box_2d"}]`` from a model reply (tolerates code fences / bare lists)."""
    text = (raw or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        text = fence.group(1).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    items = (data.get("chunks") or data.get("lines") or []) if isinstance(data, dict) else data
    out: list[dict] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        box = item.get("box_2d") or item.get("box")
        words = str(item.get("text") or "").split()
        if words and isinstance(box, list) and len(box) == 4:
            try:
                out.append({"text": " ".join(words), "box_2d": [float(v) for v in box]})
            except (TypeError, ValueError):
                continue
    return out


def chunks_to_words(chunks: list[dict], width: float, height: float) -> list[dict]:
    """Convert normalised chunk boxes to pdfplumber-style word dicts in PDF points.

    Words inside a chunk share its vertical extent and split its width in proportion
    to their length, so the last word (usually the amount) ends exactly at the chunk's
    right edge.
    """
    words: list[dict] = []
    for chunk in chunks:
        ymin, xmin, ymax, xmax = (max(0.0, min(1000.0, v)) for v in chunk["box_2d"])
        x0, x1 = xmin / 1000 * width, max(xmin, xmax) / 1000 * width
        top, bottom = ymin / 1000 * height, max(ymin, ymax) / 1000 * height
        parts = chunk["text"].split()
        total = sum(len(p) for p in parts) + max(0, len(parts) - 1)  # characters incl. spaces
        per_char = (x1 - x0) / total if total else 0.0
        cursor = x0
        for part in parts:
            span = per_char * len(part)
            words.append({"text": part, "x0": cursor, "x1": cursor + span, "top": top, "bottom": bottom})
            cursor += span + per_char
        if parts:
            words[-1]["x1"] = x1
    return words


def _tolerance(words: list[dict]) -> float:
    heights = [w["bottom"] - w["top"] for w in words if w["bottom"] > w["top"]]
    return max(2.0, 0.5 * median(heights)) if heights else 4.0


def ocr_layout_from_pages(
    word_pages: list[list[dict]],
    sizes: list[tuple[float, float]],
    ocr_chunks: dict[int, list[dict]],
    model: str = "",
) -> dict:
    """Merge text-layer words with OCR chunks (keyed by 1-based page number) into one layout."""
    merged: list[list[dict]] = []
    tolerances: dict[int, float] = {}
    for page_no, words in enumerate(word_pages, start=1):
        if page_no in ocr_chunks:
            width, height = sizes[page_no - 1]
            words = chunks_to_words(ocr_chunks[page_no], width, height)
            tolerances[page_no] = _tolerance(words)
        merged.append(words)
    layout = layout_from_word_pages(merged, sizes, tolerances)
    layout["ocr"] = {"model": model, "pages": sorted(ocr_chunks)}
    return layout


def render_page_png(pdf_bytes: bytes, page_no: int, resolution: int = OCR_RESOLUTION) -> bytes:
    import pdfplumber

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        image = pdf.pages[page_no - 1].to_image(resolution=resolution)
        buf = io.BytesIO()
        image.original.save(buf, format="PNG")
    return buf.getvalue()


def ocr_pdf_layout(
    pdf_bytes: bytes,
    call_model: ModelCall,
    model: str = "",
    progress: Callable[[int, int], None] | None = None,
) -> dict:
    """OCR every page that has no text layer and return the merged layout.

    Raises ``ValueError`` when the PDF already has text on every page.
    """
    import pdfplumber

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        word_pages = [page.extract_words() for page in pdf.pages]
        sizes = [(float(page.width), float(page.height)) for page in pdf.pages]
    targets = [n for n, words in enumerate(word_pages, start=1) if not words]
    if not targets:
        raise ValueError("Every page already has a text layer — OCR isn't needed.")
    chunks: dict[int, list[dict]] = {}
    for done, page_no in enumerate(targets, start=1):
        chunks[page_no] = parse_ocr_chunks(call_model(render_page_png(pdf_bytes, page_no)))
        if progress:
            progress(done, len(targets))
    return ocr_layout_from_pages(word_pages, sizes, chunks, model)


def pages_without_text(layout: dict) -> list[int]:
    return [page["page"] for page in layout.get("pages", []) if not page.get("lines")]
