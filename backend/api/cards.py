"""Safe 6-to-8 digit BIN/IIN identification API router.

Strictly returns HTTP 400 (never 422) with exact guidance on any input shorter than 6
digits, longer than 8 digits (including 9-digit or 16-digit card numbers), or non-numeric,
and NEVER logs raw rejected BIN values.
"""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, HTTPException, Request

from backend.schemas.cards import (
    BIN_VALIDATION_ERROR_MESSAGE,
    BinLookupRequest,
    BinLookupResponse,
)
from backend.services.bin_lookup import BinValidationError, identify_bin

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/cards", tags=["cards"])

_MAX_BIN_BODY_BYTES = 4096


@router.post(
    "/identify-bin",
    response_model=BinLookupResponse,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": BinLookupRequest.model_json_schema()
                }
            },
        }
    },
)
async def identify_card_bin(request: Request) -> BinLookupResponse:
    """Identify card issuer, type (credit/debit), network, and matching registry contracts from 6-8 digit BIN."""
    raw_body = await request.body()
    if not raw_body or len(raw_body) > _MAX_BIN_BODY_BYTES:
        logger.warning("Rejected /api/cards/identify-bin request: invalid payload size")
        raise HTTPException(status_code=400, detail=BIN_VALIDATION_ERROR_MESSAGE)

    try:
        parsed = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        logger.warning("Rejected /api/cards/identify-bin request: malformed JSON")
        raise HTTPException(status_code=400, detail=BIN_VALIDATION_ERROR_MESSAGE) from None

    if not isinstance(parsed, dict) or set(parsed.keys()) != {"bin"}:
        logger.warning("Rejected /api/cards/identify-bin request: unexpected fields")
        raise HTTPException(status_code=400, detail=BIN_VALIDATION_ERROR_MESSAGE)

    try:
        result = identify_bin(parsed.get("bin"), request.app.state.registry)
    except BinValidationError:
        # NEVER log the raw input value (may be an accidental full card number / PAN).
        logger.warning("Rejected /api/cards/identify-bin request: invalid BIN digit length or format")
        raise HTTPException(status_code=400, detail=BIN_VALIDATION_ERROR_MESSAGE) from None

    return result
