"""Charge Verifier FastAPI router."""

from __future__ import annotations

from fastapi import APIRouter, Request

from backend.compiler.charge_verifier import (
    get_charge_type_schema,
    list_charge_type_schemas,
    verify_charge,
)
from backend.demo_seed import get_charge_verifier_presets
from backend.schemas.charge_verification import (
    ChargeType,
    ChargeTypeSchemaResponse,
    ChargeVerificationRequest,
    ChargeVerificationResponse,
    ChargeVerifierPreset,
)

router = APIRouter(prefix="/api/charge-verifier", tags=["charge-verifier"])


MAX_RECENT_VERIFICATIONS = 100


@router.post("/verify", response_model=ChargeVerificationResponse)
def verify_reported_charge(
    req: ChargeVerificationRequest, request: Request
) -> ChargeVerificationResponse:
    """Deterministically verify a reported credit card charge against a matched contract version."""
    result = verify_charge(
        request.app.state.registry,
        req,
        settings=request.app.state.settings,
    )
    recent = getattr(request.app.state, "recent_verifications", None)
    if not isinstance(recent, dict):
        recent = {}
        request.app.state.recent_verifications = recent
    if result.verification_id in recent:
        del recent[result.verification_id]
    recent[result.verification_id] = result
    while len(recent) > MAX_RECENT_VERIFICATIONS:
        oldest_key = next(iter(recent))
        del recent[oldest_key]
    return result


@router.get("/presets", response_model=list[ChargeVerifierPreset])
def list_verifier_presets(request: Request) -> list[ChargeVerifierPreset]:
    """Return clearly labeled hypothetical demo presets and compiled official-contract presets."""
    return get_charge_verifier_presets(request.app.state.registry)


@router.get("/schema", response_model=list[ChargeTypeSchemaResponse])
def list_all_charge_schemas() -> list[ChargeTypeSchemaResponse]:
    """Return dynamic non-identifying input schemas for all supported charge types."""
    return list_charge_type_schemas()


@router.get("/schema/{charge_type}", response_model=ChargeTypeSchemaResponse)
def get_single_charge_schema(charge_type: ChargeType) -> ChargeTypeSchemaResponse:
    """Return dynamic non-identifying input fields for the chosen charge_type."""
    return get_charge_type_schema(charge_type)
