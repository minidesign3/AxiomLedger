"""
axiom_import_stage
==================

The holding area behind the 3-step import (Drop → Check → Add to ledger).

Dropped files are **staged**: read, categorised and verified, but nothing is
written to the vault, the database or the ledger until :func:`commit_items`.
Each staged item is a dict (kept in ``st.session_state``)::

    {stage_id, name, original_name, bucket, data, mime_type, df, proof, note,
     needs_ocr, ocr_meta, account, skip, skip_detail, replace_id}

``skip`` is set for files that must not be imported again (``"already"`` — the
same file is already imported; ``"duplicate"`` — same contents as another file).

:func:`commit_blockers` is the gate for step 3: every file must be ✅ verified
or ☑️ accepted with a reason, and no file may repeat another statement's rows
unless the user said they are different transactions.
"""

from __future__ import annotations

import itertools

import pandas as pd

from axiom_core import classify_upload_bucket
from axiom_dedupe import (
    content_hash,
    describe_overlap,
    open_overlaps,
    record_hash,
    unique_file_name,
)
from axiom_verify import ACCEPTED, MISMATCH, NEEDS_INPUT, VERIFIED, effective_status

SKIP_ALREADY, SKIP_DUPLICATE = "already", "duplicate"
SCREENSHOT, EMPTY, SKIPPED = "screenshot", "empty", "skipped"
_ids = itertools.count(1)


def stage_key(entity: str, tax_year: str) -> str:
    return f"_import_stage::{entity}::{tax_year}"


def _failed_parse(rec: dict[str, object]) -> bool:
    df = rec.get("df")
    note = str(rec.get("note", "")).lower()
    return (not isinstance(df, pd.DataFrame) or df.empty) and (
        "parse warning" in note or "no structured table" in note
    )


def _skip_reason(name: str, data: bytes, files_list: list[dict], staged: list[dict]) -> tuple[str, str, str]:
    """(skip, detail, replace_id) for a dropped file against imported + already staged files."""
    digest = content_hash(data)
    for rec in files_list:
        if record_hash(rec) != digest:
            continue
        if str(rec.get("name", "")) == name and _failed_parse(rec):
            return "", "", str(rec.get("id", ""))  # earlier read failed: read it again, replace it
        if str(rec.get("name", "")) == name:
            return SKIP_ALREADY, f"'{name}' is already imported — skipped.", ""
        return SKIP_DUPLICATE, f"Same contents as already-imported '{rec.get('name')}' — skipped.", ""
    for item in staged:
        if content_hash(item["data"]) == digest:
            return SKIP_DUPLICATE, f"Same contents as '{item['name']}' in this batch — skipped.", ""
    return "", "", ""


def stage_upload(
    name: str,
    data: bytes,
    mime_type: str | None,
    entity: str,
    files_list: list[dict],
    staged: list[dict],
    run_ocr: bool = True,
) -> dict:
    """Read one dropped file into a staged item (no vault / DB / ledger writes)."""
    from axiom_upload import parse_upload

    bucket = classify_upload_bucket(name)
    skip, detail, replace_id = _skip_reason(name, data, files_list, staged)
    taken = [str(r.get("name", "")) for r in files_list if str(r.get("id", "")) != replace_id]
    final = name if skip else unique_file_name(name, taken + [i["name"] for i in staged])
    if skip:
        parsed = {"name": final, "bucket": bucket, "data": data, "mime_type": mime_type or "",
                  "df": pd.DataFrame(), "proof": None, "note": detail, "needs_ocr": False,
                  "ocr_meta": None, "account": ""}
    else:
        parsed = parse_upload(final, data, bucket, mime_type, entity, run_ocr)
    return {**parsed, "stage_id": f"stg{next(_ids)}", "original_name": name, "skip": skip,
            "skip_detail": detail, "replace_id": replace_id}


def item_status(item: dict) -> str:
    """skipped / screenshot / empty / verified / accepted / needs_input / mismatch."""
    if item.get("skip"):
        return SKIPPED
    if item.get("bucket") == "screenshots":
        return SCREENSHOT
    df = item.get("df")
    if not isinstance(df, pd.DataFrame) or df.empty or not isinstance(item.get("proof"), dict):
        return EMPTY
    return effective_status(item["proof"], df)


def _as_record(item: dict) -> dict:
    return {"name": item["name"], "bucket": item["bucket"], "df": item["df"],
            "account": item.get("account", ""), "proof": item.get("proof")}


def staged_overlaps(items: list[dict], files_list: list[dict]) -> dict[str, list[dict]]:
    """Unresolved overlaps per staged item: rows it shares with an imported or staged statement."""
    live = [i for i in items if not i.get("skip")]
    replaced = {i.get("replace_id") for i in live if i.get("replace_id")}
    records = [r for r in files_list if str(r.get("id", "")) not in replaced] + [_as_record(i) for i in live]
    still, _ = open_overlaps(records)
    out: dict[str, list[dict]] = {}
    for item in live:
        hits = [h for h in still if item["name"] in h["files"]]
        if hits:
            out[item["stage_id"]] = hits
    return out


def commit_blockers(items: list[dict], files_list: list[dict]) -> list[str]:
    """Why step 3 can't run yet (empty list = ready)."""
    reasons = []
    for item in items:
        status = item_status(item)
        if status == NEEDS_INPUT:
            reasons.append(f"{item['name']}: type the statement's opening & closing balance, or accept with a reason.")
        elif status == MISMATCH:
            reasons.append(f"{item['name']}: the figures don't add up — fix the file or accept with a reason.")
    seen: set[tuple[str, ...]] = set()
    for hits in staged_overlaps(items, files_list).values():
        for hit in hits:
            pair = tuple(sorted(hit["files"]))
            if pair not in seen:  # one line per overlapping pair, not one per file
                seen.add(pair)
                reasons.append(describe_overlap(hit))
    return list(dict.fromkeys(reasons))


def importable(items: list[dict]) -> list[dict]:
    return [i for i in items if not i.get("skip")]


def summarize(items: list[dict]) -> dict[str, int]:
    """Counts for the header line: how many files are in each state."""
    counts = {VERIFIED: 0, ACCEPTED: 0, NEEDS_INPUT: 0, MISMATCH: 0, SCREENSHOT: 0, EMPTY: 0, SKIPPED: 0}
    for item in items:
        status = item_status(item)
        counts[status] = counts.get(status, 0) + 1
    return counts


def commit_items(items: list[dict], entity: str, tax_year: str) -> dict[str, int]:
    """Step 3: save every importable item (vault, records, SQLite) and rebuild the ledger once."""
    from axiom_db import _delete_file_record_from_sqlite
    from axiom_ingestion import get_entity_uploaded_files, sync_entity_ledger_from_files
    from axiom_upload import commit_parsed

    files_list = get_entity_uploaded_files(entity, tax_year)
    added = rows = 0
    for item in importable(items):
        if item.get("replace_id"):
            old = next((r for r in files_list if str(r.get("id", "")) == item["replace_id"]), None)
            if old is not None:
                files_list.remove(old)
                _delete_file_record_from_sqlite(item["replace_id"], delete_vault_file=False)
        record = commit_parsed(item, entity, tax_year, files_list, sync=False)
        added += 1
        rows += len(record["df"]) if isinstance(record.get("df"), pd.DataFrame) else 0
    if added:
        sync_entity_ledger_from_files(entity, tax_year)
    return {"files": added, "rows": rows, "skipped": len(items) - added}
