#!/usr/bin/env python3
"""Write the synthetic golden statements into fixtures/sanitized_golden/<case>/.

Every name, address, account number and amount here is made up; the files only
mimic real export layouts (NZ bank CSVs, a US card export, property-manager PDF
statements). Run, review the printed summaries, then `python scripts/golden.py --update`
writes each case's expected.json.

    python scripts/make_synthetic_goldens.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from axiom_fixture_pdf import Word, text_page, write_pdf  # noqa: E402
from axiom_golden import CASES_DIR  # noqa: E402

# Rows shared by the bank CSVs: (date ISO, amount, payee, memo)
ROWS = [
    ("2025-04-02", 650.00, "SAMPLE TENANT", "RENT 1 TEST ST"),
    ("2025-04-05", -123.45, "SAMPLE POWER CO", "POWER APR"),
    ("2025-04-09", -1234.56, "SAMPLE BANK LOAN", "LOAN REPAYMENT"),
    ("2025-04-16", 650.00, "SAMPLE TENANT", "RENT 1 TEST ST"),
    ("2025-04-20", -87.10, "SAMPLE COUNCIL", "RATES Q1"),
    ("2025-04-30", 0.42, "SAMPLE BANK", "INTEREST"),
]
OPENING = 2000.00


def _balances(rows, opening=OPENING):
    out, bal = [], opening
    for r in rows:
        bal = round(bal + r[1], 2)
        out.append(bal)
    return out


def _dmy(iso):
    y, m, d = iso.split("-")
    return f"{d}/{m}/{y}"


def _mdy(iso):
    y, m, d = iso.split("-")
    return f"{m}/{d}/{y}"


def _case(name, file_bytes, ext, meta):
    folder = CASES_DIR / name
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("input.*"):
        old.unlink()
    (folder / f"input{ext}").write_bytes(file_bytes)
    (folder / "case.json").write_text(json.dumps({"origin": "synthetic", **meta}, indent=2) + "\n", encoding="utf-8")


def bank_csvs():
    bal = _balances(ROWS)
    asb = ["Created date / time : 15 April 2026 / 10:12:31", "Bank 12; Branch 3011; Account 0123456-50 (Streamline)",
           "From date 20250401", "To date 20250430", "Avail Bal : 1857.31 as of 20250430",
           "Date,Unique Id,Tran Type,Cheque Number,Payee,Memo,Amount", ""]
    asb += [f'{d.replace("-", "/")},{d.replace("-", "")}0{i},D/C,,"{p}","{m}",{a:.2f}' for i, (d, a, p, m) in enumerate(ROWS)]
    text = "\n".join(asb) + "\n"
    _case("bank_asb_csv", text.encode(), ".csv", {"file_name": "Export20260415.csv",
          "description": "ASB export: preamble with account, no balance column -> needs statement balance"})
    _case("bank_asb_csv_typed_balances", text.encode(), ".csv", {
        "file_name": "Export20260415.csv", "statement_balances": {"opening": OPENING, "closing": bal[-1]},
        "description": "Same ASB export with the statement balances typed in -> verified"})

    wp = ["Date,Amount,Other Party,Description,Reference,Particulars,Analysis Code"]
    wp += [f"{_dmy(d)},{a:.2f},{p},{m},REF{i},PART,AC{i}" for i, (d, a, p, m) in enumerate(ROWS)]
    _case("bank_westpac_csv", ("\n".join(wp) + "\n").encode(), ".csv",
          {"file_name": "03-0123-0456789-00 Westpac.csv", "description": "Westpac-style export (no balance)"})

    anz = ["Type,Details,Particulars,Code,Reference,Amount,Date,ForeignCurrencyAmount,ConversionCharge"]
    anz += [f"Payment,{p},{m},INV{i},REF{i},{a:.2f},{_dmy(d)},," for i, (d, a, p, m) in enumerate(ROWS)]
    _case("bank_anz_csv", ("\n".join(anz) + "\n").encode(), ".csv",
          {"file_name": "01-0123-0456789-00_Transactions.csv", "description": "ANZ-style export (no balance)"})

    bnz = ["Date,Amount,Payee,Particulars,Code,Reference,Tran Type,This Party Account,Other Party Account,"
           "Serial,Transaction Code,Batch Number,Originating Bank/Branch,Processed Date"]
    bnz += [f"{_dmy(d)},{a:.2f},{p},{m},C{i},R{i},AP,02-0123-0456789-000,,,{i},,,{_dmy(d)}" for i, (d, a, p, m) in enumerate(ROWS)]
    _case("bank_bnz_csv", ("\n".join(bnz) + "\n").encode(), ".csv",
          {"file_name": "bnz-export.csv", "description": "BNZ-style export (no balance)"})

    kb = ["Account number,Date,Memo/Description,Source Code (payment type),TP ref,TP part,TP code,OP ref,OP part,"
          "OP code,OP name,OP Bank Account Number,Amount (credit),Amount (debit),Amount,Balance"]
    for (d, a, p, m), b in zip(ROWS, bal, strict=True):
        cr, dr = (f"{a:.2f}", "") if a > 0 else ("", f"{-a:.2f}")
        kb.append(f"38-9012-0123456-00,{_dmy(d)},{m},AP,,,,,,,{p},,{cr},{dr},{a:.2f},{b:.2f}")
    _case("bank_kiwibank_csv_balance", ("\n".join(kb) + "\n").encode(), ".csv",
          {"file_name": "kiwibank.csv", "description": "Kiwibank full export with running balance -> verified"})

    rows = list(zip(ROWS, bal, strict=True))[::-1]
    dc = ["Date,Description,Debit,Credit,Balance"]
    dc += [f"{_dmy(d)},{p} {m},{-a if a < 0 else ''},{a if a > 0 else ''},{b:.2f}" for (d, a, p, m), b in rows]
    _case("bank_debit_credit_newest_first", ("\n".join(dc) + "\n").encode(), ".csv",
          {"file_name": "statement.csv", "description": "Debit/Credit/Balance columns, newest first -> verified"})

    us = ["Transaction Date,Post Date,Description,Category,Type,Amount,Memo"]
    us += [f"{_mdy(d)},{_mdy(d)},{p},Bills,Sale,{a:.2f}," for d, a, p, _ in ROWS]
    _case("card_us_csv", ("\n".join(us) + "\n").encode(), ".csv",
          {"file_name": "Chase1234_Activity.csv", "jurisdiction": "US",
           "description": "US card export, mm/dd/yyyy (no balance)"})

    fmt = ['"Date","Details","Amount","Balance"', '"01/04/2025","Opening deposit","$2,000.00","2,000.00"',
           '"02/04/2025","Repairs","(45.00)","1,955.00"', '"03/04/2025","Fees","12.50 DR","1,942.50"',
           '"04/04/2025","Refund","300.00 CR","2,242.50"', '"05/04/2025","Big rent","$1,234.56","3,477.06"',
           '"06/04/2025","Trailing minus","10.00-","3,467.06"']
    _case("bank_mixed_number_formats", ("\n".join(fmt) + "\n").encode(), ".csv",
          {"file_name": "formats.csv", "description": "$, thousands, (neg), DR/CR, trailing minus, balance -> verified"})

    bad = ["Date,Details,Amount,Balance", "01/04/2025,Deposit,100.00,100.00", "02/04/2025,Typo row,1,234.5O,1334.50"]
    bad[2] = '02/04/2025,Typo row,"1,234.5O",1334.50'
    _case("bank_unreadable_amount", ("\n".join(bad) + "\n").encode(), ".csv",
          {"file_name": "typo.csv", "description": "Letter O instead of zero -> must fail, never guessed"})

    broken = ["Date,Details,Amount,Balance"] + [
        f"{_dmy(d)},{p},{(a if i != 3 else a + 10):.2f},{b:.2f}" for i, ((d, a, p, _), b) in enumerate(zip(ROWS, bal, strict=True))]
    _case("bank_balance_break", ("\n".join(broken) + "\n").encode(), ".csv",
          {"file_name": "broken.csv", "description": "One amount 10.00 off its running balance -> must fail on 16/04"})


def spreadsheet():
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Transactions"
    ws.append(["Date", "Description", "Amount", "Balance"])
    for (d, a, p, _), b in zip(ROWS, _balances(ROWS), strict=True):
        ws.append([d, p, a, b])
    buf = io.BytesIO()
    wb.save(buf)
    _case("spreadsheet_with_balance", buf.getvalue(), ".xlsx",
          {"file_name": "transactions.xlsx", "description": "Spreadsheet export with a balance column"})


EXPENSE_P1 = """Acme Property Management
Property Expense Report
Transactions Between 01/04/2025 and 31/03/2026
Trans. Date Ref. Description Amount
Owner: Sample Owner Ltd
1 Test Street, Sampletown
1000001 05/09/2025 INV-1 Widget Electrical Ltd -FIX OVEN (Invoice -100.00
Creditor: Widget Electrical Ltd )
Appliance Repairs -100.00
1000002 07/11/2025 R-77 Sample Council Rates Nov 25 -250.50
(Invoice Creditor: Sample Council)
1000003 03/02/2026 R-77 Sample Council Rates 3/4 -250.50
Council Rates -501.00
Property Total -601.00
2 Example Road, Sampletown
1000006 22/01/2026 J-5 Handy Fix Ltd -1,234.56
GUTTER REPAIR (Invoice Creditor: Handy Fix Ltd)
Maintenance -1,234.56
Property Total -1,234.56
Report Total -1,835.56
Acme Property Management Page 1 of 1"""

SUMMARY_P1 = """Year End Summary
From 1/04/2025 to 31/03/2026
Sample Owner Ltd
Property
1 Test Street, Sampletown
Year / Month Rent Intro. Funds T. Reimburse Fees GST Invoices Payments Net
2025 Sep 1,000.00 0.00 40.00 70.00 10.50 100.00 859.50 0.00
2026 Feb 2,000.00 0.00 0.00 140.00 21.00 501.00 1,338.00 -50.00
Totals $3,000.00 $0.00 $40.00 $210.00 $31.50 $601.00 $2,197.50 -$50.00
Acme Property Management Page 1 of 1"""


def _positioned(lines, top=60.0, step=14.0):
    """Lines of ('L', text, x) left runs and ('R', text, x1) right-aligned words -> Words."""
    words = []
    for i, line in enumerate(lines):
        for kind, text, x in line:
            words.append(Word(text, x, top + i * step, "left" if kind == "L" else "right"))
    return words


def _folio():
    t, o, i = 415.0, 491.0, 566.0
    header = [("R", "Account", 80), ("R", "Included", 380), ("R", "Tax", t), ("R", "Money", 470), ("R", "Out", o),
              ("R", "Money", 550), ("R", "In", i)]

    def lab(text, *amounts):
        return [("L", text, 60.0), *[("R", a, x) for a, x in amounts]]

    p1 = [lab("Sample PM Ltd"), lab("Folio Summary"), lab("From: 1/04/2025") + [("L", "To: 31/03/2026", 300.0)],
          header, lab("1 Test Street, Sampletown"), lab("Council Rates", ("$26.09", t), ("$200.00", o)),
          lab("Rental Income Received", ("$1,000.00", i)), lab("Water Usage Paid by Tenant", ("$10.43", t), ("$80.00", i)),
          [("R", "$200.00", o), ("R", "$1,080.00", i)], lab("Subtotal"), lab("2 Example Road, Sampletown"),
          lab("Healthy Homes", ("$13.04", t), ("$100.00", o)), lab("Management Fee", ("$3.91", t), ("$30.00", o)),
          [("R", "$130.00", o), ("R", "$0.00", i)], lab("Subtotal"),
          lab("Total", ("$330.00", o), ("$1,080.00", i))]
    return write_pdf([_positioned(p1)])


def _reapit():
    def lab(text, *amounts):
        return [("L", text, 60.0), *[("R", a, x) for a, x in amounts]]

    header = [("R", "INCLUDED", 767), ("R", "GST", 808), ("R", "EXPENSE", 969), ("R", "INCOME", 1130)]
    items = [header, lab("ITEM"), lab("Rent", ("$5,000.00", 1130)), lab("Appliance Repairs", ("$13.04", 808), ("$100.00", 969)),
             lab("Management Fee", ("$52.17", 808), ("$400.00", 969))]
    p1 = [lab("Financial Year Statement"), lab("From: 1 April 2025"), lab("To: 31 March 2026"),
          lab("Total For All Properties"), *items]
    p2 = [lab("Property Breakdown"), lab("#1 of 1 properties"), lab("1 Test Street, Sampletown 1010"),
          lab("Sample Owner Ltd"), *items, lab("Income Expenses Net Position"),
          [("R", "$5,000.00", 436), ("R", "$500.00", 673), ("R", "$4,500.00", 919)]]
    return write_pdf([_positioned(p1), _positioned(p2)], page_size=(1200.0, 842.0))


def pm_pdfs():
    _case("pm_expense_report_pdf", write_pdf([text_page(EXPENSE_P1.splitlines())]), ".pdf",
          {"file_name": "Acme - Property Expense Report.pdf", "description": "PM expense report -> statement totals"})
    tampered = EXPENSE_P1.replace("Report Total -1,835.56", "Report Total -1,935.56")
    _case("pm_expense_report_tampered_pdf", write_pdf([text_page(tampered.splitlines())]), ".pdf",
          {"file_name": "Acme - Property Expense Report.pdf", "description": "Printed report total 100.00 off -> must fail"})
    _case("pm_year_end_summary_pdf", write_pdf([text_page(SUMMARY_P1.splitlines())]), ".pdf",
          {"file_name": "Acme - Year End Summary.pdf", "description": "PM year end summary -> 8 column totals"})
    _case("pm_folio_summary_pdf", _folio(), ".pdf",
          {"file_name": "Sample PM - Folio Summary.pdf", "description": "Folio summary (money in/out by column)"})
    _case("pm_reapit_financial_year_pdf", _reapit(), ".pdf",
          {"file_name": "Sample - Financial Year Statement.pdf", "description": "Reapit financial year statement"})
    _case("pdf_unknown_text_layout", write_pdf([text_page(["Some Bank", "Statement of account",
                                                           "Thank you for banking with us"])]), ".pdf",
          {"file_name": "letter.pdf", "description": "Unrecognised text PDF -> no rows, never guessed"})


if __name__ == "__main__":
    bank_csvs()
    spreadsheet()
    pm_pdfs()
    print(f"Wrote synthetic golden inputs to {CASES_DIR}")
