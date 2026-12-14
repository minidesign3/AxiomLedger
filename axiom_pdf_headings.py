"""
axiom_pdf_headings
==================

Property headings printed in PM statement PDFs (e.g. ``9 Damien Way, Weymouth``)
and how each one was matched to an entity property.

* ``confirmed`` — the user picked the property for this exact heading once; it is
  stored per entity in the memory store and always wins from then on.
* ``exact``     — the configured property name appears in the heading.
* ``alias``     — one of the property's configured shorthand aliases appears.
* ``guessed``   — only derived house/street-name tokens matched; double-check.
* ``none``      — nothing matched (row is Unassigned).
"""

from __future__ import annotations

import re

from axiom_core import UNASSIGNED_PROPERTY
from axiom_pdf_layout import normalise_text

STORE_KEY = "entity_pdf_heading_properties"
METHOD_BADGES = {
    "confirmed": "🟢 confirmed by you",
    "exact": "🟢 exact name",
    "alias": "🟢 alias match",
    "guessed": "🟡 guessed — confirm",
    "none": "🔴 no match",
}
SURE_METHODS = ("confirmed", "exact", "alias")


def _entity(entity: str | None) -> str:
    from axiom_state import get_active_entity

    return get_active_entity(entity)


def get_confirmed_headings(entity: str | None = None) -> dict[str, str]:
    """Normalised heading text -> property the user confirmed for it."""
    from axiom_memory import _load_memory_store

    store = _load_memory_store()
    by_entity = store.get(STORE_KEY) if isinstance(store.get(STORE_KEY), dict) else {}
    found = by_entity.get(_entity(entity), {})
    return dict(found) if isinstance(found, dict) else {}


def lookup_confirmed_heading(heading: str, entity: str | None = None) -> str | None:
    key = normalise_text(heading)
    if not key:
        return None
    try:
        return get_confirmed_headings(entity).get(key)
    except Exception:
        return None


def confirm_heading_property(heading: str, property_name: str, entity: str | None = None) -> None:
    """Remember that this printed heading always means ``property_name`` for the entity."""
    from axiom_memory import _load_memory_store, _save_memory_store

    key = normalise_text(heading)
    if not key or not str(property_name).strip():
        return
    store = _load_memory_store()
    by_entity = store.get(STORE_KEY)
    if not isinstance(by_entity, dict):
        by_entity = {}
        store[STORE_KEY] = by_entity
    resolved = _entity(entity)
    ent_map = dict(by_entity.get(resolved) or {})
    ent_map[key] = str(property_name).strip()
    by_entity[resolved] = ent_map
    _save_memory_store(store)


def _configured_aliases(property_name: str, entity: str | None) -> list[str]:
    try:
        from axiom_account_codes import get_property_aliases

        return [str(a).lower().strip() for a in get_property_aliases(entity).get(property_name, [])]
    except Exception:
        return []


def classify_heading_match(heading: str, property_name: str, entity: str | None = None) -> str:
    """Return how ``heading`` came to be matched to ``property_name`` (see module doc)."""
    if lookup_confirmed_heading(heading, entity):
        return "confirmed"
    if not property_name or property_name == UNASSIGNED_PROPERTY:
        return "none"
    head = normalise_text(heading)
    name = normalise_text(property_name)
    if _contains_phrase(head, name):
        return "exact"
    aliases = [a for a in _configured_aliases(property_name, entity) if len(a) >= 3 and a != name]
    if any(_contains_phrase(head, alias) for alias in aliases):
        return "alias"
    return "guessed"


def _contains_phrase(text: str, phrase: str) -> bool:
    """Whole-word containment, so '1 Test' doesn't count as exact inside '11 Test St'."""
    return bool(phrase) and re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", text) is not None
