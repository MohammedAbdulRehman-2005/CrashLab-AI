"""Evidence acquisition orchestration: Playwright -> HTTPX fallback -> PDF ingestion."""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from backend.acquisition.discovery import discover_official_document_links
from backend.acquisition.httpx_fetcher import FetchError, safe_httpx_fetch
from backend.acquisition.pdf_processor import extract_pdf_evidence
from backend.acquisition.playwright_fetcher import (
    PlaywrightAcquisitionError,
    safe_playwright_render_html,
)
from backend.acquisition.registry import ContractRegistry
from backend.config import Settings
from backend.schemas.common import AcquisitionMethod, CardType, ProvenanceKind, utc_now
from backend.schemas.evidence import (
    AcquireUrlRequest,
    AcquisitionResponse,
    DiscoveredLink,
    DocumentKind,
    DocumentRecord,
    PageEvidence,
)
from backend.security.file_guard import (
    FileValidationError,
    inspect_and_validate_pdf_bytes,
    resolve_safe_document_path,
    to_portable_posix_path,
    validate_content_type_for_pdf,
)
from backend.security.prompt_guard import detect_prompt_injection_signals
from backend.security.url_guard import UrlValidationError, validate_url_syntax_and_domain


def _is_pdf_response(url: str, content_type: str | None, body: bytes) -> bool:
    if body.startswith(b"%PDF-"):
        return True
    path = urlsplit(url).path.lower()
    if path.endswith(".pdf") and validate_content_type_for_pdf(content_type):
        return True
    if content_type and content_type.split(";", 1)[0].strip().lower() == "application/pdf":
        return True
    return False


def _pages_summary(pages: list[PageEvidence]) -> list[dict[str, object]]:
    return [
        {
            "evidence_id": p.evidence_id,
            "page_number": p.page_number,
            "char_count": p.char_count,
            "has_text_layer": p.has_text_layer,
            "table_count": len(p.tables),
            "has_image": p.rendered_image_path is not None,
        }
        for p in pages
    ]


class EvidenceAcquisitionService:
    def __init__(self, settings: Settings, registry: ContractRegistry) -> None:
        self.settings = settings
        self.registry = registry
        self.settings.ensure_dirs()

    def ingest_pdf_bytes(
        self,
        pdf_bytes: bytes,
        *,
        issuer: str,
        product_name: str,
        variant: str | None = None,
        card_type: CardType = "credit",
        document_kind: DocumentKind = DocumentKind.OTHER_CONTRACTUAL,
        source_url: str | None = None,
        redirect_chain: list[str] | None = None,
        acquisition_method: AcquisitionMethod = AcquisitionMethod.USER_UPLOAD,
        provenance: ProvenanceKind = ProvenanceKind.USER_UPLOAD_PUBLIC,
        filename: str | None = None,
        title_override: str | None = None,
        supersedes_document_id: str | None = None,
        discovered_links: list[DiscoveredLink] | None = None,
        render_images: bool = True,
    ) -> tuple[DocumentRecord, list[PageEvidence]]:
        """Validate, store content-addressed PDF, extract text/tables/PNGs, and register."""
        safe_meta = inspect_and_validate_pdf_bytes(
            pdf_bytes,
            max_bytes=self.settings.crashlab_max_pdf_bytes,
            max_pages=self.settings.crashlab_max_pdf_pages,
            filename=filename,
            reject_active_content=True,
        )
        sha256 = hashlib.sha256(pdf_bytes).hexdigest()
        doc_id = f"doc_{sha256[:12]}_{uuid.uuid4().hex[:6]}"
        stored_path = self.settings.documents_dir / f"{sha256}.pdf"
        if not stored_path.exists():
            stored_path.write_bytes(pdf_bytes)

        pages = extract_pdf_evidence(
            pdf_bytes,
            document_id=doc_id,
            pages_dir=self.settings.pages_dir,
            render_dpi=self.settings.crashlab_render_dpi,
            max_render_pixels=self.settings.crashlab_max_render_pixels,
            max_pages=self.settings.crashlab_max_pdf_pages,
            render_images=render_images,
        )

        combined_text = "\n".join(p.text for p in pages)
        injection_signals = detect_prompt_injection_signals(combined_text)
        summary = safe_meta.summary.model_copy(
            update={"prompt_injection_signals": injection_signals}
        )
        if injection_signals:
            summary.warnings.append(
                f"Detected {len(injection_signals)} heuristic prompt-injection signal(s); "
                "document treated strictly as untrusted data."
            )
        if all(not p.has_text_layer for p in pages):
            summary.warnings.append(
                "No extractable text layer detected (likely scanned PDF); "
                "textual quotation verification will mark rules unverified."
            )

        record = DocumentRecord(
            document_id=doc_id,
            issuer=issuer,
            product_name=product_name,
            variant=variant,
            card_type=card_type,
            document_kind=document_kind,
            title=title_override or safe_meta.title or filename,
            source_url=source_url,
            redirect_chain=redirect_chain or [],
            retrieved_at=utc_now(),
            document_sha256=sha256,
            file_path=to_portable_posix_path(stored_path),
            acquisition_method=acquisition_method,
            provenance=provenance,
            page_count=len(pages),
            # Never invent or assume publication/effective dates on ingestion!
            publication_date=None,
            effective_from=None,
            effective_until=None,
            date_notes="Dates unset on acquisition; established only from verified document clauses or explicit registry record.",
            security_summary=summary,
            discovered_links=discovered_links or [],
        )
        self.registry.save_document(record, pages)

        if supersedes_document_id:
            if self.registry.get_document(supersedes_document_id) is not None:
                self.registry.link_supersedes(
                    record.document_id,
                    supersedes_document_id,
                    note="Linked during acquisition.",
                )
                record = self.registry.get_document(record.document_id) or record

        return record, pages

    async def acquire_from_url(self, req: AcquireUrlRequest) -> AcquisitionResponse:
        """Acquire an official PDF or discover official contract PDFs from an issuer URL."""
        allowed = self.settings.allowed_issuer_domains
        validate_url_syntax_and_domain(req.url, allowed, require_allowlist=True)

        looks_like_pdf = urlsplit(req.url).path.lower().endswith(".pdf")
        method_used: AcquisitionMethod = AcquisitionMethod.HTTPX

        # 1. Direct PDFs always try DNS-pinned HTTPX first for strongest SSRF/DNS-rebinding safety.
        if looks_like_pdf or not req.prefer_playwright:
            try:
                fetched = await safe_httpx_fetch(
                    req.url,
                    allowed_domains=allowed,
                    max_bytes=self.settings.crashlab_max_pdf_bytes,
                    timeout_seconds=self.settings.crashlab_fetch_timeout_seconds,
                    max_redirects=self.settings.crashlab_max_redirects,
                )
                if _is_pdf_response(fetched.final_url, fetched.content_type, fetched.body):
                    record, pages = self.ingest_pdf_bytes(
                        fetched.body,
                        issuer=req.issuer,
                        product_name=req.product_name,
                        variant=req.variant,
                        card_type=req.card_type,
                        document_kind=req.document_kind,
                        source_url=fetched.final_url,
                        redirect_chain=fetched.redirect_chain,
                        acquisition_method=AcquisitionMethod.HTTPX,
                        provenance=ProvenanceKind.LIVE_OFFICIAL_FETCH,
                        supersedes_document_id=req.supersedes_document_id,
                    )
                    return AcquisitionResponse(
                        document=record,
                        pages_summary=_pages_summary(pages),
                        acquisition_method_used=AcquisitionMethod.HTTPX,
                        status="acquired_pdf",
                        message="Acquired and validated official PDF via DNS-pinned HTTPX.",
                    )

                html = fetched.body.decode("utf-8", errors="replace")
                links = discover_official_document_links(html, fetched.final_url, allowed)
                if req.follow_first_pdf_link:
                    pdf_link = next(
                        (
                            lnk
                            for lnk in links
                            if lnk.allowed_domain and urlsplit(lnk.url).path.lower().endswith(".pdf")
                        ),
                        None,
                    )
                    if pdf_link is not None:
                        return await self._fetch_discovered_pdf(
                            pdf_link, req, AcquisitionMethod.HTTPX, links
                        )
                return AcquisitionResponse(
                    discovered_links=links,
                    acquisition_method_used=AcquisitionMethod.HTTPX,
                    status="discovered_links",
                    message=(
                        f"Fetched HTML page and discovered {len(links)} candidate contract link(s)."
                    ),
                )
            except (UrlValidationError, FileValidationError):
                raise
            except FetchError as exc:
                if not self.settings.crashlab_enable_playwright:
                    raise
                httpx_err = str(exc)
        else:
            httpx_err = ""

        # 2. Use Playwright for JS-rendered portals or when HTTPX HTML fetch failed.
        if self.settings.crashlab_enable_playwright:
            try:
                rendered = await safe_playwright_render_html(
                    req.url,
                    allowed_domains=allowed,
                    timeout_ms=self.settings.crashlab_playwright_timeout_ms,
                )
                links = discover_official_document_links(
                    rendered.html, rendered.final_url, allowed
                )
                method_used = AcquisitionMethod.PLAYWRIGHT
                if req.follow_first_pdf_link:
                    pdf_link = next(
                        (
                            lnk
                            for lnk in links
                            if lnk.allowed_domain and urlsplit(lnk.url).path.lower().endswith(".pdf")
                        ),
                        None,
                    )
                    if pdf_link is not None:
                        return await self._fetch_discovered_pdf(
                            pdf_link, req, AcquisitionMethod.PLAYWRIGHT_THEN_HTTPX_PDF, links
                        )
                return AcquisitionResponse(
                    discovered_links=links,
                    acquisition_method_used=method_used,
                    status="discovered_links",
                    message=(
                        f"Rendered page with Playwright and discovered {len(links)} candidate link(s)."
                    ),
                )
            except PlaywrightAcquisitionError as pw_exc:
                # Fallback to HTTPX if Playwright was requested first and failed
                if req.prefer_playwright and not httpx_err:
                    fetched = await safe_httpx_fetch(
                        req.url,
                        allowed_domains=allowed,
                        max_bytes=self.settings.crashlab_max_pdf_bytes,
                        timeout_seconds=self.settings.crashlab_fetch_timeout_seconds,
                        max_redirects=self.settings.crashlab_max_redirects,
                    )
                    if _is_pdf_response(fetched.final_url, fetched.content_type, fetched.body):
                        record, pages = self.ingest_pdf_bytes(
                            fetched.body,
                            issuer=req.issuer,
                            product_name=req.product_name,
                            variant=req.variant,
                            card_type=req.card_type,
                            document_kind=req.document_kind,
                            source_url=fetched.final_url,
                            redirect_chain=fetched.redirect_chain,
                            acquisition_method=AcquisitionMethod.HTTPX,
                            provenance=ProvenanceKind.LIVE_OFFICIAL_FETCH,
                            supersedes_document_id=req.supersedes_document_id,
                        )
                        return AcquisitionResponse(
                            document=record,
                            pages_summary=_pages_summary(pages),
                            acquisition_method_used=AcquisitionMethod.HTTPX,
                            status="acquired_pdf",
                            message=(
                                "Playwright unavailable; acquired PDF via DNS-pinned HTTPX fallback."
                            ),
                        )
                    html = fetched.body.decode("utf-8", errors="replace")
                    links = discover_official_document_links(html, fetched.final_url, allowed)
                    return AcquisitionResponse(
                        discovered_links=links,
                        acquisition_method_used=AcquisitionMethod.HTTPX,
                        status="discovered_links",
                        message=(
                            f"Playwright unavailable ({pw_exc}); discovered {len(links)} link(s) via HTTPX fallback."
                        ),
                    )
                raise FetchError(
                    f"Acquisition failed. HTTPX error: {httpx_err}; Playwright error: {pw_exc}"
                ) from pw_exc

        raise FetchError(f"Acquisition failed: {httpx_err}")

    async def _fetch_discovered_pdf(
        self,
        pdf_link: DiscoveredLink,
        req: AcquireUrlRequest,
        method: AcquisitionMethod,
        all_links: list[DiscoveredLink],
    ) -> AcquisitionResponse:
        fetched = await safe_httpx_fetch(
            pdf_link.url,
            allowed_domains=self.settings.allowed_issuer_domains,
            max_bytes=self.settings.crashlab_max_pdf_bytes,
            timeout_seconds=self.settings.crashlab_fetch_timeout_seconds,
            max_redirects=self.settings.crashlab_max_redirects,
        )
        if not _is_pdf_response(fetched.final_url, fetched.content_type, fetched.body):
            return AcquisitionResponse(
                discovered_links=all_links,
                acquisition_method_used=method,
                status="discovered_links",
                message=f"Followed link {pdf_link.url}, but upstream did not return a PDF.",
            )
        record, pages = self.ingest_pdf_bytes(
            fetched.body,
            issuer=req.issuer,
            product_name=req.product_name,
            variant=req.variant,
            card_type=req.card_type,
            document_kind=pdf_link.classified_kind,
            source_url=fetched.final_url,
            redirect_chain=fetched.redirect_chain,
            acquisition_method=method,
            provenance=ProvenanceKind.LIVE_OFFICIAL_FETCH,
            supersedes_document_id=req.supersedes_document_id,
            discovered_links=all_links,
        )
        return AcquisitionResponse(
            document=record,
            discovered_links=all_links,
            pages_summary=_pages_summary(pages),
            acquisition_method_used=method,
            status="acquired_pdf",
            message=f"Discovered and acquired official PDF: {fetched.final_url}",
        )


def read_safe_document_bytes(record: DocumentRecord, settings: Settings) -> bytes:
    """Safely read stored PDF bytes while preventing path traversal outside documents_dir."""
    target = resolve_safe_document_path(record.file_path, settings.documents_dir)
    if not target.is_file():
        raise FileNotFoundError(
            f"Registered PDF for {record.document_id} is unavailable on disk."
        )
    return target.read_bytes()
