"""Phase 1 locked Pydantic v2 contracts for Multimodal Redacted Intake & Forensic Dossier PDF Export.

Locked in Step 0 before worker execution so backend services, API routers, and React UI
share 100% identical request/response types with zero schema drift.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import Field, model_validator

from backend.schemas.charge_verification import (
    ChargeType,
    ChargeVerificationRequest,
    ChargeVerificationResponse,
)
from backend.schemas.common import StrictBaseModel, StrictDecimal

ALLOWED_INTAKE_IMAGE_MIMES: tuple[str, ...] = (
    "image/png",
    "image/jpeg",
    "image/webp",
)
MAX_INTAKE_IMAGE_BYTES: int = 5 * 1024 * 1024  # 5 MiB

IntakeImageMime = Literal["image/png", "image/jpeg", "image/webp"]


class IntakeParseJsonRequest(StrictBaseModel):
    """JSON alternative payload for POST /api/charge-verifier/parse-intake.

    Note: The endpoint also accepts multipart/form-data (`alert_text` + `screenshot` UploadFile).
    All text is deterministically scrubbed for PII in memory BEFORE Gemini invocation or logging.
    """

    alert_text: str | None = Field(default=None, max_length=8000)
    image_base64: str | None = Field(default=None)
    image_mime_type: IntakeImageMime | None = Field(default=None)

    @model_validator(mode="after")
    def _validate_non_empty(self) -> IntakeParseJsonRequest:
        has_text = bool(self.alert_text and self.alert_text.strip())
        has_img = bool(self.image_base64 and self.image_base64.strip())
        if not has_text and not has_img:
            raise ValueError(
                "Provide non-empty alert_text and/or an uploaded screenshot image."
            )
        if has_img and self.image_mime_type is None:
            raise ValueError(
                "image_mime_type ('image/png', 'image/jpeg', or 'image/webp') is required when image_base64 is supplied."
            )
        return self


class GeminiIntakeRawPayload(StrictBaseModel):
    """Flat JSON-Schema-compatible structured output contract for Gemini Helium intake parsing."""

    issuer: str | None = Field(
        default=None,
        description="Issuer bank name ONLY if explicitly visible in the alert/screenshot (e.g. 'HDFC Bank', 'SBI Card', 'ICICI Bank'), else null.",
    )
    card_variant: str | None = Field(
        default=None,
        description="Credit card variant/product name ONLY if explicitly visible (e.g. 'Millennia', 'SimplyCLICK', 'Emeralde'), else null.",
    )
    charge_type: str | None = Field(
        default=None,
        description=(
            "One of: joining_fee, renewal_fee, annual_fee_waiver, late_payment_fee, "
            "forex_dcc_fee, cash_advance_fee, cashback_cap_exclusion, interest_revolving_charge, "
            "debit_amc, atm_withdrawal_fee, card_replacement_fee, or null if uncertain."
        ),
    )
    reported_amount_inr: str | None = Field(
        default=None,
        description="Billed/debited fee or credited cashback amount in INR as a plain decimal string (e.g. '1062.00'), else null.",
    )
    tax_included: bool | None = Field(
        default=None,
        description="True if text explicitly states GST/tax is included, False if pre-tax/exclusive, else null.",
    )
    statement_date: str | None = Field(
        default=None,
        description="ISO YYYY-MM-DD statement date ONLY if explicitly stated, else null.",
    )
    transaction_date: str | None = Field(
        default=None,
        description="ISO YYYY-MM-DD fee debit or transaction date ONLY if explicitly stated, else null.",
    )
    payment_due_date: str | None = Field(
        default=None,
        description="ISO YYYY-MM-DD payment due date ONLY if explicitly stated, else null.",
    )
    outstanding_balance_inr: str | None = Field(
        default=None,
        description="Statement or outstanding balance in INR as a plain decimal string ONLY if stated, else null.",
    )
    transaction_amount_inr: str | None = Field(
        default=None,
        description="Underlying retail/forex/cash transaction amount in INR as a plain decimal string ONLY if stated, else null.",
    )
    transaction_category: str | None = Field(
        default=None,
        description="Merchant or spend category ONLY if explicitly stated, else null.",
    )
    is_dcc_transaction: bool | None = Field(
        default=None,
        description="True ONLY if Dynamic Currency Conversion (DCC) is explicitly indicated, else null.",
    )
    confidence_notes: list[str] = Field(
        default_factory=list,
        description="Short factual notes about extracted values, redactions seen, or ambiguous/missing fields.",
    )


class IntakeParseResponse(StrictBaseModel):
    """Locked response contract for POST /api/charge-verifier/parse-intake.

    Never auto-executes verification; returns pre-fill candidates for explicit user review.
    """

    intake_id: str
    parsed_at: datetime
    source_modality: Literal["text", "image", "multimodal"]
    sanitized_text_preview: str | None = None
    issuer: str | None = None
    card_variant: str | None = None
    matched_product_id: str | None = None
    matched_document_id: str | None = None
    charge_type: ChargeType | None = None
    reported_amount_inr: StrictDecimal | None = None
    tax_included: bool | None = None
    statement_date: date | None = None
    transaction_date: date | None = None
    payment_due_date: date | None = None
    outstanding_balance_inr: StrictDecimal | None = None
    transaction_amount_inr: StrictDecimal | None = None
    transaction_category: str | None = None
    is_dcc_transaction: bool | None = None
    missing_fields: list[str] = Field(default_factory=list)
    confidence_notes: list[str] = Field(default_factory=list)
    pii_redacted_count: int = Field(default=0, ge=0)
    pii_redacted_categories: list[str] = Field(default_factory=list)
    requires_user_confirmation: Literal[True] = True
    model_id: str
    api_version: str
    interaction_id: str


class DossierExportRequest(StrictBaseModel):
    """Locked request contract for POST /api/charge-verifier/export-dossier.

    Returns `application/pdf` with Content-Disposition attachment header.
    """

    verification_id: str | None = Field(default=None, max_length=120)
    verification: ChargeVerificationResponse | None = None
    verification_request: ChargeVerificationRequest | None = None
    recipient_label: str = Field(
        default="Customer Support / Nodal Officer — Credit Cards",
        max_length=160,
    )

    @model_validator(mode="after")
    def _validate_source(self) -> DossierExportRequest:
        if (
            self.verification is None
            and not self.verification_id
            and self.verification_request is None
        ):
            raise ValueError(
                "Provide `verification` (completed ChargeVerificationResponse), "
                "`verification_id`, or `verification_request`."
            )
        if (
            self.verification is not None
            and self.verification_id
            and self.verification_id != self.verification.verification_id
        ):
            raise ValueError(
                "verification_id does not match verification.verification_id."
            )
        return self
