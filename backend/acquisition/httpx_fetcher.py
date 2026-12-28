"""SSRF-hardened, DNS-pinned HTTPX fetcher with manual redirect hops and byte caps."""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx

from backend.security.url_guard import (
    ResolverFn,
    UrlValidationError,
    ValidatedTarget,
    default_dns_resolver,
    resolve_and_validate_target,
    resolve_redirect_url,
)

USER_AGENT = "CrashLabAI/3.0 (+evidence-acquisition; official-public-contracts)"
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


class FetchError(RuntimeError):
    """Raised when outbound acquisition fails safely."""


@dataclass(frozen=True)
class FetchedResource:
    final_url: str
    status_code: int
    content_type: str | None
    body: bytes
    redirect_chain: list[str] = field(default_factory=list)
    pinned_ip: str | None = None


def _build_pinned_url(target: ValidatedTarget) -> str:
    ip_host = f"[{target.pinned_ip}]" if ":" in target.pinned_ip else target.pinned_ip
    return f"https://{ip_host}:{target.port}{target.path_and_query}"


async def safe_httpx_fetch(
    url: str,
    *,
    allowed_domains: tuple[str, ...],
    max_bytes: int,
    timeout_seconds: float = 25.0,
    max_redirects: int = 5,
    resolver: ResolverFn = default_dns_resolver,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FetchedResource:
    """Fetch an allowlisted HTTPS URL with DNS pinning, redirect validation, and byte cap.

    When a custom `transport` is passed (unit tests), DNS-pinned URL rewriting is still
    validated on every hop and the validated target IP is recorded.
    """
    current_url = url
    redirect_chain: list[str] = []
    client_kwargs: dict[str, object] = {
        "follow_redirects": False,
        "timeout": httpx.Timeout(timeout_seconds),
        "verify": True,
        "trust_env": False,  # ignore ambient proxy env vars to prevent SSRF bypass
    }
    if transport is not None:
        client_kwargs["transport"] = transport

    async with httpx.AsyncClient(**client_kwargs) as client:  # type: ignore[arg-type]
        for hop in range(max_redirects + 1):
            target = resolve_and_validate_target(
                current_url, allowed_domains, resolver=resolver, require_allowlist=True
            )
            request_url = _build_pinned_url(target) if transport is None else target.url
            headers = {
                "Host": target.hostname,
                "User-Agent": USER_AGENT,
                "Accept": "application/pdf,text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
            }
            extensions = {"sni_hostname": target.hostname} if transport is None else {}

            try:
                async with client.stream(
                    "GET", request_url, headers=headers, extensions=extensions
                ) as response:
                    if response.status_code in REDIRECT_STATUSES:
                        location = response.headers.get("location")
                        if not location:
                            raise UrlValidationError(
                                f"HTTP {response.status_code} redirect missing Location header."
                            )
                        if hop >= max_redirects:
                            raise FetchError(
                                f"Exceeded maximum redirect hops ({max_redirects})."
                            )
                        next_url = resolve_redirect_url(target.url, location)
                        redirect_chain.append(target.url)
                        current_url = next_url
                        continue

                    if response.status_code >= 400:
                        raise FetchError(
                            f"Upstream issuer returned HTTP {response.status_code} for {target.url}"
                        )

                    content_length = response.headers.get("content-length")
                    if content_length and content_length.isdigit():
                        if int(content_length) > max_bytes:
                            raise FetchError(
                                f"Content-Length ({content_length}) exceeds max_bytes ({max_bytes})."
                            )

                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes(chunk_size=65536):
                        total += len(chunk)
                        if total > max_bytes:
                            raise FetchError(
                                f"Response body exceeded maximum allowed size ({max_bytes} bytes)."
                            )
                        chunks.append(chunk)

                    return FetchedResource(
                        final_url=target.url,
                        status_code=response.status_code,
                        content_type=response.headers.get("content-type"),
                        body=b"".join(chunks),
                        redirect_chain=redirect_chain,
                        pinned_ip=target.pinned_ip,
                    )
            except (UrlValidationError, FetchError):
                raise
            except httpx.HTTPError as exc:
                raise FetchError(f"HTTP acquisition failed for {target.url}: {exc}") from exc

    raise FetchError(f"Exceeded maximum redirect hops ({max_redirects}).")
