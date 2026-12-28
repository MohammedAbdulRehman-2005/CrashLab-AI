# CrashLab AI v3 — Product Specification

## 1. Purpose & Vision

CrashLab AI v3 is an **evidence-grounded financial contract intelligence and verification platform** focused on Indian credit card contracts (Most Important Terms & Conditions / MITC, Key Fact Statements / KFS, Schedules of Charges, and revision notices).

It serves three audiences:
1. **Google Gemini 4 Sprint demonstration** — showcasing reliable structured extraction with the Google Gen AI Interactions API (`gemini-helium` and `gemini-4-carbon`) paired with deterministic financial execution.
2. **Professional AI engineering portfolio** — demonstrating SSRF-hardened acquisition, typed compiler IR, evidence traceability, and zero-trust LLM boundaries.
3. **Reproducible AI research & MS in AI applications** — separating measured extraction accuracy from illustrative demos and comparing compiled-rule execution against direct LLM calculation baselines.

## 2. Scope — Initial Sprint (Prompt 1 & Prompt 2)

### In Scope
- **Contract Registry** for a small verified set of Indian credit card issuers (`HDFC Bank`, `SBI Card`, `ICICI Bank`, `Axis Bank`) using official public documents and user-uploaded public PDFs.
- **Evidence Acquisition** via SSRF-guarded Playwright (JS-rendered issuer pages & link discovery) + DNS-pinned HTTPX fallback + safe local PDF upload, with full page-level text extraction, table extraction, and PNG page rendering.
- **Financial Contract Compiler** producing strictly typed Pydantic v2 rule schemas (joining/renewal fees, waiver conditions, late fee slabs, interest rates & methodology, Minimum Amount Due, cash advance charges, forex markup, cashback limits/exclusions, GST/taxes, and document applicability/effective dates).
- **Evidence Verification** distinguishing exact/normalized textual quotation matching, table row/column verification, structural/unit/slab/conflict validation, and semantic entailment status.
- **Deterministic Rule Interpreter** executing only verified rules using Python `Decimal` and a closed condition AST (no arbitrary code execution).
- **Explicit Abstention** when information is missing, dates are unestablished, rules are unverified/conflicting, or inputs are incomplete.

### Explicitly Out of Scope (Requires Approval)
- Automated banking logins, scraping behind authentication, or fetching customer statements.
- Ingestion or storage of full PAN/card numbers, CVV, expiry dates, OTPs, or banking passwords.
- Definitive legal advice, regulatory violation allegations, or automated dispute submission.
- Arbitrary execution of AI-generated Python, JavaScript, SQL, or shell expressions.
- Public Cloud Run deployment without explicit user sign-off.
- Unrelated product features (chatbots, card recommendation engines, social feeds, payments).

## 3. Non-Negotiable Product Invariants

1. **Zero Fabrication**: No invented rates, fees, dates, citations, AI responses, or benchmark metrics.
2. **Strict Privacy**: No PII/PCI credentials (card numbers, CVV, expiry, bank logins). Stateless Gemini requests (`store=False`).
3. **Evidence Traceability**: Every accepted rule links to `document_id`, SHA-256 hash, `page_number`, verbatim/normalized `source_quote`, and optional `table_ref`.
4. **Decimal Precision**: All monetary and percentage computations use `decimal.Decimal` with explicit rounding (`ROUND_HALF_UP`, 2 dp for INR/paise).
5. **Measured vs. Illustrative Separation**: Fixtures are tagged `test_fixture` / `verified_reference_fixture`; live model outputs are tagged `live_gemini_extracted`; simulated mock unit tests are tagged `mock_unit_test` and never reported as live accuracy.
6. **Abstention by Default**: Missing effective dates, unverified rules, missing input parameters, or conflicting clauses produce `status="abstain"` with structured reasons.
7. **No Hidden Hardcoded Fallbacks**: If live Gemini extraction is unavailable (e.g., missing API key or API error), the system returns a clear error / unavailable status rather than substituting hardcoded bank fees.

## 4. Target Users & Primary Workflows

1. **Acquire & Register**: Supply an allowlisted official issuer URL (product page, MITC portal, or PDF) or upload a public contractual PDF. System validates security boundaries, captures SHA-256 hash, extracts text/tables/page PNGs, and discovers related MITC/SOC/revision notice links.
2. **Extract Structured Rules**: Invoke the Gemini Interactions API (`gemini-helium` default) with the PDF/evidence and strict JSON Schema (`response_format`). Untrusted content is strictly delimited.
3. **Verify & Compile**: Run deterministic textual, table-association, unit, slab, date-consistency, and conflict checks. Inspect verified vs. unverified vs. rejected rules side by side with source evidence.
4. **Simulate / Verify Deterministically**: Evaluate a scenario against compiled verified rules using the Python `Decimal` interpreter, returning exact rupee breakdowns, GST calculations, and audit trace—or abstaining with exact missing requirements.
