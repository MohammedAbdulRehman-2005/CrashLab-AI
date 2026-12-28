"""Financial Contract Compiler & Verification API routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from backend.compiler.pipeline import compile_from_envelope
from backend.gemini.client import GeminiInvocationError, GeminiNotConfiguredError
from backend.schemas.common import RuleOrigin
from backend.schemas.extraction import ExtractionEnvelope
from backend.schemas.verification import CompilationReport, CompileRequest

router = APIRouter(prefix="/api/compiler", tags=["compiler"])


@router.get("/reports", response_model=list[CompilationReport])
def list_reports(request: Request, document_id: str | None = None) -> list[CompilationReport]:
    return request.app.state.registry.list_reports(document_id=document_id)


@router.get("/reports/{report_id}", response_model=CompilationReport)
def get_report(report_id: str, request: Request) -> CompilationReport:
    report = request.app.state.registry.get_report(report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Compilation report not found.")
    return report


@router.post("/extract", response_model=CompilationReport)
def extract_and_compile_live(req: CompileRequest, request: Request) -> CompilationReport:
    pipeline = request.app.state.compiler_pipeline
    try:
        return pipeline.compile_document_live(req.document_id, model=req.model)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except GeminiNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except GeminiInvocationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/verify-envelope", response_model=CompilationReport)
def verify_supplied_envelope(
    document_id: str,
    envelope: ExtractionEnvelope,
    request: Request,
    origin: RuleOrigin = RuleOrigin.VERIFIED_REFERENCE_FIXTURE,
) -> CompilationReport:
    """Deterministically verify a supplied extraction envelope against a registered document.

    Refuses to tag non-live envelopes as `live_gemini_extracted`.
    """
    if origin == RuleOrigin.LIVE_GEMINI_EXTRACTED:
        raise HTTPException(
            status_code=400,
            detail="Supplied envelopes cannot be labeled live_gemini_extracted; use /api/compiler/extract.",
        )
    registry = request.app.state.registry
    doc = registry.get_document(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    pages = registry.get_pages(document_id)
    return compile_from_envelope(
        envelope, doc, pages, origin=origin, registry=registry
    )
