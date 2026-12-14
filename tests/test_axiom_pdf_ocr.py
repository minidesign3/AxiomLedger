"""Tests for scanned-PDF OCR (Phase 5) and the NanoGPT client.

OCR replies are synthetic JSON (made-up PM, addresses, amounts); the only PDF
is a blank page generated in the test. No network calls, no real statements.
"""

from __future__ import annotations

import io
import json

import pytest

import axiom_nanogpt as ngpt
import axiom_pdf_ocr as ocr
import axiom_pdf_source as src


def _blank_pdf() -> bytes:
    """One-page PDF with a drawn line but no text layer (like a scan)."""
    content = "0 0 m 100 100 l S"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1000 1000] /Contents 4 0 R >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{obj}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def _chunk(text: str, y: float, x0: float, x1: float) -> dict:
    return {"text": text, "box_2d": [y, x0, y + 10, x1]}


_EXPENSE_CHUNKS = [
    _chunk("Acme Property Management", 20, 40, 300),
    _chunk("Property Expense Report", 40, 40, 300),
    _chunk("Trans. Date Ref. Description Amount", 60, 40, 600),
    _chunk("1 Test Street, Sampletown", 80, 40, 300),
    _chunk("1000001 05/09/2025 INV-1 Widget Electrical Ltd", 100, 40, 450),
    _chunk("-100.00", 101, 520, 600),  # slightly off baseline: still the same line
    _chunk("Appliance Repairs", 120, 40, 250),
    _chunk("-100.00", 120, 520, 600),
    _chunk("Property Total", 140, 40, 200),
    _chunk("-100.00", 140, 520, 600),
    _chunk("Report Total", 160, 40, 200),
    _chunk("-100.00", 160, 520, 600),
]


def _stub_source_deps(monkeypatch):
    monkeypatch.setattr(src, "classify_heading_match", lambda h, p, e=None: "guessed")
    monkeypatch.setattr("axiom_pm_statements._default_property_resolver", lambda a: "1 Test")


def test_parse_ocr_chunks_tolerates_fences_and_junk():
    raw = "```json\n" + json.dumps({"chunks": [_chunk("Rent  $1.00", 1, 2, 3), {"text": "no box"}, "x"]}) + "\n```"
    assert ocr.parse_ocr_chunks(raw) == [{"text": "Rent $1.00", "box_2d": [1.0, 2.0, 11.0, 3.0]}]
    assert ocr.parse_ocr_chunks(json.dumps([_chunk("A", 0, 0, 1)]))[0]["text"] == "A"
    assert ocr.parse_ocr_chunks("not json") == []


def test_chunks_to_words_keeps_right_edge_and_scales():
    words = ocr.chunks_to_words([_chunk("Council Rates", 100, 100, 400)], width=500.0, height=800.0)
    assert [w["text"] for w in words] == ["Council", "Rates"]
    assert words[0]["x0"] == pytest.approx(50.0) and words[-1]["x1"] == pytest.approx(200.0)
    assert words[0]["top"] == pytest.approx(80.0) and words[0]["bottom"] == pytest.approx(88.0)
    assert words[0]["x1"] < words[1]["x0"]


def test_ocr_expense_layout_parses_and_pins_rows(monkeypatch):
    _stub_source_deps(monkeypatch)
    layout = ocr.ocr_layout_from_pages([[]], [(1000.0, 1000.0)], {1: _EXPENSE_CHUNKS}, model="m")
    assert layout["ocr"] == {"model": "m", "pages": [1]} and layout["has_text"]
    source, df = src.source_from_layout(layout)
    assert len(df) == 1 and df.iloc[0]["Amount"] == -100.00
    row = source["rows"][0]
    assert row["ref"] == "P1·L5" and row["heading"] == "1 Test Street, Sampletown"
    assert source["checks"] and not source["failed_checks"] and source["ocr"]["model"] == "m"


def test_ocr_folio_amount_columns_come_from_chunk_right_edges(monkeypatch):
    _stub_source_deps(monkeypatch)
    chunks = [
        _chunk("Folio Summary", 20, 40, 200),
        _chunk("Account", 60, 40, 80), _chunk("Included Tax", 60, 350, 415),
        _chunk("Money Out", 60, 440, 491), _chunk("Money In", 60, 520, 566),
        _chunk("1 Test Street", 80, 40, 200),
        _chunk("Council Rates", 100, 40, 200), _chunk("$200.00", 100, 450, 491),
        _chunk("Rental Income", 120, 40, 200), _chunk("$1,000.00", 120, 500, 566),
    ]
    layout = ocr.ocr_layout_from_pages([[]], [(1000.0, 1000.0)], {1: chunks})
    _, df = src.source_from_layout(layout)
    amounts = sorted(df["Amount"].tolist())
    assert amounts == [-200.00, 1000.00]  # money out negative, money in positive


def test_ocr_pdf_layout_renders_only_textless_pages():
    sent: list[bytes] = []

    def fake_model(png: bytes) -> str:
        sent.append(png)
        return json.dumps({"chunks": _EXPENSE_CHUNKS[:2]})

    progress: list[tuple[int, int]] = []
    layout = ocr.ocr_pdf_layout(_blank_pdf(), fake_model, model="m", progress=lambda d, t: progress.append((d, t)))
    assert len(sent) == 1 and sent[0][:4] == b"\x89PNG" and progress == [(1, 1)]
    assert [ln["text"] for ln in layout["pages"][0]["lines"]] == ["Acme Property Management", "Property Expense Report"]


def test_ocr_source_saved_and_kept_on_forced_reread(monkeypatch, tmp_path):
    _stub_source_deps(monkeypatch)
    pdf = tmp_path / "scan.pdf"
    pdf.write_bytes(_blank_pdf())
    rec = {"name": "scan.pdf", "vault_path": str(pdf)}
    source, df = src.ocr_source(rec, pdf.read_bytes(), lambda png: json.dumps({"chunks": _EXPENSE_CHUNKS}), model="m")
    assert len(df) == 1 and source["ocr"]
    monkeypatch.setattr(src, "build_pdf_source", lambda *a, **k: pytest.fail("OCR must not be discarded"))
    again = src.load_or_build_source(rec, pdf.read_bytes(), force=True)
    assert again["ocr"]["model"] == "m" and len(again["rows"]) == 1
    md = src.sidecar_paths(str(pdf))[1].read_text(encoding="utf-8")
    assert "Read by OCR" in md


def test_ocr_refuses_pdf_with_text_everywhere(monkeypatch):
    monkeypatch.setattr(ocr, "render_page_png", lambda *a, **k: pytest.fail("should not render"))

    class _Page:
        width = height = 100.0

        def extract_words(self):
            return [{"text": "x", "x0": 0, "x1": 1, "top": 0, "bottom": 1}]

    class _Pdf:
        pages = [_Page()]

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr("pdfplumber.open", lambda *_: _Pdf())
    with pytest.raises(ValueError):
        ocr.ocr_pdf_layout(b"%PDF", lambda png: "{}")


def test_chat_image_json_payload_and_errors(monkeypatch):
    captured = {}

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(req, timeout=0):
        captured["url"] = req.full_url
        captured["auth"] = req.headers.get("Authorization")
        captured["body"] = json.loads(req.data)
        return _Resp(json.dumps({"choices": [{"message": {"content": '{"chunks": []}'}}]}).encode())

    monkeypatch.setattr(ngpt.urllib.request, "urlopen", fake_urlopen)
    out = ngpt.chat_image_json(b"img", "prompt", "k-123", model="google/gemini-4-hydrogen")
    assert out == '{"chunks": []}'
    assert captured["url"].endswith("/chat/completions") and captured["auth"] == "Bearer k-123"
    body = captured["body"]
    assert body["model"] == "google/gemini-4-hydrogen" and body["reasoning_effort"] == "low"
    assert body["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    ngpt.chat_image_json(b"img", "p", "k", model="deepseek/deepseek-v4.1-flash")
    assert "reasoning_effort" not in captured["body"]
    with pytest.raises(ngpt.NanoGPTError):
        ngpt.chat_image_json(b"img", "p", "")


def test_nanogpt_key_private_file(tmp_path, monkeypatch):
    import stat

    from axiom_secrets import load_nanogpt_key, save_nanogpt_key

    monkeypatch.setenv("AXIOM_SECRETS_DIR", str(tmp_path / "s"))
    monkeypatch.delenv("NANOGPT_API_KEY", raising=False)
    assert load_nanogpt_key() == ""
    save_nanogpt_key(" abc ")
    assert load_nanogpt_key() == "abc"
    assert stat.S_IMODE((tmp_path / "s" / "nanogpt_api_key").stat().st_mode) == 0o600
    monkeypatch.setenv("NANOGPT_API_KEY", "env")
    assert load_nanogpt_key() == "env"
    save_nanogpt_key("")
    monkeypatch.delenv("NANOGPT_API_KEY")
    assert load_nanogpt_key() == ""
