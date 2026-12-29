"""CrashLab AI v3 FastAPI application entrypoint."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qsl

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.acquisition.registry import ContractRegistry
from backend.acquisition.service import EvidenceAcquisitionService
from backend.api import (
    cards,
    charge_verifier,
    compiler,
    dossier,
    evaluation,
    health,
    intake,
    interpreter,
    registry,
    regulatory,
    simulator,
    time_machine,
)
from backend.compiler.pipeline import ContractCompilerPipeline
from backend.config import Settings, get_settings
from backend.demo_seed import ensure_demo_seed_if_empty
from backend.security.cache_ttl import prune_expired_artifacts
from backend.security.pii_guard import (
    PiiDetectedError,
    assert_no_pii_in_payload,
    detect_pii_in_text,
    install_log_redaction,
)
from backend.security.rate_limit import (
    ConcurrencyLimitExceeded,
    RateLimitController,
    concurrency_exceeded_response,
    extract_client_ip,
    rate_limit_exceeded_response,
)

logger = logging.getLogger(__name__)

# Content-Security-Policy compatible with the Vite + React + Tailwind CSS v4 production bundle.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

MAX_JSON_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB cap for JSON / form scenario payloads


class SecurityHeadersMiddleware:
    """Outermost ASGI middleware applying strict security headers and safe 500 handling."""

    def __init__(self, app: ASGIApp, *, environment: str = "development") -> None:
        self.app = app
        self.environment = environment

    def _apply_headers(self, headers: MutableHeaders) -> None:
        headers["X-Content-Type-Options"] = "nosniff"
        headers["X-Frame-Options"] = "DENY"
        headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
        headers["Cross-Origin-Opener-Policy"] = "same-origin"
        headers["Cross-Origin-Resource-Policy"] = "same-origin"
        if self.environment == "production":
            headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                headers = MutableHeaders(scope=message)
                self._apply_headers(headers)
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            logger.exception("Unhandled server error on path=%s", scope.get("path", ""))
            if response_started:
                raise
            err_resp = JSONResponse(
                status_code=500,
                content={"detail": "An unexpected internal server error occurred."},
            )
            await err_resp(scope, receive, send_with_headers)


class RateLimitMiddleware:
    """Sliding-window per-client IP rate limiter + expensive-endpoint concurrency guard."""

    def __init__(self, app: ASGIApp, *, controller: RateLimitController) -> None:
        self.app = app
        self.controller = controller

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.controller.enabled:
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        client_ip = extract_client_ip(
            request, trust_proxy_headers=self.controller.trust_proxy_headers
        )
        decision = self.controller.limiter.check(client_ip, path)
        if not decision.allowed:
            resp = rate_limit_exceeded_response(decision)
            await resp(scope, receive, send)
            return

        async def send_with_rate_headers(message: Message) -> None:
            if message["type"] == "http.response.start" and decision.bucket != "exempt":
                headers = MutableHeaders(scope=message)
                headers["X-RateLimit-Limit"] = str(decision.limit)
                headers["X-RateLimit-Remaining"] = str(decision.remaining)
            await send(message)

        if self.controller.limiter.is_expensive_path(path):
            try:
                async with self.controller.concurrency.slot():
                    await self.app(scope, receive, send_with_rate_headers)
            except ConcurrencyLimitExceeded as exc:
                resp = concurrency_exceeded_response(exc)
                await resp(scope, receive, send)
            return

        await self.app(scope, receive, send_with_rate_headers)


class PiiInputGuardMiddleware:
    """Rejects payment card numbers (Luhn), CVV/CVC, expiry, and bank passwords on API inputs."""

    def __init__(
        self, app: ASGIApp, *, max_json_bytes: int = MAX_JSON_BODY_BYTES
    ) -> None:
        self.app = app
        self.max_json_bytes = max_json_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "GET").upper()
        path = scope.get("path", "")
        if method not in {"POST", "PUT", "PATCH"} or not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return

        # Exempt multimodal redacted intake (runs deterministic pre-LLM scrub_intake_text())
        # and safe BIN lookup (enforces strict 6-8 digit HTTP 400 rejection without logging PANs).
        if path.rstrip("/") in {
            "/api/charge-verifier/parse-intake",
            "/api/cards/identify-bin",
        }:
            await self.app(scope, receive, send)
            return

        headers = {
            k.decode("latin1").lower(): v.decode("latin1")
            for k, v in scope.get("headers", [])
        }
        content_type = headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type not in {"application/json", "application/x-www-form-urlencoded"}:
            # Multipart PDF upload metadata is checked in backend/api/registry.py
            # so streaming 413 size enforcement remains intact.
            await self.app(scope, receive, send)
            return

        chunks: list[bytes] = []
        total = 0
        while True:
            message = await receive()
            msg_type = message.get("type")
            if msg_type == "http.request":
                chunk = message.get("body", b"")
                total += len(chunk)
                if total > self.max_json_bytes:
                    resp = JSONResponse(
                        status_code=413,
                        content={
                            "detail": (
                                f"Request payload exceeds maximum allowed size "
                                f"({self.max_json_bytes} bytes)."
                            )
                        },
                    )
                    await resp(scope, receive, send)
                    return
                chunks.append(chunk)
                if not message.get("more_body", False):
                    break
            elif msg_type == "http.disconnect":
                return

        raw_body = b"".join(chunks)
        if raw_body:
            try:
                if content_type == "application/json":
                    try:
                        parsed = json.loads(raw_body.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        # Even malformed JSON with raw PAN/CVV/credentials is rejected cleanly.
                        text = raw_body.decode("utf-8", errors="ignore")
                        cats = detect_pii_in_text(text)
                        if cats:
                            from backend.security.pii_guard import PiiFinding

                            raise PiiDetectedError(
                                [PiiFinding(category=c, field_path="body") for c in cats]
                            )
                        parsed = None
                    if parsed is not None:
                        assert_no_pii_in_payload(parsed)
                elif content_type == "application/x-www-form-urlencoded":
                    form_pairs = parse_qsl(
                        raw_body.decode("utf-8", errors="ignore"), keep_blank_values=True
                    )
                    assert_no_pii_in_payload({k: v for k, v in form_pairs})
            except PiiDetectedError as exc:
                resp = JSONResponse(
                    status_code=400,
                    content={
                        "detail": str(exc),
                        "privacy_guidance": exc.privacy_guidance,
                        "detected_categories": list(exc.categories),
                    },
                )
                await resp(scope, receive, send)
                return

        body_replayed = False

        async def replay_receive() -> Message:
            nonlocal body_replayed
            if not body_replayed:
                body_replayed = True
                return {"type": "http.request", "body": raw_body, "more_body": False}
            return await receive()

        await self.app(scope, replay_receive, send)


def create_app(settings_override: Settings | None = None) -> FastAPI:
    settings = settings_override or get_settings()
    install_log_redaction(settings.crashlab_log_level)

    rate_limit_controller = RateLimitController(
        enabled=settings.crashlab_rate_limit_enabled,
        window_seconds=settings.crashlab_rate_limit_window_seconds,
        general_max_requests=settings.crashlab_rate_limit_general_requests,
        expensive_max_requests=settings.crashlab_rate_limit_expensive_requests,
        max_concurrent_expensive=settings.crashlab_max_concurrent_expensive,
        concurrency_wait_seconds=settings.crashlab_concurrency_wait_seconds,
        trust_proxy_headers=settings.crashlab_trust_proxy_headers,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings.ensure_dirs()
        if settings.crashlab_cache_prune_on_startup:
            try:
                prune_expired_artifacts(settings, app.state.registry)
            except Exception:
                logger.exception("Startup cache TTL prune encountered an error")
        if settings.crashlab_auto_seed_demo and settings.crashlab_env != "test":
            try:
                ensure_demo_seed_if_empty(app.state.registry, settings)
            except Exception:
                logger.exception("Startup demo seed hook encountered an error")
        yield

    app = FastAPI(
        title="CrashLab AI v3",
        description="Evidence-Grounded Financial Contract Intelligence and Verification",
        version="0.3.0",
        lifespan=lifespan,
    )

    settings.ensure_dirs()
    app.state.settings = settings
    app.state.registry = ContractRegistry(settings.registry_db_path)
    app.state.acquisition_service = EvidenceAcquisitionService(settings, app.state.registry)
    app.state.compiler_pipeline = ContractCompilerPipeline(settings, app.state.registry)
    app.state.rate_limit_controller = rate_limit_controller
    app.state.recent_verifications = {}

    # Middleware order (last added runs outermost):
    # SecurityHeaders -> CORS -> RateLimit -> PiiInputGuard -> FastAPI routes
    app.add_middleware(PiiInputGuardMiddleware)
    app.add_middleware(RateLimitMiddleware, controller=rate_limit_controller)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )
    app.add_middleware(SecurityHeadersMiddleware, environment=settings.crashlab_env)

    app.include_router(health.router)
    app.include_router(cards.router)
    app.include_router(registry.router)
    app.include_router(compiler.router)
    app.include_router(interpreter.router)
    app.include_router(charge_verifier.router)
    app.include_router(intake.router)
    app.include_router(dossier.router)
    app.include_router(simulator.router)
    app.include_router(time_machine.router)
    app.include_router(regulatory.router)
    app.include_router(evaluation.router)

    static_dir = Path(settings.crashlab_static_dir)
    if static_dir.exists() and (static_dir / "index.html").exists():
        assets_dir = static_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> FileResponse:
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API endpoint not found.")
            resolved_root = static_dir.resolve()
            candidate = (resolved_root / full_path).resolve()
            if (
                full_path
                and resolved_root in candidate.parents
                and candidate.is_file()
            ):
                return FileResponse(str(candidate))
            return FileResponse(str(resolved_root / "index.html"))

    return app


app = create_app()
