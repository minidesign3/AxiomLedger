"""
axiom_nanogpt
=============

Minimal NanoGPT client (OpenAI-compatible ``/chat/completions``) used for
vision OCR of scanned PDF pages.

Default model is **Gemini 4 Hydrogen** (``google/gemini-4-hydrogen``): vision +
structured output + native document understanding, run with low reasoning
effort to keep per-page cost down. ``deepseek/deepseek-v4.1-flash`` is offered as
a much cheaper alternative, but NanoGPT lists it as a rate-limited beta "for
testing rather than production use", so it is not the default.

Network I/O goes through ``urllib`` so tests monkeypatch ``urlopen``.
"""

from __future__ import annotations

import base64
import json
import urllib.request

NANOGPT_BASE_URL = "https://nano-gpt.com/api/v1"
DEFAULT_PDF_OCR_MODEL = "google/gemini-4-hydrogen"
PDF_OCR_MODEL_OPTIONS = {
    "google/gemini-4-hydrogen": "Gemini 4 Hydrogen — recommended (accurate layout, ~$0.02–0.05/page)",
    "deepseek/deepseek-v4.1-flash": "DeepSeek V4.1 Flash — cheapest, rate-limited beta",
}
_STORE_MODEL_KEY = "pdf_ocr_model"


class NanoGPTError(RuntimeError):
    pass


def get_pdf_ocr_model() -> str:
    try:
        from axiom_memory import _load_memory_store

        model = str(_load_memory_store().get(_STORE_MODEL_KEY) or "").strip()
    except Exception:
        model = ""
    return model if model in PDF_OCR_MODEL_OPTIONS else DEFAULT_PDF_OCR_MODEL


def set_pdf_ocr_model(model: str) -> None:
    from axiom_memory import _load_memory_store, _save_memory_store

    if model in PDF_OCR_MODEL_OPTIONS:
        store = _load_memory_store()
        store[_STORE_MODEL_KEY] = model
        _save_memory_store(store)


def _payload(image_bytes: bytes, mime: str, prompt: str, model: str) -> dict:
    data_url = f"data:{mime};base64,{base64.b64encode(image_bytes).decode('ascii')}"
    payload: dict = {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
    }
    if model.startswith("google/"):
        # Gemini 4 models think by default (high); OCR doesn't need deep reasoning.
        payload["reasoning_effort"] = "low"
    return payload


def chat_image_json(
    image_bytes: bytes,
    prompt: str,
    api_key: str,
    model: str = DEFAULT_PDF_OCR_MODEL,
    mime: str = "image/png",
    timeout: float = 180.0,
) -> str:
    """Send one image + prompt; return the model's text reply (expected to be JSON)."""
    if not (api_key or "").strip():
        raise NanoGPTError("NanoGPT API key is not set.")
    request = urllib.request.Request(
        f"{NANOGPT_BASE_URL}/chat/completions",
        data=json.dumps(_payload(image_bytes, mime, prompt, model)).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key.strip()}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
    except Exception as exc:
        raise NanoGPTError(f"NanoGPT request failed: {str(exc)[:160]}") from exc
    try:
        return str(body["choices"][0]["message"]["content"] or "")
    except (KeyError, IndexError, TypeError) as exc:
        raise NanoGPTError(f"Unexpected NanoGPT response: {str(body)[:160]}") from exc
