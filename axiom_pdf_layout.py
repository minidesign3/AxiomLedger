"""
axiom_pdf_layout
================

Stage ① of PDF import: a positioned, human-checkable read of every line on every
page, made *before* any parser turns the text into ledger rows.

Each line gets a stable reference ``P<page>·L<line>`` (e.g. ``P2·L14``) plus its
bounding box, so a parsed row can point back to exactly where it was read and
the review page can highlight it on the rendered page.

Pure helpers (``layout_from_word_pages``) take pdfplumber-style word dicts so
tests use synthetic words and never open real statements.
"""

from __future__ import annotations

import io
import re

_NUM_RE = re.compile(r"^\(?-?\$?-?[\d,]+\.\d{2}\)?-?$")


def line_ref(page_no: int, line_no: int) -> str:
    return f"P{page_no}·L{line_no}"


def amount_values(words: list[str]) -> set[float]:
    """Absolute values of every money-looking token on a line (``$1,200.00``, ``(5.00)``)."""
    out: set[float] = set()
    for word in words:
        if _NUM_RE.match(word):
            raw = word.strip("()").replace("$", "").replace(",", "").replace("-", "")
            try:
                out.add(round(abs(float(raw)), 2))
            except ValueError:
                continue
    return out


def _group_words(words: list[dict], tolerance: float = 2.0) -> list[list[dict]]:
    """Group word dicts into visual lines by their ``top`` coordinate (left-to-right)."""
    rows: list[tuple[float, list[dict]]] = []
    for word in sorted(words, key=lambda w: (round(float(w["top"])), float(w["x0"]))):
        if rows and abs(rows[-1][0] - float(word["top"])) <= tolerance:
            rows[-1][1].append(word)
        else:
            rows.append((float(word["top"]), [word]))
    return [sorted(ws, key=lambda w: float(w["x0"])) for _, ws in rows]


def _line_entry(page_no: int, line_no: int, ws: list[dict]) -> dict:
    texts = [str(w["text"]) for w in ws]
    return {
        "ref": line_ref(page_no, line_no),
        "page": page_no,
        "line": line_no,
        "text": " ".join(texts),
        "words": texts,
        # Right edge per word: the annual parsers assign amounts to columns by x1.
        "x1s": [round(float(w["x1"]), 2) for w in ws],
        "bbox": [
            round(min(float(w["x0"]) for w in ws), 2),
            round(min(float(w["top"]) for w in ws), 2),
            round(max(float(w["x1"]) for w in ws), 2),
            round(max(float(w.get("bottom", float(w["top"]) + 10.0)) for w in ws), 2),
        ],
    }


def layout_from_word_pages(
    word_pages: list[list[dict]],
    sizes: list[tuple[float, float]] | None = None,
    tolerances: dict[int, float] | None = None,
) -> dict:
    """Build the layout dict from per-page word dicts (``text``/``x0``/``x1``/``top``/``bottom``).

    ``tolerances`` overrides the line-grouping tolerance per page number (OCR boxes
    wobble more than a text layer's baselines).
    """
    pages: list[dict] = []
    for idx, words in enumerate(word_pages, start=1):
        width, height = sizes[idx - 1] if sizes and idx - 1 < len(sizes) else (0.0, 0.0)
        tol = (tolerances or {}).get(idx, 2.0)
        lines = [_line_entry(idx, n, ws) for n, ws in enumerate(_group_words(words, tol), start=1)]
        pages.append({"page": idx, "width": width, "height": height, "lines": lines})
    has_text = any(page["lines"] for page in pages)
    return {"pages": pages, "has_text": has_text}


def build_pdf_layout(pdf_bytes: bytes) -> dict:
    """Open a PDF with pdfplumber and return its positioned line layout."""
    import pdfplumber

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        word_pages = [page.extract_words() for page in pdf.pages]
        sizes = [(float(page.width), float(page.height)) for page in pdf.pages]
    return layout_from_word_pages(word_pages, sizes)


def iter_lines(layout: dict) -> list[dict]:
    """All lines of the layout in reading order (page by page)."""
    return [line for page in layout.get("pages", []) for line in page.get("lines", [])]


def layout_page_texts(layout: dict) -> list[str]:
    """Plain text per page (lines joined), as the text-layout PM parsers expect."""
    return ["\n".join(ln["text"] for ln in page.get("lines", [])) for page in layout.get("pages", [])]


def layout_word_lines(layout: dict) -> list[list[list[tuple[str, float]]]]:
    """Per page, per line ``(word, x1)`` pairs, as the column-aware annual parsers expect."""
    return [
        [list(zip(ln["words"], ln.get("x1s") or [0.0] * len(ln["words"]), strict=True)) for ln in page.get("lines", [])]
        for page in layout.get("pages", [])
    ]


def normalise_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()
