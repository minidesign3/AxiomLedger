"""
axiom_audit
===========

Permanent row identity and the change log, worked out at save time (pure).

Every save of a file's rows goes through ``axiom_db._save_file_record_to_sqlite``,
whichever screen made the change. There, the rows already in the database are
**aligned** with the rows being saved (:func:`align_rows`): unchanged rows
match exactly, edited rows match on what didn't change. Each saved row keeps its
permanent ``row_uid`` and the values it had when it was first imported
(``orig_*``), and every difference becomes a change-log event
(:func:`diff_rows`): edit (field, old → new), add, delete, or one ``import``
event for a file's first save. No screen has to remember to log anything.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable
from difflib import SequenceMatcher

from axiom_amounts import to_cents

FIELDS = ("Date", "Amount", "Description", "Property", "Account Code")
Row = tuple[str, float, str, str, str]

# Secondary keys tried (in order) to pair rows inside a changed block: a row whose
# code/property changed still has the same date+amount+text, an amount edit keeps
# date+text, and so on.
_PAIR_KEYS: tuple[Callable[[Row], tuple], ...] = (
    lambda r: (r[0], r[1], r[2]),
    lambda r: (r[0], r[2]),
    lambda r: (r[0], r[1]),
    lambda r: (r[1], r[2]),
)


def new_uid() -> str:
    return uuid.uuid4().hex[:12]


def _text(value: object, default: str = "") -> str:
    """Stripped text; None / NaN / 'nan' / 'None' / blank -> ``default``."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return default
    text = str(value).strip()
    return default if text.lower() in ("", "nan", "none") else text


def row_tuple(
    date: object, amount: object, description: object, prop: object, code: object,
    prop_default: str = "", code_default: str = "",
) -> Row:
    """Normalised row values, exactly as stored."""
    try:
        amt = float(amount if amount is not None else 0.0)
        amt = 0.0 if not math.isfinite(amt) else to_cents(amt)
    except (TypeError, ValueError):
        amt = 0.0
    return (_text(date), amt, _text(description), _text(prop, prop_default), _text(code, code_default))


def _pair_block(old: list[Row], new: list[Row], oi: list[int], nj: list[int]) -> list[tuple[int | None, int | None]]:
    pairs: list[tuple[int | None, int | None]] = []
    for key in _PAIR_KEYS:
        for o in list(oi):
            k = key(old[o])
            match = next((n for n in nj if key(new[n]) == k), None)
            if match is not None:
                pairs.append((o, match))
                oi.remove(o)
                nj.remove(match)
    if len(oi) == len(nj):  # same number of rows left: edits in place
        pairs.extend(zip(oi, nj, strict=True))
    else:
        pairs.extend((o, None) for o in oi)
        pairs.extend((None, n) for n in nj)
    return pairs


def align_rows(old: list[Row], new: list[Row]) -> list[tuple[int | None, int | None]]:
    """Pairs (old index, new index); ``None`` on one side = row added / deleted."""
    pairs: list[tuple[int | None, int | None]] = []
    matcher = SequenceMatcher(None, old, new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            pairs.extend((i1 + k, j1 + k) for k in range(i2 - i1))
        else:
            pairs.extend(_pair_block(old, new, list(range(i1, i2)), list(range(j1, j2))))
    # Rows that moved far (e.g. a re-sorted sheet) land in different blocks: pair them by content.
    gone = [o for o, n in pairs if n is None]
    born = [n for o, n in pairs if o is None]
    if gone and born:
        kept = [p for p in pairs if p[0] is not None and p[1] is not None]
        pairs = kept + _key_pairs(old, new, gone, born)
    return pairs


def _key_pairs(old: list[Row], new: list[Row], oi: list[int], nj: list[int]) -> list[tuple[int | None, int | None]]:
    """Content-key pairing only (no positional fallback): leftovers are adds/deletes."""
    pairs: list[tuple[int | None, int | None]] = []
    for key in _PAIR_KEYS:
        for o in list(oi):
            match = next((n for n in nj if key(new[n]) == key(old[o])), None)
            if match is not None:
                pairs.append((o, match))
                oi.remove(o)
                nj.remove(match)
    return pairs + [(o, None) for o in oi] + [(None, n) for n in nj]


def _fmt(field: str, value: object) -> str:
    return f"{float(value):,.2f}" if field == "Amount" else str(value)


def _summary(row: Row) -> str:
    return f"{row[0]} · {row[1]:,.2f} · {row[2][:60]}"


def diff_rows(old_rows: list[dict], new: list[Row]) -> tuple[list[dict], list[dict]]:
    """Identity for each new row + the change-log events.

    ``old_rows``: ``[{"uid", "values": Row, "orig": (date, amount, description) | None}]``
    Returns ``(identity per new row: {"uid", "orig"}, events)``; an event is
    ``{"row_uid", "action", "field", "old", "new"}``.
    """
    old = [r["values"] for r in old_rows]
    identity: list[dict] = [{} for _ in new]
    events: list[dict] = []
    if not old_rows:
        for j, row in enumerate(new):
            identity[j] = {"uid": new_uid(), "orig": (row[0], row[1], row[2])}
        if new:
            net = to_cents(sum(r[1] for r in new))
            events.append({"row_uid": "", "action": "import", "field": "",
                           "old": "", "new": f"{len(new)} rows, net {net:,.2f}"})
        return identity, events
    for o, n in align_rows(old, new):
        if o is not None and n is not None:
            src = old_rows[o]
            uid = src.get("uid") or new_uid()
            identity[n] = {"uid": uid, "orig": src.get("orig")}
            for k, field in enumerate(FIELDS):
                if old[o][k] != new[n][k]:
                    events.append({"row_uid": uid, "action": "edit", "field": field,
                                   "old": _fmt(field, old[o][k]), "new": _fmt(field, new[n][k])})
        elif n is not None:
            uid = new_uid()
            identity[n] = {"uid": uid, "orig": (new[n][0], new[n][1], new[n][2])}
            events.append({"row_uid": uid, "action": "add", "field": "", "old": "", "new": _summary(new[n])})
        else:
            src = old_rows[o]
            events.append({"row_uid": src.get("uid") or "", "action": "delete", "field": "",
                           "old": _summary(old[o]), "new": ""})
    return identity, events


def current_actor() -> str:
    """Logged-in user name for the change log ('' outside the app)."""
    try:
        import streamlit as st

        return str(st.session_state.get("username") or "")
    except Exception:
        return ""
