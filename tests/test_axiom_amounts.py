"""Strict money parsing, column matching and overlap detection (import Phase 1)."""

from __future__ import annotations

import pandas as pd
import pytest

import axiom_dataframe
from axiom_amounts import amount_issues, find_balance_column, parse_amount, to_cents
from axiom_core import STANDARD_COLUMNS, UNASSIGNED_PROPERTY
from axiom_dedupe import overlapping_statements, unique_file_name


@pytest.fixture(autouse=True)
def _stub_property_detection(monkeypatch):
    monkeypatch.setattr(axiom_dataframe, "detect_property_from_text", lambda text: UNASSIGNED_PROPERTY)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1234.56", 1234.56), ("1,234.56", 1234.56), ("-1,234.56", -1234.56), ("$1,234.56", 1234.56),
        ("-$12.50", -12.5), ("$-12.50", -12.5), ("(45.00)", -45.0), ("45.00-", -45.0),
        ("12.50 DR", -12.5), ("12.50 CR", 12.5), ("NZ$ 1,000", 1000.0), ("USD 99.99", 99.99),
        (".50", 0.5), (1250, 1250.0), (-12.5, -12.5), (0.1 + 0.2, 0.3),
        ("", 0.0), ("-", 0.0), (None, 0.0), (float("nan"), 0.0),
    ],
)
def test_parse_amount_reads_exact_values(raw, expected):
    assert parse_amount(raw) == expected


@pytest.mark.parametrize("raw", ["1,234.5O", "1.234,56", "12,34.5", "abc", "12.50 USD extra", "1-2", "$"])
def test_parse_amount_never_guesses(raw):
    assert parse_amount(raw) is None


def test_to_cents_has_no_negative_zero():
    assert str(to_cents(-0.0)) == "0.0"
    assert to_cents(0.125 + 0.0000001) == 0.13


def test_amount_issues():
    assert amount_issues(pd.Series(["1.00", "1,234.5O", ""])) == [(1, "1,234.5O")]


def test_find_balance_column():
    assert find_balance_column(["Date", "Amount", "Balance"]) == "Balance"
    assert find_balance_column(["Date", "Running Balance (NZD)"]) == "Running Balance (NZD)"
    assert find_balance_column(["Date", "Available Balance", "Opening Balance"]) is None
    assert find_balance_column(["Date", "Amount"]) is None


def test_debit_only_csv_does_not_read_description_as_credit():
    raw = pd.DataFrame({
        "Date": ["01/02/2025", "02/02/2025"],
        "Description": ["Rent 12.50 ref", "Power"],
        "Debit": ["", "80.00"],
    })
    out = axiom_dataframe.normalize_financial_dataframe(raw)
    assert out["Amount"].tolist() == [0.0, -80.0]
    assert out["Description"].tolist() == ["Rent 12.50 ref", "Power"]


def test_word_match_finds_labelled_money_columns_but_not_dates_or_balances():
    raw = pd.DataFrame({
        "Value Date": ["2025-02-01", "2025-02-02"],
        "Details": ["Wage", "Shop"],
        "Money In (NZD)": ["100.00", ""],
        "Money Out (NZD)": ["", "25.10"],
        "Running Balance": ["100.00", "74.90"],
    })
    out = axiom_dataframe.normalize_financial_dataframe(raw)
    assert out["Amount"].tolist() == [100.0, -25.1]
    assert out.attrs["balances"] == [100.0, 74.9]
    assert out["Date"].tolist() == ["2025-02-01", "2025-02-02"]


def test_unreadable_amount_is_zero_and_reported():
    raw = pd.DataFrame({"Date": ["01/02/2025", "02/02/2025"], "Amount": ["1,234.5O", "0.10"],
                        "Description": ["Typo", "Ok"]})
    out = axiom_dataframe.normalize_financial_dataframe(raw)
    assert out["Amount"].tolist() == [0.0, 0.1]
    assert out.attrs["amount_issues"] == [{"raw": "1,234.5O", "date": "01/02/2025", "description": "Typo"}]


def test_sums_are_cent_exact():
    raw = pd.DataFrame({"Date": ["d"] * 10, "Amount": ["0.10"] * 10, "Description": ["x"] * 10})
    out = axiom_dataframe.normalize_financial_dataframe(raw)
    assert round(out["Amount"].sum(), 2) == 1.0


def test_unique_file_name():
    assert unique_file_name("Export.csv", ["other.csv"]) == "Export.csv"
    assert unique_file_name("Export.csv", ["export.csv"]) == "Export (2).csv"
    assert unique_file_name("Export.csv", ["Export.csv", "Export (2).csv"]) == "Export (3).csv"


def _rec(name, rows, bucket="csv"):
    return {"name": name, "bucket": bucket, "df": pd.DataFrame(rows, columns=STANDARD_COLUMNS)}


def test_overlapping_statements_counts_shared_rows_once():
    shared = [["2025-04-01", -50.0, "Power  Co", "", ""], ["2025-04-02", 1000.0, "Rent", "", ""]]
    a = _rec("jan-jun.csv", [["2025-01-01", -5.0, "Fee", "", ""], *shared])
    b = _rec("apr-dec.csv", [*shared, ["2025-09-01", -7.0, "Fee", "", ""]])
    c = _rec("pm.pdf", shared, bucket="pdf")
    hits = overlapping_statements([a, b, c])
    assert len(hits) == 1
    assert hits[0]["files"] == ("jan-jun.csv", "apr-dec.csv")
    assert hits[0]["rows"] == 2 and hits[0]["total"] == 950.0
    assert (hits[0]["first"], hits[0]["last"]) == ("2025-04-01", "2025-04-02")


def test_no_overlap_for_opposite_signs_or_zero_rows():
    a = _rec("a.csv", [["2025-04-01", -50.0, "Transfer", "", ""], ["2025-04-01", 0.0, "x", "", ""]])
    b = _rec("b.csv", [["2025-04-01", 50.0, "Transfer", "", ""], ["2025-04-01", 0.0, "x", "", ""]])
    assert overlapping_statements([a, b]) == []


# --------------------------------------------------------------------------- #
# Phase 1 follow-up fixes
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("raw", "expected"),
    [("2.675", 2.68), (2.675, 2.68), ("1.005", 1.01), (0.125, 0.13), (-0.005, -0.01), ("(2.675)", -2.68)],
)
def test_rounding_is_half_up_like_a_bank(raw, expected):
    assert parse_amount(raw) == expected


def test_infinite_number_is_unreadable_not_a_crash():
    assert parse_amount(float("inf")) is None


def test_coded_workbook_reports_unreadable_amounts(monkeypatch):
    import axiom_workbook

    monkeypatch.setattr(axiom_workbook, "detect_property_from_text", lambda *a, **k: UNASSIGNED_PROPERTY)
    sheet = pd.DataFrame([
        ["Date", "Payee", "Amount", "Code"],
        ["2025-01-01", "Power Co", "-80.00", "Electricity"],
        ["2025-01-02", "Rent", "1,234.5O", "Rent"],
    ])
    monkeypatch.setattr(axiom_workbook.pd, "read_excel", lambda *a, **k: {"Bank": sheet})
    parsed = axiom_workbook.parse_coded_workbook_sheets(b"xlsx", filename="Codes.xlsx", entity="E")
    issues = parsed["combined_bank_df"].attrs["amount_issues"]
    assert issues == [{"raw": "1,234.5O", "date": "2025-01-02", "description": "Rent"}]
