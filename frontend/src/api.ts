import type {
  AcquisitionResponse,
  BinLookupResponse,
  ChargeType,
  ChargeTypeSchemaResponse,
  ChargeVerificationRequest,
  ChargeVerificationResponse,
  ChargeVerifierPreset,
  CompilationReport,
  ContractDiffResponse,
  ContractTimelineResponse,
  ContractVersionMatchRequest,
  ContractVersionMatchResult,
  DocumentRecord,
  DossierExportRequest,
  EvaluationCasesResponse,
  EvaluationDatasetInfo,
  EvaluationLatestResponse,
  HealthResponse,
  IntakeParseResponse,
  LiveSideBySideRequest,
  LiveSideBySideResponse,
  PageEvidence,
  ProductCatalogEntry,
  RbiRulesRegistryResponse,
  RegulatoryAssessmentRequest,
  RegulatoryAssessmentResponse,
  RepaymentSimulationRequest,
  RepaymentSimulationResponse,
  SimulatorRequest,
  SimulatorResponse,
} from "./types";

async function parseError(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as {
      detail?: string | Array<{ msg?: string; loc?: Array<string | number> }>;
    };
    if (typeof body?.detail === "string") return body.detail;
    if (Array.isArray(body?.detail)) {
      return body.detail
        .map((item) => `${(item.loc ?? []).join(".")}: ${item.msg ?? "invalid"}`)
        .join("; ");
    }
  } catch {
    // fallback below
  }
  return `HTTP ${res.status} ${res.statusText}`;
}

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    throw new Error(await parseError(res));
  }
  return (await res.json()) as T;
}

// --- Core Health, Registry & Compiler ---

export function fetchHealth(): Promise<HealthResponse> {
  return fetchJson<HealthResponse>("/api/health");
}

export function fetchDocuments(): Promise<DocumentRecord[]> {
  return fetchJson<DocumentRecord[]>("/api/registry/documents");
}

export function fetchDocumentPages(documentId: string): Promise<PageEvidence[]> {
  return fetchJson<PageEvidence[]>(
    `/api/registry/documents/${encodeURIComponent(documentId)}/pages`,
  );
}

export function getPageImageUrl(documentId: string, pageNumber: number): string {
  return `/api/registry/documents/${encodeURIComponent(documentId)}/pages/${pageNumber}/image`;
}

export function getPageCropUrl(
  documentId: string,
  pageNumber: number,
  options: {
    quote?: string;
    tableIndex?: number;
    bbox?: [number, number, number, number] | null;
  },
): string {
  const qs = new URLSearchParams();
  if (options.bbox && options.bbox.length === 4) {
    qs.set("bbox", options.bbox.map((v) => v.toFixed(2)).join(","));
  } else if (options.tableIndex !== undefined) {
    qs.set("table_index", String(options.tableIndex));
  } else if (options.quote) {
    qs.set("quote", options.quote.slice(0, 400));
  }
  return `/api/registry/documents/${encodeURIComponent(documentId)}/pages/${pageNumber}/crop?${qs.toString()}`;
}

export function fetchReports(documentId?: string): Promise<CompilationReport[]> {
  const qs = documentId ? `?document_id=${encodeURIComponent(documentId)}` : "";
  return fetchJson<CompilationReport[]>(`/api/compiler/reports${qs}`);
}

export function acquireFromUrl(payload: {
  url: string;
  issuer: string;
  product_name: string;
  variant?: string;
  document_kind: string;
  prefer_playwright: boolean;
  follow_first_pdf_link: boolean;
}): Promise<AcquisitionResponse> {
  return fetchJson<AcquisitionResponse>("/api/registry/acquire", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function uploadPublicPdf(formData: FormData): Promise<AcquisitionResponse> {
  return fetchJson<AcquisitionResponse>("/api/registry/upload", {
    method: "POST",
    body: formData,
  });
}

export function runLiveExtraction(documentId: string): Promise<CompilationReport> {
  return fetchJson<CompilationReport>("/api/compiler/extract", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ document_id: documentId }),
  });
}

// --- Charge Verifier ---

export function fetchVerifierPresets(): Promise<ChargeVerifierPreset[]> {
  return fetchJson<ChargeVerifierPreset[]>("/api/charge-verifier/presets");
}

export function fetchChargeTypeSchemas(): Promise<ChargeTypeSchemaResponse[]> {
  return fetchJson<ChargeTypeSchemaResponse[]>("/api/charge-verifier/schema");
}

export function fetchChargeTypeSchema(chargeType: ChargeType): Promise<ChargeTypeSchemaResponse> {
  return fetchJson<ChargeTypeSchemaResponse>(
    `/api/charge-verifier/schema/${encodeURIComponent(chargeType)}`,
  );
}

export function identifyCardBin(bin: string): Promise<BinLookupResponse> {
  return fetchJson<BinLookupResponse>("/api/cards/identify-bin", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ bin }),
  });
}

export function verifyCharge(
  payload: ChargeVerificationRequest,
): Promise<ChargeVerificationResponse> {
  return fetchJson<ChargeVerificationResponse>("/api/charge-verifier/verify", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function parseChargeIntake(params: {
  alertText?: string;
  screenshot?: File | null;
}): Promise<IntakeParseResponse> {
  const fd = new FormData();
  if (params.alertText && params.alertText.trim()) {
    fd.append("alert_text", params.alertText.trim());
  }
  if (params.screenshot) {
    fd.append("screenshot", params.screenshot);
  }
  return fetchJson<IntakeParseResponse>("/api/charge-verifier/parse-intake", {
    method: "POST",
    body: fd,
  });
}

export async function exportForensicDossierPdf(
  payload: DossierExportRequest,
): Promise<{ blob: Blob; filename: string }> {
  const res = await fetch("/api/charge-verifier/export-dossier", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(await parseError(res));
  }
  const blob = await res.blob();
  const disposition = res.headers.get("content-disposition") ?? "";
  const match = disposition.match(/filename="?([^";]+)"?/i);
  const safeId = (payload.verification_id ?? payload.verification?.verification_id ?? "report")
    .replace(/[^A-Za-z0-9_-]/g, "")
    .slice(0, 64);
  const filename = match?.[1] ?? `crashlab-forensic-dossier-${safeId || "report"}.pdf`;
  return { blob, filename };
}

// --- Financial Crash Simulator ---

export function runSimulator(
  payload: SimulatorRequest,
  signal?: AbortSignal,
): Promise<SimulatorResponse> {
  return fetchJson<SimulatorResponse>("/api/simulator/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
}

export function runRepaymentSimulation(
  payload: RepaymentSimulationRequest,
  signal?: AbortSignal,
): Promise<RepaymentSimulationResponse> {
  return fetchJson<RepaymentSimulationResponse>("/api/simulator/repayment", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
}

// --- Contract Time Machine ---

export function fetchProducts(): Promise<ProductCatalogEntry[]> {
  return fetchJson<ProductCatalogEntry[]>("/api/time-machine/products");
}

export function fetchProductTimeline(productId: string): Promise<ContractTimelineResponse> {
  return fetchJson<ContractTimelineResponse>(
    `/api/time-machine/timeline?product_id=${encodeURIComponent(productId)}`,
  );
}

export function fetchContractDiff(
  beforeDocumentId: string,
  afterDocumentId: string,
): Promise<ContractDiffResponse> {
  const qs = new URLSearchParams({
    before_document_id: beforeDocumentId,
    after_document_id: afterDocumentId,
  });
  return fetchJson<ContractDiffResponse>(`/api/time-machine/diff?${qs.toString()}`);
}

export function matchContractVersion(
  payload: ContractVersionMatchRequest,
): Promise<ContractVersionMatchResult> {
  return fetchJson<ContractVersionMatchResult>("/api/time-machine/match", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

// --- Curated RBI Regulatory Registry & Assessment ---

export function fetchRegulatoryRules(chargeType?: ChargeType): Promise<RbiRulesRegistryResponse> {
  const qs = chargeType ? `?charge_type=${encodeURIComponent(chargeType)}` : "";
  return fetchJson<RbiRulesRegistryResponse>(`/api/regulatory/rules${qs}`);
}

export function assessRegulatoryScenario(
  payload: RegulatoryAssessmentRequest,
): Promise<RegulatoryAssessmentResponse> {
  return fetchJson<RegulatoryAssessmentResponse>("/api/regulatory/assess", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

// --- AI Evaluation Lab ---

export function fetchEvaluationLatest(): Promise<EvaluationLatestResponse> {
  return fetchJson<EvaluationLatestResponse>("/api/evaluation/latest");
}

export function fetchEvaluationCases(params?: {
  system?: string;
  split?: string;
  outcome?: string;
  category?: string;
}): Promise<EvaluationCasesResponse> {
  const qs = new URLSearchParams();
  if (params?.system) qs.set("system", params.system);
  if (params?.split) qs.set("split", params.split);
  if (params?.outcome) qs.set("outcome", params.outcome);
  if (params?.category) qs.set("category", params.category);
  const query = qs.toString() ? `?${qs.toString()}` : "";
  return fetchJson<EvaluationCasesResponse>(`/api/evaluation/cases${query}`);
}

export function fetchEvaluationDataset(): Promise<EvaluationDatasetInfo> {
  return fetchJson<EvaluationDatasetInfo>("/api/evaluation/dataset");
}

export function fetchLatestSideBySide(): Promise<LiveSideBySideResponse> {
  return fetchJson<LiveSideBySideResponse>("/api/evaluation/side-by-side/latest");
}

export function runLiveSideBySide(
  payload: LiveSideBySideRequest,
): Promise<LiveSideBySideResponse> {
  return fetchJson<LiveSideBySideResponse>("/api/evaluation/run-live", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}
