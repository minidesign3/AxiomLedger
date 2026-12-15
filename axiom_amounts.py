"""
axiom_amounts
=============

Strict money parsing. A value is either read exactly or reported as
unreadable — it is never "cleaned up" into a different number. (The old reader
stripped every non-digit character, so ``1,234.5O`` (letter O) became
``1234.5`` and ``1.234,56`` became ``1.23456``.)

Accepted forms (whitespace and currency markers are ignored)::

    1234.56   1,234.56   -1,234.56   $1,234.56   -$12.50   $-12.50
    (45.00)   45.00-     12.50 DR    12.50 CR    NZ$ 1,000  USD 99.99

Blank / ``-`` / NaN mean "no amount" (0.0). Every amount is rounded to whole
cents so sums are exact to the cent.
"""

from __future__ import annotations

import math
import re
from decimal import ROUND_HALF_UP, Decimal

import pandas as pd

_CURRENCY_RE = re.compile(r"(?i)\b(?:nzd|usd|aud|gbp|eur)\b|nz\$|us\$|a\$|[$€£]")
_NUMBER_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$|^[+-]?\.\d+$")
_CENT = Decimal("0.01")
_BLANKS = {"", "-", "--", "nan", "none", "null", "n/a", "na"}
# DataFrame.attrs keys set by ``normalize_financial_dataframe`` (read right after normalising)
AMOUNT_ISSUES_ATTR = "amount_issues"
BALANCES_ATTR = "balances"
SKIPPED_ROWS_ATTR = "skipped_rows"
_BALANCE_HEADERS = ("balance", "running balance", "closing balance", "account balance", "bal")


def _header_words(col: object) -> list[str]:
    """Lower-case words of a column header ("Debit_1" -> ["debit", "1"])."""
    return re.findall(r"[a-z0-9]+", str(col).lower())


def _contains_phrase(words: list[str], phrase: str) -> bool:
    target = phrase.split()
    return any(words[i : i + len(target)] == target for i in range(len(words) - len(target) + 1))


def find_balance_column(columns: list[object]) -> object | None:
    """The running-balance column of a bank export ("Balance", "Running Balance (NZD)")."""
    for col in columns:
        if " ".join(_header_words(col)) in _BALANCE_HEADERS:
            return col
    for col in columns:
        words = _header_words(col)
        if "balance" in words and not {"opening", "available"} & set(words):
            return col
    return None


def to_cents(value: float | str) -> float:
    """Round to whole cents, half away from zero like a bank (2.675 -> 2.68, -0.005 -> -0.01).

    Goes through the shortest decimal text of the value, so binary float noise
    (0.1 + 0.2, 2.675 stored as 2.67499…) can't tip the rounding.
    """
    cents = Decimal(value if isinstance(value, str) else repr(float(value))).quantize(_CENT, ROUND_HALF_UP)
    return float(cents) + 0.0


def parse_amount(value: object) -> float | None:
    """Exact amount, ``0.0`` for blank, ``None`` when the text isn't a clean number."""
    if value is None:
        return 0.0
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if math.isnan(float(value)):
            return 0.0
        return to_cents(value) if math.isfinite(float(value)) else None
    try:
        if pd.isna(value):
            return 0.0
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    if text.lower() in _BLANKS:
        return 0.0
    negative = False
    upper = text.upper()
    if upper.endswith("DR") or upper.endswith("CR"):
        negative = upper.endswith("DR")
        text = text[:-2].strip()
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1].strip()
    elif text.endswith("-"):
        negative, text = True, text[:-1].strip()
    text = _CURRENCY_RE.sub("", text).replace(" ", "")
    if not text or not _NUMBER_RE.match(text):
        return None
    number = to_cents(text.replace(",", ""))  # exact: rounded from the digits as written
    return -abs(number) + 0.0 if negative else number


def amount_issues(series: pd.Series) -> list[tuple[object, str]]:
    """``(index, original text)`` for every value :func:`parse_amount` can't read."""
    return [(idx, str(val).strip()) for idx, val in series.items() if parse_amount(val) is None]
