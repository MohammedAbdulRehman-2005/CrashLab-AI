"""Security tests for SSRF, domain allowlist, redirects, and DNS rebinding defenses."""

from __future__ import annotations

import httpx
import pytest

from backend.acquisition.httpx_fetcher import FetchError, safe_httpx_fetch
from backend.config import DEFAULT_ALLOWED_ISSUER_DOMAINS
from backend.security.url_guard import (
    UrlValidationError,
    is_public_global_ip,
    resolve_and_validate_target,
    validate_url_syntax_and_domain,
)


@pytest.mark.parametrize(
    "bad_ip",
    [
        "127.0.0.1",
        "127.255.255.254",
        "10.0.0.1",
        "172.16.0.5",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "198.18.0.1",
        "::1",
        "::",
        "fc00::1",
        "fe80::1",
        "fd00:ec2::254",
        "[::1]",
        "[fe80::1%eth0]",
        "[fd00:ec2::254]",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "224.0.0.1",
    ],
)
def test_blocks_non_public_ips(bad_ip: str) -> None:
    assert is_public_global_ip(bad_ip) is False


@pytest.mark.parametrize(
    "good_ip",
    ["8.8.8.8", "1.1.1.1", "20.198.162.1", "2606:4700:4700::1111", "[2603:1061:14:150::1]"],
)
def test_allows_public_global_ips(good_ip: str) -> None:
    assert is_public_global_ip(good_ip) is True


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://www.hdfcbank.com/mitc.pdf",
        "file:///etc/passwd",
        "ftp://www.hdfcbank.com/mitc.pdf",
        "javascript:alert(1)",
        "https://user:pass@www.hdfcbank.com/mitc.pdf",
        "https://www.hdfcbank.com:8443/mitc.pdf",
        "https://evil.example/hdfcbank.com/mitc.pdf",
        "https://hdfcbank.com.evil.example/mitc.pdf",
        "https://fake-hdfcbank.com/mitc.pdf",
        "https://169.254.169.254/latest/meta-data/",
        "https://127.0.0.1/admin",
        "https://[::1]/admin",
        "https://2130706433/admin",
        "https://metadata.google.internal/computeMetadata/v1/",
        "https://localhost/mitc.pdf",
        "https://www.hdfcbank.com/mitc.pdf\r\nInjected: 1",
    ],
)
def test_rejects_malicious_urls(bad_url: str) -> None:
    with pytest.raises(UrlValidationError):
        validate_url_syntax_and_domain(bad_url, DEFAULT_ALLOWED_ISSUER_DOMAINS)


@pytest.mark.parametrize(
    "good_url",
    [
        "https://www.hdfcbank.com/content/mitc.pdf",
        "https://www.hdfc.bank.in/personal/mitc.pdf",
        "https://www.sbicard.com/en/most-important-terms-and-conditions.page",
        "https://www.icicibank.com/managed-assets/docs/personal/cards/mitc_cc.pdf",
        "https://www.axis.bank.in/mitc.pdf",
        "https://www.axisbank.com/mitnc",
        "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/92MDCREDITDEBITCARDC423AFFB5E7945149C95CDD2F71E9158.PDF",
    ],
)
def test_allows_curated_issuer_domains(good_url: str) -> None:
    canonical, host, port, _ = validate_url_syntax_and_domain(
        good_url, DEFAULT_ALLOWED_ISSUER_DOMAINS
    )
    assert canonical.startswith("https://")
    assert port == 443
    assert "." in host


def test_dns_rebinding_mixed_private_and_public_blocked() -> None:
    def mixed_resolver(host: str, port: int) -> list[str]:
        return ["8.8.8.8", "10.0.0.5"]

    with pytest.raises(UrlValidationError, match="non-public"):
        resolve_and_validate_target(
            "https://www.hdfcbank.com/mitc.pdf",
            DEFAULT_ALLOWED_ISSUER_DOMAINS,
            resolver=mixed_resolver,
        )


def test_dns_pinning_returns_validated_ip() -> None:
    calls = 0

    def public_resolver(host: str, port: int) -> list[str]:
        nonlocal calls
        calls += 1
        return ["93.184.216.34"]

    target = resolve_and_validate_target(
        "https://www.hdfcbank.com/mitc.pdf",
        DEFAULT_ALLOWED_ISSUER_DOMAINS,
        resolver=public_resolver,
    )
    assert target.pinned_ip == "93.184.216.34"
    assert calls == 1


@pytest.mark.asyncio
async def test_redirect_to_disallowed_or_metadata_blocked() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://169.254.169.254/latest/meta-data/"})

    with pytest.raises(UrlValidationError):
        await safe_httpx_fetch(
            "https://www.hdfcbank.com/start.pdf",
            allowed_domains=DEFAULT_ALLOWED_ISSUER_DOMAINS,
            max_bytes=1024 * 1024,
            resolver=lambda h, p: ["93.184.216.34"],
            transport=httpx.MockTransport(handler),
        )


@pytest.mark.asyncio
async def test_redirect_hop_limit_enforced() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://www.hdfcbank.com/loop.pdf"})

    with pytest.raises(FetchError, match="maximum redirect hops"):
        await safe_httpx_fetch(
            "https://www.hdfcbank.com/loop.pdf",
            allowed_domains=DEFAULT_ALLOWED_ISSUER_DOMAINS,
            max_bytes=1024 * 1024,
            max_redirects=2,
            resolver=lambda h, p: ["93.184.216.34"],
            transport=httpx.MockTransport(handler),
        )


@pytest.mark.asyncio
async def test_response_byte_cap_enforced() -> None:
    def cl_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"%PDF-1.7" + b"A" * 4096)

    with pytest.raises(FetchError, match="Content-Length"):
        await safe_httpx_fetch(
            "https://www.hdfcbank.com/big.pdf",
            allowed_domains=DEFAULT_ALLOWED_ISSUER_DOMAINS,
            max_bytes=1024,
            resolver=lambda h, p: ["93.184.216.34"],
            transport=httpx.MockTransport(cl_handler),
        )

    class _NoLengthStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"%PDF-1.7" + b"B" * 2048

        async def aclose(self) -> None:
            pass

    def stream_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_NoLengthStream(), headers={})

    with pytest.raises(FetchError, match="maximum allowed size"):
        await safe_httpx_fetch(
            "https://www.hdfcbank.com/big-stream.pdf",
            allowed_domains=DEFAULT_ALLOWED_ISSUER_DOMAINS,
            max_bytes=1024,
            resolver=lambda h, p: ["93.184.216.34"],
            transport=httpx.MockTransport(stream_handler),
        )
