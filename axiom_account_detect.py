"""
axiom_account_detect
====================

Which bank account a statement belongs to, read from the file name and the top
of the file (CSV preamble lines / first PDF page). Used to label imports
("ASB 12-3011-0123456-50") and so overlap checks only compare statements of the
same account.

Only separated account numbers are recognised (``12-3456-0123456-00`` or with
spaces) — never a bare run of digits, which could be a transaction id.
"""

from __future__ import annotations

import io
import re

from axiom_core import infer_nz_bank_from_account

_NZ_RE = re.compile(r"(?<!\d)(\d{2})[-\s](\d{4})[-\s](\d{6,8})[-\s](\d{2,3})(?!\d)")
_ASB_RE = re.compile(r"Bank\s*(\d{2})\s*;\s*Branch\s*(\d{4})\s*;\s*Account\s*(\d{6,8})\s*-\s*(\d{2,3})", re.I)
_MASKED_RE = re.compile(
    r"(?i)\b(?:account|acct|card)\b[^\n\d]{0,30}?(?:ending(?:\s+in)?|no\.?|number|#)?[\s:]*[x*•.\-\s]{2,}(\d{4})\b"
)


def _nz_label(parts: tuple[str, ...]) -> str:
    number = "-".join(parts)
    bank = infer_nz_bank_from_account(number)
    return f"{bank} {number}".strip()


def detect_account(file_name: str, head_text: str = "") -> str:
    """Account label from the file name or the first lines of the file ('' if none found)."""
    for source in (file_name or "", (head_text or "")[:4000]):
        m = _ASB_RE.search(source) or _NZ_RE.search(source)
        if m:
            return _nz_label(m.groups())
    m = _MASKED_RE.search((head_text or "")[:4000])
    return f"Account ending {m.group(1)}" if m else ""


def head_text(bucket: str, data: bytes) -> str:
    """Text where an account number usually appears: CSV preamble, first PDF page."""
    try:
        if bucket == "csv":
            text = data[:4000].decode("utf-8-sig", errors="replace")
            return "\n".join(text.splitlines()[:8])
        if bucket == "pdf":
            import pdfplumber

            with pdfplumber.open(io.BytesIO(data)) as pdf:
                return (pdf.pages[0].extract_text() or "") if pdf.pages else ""
    except Exception:
        return ""
    return ""


def account_key(label: str) -> str:
    """Comparable form: the digits of an NZ number, or the last 4 digits of a masked one."""
    digits = re.sub(r"\D", "", label or "")
    return digits if len(digits) >= 13 else digits[-4:]


def same_account(a: str, b: str) -> bool:
    """False only when both accounts are known and differ (unknown never rules a match out)."""
    ka, kb = account_key(a), account_key(b)
    return not ka or not kb or ka == kb
