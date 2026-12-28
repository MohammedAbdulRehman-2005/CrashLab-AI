# CrashLab AI v3 — Google Cloud Run & Docker Release Guide

> [!CAUTION]
> **Authorization Gate**: Do **not** deploy CrashLab AI v3 to a public Cloud Run URL without explicit owner authorization, authentication/IAM protection (`--no-allow-unauthenticated` or Identity-Aware Proxy), budget alerts, and outbound VPC egress controls.

---

## 1. Observed Local Host Tooling Status

Recorded honestly on the local engineering workstation (`Windows`, verified via CLI probes):

| Tool | Observed Status | Exact Detail |
|---|---|---|
| Docker CLI & Daemon | **Available & Running** | `Docker version 29.7.2, build a7dcaa6` — Linux engine daemon active (`ServerVersion=29.7.2`, `OSType=linux`, `Arch=x86_64`) |
| Google Cloud SDK (`gcloud`) | **Not Installed** | `Get-Command gcloud` returned not found; no cloud project authenticated or deployed from this host |
| Public Cloud Run Deployment | **Not Executed** | Intentionally withheld pending explicit user authorization and `gcloud` setup |

---

## 2. Container Architecture & Playwright Chromium Notes

The single-container multi-stage [`Dockerfile`](../Dockerfile) packages both the FastAPI backend and the built React/Vite SPA under one origin:

1. **Stage 1 (`node:22-bookworm-slim`)**: Runs `npm ci` and `npm run build`, producing static assets in `frontend/dist/`.
2. **Stage 2 (`python:3.13-slim`)**:
   - Installs `ca-certificates`, `curl`, and `libatomic1` (required by `playwright >= 1.66`'s bundled Node driver on slim Debian before `playwright install --with-deps` executes).
   - Installs Python dependencies from `pyproject.toml`.
   - Installs headless Chromium and required OS shared libraries via `python -m playwright install --with-deps chromium` into `/ms-playwright`.
   - Runs as a dedicated non-root system user (`crashlab`).
   - Serves FastAPI + same-origin SPA on `${PORT:-8080}` using Uvicorn with `--workers 1`, `--limit-concurrency 20`, `--timeout-keep-alive 30`, and `--no-server-header`.
   - Exposes Docker `HEALTHCHECK` against `http://127.0.0.1:${PORT:-8080}/api/health`.
   - `.dockerignore` excludes `.env`, `.venv`, `node_modules`, and local SQLite/PDF artifacts so secrets never enter the build context.

### Playwright on Cloud Run Verification Notes
- **Execution Environment**: `deploy/cloudrun-service.yaml` specifies `run.googleapis.com/execution-environment: gen2` for full Linux syscall compatibility with Chromium.
- **Memory & CPU Budget**: Headless Chromium + PyMuPDF PNG rendering + FastAPI requires at least **`memory: 2Gi`** and **`cpu: 2`**. Lower memory limits (`512Mi` / `1Gi`) risk OOM kills when rendering multi-page PDFs or loading JS-heavy issuer portals.
- **Chromium Flags**: `backend/acquisition/playwright_fetcher.py` passes `--no-sandbox`, `--disable-dev-shm-usage`, `--disable-gpu`, `--disable-extensions`, and `--disable-background-networking` to operate safely within unprivileged Cloud Run sandboxes where `/dev/shm` is constrained.
- **Verification Command (Local Container Test)**:
  ```powershell
  docker build -t crashlab-ai-v3:local .
  docker run --rm -p 127.0.0.1:8080:8080 --env-file .env crashlab-ai-v3:local
  # In a second terminal:
  curl.exe -fsS http://127.0.0.1:8080/api/health
  ```
- **Alternative Base Image Note**: If Debian apt mirror drift ever affects `python -m playwright install --with-deps chromium`, Microsoft's official `mcr.microsoft.com/playwright/python` image (aligned with the pinned `playwright` version in `pyproject.toml`) is a drop-in alternative (currently ships Python 3.12).

---

## 3. Cloud Run Specification Summary ([`cloudrun-service.yaml`](./cloudrun-service.yaml))

| Setting | Value | Rationale |
|---|---|---|
| `minScale` | `0` | Scale to zero when idle to minimize cost |
| `maxScale` | `2` | Cap spend & blast radius (use `1` if relying on local ephemeral SQLite) |
| `containerConcurrency` | `10` | Prevent Playwright/PyMuPDF memory spikes |
| `CRASHLAB_MAX_CONCURRENT_EXPENSIVE` | `4` | Reserve 6 slots for `/api/health`, static SPA assets, and fast reads |
| `memory` / `cpu` | `2Gi` / `2` | Sufficient for headless Chromium + 144 DPI PDF rendering |
| `timeoutSeconds` | `180` | Covers bounded Playwright discovery + Gemini structured extraction (`120s`) |
| `GEMINI_API_KEY` | Secret Manager (`crashlab-gemini-api-key:latest`) | Zero secrets baked into image or YAML |
| `GEMINI_STORE_INTERACTIONS` | `false` | Stateless Gemini Interactions API mode |
| `CRASHLAB_TRUST_PROXY_HEADERS` | `true` | Enables `X-Forwarded-For` per-client IP rate limiting behind Google Frontend |

---

## 4. Ephemeral Filesystem & SQLite Persistence Limitations (Read Carefully!)

> [!WARNING]
> **Cloud Run's `/app/data` filesystem is ephemeral in-memory storage (tmpfs).**

1. **No Cross-Restart Persistence**: Any acquired PDFs (`data/documents/`), rendered PNGs (`data/pages/`), ephemeral reports (`data/reports/`), and SQLite database rows (`data/registry.db`) are **erased** whenever the container scales to zero (`minScale: 0`), crashes, or deploys a new revision. Only bundled `eval/` artifacts persist inside the container image; CrashLab intentionally does **not** seed synthetic/fake bank contracts on startup (`ensure_demo_seed_if_empty` enforces zero synthetic fixtures). Real official issuer PDFs must be re-acquired or backed by Cloud SQL + GCS.
2. **RAM Sharing**: Files written to `/app/data` consume the container's `2Gi` memory limit alongside Python and Chromium. Short cache TTLs (`CRASHLAB_TMP_TTL_HOURS=12`, `CRASHLAB_PAGE_CACHE_TTL_HOURS=24`) and the 15 MiB PDF cap mitigate RAM exhaustion, but heavy upload traffic can still trigger OOMs if disk-backed storage is not configured.
3. **Multi-Replica Divergence (`maxScale: 2`)**: When Cloud Run spins up a second container instance, each instance maintains its **own isolated SQLite file** and **own in-memory sliding-window rate limiter**. A document acquired on Instance A will return `404` on Instance B!
4. **Recommended Production Migration Path**:
   - **Database**: Replace local SQLite with **Cloud SQL for PostgreSQL** (via Cloud SQL Auth Proxy / Direct VPC) for transactional multi-replica registry and compilation report storage.
   - **Binary Artifacts**: Store content-addressed PDFs (`<sha256>.pdf`), rendered page PNGs, and exported reports in a private **Google Cloud Storage (GCS)** bucket with Object Lifecycle TTL rules.
   - **Distributed Rate Limiting**: Replace in-process sliding windows with **Memorystore for Redis** (or Cloud Armor WAF edge rate limiting).
   - **Outbound Egress Firewall**: Attach a **Serverless VPC Access Connector / Direct VPC Egress** routed through **Cloud NAT + egress firewall or Squid allowlist proxy** so even Chromium's internal DNS resolution cannot reach internal VPC or metadata CIDRs.

---

## 5. Exact Deployment Commands (Gated on Explicit Authorization)

Run the following steps **only after** installing `gcloud`, authenticating to an authorized GCP project, and confirming auth/ingress policy:

```bash
# 0. Set target project and region
export PROJECT_ID="your-authorized-gcp-project"
export REGION="asia-south1"          # Mumbai region (lowest latency for Indian issuer portals)
export IMAGE_TAG="$(git rev-parse --short HEAD)"
export IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/crashlab/crashlab-ai-v3:${IMAGE_TAG}"

# 1. Enable required Google Cloud APIs
gcloud services enable \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
  cloudbuild.googleapis.com \
  --project="${PROJECT_ID}"

# 2. Create Artifact Registry repository (one-time)
gcloud artifacts repositories create crashlab \
  --repository-format=docker \
  --location="${REGION}" \
  --description="CrashLab AI v3 container images" \
  --project="${PROJECT_ID}"

# 3. Create dedicated least-privilege runtime service account (one-time)
gcloud iam service-accounts create crashlab-runner \
  --display-name="CrashLab AI v3 Cloud Run Runtime" \
  --project="${PROJECT_ID}"

# 4. Store GEMINI_API_KEY in Secret Manager (prompted interactively — never echo into shell history)
gcloud secrets create crashlab-gemini-api-key \
  --replication-policy="automatic" \
  --project="${PROJECT_ID}"
# Pipe secret safely from a local secure prompt or file you immediately shred:
# printf '%s' "$GEMINI_API_KEY" | gcloud secrets versions add crashlab-gemini-api-key --data-file=- --project="${PROJECT_ID}"

gcloud secrets add-iam-policy-binding crashlab-gemini-api-key \
  --member="serviceAccount:crashlab-runner@${PROJECT_ID}.iam.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor" \
  --project="${PROJECT_ID}"

# 5. Build and push container image via Cloud Build (or local Docker)
gcloud builds submit --tag "${IMAGE_URI}" --project="${PROJECT_ID}" .

# 6. Render placeholders in deploy/cloudrun-service.yaml and deploy
sed \
  -e "s/PROJECT_ID/${PROJECT_ID}/g" \
  -e "s/REGION/${REGION}/g" \
  -e "s/IMAGE_TAG/${IMAGE_TAG}/g" \
  deploy/cloudrun-service.yaml > /tmp/crashlab-service.rendered.yaml

gcloud run services replace /tmp/crashlab-service.rendered.yaml \
  --region="${REGION}" \
  --project="${PROJECT_ID}"

# 7. KEEP AUTHENTICATED BY DEFAULT (do NOT grant allUsers unless explicitly approved!)
# Grant access only to authorized reviewers:
# gcloud run services add-iam-policy-binding crashlab-ai-v3 \
#   --region="${REGION}" \
#   --project="${PROJECT_ID}" \
#   --member="user:reviewer@example.com" \
#   --role="roles/run.invoker"
```
