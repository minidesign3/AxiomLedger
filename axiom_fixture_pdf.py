"""
axiom_fixture_pdf
=================

Tiny, dependency-free PDF writer for **test fixtures only** (golden statements,
randomised statements, sanitized copies of real statements).

Words are placed at exact positions in Helvetica (one of the PDF standard
fonts, so pdfplumber/pdfminer know its widths). A word can be left-aligned at
``x`` or right-aligned so it *ends* at ``x`` — statement amounts are
right-aligned and the annual PM parsers decide money in/out from the right edge.

    page = text_page(["Property Expense Report", "1000001 05/09/2025 INV-1 Fix -100.00"])
    pdf_bytes = write_pdf([page])

The output goes through exactly the same pdfplumber reading as a real upload.
"""

from __future__ import annotations

from dataclasses import dataclass

from pdfminer.fontmetrics import FONT_METRICS

_WIDTHS = FONT_METRICS["Helvetica"][1]
A4 = (595.0, 842.0)


@dataclass(frozen=True)
class Word:
    text: str
    x: float  # left edge, or right edge when align == "right"
    top: float  # distance from the top of the page
    align: str = "left"
    size: float = 9.0


def text_width(text: str, size: float = 9.0) -> float:
    return sum(_WIDTHS.get(ch, 556) for ch in text) * size / 1000.0


def text_page(lines: list[str], x: float = 40.0, top: float = 50.0, step: float = 13.0, size: float = 9.0) -> list[Word]:
    """One left-aligned run per line (spaces kept, so pdfplumber splits words as in a real PDF)."""
    return [Word(line, x, top + i * step, "left", size) for i, line in enumerate(lines)]


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _content(words: list[Word], page_h: float) -> bytes:
    parts = []
    for w in words:
        if not w.text:
            continue
        x0 = w.x - text_width(w.text, w.size) if w.align == "right" else w.x
        baseline = page_h - w.top - w.size * 0.8
        parts.append(f"BT /F1 {w.size:g} Tf 1 0 0 1 {x0:.3f} {baseline:.3f} Tm ({_escape(w.text)}) Tj ET")
    return "\n".join(parts).encode("latin-1", errors="replace")


def write_pdf(pages: list[list[Word]], page_size: tuple[float, float] = A4) -> bytes:
    """A valid PDF with one page per word list (Helvetica, WinAnsi)."""
    width, height = page_size
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    pages_id = len(objects) + 1 + 2 * len(pages)  # reserved after page + content objects
    kids = []
    for words in pages:
        stream = _content(words, height)
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        kids.append(add(
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {width:g} {height:g}] "
            f"/Contents {content} 0 R /Resources << /Font << /F1 {font} 0 R >> >> >>".encode()
        ))
    add(f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode())
    catalog = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode())

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for num, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{num} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{off:010d} 00000 n \n".encode() for off in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
