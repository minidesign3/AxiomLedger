#!/usr/bin/env python3
"""
Sanitize a PDF statement into a safe golden-test fixture (offline, deterministic).

The layout is rebuilt word by word at the original positions (amounts keep
their right edge, so column-based parsers still read them correctly):

* **kept**: amounts, dates, percentages, layout words (Date, Amount, Total,
  Property Expense Report, month names … see ``KEEP_WORDS``), and words you pass
  with ``--keep``;
* **replaced** with a same-length pseudonym: every other word (names, payees,
  addresses, references);
* **masked**: account / transaction numbers keep their length and format but
  get different digits (the bank prefix of an NZ account number is kept).

Amounts and dates are kept on purpose — the golden test checks them against the
statement's own totals. Output: ``fixtures/sanitized_<name>.pdf``. Review the
printed list of kept words before using the file; then add it with
``python scripts/golden.py --add``.
"""

from __future__ import annotations

import hashlib
import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from axiom_fixture_pdf import Word, write_pdf  # noqa: E402

KEEP_WORDS = {
    w.lower() for w in """
    date dates amount amounts description details reference ref ref. particulars code balance opening closing total
    totals subtotal property properties report expense expenses statement summary year month end rent fees fee gst
    tax invoices invoice payments payment net intro. intro funds t. reimburse money in out included income position
    financial folio account accounts transactions transaction between and from to from: to: owner owner: page of
    trans. trans creditor creditor: tenancy portion management item breakdown for all debit credit deposit deposits
    withdrawal withdrawals interest the a at on by no number type analysis other party memo payee balance: total:
    year/month / - $ # analysis general portfolio subtotal: net: account: statement: period invoice: ltd limited
    jan feb mar apr may jun jul aug sep sept oct nov dec january february march april june july august september
    october november december
    """.split()
}
_AMOUNT = re.compile(r"^\(?-?\$?-?[\d,]*\d(\.\d+)?\)?-?%?$")
_MONEY = re.compile(r"^\(?-?\$?-?[\d,]*\d\.\d{2}\)?-?$|^\$")
_DATE = re.compile(r"^\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}$")
_NZ_ACCT = re.compile(r"^(\d{2})([- ])(\d{4})\2(\d{6,8})\2(\d{2,3})$")
_LONG_ID = re.compile(r"^\d{5,}$")
_EDGE = re.compile(r"^([\(\[\"']*)(.*?)([\)\]\"'.,:;]*)$")


def _digits(seed: str, n: int) -> str:
    out = ""
    counter = 0
    while len(out) < n:
        out += "".join(c for c in hashlib.sha256(f"{seed}{counter}".encode()).hexdigest() if c.isdigit())
        counter += 1
    return out[:n]


def _pseudonym(word: str) -> str:
    """Same length and capitalisation, deterministic letters (digits/punctuation kept)."""
    letters = "abcdefghijklmnopqrstuvwxyz"
    h = hashlib.sha256(word.lower().encode()).digest()
    out = []
    for i, ch in enumerate(word):
        if ch.isalpha():
            new = letters[h[i % len(h)] % 26]
            out.append(new.upper() if ch.isupper() else new)
        else:
            out.append(ch)
    return "".join(out)


def sanitize_word(text: str, keep: set[str]) -> tuple[str, str]:
    """(new text, 'kept'|'masked'|'replaced')."""
    m = _NZ_ACCT.match(text)
    if m:
        bank, sep = m.group(1), m.group(2)
        rest = _digits(text, 4 + len(m.group(4)) + len(m.group(5)))
        return sep.join([bank, rest[:4], rest[4:4 + len(m.group(4))], rest[4 + len(m.group(4)):]]), "masked"
    if _LONG_ID.match(text):
        return _digits(text, len(text)), "masked"
    if _AMOUNT.match(text) or _DATE.match(text):
        return text, "kept"
    lead, core, trail = _EDGE.match(text).groups()
    if core.lower() in KEEP_WORDS or core.lower() in keep or text.lower() in KEEP_WORDS:
        return text, "kept"
    return lead + _pseudonym(core) + trail, "replaced"


def sanitize_pdf_bytes(data: bytes, keep: set[str] | None = None) -> tuple[bytes, dict]:
    import pdfplumber

    keep = {k.lower() for k in (keep or set())}
    pages, kept_words, stats = [], set(), {"kept": 0, "masked": 0, "replaced": 0}
    size = (595.0, 842.0)
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            size = (float(page.width), float(page.height))
            cleaned = []
            for w in page.extract_words(extra_attrs=["size"]):
                new, kind = sanitize_word(w["text"], keep)
                stats[kind] += 1
                if kind == "kept" and not _AMOUNT.match(new) and not _DATE.match(new):
                    kept_words.add(new)
                cleaned.append({**w, "text": new})
            pages.append(_runs(cleaned))
    return write_pdf(pages, page_size=size), {**stats, "kept_words": sorted(kept_words)}


def _runs(words: list[dict]) -> list[Word]:
    """Rebuild lines: neighbouring text words become one run with real spaces (as in the
    original), amounts are placed on their own at their original right edge."""
    out: list[Word] = []
    lines: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (round(w["top"]), w["x0"])):
        if lines and abs(lines[-1][0]["top"] - w["top"]) <= 2.0:
            lines[-1].append(w)
        else:
            lines.append([w])
    for line in lines:
        run: list[dict] = []
        for w in sorted(line, key=lambda w: w["x0"]):
            size = round(float(w.get("size") or 9.0), 1)
            if run and w["x0"] - run[-1]["x1"] > 3 * size * 0.278:  # wider than a space: a new column
                out.extend(_flush(run))
                run = []
            run.append(w)
        out.extend(_flush(run))
    return out


def _flush(run: list[dict]) -> list[Word]:
    """One run of words; ending in an amount -> keep that amount's right edge (column parsers)."""
    if not run:
        return []
    size = round(float(run[0].get("size") or 9.0), 1)
    text = " ".join(w["text"] for w in run)
    if _MONEY.match(run[-1]["text"]):
        return [Word(text, float(run[-1]["x1"]), float(run[0]["top"]), "right", size)]
    return [Word(text, float(run[0]["x0"]), float(run[0]["top"]), "left", size)]


def sanitize_pdf_file(path: Path, output_dir: Path | None = None, keep: set[str] | None = None) -> Path:
    out_dir = output_dir or (ROOT / "fixtures")
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"sanitized_{path.stem}.pdf"
    clean, stats = sanitize_pdf_bytes(path.read_bytes(), keep)
    out.write_bytes(clean)
    print(f"Wrote {out}  (kept {stats['kept']}, replaced {stats['replaced']}, masked {stats['masked']} words)")
    print("Kept words (check none of these is a name or address; pass --keep for layout words that were replaced):")
    print("  " + ", ".join(stats["kept_words"]))
    return out
