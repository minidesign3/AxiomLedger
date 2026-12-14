"""
axiom_ui_item_quick_add
=======================

"➕ Add new item…" support for the "1. What is the Item?" SelectboxColumn in the
traffic-light data editors (upload review sheet + Master Ledger).

Streamlit's SelectboxColumn cannot host a button, so a sentinel option is offered
in the dropdown (kept pinned at the top while typing by ``assets/add_item_menu.js``).
When a row picks it, ``render_add_item_prompt`` opens a pop-up where the user
types the real Item name and clicks Save; the name is saved to the entity's Chart
of Accounts (so it appears in every future dropdown) and applied to the flagged
row(s). Whatever the user had typed into the grid dropdown is handed over through
a hidden text input (the "typed channel") and pre-fills the pop-up. Afterwards the
editor nonce is bumped so the grid rebuilds from the updated frame.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import pandas as pd
import streamlit as st

from axiom_account_codes import add_entity_account_code

ADD_NEW_ITEM_OPTION = "➕ Add new item…"
_CODE_COL = "Account Code"
_CHANNEL_SEP = "␟"  # JS appends SEP + timestamp so every hand-over is a fresh value
_MENU_SCRIPT_PATH = Path(__file__).resolve().parent / "assets" / "add_item_menu.js"


@lru_cache(maxsize=1)
def _menu_script() -> str:
    """Read the pinned-row script once per process."""
    return _MENU_SCRIPT_PATH.read_text(encoding="utf-8")


def inject_add_item_menu_script() -> None:
    """
    Keep "➕ Add new item…" pinned at the top of the grid's Item dropdown even
    while the user types a filter (react-select would otherwise hide it).
    """
    st.html(
        f"<script>window.__AXIOM_ADD_ITEM_SENTINEL__ = {json.dumps(ADD_NEW_ITEM_OPTION)};"
        f"window.__AXIOM_ADD_ITEM_SEP__ = {json.dumps(_CHANNEL_SEP)};"
        f"\n{_menu_script()}</script>",
        unsafe_allow_javascript=True,
    )


def with_add_item_option(options: list[str]) -> list[str]:
    """Return the dropdown options with the add-new sentinel pinned to the top."""
    return [ADD_NEW_ITEM_OPTION] + [o for o in options if o != ADD_NEW_ITEM_OPTION]


def editor_nonce(base_key: str) -> int:
    """Counter appended to a data editor key so it can be reset after a quick-add."""
    return int(st.session_state.get(f"{base_key}__nonce", 0))


def bump_editor_nonce(base_key: str) -> None:
    """Force the data editor (and the prompt input) to rebuild on the next run."""
    st.session_state[f"{base_key}__nonce"] = editor_nonce(base_key) + 1


def replace_add_item_sentinel(df: pd.DataFrame, value: str = "Uncategorized") -> pd.DataFrame:
    """Return a copy of ``df`` with any leftover sentinel Item replaced by ``value``."""
    out = df.copy()
    if _CODE_COL in out.columns:
        mask = out[_CODE_COL].astype(str) == ADD_NEW_ITEM_OPTION
        out.loc[mask, _CODE_COL] = value
    return out


def _key_hash(base_key: str) -> str:
    return hashlib.md5(base_key.encode("utf-8")).hexdigest()[:10]


def _typed_from_channel(base_key: str) -> str:
    """Text the user had typed in the grid dropdown (once per hand-over), else ''."""
    raw = str(st.session_state.get(f"{base_key}__typed_channel", "") or "")
    used_key = f"{base_key}__typed_used"
    if not raw or st.session_state.get(used_key) == raw:
        return ""
    return raw.split(_CHANNEL_SEP, 1)[0].strip()


def _render_typed_channel(base_key: str) -> None:
    """Hidden input the menu script writes the grid's typed filter text into."""
    with st.container(key=f"axiom_item_channel_{_key_hash(base_key)}"):
        st.text_input(
            "typed item channel",
            key=f"{base_key}__typed_channel",
            label_visibility="collapsed",
        )


def _resolve_item_name(typed: str, existing_items: list[str]) -> str:
    """Reuse the existing spelling when the typed name matches an Item case-insensitively."""
    for item in existing_items:
        if item.lower() == typed.lower():
            return item
    return typed


_OPEN_DIALOG_KEY = "_axiom_item_dialog_base_key"


def _on_dialog_dismiss() -> None:
    """X / Esc on the pop-up: flag it so the next run doesn't immediately reopen it."""
    base_key = st.session_state.get(_OPEN_DIALOG_KEY)
    if base_key:
        st.session_state[f"{base_key}__dialog_dismissed"] = True


@st.dialog("➕ Add a new Item", width="medium", on_dismiss=_on_dialog_dismiss)
def _add_item_dialog(
    flagged_desc: list[str],
    default_name: str,
    entity: str,
    base_key: str,
    existing_items: list[str],
    on_apply: Callable[[str], None],
) -> None:
    """Pop-up: type the new Item name, Save → saved to the list and applied to the row(s)."""
    for desc in flagged_desc[:3]:
        st.caption(f"Row: `{desc[:140]}`")
    if len(flagged_desc) > 3:
        st.caption(f"…and {len(flagged_desc) - 3} more row(s).")
    with st.form(key=f"{base_key}__new_item_form_{editor_nonce(base_key)}", border=False):
        typed = st.text_input(
            "What is this item?",
            value=default_name,
            placeholder="e.g. Bank Charges, Pest Control, Smoke Alarm Check",
            help="Saved to your Item list so it appears in the dropdown for future categorizations.",
        )
        saved = st.form_submit_button("💾 Save new item", type="primary", use_container_width=True)
    if st.button("Cancel (leave as Uncategorized)", key=f"{base_key}__new_item_cancel", use_container_width=True):
        _finish(base_key, on_apply, "Uncategorized")
    if not saved:
        return
    cleaned = (typed or "").strip()
    if not cleaned or cleaned == ADD_NEW_ITEM_OPTION:
        st.error("Type the Item name first (e.g. 'Bank Charges').")
        return
    name = _resolve_item_name(cleaned, existing_items)
    ok, msg = add_entity_account_code(name, entity=entity)
    if not ok and "already exists" not in msg:
        st.error(msg)
        return
    st.session_state["_axiom_item_added_notice"] = f"Saved new Item '{name}' to your list."
    _finish(base_key, on_apply, name)


def _finish(base_key: str, on_apply: Callable[[str], None], value: str) -> None:
    """Apply ``value`` to the flagged rows, mark the hand-over used and rebuild the grid."""
    st.session_state[f"{base_key}__typed_used"] = st.session_state.get(f"{base_key}__typed_channel", "")
    on_apply(value)
    bump_editor_nonce(base_key)
    st.rerun()


def render_add_item_prompt(
    edited_df: pd.DataFrame,
    entity: str,
    base_key: str,
    existing_items: list[str],
    on_apply: Callable[[str], None],
) -> None:
    """
    Call right after the data editor. When rows picked "➕ Add new item…", opens
    the pop-up; ``on_apply(name)`` must write ``name`` into those rows (e.g. via
    ``replace_add_item_sentinel``). Closing the pop-up leaves them Uncategorized.
    """
    notice = st.session_state.pop("_axiom_item_added_notice", None)
    if notice:
        st.toast(notice, icon="✅")
    _render_typed_channel(base_key)
    if _CODE_COL not in edited_df.columns:
        return
    flagged = edited_df[edited_df[_CODE_COL].astype(str) == ADD_NEW_ITEM_OPTION]
    if flagged.empty:
        return
    if st.session_state.pop(f"{base_key}__dialog_dismissed", False):
        # Pop-up closed with X / Esc: don't reopen it, leave the row(s) Uncategorized
        _finish(base_key, on_apply, "Uncategorized")
    st.session_state[_OPEN_DIALOG_KEY] = base_key
    choices = [o for o in dict.fromkeys(existing_items) if o and o != ADD_NEW_ITEM_OPTION]
    descs = flagged["Description"].astype(str).tolist() if "Description" in flagged.columns else []
    _add_item_dialog(descs, _typed_from_channel(base_key), entity, base_key, choices, on_apply)
