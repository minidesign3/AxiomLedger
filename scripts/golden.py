#!/usr/bin/env python3
"""Golden statements: check, refresh or add known-correct import results.

    python scripts/golden.py                 # check every case (same as the test suite)
    python scripts/golden.py --update        # rewrite expected.json for every case (review the diff!)
    python scripts/golden.py --update CASE   # only one case
    python scripts/golden.py --add fixtures/sanitized_statement.pdf --name westpac_2026 \\
        [--file-name "Original name.pdf"] [--jurisdiction NZ]

Only add SANITIZED files (scripts/sanitize_fixture.py) — never a real statement.
After --add, compare the printed totals with the totals printed on the real
statement; only then commit the case.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from axiom_golden import CASES_DIR, compare, list_cases, run_case, write_expected  # noqa: E402


def _print_summary(name: str, s: dict) -> None:
    print(f"\n== {name}: {s['status']} · {s['rows']} rows · in {s.get('money_in')} · out {s.get('money_out')} "
          f"· net {s.get('net')} · {s.get('first_date')} → {s.get('last_date')} · account {s.get('account')!r}")
    for c in s.get("checks", []):
        print(f"   {'✅' if c['ok'] else '❌'} {c['label']}: source {c['source']} vs imported {c['imported']}")


def _check() -> int:
    failed = 0
    for case in list_cases():
        expected_path = case / "expected.json"
        if not expected_path.is_file():
            print(f"!! {case.name}: no expected.json (run --update {case.name})")
            failed += 1
            continue
        diffs = compare(run_case(case), json.loads(expected_path.read_text(encoding="utf-8")))
        print(f"{'OK  ' if not diffs else 'FAIL'} {case.name}")
        for d in diffs:
            print(f"     {d}")
        failed += bool(diffs)
    print(f"\n{len(list_cases()) - failed} passed, {failed} failed")
    return 1 if failed else 0


def _update(only: str | None) -> int:
    for case in list_cases():
        if only and case.name != only:
            continue
        _print_summary(case.name, write_expected(case))
    return 0


def _add(src: Path, name: str, file_name: str | None, jurisdiction: str) -> int:
    if not src.name.startswith("sanitized_"):
        print("Refusing: only sanitized files (fixtures/sanitized_*) can become golden cases.")
        return 2
    case = CASES_DIR / name
    case.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(src, case / f"input{src.suffix.lower()}")
    meta = {"origin": "sanitized", "file_name": file_name or src.name, "jurisdiction": jurisdiction,
            "description": "Sanitized copy of a real statement — totals checked by hand against the original"}
    (case / "case.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    _print_summary(name, write_expected(case))
    print("\nNow compare these totals with the totals printed on the real statement before committing.")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--update", nargs="?", const="", default=None, metavar="CASE")
    ap.add_argument("--add", type=Path)
    ap.add_argument("--name")
    ap.add_argument("--file-name")
    ap.add_argument("--jurisdiction", default="NZ", choices=("NZ", "US"))
    args = ap.parse_args(argv)
    if args.add:
        if not args.name:
            ap.error("--add needs --name")
        return _add(args.add, args.name, args.file_name, args.jurisdiction)
    if args.update is not None:
        return _update(args.update or None)
    return _check()


if __name__ == "__main__":
    sys.exit(main())
