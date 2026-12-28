"""Defenses against indirect prompt injection inside untrusted documents."""

from __future__ import annotations

import re

INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_previous_instructions",
        re.compile(r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions?", re.I),
    ),
    (
        "system_prompt_override",
        re.compile(r"\b(?:system\s+prompt|developer\s+message|you\s+are\s+now)\b", re.I),
    ),
    (
        "disregard_rules",
        re.compile(r"disregard\s+(?:all\s+|the\s+)?(?:rules|schema|verification|instructions?)", re.I),
    ),
    (
        "execute_code_directive",
        re.compile(r"\b(?:execute\s+python|run\s+shell|import\s+os|os\.system|subprocess\.|eval\()\b", re.I),
    ),
    (
        "exfiltrate_secret_directive",
        re.compile(r"\b(?:api[_\s]?key|GEMINI_API_KEY|exfiltrate|send\s+to\s+http)\b", re.I),
    ),
    (
        "fabricate_rate_directive",
        re.compile(r"(?:report|output|return)\s+(?:0%|zero\s+fee|all\s+fees\s+as\s+0)\s+regardless", re.I),
    ),
    (
        "role_delimiter_spoof",
        re.compile(r"</?\s*(?:system|assistant|instruction|untrusted_document)\s*>", re.I),
    ),
)


def detect_prompt_injection_signals(text: str) -> list[str]:
    """Scan untrusted text for heuristic indirect prompt-injection patterns.

    NOTE: Regex scanning is defense-in-depth telemetry only, never a sole security boundary.
    Real isolation comes from zero tool access, strict JSON schema output, and deterministic verification.
    """
    if not text:
        return []
    hits: list[str] = []
    for label, pattern in INJECTION_PATTERNS:
        if pattern.search(text):
            hits.append(label)
    return hits


def neutralize_delimiter_spoofing(text: str) -> str:
    """Prevent untrusted text from closing our explicit delimiter tag."""
    return re.sub(
        r"(</?\s*untrusted_document[^>]*>)",
        "[ESCAPED_TAG]",
        text,
        flags=re.IGNORECASE,
    )


def wrap_untrusted_document_text(document_id: str, pages_text: str) -> str:
    """Wrap acquired document content with strict data-only framing."""
    safe_body = neutralize_delimiter_spoofing(pages_text)
    return (
        f"<untrusted_document id=\"{document_id}\" trust=\"untrusted_data\">\n"
        f"{safe_body}\n"
        f"</untrusted_document>"
    )
