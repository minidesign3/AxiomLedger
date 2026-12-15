"""Ready for accountant? — one verdict, a to-do list and the Accountant Pack (plan §Phase 5)."""

import streamlit as st

from axiom_ui_ready import render_ready_page
from utils import format_tax_year_period, get_active_entity, get_active_tax_year

active_entity = get_active_entity()
active_tax_year = get_active_tax_year()

st.title("Ready for accountant?")
st.caption(f"Every check for {active_entity} — {format_tax_year_period(active_tax_year, active_entity)}.")
render_ready_page(active_entity, active_tax_year)
