"""Deterministic Decimal rule interpreter API route."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from backend.compiler.interpreter import evaluate_rule
from backend.schemas.verification import EvaluationRequest, EvaluationResult

router = APIRouter(prefix="/api/interpreter", tags=["interpreter"])


@router.post("/evaluate", response_model=EvaluationResult)
def evaluate_compiled_rule(req: EvaluationRequest, request: Request) -> EvaluationResult:
    report = request.app.state.registry.get_report(req.report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Compilation report not found.")
    return evaluate_rule(report, req)
