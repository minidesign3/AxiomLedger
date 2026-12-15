"""
axiom_dedupe
============

Duplicate protection for imports.

* **Same file, different name** — uploads were deduplicated by file name only, so
  the same bank export saved under two names was imported twice.
  :func:`find_same_content_record` compares SHA-256 of the bytes against every
  already-imported file in the vault; :func:`duplicate_content_groups` finds
  existing duplicates.
* **Screenshot rows that repeat bank rows** — a screenshot of an account whose
  CSV is also imported repeats those transactions.
  :func:`screenshot_bank_overlap_mask` flags screenshot rows whose date and
  absolute amount match a bank-CSV row.
* **Same name, different file** — uploads used to be skipped when the name
  matched (two banks' ``Export.csv``); :func:`unique_file_name` now keeps both.
* **Overlapping statements** — two exports covering overlapping dates repeat
  the shared months; :func:`overlapping_statements` finds them.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from pathlib import Path

import pandas as pd

from axiom_account_detect import same_account

_ROOT = Path(__file__).resolve().parent
_STATEMENT_BUCKETS = ("csv", "other")


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _record_bytes(rec: dict[str, object]) -> bytes | None:
    raw = rec.get("raw_bytes")
    if isinstance(raw, (bytes, bytearray)) and raw:
        return bytes(raw)
    vpath = str(rec.get("vault_path", "") or "")
    if not vpath:
        return None
    path = Path(vpath)
    if not path.is_absolute():
        path = _ROOT / path
    try:
        return path.read_bytes() if path.is_file() else None
    except OSError:
        return None


def record_hash(rec: dict[str, object]) -> str | None:
    """Content hash of a file record (cached on the record as ``content_hash``)."""
    cached = rec.get("content_hash")
    if isinstance(cached, str) and cached:
        return cached
    data = _record_bytes(rec)
    if data is None:
        return None
    rec["content_hash"] = content_hash(data)
    return rec["content_hash"]


def find_same_content_record(data: bytes, records: list[dict[str, object]]) -> dict[str, object] | None:
    """Return an existing record whose file bytes are identical to ``data``."""
    target = content_hash(data)
    for rec in records:
        if record_hash(rec) == target:
            return rec
    return None


def duplicate_content_groups(records: list[dict[str, object]]) -> list[list[str]]:
    """Names of already-imported files that share identical contents (2+ per group)."""
    groups: dict[str, list[str]] = {}
    for rec in records:
        digest = record_hash(rec)
        if digest:
            groups.setdefault(digest, []).append(str(rec.get("name", "")))
    return [names for names in groups.values() if len(names) > 1]


def unique_file_name(name: str, existing: list[str]) -> str:
    """``name`` if unused, else ``"stem (2).ext"``, ``"stem (3).ext"`` …"""
    taken = {n.strip().lower() for n in existing}
    if name.strip().lower() not in taken:
        return name
    path = Path(name)
    n = 2
    while f"{path.stem} ({n}){path.suffix}".lower() in taken:
        n += 1
    return f"{path.stem} ({n}){path.suffix}"


def _row_keys(df: pd.DataFrame) -> Counter:
    """Multiset of (date, amount, description) for non-zero rows."""
    amounts = pd.to_numeric(df["Amount"], errors="coerce").fillna(0.0).round(2)
    dates = df["Date"].fillna("").astype(str).str.strip()
    descs = df["Description"].fillna("").astype(str).str.lower().str.split().str.join(" ")
    return Counter(k for k in zip(dates, amounts, descs, strict=True) if k[1] != 0.0)


def _statement_frames(records: list[dict[str, object]]) -> list[tuple[str, Counter, str]]:
    out = []
    for rec in records:
        df = rec.get("df")
        if rec.get("bucket") in _STATEMENT_BUCKETS and isinstance(df, pd.DataFrame) and not df.empty:
            out.append((str(rec.get("name", "")), _row_keys(df), str(rec.get("account") or "")))
    return out


def _overlap(name_a: str, keys_a: Counter, name_b: str, keys_b: Counter) -> dict | None:
    shared = keys_a & keys_b
    if not shared:
        return None
    dates = sorted(k[0] for k in shared.elements())
    return {
        "files": (name_a, name_b),
        "rows": sum(shared.values()),
        "total": round(sum(k[1] * n for k, n in shared.items()), 2),
        "first": dates[0],
        "last": dates[-1],
    }


def overlapping_statements(records: list[dict[str, object]]) -> list[dict]:
    """Pairs of bank/spreadsheet files that contain the same transactions.

    Two exports whose date ranges overlap (Jan–Jun and Apr–Dec) repeat every
    transaction in the shared months. A row "repeats" when date, amount and
    description are all identical; each repeated row is counted once per pair.
    """
    frames = _statement_frames(records)
    found = []
    for i, (name_a, keys_a, acct_a) in enumerate(frames):
        for name_b, keys_b, acct_b in frames[i + 1 :]:
            if not same_account(acct_a, acct_b):
                continue  # statements of two different accounts can't repeat each other
            hit = _overlap(name_a, keys_a, name_b, keys_b)
            if hit:
                found.append(hit)
    return found


def overlap_acknowledgement(hit: dict, records: list[dict[str, object]]) -> dict | None:
    """The user's "these are different transactions" note for this pair, if still valid.

    Stored on either file's proof as ``overlap_ok[<other file name>]``; it stops counting
    when the pair later shares MORE rows than when it was acknowledged.
    """
    a, b = hit["files"]
    by_name = {str(r.get("name", "")): r for r in records}
    for this, other in ((a, b), (b, a)):
        proof = (by_name.get(this) or {}).get("proof")
        ack = ((proof or {}).get("overlap_ok") or {}).get(other) if isinstance(proof, dict) else None
        if ack and int(ack.get("rows", 0)) >= hit["rows"]:
            return ack
    return None


def open_overlaps(records: list[dict[str, object]]) -> tuple[list[dict], list[tuple[dict, dict]]]:
    """(overlaps still to resolve, [(overlap, acknowledgement)] the user cleared)."""
    still, cleared = [], []
    for hit in overlapping_statements(records):
        ack = overlap_acknowledgement(hit, records)
        if ack:
            cleared.append((hit, ack))
        else:
            still.append(hit)
    return still, cleared


def describe_overlap(hit: dict) -> str:
    a, b = hit["files"]
    return (
        f"{hit['rows']} transaction(s) ({hit['first']} to {hit['last']}, net {hit['total']:,.2f}) appear in "
        f"both '{a}' and '{b}' — the statements overlap, so those rows are counted twice. "
        "Delete the overlapping rows from one file (or remove one file)."
    )


def overlapping_rows_message(record: dict[str, object], records: list[dict[str, object]]) -> str:
    """Upload-time warning when ``record`` repeats rows already in another file."""
    if record.get("bucket") not in _STATEMENT_BUCKETS:
        return ""
    others = [r for r in records if r is not record]
    hits = [h for h in overlapping_statements([record, *others]) if str(record.get("name", "")) in h["files"]]
    return " ".join(describe_overlap(h) for h in hits)


def screenshot_bank_overlap_mask(rows: pd.DataFrame) -> pd.Series:
    """True for screenshot rows whose (date, |amount|) also appears in a bank-CSV row.

    Expects columns ``_date`` (parsed date), ``Amount`` (float) and ``_bucket``.
    Zero-amount rows never count as overlaps.
    """
    if rows.empty:
        return pd.Series(False, index=rows.index)
    amount = pd.to_numeric(rows["Amount"], errors="coerce").fillna(0.0).abs().round(2)
    keys = list(zip(rows["_date"], amount, strict=True))
    bank_keys = {k for k, b in zip(keys, rows["_bucket"], strict=True) if b == "csv" and k[0] is not None}
    return pd.Series(
        [b == "screenshots" and k[1] != 0.0 and k[0] is not None and k in bank_keys
         for k, b in zip(keys, rows["_bucket"], strict=True)],
        index=rows.index,
    )
