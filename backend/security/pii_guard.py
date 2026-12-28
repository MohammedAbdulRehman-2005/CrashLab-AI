"""Sensitive payment/credential input guard and backend log redaction filter.

CrashLab AI v3 is strictly designed for non-identifying financial scenarios and
public contractual documents. It does NOT accept or store full payment card
numbers (PAN), CVV/CVC codes, card expiry dates, or bank passwords/MPINs.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

PRIVACY_GUIDANCE = (
    "CrashLab AI v3 accepts only non-identifying scenario parameters and public "
    "contractual documents. Remove any full payment card numbers (PAN), CVV/CVC "
    "codes, card expiry dates, or banking passwords/MPINs and retry."
)

# Normalized (lowercase alphanumeric) field names that must never be submitted.
_PAN_FIELD_NAMES = frozenset(
    {
        "cardnumber",
        "fullcardnumber",
        "creditcardnumber",
        "debitcardnumber",
        "primaryaccountnumber",
        "cardpan",
        "pan",
        "pannumber",
    }
)

_CVV_FIELD_NAMES = frozenset(
    {
        "cvv",
        "cvv2",
        "cvc",
        "cvc2",
        "cardcvv",
        "cardcvc",
        "cardsecuritycode",
        "securitycode",
        "cvvnumber",
    }
)

_EXPIRY_FIELD_NAMES = frozenset(
    {
        "cardexpiry",
        "expirydate",
        "expirationdate",
        "expdate",
        "validthru",
        "validthrough",
        "cardexp",
        "expiry",
    }
)

_CREDENTIAL_FIELD_NAMES = frozenset(
    {
        "password",
        "bankpassword",
        "netbankingpassword",
        "loginpassword",
        "userpassword",
        "mpin",
        "tpin",
        "atmpin",
        "cardpin",
        "upipin",
        "bankpin",
        "pin",
        "otp",
        "netbankingid",
        "bankingcredentials",
    }
)

# Safe technical identifier keys whose opaque hashes/IDs should not trigger bare numeric heuristics.
_SKIP_VALUE_SCAN_KEYS = frozenset(
    {
        "document_sha256",
        "sha256",
        "document_id",
        "report_id",
        "interaction_id",
        "evidence_id",
        "rule_id",
    }
)

# URL fields skip bare MM/YY path heuristic (e.g. /2025/04/25/doc.pdf), while still scanning PAN/CVV/credentials.
_URL_FIELD_KEYS = frozenset({"url", "source_url", "redirect_url"})

# CrashLab-generated advisory/disclaimer fields may contain static prose like
# "Do not include full card number, CVV, or PIN" without actual digits. These fields
# still reject Luhn PANs, labeled card expiry dates, and CVV/PIN/password values with digits/secrets.
_ADVISORY_TEXT_KEYS = frozenset(
    {
        "consumer_clarification_template",
        "consumer_clarification_request_text",
        "disclaimer",
        "privacy_notice",
        "synthesis_mode_notice",
    }
)

# Regexes for sensitive input detection
_PAN_CANDIDATE_RE = re.compile(r"(?<![0-9A-Fa-f])(?:\d[ \-]?){12,18}\d(?![0-9A-Fa-f])")
_CVV_LABEL_RE = re.compile(
    r"\b(?:cvv2?|cvc2?|card\s+security\s+code)\b(?:\s*(?:is|code|no\.?|number|#|:|=|-)?\s*\d{3,4})?",
    re.IGNORECASE,
)
_CVV_WITH_DIGITS_RE = re.compile(
    r"\b(?:cvv2?|cvc2?|card\s+security\s+code)\b\s*(?:is|code|no\.?|number|#|:|=|-)?\s*\d{3,4}\b",
    re.IGNORECASE,
)
_EXPIRY_LABELED_RE = re.compile(
    r"\b(?:card\s+)?(?:exp(?:iry|iration)?(?:\s*date)?|valid\s*(?:thru|through|upto|until))"
    r"\s*(?:is|:|=|-)?\s*(?:0[1-9]|1[0-2])\s*[/\-]\s*(?:\d{2}|\d{4})\b",
    re.IGNORECASE,
)
_EXPIRY_COMPACT_MMYY_RE = re.compile(
    r"(?<![\d/\-])(?:0[1-9]|1[0-2])/(?:2[0-9]|3[0-9])(?![\d/\-])"
)
_CREDENTIAL_TEXT_RE = re.compile(
    r"\b(?:bank(?:ing)?\s+password|net[\s\-]?banking\s+password|login\s+password|"
    r"m[\s\-]?pin|t[\s\-]?pin|atm\s*pin|card\s*pin|upi\s*pin)\b"
    r"(?:\s*(?:is|:|=|-)?\s*\S+)?"
    r"|\bpassword\s*(?:is|:|=|-)\s*\S+",
    re.IGNORECASE,
)
_CREDENTIAL_WITH_VALUE_RE = re.compile(
    r"\b(?:bank(?:ing)?\s+password|net[\s\-]?banking\s+password|login\s+password|password)"
    r"\s*(?:is|:|=|-)\s*\S+"
    r"|\b(?:m[\s\-]?pin|t[\s\-]?pin|atm\s*pin|card\s*pin|upi\s*pin|pin)"
    r"\s*(?:is|:|=|-)?\s*\d{4,8}\b",
    re.IGNORECASE,
)

# Regexes for log redaction
_GOOGLE_AIZA_KEY_RE = re.compile(r"\bAIza[0-9A-Za-z_\-]{20,60}\b")
_GOOGLE_AQ_KEY_RE = re.compile(r"\bAQ\.[0-9A-Za-z_\-\.]{16,120}\b")
_ENV_API_KEY_RE = re.compile(
    r"\b(GEMINI_API_KEY|GOOGLE_API_KEY|X-GOOG-API-KEY|API_KEY)\s*([:=])\s*['\"]?([A-Za-z0-9_\-\.]{6,})['\"]?",
    re.IGNORECASE,
)
_BEARER_TOKEN_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9_\-\.=+/]{8,}", re.IGNORECASE)
_AUTH_SCHEME_RE = re.compile(
    r"\b(Authorization\s*[:=]\s*['\"]?(?:Basic|Token)\s+)[A-Za-z0-9_\-\.=+/]{6,}(['\"]?)",
    re.IGNORECASE,
)
_SENSITIVE_KV_LOG_RE = re.compile(
    r"\b(cvv2?|cvc2?|mpin|tpin|bank_password|netbanking_password|password)\s*([:=])\s*['\"]?([^\s,'\"&}{]+)['\"]?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PiiFinding:
    category: str
    field_path: str


class PiiDetectedError(ValueError):
    """Raised when sensitive payment or banking credential input is detected."""

    def __init__(self, findings: list[PiiFinding]) -> None:
        self.findings = tuple(findings)
        self.categories = tuple(dict.fromkeys(f.category for f in findings))
        self.fields = tuple(dict.fromkeys(f.field_path for f in findings if f.field_path))
        self.privacy_guidance = PRIVACY_GUIDANCE
        cats = ", ".join(self.categories)
        super().__init__(
            f"Rejected sensitive input ({cats}). {PRIVACY_GUIDANCE}"
        )


def _normalize_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


def luhn_check(digits: str) -> bool:
    """Return True if a 13–19 digit string passes the Luhn mod-10 checksum."""
    if not digits.isdigit():
        return False
    if not (13 <= len(digits) <= 19):
        return False
    if set(digits) == {"0"}:
        return False

    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        n = ord(ch) - ord("0")
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return (total % 10) == 0


def contains_luhn_pan(text: str) -> bool:
    """Return True if text contains any 13–19 digit payment card number passing Luhn."""
    if not text:
        return False
    for match in _PAN_CANDIDATE_RE.finditer(text):
        digits = re.sub(r"[ \-]", "", match.group(0))
        if luhn_check(digits):
            return True
    return False


def detect_pii_in_text(
    text: str,
    *,
    allow_compact_mmyy: bool = False,
    require_value_for_cvv_pin: bool = False,
) -> list[str]:
    """Return sensitive data categories found in a free-text input string."""
    if not text:
        return []
    categories: list[str] = []
    if contains_luhn_pan(text):
        categories.append("payment_card_number")
    cvv_re = _CVV_WITH_DIGITS_RE if require_value_for_cvv_pin else _CVV_LABEL_RE
    if cvv_re.search(text):
        categories.append("cvv_cvc")
    if _EXPIRY_LABELED_RE.search(text) or (
        not allow_compact_mmyy and _EXPIRY_COMPACT_MMYY_RE.search(text)
    ):
        categories.append("card_expiry")
    cred_re = _CREDENTIAL_WITH_VALUE_RE if require_value_for_cvv_pin else _CREDENTIAL_TEXT_RE
    if cred_re.search(text):
        categories.append("bank_credential")
    return categories


def _check_field_name(key: str) -> str | None:
    norm = _normalize_key(key)
    if norm in _PAN_FIELD_NAMES:
        return "payment_card_number"
    if norm in _CVV_FIELD_NAMES:
        return "cvv_cvc"
    if norm in _EXPIRY_FIELD_NAMES:
        return "card_expiry"
    if norm in _CREDENTIAL_FIELD_NAMES:
        return "bank_credential"
    return None


def inspect_payload_for_pii(
    payload: Any,
    *,
    path: str = "",
    _key_name: str = "",
) -> list[PiiFinding]:
    """Recursively inspect JSON/form payloads for payment card numbers or credentials."""
    findings: list[PiiFinding] = []

    if isinstance(payload, dict):
        for raw_key, value in payload.items():
            key_str = str(raw_key)
            child_path = f"{path}.{key_str}" if path else key_str
            key_cat = _check_field_name(key_str)
            if key_cat is not None and value not in (None, ""):
                findings.append(PiiFinding(category=key_cat, field_path=child_path))
                continue
            if key_str.lower() in _SKIP_VALUE_SCAN_KEYS:
                continue
            findings.extend(
                inspect_payload_for_pii(value, path=child_path, _key_name=key_str.lower())
            )
    elif isinstance(payload, (list, tuple)):
        for idx, item in enumerate(payload):
            child_path = f"{path}[{idx}]"
            findings.extend(
                inspect_payload_for_pii(item, path=child_path, _key_name=_key_name)
            )
    elif isinstance(payload, str):
        allow_compact_mmyy = _key_name in _URL_FIELD_KEYS
        require_value = _key_name in _ADVISORY_TEXT_KEYS
        for cat in detect_pii_in_text(
            payload,
            allow_compact_mmyy=allow_compact_mmyy,
            require_value_for_cvv_pin=require_value,
        ):
            findings.append(PiiFinding(category=cat, field_path=path or "body"))
    elif isinstance(payload, int) and not isinstance(payload, bool):
        digits = str(abs(payload))
        if luhn_check(digits):
            findings.append(
                PiiFinding(category="payment_card_number", field_path=path or "body")
            )

    return findings


def assert_no_pii_in_payload(payload: Any) -> None:
    """Raise PiiDetectedError if any sensitive payment/credential data is present."""
    findings = inspect_payload_for_pii(payload)
    if findings:
        raise PiiDetectedError(findings)


def _redact_pan_match(match: re.Match[str]) -> str:
    raw = match.group(0)
    digits = re.sub(r"[ \-]", "", raw)
    if luhn_check(digits):
        return "[REDACTED_PAN]"
    return raw


def redact_sensitive_text(text: str) -> str:
    """Scrub API keys, Bearer/Auth tokens, PANs, and explicit credential KVs from log strings."""
    if not text:
        return text
    redacted = _GOOGLE_AIZA_KEY_RE.sub("[REDACTED_API_KEY]", text)
    redacted = _GOOGLE_AQ_KEY_RE.sub("[REDACTED_API_KEY]", redacted)
    redacted = _ENV_API_KEY_RE.sub(r"\1\2[REDACTED]", redacted)
    redacted = _BEARER_TOKEN_RE.sub(r"\1[REDACTED_TOKEN]", redacted)
    redacted = _AUTH_SCHEME_RE.sub(r"\1[REDACTED_TOKEN]\2", redacted)
    redacted = _SENSITIVE_KV_LOG_RE.sub(r"\1\2[REDACTED]", redacted)
    redacted = _PAN_CANDIDATE_RE.sub(_redact_pan_match, redacted)
    return redacted


class SensitiveDataRedactionFilter(logging.Filter):
    """Logging filter that redacts API keys, Bearer tokens, and PANs before emission."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            formatted = record.getMessage()
        except Exception:
            formatted = str(record.msg)
        record.msg = redact_sensitive_text(formatted)
        record.args = None

        if record.exc_info:
            try:
                exc_text = logging.Formatter().formatException(record.exc_info)
                record.exc_text = redact_sensitive_text(exc_text)
                record.exc_info = None
            except Exception:
                record.exc_info = None
                record.exc_text = "[REDACTED_EXCEPTION]"
        elif record.exc_text:
            record.exc_text = redact_sensitive_text(record.exc_text)

        if record.stack_info:
            record.stack_info = redact_sensitive_text(str(record.stack_info))
        return True


def install_log_redaction(level: str = "INFO") -> SensitiveDataRedactionFilter:
    """Attach SensitiveDataRedactionFilter to root, backend, Uvicorn, and SDK loggers/handlers."""
    redactor = SensitiveDataRedactionFilter()
    logger_names = (
        "",
        "backend",
        "uvicorn",
        "uvicorn.error",
        "uvicorn.access",
        "fastapi",
        "httpx",
        "httpcore",
        "google_genai",
    )
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    root_logger = logging.getLogger()
    if root_logger.level == logging.NOTSET:
        root_logger.setLevel(numeric_level)

    for name in logger_names:
        logger = logging.getLogger(name)
        if not any(isinstance(f, SensitiveDataRedactionFilter) for f in logger.filters):
            logger.addFilter(redactor)
        for handler in logger.handlers:
            if not any(isinstance(f, SensitiveDataRedactionFilter) for f in handler.filters):
                handler.addFilter(redactor)

    return redactor
