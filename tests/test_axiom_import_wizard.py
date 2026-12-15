"""Phase 3: staged import (Drop -> Check -> Add to ledger) — staging logic and wizard screens."""

from __future__ import annotations

import pandas as pd
import pytest
from ui_recorder import FakeSt, run_render

import axiom_dataframe
import axiom_import_stage as stage
import axiom_ui_import_wizard as wizard
import axiom_ui_import_wizard_detail as detail
import axiom_ui_verify
import axiom_upload
from axiom_account_detect import detect_account, same_account
from axiom_core import STANDARD_COLUMNS, UNASSIGNED_PROPERTY
from axiom_verify import apply_statement_balances

ENTITY, YEAR = "Alpha Trust", "2026"
WITH_BAL = b"Date,Amount,Description,Balance\n2025-01-01,-10.00,Power,90.00\n2025-01-02,50.00,Rent,140.00\n"
NO_BAL = b"Date,Amount,Description\n2025-01-01,-10.00,Power\n2025-01-02,50.00,Rent\n"


class _Up:
    def __init__(self, name: str, data: bytes):
        self.name, self._data, self.type = name, data, "text/csv"

    def getvalue(self) -> bytes:
        return self._data


@pytest.fixture(autouse=True)
def _no_side_effects(monkeypatch):
    """Staging must never touch the vault, SQLite or the ledger."""
    def boom(*a, **k):
        raise AssertionError("staging wrote something")

    monkeypatch.setattr(axiom_dataframe, "detect_property_from_text", lambda text: UNASSIGNED_PROPERTY)
    monkeypatch.setattr(axiom_upload, "apply_rule_categorization", lambda df, **k: df)
    monkeypatch.setattr(axiom_upload.st, "session_state", {"google_genai_api_key": ""})
    monkeypatch.setattr(axiom_upload, "_save_raw_file_to_vault", boom)
    monkeypatch.setattr(axiom_upload, "_save_file_record_to_sqlite", boom)
    monkeypatch.setattr(axiom_upload, "sync_entity_ledger_from_files", boom)


def _stage(name, data, files=None, staged=None):
    return stage.stage_upload(name, data, "text/csv", ENTITY, files or [], staged if staged is not None else [])


def _rec(name, data, rows, account=""):
    df = pd.DataFrame([[d, a, s, UNASSIGNED_PROPERTY, ""] for d, a, s in rows], columns=STANDARD_COLUMNS)
    return {"id": f"id-{name}", "name": name, "bucket": "csv", "df": df, "raw_bytes": data, "account": account}


# --------------------------------------------------------------------------- #
# Staging
# --------------------------------------------------------------------------- #
def test_staging_verifies_without_saving_anything():
    item = _stage("12-3011-0123456-50.csv", WITH_BAL)
    assert stage.item_status(item) == "verified"
    assert item["account"] == "ASB 12-3011-0123456-50"
    assert stage.commit_blockers([item], []) == []


def test_needs_statement_balance_blocks_until_typed():
    item = _stage("export.csv", NO_BAL)
    assert stage.item_status(item) == "needs_input"
    assert "type the statement's opening & closing balance" in stage.commit_blockers([item], [])[0]
    item["proof"] = apply_statement_balances(item["proof"], 100.0, 140.0)
    assert stage.commit_blockers([item], []) == []


def test_already_imported_and_in_batch_duplicates_are_skipped():
    files = [_rec("a.csv", NO_BAL, [])]
    again = _stage("a.csv", NO_BAL, files)
    renamed = _stage("copy.csv", NO_BAL, files)
    assert (again["skip"], renamed["skip"]) == ("already", "duplicate")
    first = _stage("b.csv", WITH_BAL)
    twin = _stage("b-copy.csv", WITH_BAL, staged=[first])
    assert twin["skip"] == "duplicate" and "in this batch" in twin["skip_detail"]
    assert stage.importable([again, renamed, first, twin]) == [first]


def test_earlier_failed_read_is_replaced_and_name_clashes_are_renamed():
    failed = _rec("a.csv", NO_BAL, [])
    failed["note"] = "Saved to Vault (parse warning: boom)"
    item = _stage("a.csv", NO_BAL, [failed])
    assert item["replace_id"] == "id-a.csv" and item["name"] == "a.csv" and not item["skip"]
    other = _stage("a.csv", WITH_BAL, [_rec("a.csv", b"different", [])])
    assert other["name"] == "a (2).csv"


def test_overlap_with_same_account_blocks_until_marked_different():
    existing = _rec("old.csv", b"old", [["2025-01-01", -10.0, "Power"]], account="ASB 12-3011-0123456-50")
    item = _stage("12-3011-0123456-50 new.csv", WITH_BAL, [existing])
    assert stage.staged_overlaps([item], [existing])
    assert any("appear in both" in b for b in stage.commit_blockers([item], [existing]))
    item["proof"]["overlap_ok"] = {"old.csv": {"reason": "Separate", "rows": 1}}
    assert stage.commit_blockers([item], [existing]) == []


def test_statements_of_different_accounts_never_overlap():
    existing = _rec("anz.csv", b"old", [["2025-01-01", -10.0, "Power"]], account="ANZ 01-0123-0456789-00")
    item = _stage("12-3011-0123456-50 new.csv", WITH_BAL, [existing])
    assert stage.staged_overlaps([item], [existing]) == {}


def test_commit_saves_each_file_and_syncs_once(monkeypatch):
    files, saved, synced, deleted = [], [], [], []
    failed = _rec("a.csv", NO_BAL, [])
    failed["note"] = "no structured table"
    files.append(failed)
    items = [_stage("a.csv", NO_BAL, files), _stage("b.csv", WITH_BAL, files)]
    items.append(_stage("b2.csv", WITH_BAL, files, staged=list(items)))
    monkeypatch.setattr(axiom_upload, "_save_raw_file_to_vault", lambda e, y, b, n, d: f"vault/{n}")
    monkeypatch.setattr(axiom_upload, "_save_file_record_to_sqlite", lambda e, y, r: saved.append(r["name"]))
    monkeypatch.setattr("axiom_ingestion.get_entity_uploaded_files", lambda e, y: files)
    monkeypatch.setattr("axiom_ingestion.sync_entity_ledger_from_files", lambda e, y: synced.append((e, y)))
    monkeypatch.setattr("axiom_db._delete_file_record_from_sqlite", lambda fid, **k: deleted.append(fid))
    done = stage.commit_items(items, ENTITY, YEAR)
    assert done == {"files": 2, "rows": 4, "skipped": 1}
    assert saved == ["a.csv", "b.csv"] and deleted == ["id-a.csv"] and synced == [(ENTITY, YEAR)]
    assert [r["name"] for r in files] == ["a.csv", "b.csv"] and files[1]["account"] == ""


def test_account_detection_rules():
    assert detect_account("x.csv", "Bank 12; Branch 3011; Account 0123456-50") == "ASB 12-3011-0123456-50"
    assert detect_account("x.csv", "Date,Amount\n2025-01-01,1234567890123456") == ""
    assert same_account("", "ANZ 01-0123-0456789-00")
    assert not same_account("ASB 12-3011-0123456-50", "ANZ 01-0123-0456789-00")


# --------------------------------------------------------------------------- #
# Wizard screens
# --------------------------------------------------------------------------- #
def _fake(monkeypatch, **kw) -> FakeSt:
    fake = FakeSt(**kw)
    for mod in (wizard, detail, axiom_ui_verify):
        monkeypatch.setattr(mod, "st", fake)
    monkeypatch.setattr(wizard, "get_entity_uploaded_files", lambda e, y: [])
    return fake


def _texts(log, event):
    return [e[1][0] for e in log if e[0] == event and e[1] and isinstance(e[1][0], str)]


def test_drop_and_check_stages_files(monkeypatch):
    key = f"ing_wizard_drop_{ENTITY}_{YEAR}_0"
    fake = _fake(monkeypatch, values={key: [_Up("b.csv", WITH_BAL)]}, clicks={"ing_wizard_check_0"})
    log = run_render(wizard.render_import_wizard, fake, ENTITY, YEAR, "ing")
    items = fake.session_state[stage.stage_key(ENTITY, YEAR)]
    assert [i["name"] for i in items] == ["b.csv"] and log[-1] == ("RERUN_ABORT",)


def test_check_step_blocks_add_until_ready(monkeypatch):
    item = _stage("export.csv", NO_BAL)
    fake = _fake(monkeypatch, session={stage.stage_key(ENTITY, YEAR): [item]})
    log = run_render(wizard.render_import_wizard, fake, ENTITY, YEAR, "ing")
    add = next(e for e in log if e[0] == "button" and e[1][0].startswith("➕ Add"))
    assert add[2]["disabled"] is True
    assert any("Before adding to the ledger" in t for t in _texts(log, "warning"))
    assert any(e[0] == "number_input" for e in log)  # statement balances offered


def test_add_commits_and_clears_batch(monkeypatch):
    item = _stage("b.csv", WITH_BAL)
    calls = []
    fake = _fake(monkeypatch, session={stage.stage_key(ENTITY, YEAR): [item]}, clicks={"ing_wizard_commit"})
    monkeypatch.setattr(wizard, "commit_items", lambda items, e, y: calls.append(len(items)) or
                        {"files": 1, "rows": 2, "skipped": 0})
    run_render(wizard.render_import_wizard, fake, ENTITY, YEAR, "ing")
    assert calls == [1] and fake.session_state[stage.stage_key(ENTITY, YEAR)] == []
    assert "Added 1 file(s) (2 rows)" in fake.session_state[f"{stage.stage_key(ENTITY, YEAR)}::msg"]


def test_rows_on_failing_days_are_flagged():
    df = pd.DataFrame({"Date": ["2025-01-01", "2025-01-02"], "Amount": [1.0, 2.0]})
    proof = {"checks": [{"ok": False, "dates": ["2025-01-02"]}, {"ok": True, "dates": ["2025-01-01"]}]}
    assert detail.rows_with_flags(df, proof)["Check"].tolist() == ["", "❌"]
