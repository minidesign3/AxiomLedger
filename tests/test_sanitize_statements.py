"""Sanitizing statements into fixtures: private text goes, figures and layout stay verifiable."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pdfplumber
import pytest

from axiom_golden import CASES_DIR, case_meta, summarize_file

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import sanitize_fixture  # noqa: E402
import sanitize_pdf  # noqa: E402

PDF_CASES = sorted(p for p in CASES_DIR.iterdir() if (p / "input.pdf").is_file() and p.name.startswith("pm_"))
_FIGURES = ("status", "rows", "money_in", "money_out", "net", "first_date", "last_date", "method")


@pytest.mark.parametrize("case", PDF_CASES, ids=[c.name for c in PDF_CASES])
def test_sanitized_pdf_imports_with_identical_figures(case):
    name = case_meta(case)["file_name"]
    clean, stats = sanitize_pdf.sanitize_pdf_bytes((case / "input.pdf").read_bytes())
    expected = json.loads((case / "expected.json").read_text(encoding="utf-8"))
    got = summarize_file(clean, name)
    assert {k: got[k] for k in _FIGURES} == {k: expected[k] for k in _FIGURES}
    assert [(c["source"], c["imported"], c["ok"]) for c in got["checks"]] == \
           [(c["source"], c["imported"], c["ok"]) for c in expected["checks"]]
    assert stats["replaced"] > 0


def test_private_words_are_gone_but_layout_words_stay():
    clean, _ = sanitize_pdf.sanitize_pdf_bytes((CASES_DIR / "pm_expense_report_pdf" / "input.pdf").read_bytes())
    with pdfplumber.open(io.BytesIO(clean)) as pdf:
        text = "\n".join(p.extract_text() or "" for p in pdf.pages)
    for private in ("Widget", "Sampletown", "Handy", "Acme", "Sample Owner"):
        assert private not in text
    for layout in ("Property Expense Report", "Property Total", "Report Total", "-1,835.56"):
        assert layout in text


@pytest.mark.parametrize(
    ("word", "kind"),
    [("-1,234.56", "kept"), ("$5,000.00", "kept"), ("31/03/2026", "kept"), ("Owner:", "kept"), ("Total", "kept"),
     ("Sampletown,", "replaced"), ("1000001", "masked"), ("12-3011-0123456-50", "masked")],
)
def test_word_rules(word, kind):
    new, got = sanitize_pdf.sanitize_word(word, set())
    assert got == kind
    assert len(new) == len(word)
    if word == "12-3011-0123456-50":
        assert new.startswith("12-") and new != word and new.count("-") == 3
    if word == "Sampletown,":
        assert new.endswith(",") and new[0].isupper() and new != word


def test_csv_sanitizer_masks_account_numbers_and_keeps_figures():
    case = CASES_DIR / "bank_asb_csv_typed_balances"
    raw = (case / "input.csv").read_text(encoding="utf-8")
    clean = sanitize_fixture.sanitize_csv_text(raw, sanitize_fixture.DeterministicMasker())
    assert "0123456" not in clean and "Branch 3011" not in clean
    assert "Bank 12; Branch 9999; Account 9900001-00" in clean
    meta = case_meta(case)
    got = summarize_file(clean.encode("utf-8"), "export.csv", meta["statement_balances"])
    expected = json.loads((case / "expected.json").read_text(encoding="utf-8"))
    assert {k: got[k] for k in _FIGURES} == {k: expected[k] for k in _FIGURES}
    text = sanitize_fixture.DeterministicMasker().scrub_inline_text("Pay 03-0123-0456789-00 now")
    assert "0456789" not in text and text.startswith("Pay 03-9999-")
