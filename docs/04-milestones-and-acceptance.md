# CrashLab AI v3 — Milestones & Acceptance Criteria

## Milestone 1: Foundation (Prompt 1)

| Criterion | Status | Evidence |
|---|---|---|
| Inspect existing workspace and preserve work | Done | Baseline repository established cleanly in `d:\crashai` |
| Verify official Gemini models, Python SDK & Interactions API syntax | Done | `google-genai >= 3.12.0`, `v1`, `response_format` JSON schema, `gemini-helium` & `gemini-4-carbon`, `store=False` |
| Minimal real Gemini smoke test | Done (v3) | Live `.env` configured locally; `backend/gemini/smoke_test.py` and live-gated tests verify real Interactions API connectivity |
| Verify Playwright runtime & Docker image compatibility | Done | `python -m playwright` + headless Chromium verified; Docker CLI & Linux daemon `29.7.2` active locally |
| Repository structure, dependencies, config, docs | Done | `pyproject.toml`, `.env.example`, `.dockerignore`, `docs/01..07`, `deploy/*`, `README.md` |
| Multi-stage single-container Dockerfile | Done | Hardened multi-stage Node + `python:3.13-slim` + Playwright Chromium, non-root `crashlab`, bounded Uvicorn concurrency |

## Milestone 2: Evidence Acquisition & Financial Contract Compiler (Prompt 2)

| Criterion | Status | Verification Target |
|---|---|---|
| Curated issuer domain allowlist (incl. `.bank.in`), IPv4/IPv6 global-IP checks, DNS-pinned HTTPX & redirect limits | Done | `backend/tests/test_security_url_guard.py` (32 tests passing) |
| Playwright + HTTPX acquisition + safe public PDF upload | Done | `backend/acquisition/*`, `backend/tests/test_registry.py`, `backend/tests/test_real_public_docs.py` (8 genuine official PDFs in `data/registry.db`: HDFC Master MITC 50p, HDFC Millennia v1/v2 6p each, RBI Master Direction 2022 35p + Mar 7 2024 Amendment `Id=12620` 11p, SBI Card KFS 9p, SBI Card English MITC 60p, ICICI Master MITC 53p) |
| PDF text extraction, PNG page rendering, `pdfplumber` table row/col preservation, active PDF rejection | Done | `backend/tests/test_pdf_processor.py`, `backend/tests/test_security_file_guard.py` |
| Real Gemini Interactions API structured extractor (zero hidden hardcoded fee fallbacks) | Done | `backend/gemini/extractor.py`, `backend/tests/test_gemini_extractor_contract.py` |
| Typed Pydantic v2 DSL (`extra="forbid"`, `StrictDecimal`), pure `Decimal` interpreter, multi-layer Evidence Verifier | Done | `backend/tests/test_compiler_dsl_interpreter.py`, `backend/tests/test_verifier.py` |

## Milestone 3: Charge Verifier, Crash Simulator, Contract Time Machine & Curated RBI Context (v3)

| Criterion | Status | Verification Target |
|---|---|---|
| Non-identifying Charge Verifier (dynamic inputs per charge type, tax incl/excl, exact Decimal diff, separate finding status / impact / confidence / evidence quality) | Implemented & Verified | `backend/compiler/charge_verifier.py`, `backend/api/charge_verifier.py`, `backend/tests/test_charge_verifier.py` |
| Financial Crash Simulator (slabs, waiver threshold, forex/DCC, cash advance, cashback caps/exclusions, repayment simulation, explicit cost horizons) | Implemented & Verified | `backend/compiler/interpreter.py`, `backend/api/simulator.py`, `backend/tests/test_charge_verifier.py` |
| Contract Time Machine (date/issuer/variant matching, supersession lineage, before-vs-after diff, strict abstention on unknown historical versions) | Implemented & Verified | `backend/compiler/version_matcher.py`, `backend/api/time_machine.py`, `backend/tests/test_version_matcher.py` |
| Curated RBI Master Direction (2022 + Mar 7, 2024 amendment) Registry & qualified regulatory assessment engine | Implemented & Verified | `backend/regulatory/rbi_registry.py`, `backend/regulatory/engine.py`, `backend/api/regulatory.py`, `backend/tests/test_regulatory_engine.py` |
| Gemini 4 Carbon synthesis (strictly preserves deterministic verifier numbers, generates polite consumer clarification inquiry) | Implemented & Verified | `backend/gemini/carbon_synthesizer.py`, `backend/tests/test_carbon_synthesizer.py` |
| Zero-mock real-contract registry integrity hook & live official presets | Implemented & Verified | `backend/demo_seed.py` (100% real official PDFs; zero synthetic banks in `data/registry.db`) wired cleanly on non-test startup in `backend/main.py` |

## Milestone 4: AI Evaluation Lab & Measured Model-Controlled Benchmark (v3)

| Criterion | Status | Verification Target |
|---|---|---|
| Independently verified benchmark dataset (`>= 25` cases, explicit `dev` vs `held_out` split, SHA-256 provenance, adversarial/abstention cases) | Implemented & Verified | `eval/dataset/benchmark_v1.json`, `backend/tests/test_evaluation_framework.py` |
| Exact `Decimal` metrics (end-to-end & conditional accuracy, coverage, rule P/R/F1, MAE INR, evidence precision, version accuracy, abstention accuracy, FPR/FNR, P50/P95 latency, actual tokens & cost) | Implemented & Verified | `eval/metrics.py`, `backend/tests/test_evaluation_framework.py` |
| Model-controlled live comparison (System A vs B vs C vs D) + reproducible CLI + JSON/CSV export + `/api/evaluation/*` endpoints | Implemented & Verified | `eval/baselines.py`, `eval/runner.py`, `backend/api/evaluation.py`, `docs/06-evaluation-methodology.md` |

## Milestone 5: Security Hardening, DevOps Release Readiness & Fintech Forensic UI (v3)

| Criterion | Status | Verification Target |
|---|---|---|
| Sliding-window per-client IP rate limiter + async concurrency semaphore guard (`429` + `Retry-After`) | Done | `backend/security/rate_limit.py`, `backend/tests/test_security_hardening.py` |
| PII input guard (Luhn PAN, CVV/CVC, expiry, bank password/MPIN → HTTP `400`) + backend log redaction filter | Done | `backend/security/pii_guard.py`, `backend/tests/test_security_hardening.py` |
| Bounded artifact & cache TTL pruning protecting active registry DB records | Done | `backend/security/cache_ttl.py`, `backend/tests/test_security_hardening.py` |
| Strict HTTP security headers (incl. Vite-compatible CSP), same-origin SPA serving, and graceful error handling | Done | `backend/main.py`, `backend/tests/test_security_hardening.py` |
| Cloud Run YAML + deployment runbook + Release Readiness Audit + portfolio `README.md` | Done | `deploy/cloudrun-service.yaml`, `deploy/README-cloudrun.md`, `docs/07-release-readiness-audit.md`, `README.md` |
| Dark-slate fintech forensic frontend (Charge Verifier landing, Simulator, Time Machine, Evidence Explorer, Regulatory Assessment, Evaluation Lab, Export/Clarification) | Implemented & Verified | `frontend/src/*`, Vitest suite, Vite build, Playwright E2E screenshots |

## Future Milestones (Out of Current Scope — Require Explicit Approval)

- **Milestone 6 (Cloud Production Infrastructure)**: Cloud SQL (PostgreSQL) migration, GCS artifact storage with lifecycle TTLs, Redis/Cloud Armor distributed rate limiting, IAP/OIDC authentication, Direct VPC Egress + Cloud NAT/Squid allowlist proxy, and authorized Cloud Run deployment.
- **Milestone 7 (Expanded Coverage & Multimodal OCR Verification)**: Multi-issuer historical archive expansion, table-OCR cross-verification for corrupted PDF font-mapping tables (e.g., SBI KFS), and independent human-adjudicated semantic entailment benchmarks.
