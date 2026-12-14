"""Tests for the PDF Source View pipeline (layout -> provenance -> markdown).

Pages are synthetic word lists built from made-up statement text (fake PM,
addresses and amounts). No real PDFs are opened.
"""

from __future__ import annotations

import json

import axiom_pdf_source as src
import axiom_pm_annual as annual
import axiom_pm_statements as pm
from axiom_pdf_layout import amount_values, layout_from_word_pages
from axiom_pdf_markdown import render_source_markdown

_EXPENSE = """Acme Property Management
Property Expense Report
Trans. Date Ref. Description Amount
1 Test Street, Sampletown
1000001 05/09/2025 INV-1 Widget Electrical Ltd -100.00
Appliance Repairs -100.00
Property Total -100.00
2 Example Road, Sampletown
1000002 22/01/2026 J-5 Handy Fix Ltd -1,234.56
Maintenance -1,234.56
Property Total -1,234.56
Report Total -1,334.56"""

_SUMMARY = """Year End Summary
Property
1 Test Street, Sampletown
Year / Month Rent Intro. Funds T. Reimburse Fees GST Invoices Payments Net
2025 Sep 1,000.00 0.00 40.00 70.00 10.50 100.00 859.50 0.00
Totals $1,000.00 $0.00 $40.00 $70.00 $10.50 $100.00 $859.50 $0.00"""


def _words(text: str) -> list[dict]:
    out = []
    for row, line in enumerate(text.splitlines()):
        x = 40.0
        for word in line.split():
            out.append({"text": word, "x0": x, "x1": x + 6 * len(word), "top": 20.0 + row * 14, "bottom": 30.0 + row * 14})
            x += 6 * len(word) + 4
    return out


def _resolver(address: str) -> str:
    return {"1 Test Street, Sampletown": "1 Test", "2 Example Road, Sampletown": "Unassigned"}.get(address, "Unassigned")


def _classify(heading, prop, entity=None):
    return "none" if prop == "Unassigned" else "guessed"


def _source_for(text: str, parse, monkeypatch):
    monkeypatch.setattr(src, "classify_heading_match", _classify)
    recorder = src.RecordingResolver(_resolver)
    df = parse([text], recorder)
    layout = layout_from_word_pages([_words(text)], [(600.0, 800.0)])
    return df, src.assemble_source(layout, df, recorder.calls)


def test_layout_refs_bbox_and_amounts():
    layout = layout_from_word_pages([_words("Hello world\nRent $1,200.00 (5.00)")])
    lines = layout["pages"][0]["lines"]
    assert [ln["ref"] for ln in lines] == ["P1·L1", "P1·L2"]
    assert lines[1]["bbox"][0] == 40.0 and layout["has_text"]
    assert amount_values(lines[1]["words"]) == {1200.0, 5.0}
    assert layout_from_word_pages([[]])["has_text"] is False


def test_expense_rows_pinned_to_lines_and_headings(monkeypatch):
    df, source = _source_for(_EXPENSE, pm.parse_expense_report_pages, monkeypatch)
    assert len(df) == 2
    first, second = source["rows"]
    assert first["ref"] == "P1·L5" and first["heading"] == "1 Test Street, Sampletown"
    assert first["method"] == "guessed" and first["page"] == 1 and first["bbox"]
    assert second["ref"] == "P1·L9" and second["method"] == "none"
    assert {h["ref"] for h in source["headings"]} == {"P1·L4", "P1·L8"}
    assert source["recognised"] and source["layout_name"] == "PM Expense Report"
    assert source["checks"] and not source["failed_checks"]


def test_year_end_summary_rows_share_month_line(monkeypatch):
    df, source = _source_for(_SUMMARY, pm.parse_year_end_summary_pages, monkeypatch)
    assert len(df) == 4  # Rent, T. Reimburse, Fees, GST
    assert {r["ref"] for r in source["rows"]} == {"P1·L5"}
    assert all(r["heading"] == "1 Test Street, Sampletown" for r in source["rows"])


def test_folio_general_section_is_not_attributed_to_previous_heading(monkeypatch):
    monkeypatch.setattr(src, "classify_heading_match", lambda h, p, e=None: "exact")
    header = [("Account", 80), ("Included", 380), ("Tax", 415), ("Money", 470), ("Out", 491), ("Money", 550), ("In", 566)]
    lines = [
        [("Folio", 60), ("Summary", 90)],
        header,
        [("1", 60), ("Test", 70), ("Street", 90)],
        [("Council", 60), ("Rates", 90), ("$200.00", 491)],
        [("$200.00", 491), ("$0.00", 566)],
        [("Subtotal", 60)],
        [("Account", 60), ("Transactions", 90)],
        [("Tenant", 60), ("Contribution", 90), ("$100.00", 566)],
    ]
    word_page = [
        {"text": t, "x0": x1 - 20, "x1": x1, "top": 20.0 + i * 14, "bottom": 30.0 + i * 14}
        for i, line in enumerate(lines)
        for t, x1 in line
    ]
    recorder = src.RecordingResolver(lambda a: "1 Test")
    df = annual.parse_folio_summary([lines], recorder)
    source = src.assemble_source(layout_from_word_pages([word_page]), df, recorder.calls)
    by_prop = {r["property"]: r for r in source["rows"]}
    assert by_prop["1 Test"]["heading"] == "1 Test Street" and by_prop["1 Test"]["method"] == "exact"
    assert by_prop["General / Portfolio"]["heading"] == "" and by_prop["General / Portfolio"]["method"] == "layout"


def test_align_and_apply_heading_property(monkeypatch):
    df, source = _source_for(_EXPENSE, pm.parse_expense_report_pages, monkeypatch)
    shuffled = df.iloc[::-1].reset_index(drop=True)
    aligned = src.align_source_rows(shuffled, source)
    assert [a["ref"] for a in aligned] == ["P1·L9", "P1·L5"]
    edited = shuffled.copy()
    edited.loc[0, "Description"] = "user edited"
    assert src.align_source_rows(edited, source)[0] is None
    out, n = src.apply_heading_property(shuffled, source, "2 example road,  sampletown", "2 Example")
    assert n == 1 and out.loc[0, "Property"] == "2 Example" and out.loc[1, "Property"] == "1 Test"


def test_markdown_lists_headings_and_lines(monkeypatch):
    _, source = _source_for(_EXPENSE, pm.parse_expense_report_pages, monkeypatch)
    md = render_source_markdown(source, "stmt.pdf")
    assert "# PDF Source Extract: stmt.pdf" in md
    assert "| 1 Test Street, Sampletown | P1·L4 | 1 Test | 🟡 guessed — confirm | 1 |" in md
    assert "| P1·L5 |" in md and "Row 1: -100.00 → 1 Test" in md
    assert "✅" in md


def test_sidecar_cache_roundtrip(monkeypatch, tmp_path):
    pdf_path = tmp_path / "stmt.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake")
    calls = []

    def fake_build(pdf_bytes, entity=None):
        calls.append(1)
        return {"version": src.SOURCE_VERSION, "recognised": False, "pages": [], "headings": [], "rows": [], "has_text": False}

    monkeypatch.setattr(src, "build_pdf_source", fake_build)
    rec = {"name": "stmt.pdf", "vault_path": str(pdf_path)}
    src.load_or_build_source(rec, b"", entity="E")
    json_path, md_path = src.sidecar_paths(str(pdf_path))
    assert json_path.name == ".stmt.pdf.source.json" and md_path.is_file()
    assert json.loads(json_path.read_text())["version"] == src.SOURCE_VERSION
    src.load_or_build_source(rec, b"", entity="E")
    assert len(calls) == 1  # served from the sidecar
    src.load_or_build_source(rec, b"", entity="E", force=True)
    assert len(calls) == 2
    src.delete_sidecars(str(pdf_path))
    assert not json_path.exists() and not md_path.exists()


def test_confirmed_heading_wins_in_default_resolver(monkeypatch):
    import axiom_pdf_headings as headings

    store: dict = {}
    monkeypatch.setattr("axiom_memory._load_memory_store", lambda: store)
    monkeypatch.setattr("axiom_memory._save_memory_store", lambda s=None: None)
    monkeypatch.setattr(headings, "_entity", lambda e=None: "E")
    headings.confirm_heading_property("9 Sample Way,  Weymouth", "9 Sample")
    assert headings.lookup_confirmed_heading("9 sample way, weymouth") == "9 Sample"
    assert pm._default_property_resolver("9 Sample Way, Weymouth") == "9 Sample"
    assert headings.classify_heading_match("9 Sample Way, Weymouth", "9 Sample") == "confirmed"
    assert headings.classify_heading_match("Nowhere", "Unassigned") == "none"


def test_sidecar_rebuilt_when_pdf_is_newer(monkeypatch, tmp_path):
    import os

    pdf_path = tmp_path / "stmt.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake")
    calls = []
    monkeypatch.setattr(
        src, "build_pdf_source",
        lambda b, entity=None: calls.append(1) or {"version": src.SOURCE_VERSION, "pages": [], "headings": [], "rows": []},
    )
    rec = {"name": "stmt.pdf", "vault_path": str(pdf_path)}
    src.load_or_build_source(rec, b"")
    json_path, _ = src.sidecar_paths(str(pdf_path))
    old = json_path.stat().st_mtime - 100
    os.utime(json_path, (old, old))
    src.load_or_build_source(rec, b"")
    assert len(calls) == 2


def test_exact_match_needs_whole_words(monkeypatch):
    import axiom_pdf_headings as headings

    monkeypatch.setattr(headings, "lookup_confirmed_heading", lambda h, e=None: None)
    monkeypatch.setattr(headings, "_configured_aliases", lambda p, e=None: ["16d"])
    assert headings.classify_heading_match("1 Test Street, Sampletown", "1 Test") == "exact"
    assert headings.classify_heading_match("11 Test Street, Sampletown", "1 Test") == "guessed"
    assert headings.classify_heading_match("Unit 16D, 3 Sample St", "1 Test") == "alias"
    assert headings.classify_heading_match("Unit 116D, 3 Sample St", "1 Test") == "guessed"
