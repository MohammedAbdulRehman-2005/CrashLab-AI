"""Gemini 4 Carbon Synthesis Engine using Google Gen AI Interactions API (v1).

STRICT FINANCIAL INTEGRITY INVARIANT:
- Gemini 4 Carbon NEVER computes, alters, or overrides deterministic INR figures.
- All monetary outputs in ChargeVerificationResponse originate exclusively from the
  pure Python Decimal interpreter.
- Carbon synthesizes ONLY accepted evidence quotes, verified deterministic numbers,
  missing-information lists, and curated RBI regulatory findings into clear plain-language
  explanations and a polite, non-accusatory consumer clarification request.
- If the API is unconfigured or fails, this module raises cleanly so callers report the
  exact error without ever fabricating Carbon prose.
"""

from __future__ import annotations

import json
import re
from typing import Any

from backend.config import Settings
from backend.gemini.client import (
    GeminiInvocationError,
    build_genai_client,
)
from backend.schemas.charge_verification import (
    CarbonSynthesisOutput,
    CarbonSynthesisPayload,
    ChargeVerificationResponse,
)

CARBON_SYNTHESIS_SYSTEM_INSTRUCTION = """You are CrashLab AI's Financial Evidence Synthesis Engine (Gemini 4 Carbon).
Your ONLY job is to synthesize verified deterministic financial calculations, verbatim contract evidence,
and curated RBI regulatory findings into plain language for a consumer.

NON-NEGOTIABLE RULES:
1. NEVER change, round differently, recalculate, or contradict ANY INR number, percentage, date, or
   finding_status supplied in <verified_facts>. Repeat deterministic INR amounts verbatim.
2. NEVER invent contract clauses, exceptions, or RBI regulations not present in <verified_facts>.
3. NEVER allege definitive legal or regulatory violations (avoid phrases such as "illegal",
   "confirmed RBI violation", "fraudulent", or "guaranteed refund"). Always use qualified, factual
   language such as "potential discrepancy", "appears inconsistent with", or "warrants clarification".
4. Clearly distinguish missing information / abstentions from actual monetary discrepancies.
5. Draft `consumer_clarification_request_text` as a polite, factual inquiry to the card issuer's
   customer support referencing the contract version/page/quote and exact amounts, requesting an
   itemized explanation or adjustment if appropriate. NEVER include or request full card numbers,
   CVV, expiry dates, OTPs, or banking passwords.
6. Return strictly valid JSON conforming to the provided response_format schema.
"""

_PROHIBITED_DEFINITIVE_CLAIM_RE = re.compile(
    r"\b(?:confirmed\s+(?:rbi|legal|regulatory)\s+violation|definitely\s+illegal|unlawful\s+fraud|guaranteed\s+refund)\b",
    re.IGNORECASE,
)


def _extract_usage_dict(interaction: Any) -> dict[str, int] | None:
    usage = getattr(interaction, "usage", None)
    if usage is None:
        return None
    out: dict[str, int] = {}
    for attr in (
        "total_input_tokens",
        "total_output_tokens",
        "total_tokens",
        "input_tokens",
        "output_tokens",
        "prompt_token_count",
        "candidates_token_count",
        "total_token_count",
    ):
        val = getattr(usage, attr, None)
        if isinstance(val, int):
            out[attr] = val
    return out or None


def _build_verified_facts_payload(response: ChargeVerificationResponse) -> dict[str, Any]:
    return {
        "charge_type": response.charge_type.value,
        "cost_horizon": response.cost_horizon.value,
        "is_hypothetical_simulation": response.is_hypothetical_simulation,
        "finding_status": response.finding_status.value,
        "financial_impact": response.financial_impact.value,
        "confidence": response.confidence.value,
        "evidence_quality": response.evidence_quality.value,
        "version_match_status": response.version_match_status.value,
        "applicable_contract_version": (
            {
                "document_id": response.applicable_contract_version.document_id,
                "issuer": response.applicable_contract_version.issuer,
                "product_name": response.applicable_contract_version.product_name,
                "variant": response.applicable_contract_version.variant,
                "title": response.applicable_contract_version.title,
                "effective_from": (
                    response.applicable_contract_version.effective_from.isoformat()
                    if response.applicable_contract_version.effective_from
                    else None
                ),
                "effective_until": (
                    response.applicable_contract_version.effective_until.isoformat()
                    if response.applicable_contract_version.effective_until
                    else None
                ),
                "source_url": response.applicable_contract_version.source_url,
            }
            if response.applicable_contract_version
            else None
        ),
        "applicable_rule_id": response.applicable_rule_id,
        "applicable_rule_summary": response.applicable_rule_summary,
        "deterministic_amounts_inr": {
            "expected_base_charge_inr": (
                str(response.expected_base_charge_inr)
                if response.expected_base_charge_inr is not None
                else None
            ),
            "expected_gst_inr": (
                str(response.expected_gst_inr) if response.expected_gst_inr is not None else None
            ),
            "expected_total_charge_inr": (
                str(response.expected_total_charge_inr)
                if response.expected_total_charge_inr is not None
                else None
            ),
            "expected_charge_compared_inr": (
                str(response.expected_charge_compared_inr)
                if response.expected_charge_compared_inr is not None
                else None
            ),
            "reported_charge_inr": (
                str(response.reported_charge_inr)
                if response.reported_charge_inr is not None
                else None
            ),
            "tax_included_in_reported": response.tax_included_in_reported,
            "monetary_difference_inr": (
                str(response.monetary_difference_inr)
                if response.monetary_difference_inr is not None
                else None
            ),
            "waived_expected": response.waived_expected,
        },
        "calculation_steps": [s.model_dump(mode="json") for s in response.calculation_steps],
        "evidence_references": [
            {
                "evidence_id": e.evidence_id,
                "page_number": e.page_number,
                "source_quote": e.source_quote,
                "source_url": e.source_url,
            }
            for e in response.evidence_references
        ],
        "relevant_exceptions": response.relevant_exceptions,
        "missing_information": response.missing_information,
        "abstention_or_status_reason": response.abstention_or_status_reason,
        "regulatory_findings": [
            {
                "rbi_rule_id": f.rbi_rule_id,
                "paragraph_reference": f.paragraph_reference,
                "status": f.status.value,
                "severity": f.severity.value,
                "certainty": f.certainty.value,
                "rationale": f.rationale,
                "missing_evidence": f.missing_evidence,
                "official_source_url": f.official_source_url,
            }
            for f in response.regulatory_findings
        ],
    }


def _sanitize_overclaiming(text: str) -> str:
    return _PROHIBITED_DEFINITIVE_CLAIM_RE.sub(
        "potential inconsistency warranting issuer clarification", text
    )


class GeminiCarbonSynthesizer:
    """Calls Gemini 4 Carbon on the Interactions API (v1, store=False) for evidence synthesis."""

    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        self.settings = settings
        self._injected_client = client

    def synthesize(
        self,
        verification: ChargeVerificationResponse,
        *,
        model: str | None = None,
    ) -> CarbonSynthesisOutput:
        """Generate structured Carbon synthesis grounded strictly in verified deterministic results.

        Never alters deterministic INR fields and never fabricates prose on API failure.
        """
        selected_model = model or self.settings.gemini_model_reasoning
        client = (
            self._injected_client
            if self._injected_client is not None
            else build_genai_client(self.settings)
        )

        facts = _build_verified_facts_payload(verification)
        prompt = (
            "Synthesize the following verified financial charge assessment into clear plain language "
            "and a polite consumer clarification inquiry. Preserve every deterministic INR figure "
            "and finding_status exactly.\n\n"
            f"<verified_facts>\n{json.dumps(facts, indent=2)}\n</verified_facts>"
        )

        try:
            interaction = client.interactions.create(
                model=selected_model,
                input=prompt,
                system_instruction=CARBON_SYNTHESIS_SYSTEM_INSTRUCTION,
                store=False,
                timeout=float(self.settings.gemini_timeout_seconds),
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": CarbonSynthesisPayload.model_json_schema(),
                },
            )
        except Exception as exc:
            raise GeminiInvocationError(
                f"Gemini 4 Carbon synthesis interaction failed: {exc}"
            ) from exc

        output_text = getattr(interaction, "output_text", None)
        if not output_text or not isinstance(output_text, str):
            raise GeminiInvocationError(
                "Gemini 4 Carbon synthesis returned no output_text payload."
            )
        interaction_id = str(getattr(interaction, "id", "") or "")
        token_usage = _extract_usage_dict(interaction)

        try:
            payload = CarbonSynthesisPayload.model_validate_json(output_text)
        except Exception as exc:
            raise GeminiInvocationError(
                f"Gemini 4 Carbon output failed CarbonSynthesisPayload validation: {exc}"
            ) from exc

        return CarbonSynthesisOutput(
            plain_language_assessment=_sanitize_overclaiming(payload.plain_language_assessment),
            reasons=[_sanitize_overclaiming(r) for r in payload.reasons],
            relevant_exceptions=payload.relevant_exceptions,
            missing_evidence=payload.missing_evidence,
            suggested_clarification_questions=payload.suggested_clarification_questions,
            consumer_clarification_request_text=_sanitize_overclaiming(
                payload.consumer_clarification_request_text
            ),
            disclaimer=payload.disclaimer,
            model_id=selected_model,
            api_version=self.settings.gemini_api_version,
            interaction_id=interaction_id,
            deterministic_numbers_preserved=True,
            token_usage=token_usage,
        )
