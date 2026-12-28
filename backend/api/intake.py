"""Multimodal Redacted Intake API router for Charge Verifier."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile as StarletteUploadFile

from backend.gemini.client import GeminiInvocationError, GeminiNotConfiguredError
from backend.schemas.phase1 import (
    MAX_INTAKE_IMAGE_BYTES,
    IntakeParseJsonRequest,
    IntakeParseResponse,
)
from backend.services.intake_parser import (
    MAX_ALERT_TEXT_LENGTH,
    GeminiIntakeParser,
    IntakeImageValidationError,
    IntakePayloadTooLargeError,
    IntakeValidationError,
    decode_base64_image_with_cap,
)

router = APIRouter(prefix="/api/charge-verifier", tags=["charge-verifier"])

# Upper bound for raw JSON request body containing up to 5 MiB base64 image + 8 KB alert text.
_MAX_JSON_INTAKE_BYTES: int = 8 * 1024 * 1024
_UPLOAD_CHUNK_BYTES: int = 65536


def _safe_validation_errors(exc: ValidationError) -> list[dict[str, Any]]:
    """Strip raw input values from Pydantic validation errors so PII is never echoed."""
    safe: list[dict[str, Any]] = []
    for err in exc.errors():
        safe.append(
            {
                "loc": list(err.get("loc", ())),
                "msg": str(err.get("msg", "Validation error")),
                "type": str(err.get("type", "value_error")),
            }
        )
    return safe


async def _read_bounded_json_body(request: Request, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise IntakePayloadTooLargeError(
                f"JSON intake payload exceeds maximum allowed size ({max_bytes} bytes)."
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def _read_bounded_upload(
    upload: StarletteUploadFile, max_bytes: int
) -> tuple[bytes, str | None]:
    chunks: list[bytes] = []
    total = 0
    try:
        while True:
            chunk = await upload.read(_UPLOAD_CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise IntakePayloadTooLargeError(
                    f"Uploaded screenshot exceeds maximum allowed size ({max_bytes} bytes)."
                )
            chunks.append(chunk)
    finally:
        await upload.close()
    return b"".join(chunks), upload.content_type


def _resolve_parser(request: Request) -> GeminiIntakeParser:
    existing = getattr(request.app.state, "intake_parser", None)
    if isinstance(existing, GeminiIntakeParser):
        return existing
    return GeminiIntakeParser(
        settings=request.app.state.settings,
        registry=request.app.state.registry,
    )


@router.post(
    "/parse-intake",
    response_model=IntakeParseResponse,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "alert_text": {"type": "string", "maxLength": 8000},
                            "screenshot": {"type": "string", "format": "binary"},
                        },
                    }
                },
                "application/json": {
                    "schema": IntakeParseJsonRequest.model_json_schema()
                },
            },
        }
    },
)
async def parse_charge_intake(request: Request) -> IntakeParseResponse:
    """Parse a PII-scrubbed banking alert and/or statement screenshot into pre-fill candidates.

    Accepts both `multipart/form-data` (`alert_text` + `screenshot`) and `application/json`
    (`IntakeParseJsonRequest`). Never auto-executes verification (`requires_user_confirmation=True`).
    """
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()

    alert_text: str | None = None
    image_bytes: bytes | None = None
    image_mime_type: str | None = None

    try:
        if content_type == "application/json":
            raw_body = await _read_bounded_json_body(request, _MAX_JSON_INTAKE_BYTES)
            if not raw_body or not raw_body.strip():
                raise HTTPException(
                    status_code=400,
                    detail="Request body is empty; provide alert_text and/or screenshot image.",
                )
            try:
                parsed_json = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise HTTPException(
                    status_code=400,
                    detail="Malformed JSON body.",
                ) from exc

            try:
                req_model = IntakeParseJsonRequest.model_validate(parsed_json)
            except ValidationError as exc:
                raise HTTPException(
                    status_code=422,
                    detail=_safe_validation_errors(exc),
                ) from exc

            alert_text = req_model.alert_text
            if req_model.image_base64:
                image_bytes = decode_base64_image_with_cap(
                    req_model.image_base64,
                    max_bytes=MAX_INTAKE_IMAGE_BYTES,
                )
                image_mime_type = req_model.image_mime_type

        elif content_type == "multipart/form-data":
            try:
                form = await request.form()
            except Exception as exc:
                raise HTTPException(
                    status_code=400,
                    detail="Malformed multipart/form-data request.",
                ) from exc

            raw_alert = form.get("alert_text")
            if raw_alert is not None:
                if not isinstance(raw_alert, str):
                    raise IntakeValidationError("alert_text must be a string field.")
                if len(raw_alert) > MAX_ALERT_TEXT_LENGTH:
                    raise IntakeValidationError(
                        f"alert_text exceeds maximum allowed length ({MAX_ALERT_TEXT_LENGTH} characters)."
                    )
                alert_text = raw_alert

            raw_screenshot = form.get("screenshot")
            if raw_screenshot is not None:
                if not isinstance(raw_screenshot, StarletteUploadFile):
                    raise IntakeImageValidationError(
                        "screenshot must be an uploaded image file."
                    )
                uploaded_bytes, uploaded_mime = await _read_bounded_upload(
                    raw_screenshot, MAX_INTAKE_IMAGE_BYTES
                )
                if len(uploaded_bytes) == 0:
                    if raw_screenshot.filename:
                        raise IntakeImageValidationError("Uploaded screenshot is empty.")
                else:
                    image_bytes = uploaded_bytes
                    image_mime_type = uploaded_mime

            has_text = bool(alert_text and alert_text.strip())
            has_image = image_bytes is not None
            if not has_text and not has_image:
                raise IntakeValidationError(
                    "Provide non-empty alert_text and/or an uploaded screenshot image."
                )

        else:
            raise HTTPException(
                status_code=400,
                detail="Unsupported or missing Content-Type; use multipart/form-data or application/json.",
            )

        parser = _resolve_parser(request)
        return await run_in_threadpool(
            parser.parse,
            alert_text=alert_text,
            image_bytes=image_bytes,
            image_mime_type=image_mime_type,
        )

    except HTTPException:
        raise
    except IntakePayloadTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except IntakeImageValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except IntakeValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except GeminiNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except GeminiInvocationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
