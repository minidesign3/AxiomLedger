"""
axiom_audit_store
=================

SQLite side of :mod:`axiom_audit`: the ``audit_log`` table, the permanent row
columns on ``file_transactions`` (``row_uid`` + ``orig_date`` /
``orig_amount`` / ``orig_description`` — the values as first imported), the
row writer used by ``axiom_db._save_file_record_to_sqlite`` and read helpers
for the change-history screens and the accountant pack.

Write helpers take the caller's open connection so rows and their log entries
are saved in the same transaction. Read helpers import ``axiom_db`` lazily
(``axiom_db`` imports this module).
"""

from __future__ import annotations

from datetime import datetime

import pandas as pd

from axiom_audit import current_actor, diff_rows, row_tuple
from axiom_core import STANDARD_COLUMNS, UNASSIGNED_PROPERTY

AUDIT_COLUMNS = ["When", "Who", "File", "Row", "Change", "Field", "Old", "New"]
_FTX_MIGRATIONS = (
    ("row_uid", "TEXT NOT NULL DEFAULT ''"),
    ("orig_date", "TEXT"),
    ("orig_amount", "REAL"),
    ("orig_description", "TEXT"),
)


def ensure_audit_schema(conn) -> None:
    """Create ``audit_log`` and add the row-identity columns (idempotent)."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            at TEXT NOT NULL,
            actor TEXT NOT NULL DEFAULT '',
            entity TEXT NOT NULL DEFAULT '',
            tax_year TEXT NOT NULL DEFAULT '',
            file_id TEXT NOT NULL DEFAULT '',
            file_name TEXT NOT NULL DEFAULT '',
            row_uid TEXT NOT NULL DEFAULT '',
            action TEXT NOT NULL,
            field TEXT NOT NULL DEFAULT '',
            old_value TEXT NOT NULL DEFAULT '',
            new_value TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_scope ON audit_log(entity, tax_year, file_id)")
    have = {str(r["name"]) for r in conn.execute("PRAGMA table_info(file_transactions)").fetchall()}
    for name, definition in _FTX_MIGRATIONS:
        if name not in have:
            conn.execute(f"ALTER TABLE file_transactions ADD COLUMN {name} {definition}")


def _saved_rows(conn, file_id: str) -> list[dict]:
    rows = conn.execute(
        """SELECT tx_date, amount, description, property, account_code, row_uid,
                  orig_date, orig_amount, orig_description
           FROM file_transactions WHERE file_id = ? ORDER BY row_index ASC""",
        (file_id,),
    ).fetchall()
    out = []
    for r in rows:
        orig = None if r["orig_amount"] is None else (str(r["orig_date"] or ""), float(r["orig_amount"]),
                                                      str(r["orig_description"] or ""))
        out.append({"uid": str(r["row_uid"] or ""), "orig": orig,
                    "values": row_tuple(r["tx_date"], r["amount"], r["description"], r["property"],
                                        r["account_code"], UNASSIGNED_PROPERTY, "Uncategorized")})
    return out


def _new_rows(df: pd.DataFrame | None) -> list[tuple]:
    if not isinstance(df, pd.DataFrame) or df.empty:
        return []
    clean = df.reindex(columns=STANDARD_COLUMNS).reset_index(drop=True)
    return [
        row_tuple(r["Date"], r["Amount"], r["Description"], r["Property"], r["Account Code"],
                  UNASSIGNED_PROPERTY, "Uncategorized")
        for _, r in clean.iterrows()
    ]


def write_rows(conn, file_id: str, df: pd.DataFrame | None, scope: dict[str, str]) -> int:
    """Replace a file's rows, keeping row identity + originals, and log what changed.

    ``scope``: ``{"entity", "tax_year", "file_name"}``. Returns the number of log events.
    """
    old = _saved_rows(conn, file_id)
    new = _new_rows(df)
    identity, events = diff_rows(old, new)
    conn.execute("DELETE FROM file_transactions WHERE file_id = ?", (file_id,))
    conn.executemany(
        """INSERT INTO file_transactions (
               file_id, row_index, tx_date, amount, description, property, account_code,
               row_uid, orig_date, orig_amount, orig_description
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (file_id, idx, *row, ident["uid"], *(ident["orig"] or (None, None, None)))
            for idx, (row, ident) in enumerate(zip(new, identity, strict=True))
        ],
    )
    _log(conn, file_id, scope, events)
    return len(events)


def _log(conn, file_id: str, scope: dict[str, str], events: list[dict]) -> None:
    if not events:
        return
    at, actor = datetime.now().strftime("%Y-%m-%d %H:%M:%S"), current_actor()
    conn.executemany(
        """INSERT INTO audit_log (at, actor, entity, tax_year, file_id, file_name, row_uid, action,
                                  field, old_value, new_value) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (at, actor, scope.get("entity", ""), scope.get("tax_year", ""), file_id, scope.get("file_name", ""),
             e["row_uid"], e["action"], e["field"], e["old"], e["new"])
            for e in events
        ],
    )


def log_file_deleted(conn, file_id: str) -> None:
    """One event when a whole file (and its rows) is deleted."""
    meta = conn.execute("SELECT entity, tax_year, name FROM uploaded_files WHERE file_id = ?", (file_id,)).fetchone()
    if meta is None:
        return
    stats = conn.execute("SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS net FROM file_transactions "
                         "WHERE file_id = ?", (file_id,)).fetchone()
    scope = {"entity": meta["entity"], "tax_year": meta["tax_year"], "file_name": meta["name"]}
    _log(conn, file_id, scope, [{"row_uid": "", "action": "delete_file", "field": "",
                                 "old": f"{stats['n']} rows, net {float(stats['net']):,.2f}", "new": ""}])


# --------------------------------------------------------------------------- #
# Read helpers
# --------------------------------------------------------------------------- #
_LABELS = {"import": "Imported", "edit": "Edited", "add": "Row added", "delete": "Row deleted",
           "delete_file": "File deleted"}


def change_log(entity: str, tax_year: str, file_id: str | None = None) -> pd.DataFrame:
    """Change log, newest first (one file, or the whole entity/year)."""
    from axiom_db import _ensure_sqlite_schema, _get_sqlite_conn

    _ensure_sqlite_schema()
    sql = ("SELECT at, actor, file_name, row_uid, action, field, old_value, new_value FROM audit_log "
           "WHERE entity = ? AND tax_year = ?")
    args: list[str] = [entity, tax_year]
    if file_id:
        sql += " AND file_id = ?"
        args.append(file_id)
    with _get_sqlite_conn() as conn:
        rows = conn.execute(sql + " ORDER BY id DESC", args).fetchall()
    return pd.DataFrame(
        [[r["at"], r["actor"], r["file_name"], r["row_uid"], _LABELS.get(r["action"], r["action"]),
          r["field"], r["old_value"], r["new_value"]] for r in rows],
        columns=AUDIT_COLUMNS,
    )


def changed_from_original(file_ids: list[str] | None = None) -> pd.DataFrame:
    """Saved rows whose date, amount or description differ from what was first imported."""
    from axiom_db import _ensure_sqlite_schema, _get_sqlite_conn

    _ensure_sqlite_schema()
    sql = """SELECT f.name AS file_name, t.file_id, t.row_uid, t.tx_date, t.amount, t.description,
                    t.orig_date, t.orig_amount, t.orig_description
             FROM file_transactions t JOIN uploaded_files f ON f.file_id = t.file_id
             WHERE t.orig_amount IS NOT NULL
               AND (ROUND(t.amount, 2) != ROUND(t.orig_amount, 2) OR t.tx_date != t.orig_date
                    OR t.description != t.orig_description)"""
    args: list[str] = []
    if file_ids is not None:
        if not file_ids:
            return _changed_frame([])
        sql += f" AND t.file_id IN ({','.join('?' * len(file_ids))})"
        args = list(file_ids)
    with _get_sqlite_conn() as conn:
        return _changed_frame(conn.execute(sql + " ORDER BY f.name, t.row_index", args).fetchall())


def _changed_frame(rows) -> pd.DataFrame:
    cols = ["File", "Row", "Date (imported)", "Date (now)", "Amount (imported)", "Amount (now)",
            "Description (imported)", "Description (now)"]
    return pd.DataFrame(
        [[r["file_name"], r["row_uid"], r["orig_date"], r["tx_date"], float(r["orig_amount"]), float(r["amount"]),
          r["orig_description"], r["description"]] for r in rows],
        columns=cols,
    )
