# Axiom Ledger

A local, encrypted property-accounting workspace built with **Streamlit**. It
ingests bank CSVs, PDFs, screenshots and spreadsheets, auto-sorts them onto a
4-column upload board, applies deterministic + AI-assisted categorization to a
per-entity master ledger (NZ IRD / US IRS), and tracks a NZ property-loan /
mortgage registry with expiry email reminders.

## Requirements

- Python 3.10+
- A local virtual environment with the pinned dependencies in
  [`requirements.txt`](requirements.txt).

## Setup & run

```bash
python -m venv .venv
./.venv/bin/pip install -r requirements.txt
./.venv/bin/streamlit run app.py   # or: bash start.sh
```

## Configuration (environment variables)

| Variable | Purpose | Default |
|----------|---------|---------|
| `AXIOM_ADMIN_BCRYPT_HASH` | Bcrypt hash for the bootstrap admin login. **Set this in production.** | built-in bootstrap hash |
| `AXIOM_CODES_XLSX` | Absolute path to an optional `Codes.xlsx` auto-import workbook. | legacy desktop path |
| `AXIOM_DEBUG` | Set to `1` to show the demo **Background Jobs** page in navigation. | off |
| AI / SMTP settings | Managed in-app via the ⚙ Settings drawer and persisted in the local store. | — |

## Project layout

```
app.py                     # Router: login gate, sidebar/header chrome, st.navigation
axiom_nav.py               # Page registry + switch_page constants
views/inbox.py             # 📥 Inbox — upload & 4-column file board
views/ledger.py            # ✅ Review & Ledger — master ledger, accountant export, properties, rules
views/loans.py             # 🏦 Loans — NZ loan & mortgage registry
views/jobs.py              # 🛠 Background Jobs — demo supervisor (only with AXIOM_DEBUG=1)
axiom_core.py              # Pure, stateless, unit-tested helpers (no Streamlit)
utils.py                   # Application module (DB, auth, AI/OCR, loans, UI)
scripts/sanitize_fixture.py# Generates sanitized fixtures for safe development
tests/                     # Pytest unit tests (pure helpers only — never touch real data)
```

> **Note:** `utils.py` is a large legacy module being incrementally decomposed.
> `axiom_core.py` is the first extracted, fully testable slice; new pure logic
> should land there (or future `axiom/` sub-modules) rather than growing `utils`.

## Importing files (Inbox)

1. **Drop files** — any mix of bank CSVs, PDF statements, spreadsheets and screenshots.
2. **Check figures** — every file is read and checked against its own numbers
   (bank running balance, printed statement totals, or the opening/closing balance
   you type from the statement): ✅ verified · 🟡 needs statement balance ·
   ❌ doesn't add up · ⏭ skipped (already imported / duplicate). Files that repeat
   another statement's rows (same account) are flagged. Nothing is saved yet.
3. **Add to ledger** — enabled once every file is ✅, or ☑️ accepted with a written reason.

After import, every row keeps a permanent id and the values it was imported with; every
change (any screen) is written to a change log (`axiom_audit`, `axiom_audit_store`), shown
under **🕓 Change history** on each file and in the accountant pack ("Changes from import",
"Change Log"). **📅 Statement coverage** shows months per bank account and flags balance
jumps between statements (missing statement) — `axiom_coverage`.

**✅ Ready for accountant?** (sidebar) gives one verdict for the year: a traffic light per
area (files, bank statements, double counting, coding, dates, rent check, transfers,
changes after import), a numbered to-do list with where to fix each item, the bank
accounts tab (coverage + the bank's year-end balance you type, which must match), totals
per property, the rent check and the Accountant Pack (with "Figures Check" and
"Bank Accounts" sheets) — `axiom_readiness`, `axiom_ui_ready`, `views/ready.py`.

Modules: `axiom_import_stage` (holding area), `axiom_verify` / `axiom_verify_run`
(checks), `axiom_account_detect`, UI in `axiom_ui_import_wizard*` and `axiom_ui_verify*`.

## Testing & linting

```bash
./.venv/bin/pytest            # unit + golden statements + randomised statements (no DB, no network)
./.venv/bin/python scripts/golden.py   # golden statements only, with a plain-words diff
./.venv/bin/ruff check .      # lint
./.venv/bin/black .           # format
./.venv/bin/mypy axiom_core.py
```

## Data privacy

Real user / financial data (databases, `data/`, `exports/`, `uploads/`,
`statements/`, `logs/`, secrets, spreadsheets, PDFs) must **never** be read,
printed, or committed. See [`AGENTS.md`](AGENTS.md). Development uses source,
schemas, `.env.example`, and sanitized fixtures from
`scripts/sanitize_fixture.py` only. Tests must stay DB-free.
