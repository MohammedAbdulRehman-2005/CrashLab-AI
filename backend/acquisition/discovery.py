"""Official MITC, Schedule of Charges, KFS, and revision notice link discovery."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from backend.schemas.evidence import DiscoveredLink, DocumentKind
from backend.security.url_guard import is_domain_allowed, normalize_hostname

_KIND_PATTERNS: tuple[tuple[DocumentKind, re.Pattern[str]], ...] = (
    (
        DocumentKind.REVISION_NOTICE,
        re.compile(r"\b(revis(?:ed|ion)|amend(?:ed|ment)|modif(?:ied|ication)|w\.e\.f|change\s+in\s+fee|update[sd]?\s+terms|circular|notice)\b", re.I),
    ),
    (
        DocumentKind.KEY_FACT_STATEMENT,
        re.compile(r"\b(key\s+fact\s+statement|kfs)\b", re.I),
    ),
    (
        DocumentKind.MITC,
        re.compile(r"\b(mitc|most\s+important\s+terms)\b", re.I),
    ),
    (
        DocumentKind.SCHEDULE_OF_CHARGES,
        re.compile(r"\b(schedule\s+of\s+charges|fees?\s*(?:&|and)\s*charges|fee\s+schedule|tariff)\b", re.I),
    ),
    (
        DocumentKind.TERMS_AND_CONDITIONS,
        re.compile(r"\b(terms\s*(?:&|and)\s*conditions|card\s*member\s*agreement|t&c|tnc)\b", re.I),
    ),
)


class _AnchorExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[tuple[str, str]] = []
        self._current_href: str | None = None
        self._current_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            attr_map = {k.lower(): v for k, v in attrs if v is not None}
            href = attr_map.get("href")
            if href:
                self._current_href = href.strip()
                self._current_text = []

    def handle_data(self, data: str) -> None:
        if self._current_href is not None:
            self._current_text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._current_href is not None:
            text = " ".join("".join(self._current_text).split())
            self.anchors.append((self._current_href, text))
            self._current_href = None
            self._current_text = []


def classify_document_link(url: str, link_text: str) -> DocumentKind | None:
    combined = f"{link_text} {url}"
    for kind, pattern in _KIND_PATTERNS:
        if pattern.search(combined):
            return kind
    if urlsplit(url).path.lower().endswith(".pdf"):
        return DocumentKind.OTHER_CONTRACTUAL
    return None


def discover_official_document_links(
    html: str,
    source_page_url: str,
    allowed_domains: tuple[str, ...],
) -> list[DiscoveredLink]:
    """Parse HTML links and return classified MITC/KFS/SOC/revision PDF or portal links."""
    parser = _AnchorExtractor()
    parser.feed(html)

    seen: set[str] = set()
    discovered: list[DiscoveredLink] = []
    for raw_href, text in parser.anchors:
        if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        abs_url = urljoin(source_page_url, raw_href)
        parsed = urlsplit(abs_url)
        if parsed.scheme.lower() != "https" or not parsed.hostname:
            continue
        kind = classify_document_link(abs_url, text)
        if kind is None:
            continue
        if abs_url in seen:
            continue
        seen.add(abs_url)
        try:
            host = normalize_hostname(parsed.hostname)
            allowed = is_domain_allowed(host, allowed_domains)
        except ValueError:
            allowed = False
        discovered.append(
            DiscoveredLink(
                url=abs_url,
                link_text=text[:200],
                classified_kind=kind,
                source_page_url=source_page_url,
                allowed_domain=allowed,
            )
        )

    # Prioritize PDF links on allowed domains with specific contract classifications
    def _rank(item: DiscoveredLink) -> tuple[int, int, int]:
        is_pdf = 0 if urlsplit(item.url).path.lower().endswith(".pdf") else 1
        is_allowed = 0 if item.allowed_domain else 1
        kind_order = {
            DocumentKind.MITC: 0,
            DocumentKind.KEY_FACT_STATEMENT: 1,
            DocumentKind.SCHEDULE_OF_CHARGES: 2,
            DocumentKind.REVISION_NOTICE: 3,
            DocumentKind.TERMS_AND_CONDITIONS: 4,
            DocumentKind.OTHER_CONTRACTUAL: 5,
            DocumentKind.PRODUCT_PAGE: 6,
        }.get(item.classified_kind, 7)
        return (is_allowed, is_pdf, kind_order)

    discovered.sort(key=_rank)
    return discovered[:100]
