"""SSRF, issuer-domain allowlist, redirect, and DNS-rebinding defenses."""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urljoin, urlsplit

BLOCKED_NETWORKS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),  # CGNAT / shared address space
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),  # link-local & cloud metadata
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
    ipaddress.ip_network("fd00:ec2::254/128"),  # AWS IPv6 metadata
)

BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
    }
)


class UrlValidationError(ValueError):
    """Raised when a URL fails security validation."""


@dataclass(frozen=True)
class ValidatedTarget:
    url: str
    hostname: str
    port: int
    pinned_ip: str
    all_ips: tuple[str, ...]
    path_and_query: str


ResolverFn = Callable[[str, int], list[str]]


def default_dns_resolver(hostname: str, port: int) -> list[str]:
    """Resolve hostname to all IPv4/IPv6 literal strings."""
    infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        addr = info[4][0]
        if isinstance(addr, str) and addr not in ips:
            ips.append(addr)
    return ips


def is_public_global_ip(raw_ip: str) -> bool:
    """Return True strictly for public globally routable unicast IPs."""
    # Strip optional IPv6 brackets (e.g. Playwright server_addr '[2603:1061::1]')
    # and IPv6 zone ID if present (e.g. 'fe80::1%eth0').
    cleaned = raw_ip.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1].strip()
    cleaned = cleaned.split("%", 1)[0].strip()
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        return False

    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_public_global_ip(str(ip.ipv4_mapped))
        if ip.sixtofour is not None or ip.teredo is not None:
            return False

    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        return False

    for net in BLOCKED_NETWORKS:
        if ip.version == net.version and ip in net:
            return False

    return True


def normalize_hostname(raw_host: str) -> str:
    host = raw_host.strip().rstrip(".").lower()
    if not host:
        raise UrlValidationError("URL hostname is empty.")
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise UrlValidationError(f"Invalid IDNA hostname: {raw_host!r}") from exc
    if any(ch.isspace() or ord(ch) < 32 for ch in ascii_host):
        raise UrlValidationError("Hostname contains invalid control or whitespace characters.")
    return ascii_host


def is_domain_allowed(hostname: str, allowed_domains: tuple[str, ...]) -> bool:
    """Exact domain or label-boundary subdomain check."""
    host = normalize_hostname(hostname)
    if host in BLOCKED_HOSTNAMES:
        return False
    # Reject raw IP literals (including decimal/hex integer IP tricks)
    try:
        ipaddress.ip_address(host.strip("[]"))
        return False
    except ValueError:
        pass
    for raw_allowed in allowed_domains:
        allowed = raw_allowed.strip().rstrip(".").lower()
        if not allowed or "*" in allowed:
            continue
        if host == allowed or host.endswith("." + allowed):
            return True
    return False


def validate_url_syntax_and_domain(
    url: str,
    allowed_domains: tuple[str, ...],
    *,
    require_allowlist: bool = True,
) -> tuple[str, str, int, str]:
    """Validate URL scheme, credentials, port, control chars, and domain allowlist."""
    if not url or not isinstance(url, str):
        raise UrlValidationError("URL must be a non-empty string.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise UrlValidationError("URL contains control characters.")
    stripped = url.strip()
    if len(stripped) > 2048:
        raise UrlValidationError("URL exceeds maximum length of 2048 characters.")

    parts = urlsplit(stripped)
    if parts.scheme.lower() != "https":
        raise UrlValidationError(f"Only https:// URLs are permitted; got scheme={parts.scheme!r}.")
    if parts.username or parts.password:
        raise UrlValidationError("Embedded URL credentials (user:pass@host) are forbidden.")
    if not parts.hostname:
        raise UrlValidationError("URL is missing a hostname.")

    try:
        port = parts.port
    except ValueError as exc:
        raise UrlValidationError(f"Invalid URL port: {exc}") from exc
    if port is None:
        port = 443
    elif port != 443:
        raise UrlValidationError(f"Only port 443 is permitted for outbound acquisition; got {port}.")

    hostname = normalize_hostname(parts.hostname)
    if hostname in BLOCKED_HOSTNAMES:
        raise UrlValidationError(f"Blocked internal/metadata hostname: {hostname}")

    # Reject raw IPv4/IPv6 literals outright
    try:
        ipaddress.ip_address(hostname.strip("[]"))
        raise UrlValidationError("Direct IP-literal URLs are forbidden.")
    except ValueError as exc:
        if "Direct IP-literal" in str(exc):
            raise

    # Reject obfuscated numeric-only single-label hostnames (e.g. 2130706433, 0x7f000001)
    if "." not in hostname:
        raise UrlValidationError(f"Single-label hostname forbidden: {hostname}")

    if require_allowlist and not is_domain_allowed(hostname, allowed_domains):
        raise UrlValidationError(
            f"Domain {hostname!r} is not on the curated issuer allowlist."
        )

    path = parts.path or "/"
    path_and_query = f"{path}?{parts.query}" if parts.query else path
    canonical_url = f"https://{hostname}{path_and_query}"
    return canonical_url, hostname, port, path_and_query


def resolve_and_validate_target(
    url: str,
    allowed_domains: tuple[str, ...],
    *,
    resolver: ResolverFn = default_dns_resolver,
    require_allowlist: bool = True,
) -> ValidatedTarget:
    """Validate URL AND resolve DNS, asserting every IP is globally routable."""
    canonical_url, hostname, port, path_and_query = validate_url_syntax_and_domain(
        url, allowed_domains, require_allowlist=require_allowlist
    )
    try:
        resolved_ips = resolver(hostname, port)
    except OSError as exc:
        raise UrlValidationError(f"DNS resolution failed for {hostname!r}: {exc}") from exc

    if not resolved_ips:
        raise UrlValidationError(f"DNS resolution returned no addresses for {hostname!r}.")

    for ip_str in resolved_ips:
        if not is_public_global_ip(ip_str):
            raise UrlValidationError(
                f"Blocked non-public or reserved IP {ip_str!r} resolved for {hostname!r}."
            )

    # Prefer IPv4 first for maximum compatibility with TLS/HTTPX pinning when available
    ipv4 = [ip for ip in resolved_ips if ":" not in ip]
    pinned_ip = ipv4[0] if ipv4 else resolved_ips[0]

    return ValidatedTarget(
        url=canonical_url,
        hostname=hostname,
        port=port,
        pinned_ip=pinned_ip,
        all_ips=tuple(resolved_ips),
        path_and_query=path_and_query,
    )


def resolve_redirect_url(current_url: str, location: str) -> str:
    """Resolve relative or absolute redirect Location against current_url."""
    if not location or not location.strip():
        raise UrlValidationError("Redirect response is missing Location header.")
    return urljoin(current_url, location.strip())
