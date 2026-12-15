"""
axiom_golden
============

Golden statements: real-shaped files with a **known-correct result**, checked on
every test run (and in CI) so a code change can never silently change figures.

Each case is a folder in ``fixtures/sanitized_golden/<case>/``::

    input.csv | input.pdf | input.xlsx   the statement (synthetic or sanitized)
    case.json   {"file_name": "...", "description": "...", "origin": "synthetic|sanitized",
                 "statement_balances": {...}, "jurisdiction": "NZ|US"}   (all optional)
    expected.json   what the import must produce (written by scripts/golden.py)

:func:`run_case` pushes the file through the same reading, normalising and
verification as an upload (properties are left Unassigned and coding rules are
not applied, so results don't depend on the user's settings) and returns a
summary: rows, money in/out, net, status, every check, the account, and a
digest of every row. :func:`compare` lists differences in plain words.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path

import pandas as pd

from axiom_core import UNASSIGNED_PROPERTY

ROOT = Path(__file__).resolve().parent
CASES_DIR = ROOT / "fixtures" / "sanitized_golden"
_INPUT_NAMES = ("input.csv", "input.pdf", "input.xlsx", "input.tsv")
_BUCKETS = {".csv": "csv", ".pdf": "pdf", ".xlsx": "other", ".tsv": "other"}


@contextlib.contextmanager
def deterministic() -> Iterator[None]:
    """Property detection off (it reads the user's settings) for repeatable results."""
    import axiom_dataframe
    import axiom_pm_annual
    import axiom_pm_statements

    patches = [(axiom_dataframe, "detect_property_from_text", lambda *a, **k: UNASSIGNED_PROPERTY),
               (axiom_pm_statements, "_default_property_resolver", lambda *a, **k: UNASSIGNED_PROPERTY),
               (axiom_pm_annual, "_default_property_resolver", lambda *a, **k: UNASSIGNED_PROPERTY)]
    saved = [(mod, name, getattr(mod, name)) for mod, name, _ in patches]
    try:
        for mod, name, value in patches:
            setattr(mod, name, value)
        yield
    finally:
        for mod, name, value in saved:
            setattr(mod, name, value)


def case_input(case_dir: Path) -> Path:
    for name in _INPUT_NAMES:
        if (case_dir / name).is_file():
            return case_dir / name
    raise FileNotFoundError(f"No input.* file in {case_dir}")


def case_meta(case_dir: Path) -> dict:
    path = case_dir / "case.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def list_cases() -> list[Path]:
    return sorted(p for p in CASES_DIR.iterdir() if p.is_dir()) if CASES_DIR.is_dir() else []


def _row_digest(df: pd.DataFrame) -> str:
    lines = [f"{d}|{float(a):.2f}|{s}" for d, a, s in zip(df["Date"], df["Amount"], df["Description"], strict=True)]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()[:16]


def summarize_file(
    data: bytes, file_name: str, statement_balances: dict | None = None, jurisdiction: str = "NZ"
) -> dict:
    """Read + verify one statement exactly like an upload; return its summary."""
    from axiom_account_detect import detect_account, head_text
    from axiom_verify import apply_statement_balances
    from axiom_verify_run import parse_original, proof_for_parsed

    bucket = _BUCKETS[Path(file_name).suffix.lower()]
    with deterministic():
        raw, norm = parse_original(bucket, file_name, data)
        proof = proof_for_parsed(bucket, raw, norm, jurisdiction=jurisdiction)
    if proof is not None and statement_balances:
        proof = apply_statement_balances(proof, statement_balances["opening"], statement_balances["closing"])
    if proof is None:
        return {"rows": 0, "status": "no_rows", "account": detect_account(file_name, head_text(bucket, data))}
    return {
        "source": proof["source"],
        "status": proof["status"],
        "method": proof["method"],
        "rows": proof["rows"],
        "money_in": proof["money_in"],
        "money_out": proof["money_out"],
        "net": proof["net"],
        "first_date": proof["first_date"],
        "last_date": proof["last_date"],
        "opening": proof["opening"],
        "closing": proof["closing"],
        "account": detect_account(file_name, head_text(bucket, data)),
        "checks": [{"label": c["label"], "source": c["source"], "imported": c["imported"], "ok": c["ok"]}
                   for c in proof["checks"]],
        "row_digest": _row_digest(norm),
        "first_rows": [[str(d), float(a), str(s)] for d, a, s in
                       norm[["Date", "Amount", "Description"]].head(3).itertuples(index=False)],
    }


def run_case(case_dir: Path) -> dict:
    meta = case_meta(case_dir)
    path = case_input(case_dir)
    name = meta.get("file_name") or path.name
    if Path(name).suffix.lower() != path.suffix.lower():
        name = f"{name}{path.suffix}"
    return summarize_file(path.read_bytes(), name, meta.get("statement_balances"), meta.get("jurisdiction", "NZ"))


def compare(actual: dict, expected: dict) -> list[str]:
    """Plain-words differences (empty = identical)."""
    diffs = []
    for key in sorted(set(actual) | set(expected)):
        if actual.get(key) != expected.get(key):
            diffs.append(f"{key}: expected {expected.get(key)!r}, got {actual.get(key)!r}")
    return diffs


def write_expected(case_dir: Path) -> dict:
    summary = run_case(case_dir)
    (case_dir / "expected.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                                            encoding="utf-8")
    return summary
