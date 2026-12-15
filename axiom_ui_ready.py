"""
axiom_ui_ready
==============

The "Ready for accountant?" page: one verdict for the entity's financial year,
a traffic light per area, a short to-do list (with where to fix each item),
then the detail — files, bank accounts (coverage + year-end balances),
property totals, the rent check — and the Accountant Pack download.
"""

from __future__ import annotations

import streamlit as st

from axiom_readiness import assess, property_totals, save_year_end_balance

_MONEY = {"Income": "%.2f", "Expenses": "%.2f", "Net": "%.2f"}


def _render_verdict(readiness) -> None:
    (st.success if readiness.ready else st.error)(readiness.headline)
    cols = st.columns(3)
    for i, (area, icon, summary) in enumerate(readiness.areas):
        cols[i % 3].markdown(f"{icon} **{area}** — {summary}")


def _render_todos(readiness) -> None:
    blockers = readiness.blockers
    warnings = [t for t in readiness.todos if t.level == "warning"]
    if blockers:
        st.subheader(f"To fix first ({len(blockers)})")
        for i, t in enumerate(blockers, start=1):
            st.markdown(f"**{i}. {t.title}**  \n{t.detail}  \n↳ *Where:* {t.where}")
    if warnings:
        with st.expander(f"Worth a look ({len(warnings)}) — these don't stop the export", expanded=not blockers):
            for t in warnings:
                st.markdown(f"🟡 **{t.title}** — {t.detail}  \n↳ *Where:* {t.where}")


def _render_accounts(result, entity: str, tax_year: str, fy_end) -> None:
    coverage = result.coverage
    if coverage is None or not coverage.accounts:
        st.info("No bank statements with an account yet. Import bank statements (the account is read from the "
                "file), or set the account on each file in the Inbox.")
        return
    st.markdown("**Months with transactions** (✅) per account")
    st.dataframe(coverage.grid(), use_container_width=True)
    st.markdown(f"**Year-end balances** — type the balance your bank shows on {fy_end:%d %b %Y} "
                "(year-end statement or certificate). It must equal the closing balance of what's imported.")
    table = coverage.year_end_table()
    st.dataframe(table, hide_index=True, use_container_width=True)
    for row in table.itertuples(index=False):
        account = row[0]
        c1, c2, c3 = st.columns([2.4, 1.2, 0.8])
        key = f"_ye_{entity}_{tax_year}_{account}"
        current = row[3]
        value = c1.number_input(f"Bank's balance for {account}", value=float(current) if current == current and
                                current is not None else 0.0, step=0.01, format="%.2f", key=key)
        if c2.button("Save", key=f"{key}_save", use_container_width=True):
            save_year_end_balance(entity, tax_year, account, value)
            st.rerun()
        if current is not None and current == current and c3.button("Clear", key=f"{key}_clr",
                                                                    use_container_width=True):
            save_year_end_balance(entity, tax_year, account, None)
            st.rerun()


def _render_download(result, entity: str, tax_year: str, ready: bool) -> None:
    from axiom_accountant_pack import build_pack_bytes, pack_filename
    from axiom_state import format_tax_year_period, get_entity_jurisdiction

    ok = ready or st.checkbox(
        "Export anyway — the open items are listed on the pack's Checks sheet",
        key=f"_ready_ack_{entity}_{tax_year}",
    )
    data = build_pack_bytes(result, entity, tax_year, format_tax_year_period(tax_year, entity),
                            get_entity_jurisdiction(entity))
    st.download_button("⬇ Download Accountant Pack (.xlsx)", data=data, file_name=pack_filename(entity, tax_year),
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary",
                       disabled=not ok, use_container_width=True,
                       help="Summary, transactions with source file, Figures Check (every file's proof), bank "
                            "accounts, checks, change log.")


def render_ready_page(entity: str, tax_year: str) -> None:
    from axiom_dates import fy_bounds
    from axiom_export_checks import prepare_export
    from axiom_state import get_entity_jurisdiction
    from axiom_ui_export_pack import _render_rent_check

    try:
        result = prepare_export(entity, tax_year)
    except Exception as exc:  # never a blank page: show what failed
        st.error(f"Couldn't run the checks: {exc}")
        return
    readiness = assess(result.checks, len(result.rows))
    _render_verdict(readiness)
    _render_todos(readiness)
    st.divider()
    tab_files, tab_accounts, tab_props, tab_rent, tab_pack = st.tabs(
        ["Files", "Bank accounts", "Properties", "Rent check", "Download pack"]
    )
    with tab_files:
        if result.files is None or result.files.empty:
            st.info("No files imported yet — start in the Inbox.")
        else:
            st.dataframe(result.files, hide_index=True, use_container_width=True)
    with tab_accounts:
        _render_accounts(result, entity, tax_year, fy_bounds(tax_year, get_entity_jurisdiction(entity))[1])
    with tab_props:
        totals = property_totals(result.rows)
        st.caption("Income and expenses (P&L rows only — transfers, loan principal etc. are left out).")
        st.dataframe(totals, hide_index=True, use_container_width=True)
    with tab_rent:
        _render_rent_check(entity, result)
    with tab_pack:
        _render_download(result, entity, tax_year, readiness.ready)
