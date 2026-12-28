"""Tests for Contract Time Machine: version matching, precedence, diffs, and strict abstention."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.acquisition.registry import ContractRegistry
from backend.acquisition.service import EvidenceAcquisitionService
from backend.api import time_machine as time_machine_api
from backend.compiler.pipeline import compile_from_envelope
from backend.compiler.version_matcher import (
    diff_contract_versions,
    get_product_timeline,
    list_products,
    match_contract_version,
)
from backend.config import Settings
from backend.tests.fixtures_helper import TEST_PRODUCT_ID as DEMO_PRODUCT_ID, seed_unit_test_v1_v2_contracts
from backend.schemas.charge_verification import (
    ContractVersionMatchRequest,
    VersionMatchStatus,
)
from backend.schemas.common import AcquisitionMethod, ProvenanceKind, RuleOrigin
from backend.schemas.evidence import DocumentKind
from backend.schemas.extraction import ExtractionEnvelope, RawExtractedRule
from backend.schemas.rules import RuleType
from backend.tests.conftest import make_pdf_bytes


@pytest.fixture()
def seeded_registry(test_settings: Settings) -> ContractRegistry:
    reg = ContractRegistry(test_settings.registry_db_path)
    seed_unit_test_v1_v2_contracts(reg, test_settings)
    return reg


def test_time_machine_timeline_matching_and_diff(
    seeded_registry: ContractRegistry,
) -> None:
    products = list_products(seeded_registry)
    demo_entry = next(p for p in products if p.product_id == DEMO_PRODUCT_ID)
    assert demo_entry.version_count == 2
    assert demo_entry.has_verified_rules is True
    assert demo_entry.earliest_effective_from == date(2024, 4, 1)
    assert demo_entry.latest_effective_from == date(2025, 4, 1)

    timeline = get_product_timeline(seeded_registry, DEMO_PRODUCT_ID)
    assert timeline is not None
    assert len(timeline.versions) == 2
    assert len(timeline.supersession_edges) == 1
    v1, v2 = timeline.versions[0], timeline.versions[1]
    assert v1.effective_from == date(2024, 4, 1)
    assert v1.effective_until == date(2025, 3, 31)
    assert v2.effective_from == date(2025, 4, 1)
    assert v2.is_amendment is True

    # Exact boundary date matching: 2025-03-31 -> v1; 2025-04-01 -> v2
    m_v1 = match_contract_version(
        seeded_registry,
        ContractVersionMatchRequest(
            product_id=DEMO_PRODUCT_ID,
            as_of_date=date(2025, 3, 31),
            rule_type=RuleType.RENEWAL_FEE,
        ),
    )
    assert m_v1.status == VersionMatchStatus.MATCHED
    assert m_v1.matched_version is not None
    assert m_v1.matched_version.document_id == v1.document_id

    m_v2 = match_contract_version(
        seeded_registry,
        ContractVersionMatchRequest(
            product_id=DEMO_PRODUCT_ID,
            as_of_date=date(2025, 4, 1),
            rule_type=RuleType.RENEWAL_FEE,
        ),
    )
    assert m_v2.status == VersionMatchStatus.MATCHED
    assert m_v2.matched_version is not None
    assert m_v2.matched_version.document_id == v2.document_id

    # Before earliest effective date -> STRICT ABSTENTION (never substitutes v1 or v2)
    m_hist = match_contract_version(
        seeded_registry,
        ContractVersionMatchRequest(
            product_id=DEMO_PRODUCT_ID,
            as_of_date=date(2024, 3, 31),
        ),
    )
    assert m_hist.status == VersionMatchStatus.ABSTAIN_UNKNOWN_HISTORICAL
    assert m_hist.matched_version is None

    # Missing as_of_date -> ABSTAIN_MISSING_DATE
    m_nodate = match_contract_version(
        seeded_registry,
        ContractVersionMatchRequest(product_id=DEMO_PRODUCT_ID),
    )
    assert m_nodate.status == VersionMatchStatus.ABSTAIN_MISSING_DATE

    # Before-vs-after diff detects every revised parameter & keeps unchanged rules distinct
    diff = diff_contract_versions(seeded_registry, v1.document_id, v2.document_id)
    assert diff.changed_count >= 6  # renewal, waiver threshold+exclusions, late slabs, interest, DCC, cashback cap
    assert diff.unchanged_count >= 3  # joining, mad, cash_advance, gst
    modified_paths = {d.field_path for d in diff.diffs if d.change_kind == "modified"}
    assert "renewal_fee.amount_inr" in modified_paths
    assert "annual_fee_waiver.spend_threshold_inr" in modified_paths
    assert "late_fee_slab.slabs" in modified_paths
    assert "foreign_transaction_fee.dcc_markup_percent" in modified_paths
    assert "cashback_limit:online.cap_inr" in modified_paths


def test_supersession_precedence_and_ambiguous_overlap_abstention(
    test_settings: Settings,
) -> None:
    reg = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(test_settings, reg)

    pdf_base = make_pdf_bytes(["Effective from: 2025-01-01\nRenewal Fee: Rs. 500 plus GST."])
    pdf_rev = make_pdf_bytes(["Effective from: 2025-01-01\nRenewal Fee: Rs. 750 plus GST."])

    doc_a, pages_a = acq.ingest_pdf_bytes(
        pdf_base,
        issuer="Overlap Bank",
        product_name="Alpha Card",
        variant="Gold",
        document_kind=DocumentKind.MITC,
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
        render_images=False,
    )
    compile_from_envelope(
        ExtractionEnvelope(
            effective_from="2025-01-01",
            extracted_rules=[
                RawExtractedRule(
                    rule_id="ov_a",
                    rule_type="renewal_fee",
                    product_scope="Gold",
                    summary="Renewal 500",
                    unit="INR",
                    amount_inr="500",
                    page_number=1,
                    source_quote="Renewal Fee: Rs. 500 plus GST.",
                )
            ],
        ),
        doc_a,
        pages_a,
        origin=RuleOrigin.TEST_FIXTURE,
        registry=reg,
    )

    doc_b, pages_b = acq.ingest_pdf_bytes(
        pdf_rev,
        issuer="Overlap Bank",
        product_name="Alpha Card",
        variant="Gold",
        document_kind=DocumentKind.REVISION_NOTICE,
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
        render_images=False,
    )
    compile_from_envelope(
        ExtractionEnvelope(
            effective_from="2025-01-01",
            extracted_rules=[
                RawExtractedRule(
                    rule_id="ov_b",
                    rule_type="renewal_fee",
                    product_scope="Gold",
                    summary="Renewal 750",
                    unit="INR",
                    amount_inr="750",
                    page_number=1,
                    source_quote="Renewal Fee: Rs. 750 plus GST.",
                )
            ],
        ),
        doc_b,
        pages_b,
        origin=RuleOrigin.TEST_FIXTURE,
        registry=reg,
    )

    # Without supersession link -> AMBIGUOUS abstention
    amb = match_contract_version(
        reg,
        ContractVersionMatchRequest(
            issuer="Overlap Bank",
            product_name="Alpha Card",
            variant="Gold",
            as_of_date=date(2025, 3, 1),
            rule_type=RuleType.RENEWAL_FEE,
        ),
    )
    assert amb.status == VersionMatchStatus.ABSTAIN_AMBIGUOUS_VERSIONS

    # With explicit supersession link -> amendment precedence selects doc_b!
    reg.link_supersedes(doc_b.document_id, doc_a.document_id, note="Revision supersedes base.")
    resolved = match_contract_version(
        reg,
        ContractVersionMatchRequest(
            issuer="Overlap Bank",
            product_name="Alpha Card",
            variant="Gold",
            as_of_date=date(2025, 3, 1),
            rule_type=RuleType.RENEWAL_FEE,
        ),
    )
    assert resolved.status == VersionMatchStatus.MATCHED
    assert resolved.amendment_precedence_applied is True
    assert resolved.matched_version is not None
    assert resolved.matched_version.document_id == doc_b.document_id


def test_unverified_and_undated_documents_strictly_abstain(
    test_settings: Settings,
) -> None:
    reg = ContractRegistry(test_settings.registry_db_path)
    acq = EvidenceAcquisitionService(test_settings, reg)
    pdf = make_pdf_bytes(["Schedule of Charges without any effective date."])
    doc, pages = acq.ingest_pdf_bytes(
        pdf,
        issuer="Undated Bank",
        product_name="Mystery Card",
        acquisition_method=AcquisitionMethod.LOCAL_FIXTURE,
        provenance=ProvenanceKind.TEST_FIXTURE,
        render_images=False,
    )

    # Undated doc -> ABSTAIN_UNKNOWN_HISTORICAL
    res_undated = match_contract_version(
        reg,
        ContractVersionMatchRequest(
            document_id=doc.document_id,
            as_of_date=date(2025, 6, 1),
        ),
    )
    assert res_undated.status == VersionMatchStatus.ABSTAIN_UNKNOWN_HISTORICAL

    # Give doc an effective date, but no compiled report -> ABSTAIN_UNVERIFIED_CONTRACT
    doc_dated = doc.model_copy(update={"effective_from": date(2025, 1, 1)})
    reg.save_document(doc_dated, pages)
    res_unver = match_contract_version(
        reg,
        ContractVersionMatchRequest(
            document_id=doc.document_id,
            as_of_date=date(2025, 6, 1),
        ),
    )
    assert res_unver.status == VersionMatchStatus.ABSTAIN_UNVERIFIED_CONTRACT


def test_time_machine_fastapi_routes(
    test_settings: Settings, seeded_registry: ContractRegistry
) -> None:
    app = FastAPI()
    app.state.settings = test_settings
    app.state.registry = seeded_registry
    app.include_router(time_machine_api.router)

    with TestClient(app) as tc:
        prods = tc.get("/api/time-machine/products")
        assert prods.status_code == 200
        assert any(p["product_id"] == DEMO_PRODUCT_ID for p in prods.json())

        tl = tc.get(f"/api/time-machine/timeline?product_id={DEMO_PRODUCT_ID}")
        assert tl.status_code == 200
        versions = tl.json()["versions"]
        assert len(versions) == 2

        diff = tc.get(
            f"/api/time-machine/diff?before_document_id={versions[0]['document_id']}"
            f"&after_document_id={versions[1]['document_id']}"
        )
        assert diff.status_code == 200
        assert diff.json()["changed_count"] >= 6

        match = tc.post(
            "/api/time-machine/match",
            json={"product_id": DEMO_PRODUCT_ID, "as_of_date": "2023-01-01"},
        )
        assert match.status_code == 200
        assert match.json()["status"] == "abstain_unknown_historical"
