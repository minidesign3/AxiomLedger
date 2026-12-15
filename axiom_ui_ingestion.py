"""
axiom_ui_ingestion
==================

Entity ingestion pipeline (phase D20): the STEP 1 board shell, quick multi-file
upload and the STEP 2 loans block. The 4-column board is rendered by
``axiom_ui_ingestion_board``; the dropzone/reviewer live in their own modules.
"""

from __future__ import annotations

import streamlit as st

from axiom_core import _safe_vault_segment
from axiom_ingestion import get_entity_uploaded_files
from axiom_ledger import export_entity_vault_zip
from axiom_loan_crud import is_loan_target_entity
from axiom_properties import get_entity_properties
from axiom_rules import get_memorized_rules
from axiom_ui_components import render_property_editor_widget
from axiom_ui_import_wizard import render_import_wizard
from axiom_ui_ingestion_board import _render_ingestion_board
from axiom_ui_ingestion_review import _render_full_page_file_reviewer
from axiom_ui_loans import render_property_loans_block
from axiom_ui_setup_matrix import render_item_property_setup_matrix


def render_entity_ingestion_pipeline(
    active_entity: str,
    active_tax_year: str,
    key_prefix: str = "ing",
    include_loans_block: bool = True,
) -> None:
    """
    Front Page / Data Ingestion Board:
    - Import wizard (axiom_ui_import_wizard): 1 Drop -> 2 Check figures -> 3 Add to ledger.
    - Imported files: 4-Column File Table (CSV | PDF | Screenshots | Other) — click any file to review it.
    - Block 2 (Step 2, for BT Property Holdings Ltd): Property Loans & Bank Registry — each property and what each loan is.
    """
    state_open_key = f"{key_prefix}_open_file_id_{active_entity}_{active_tax_year}"
    files_list = get_entity_uploaded_files(active_entity, active_tax_year)

    # Check if a specific file is currently opened in Full-Page Review Mode
    open_file_id = st.session_state.get(state_open_key)
    if open_file_id:
        matched_file = next((f for f in files_list if f.get("id") == open_file_id), None)
        if matched_file is not None:
            _render_full_page_file_reviewer(
                matched_file,
                active_entity=active_entity,
                active_tax_year=active_tax_year,
                key_prefix=key_prefix,
            )
            return
        else:
            st.session_state[state_open_key] = None

    # =========================================================================
    # IMPORT: 1 Drop -> 2 Check figures -> 3 Add to ledger (nothing saved before 3)
    # =========================================================================
    with st.container(border=True):
        render_import_wizard(active_entity, active_tax_year, key_prefix)

    # =========================================================================
    # ALL IMPORTED FILES: 4-COLUMN FILE TABLE
    # =========================================================================
    with st.container(border=True):
        hdr1, hdr2, hdr3, hdr4 = st.columns([2.6, 0.95, 1.15, 0.95])
        with hdr1:
            st.markdown(
                '<div class="axiom-eyebrow">IMPORTED FILES &mdash; CLICK ANY FILE TO SEE ITS CHECKS &amp; FIX RED ALERTS</div>',
                unsafe_allow_html=True,
            )
        with hdr2:
            with st.popover(f"🏠 Properties ({len(get_entity_properties(active_entity))})", use_container_width=True):
                st.markdown(f'<div class="axiom-eyebrow">EDIT PROPERTIES // {active_entity.upper()}</div>', unsafe_allow_html=True)
                render_property_editor_widget(entity=active_entity, key_prefix=f"{key_prefix}_board_prop")
        with hdr3:
            show_setup_key = f"_{key_prefix}_show_item_prop_setup_{active_entity}"
            is_setup_open = bool(st.session_state.get(show_setup_key, False))
            if st.button(
                "✕ Close Setup" if is_setup_open else f"⚙️ Item + Property ({len(get_memorized_rules(active_entity))})",
                key=f"{key_prefix}_btn_toggle_item_prop_{active_entity}",
                type="primary" if is_setup_open else "secondary",
                use_container_width=True,
            ):
                st.session_state[show_setup_key] = not is_setup_open
                st.rerun()
        with hdr4:
            zip_bytes = export_entity_vault_zip(active_entity, active_tax_year)
            safe_ent_slug = _safe_vault_segment(active_entity).replace(" ", "_")
            st.download_button(
                label=f"📦 Vault Zip ({len(files_list)})",
                data=zip_bytes,
                file_name=f"AxiomVault_{safe_ent_slug}_{active_tax_year}.zip",
                mime="application/zip",
                key=f"{key_prefix}_dl_vault_zip_{active_entity}_{active_tax_year}",
                use_container_width=True,
            )

        st.markdown("<div style='height: 0.85rem;'></div>", unsafe_allow_html=True)

        if st.session_state.get(f"_{key_prefix}_show_item_prop_setup_{active_entity}", False):
            st.markdown('<div class="axiom-divider" style="margin: 0.65rem 0;"></div>', unsafe_allow_html=True)
            render_item_property_setup_matrix(
                entity=active_entity,
                tax_year=active_tax_year,
                key_prefix=f"{key_prefix}_inline_matrix",
            )
            st.markdown('<div class="axiom-divider" style="margin: 0.65rem 0;"></div>', unsafe_allow_html=True)

        # =====================================================================
        # 4-COLUMN BOARD: CSV | PDF | SCREENSHOTS | OTHER (EXCEL / ODT / ODS)
        # =====================================================================
        _render_ingestion_board(active_entity, active_tax_year, key_prefix, state_open_key, files_list)
    # =========================================================================
    # BLOCK 2 (STEP 2): PROPERTY LOANS & BANK REGISTRY (FOR BT PROPERTY HOLDINGS LTD)
    # =========================================================================
    if include_loans_block and is_loan_target_entity(active_entity):
        st.markdown("<div style='height: 0.45rem;'></div>", unsafe_allow_html=True)
        _front_loans_prefix = f"{key_prefix}_front_loans"
        _front_loans_expanded = bool(
            st.session_state.get(f"_{_front_loans_prefix}_show_loan_import")
            or st.session_state.get(f"_{_front_loans_prefix}_loan_ocr_result")
        )
        with st.expander(
            "STEP 2 // PROPERTY LOANS & BANK REGISTRY — PROPERTIES & WHAT EACH LOAN IS (BT PROPERTY HOLDINGS LTD)",
            expanded=_front_loans_expanded,
        ):
            render_property_loans_block(
                key_prefix=_front_loans_prefix,
                eyebrow_title="STEP 2 // PROPERTY LOANS & BANK REGISTRY — PROPERTIES & WHAT EACH LOAN IS (BT PROPERTY HOLDINGS LTD)",
                show_page_title=False,
            )
