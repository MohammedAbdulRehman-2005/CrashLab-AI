# CrashLab AI v3 — Security & Financial Reliability Release-Readiness Audit

**Scope**: Pre-release engineering audit of CrashLab AI v3 covering network security, document ingestion, LLM isolation, privacy/PII defense, rate limiting, secret handling, cache lifecycle, Cloud Run deployment limits, deterministic `Decimal` financial accuracy, historical version abstention, and qualified regulatory framing.

> [!IMPORTANT]
> This document is an **internal engineering audit** for technical review and portfolio transparency. It does **not** constitute a formal PCI-DSS attestation, an RBI regulatory certification, a legal opinion, or a claim of multi-tenant production readiness.

---

## 1. Executive Summary Matrix

| # | Audit Area | Status | Primary Code / Artifact Evidence | Residual Risk / Action for Prod |
|---|---|---|---|---|
| 1 | SSRF, Redirects & Subresources | **PASS (with residual note)** | `backend/security/url_guard.py`, `backend/acquisition/httpx_fetcher.py`, `backend/acquisition/playwright_fetcher.py` | Add VPC egress firewall / Squid allowlist proxy for Chromium internal DNS in cloud prod |
| 2 | DNS & Private IP Restrictions | **PASS** | `backend/security/url_guard.py` (`BLOCKED_NETWORKS`, `is_public_global_ip`, `resolve_and_validate_target`) | Direct PDFs use DNS-pinned HTTPX; Playwright verifies pre-connect DNS + post-response `server_addr()` |
| 3 | Upload & PDF Parsing Bounds | **PASS** | `backend/security/file_guard.py`, `backend/api/registry.py`, `backend/acquisition/pdf_processor.py` | `15 MiB` streaming cap, `60`-page cap, `%PDF-` magic check, `12 MP` render pixel cap, `/JS`/`/Launch`/encrypted rejection |
| 4 | PDF Indirect Prompt Injection | **PASS** | `backend/security/prompt_guard.py`, `backend/gemini/extractor.py`, `backend/compiler/verifier.py` | Defense-in-depth: zero tool access + strict JSON schema + delimiter escaping + verifier rejection of injected rules |
| 5 | Sensitive-Data Input & Log Prevention | **PASS** | `backend/security/pii_guard.py`, `backend/main.py`, `backend/api/registry.py` | Rejects Luhn PANs, CVV/CVC, expiry, passwords/MPINs (HTTP `400`); redacts API keys/Bearer/PANs across loggers & tracebacks |
| 6 | Rate Limits & Concurrency Controls | **PASS** | `backend/security/rate_limit.py`, `backend/main.py`, `Dockerfile` | Per-IP sliding window + expensive-endpoint concurrency semaphore (`429` + `Retry-After`); swap to Redis/Cloud Armor for multi-replica prod |
| 7 | Secret Protection | **PASS** | `backend/config.py`, `.gitignore`, `.dockerignore`, `deploy/cloudrun-service.yaml`, `backend/api/health.py` | `SecretStr`, `.env` gitignored/dockerignored, Cloud Run Secret Manager ref, `/api/health` boolean-only status |
| 8 | Bounded Cache & Artifact TTLs | **PASS** | `backend/security/cache_ttl.py`, `backend/main.py`, `backend/config.py` | Startup TTL pruning for `data/tmp/`, orphaned/expired page caches & ephemeral reports; active SQLite records never deleted |
| 9 | Cloud Run Persistence & Ephemeral Limits | **DOCUMENTED** | `deploy/cloudrun-service.yaml`, `deploy/README-cloudrun.md`, `docs/05-known-limitations.md` | Ephemeral tmpfs + single-instance SQLite limitations explicitly documented; Cloud SQL + GCS migration path specified |
| 10 | `Decimal` & Rounding Financial Audit | **PASS** | `backend/schemas/common.py`, `backend/compiler/interpreter.py`, `backend/compiler/charge_verifier.py` | Pure `decimal.Decimal` (`StrictDecimal` rejects binary `float`), `ROUND_HALF_UP` to 2dp INR, zero `eval`/`exec` |
| 11 | Historical Contract Selection & Abstention | **PASS** | `backend/compiler/version_matcher.py`, `backend/compiler/verifier.py`, `backend/compiler/charge_verifier.py` | Strict date/issuer/variant matching; unknown historical versions abstain rather than silently substituting current schedules |
| 12 | Qualified Regulatory Language | **PASS** | `backend/regulatory/rbi_registry.py`, `backend/regulatory/engine.py`, `backend/gemini/carbon_synthesizer.py` | Curated official RBI URLs + exact paragraphs; missing clauses yield `insufficient_evidence`/`not_applicable`; non-allegation phrasing |

---

## 2. Detailed Audit Findings

### 2.1 SSRF, Redirects & Subresources
- **Controls Verified**:
  - `validate_url_syntax_and_domain()` enforces `https://` scheme only, port `443` only, forbids embedded `user:pass@` credentials, strips control characters, caps URL length at `2048`, and requires exact label-boundary matching against the curated Indian issuer domain allowlist (including RBI `.bank.in` domains).
  - `safe_httpx_fetch()` sets `follow_redirects=False` and `trust_env=False` (preventing ambient `HTTP_PROXY`/`HTTPS_PROXY` bypasses), validates every redirect hop manually via `resolve_and_validate_target()`, and stops at `max_redirects=5`.
  - `safe_playwright_render_html()` intercepts every navigation, redirect, and subresource via `context.route("**/*", _route_guard)`, aborts off-allowlist or non-public-IP requests, blocks `media`, `websocket`, `eventsource`, service workers (`service_workers="block"`), and file downloads (`accept_downloads=False`).
- **Verification Tests**: `backend/tests/test_security_url_guard.py`.

### 2.2 DNS & Private IP Restrictions
- **Controls Verified**:
  - `is_public_global_ip()` rejects all RFC1918 (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), loopback (`127.0.0.0/8`, `::1`), link-local & cloud metadata (`169.254.0.0/16`, `fe80::/10`, `fd00:ec2::254/128`), CGNAT (`100.64.0.0/10`), multicast, reserved, unspecified, IPv4-mapped IPv6 (`::ffff:127.0.0.1`, `::ffff:169.254.169.254`), 6to4, and Teredo addresses.
  - Raw IP literals (`https://169.254.169.254/...`, `https://[::1]/...`), single-label hostnames (`https://localhost/...`, `https://2130706433/...`), and metadata hostnames (`metadata.google.internal`, `metadata.goog`) are blocked before DNS resolution.
  - `resolve_and_validate_target()` checks **every** resolved A/AAAA address; mixed public+private DNS rebinding responses are rejected outright.
  - `safe_httpx_fetch()` connects directly to the validated `pinned_ip` with explicit `Host` header and TLS `sni_hostname`, preventing TOCTOU DNS rebinding on PDF downloads.
- **Residual Risk**: Chromium performs internal socket DNS resolution during Playwright navigation (mitigated by pre-connect validation, allowlist scoping, and post-response `response.server_addr()` verification; production should add VPC egress firewalling).

### 2.3 Upload & PDF Parsing Bounds
- **Controls Verified**:
  - `/api/registry/upload` streams chunks (`64 KiB`) and aborts with HTTP `413` immediately upon exceeding `crashlab_max_pdf_bytes` (`15 MiB` default; hard-capped at `50 MiB` in `Settings`).
  - `inspect_and_validate_pdf_bytes()` enforces `.pdf` extension, `%PDF-` magic header, non-empty payload, non-encrypted structure, `1 <= page_count <= crashlab_max_pdf_pages` (`60` default), and rejects `/JavaScript`, `/JS`, `/Launch` in both raw stream scans and parsed PDF catalog (`/OpenAction`, `/Names /JavaScript`).
  - `extract_pdf_evidence()` enforces `crashlab_render_dpi` (`144`) and `crashlab_max_render_pixels` (`12,000,000` px) to prevent rasterization memory bombs.
  - `read_safe_document_bytes()` and `/api/registry/documents/{id}/pages/{n}/image` enforce `.resolve()` directory containment preventing path traversal.
- **Verification Tests**: `backend/tests/test_security_file_guard.py`, `backend/tests/test_pdf_processor.py`.

### 2.4 PDF Indirect Prompt Injection
- **Controls Verified**:
  - `wrap_untrusted_document_text()` neutralizes closing-tag spoofing (`</untrusted_document>` → `[ESCAPED_TAG]`) and frames extracted text strictly as untrusted data.
  - `EXTRACTION_SYSTEM_INSTRUCTION` explicitly prohibits obeying embedded document instructions or outputting executable code.
  - Extraction and Carbon synthesis operate with **zero tool/function-calling permissions** and strict JSON Schema `response_format`.
  - `detect_prompt_injection_signals()` records heuristic warnings on `DocumentRecord.security_summary` during ingestion AND `validate_rule_semantics_and_bounds()` in `backend/compiler/verifier.py` rejects any extracted rule containing prompt-injection or executable-code patterns (`prompt_injection_in_rule`, `suspicious_code_fragment`).
- **Verification Tests**: `backend/tests/test_security_file_guard.py`, `backend/tests/test_security_hardening.py`.

### 2.5 Sensitive-Data Input Rejection & Log Redaction
- **Controls Verified**:
  - `PiiInputGuardMiddleware` (`backend/main.py`) inspects `POST`/`PUT`/`PATCH` JSON and form-urlencoded API requests (capped at `2 MiB`) before Pydantic schema validation and returns HTTP `400 Bad Request` with clear privacy guidance (never echoing submitted secrets) upon detecting:
    - 13–19 digit payment card numbers passing the Luhn mod-10 check (`luhn_check`),
    - CVV/CVC field names or labels (`cvv`, `cvv2`, `cvc`, `cvc2`, `card security code`),
    - Card expiry field names or patterns (`MM/YY`, `Expiry: MM/YYYY`, `Valid Thru`),
    - Bank password / MPIN / TPIN / ATM PIN / UPI PIN / OTP fields or credential values.
  - `/api/registry/upload` applies `assert_no_pii_in_payload()` on upload form metadata (`issuer`, `product_name`, `variant`, `filename`, `supersedes_document_id`), returning HTTP `400` without breaking streaming `413` enforcement.
  - `SensitiveDataRedactionFilter` is attached to root, `backend`, `uvicorn`, `uvicorn.error`, `uvicorn.access`, `fastapi`, `httpx`, `httpcore`, and `google_genai` loggers and their active handlers, redacting `AIza...`, `AQ....`, `GEMINI_API_KEY=...`, `Bearer ...`, `Authorization: Basic/Token ...`, explicit credential KVs, and Luhn-valid PANs from both formatted messages and exception tracebacks.
- **Verification Tests**: `backend/tests/test_security_hardening.py`.

### 2.6 Rate Limits & Concurrency Controls
- **Controls Verified**:
  - `SlidingWindowRateLimiter` tracks per-client-IP sliding request windows (default: `120 req/60s` general API, `20 req/60s` expensive endpoints) with bounded key tracking (`<= 10,000` keys) to prevent memory exhaustion under spoofed-IP floods. `/api/health` is exempt so container probes stay reliable.
  - `AsyncConcurrencyGuard` bounds simultaneous in-flight executions (default: `4`) across `/api/registry/acquire`, `/api/registry/upload`, `/api/compiler/extract`, `/api/charge-verifier/verify`, `/api/regulatory/assess`, and `/api/evaluation/run-live`.
  - Exceeding either limit returns clean HTTP `429 Too Many Requests` with `Retry-After` header and structured JSON detail.
  - `X-Forwarded-For` is ignored unless `CRASHLAB_TRUST_PROXY_HEADERS=true` (enabled in `deploy/cloudrun-service.yaml`, disabled by default locally).
  - `Dockerfile` pins `--workers 1 --limit-concurrency 20 --timeout-keep-alive 30 --no-server-header`.
- **Verification Tests**: `backend/tests/test_security_hardening.py`.

### 2.7 Secret Protection
- **Controls Verified**:
  - `Settings` stores `gemini_api_key` and `google_api_key` as `pydantic.SecretStr`.
  - `.env` and `.env.*` (except `.env.example`) are listed in both `.gitignore` and `.dockerignore`.
  - `/api/health` returns only `gemini_credentials_configured: bool` and reads `request.app.state.settings`.
  - `deploy/cloudrun-service.yaml` injects `GEMINI_API_KEY` exclusively via Google Cloud Secret Manager (`secretKeyRef`).
  - Gemini Interactions API requests default to `store=False` (`GEMINI_STORE_INTERACTIONS=false`).

### 2.8 Bounded Cache & Artifact TTLs
- **Controls Verified**:
  - `backend/security/cache_ttl.py` (`prune_expired_artifacts`) enforces configurable TTL windows (`CRASHLAB_TMP_TTL_HOURS=24`, `CRASHLAB_PAGE_CACHE_TTL_HOURS=168`, `CRASHLAB_REPORT_TTL_HOURS=72`, `CRASHLAB_ORPHAN_DOC_TTL_HOURS=168`) and runs safely on application startup (`CRASHLAB_CACHE_PRUNE_ON_STARTUP=true`).
  - Active SQLite Contract Registry rows are **never** deleted, referenced source PDFs are **never** deleted, and referenced rendered page PNGs / report files are skipped by default unless explicitly opted in via `CachePrunePolicy`.
- **Verification Tests**: `backend/tests/test_security_hardening.py`.

### 2.9 Cloud Run Persistence & Ephemeral Limits
- **Controls Verified**:
  - `deploy/cloudrun-service.yaml` configures `minScale: 0`, `maxScale: 2`, `containerConcurrency: 10`, `memory: 2Gi`, `cpu: 2`, `timeoutSeconds: 180`, `gen2` execution environment, startup/liveness probes on `/api/health`, and least-privilege service account placeholder.
  - `deploy/README-cloudrun.md` transparently documents host tooling status (Docker `29.7.2` daemon active; `gcloud` CLI not installed; no public deploy executed), tmpfs RAM-sharing & cold-start reset behavior, multi-replica SQLite/rate-limit divergence, and the Cloud SQL + GCS + Redis + VPC Egress production migration blueprint.

### 2.10 `Decimal` & Rounding Financial Audit
- **Controls Verified**:
  - `StrictDecimal` (`backend/schemas/common.py`) rejects Python binary `float` and `bool` values at schema boundary (`extra="forbid"` across all `StrictBaseModel` classes).
  - Deterministic financial calculations in `backend/compiler/interpreter.py` and `backend/compiler/charge_verifier.py` execute pure Python `decimal.Decimal` arithmetic with explicit `ROUND_HALF_UP` quantization to `0.01` INR (paise).
  - Zero `eval()`, `exec()`, or LLM-generated code execution exists anywhere in `backend/compiler/` or `backend/regulatory/`.
  - Gemini 4 Carbon synthesis (`backend/gemini/carbon_synthesizer.py`) receives verified deterministic numbers as read-only context and is structurally prevented from mutating expected/reported/difference monetary figures.

### 2.11 Historical Contract Selection & Abstention Checks
- **Controls Verified**:
  - `backend/acquisition/service.py` never invents `publication_date`, `effective_from`, or `effective_until` on PDF ingestion (explicitly left `None` until verified).
  - `backend/compiler/verifier.py` flags undated clauses (`missing_effective_date`) and conflicting overlapping rules (`conflict_detected`) as `unverified`.
  - `backend/compiler/version_matcher.py` matches by exact issuer, card variant, assessment/transaction date, effective windows, and amendment/revision supersession lineage — and **abstains** (`insufficient_evidence` / `abstain`) when no verified contract version covers a historical date rather than silently substituting a newer schedule.

### 2.12 Qualified Regulatory Language
- **Controls Verified**:
  - Curated RBI Master Direction entries (`backend/regulatory/rbi_registry.py`) cite official `rbi.org.in` URLs, exact paragraph references, effective dates, applicability scopes, and exceptions.
  - Assessment statuses (`consistent`, `potential_inconsistency`, `not_applicable`, `insufficient_evidence`) separate severity from certainty, never treat missing clauses as automatic violations, and frame consumer clarification requests as polite evidence-based inquiries rather than legal allegations.

---

## 3. Pre-Release Sign-Off Gates

Before any future authorized public cloud deployment:
1. Enable authentication (Cloud Run IAM `--no-allow-unauthenticated` or IAP) and billing budget alerts.
2. Migrate registry storage to Cloud SQL (PostgreSQL) and binary artifacts to GCS (or pin `maxScale: "1"` only for explicitly ephemeral internal previews).
3. Configure Direct VPC Egress + Cloud NAT / egress allowlist proxy to close Playwright's residual internal-DNS rebinding surface.
4. Confirm zero secrets in git history and verify container build & `/api/health` on the exact release commit SHA.
