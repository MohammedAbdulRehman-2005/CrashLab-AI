# CrashLab AI v3 — System Architecture

## 1. High-Level Data Flow

```mermaid
flowchart LR
    U["User / Evaluator"] --> UI["React + Vite + TypeScript UI"]
    UI --> API["FastAPI Backend (/api/*)"]

    API --> ACQ["Evidence Acquisition Service"]
    ACQ --> UG["URL / DNS / IP Guard"]
    UG --> PW["Playwright Fetcher (JS Pages & Discovery)"]
    UG --> HX["DNS-Pinned HTTPX Fetcher (PDFs & Fallback)"]
    API --> UP["Public PDF Upload"]
    UP --> FG["File Safety Guard"]
    HX --> FG
    PW --> FG

    FG --> PDF["PDF Processor (PyMuPDF + pdfplumber + pypdf)"]
    PDF --> REG["Contract Registry (SQLite + Local Blob Store)"]

    REG --> EXT["Gemini Interactions Extractor (gemini-helium / gemini-4-carbon)"]
    EXT --> VER["Evidence Verifier (Textual + Table + Structural + Conflict)"]
    VER --> IR["Compiled Rule Store (Typed Pydantic DSL)"]
    IR --> INT["Deterministic Decimal Interpreter (Closed AST)"]
    INT --> API
```

## 2. Verified Technology Stack (December 2026)

| Layer | Technology | Verified Version / Contract |
|---|---|---|
| LLM SDK | `google-genai` | `>= 3.12.0` (Interactions API stable on `v1`) |
| Primary Model | `gemini-helium` | Configurable (`GEMINI_MODEL_PRIMARY`); fast structured extraction |
| Reasoning Model | `gemini-4-carbon` | Configurable (`GEMINI_MODEL_REASONING`); reserved for hard semantic audit / evaluation |
| Backend API | `fastapi` + `uvicorn` | `0.169.x` / `0.58.x`, Python 3.13 |
| Validation / IR | `pydantic` v2 + `pydantic-settings` | `2.14.x` / `2.16.x`, strict `extra="forbid"`, `Decimal` strings |
| Browser Acquisition | `playwright` | `1.66.x` (Chromium headless, request interception) |
| HTTP Acquisition | `httpx` | `0.29.x` (manual redirects, DNS-pinned HTTPS transport) |
| PDF Processing | `pymupdf` + `pdfplumber` + `pypdf` | Text/PNG rendering (`pymupdf`), table row/col extraction (`pdfplumber`), structural safety checks (`pypdf`) |
| Frontend | React + Vite + TypeScript + Tailwind CSS v4 | Built into `frontend/dist` and served by FastAPI in production |
| Testing | `pytest` + `pytest-asyncio` | Offline unit/security/compiler tests + gated live tests |
| Containerization | Multi-stage single-container Docker | Stage 1: Node build -> Stage 2: `python:3.13-slim` + Playwright Chromium (non-root user, Cloud Run `PORT=8080`) |

## 3. Gemini Interactions API Contract (Verified via Official Docs)

- **Endpoint / SDK**: `genai.Client(http_options={"api_version": "v1"})` → `client.interactions.create(...)`
- **Structured Output (May 2026 Schema)**: `response_mime_type` is deprecated/removed; CrashLab uses:
  ```python
  response_format={
      "type": "text",
      "mime_type": "application/json",
      "schema": schema_dict,
  }
  ```
- **Response Parsing**: Reads `interaction.output_text` and validates via Pydantic `model_validate_json()`.
- **Privacy**: Defaults to `store=False` so contractual uploads are not retained server-side by default.
- **PDF Input**: Passes verified PDF bytes inline via `{"type": "document", "data": base64_str, "mime_type": "application/pdf"}` (bounded to `<= 15 MB` and `<= 60` pages), paired with structured page/table context when helpful.
- **Note on SDK Model Enum**: `google-genai` upstream `Model` union includes `UnrecognizedStr`, allowing `gemini-helium` to be passed cleanly. `gemini-4-carbon` and `gemini-4-hydrogen` are explicitly enumerated in the typed literal.

## 4. Key Architectural Decisions

1. **Single-Container Deployment Shape**: In production Docker, FastAPI serves both `/api/*` and the compiled Vite SPA (`frontend/dist`). This eliminates CORS complexity on Cloud Run, reduces cold-start operational surface, and keeps secrets strictly server-side.
2. **Playwright Only Where Needed, HTTPX DNS-Pinned for PDFs**:
   - Direct `.pdf` URLs use DNS-pinned HTTPX first (strongest DNS rebinding defense).
   - HTML issuer portals use Playwright (with request interception and allowlist checks) to render dynamic content and discover official MITC/SOC/revision PDF links; discovered PDFs are then downloaded via DNS-pinned HTTPX.
   - If Playwright is disabled or fails to initialize, acquisition falls back cleanly to HTTPX HTML fetch + link discovery.
3. **Closed Financial DSL vs. Code Generation**: The LLM outputs declarative JSON constrained to typed Pydantic schemas. Conditions use a finite AST (`AllOf`, `AnyOf`, `Not`, `MetricComparison`). Arithmetic is executed solely by vetted Python `Decimal` handlers.
4. **Separation of Verification Layers**:
   - `textual_match_status`: Exact / normalized substring match + page match + char offsets.
   - `table_match_status`: Row-level cell co-occurrence verification in `pdfplumber` tables.
   - `structural_status`: Unit validity, sorted non-overlapping slabs, sensible bounds, date ordering, injection checks.
   - `conflict_status`: Cross-rule overlap detection on `(product_variant, rule_type, effective_window)`.
   - `semantic_status`: Explicitly labeled `not_performed` until an independent entailment verifier / human reviewer runs.
5. **SQLite Registry with File-Backed Artifacts**: Lightweight, zero-daemon persistence (`data/registry.db`, `data/documents/<sha256>.pdf`, `data/pages/<doc_id>/page_NNN.png`) suitable for local dev, reproducible research snapshots, and single-instance Sprint demos. (Multi-replica Cloud Run would swap to Cloud SQL + GCS in a future milestone.)
