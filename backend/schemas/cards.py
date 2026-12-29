"""Strict Pydantic v2 schemas for Safe 6-to-8 Digit BIN / IIN Card Identification."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from backend.schemas.charge_verification import ProductCatalogEntry
from backend.schemas.common import CardType, StrictBaseModel

CardNetwork = Literal[
    "Visa",
    "Mastercard",
    "RuPay",
    "Amex",
    "Diners",
    "Discover",
    "Unknown",
]

BIN_VALIDATION_ERROR_MESSAGE = (
    "Enter only the first 6\u20138 digits (BIN) \u2014 never a full card number"
)


class BinLookupRequest(StrictBaseModel):
    """Request schema for POST /api/cards/identify-bin (validated strictly in router -> HTTP 400)."""

    bin: str = Field(
        description=(
            "First 6 to 8 numeric digits of a card (Bank Identification Number / IIN). "
            "Never enter a full card number."
        )
    )


class BinLookupResponse(StrictBaseModel):
    """Non-identifying BIN / IIN lookup response mapped against local ContractRegistry."""

    bin_prefix: str
    bin_known: bool
    issuer: str | None = None
    card_type: CardType | None = None
    network: CardNetwork = "Unknown"
    card_tier: str | None = None
    product_hint: str | None = None
    country_code: str | None = None
    registry_match: bool = False
    matched_products: list[ProductCatalogEntry] = Field(default_factory=list)
    recommended_product_id: str | None = None
    recommended_document_id: str | None = None
    upload_prompt: str | None = None
    privacy_note: str = (
        "Only the public 6-to-8 digit Bank Identification Number (BIN/IIN) prefix was inspected "
        "offline. No full card numbers, CVVs, or personal identifiers are accepted, logged, or stored."
    )
