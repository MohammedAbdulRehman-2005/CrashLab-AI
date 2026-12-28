"""End-to-end Financial Contract Compiler pipeline."""

from __future__ import annotations

import uuid

from backend.acquisition.registry import ContractRegistry
from backend.compiler.verifier import verify_extraction_envelope_with_conflicts
from backend.config import Settings
from backend.gemini.extractor import GeminiContractExtractor
from backend.schemas.common import RuleOrigin, VerificationStatus, utc_now
from backend.schemas.evidence import DocumentRecord, PageEvidence
from backend.schemas.extraction import ExtractionEnvelope
from backend.schemas.verification import CompilationReport, VerifiedRuleResult


def _summarize(results: list[VerifiedRuleResult]) -> dict[str, int]:
    return {
        "total": len(results),
        "verified_textual_structural": sum(
            1
            for r in results
            if r.verification_status == VerificationStatus.VERIFIED_TEXTUAL_STRUCTURAL
        ),
        "unverified": sum(
            1 for r in results if r.verification_status == VerificationStatus.UNVERIFIED
        ),
        "rejected": sum(
            1 for r in results if r.verification_status == VerificationStatus.REJECTED
        ),
    }


def compile_from_envelope(
    envelope: ExtractionEnvelope,
    document: DocumentRecord,
    pages: list[PageEvidence],
    *,
    origin: RuleOrigin,
    model_id: str | None = None,
    api_version: str | None = None,
    registry: ContractRegistry | None = None,
) -> CompilationReport:
    """Verify, locate evidence bboxes, detect conflicts, and compile a CompilationReport."""
    results, conflicts, pub_date, eff_from, eff_until, warnings = (
        verify_extraction_envelope_with_conflicts(envelope, document, pages, origin=origin)
    )
    report = CompilationReport(
        report_id=f"rep_{document.document_id}_{uuid.uuid4().hex[:8]}",
        document_id=document.document_id,
        document_sha256=document.document_sha256,
        origin=origin,
        model_id=model_id,
        api_version=api_version,
        compiled_at=utc_now(),
        is_mock_or_fixture=(origin != RuleOrigin.LIVE_GEMINI_EXTRACTED),
        summary_counts=_summarize(results),
        rules=results,
        conflicting_clauses=conflicts,
        abstentions=envelope.abstentions,
        document_effective_from=eff_from,
        document_effective_until=eff_until,
        document_publication_date=pub_date,
        warnings=warnings,
    )
    if registry is not None:
        registry.save_report(report)
    return report


class ContractCompilerPipeline:
    def __init__(
        self,
        settings: Settings,
        registry: ContractRegistry,
        extractor: GeminiContractExtractor | None = None,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.extractor = extractor or GeminiContractExtractor(settings)

    def compile_document_live(
        self, document_id: str, *, model: str | None = None
    ) -> CompilationReport:
        """Run real Gemini Interactions API extraction and deterministic verification.

        Never substitutes hardcoded issuer fees if Gemini is unconfigured or fails.
        """
        document = self.registry.get_document(document_id)
        if document is None:
            raise KeyError(f"Document {document_id!r} not found in registry.")
        pages = self.registry.get_pages(document_id)
        extraction = self.extractor.extract(
            document, pages, model=model, include_pdf_bytes=True
        )
        return compile_from_envelope(
            extraction.envelope,
            document,
            pages,
            origin=RuleOrigin.LIVE_GEMINI_EXTRACTED,
            model_id=extraction.model_id,
            api_version=extraction.api_version,
            registry=self.registry,
        )
