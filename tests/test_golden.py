"""Golden statements: every case in fixtures/sanitized_golden must import exactly as recorded.

A failure here means a code change altered imported figures, row counts, a check
or a verification status for a real-shaped statement. If the change is intended,
run `python scripts/golden.py --update CASE`, review the diff of expected.json,
and commit it together with the code change.
"""

from __future__ import annotations

import json

import pytest

from axiom_golden import case_meta, compare, list_cases, run_case
from axiom_pm_statements import _LAYOUT_NAMES
from axiom_verify import VERIFIED

CASES = list_cases()


def test_there_are_golden_cases():
    assert len(CASES) >= 15


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_golden_case(case):
    expected = json.loads((case / "expected.json").read_text(encoding="utf-8"))
    diffs = compare(run_case(case), expected)
    assert not diffs, f"{case.name} changed:\n  " + "\n  ".join(diffs)


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_verified_means_tied_to_a_source_figure(case):
    """✅ only ever comes from a passing check against a figure printed in the source (or typed)."""
    summary = json.loads((case / "expected.json").read_text(encoding="utf-8"))
    if summary["status"] == VERIFIED:
        assert any(c["ok"] and c["source"] is not None for c in summary["checks"])
        assert all(c["ok"] for c in summary["checks"])


def test_every_known_pdf_layout_has_a_verified_golden():
    """A new statement layout needs its own golden case that ties to the statement's totals."""
    verified_sources = set()
    for case in CASES:
        summary = json.loads((case / "expected.json").read_text(encoding="utf-8"))
        if summary["status"] == VERIFIED and summary.get("method") == "statement totals":
            verified_sources.add(summary["source"])
    missing = {name for key, name in _LAYOUT_NAMES.items() if key != "generic_tables"} - verified_sources
    assert not missing, f"Layouts without a verified golden statement: {sorted(missing)}"


def test_must_fail_cases_really_fail():
    """Cases built to be wrong must never be reported as verified."""
    for case in CASES:
        if "must fail" in case_meta(case).get("description", ""):
            assert json.loads((case / "expected.json").read_text(encoding="utf-8"))["status"] == "mismatch", case.name
