"""Tests for Gemini 4 Carbon Synthesizer contract, immutability of deterministic numbers, and live tests."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from backend.acquisition.registry import ContractRegistry
from backend.compiler.charge_verifier import verify_charge
from backend.config import Settings, get_settings
from backend.tests.fixtures_helper import TEST_PRODUCT_ID as DEMO_PRODUCT_ID, seed_unit_test_v1_v2_contracts
from backend.gemini.carbon_synthesizer import GeminiCarbonSynthesizer
from backend.schemas.charge_verification import (
    CarbonSynthesisPayload,
    ChargeType,
    ChargeVerificationRequest,
    FindingStatus,
)


class _FakeInteractions:
    def __init__(self, payload: dict[str, Any] | None = None, fail: Exception | None = None) -> None:
        self.payload = payload
        self.fail = fail
        self.last_kwargs: dict[str, Any] = {}

    def create(self, **kwargs: Any) -> Any:
        self.last_kwargs = kwargs
        if self.fail is not None:
            raise self.fail
        return SimpleNamespace(
            id="inter_carbon_test_001",
            output_text=json.dumps(self.payload),
            usage=SimpleNamespace(
                total_input_tokens=420,
                total_output_tokens=190,
                total_tokens=610,
            ),
        )


class _FakeGenAIClient:
    def __init__(self, payload: dict[str, Any] | None = None, fail: Exception | None = None) -> None:
        self.interactions = _FakeInteractions(payload=payload, fail=fail)


def test_carbon_synthesizer_contract_preserves_deterministic_numbers(
    test_settings: Settings,
) -> None:
    reg = ContractRegistry(test_settings.registry_db_path)
    seed_unit_test_v1_v2_contracts(reg, test_settings)

    fake_payload = CarbonSynthesisPayload(
        plain_language_assessment=(
            "Based on the verified v2 schedule effective 2025-04-01, the expected late payment fee "
            "including 18% GST on the adjusted balance of ₹6,000.00 is ₹1,003.00 versus ₹1,534.00 reported "
            "(difference ₹531.00). This is a confirmed RBI violation."
        ),
        reasons=["Adjusted outstanding ₹6,000.00 maps to slab ₹5,001–₹10,000 (₹850 + ₹153 GST)."],
        relevant_exceptions=["Payment clearing timestamp before cutoff should be confirmed."],
        missing_evidence=["Payment clearing confirmation receipt"],
        suggested_clarification_questions=[
            "Was the ₹2,000.00 payment credited before the billing cutoff for adjusted-balance slab selection?"
        ],
        consumer_clarification_request_text=(
            "Dear Customer Support, please share the itemized late fee calculation for ₹1,534.00 "
            "billed on 2025-06-15 compared with the ₹1,003.00 schedule amount."
        ),
        disclaimer="Automated evidence-grounded summary; not legal advice.",
    ).model_dump()

    fake_client = _FakeGenAIClient(payload=fake_payload)
    synth = GeminiCarbonSynthesizer(test_settings, client=fake_client)

    req = ChargeVerificationRequest(
        product_id=DEMO_PRODUCT_ID,
        charge_type=ChargeType.LATE_PAYMENT_FEE,
        reported_amount_inr=Decimal("1534.00"),
        tax_included=True,
        outstanding_balance_inr=Decimal("8000.00"),
        payment_amount_inr=Decimal("2000.00"),
        minimum_amount_due_inr=Decimal("2500.00"),
        payment_due_date=date(2025, 6, 9),
        payment_credit_date=date(2025, 6, 15),
        fee_assessment_date=date(2025, 6, 15),
        include_carbon_synthesis=True,
    )
    res = verify_charge(reg, req, settings=test_settings, carbon_synthesizer=synth)

    # Interactions API call contract assertions
    call = fake_client.interactions.last_kwargs
    assert call["model"] == "gemini-4-carbon"
    assert call["store"] is False
    assert call["response_format"]["type"] == "text"
    assert call["response_format"]["mime_type"] == "application/json"
    assert "schema" in call["response_format"]

    # Deterministic INR numbers are strictly preserved
    assert res.finding_status == FindingStatus.POTENTIAL_DISCREPANCY
    assert res.expected_base_charge_inr == Decimal("850.00")
    assert res.expected_gst_inr == Decimal("153.00")
    assert res.expected_total_charge_inr == Decimal("1003.00")
    assert res.monetary_difference_inr == Decimal("531.00")

    # Carbon synthesis attached & overclaiming sanitized
    assert res.carbon_synthesis is not None
    assert res.carbon_synthesis_error is None
    assert res.carbon_synthesis.model_id == "gemini-4-carbon"
    assert res.carbon_synthesis.interaction_id == "inter_carbon_test_001"
    assert res.carbon_synthesis.deterministic_numbers_preserved is True
    assert res.carbon_synthesis.token_usage == {
        "total_input_tokens": 420,
        "total_output_tokens": 190,
        "total_tokens": 610,
    }
    assert "confirmed rbi violation" not in res.carbon_synthesis.plain_language_assessment.lower()


def test_carbon_synthesizer_graceful_fallback_never_fabricates_prose(
    test_settings: Settings,
) -> None:
    reg = ContractRegistry(test_settings.registry_db_path)
    seed_unit_test_v1_v2_contracts(reg, test_settings)

    # 1. Unconfigured API key -> graceful carbon_synthesis_error, deterministic result intact
    req = ChargeVerificationRequest(
        product_id=DEMO_PRODUCT_ID,
        charge_type=ChargeType.LATE_PAYMENT_FEE,
        reported_amount_inr=Decimal("1003.00"),
        outstanding_balance_inr=Decimal("8000.00"),
        payment_due_date=date(2025, 6, 5),
        fee_assessment_date=date(2025, 6, 15),
        include_carbon_synthesis=True,
    )
    res_unconf = verify_charge(reg, req, settings=test_settings)
    assert res_unconf.finding_status == FindingStatus.CONSISTENT
    assert res_unconf.expected_total_charge_inr == Decimal("1003.00")
    assert res_unconf.carbon_synthesis is None
    assert res_unconf.carbon_synthesis_error is not None
    assert "GEMINI_API_KEY" in res_unconf.carbon_synthesis_error

    # 2. Upstream API failure -> graceful error report, never fabricates Carbon prose
    failing_synth = GeminiCarbonSynthesizer(
        test_settings, client=_FakeGenAIClient(fail=RuntimeError("503 upstream timeout"))
    )
    res_fail = verify_charge(reg, req, settings=test_settings, carbon_synthesizer=failing_synth)
    assert res_fail.finding_status == FindingStatus.CONSISTENT
    assert res_fail.carbon_synthesis is None
    assert res_fail.carbon_synthesis_error is not None
    assert "503 upstream timeout" in res_fail.carbon_synthesis_error


@pytest.mark.live_gemini
def test_live_gemini_4_carbon_synthesis(test_settings: Settings) -> None:
    """Real live Gemini 4 Carbon synthesis test; skipped honestly if GEMINI_API_KEY is unset."""
    live_settings = get_settings()
    if not live_settings.has_gemini_credentials:
        pytest.skip("GEMINI_API_KEY not configured; live Carbon synthesis skipped.")

    reg = ContractRegistry(test_settings.registry_db_path)
    seed_unit_test_v1_v2_contracts(reg, test_settings)

    req = ChargeVerificationRequest(
        product_id=DEMO_PRODUCT_ID,
        charge_type=ChargeType.LATE_PAYMENT_FEE,
        reported_amount_inr=Decimal("1534.00"),
        tax_included=True,
        outstanding_balance_inr=Decimal("8000.00"),
        payment_amount_inr=Decimal("2000.00"),
        minimum_amount_due_inr=Decimal("2500.00"),
        payment_due_date=date(2025, 6, 9),
        payment_credit_date=date(2025, 6, 15),
        fee_assessment_date=date(2025, 6, 15),
        include_carbon_synthesis=True,
    )
    res = verify_charge(reg, req, settings=live_settings)
    assert res.finding_status == FindingStatus.POTENTIAL_DISCREPANCY
    assert res.monetary_difference_inr == Decimal("531.00")
    assert res.carbon_synthesis_error is None
    assert res.carbon_synthesis is not None
    assert res.carbon_synthesis.model_id == live_settings.gemini_model_reasoning
    assert len(res.carbon_synthesis.plain_language_assessment) > 20
    assert len(res.carbon_synthesis.consumer_clarification_request_text) > 30
