"""Contract Time Machine FastAPI router: product catalog, timelines, diffs, and date matching."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from backend.compiler.version_matcher import (
    diff_contract_versions,
    get_product_timeline,
    list_products,
    match_contract_version,
)
from backend.schemas.charge_verification import (
    ContractDiffResponse,
    ContractTimelineResponse,
    ContractVersionMatchRequest,
    ContractVersionMatchResult,
    ProductCatalogEntry,
)

router = APIRouter(prefix="/api/time-machine", tags=["time-machine"])


@router.get("/products", response_model=list[ProductCatalogEntry])
def get_products_catalog(request: Request) -> list[ProductCatalogEntry]:
    """List all registered issuer/product/variant families with version & provenance metadata."""
    return list_products(request.app.state.registry)


@router.get("/timeline", response_model=ContractTimelineResponse)
def get_timeline(
    request: Request,
    product_id: str = Query(..., description="Product ID slug or document_id"),
) -> ContractTimelineResponse:
    """Return chronological contract versions and supersession lineage for a product."""
    timeline = get_product_timeline(request.app.state.registry, product_id)
    if timeline is None:
        raise HTTPException(
            status_code=404, detail=f"No registered contract versions found for {product_id!r}."
        )
    return timeline


@router.get("/diff", response_model=ContractDiffResponse)
def get_version_diff(
    request: Request,
    before_document_id: str = Query(..., description="Earlier contract version document_id"),
    after_document_id: str = Query(..., description="Later / revised contract version document_id"),
) -> ContractDiffResponse:
    """Compute a deterministic before-vs-after diff between two contract versions."""
    try:
        return diff_contract_versions(
            request.app.state.registry, before_document_id, after_document_id
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/match", response_model=ContractVersionMatchResult)
def match_version(
    req: ContractVersionMatchRequest, request: Request
) -> ContractVersionMatchResult:
    """Strictly match the governing contract version for an issuer/product/variant and date."""
    return match_contract_version(request.app.state.registry, req)
