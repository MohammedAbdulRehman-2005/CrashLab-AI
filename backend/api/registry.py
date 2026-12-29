"""Contract Registry, URL acquisition, and safe public PDF upload routes."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse

from backend.acquisition.cropper import (
    locate_document_evidence,
    parse_bbox_param,
    render_evidence_crop_png,
)
from backend.acquisition.httpx_fetcher import FetchError
from backend.acquisition.pdf_processor import render_single_page_png
from backend.acquisition.playwright_fetcher import PlaywrightAcquisitionError
from backend.acquisition.service import read_safe_document_bytes
from backend.schemas.common import AcquisitionMethod, CardType, ProvenanceKind
from backend.schemas.evidence import (
    AcquireUrlRequest,
    AcquisitionResponse,
    DocumentKind,
    DocumentRecord,
    PageEvidence,
    PageLocateResponse,
)
from backend.security.file_guard import FileValidationError, resolve_safe_page_image_path
from backend.security.pii_guard import PiiDetectedError, assert_no_pii_in_payload
from backend.security.url_guard import UrlValidationError

router = APIRouter(prefix="/api/registry", tags=["registry"])


@router.get("/documents", response_model=list[DocumentRecord])
def list_documents(request: Request) -> list[DocumentRecord]:
    return request.app.state.registry.list_documents()


@router.get("/documents/{document_id}", response_model=DocumentRecord)
def get_document(document_id: str, request: Request) -> DocumentRecord:
    doc = request.app.state.registry.get_document(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return doc


@router.get("/documents/{document_id}/pages", response_model=list[PageEvidence])
def get_document_pages(document_id: str, request: Request) -> list[PageEvidence]:
    doc = request.app.state.registry.get_document(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return request.app.state.registry.get_pages(document_id)


@router.get("/documents/{document_id}/pages/{page_number}/image")
def get_page_image(document_id: str, page_number: int, request: Request) -> FileResponse:
    settings = request.app.state.settings
    registry = request.app.state.registry
    doc = registry.get_document(document_id)
    page = registry.get_page(document_id, page_number)
    if doc is None or page is None:
        raise HTTPException(status_code=404, detail="Rendered page image not found.")

    root = settings.pages_dir.resolve()
    if page.rendered_image_path:
        try:
            img_path = resolve_safe_page_image_path(page.rendered_image_path, settings.pages_dir)
        except FileValidationError as exc:
            raise HTTPException(status_code=404, detail="Rendered page image unavailable.") from exc
    else:
        img_path = (root / doc.document_id / f"page_{page_number:03d}.png").resolve()
        if root not in img_path.parents:
            raise HTTPException(status_code=404, detail="Rendered page image unavailable.")

    if not img_path.is_file():
        # Lazily render and cache full-page PNG on demand from the registered PDF.
        try:
            pdf_bytes = read_safe_document_bytes(doc, settings)
            render_single_page_png(
                pdf_bytes,
                page_number=page_number,
                out_path=img_path,
                render_dpi=settings.crashlab_render_dpi,
                max_render_pixels=settings.crashlab_max_render_pixels,
            )
        except (FileNotFoundError, FileValidationError, ValueError) as exc:
            raise HTTPException(status_code=404, detail="Rendered page image unavailable.") from exc

    resolved = img_path.resolve()
    if root not in resolved.parents or not resolved.is_file():
        raise HTTPException(status_code=404, detail="Rendered page image unavailable.")
    return FileResponse(str(resolved), media_type="image/png")


@router.get(
    "/documents/{document_id}/pages/{page_number}/locate",
    response_model=PageLocateResponse,
)
def locate_page_evidence(
    document_id: str,
    page_number: int,
    request: Request,
    quote: str | None = Query(default=None, max_length=1500),
    table_index: int | None = Query(default=None, ge=0, le=50),
) -> PageLocateResponse:
    """Locate exact PyMuPDF quote or pdfplumber table bounding box on a registered PDF page."""
    settings = request.app.state.settings
    registry = request.app.state.registry
    doc = registry.get_document(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    page = registry.get_page(document_id, page_number)
    if page is None:
        raise HTTPException(status_code=404, detail="Document page not found.")
    if quote is None and table_index is None:
        raise HTTPException(
            status_code=400, detail="Provide either quote or table_index query parameter."
        )
    try:
        loc, crop_url = locate_document_evidence(
            doc,
            settings,
            page_number,
            quote=quote,
            table_index=table_index,
            stored_tables=page.tables,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return PageLocateResponse(
        found=loc.found,
        bbox=loc.bbox,
        page_width=loc.page_width,
        page_height=loc.page_height,
        crop_image_url=crop_url,
        match_strategy=loc.match_strategy,
        is_approximate_match=loc.is_approximate_match,
    )


@router.get("/documents/{document_id}/pages/{page_number}/crop")
def get_page_evidence_crop(
    document_id: str,
    page_number: int,
    request: Request,
    quote: str | None = Query(default=None, max_length=1500),
    table_index: int | None = Query(default=None, ge=0, le=50),
    bbox: str | None = Query(default=None, max_length=80),
    approx: bool = Query(default=False),
) -> FileResponse:
    """Render and return an actual tightly cropped PNG snippet from the registered PDF page."""
    settings = request.app.state.settings
    registry = request.app.state.registry
    doc = registry.get_document(document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    page = registry.get_page(document_id, page_number)
    if page is None:
        raise HTTPException(status_code=404, detail="Document page not found.")
    if quote is None and table_index is None and bbox is None:
        raise HTTPException(
            status_code=400,
            detail="Provide quote, table_index, or bbox (x0,y0,x1,y1) query parameter.",
        )

    parsed_bbox = None
    if bbox is not None:
        try:
            parsed_bbox = parse_bbox_param(bbox)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        crop_path, _ = render_evidence_crop_png(
            doc,
            settings,
            page_number,
            quote=quote,
            table_index=table_index,
            stored_tables=page.tables,
            explicit_bbox=parsed_bbox,
            approximate=approx,
        )
    except (FileNotFoundError, LookupError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    root = settings.pages_dir.resolve()
    resolved = crop_path.resolve()
    if root not in resolved.parents or not resolved.is_file():
        raise HTTPException(status_code=404, detail="Cropped evidence image unavailable.")
    return FileResponse(str(resolved), media_type="image/png")


@router.post("/acquire", response_model=AcquisitionResponse)
async def acquire_url(req: AcquireUrlRequest, request: Request) -> AcquisitionResponse:
    service = request.app.state.acquisition_service
    try:
        return await service.acquire_from_url(req)
    except UrlValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (FetchError, PlaywrightAcquisitionError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/upload", response_model=AcquisitionResponse)
async def upload_public_pdf(
    request: Request,
    file: UploadFile = File(...),
    issuer: str = Form(..., min_length=2, max_length=120),
    product_name: str = Form(..., min_length=2, max_length=160),
    variant: str | None = Form(default=None, max_length=120),
    card_type: CardType = Form(default="credit"),
    document_kind: DocumentKind = Form(default=DocumentKind.OTHER_CONTRACTUAL),
    supersedes_document_id: str | None = Form(default=None),
) -> AcquisitionResponse:
    settings = request.app.state.settings
    service = request.app.state.acquisition_service

    # Reject sensitive payment card / banking credential metadata on upload inputs.
    try:
        assert_no_pii_in_payload(
            {
                "issuer": issuer,
                "product_name": product_name,
                "variant": variant,
                "filename": file.filename,
                "supersedes_document_id": supersedes_document_id,
            }
        )
    except PiiDetectedError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    max_bytes = settings.crashlab_max_pdf_bytes
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Uploaded PDF exceeds maximum allowed size ({max_bytes} bytes).",
            )
        chunks.append(chunk)
    pdf_bytes = b"".join(chunks)

    try:
        record, pages = service.ingest_pdf_bytes(
            pdf_bytes,
            issuer=issuer,
            product_name=product_name,
            variant=variant or None,
            card_type=card_type,
            document_kind=document_kind,
            acquisition_method=AcquisitionMethod.USER_UPLOAD,
            provenance=ProvenanceKind.USER_UPLOAD_PUBLIC,
            filename=file.filename,
            supersedes_document_id=supersedes_document_id or None,
        )
    except FileValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return AcquisitionResponse(
        document=record,
        pages_summary=[
            {
                "evidence_id": p.evidence_id,
                "page_number": p.page_number,
                "char_count": p.char_count,
                "has_text_layer": p.has_text_layer,
                "table_count": len(p.tables),
                "has_image": p.rendered_image_path is not None,
            }
            for p in pages
        ],
        acquisition_method_used=AcquisitionMethod.USER_UPLOAD,
        status="uploaded_pdf",
        message="Validated, extracted, rendered, and registered public PDF.",
    )
