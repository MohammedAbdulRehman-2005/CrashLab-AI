# CrashLab AI v3

**Evidence-Grounded Financial Contract Intelligence, Deterministic Charge Verification, and Model-Controlled Evaluation for Indian Credit Card Contracts**

> [!IMPORTANT]
> **Compliance & Scope Boundaries (Explicit Non-Claims)**:
> CrashLab AI v3 is a technical verification, security-engineering, and reproducible AI research prototype. It explicitly does **not** claim:
> - **Formal PCI-DSS compliance** (its PII/Luhn input guard and log redactor are defense-in-depth safeguards; never submit real cardholder credentials or personal statements),
> - **Reserve Bank of India (RBI) certification, endorsement, or regulatory adjudication**,
> - **Guaranteed financial calculation accuracy** across undocumented issuer ledger policies, bespoke promotions, or unverified clauses,
> - **Multi-tenant production readiness** (local SQLite and in-process rate limits require Cloud SQL, GCS, Redis, authentication, and VPC egress controls before production exposure), or
> - **Unreviewed / peer-reviewed research novelty** (benchmark results are empirical prototype measurements on 30 real public PDF cases, reported transparently alongside failure modes).
>
> CrashLab AI v3 does **not** provide legal advice, never alleges definitive legal or regulatory violations, and never fabricates financial rates, dates, citations, AI prose, or evaluation metrics. Incomplete, undated, or unverified clauses produce an explicit **abstention**.

---

## 1. Problem & Solution

### The Problem
Indian credit card terms are published across dense 50–60 page Most Important Terms & Conditions (MITC), Key Fact Statements (KFS), Schedules of Charges, and periodic revision notices migrated across legacy `.com` and RBI `.bank.in` portals. Consumers and analysts verifying a disputed fee face four compounding failure modes:
1. **Contractual & Temporal Drift**: Late-fee slabs, finance-charge APRs, forex/DCC markups, and cashback exclusions change across versions (`w.e.f.` revision notices); silently applying today's schedule to a historical charge produces wrong verdicts.
2. **Direct-LLM Reliability Traps**: End-to-end LLM QA can conflate tax-included vs. tax-excluded figures, hallucinate dates on undated tables, silently "repair" corrupted PDF font encodings instead of flagging unverified text, or emit unsupported charges on unknown historical dates.
3. **Unsafe Document & Credential Handling**: Naive URL fetchers expose SSRF/DNS-rebinding surfaces against internal cloud metadata endpoints, arbitrary PDFs can carry `/JavaScript` or indirect prompt injections, and users may accidentally paste payment card numbers (PANs) or banking credentials.
4. **Unmeasurable Claims**: Many AI prototypes benchmark on synthetic toy fixtures or hide abstentions behind headline numbers without separating conditional precision from coverage.

### The CrashLab AI v3 Solution
CrashLab AI v3 treats financial contract analysis as a **verified compiler pipeline** rather than free-form chat:
1. **SSRF-Hardened Official Acquisition & Registry**: Acquires genuine public PDFs from a curated Indian issuer & regulator domain allowlist (`hdfcbank.com`, `hdfc.bank.in`, `sbicard.com`, `icicibank.com`, `icici.bank.in`, `axisbank.com`, `axis.bank.in`, `rbi.org.in`) via DNS-pinned HTTPX + intercepted Playwright Chromium, validates PDF structural safety, renders page PNGs, and hashes every document with SHA-256 in SQLite.
2. **Structured Rule Extraction (`gemini-helium`)**: Invokes the Google Gen AI SDK (`google-genai >= 3.12.0`) Interactions API (`v1`, `store=False`, May 2026 `response_format` JSON Schema) with strict untrusted-data framing, zero tool access, and **zero hidden hardcoded fee fallbacks**.
3. **Multi-Layer Evidence Verifier**: Deterministically checks verbatim/normalized source quotations, page bounds, row-level `pdfplumber` table co-occurrence, slab/unit/bound validity, prompt-injection patterns, explicit effective dates, and cross-rule conflicts — keeping `textual_match_status`, `table_match_status`, and `semantic_status` strictly separate.
4. **Date-Aware Contract Time Machine & Pure-`Decimal` Execution**: Matches exact issuer/product/variant and effective-date lineage (abstaining when historical coverage cannot be established) and executes verified rules solely through a closed-AST Python `decimal.Decimal` interpreter (`ROUND_HALF_UP` to 2 decimal places INR; zero `eval`/`exec`/binary `float`).
5. **Curated RBI Context & Decoupled `gemini-4-carbon` Synthesis**: Assesses scenarios against 10 versioned RBI Master Direction (2022 + March 7, 2024 Circular `RBI/2023-24/132`) rules using qualified non-allegation language, and optionally synthesizes plain-language guidance and polite consumer clarification inquiries via `gemini-4-carbon` without ever allowing the LLM to modify deterministic INR outputs.

---

## 2. System Architecture

```mermaid
flowchart LR
    U["User / Evaluator"] --> SPA["React + Vite + TypeScript UI (Dark-Slate Forensic Workstation)"]
    SPA --> SEC["FastAPI ASGI Security Stack (Headers/CSP -> CORS -> RateLimit/Concurrency -> PII Guard)"]

    SEC --> ACQ["Evidence Acquisition (URL/DNS/IPv4+IPv6 Guard -> DNS-Pinned HTTPX / Intercepted Playwright)"]
    SEC --> UP["Safe Public PDF Upload (Streaming 15 MiB Cap + Metadata PII Guard)"]
    ACQ --> FG["PDF Safety Guard (Magic Bytes, 60p Cap, No /JS /Launch /Encrypted)"]
    UP --> FG

    FG --> PDF["PDF Processor (PyMuPDF Text/PNG + pdfplumber Tables + pypdf)"]
    PDF --> REG["Contract Registry (SQLite WAL + SHA-256 PDFs + Page PNGs + TTL Pruner)"]

    REG --> EXT["Gemini Interactions Extractor (gemini-helium, v1, store=False, JSON Schema)"]
    EXT --> VER["Multi-Layer Evidence Verifier (Textual + Table Row + Structural + Conflict + Injection)"]
    VER --> TM["Contract Time Machine (Date/Variant Matcher + Supersession Diff + Strict Abstention)"]
    TM --> INT["Deterministic Decimal Interpreter (Closed AST, ROUND_HALF_UP 2dp INR, Zero eval/exec)"]

    INT --> CV["Charge Verifier & Crash Simulator APIs"]
    INT --> RBI["Curated RBI Master Direction Engine (2022 + Mar 2024 Amendment)"]
    CV --> CARB["Gemini 4 Carbon Synthesizer (Read-Only Deterministic Numbers -> Clarification Inquiry)"]
    RBI --> CARB
    CARB --> SEC

    REG --> EVAL["AI Evaluation Lab (Model-Controlled A/B/C/D + Live Side-by-Side API)"]
    EVAL --> SEC
```

---

## 3. Core Engineering Innovations

- **Zero-Mock Real-Data Integrity**: `data/registry.db` stores **8 genuine `live_official_fetch` PDFs** from HDFC Bank, ICICI Bank, SBI Card, and the Reserve Bank of India with verifiable SHA-256 hashes and official URLs — zero synthetic/dummy banks exist in runtime storage, API presets, or the evaluation benchmark.
- **Closed-AST Pure-`Decimal` Financial Engine**: Every monetary schema field uses `StrictDecimal` (`extra="forbid"`, binary `float` and `bool` rejected at validation boundaries) with explicit `ROUND_HALF_UP` quantization to paise (`0.01` INR) and step-by-step audit traces across joining/renewal fees, annual spend waivers, late-fee slabs, forex/DCC markups, cash advance floors/caps, cashback category caps/exclusions, GST (incl./excl.), and multi-cycle revolving repayment simulation.
- **Contract Time Machine with Strict Historical Abstention**: Models explicit document supersession chains (e.g., real **HDFC Bank Millennia Credit Card T&C v1 [25 Apr 2025]** superseded by **v2 [20 Jul 2026]**, producing a real deterministic diff of 2 modified, 7 added, and 4 removed verified clauses) and refuses to silently substitute a current schedule when queried on an unestablished historical date.
- **Decoupled Dual-Model Gemini 4 Architecture**: Uses `gemini-helium` for fast structured extraction and `gemini-4-carbon` for qualified plain-language synthesis & consumer clarification drafts while structurally locking deterministic INR calculations against LLM drift (`₹0.00` numerical drift verified across all 30 benchmark cases).
- **Interactive Fintech Forensic Workstation**: Same-origin React + Vite + Tailwind CSS v4 dashboard featuring **Charge Verifier** (primary landing), **Financial Crash Simulator**, **Contract Time Machine**, **Evidence Explorer** (with rendered PDF page PNG viewer & zoom), **Regulatory Assessment**, **AI Evaluation Lab** (including live **Direct Gemini vs. CrashLab Compiler** side-by-side runner), and **Print/JSON/Markdown Clarification Export**.

---

## 4. Security & Privacy Principles

All security controls are independently tested in [`test_security_url_guard.py`](backend/tests/test_security_url_guard.py), [`test_security_file_guard.py`](backend/tests/test_security_file_guard.py), and [`test_security_hardening.py`](backend/tests/test_security_hardening.py), and audited in [`docs/03-threat-model.md`](docs/03-threat-model.md) and [`docs/07-release-readiness-audit.md`](docs/07-release-readiness-audit.md):

| Defense Layer | Implementation | Key Safeguards |
|---|---|---|
| **SSRF, Redirects & DNS Pinning** | [`url_guard.py`](backend/security/url_guard.py), [`httpx_fetcher.py`](backend/acquisition/httpx_fetcher.py), [`playwright_fetcher.py`](backend/acquisition/playwright_fetcher.py) | `https://` port 443 only; exact label-boundary allowlist (incl. `.bank.in` & `rbi.org.in`); blocks RFC1918, loopback, link-local, metadata (`169.254.169.254`, `fd00:ec2::254`, `metadata.google.internal`), CGNAT, IPv4-mapped IPv6, and bracketed IPv6 private addresses; manual redirects (`<= 5`); DNS-pinned HTTPX (`trust_env=False`); Playwright `context.route` interception + post-response `server_addr()` IP validation. |
| **PDF & Upload Safety** | [`file_guard.py`](backend/security/file_guard.py), [`registry.py`](backend/api/registry.py) | Streaming `15 MiB` cap (`413`), `.pdf` & `%PDF-` magic check, `60`-page cap, encryption rejection, `/JavaScript` / `/JS` / `/Launch` rejection (raw + catalog `/OpenAction` & `/Names`), `144` DPI / `12 MP` render pixel cap, path-traversal containment. |
| **Prompt-Injection Isolation** | [`prompt_guard.py`](backend/security/prompt_guard.py), [`extractor.py`](backend/gemini/extractor.py), [`verifier.py`](backend/compiler/verifier.py) | `<untrusted_document>` framing with closing-tag escaping, zero tool execution during LLM calls, strict JSON Schema `response_format`, heuristic ingestion telemetry, and deterministic verifier rejection (`prompt_injection_in_rule`, `suspicious_code_fragment`). |
| **PII Input Guard & Log Redaction** | [`pii_guard.py`](backend/security/pii_guard.py), [`main.py`](backend/main.py) | Rejects 13–19 digit Luhn-valid PANs, CVV/CVC labels/fields, card expiry patterns/fields, and bank passwords/MPINs with HTTP `400` + non-echoing privacy guidance; `SensitiveDataRedactionFilter` scrubs `AIza...`, `AQ....`, `GEMINI_API_KEY=...`, Bearer tokens, credential KVs, and PANs across root, backend, Uvicorn, HTTPX, and `google_genai` loggers/handlers (including exception tracebacks). |
| **Rate Limits & Concurrency** | [`rate_limit.py`](backend/security/rate_limit.py), [`main.py`](backend/main.py) | Per-client-IP sliding-window limiter (`120/60s` general, `20/60s` expensive, bounded `<= 10,000` keys, `/api/health` exempt) + async concurrency semaphore (`max 4`) on `/api/registry/acquire`, `/api/registry/upload`, `/api/compiler/extract`, `/api/charge-verifier/verify`, `/api/regulatory/assess`, and `/api/evaluation/run-live` returning `429 Too Many Requests` + `Retry-After`. Ignores `X-Forwarded-For` unless `CRASHLAB_TRUST_PROXY_HEADERS=true`. |
| **Secret & Cache Lifecycle** | [`config.py`](backend/config.py), [`cache_ttl.py`](backend/security/cache_ttl.py) | `SecretStr` config, `.env` gitignored & `.dockerignore`d, Gemini `store=False`, Cloud Run Secret Manager `secretKeyRef`, and startup TTL pruning for `data/tmp/`, orphaned/expired page caches, and ephemeral reports without deleting active SQLite registry records. |
| **Browser & Transport Headers** | [`main.py`](backend/main.py), [`Dockerfile`](Dockerfile) | Vite-compatible `Content-Security-Policy` (`script-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, `COOP`/`CORP: same-origin`, `HSTS` in production, suppressed `Server` banner, and sanitized `500` JSON errors. |

---

## 5. Evaluation Methodology & Actual Measured Results

> **Research Question**: *"Does evidence-grounded structured financial rule extraction combined with deterministic execution improve reliability compared with direct LLM-based financial document analysis?"*

Full methodology, failure taxonomy, and case-level root-cause analysis are documented in [`docs/06-evaluation-methodology.md`](docs/06-evaluation-methodology.md). Every metric below is **verbatim** from the live measured run [`eval/results/latest_summary.json`](eval/results/latest_summary.json):

- **Run ID**: `eval_20261228T102921Z` (`2026-12-28T10:29:21Z`)
- **Dataset**: [`eval/dataset/benchmark_v1.json`](eval/dataset/benchmark_v1.json) v`1.0.0` (SHA-256 `7ba92909577de5185311e9dd1dfc718e6f28dfb20868838bd42924a9f8403a6b`)
- **Composition**: **30 real-PDF cases** (19 answerable, 11 abstain-expected), **100% issuer- and document-disjoint** across splits:
  - `dev` (**15 cases**): HDFC Bank official PDFs only
  - `held_out` (**15 cases**): ICICI Bank, SBI Card, and Reserve Bank of India official PDFs only
- **Model-Controlled Design**: All four systems use live `google-genai 3.12.0` (`v1`, `store=False`) with **`gemini-helium`** for extraction/QA (and `gemini-4-carbon` only for synthesis in System D). **0 API errors** across all 120 system-case evaluations.

### 5.1 Overall Measured Comparison (All 30 Real-PDF Cases)

| Metric | System A<br>*(Direct `gemini-helium` QA)* | System B<br>*(Extract + Decimal Exec, no verifier)* | System C<br>*(+ Evidence Verifier & Version Match)* | System D<br>*(Full CrashLab + `gemini-4-carbon`)* |
|---|---:|---:|---:|---:|
| **End-to-End Accuracy** | `0.9333` (28/30) | `0.7000` (21/30) | `0.7000` (21/30) | `0.7000` (21/30) |
| **Conditional Accuracy (on answered)** | `0.9474` (18/19) | `0.6522` (15/23) | **`1.0000` (10/10)** | **`1.0000` (10/10)** |
| **Answer Coverage (overall / answerable)** | `0.6333` / `0.9474` | `0.7667` / `0.9474` | `0.3333` / `0.5263` | `0.3333` / `0.5263` |
| **Numerical Exact Match (E2E / Cond)** | `0.9474` / `1.0000` | `0.7895` / `0.8333` | `0.5263` / **`1.0000`** | `0.5263` / **`1.0000`** |
| **Monetary MAE (INR, answered)** | `₹0.00` | `₹131.16` | **`₹0.00`** | **`₹0.00`** |
| **Rule Extraction P / R / F1** | `0.3684` / `0.3684` / `0.3684` | `0.5652` / `0.6842` / `0.6190` | **`1.0000`** / `0.5263` / **`0.6897`** | **`1.0000`** / `0.5263` / **`0.6897`** |
| **Source Evidence Precision** | `0.9595` | `0.9063` | **`1.0000`** | **`1.0000`** |
| **Abstention Accuracy (11 cases)** | `0.9091` (10/11) | `0.5455` (6/11) | **`1.0000` (11/11)** | **`1.0000` (11/11)** |
| **False Positive Rate (FPR)** | `0.0667` | `0.3333` | **`0.0000`** | **`0.0000`** |
| **False Negative Rate (FNR)** | `0.0526` | `0.2105` | `0.4737` | `0.4737` |
| **Latency P50 / P95 (ms, uncached)** | `16,411.82` / `32,507.70` | `29,990.71` / `51,527.09` | `29,992.18` / `51,526.34` | `44,462.32` / `66,709.28` |
| **Total Tokens (actual API usage)** | `202,878` | `403,420` | `403,420` | `464,822` *(+`61,402` Carbon)* |
| **Est. Comparative Cost (USD)** | `$0.076228` | `$0.168187` | `$0.168187` | `$0.358169` |

### 5.2 Split Breakdown (`dev`: HDFC Bank vs. `held_out`: ICICI + SBI + RBI)

| Split | System | E2E | Cond | Cov | MAE (INR) | Rule F1 | EvPrec | AbstAcc | FPR | FNR |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`dev` (HDFC, 15)** | **A** | `0.9333` | `1.0000` | `0.6000` | `₹0.00` | `0.3158` | `0.9792` | `1.0000` | `0.0000` | `0.1000` |
| **`dev` (HDFC, 15)** | **B** | `0.6000` | `0.6154` | `0.8667` | `₹100.00` | `0.5217` | `1.0000` | `0.2000` | `0.6667` | `0.2000` |
| **`dev` (HDFC, 15)** | **C / D** | `0.7333` | **`1.0000`** | `0.4000` | **`₹0.00`** | **`0.7500`** | **`1.0000`** | **`1.0000`** | **`0.0000`** | `0.4000` |
| **`held_out` (ICICI/SBI/RBI, 15)** | **A** | `0.9333` | `0.9000` | `0.6667` | `₹0.00` | `0.4211` | `0.9231` | `0.8333` | `0.1111` | `0.0000` |
| **`held_out` (ICICI/SBI/RBI, 15)** | **B** | `0.8000` | `0.7000` | `0.6667` | `₹162.32` | `0.7368` | `0.8000` | `0.8333` | `0.1111` | `0.2222` |
| **`held_out` (ICICI/SBI/RBI, 15)** | **C / D** | `0.6667` | **`1.0000`** | `0.2667` | **`₹0.00`** | `0.6154` | **`1.0000`** | **`1.0000`** | **`0.0000`** | `0.5556` |

### 5.3 Honest Scientific Takeaways
1. **Unverified structured extraction is dangerous (`B` vs. `C`)**: Removing the Evidence Verifier and strict Date-Aware Version Matcher caused abstention accuracy to fall to `54.55%`, FPR to jump to `33.33%`, and MAE to reach `₹131.16`.
2. **Verification + deterministic execution achieves zero-false-positive precision (`C` & `D`)**: Every single answer emitted by Systems C and D had **`100.00%` conditional accuracy**, **`₹0.00` MAE**, **`100.00%` verbatim evidence precision**, **`100.00%` abstention accuracy**, **`0.00%` FPR**, and the highest **Rule Extraction F1 (`0.6897`)**.
3. **Clear precision–coverage tradeoff vs. direct thinking QA (`A` vs. `C`)**: On 1–3 page excerpts, `gemini-helium` Direct QA achieved higher single-pass E2E coverage (`93.33%`), **but** fabricated a false-positive `₹2,065.00` historical charge on unseen held-out ICICI Bank data (`ho_06`, `held_out` `FPR = 11.11%`), failed verbatim quote checks on `7.69%` of held-out citations, and scored `0.3684` Rule F1. Conversely, Systems C/D conservatively over-abstained on 9 answerable cases due to real-world PDF layout challenges (4 multi-variant same-type overlaps on ICICI Page 10, 1 real broken ToUnicode CMap font encoding on ICICI Page 14, 3 table-footer `w.e.f.` date propagation gaps, and 1 single-pass extraction omission) — zero arithmetic errors.
4. **Compile-once amortization & Live Side-by-Side Proof**: Benchmark latencies above are uncached per case; once compiled, deterministic execution takes `< 2 ms`, `0` tokens, and `$0.00` marginal LLM cost. Live side-by-side proof (`live_sbs_20261228T103909Z` via `POST /api/evaluation/run-live` on real HDFC Master MITC Page 13 `₹10,001.00` slab vs. reported `₹1,100.00` pre-tax) confirmed exact `₹900.00` base / `₹162.00` GST / `₹1,062.00` total discrepancy detection with full `Decimal` trace, compiled Pydantic rule schemas, and rendered Page 13 PNG evidence.

---

## 6. Local Setup & Reproducibility

### Prerequisites
- **Python 3.13** (`uv` or standard `venv`), **Node.js 22+**, and a local `GEMINI_API_KEY` (only required for live extraction, Carbon synthesis, and benchmark runs; offline deterministic tests run without a key).

```powershell
# 1. Create Python 3.13 virtual environment & install dependencies
uv venv --python 3.13 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"

# Install Playwright Chromium (on Windows ALWAYS use `python -m playwright`, never `.venv\Scripts\playwright.exe`)
.venv\Scripts\python.exe -m playwright install chromium

# 2. Configure local environment (NEVER commit .env or real keys)
Copy-Item .env.example .env
# Edit .env locally to set GEMINI_API_KEY=... for live Gemini runs

# 3. Verify Gemini Interactions API connectivity (requires GEMINI_API_KEY)
.venv\Scripts\python.exe -m backend.gemini.smoke_test

# 4. Run full backend test suite
.venv\Scripts\python.exe -m pytest -v

# 5. Build and test frontend
Set-Location frontend
npm ci
npm run typecheck
npm test
npm run build
Set-Location ..

# 6. Launch same-origin FastAPI + built SPA server (http://127.0.0.1:8080)
.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8080

# 7. Reproduce live A/B/C/D evaluation benchmark (requires GEMINI_API_KEY)
.venv\Scripts\python.exe -m eval.runner --systems A,B,C,D --workers 6 --output-dir eval/results
```

---

## 7. Docker & Google Cloud Run Deployment Guide

Detailed container notes, Playwright verification steps, persistence limitations, and exact IAM-gated deploy commands are documented in [`deploy/README-cloudrun.md`](deploy/README-cloudrun.md) and [`deploy/cloudrun-service.yaml`](deploy/cloudrun-service.yaml).

### Local Host Tooling Verification (Observed Honestly)
- **Docker CLI & Linux Engine Daemon**: Installed and active (`Docker version 29.7.2, build a7dcaa6`, `ServerVersion=29.7.2`, `OSType=linux`, `Arch=x86_64`).
- **Google Cloud CLI (`gcloud`)**: **Not installed** on this workstation (`Get-Command gcloud` not found).
- **Public Deployment Status**: **Not executed** (intentionally gated on explicit user authorization, IAM/IAP auth, and VPC egress controls).

### Local Single-Container Verification
```powershell
docker build -t crashlab-ai-v3:local .
docker run --rm -p 127.0.0.1:8080:8080 --env-file .env crashlab-ai-v3:local
# Health probe:
curl.exe -fsS http://127.0.0.1:8080/api/health
```

### Cloud Run Specification Highlights & Persistence Caveat
- **Container Spec**: Multi-stage Node 22 + `python:3.13-slim` + `python -m playwright install --with-deps chromium`, non-root user `crashlab`, `PORT=8080`, `--workers 1 --limit-concurrency 20 --no-server-header`.
- **Cloud Run YAML**: `minScale: 0`, `maxScale: 2`, `containerConcurrency: 10`, `memory: 2Gi`, `cpu: 2`, `timeoutSeconds: 180`, `gen2` execution environment, `/api/health` startup & liveness probes, and `GEMINI_API_KEY` injected via Google Cloud Secret Manager (`secretKeyRef`).
- **Ephemeral Filesystem Warning**: Cloud Run's `/app/data` filesystem is ephemeral RAM-backed tmpfs — SQLite rows, acquired PDFs, and rendered PNGs reset on scale-to-zero and do not sync across replicas (`maxScale: 2`). Multi-replica production requires **Cloud SQL (PostgreSQL)**, **Google Cloud Storage (GCS)** with object lifecycle rules, **Memorystore (Redis)** or Cloud Armor for distributed rate limiting, and **Direct VPC Egress + Cloud NAT / allowlist proxy**.

---

## 8. Verified Public Source Attribution

All 8 official documents registered in `data/registry.db` (`provenance="live_official_fetch"`) and used in `eval/dataset/benchmark_v1.json`:

| Issuer / Regulator | Document | Pages | SHA-256 | Official Public Source |
|---|---|---:|---|---|
| **HDFC Bank** | Personal Credit Cards Master MITC | 50 | `b8e7729995fceb38deebc91b7a4338ff2949dea2a2149ef6ae18ba0c35b7b096` | `https://www.hdfc.bank.in/content/dam/hdfcbankpws/in/en/personal-banking/discover-products/cards/credit-cards/personal-mitc/mitc-in-english.pdf` |
| **HDFC Bank** | Millennia Credit Card T&C v1 (25 Apr 2025) | 6 | `202eadf928fe3caafacd1314a300b71ac09f59d73e462a4ea74345edadbb517c` | `https://www.hdfc.bank.in/content/dam/hdfcbankpws/in/en/personal-banking/discover-products/cards/credit-cards/millennia-credit-card/pdf/millennia-tnc-25th%20apr%2725.pdf` |
| **HDFC Bank** | Millennia Credit Card T&C v2 (20 Jul 2026) | 6 | `ce5f2a1bfb3fb3fda52c214c1c49df243c60b24b1a5c0cdb1db62bde26de4d76` | `https://www.hdfc.bank.in/content/dam/hdfcbankpws/in/en/personal-banking/discover-products/cards/credit-cards/millennia-credit-card/pdf/millennia-tnc-20th-jul26.pdf` |
| **ICICI Bank** | ICICI Credit Cards Master MITC | 53 | `036ce3493aad93da7721240dd8967ebe2d64d2afa776a03636028ddeb29b776b` | `https://www.icici.bank.in/content/dam/icicibank/india/managed-assets/revamp-page-images/docs/pdf/mitc_cc.pdf` |
| **SBI Card** | Key Fact Statement (KFS) | 9 | `77bbcbd6703c5dfa8d729fdca72122f78b7b54bd7af517fdc9e904d820118bfa` | `https://www.sbicard.com/sbi-card-en/assets/docs/pdf/kfs/key-fact-statement.pdf` |
| **SBI Card** | Master MITC in English | 60 | `969c162577a93eb160caab93d0abb3145dc59e6621984b2df6f2d38c157017ea` | `https://www.sbicard.com/lscs/v1/rsvnlt/nodeid/14925042140218108933` |
| **Reserve Bank of India** | Master Direction – Credit Card & Debit Card (2022) | 35 | `a409ce642141f869a9876f6d8a96f9003f2fa331c6a66ab086abc14336ec19e7` | `https://rbidocs.rbi.org.in/rdocs/notification/PDFs/92MDCREDITDEBITCARDC423AFFB5E7945149C95CDD2F71E9158.PDF` |
| **Reserve Bank of India** | Amendment Circular `RBI/2023-24/132` (Mar 7, 2024, `Id=12620`) | 11 | `8fe52ba6bf1ddee5e0f720703132b8d33944ce8f36193705a408c0b202c46e46` | `https://rbidocs.rbi.org.in/rdocs/notification/PDFs/CIRCULARAMENDMENTTOMDA5CCCE00D45C4B6E8990BCEEE5810A87.PDF` |

---

## 9. Limitations & Roadmap

### Key Known Limitations (See [`docs/05-known-limitations.md`](docs/05-known-limitations.md))
- **Coverage vs. Precision Tradeoff**: Strict verbatim quote verification and flat same-type conflict checks currently over-abstain on 9/19 answerable real-PDF benchmark cases (multi-variant master MITCs and broken ToUnicode font CMaps) to guarantee `0%` FPR and `100%` conditional accuracy.
- **No Built-In Auth / Single-Process SQLite**: Local research workstation mode has no user accounts; Cloud Run deployments must add IAM/IAP, Cloud SQL, GCS, Redis, and VPC egress firewalling.
- **Playwright Residual Internal-DNS Surface**: Direct PDFs use DNS-pinned HTTPX; Playwright mitigates SSRF via `context.route` + post-response `server_addr()`, while network-layer VPC egress firewalling closes Chromium's internal socket DNS surface in cloud production.
- **Textual Grounding ≠ Full Semantic Proof**: Deterministic quotation & table-row verification proves textual grounding, not full legal entailment across complex cross-referenced footnotes.

### Roadmap
1. **Variant-Scoped Conflict Keys**: Key verifier conflict detection on `(product_scope, sub_kind, effective_window)` to recover recall on multi-variant master MITCs without allowing contradictory clauses.
2. **Multimodal Page-Image / OCR Verification Fallback**: Cross-verify clauses on real bank PDFs with broken ToUnicode font CMaps (e.g., ICICI MITC Page 14, SBI KFS tables) against rendered page crops.
3. **Table-Footer Date Propagation**: Propagate `w.e.f.` table footnotes into compiled rule applicability windows.
4. **Cloud Production Infrastructure**: Cloud SQL (PostgreSQL), GCS artifact store with lifecycle TTLs, Redis/Cloud Armor rate limiting, IAP/OIDC auth, and VPC egress allowlist proxy.

---

## 10. Documentation Index

- [01 — Product Specification](docs/01-product-spec.md)
- [02 — System Architecture](docs/02-architecture.md)
- [03 — Threat Model](docs/03-threat-model.md)
- [04 — Milestones & Acceptance Criteria](docs/04-milestones-and-acceptance.md)
- [05 — Known Limitations](docs/05-known-limitations.md)
- [06 — Evaluation Methodology & Measured Results](docs/06-evaluation-methodology.md)
- [07 — Security & Financial Reliability Release-Readiness Audit](docs/07-release-readiness-audit.md)
- [Google Cloud Run Deployment Runbook](deploy/README-cloudrun.md) & [Service YAML](deploy/cloudrun-service.yaml)
