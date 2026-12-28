"""SSRF-guarded headless Chromium fetcher via Playwright for JS-rendered issuer pages."""

from __future__ import annotations

from dataclasses import dataclass

from backend.security.url_guard import (
    UrlValidationError,
    is_public_global_ip,
    resolve_and_validate_target,
)


class PlaywrightAcquisitionError(RuntimeError):
    """Raised when Playwright browser acquisition is unavailable or fails safely."""


@dataclass(frozen=True)
class RenderedPageResult:
    final_url: str
    html: str
    status_code: int | None
    server_ip: str | None


BLOCKED_RESOURCE_TYPES = frozenset({"media", "websocket", "eventsource"})


async def safe_playwright_render_html(
    url: str,
    *,
    allowed_domains: tuple[str, ...],
    timeout_ms: int = 30_000,
    max_html_bytes: int = 5 * 1024 * 1024,
) -> RenderedPageResult:
    """Render an allowlisted issuer HTML page with request interception and IP validation.

    NOTE: Chromium resolves its own DNS internally during navigation. We mitigate SSRF by:
      1. Validating the initial URL and DNS before launching navigation.
      2. Intercepting ALL requests/subresources/redirects via `context.route` and aborting
         anything outside the curated allowlist or resolving to non-global IPs.
      3. Blocking service workers, media, websockets, and downloads.
      4. Checking `response.server_addr()` post-navigation against `is_public_global_ip`.
    Direct PDF downloads always go through DNS-pinned HTTPX instead of Playwright.
    """
    initial = resolve_and_validate_target(url, allowed_domains, require_allowlist=True)

    try:
        from playwright.async_api import async_playwright
    except Exception as exc:
        raise PlaywrightAcquisitionError(f"Playwright package unavailable: {exc}") from exc

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-gpu",
                    "--disable-extensions",
                    "--disable-background-networking",
                ],
            )
            try:
                context = await browser.new_context(
                    accept_downloads=False,
                    service_workers="block",
                    java_script_enabled=True,
                    user_agent="CrashLabAI/3.0 (+evidence-acquisition; headless)",
                )
                page = await context.new_page()
                page.set_default_timeout(timeout_ms)

                async def _route_guard(route) -> None:  # type: ignore[no-untyped-def]
                    req = route.request
                    if req.resource_type in BLOCKED_RESOURCE_TYPES:
                        await route.abort("blockedbyclient")
                        return
                    try:
                        resolve_and_validate_target(
                            req.url,
                            allowed_domains,
                            require_allowlist=True,
                        )
                    except UrlValidationError:
                        await route.abort("blockedbyclient")
                        return
                    await route.continue_()

                await context.route("**/*", _route_guard)

                response = await page.goto(
                    initial.url, wait_until="domcontentloaded", timeout=timeout_ms
                )
                # Brief wait for client-side link lists to hydrate without hanging indefinitely
                try:
                    await page.wait_for_load_state("networkidle", timeout=min(8000, timeout_ms))
                except Exception:
                    pass

                final_url = page.url
                # Re-verify final URL after JS/meta redirects
                resolve_and_validate_target(final_url, allowed_domains, require_allowlist=True)

                server_ip: str | None = None
                status_code: int | None = None
                if response is not None:
                    status_code = response.status
                    try:
                        addr = await response.server_addr()
                        if addr and isinstance(addr, dict) and addr.get("ipAddress"):
                            server_ip = str(addr["ipAddress"])
                            if not is_public_global_ip(server_ip):
                                raise PlaywrightAcquisitionError(
                                    f"Post-response server IP blocked (non-public): {server_ip}"
                                )
                    except PlaywrightAcquisitionError:
                        raise
                    except Exception:
                        server_ip = None

                html = await page.content()
                if len(html.encode("utf-8")) > max_html_bytes:
                    raise PlaywrightAcquisitionError("Rendered HTML exceeded size cap.")

                return RenderedPageResult(
                    final_url=final_url,
                    html=html,
                    status_code=status_code,
                    server_ip=server_ip,
                )
            finally:
                await browser.close()
    except (UrlValidationError, PlaywrightAcquisitionError):
        raise
    except Exception as exc:
        raise PlaywrightAcquisitionError(f"Playwright acquisition failed: {exc}") from exc
