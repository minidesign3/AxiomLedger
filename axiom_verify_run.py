"""
axiom_verify_run
================

App wrapper around the pure :mod:`axiom_verify` engine:

* :func:`proof_for_parsed` — proof for rows just parsed at upload time.
* :func:`reverify_record` — re-read the original file from the vault, rebuild
  the proof and check that the saved rows still match the original
  (used for files imported before verification existed, and the "Re-check"
  button). Typed statement balances and accept-with-reason are kept.
* :func:`set_statement_balances` / :func:`accept_record` — user inputs.

Every function that changes a proof persists the record.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

import pandas as pd

from axiom_amounts import AMOUNT_ISSUES_ATTR, BALANCES_ATTR, SKIPPED_ROWS_ATTR, to_cents
from axiom_core import STANDARD_COLUMNS
from axiom_pm_statements import _LAYOUT_NAMES, CHECK_ATTR
from axiom_verify import (
    accept_proof,
    apply_statement_balances,
    build_proof,
    finalize,
    make_check,
)

_SOURCE_LABELS = {"csv": "Bank CSV", "pdf": "PDF", "other": "Spreadsheet"}
VERIFIABLE_BUCKETS = tuple(_SOURCE_LABELS)


def proof_for_parsed(
    bucket: str,
    raw_df: pd.DataFrame,
    norm_df: pd.DataFrame,
    final_df: pd.DataFrame | None = None,
    jurisdiction: str = "NZ",
) -> dict | None:
    """Proof for a freshly parsed file (None for screenshots / empty files).

    ``norm_df`` carries the attrs set while normalising (balances, unreadable
    amounts); ``final_df`` (after rule categorisation) is what gets saved.
    """
    if bucket not in VERIFIABLE_BUCKETS or norm_df is None or norm_df.empty:
        return None
    pdf_info = norm_df.attrs.get(CHECK_ATTR) or (raw_df.attrs.get(CHECK_ATTR) if raw_df is not None else None)
    source = _SOURCE_LABELS[bucket]
    if pdf_info:
        source = _LAYOUT_NAMES.get(pdf_info.get("layout"), source)
    rows = final_df if isinstance(final_df, pd.DataFrame) and len(final_df) == len(norm_df) else norm_df
    return build_proof(
        rows,
        source=source,
        balances=norm_df.attrs.get(BALANCES_ATTR),
        pdf_info=pdf_info,
        amount_issues=norm_df.attrs.get(AMOUNT_ISSUES_ATTR),
        skipped_rows=norm_df.attrs.get(SKIPPED_ROWS_ATTR),
        jurisdiction=jurisdiction,
    )


def _row_keys(df: pd.DataFrame) -> Counter:
    amounts = [to_cents(a) for a in pd.to_numeric(df["Amount"], errors="coerce").fillna(0.0)]
    dates = df["Date"].fillna("").astype(str).str.strip()
    return Counter(zip(dates, amounts, strict=True))


def saved_rows_check(saved: pd.DataFrame, fresh: pd.DataFrame) -> dict:
    """Do the saved rows (date + amount) still match a fresh read of the original file?"""
    saved_keys, fresh_keys = _row_keys(saved), _row_keys(fresh)
    missing, extra = fresh_keys - saved_keys, saved_keys - fresh_keys
    saved_net = to_cents(sum(k[1] * n for k, n in saved_keys.items()))
    fresh_net = to_cents(sum(k[1] * n for k, n in fresh_keys.items()))
    if not missing and not extra:
        return make_check("Saved rows match the original file", fresh_net, saved_net, True,
                          f"All {len(saved)} saved rows match a fresh read of the original.", proves=False)
    parts = []
    if missing:
        shown = ", ".join(f"{d} {a:,.2f}" for d, a in list(missing.elements())[:3])
        parts.append(f"{sum(missing.values())} row(s) in the original are not in the saved rows ({shown})")
    if extra:
        shown = ", ".join(f"{d} {a:,.2f}" for d, a in list(extra.elements())[:3])
        parts.append(f"{sum(extra.values())} saved row(s) are not in the original ({shown})")
    return make_check("Saved rows match the original file", fresh_net, saved_net, False,
                      "; ".join(parts) + ". If you changed them on purpose, accept the figures with a reason.",
                      proves=False)


def parse_original(bucket: str, name: str, data: bytes) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(raw, normalised) rows from the original file bytes, exactly as at upload."""
    from axiom_dataframe import normalize_financial_dataframe
    from axiom_parsing import (
        _read_bank_csv_bytes,
        extract_other_document_tables,
        extract_pdf_tables,
    )

    if bucket == "csv":
        raw = _read_bank_csv_bytes(data)
    elif bucket == "pdf":
        raw = extract_pdf_tables(data)
    else:
        raw = extract_other_document_tables(data, name)
    if raw is None or raw.empty:
        return pd.DataFrame(), pd.DataFrame(columns=STANDARD_COLUMNS)
    norm = raw.copy() if list(raw.columns) == STANDARD_COLUMNS else normalize_financial_dataframe(raw)
    return raw, norm


def rebuild_proof(rec: dict[str, object], data: bytes, jurisdiction: str = "NZ") -> dict | None:
    """Fresh proof from the original bytes + the saved-rows check; keeps user inputs."""
    bucket = str(rec.get("bucket", ""))
    if bucket not in VERIFIABLE_BUCKETS:
        return None
    saved = rec.get("df")
    saved = saved if isinstance(saved, pd.DataFrame) else pd.DataFrame(columns=STANDARD_COLUMNS)
    raw, norm = parse_original(bucket, str(rec.get("name", "")), data)
    proof = proof_for_parsed(bucket, raw, norm, jurisdiction=jurisdiction)
    if proof is None:
        return None
    proof["checks"].append(saved_rows_check(saved, norm))
    summary = build_proof(saved, source=proof["source"])  # figures for what is actually saved
    for key in ("rows", "money_in", "money_out", "net", "first_date", "last_date"):
        proof[key] = summary[key]
    old = rec.get("proof") if isinstance(rec.get("proof"), dict) else {}
    if old.get("statement_balances"):
        sb = old["statement_balances"]
        proof = apply_statement_balances(proof, sb["opening"], sb["closing"])
    proof["accepted"] = old.get("accepted")
    proof["overlap_ok"] = old.get("overlap_ok")
    return finalize(proof)


def _jurisdiction(entity: str) -> str:
    try:
        from axiom_state import get_entity_jurisdiction

        return get_entity_jurisdiction(entity) or "NZ"
    except Exception:
        return "NZ"


def _persist(rec: dict[str, object], entity: str, tax_year: str) -> None:
    from axiom_db import _save_file_record_to_sqlite

    proof = rec.get("proof")
    if isinstance(proof, dict):
        rec["note"] = proof["headline"]
    _save_file_record_to_sqlite(entity, tax_year, rec)


def reverify_record(rec: dict[str, object], entity: str, tax_year: str) -> tuple[bool, str]:
    """Re-check one file against its original in the vault. Returns (ok, message)."""
    from axiom_vault import get_vault_file_bytes

    if str(rec.get("bucket", "")) not in VERIFIABLE_BUCKETS:
        return False, "Screenshots are checked by confirming their total (not available yet)."
    data = get_vault_file_bytes(rec)
    if data is None:
        return False, f"The original of '{rec.get('name')}' is not in the vault, so it can't be re-checked."
    try:
        proof = rebuild_proof(rec, data, _jurisdiction(entity))
    except Exception as exc:  # parser failure on an odd file must not break the page
        return False, f"Couldn't re-read '{rec.get('name')}': {exc}"
    if proof is None:
        return False, f"No rows could be read from the original of '{rec.get('name')}'."
    rec["proof"] = proof
    if not rec.get("account"):  # files imported before accounts were recorded
        from axiom_account_detect import detect_account, head_text

        rec["account"] = detect_account(str(rec.get("name", "")), head_text(str(rec.get("bucket", "")), data))
    _persist(rec, entity, tax_year)
    return True, proof["headline"]


def reverify_all(records: list[dict[str, object]], entity: str, tax_year: str, only_missing: bool = True) -> dict:
    """Re-check every verifiable file (by default only those with no proof yet)."""
    counts = {"checked": 0, "failed": 0}
    for rec in records:
        if str(rec.get("bucket", "")) not in VERIFIABLE_BUCKETS:
            continue
        if only_missing and isinstance(rec.get("proof"), dict):
            continue
        ok, _ = reverify_record(rec, entity, tax_year)
        counts["checked" if ok else "failed"] += 1
    return counts


def set_statement_balances(rec: dict[str, object], opening: float, closing: float, entity: str, tax_year: str) -> dict:
    proof = rec.get("proof")
    if not isinstance(proof, dict):
        raise ValueError("Re-check the file first so there is a proof to add balances to.")
    rec["proof"] = apply_statement_balances(proof, opening, closing)
    _persist(rec, entity, tax_year)
    return rec["proof"]


def carry_coding(saved: pd.DataFrame, fresh: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Copy Property / Account Code from saved rows onto identical fresh rows (date, amount, text).

    Returns (fresh rows with coding, number of rows whose coding was kept).
    """
    pool: dict[tuple, list[tuple[str, str]]] = {}
    for _, row in saved.reindex(columns=STANDARD_COLUMNS).iterrows():
        key = (str(row["Date"]).strip(), to_cents(row["Amount"] or 0.0), str(row["Description"]).strip())
        pool.setdefault(key, []).append((str(row["Property"]), str(row["Account Code"])))
    out = fresh.reindex(columns=STANDARD_COLUMNS).copy()
    kept = 0
    for idx, row in out.iterrows():
        key = (str(row["Date"]).strip(), to_cents(row["Amount"] or 0.0), str(row["Description"]).strip())
        if pool.get(key):
            out.at[idx, "Property"], out.at[idx, "Account Code"] = pool[key].pop(0)
            kept += 1
    return out, kept


def replace_with_fresh_read(rec: dict[str, object], entity: str, tax_year: str) -> tuple[bool, str]:
    """Swap the saved rows for a fresh read of the original (repairs rows from an older reader).

    Coding is kept on rows that are identical in both; other rows get the entity's rules.
    Typed statement balances and overlap notes are kept; an earlier "accept" is dropped
    because the figures changed.
    """
    from axiom_categorization import apply_rule_categorization
    from axiom_ingestion import sync_entity_ledger_from_files
    from axiom_vault import get_vault_file_bytes

    bucket, name = str(rec.get("bucket", "")), str(rec.get("name", ""))
    data = get_vault_file_bytes(rec) if bucket in VERIFIABLE_BUCKETS else None
    if data is None:
        return False, f"The original of '{name}' isn't available to re-read."
    raw, norm = parse_original(bucket, name, data)
    if norm.empty:
        return False, f"No rows could be read from the original of '{name}' — nothing was replaced."
    saved = rec.get("df") if isinstance(rec.get("df"), pd.DataFrame) else pd.DataFrame(columns=STANDARD_COLUMNS)
    fresh, kept = carry_coding(saved, norm)
    fresh = apply_rule_categorization(fresh, overwrite_existing=False, entity=entity)
    proof = proof_for_parsed(bucket, raw, norm, fresh, _jurisdiction(entity))
    old = rec.get("proof") if isinstance(rec.get("proof"), dict) else {}
    if proof is not None and old.get("statement_balances"):
        sb = old["statement_balances"]
        proof = apply_statement_balances(proof, sb["opening"], sb["closing"])
    if proof is not None:
        proof["overlap_ok"] = old.get("overlap_ok")
    rec["df"], rec["proof"] = fresh, proof
    _persist(rec, entity, tax_year)
    sync_entity_ledger_from_files(entity, tax_year)
    headline = proof["headline"] if proof else ""
    return True, (f"Replaced {len(saved)} saved row(s) with {len(fresh)} read fresh from the original "
                  f"(coding kept on {kept}). {headline}")


def _proof_or_new(rec: dict[str, object]) -> dict:
    proof = rec.get("proof")
    if isinstance(proof, dict):
        return proof
    df = rec.get("df") if isinstance(rec.get("df"), pd.DataFrame) else pd.DataFrame(columns=STANDARD_COLUMNS)
    return build_proof(df, source=_SOURCE_LABELS.get(str(rec.get("bucket")), "File"))


def acknowledge_overlap(
    rec: dict[str, object], other_name: str, rows: int, reason: str, entity: str, tax_year: str
) -> dict:
    """User says the rows this file shares with ``other_name`` are different transactions."""
    if not reason.strip():
        raise ValueError("Say why these are different transactions (e.g. two separate accounts).")
    proof = _proof_or_new(rec)
    acks = dict(proof.get("overlap_ok") or {})
    acks[other_name] = {"reason": reason.strip(), "rows": int(rows),
                        "at": datetime.now().strftime("%Y-%m-%d %H:%M")}
    proof["overlap_ok"] = acks
    rec["proof"] = proof
    _persist(rec, entity, tax_year)
    return proof


def accept_record(rec: dict[str, object], reason: str, entity: str, tax_year: str) -> dict:
    if not reason.strip():
        raise ValueError("Give a reason for accepting figures that aren't fully checked.")
    proof = rec.get("proof")
    if not isinstance(proof, dict):
        df = rec.get("df") if isinstance(rec.get("df"), pd.DataFrame) else pd.DataFrame(columns=STANDARD_COLUMNS)
        proof = build_proof(df, source=_SOURCE_LABELS.get(str(rec.get("bucket")), "File"))
    df = rec.get("df") if isinstance(rec.get("df"), pd.DataFrame) else pd.DataFrame(columns=STANDARD_COLUMNS)
    rec["proof"] = accept_proof(proof, df, reason)
    _persist(rec, entity, tax_year)
    return rec["proof"]
