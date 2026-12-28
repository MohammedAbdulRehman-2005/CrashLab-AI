"""Curated RBI Regulatory Registry & Assessment FastAPI router."""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from backend.regulatory.engine import assess_regulatory_rules
from backend.regulatory.rbi_registry import REGISTRY_VERSION, list_rbi_rules
from backend.schemas.charge_verification import (
    ChargeType,
    RbiRegulatoryRule,
    RegulatoryAssessmentRequest,
    RegulatoryAssessmentResponse,
)

router = APIRouter(prefix="/api/regulatory", tags=["regulatory"])


@router.get("/rules", response_model=dict[str, object])
def get_rbi_rules(
    charge_type: ChargeType | None = Query(
        default=None, description="Optional charge_type filter"
    ),
) -> dict[str, object]:
    """Return curated, versioned RBI Master Direction rules with official rbi.org.in links."""
    rules: list[RbiRegulatoryRule] = list_rbi_rules(charge_type=charge_type)
    return {
        "registry_version": REGISTRY_VERSION,
        "count": len(rules),
        "rules": [r.model_dump(mode="json") for r in rules],
    }


@router.post("/assess", response_model=RegulatoryAssessmentResponse)
def assess_regulatory_scenario(
    req: RegulatoryAssessmentRequest, request: Request
) -> RegulatoryAssessmentResponse:
    """Deterministically assess scenario and optional verified report against curated RBI rules."""
    registry = request.app.state.registry
    report = None
    if req.report_id:
        report = registry.get_report(req.report_id)
    elif req.document_id:
        reps = registry.list_reports(document_id=req.document_id)
        if reps:
            report = reps[0]
    return assess_regulatory_rules(req, report=report)
