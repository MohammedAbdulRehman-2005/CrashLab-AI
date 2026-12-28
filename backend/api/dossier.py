"""Forensic Dispute Dossier PDF Export FastAPI router."""

from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from backend.compiler.charge_verifier import verify_charge
from backend.schemas.charge_verification import ChargeVerificationResponse
from backend.schemas.phase1 import DossierExportRequest
from backend.services.dossier_pdf import generate_forensic_dossier_pdf

router = APIRouter(prefix="/api/charge-verifier", tags=["charge-verifier"])

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9_-]")


@router.post("/export-dossier")
def export_forensic_dossier(
    req: DossierExportRequest, request: Request
) -> Response:
    """Export a print-ready A4 Forensic Contract Verification Dossier PDF."""
    verification: ChargeVerificationResponse | None = None

    if req.verification is not None:
        verification = req.verification
    elif req.verification_request is not None:
        verification = verify_charge(
            request.app.state.registry,
            req.verification_request,
            settings=request.app.state.settings,
        )
    elif req.verification_id:
        recent = getattr(request.app.state, "recent_verifications", None)
        if isinstance(recent, dict):
            cached = recent.get(req.verification_id)
            if isinstance(cached, ChargeVerificationResponse):
                verification = cached
        if verification is None:
            raise HTTPException(
                status_code=404,
                detail="Verification ID not found in session cache; pass the full verification payload.",
            )

    if verification is None:
        raise HTTPException(
            status_code=422,
            detail="Unable to resolve a verification payload for dossier export.",
        )

    pdf_bytes = generate_forensic_dossier_pdf(
        verification,
        recipient_label=req.recipient_label,
        registry=getattr(request.app.state, "registry", None),
        settings=getattr(request.app.state, "settings", None),
    )
    safe_id = _SAFE_FILENAME_RE.sub("", verification.verification_id)[:64] or "report"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="crashlab-forensic-dossier-{safe_id}.pdf"',
            "Cache-Control": "no-store",
        },
    )
