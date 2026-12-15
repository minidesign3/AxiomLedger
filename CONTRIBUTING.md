# Contributing to Axiom Ledger

## Code layout rules (enforced in CI)

These rules exist because the project once had a single **11,000-line
`utils.py`** God-module. They prevent that from ever recurring.

1. **No Python file over 500 lines; 400 lines is the early-warning alert.**
   Enforced by `scripts/check_file_length.py` (and pre-commit + CI). Files
   over 400 lines print a non-fatal `::warning::` so growth gets caught before
   it becomes a problem; files over 500 lines **fail** the build. A file that
   must temporarily exceed 500 goes in `.axiom_file_length_allow.txt` with an
   explicit ceiling that may only ever **shrink** (run the script with
   `--tighten` to ratchet it down, never up). The goal is to empty that file.

2. **No giant functions.** Ruff enforces `C901` (complexity ≤ 15),
   `PLR0915` (≤ 80 statements), `PLR0912` (≤ 20 branches), `PLR0913`
   (≤ 8 arguments). Split UI render functions into focused sub-renderers.

3. **One responsibility per module.** Persistence, auth, parsing, OCR, a single
   UI view, etc. each live in their own `axiom_*.py`. Never mix SQLite + SMTP +
   LLM + CSS + Streamlit views in one file again.

4. **`utils.py` is a shim.** It only re-exports from the `axiom_*` modules so
   legacy `from utils import ...` call sites keep working. Put new code in a
   focused module, not in `utils.py`.

## Decomposition workflow (phases D0-D23, see `plan.md` §10)

Each phase extracts one slice of `utils.py` into a new `axiom_*` module behind
the re-export shim, then must pass the acceptance gate:

```
# once, before the first extraction (D1):
python scripts/snapshot_baseline.py

# after each extraction:
python scripts/gate.py --module axiom_<new_module>
# add --allow-changed <name> ... for intentional logic edits you reviewed
```

`scripts/gate.py` runs, in order: `py_compile`, `ruff`, the file-length guard,
the baseline **byte-identity** check (proves moved functions were not
paraphrased), an **import-order identity** check (the new module's symbols must
be the same objects as `utils.<name>` whether `utils` or the module is imported
first — catches circular-import mistakes), and `pytest`. Ship only on
`GATE PASSED`.

## Changing how figures are read (golden statements)

Every change to parsing, normalising or verification must keep the **golden
statements** passing (`tests/test_golden.py`, also in CI): real-shaped files in
`fixtures/sanitized_golden/<case>/` with their known-correct result.

```bash
python scripts/golden.py                      # check all cases, plain-words diff on failure
python scripts/golden.py --update CASE        # intended change: rewrite expected.json, review the diff
python scripts/make_synthetic_goldens.py      # regenerate the synthetic inputs
```

Adding a real layout (e.g. a new bank or property manager):

```bash
python scripts/sanitize_fixture.py ~/Downloads/statement.pdf        # -> fixtures/sanitized_statement.pdf
python scripts/golden.py --add fixtures/sanitized_statement.pdf --name westpac_2026
```

Check the kept-words list the sanitizer prints, and compare the totals that
`--add` prints with the totals printed on the real statement before committing.
A new statement layout only counts as ✅ once it records its own total check
(`attach_check`), and `test_every_known_pdf_layout_has_a_verified_golden`
fails until it has a golden case. `tests/test_randomized_statements.py` must
also stay green: imported totals equal source totals, and damage is caught.

## Circular-import rule

A module that `utils.py` imports at its own import time, but which itself needs a
session/state helper defined in `utils.py` (e.g. `get_active_entity`), must use a
**function-body-scoped `import utils`**, never a top-level one. See
`axiom_loan_crud.py` for the canonical pattern.

## Data privacy

See `AGENTS.md`. Tests use temp SQLite / sanitised fixtures only. Never read
`data/`, `*.db`, exports, or secrets. All network clients (Gemini / OpenAI /
SMTP) are monkeypatched in tests — no real network calls.
