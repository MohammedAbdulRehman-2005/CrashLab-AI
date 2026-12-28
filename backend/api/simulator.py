"""Financial Crash Simulator FastAPI router (deterministic Decimal execution, zero LLM calls)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from backend.compiler.charge_verifier import run_repayment_simulator, run_simulator
from backend.schemas.charge_verification import (
    RepaymentSimulationRequest,
    RepaymentSimulationResponse,
    SimulatorRequest,
    SimulatorResponse,
)

router = APIRouter(prefix="/api/simulator", tags=["simulator"])


@router.post("/run", response_model=SimulatorResponse)
def execute_simulation(req: SimulatorRequest, request: Request) -> SimulatorResponse:
    """Run an immediate deterministic fee/waiver/cashback/interest simulation."""
    return run_simulator(request.app.state.registry, req)


@router.post("/repayment", response_model=RepaymentSimulationResponse)
def execute_repayment_simulation(
    req: RepaymentSimulationRequest, request: Request
) -> RepaymentSimulationResponse:
    """Simulate multi-cycle revolving credit card repayment using verified contractual rules."""
    return run_repayment_simulator(request.app.state.registry, req)
