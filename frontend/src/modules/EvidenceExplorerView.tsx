import { type FormEvent, useEffect, useMemo, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Cpu,
  ExternalLink,
  FileSearch,
  FileText,
  GlobeLock,
  Image as ImageIcon,
  Layers,
  ShieldCheck,
  Table2,
  Upload,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import {
  acquireFromUrl,
  fetchDocumentPages,
  getPageCropUrl,
  getPageImageUrl,
  runLiveExtraction,
  uploadPublicPdf,
} from "../api";
import type {
  CompilationReport,
  DiscoveredLink,
  DocumentRecord,
  EvidenceJumpTarget,
  PageEvidence,
} from "../types";
import {
  Badge,
  CopyButton,
  EmptyState,
  ErrorAlert,
  Panel,
  VerificationStatusBadge,
} from "../components/ui";
import {
  ConflictingClausesAlert,
  CroppedEvidenceImage,
} from "../components/ForensicEvidence";
import { formatDateShort, formatHumanLabel, shortHash } from "../utils/format";

interface Props {
  documents: DocumentRecord[];
  reports: CompilationReport[];
  jumpTarget?: EvidenceJumpTarget | null;
  onClearJumpTarget?: () => void;
  onRefresh: () => Promise<void>;
}

type InspectorTab = "tables" | "rules" | "text";
type ViewMode = "explorer" | "acquire";

const ZOOM_STEPS = [75, 100, 125, 150, 200];

export function EvidenceExplorerView({
  documents,
  reports,
  jumpTarget,
  onClearJumpTarget,
  onRefresh,
}: Props) {
  const [viewMode, setViewMode] = useState<ViewMode>("explorer");
  const [selectedDocId, setSelectedDocId] = useState<string>("");
  const [pages, setPages] = useState<PageEvidence[]>([]);
  const [pagesLoading, setPagesLoading] = useState(false);
  const [pagesError, setPagesError] = useState<string | null>(null);
  const [activePageNum, setActivePageNum] = useState<number>(1);
  const [zoom, setZoom] = useState<number>(100);
  const [imageError, setImageError] = useState(false);
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("rules");
  const [highlightQuote, setHighlightQuote] = useState<string | null>(null);

  // Acquisition state
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [discoveredLinks, setDiscoveredLinks] = useState<DiscoveredLink[]>([]);

  // URL acquisition form
  const [url, setUrl] = useState("");
  const [issuer, setIssuer] = useState("ICICI Bank");
  const [productName, setProductName] = useState("");
  const [variant, setVariant] = useState("");
  const [docKind, setDocKind] = useState("mitc");
  const [preferPlaywright, setPreferPlaywright] = useState(false);
  const [followFirstPdf, setFollowFirstPdf] = useState(true);

  // Upload PDF form
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadIssuer, setUploadIssuer] = useState("SBI Card");
  const [uploadProduct, setUploadProduct] = useState("");
  const [uploadKind, setUploadKind] = useState("mitc");

  // Sync external jump target
  useEffect(() => {
    if (jumpTarget?.documentId) {
      setViewMode("explorer");
      setSelectedDocId(jumpTarget.documentId);
      setActivePageNum(jumpTarget.pageNumber ?? 1);
      setHighlightQuote(jumpTarget.quote ?? null);
      if (jumpTarget.quote) {
        setInspectorTab("rules");
      }
      onClearJumpTarget?.();
    }
  }, [jumpTarget, onClearJumpTarget]);

  // Default document selection
  useEffect(() => {
    if (!selectedDocId && documents.length > 0) {
      setSelectedDocId(documents[0].document_id);
    }
  }, [documents, selectedDocId]);

  const selectedDoc = useMemo(
    () => documents.find((d) => d.document_id === selectedDocId) ?? null,
    [documents, selectedDocId],
  );

  const docReports = useMemo(
    () => reports.filter((r) => r.document_id === selectedDocId),
    [reports, selectedDocId],
  );

  // Load pages when document changes
  useEffect(() => {
    if (!selectedDocId) {
      setPages([]);
      return;
    }
    let cancelled = false;
    setPagesLoading(true);
    setPagesError(null);
    setImageError(false);

    fetchDocumentPages(selectedDocId)
      .then((data) => {
        if (cancelled) return;
        setPages(data);
        setActivePageNum((prev) => {
          if (data.length === 0) return 1;
          return prev >= 1 && prev <= data.length ? prev : data[0].page_number;
        });
      })
      .catch((err) => {
        if (cancelled) return;
        setPagesError(err instanceof Error ? err.message : String(err));
        setPages([]);
      })
      .finally(() => {
        if (!cancelled) setPagesLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [selectedDocId]);

  useEffect(() => {
    setImageError(false);
  }, [activePageNum, selectedDocId]);

  const currentPage = useMemo(
    () => pages.find((p) => p.page_number === activePageNum) ?? pages[0] ?? null,
    [pages, activePageNum],
  );

  const allDocTables = useMemo(
    () => pages.flatMap((p) => p.tables),
    [pages],
  );

  async function handleAcquireSubmit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setActionError(null);
    setActionNotice(null);
    setDiscoveredLinks([]);
    try {
      const res = await acquireFromUrl({
        url: url.trim(),
        issuer: issuer.trim(),
        product_name: productName.trim(),
        variant: variant.trim() || undefined,
        document_kind: docKind,
        prefer_playwright: preferPlaywright,
        follow_first_pdf_link: followFirstPdf,
      });
      setActionNotice(res.message);
      setDiscoveredLinks(res.discovered_links ?? []);
      await onRefresh();
      if (res.document?.document_id) {
        setSelectedDocId(res.document.document_id);
        setViewMode("explorer");
      }
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleUploadSubmit(e: FormEvent) {
    e.preventDefault();
    if (!uploadFile) {
      setActionError("Please select a public contractual PDF file to upload.");
      return;
    }
    setBusy(true);
    setActionError(null);
    setActionNotice(null);
    try {
      const fd = new FormData();
      fd.append("file", uploadFile);
      fd.append("issuer", uploadIssuer.trim());
      fd.append("product_name", uploadProduct.trim());
      fd.append("document_kind", uploadKind);
      const res = await uploadPublicPdf(fd);
      setActionNotice(`${res.message} (${res.document?.document_id ?? ""})`);
      setUploadFile(null);
      await onRefresh();
      if (res.document?.document_id) {
        setSelectedDocId(res.document.document_id);
        setViewMode("explorer");
      }
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleExtractLive(docId: string) {
    setBusy(true);
    setActionError(null);
    setActionNotice(null);
    try {
      const report = await runLiveExtraction(docId);
      setActionNotice(
        `Compiled live Gemini report ${report.report_id} (${report.model_id ?? "model"}).`,
      );
      await onRefresh();
      setInspectorTab("rules");
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  function stepZoom(direction: 1 | -1) {
    const idx = ZOOM_STEPS.indexOf(zoom);
    const nextIdx = Math.min(ZOOM_STEPS.length - 1, Math.max(0, idx + direction));
    setZoom(ZOOM_STEPS[nextIdx]);
  }

  return (
    <div className="space-y-5">
      {/* Top mode switcher */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold tracking-tight text-[#F1F5F9]">
            Evidence Explorer &amp; Acquisition
          </h2>
          <p className="text-xs text-[#94A3B8]">
            Inspect SHA-256 content-addressed PDF pages, extracted fee tables, verbatim quotes, and
            acquire official public issuer schedules.
          </p>
        </div>
        <div className="inline-flex rounded-lg border border-[#24324A] bg-[#0F1624] p-1 no-print">
          <button
            type="button"
            onClick={() => setViewMode("explorer")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
              viewMode === "explorer"
                ? "bg-sky-500/20 text-sky-300 ring-1 ring-inset ring-sky-500/40"
                : "text-[#94A3B8] hover:text-[#F1F5F9]"
            }`}
          >
            <FileSearch className="h-3.5 w-3.5" />
            Contract Inspector ({documents.length})
          </button>
          <button
            type="button"
            onClick={() => setViewMode("acquire")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
              viewMode === "acquire"
                ? "bg-sky-500/20 text-sky-300 ring-1 ring-inset ring-sky-500/40"
                : "text-[#94A3B8] hover:text-[#F1F5F9]"
            }`}
          >
            <GlobeLock className="h-3.5 w-3.5" />
            Acquire / Upload PDF
          </button>
        </div>
      </div>

      {actionError && (
        <ErrorAlert message={actionError} onDismiss={() => setActionError(null)} />
      )}
      {actionNotice && (
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-950/40 px-4 py-3 text-xs text-emerald-200">
          {actionNotice}
        </div>
      )}

      {viewMode === "acquire" ? (
        <div className="grid gap-5 lg:grid-cols-2">
          <Panel
            title="Acquire From Curated Official Issuer URL"
            subtitle="HTTPS-only · DNS-pinned HTTPX · Playwright subresource allowlist · blocks private/metadata IPs"
          >
            <form onSubmit={(e) => void handleAcquireSubmit(e)} className="space-y-4">
              <label className="block text-xs">
                <span className="font-medium text-[#F1F5F9]">Official Public HTTPS URL</span>
                <input
                  required
                  type="url"
                  placeholder="https://www.sbicard.com/.../mitc.pdf"
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                  className="mt-1.5 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-2 text-xs text-[#F1F5F9] placeholder-[#64748B] mono"
                />
              </label>

              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block text-xs">
                  <span className="font-medium text-[#F1F5F9]">Issuer</span>
                  <input
                    required
                    value={issuer}
                    onChange={(e) => setIssuer(e.target.value)}
                    className="mt-1.5 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-2 text-xs text-[#F1F5F9]"
                  />
                </label>
                <label className="block text-xs">
                  <span className="font-medium text-[#F1F5F9]">Document Kind</span>
                  <select
                    value={docKind}
                    onChange={(e) => setDocKind(e.target.value)}
                    className="mt-1.5 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-2 text-xs text-[#F1F5F9]"
                  >
                    <option value="mitc">MITC</option>
                    <option value="kfs">Key Fact Statement (KFS)</option>
                    <option value="schedule_of_charges">Schedule of Charges</option>
                    <option value="revision_notice">Revision Notice</option>
                    <option value="product_page">Product Page</option>
                  </select>
                </label>
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block text-xs">
                  <span className="font-medium text-[#F1F5F9]">Product Name</span>
                  <input
                    required
                    placeholder="e.g. Coral Credit Card"
                    value={productName}
                    onChange={(e) => setProductName(e.target.value)}
                    className="mt-1.5 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-2 text-xs text-[#F1F5F9] placeholder-[#64748B]"
                  />
                </label>
                <label className="block text-xs">
                  <span className="font-medium text-[#F1F5F9]">Variant (optional)</span>
                  <input
                    placeholder="e.g. Master MITC"
                    value={variant}
                    onChange={(e) => setVariant(e.target.value)}
                    className="mt-1.5 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-2 text-xs text-[#F1F5F9] placeholder-[#64748B]"
                  />
                </label>
              </div>

              <div className="flex flex-wrap gap-4 text-xs text-[#94A3B8]">
                <label className="inline-flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={preferPlaywright}
                    onChange={(e) => setPreferPlaywright(e.target.checked)}
                    className="rounded border-[#24324A] bg-[#162033] text-sky-500"
                  />
                  Prefer Playwright (JS issuer portal)
                </label>
                <label className="inline-flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={followFirstPdf}
                    onChange={(e) => setFollowFirstPdf(e.target.checked)}
                    className="rounded border-[#24324A] bg-[#162033] text-sky-500"
                  />
                  Follow first allowlisted PDF link
                </label>
              </div>

              <button
                type="submit"
                disabled={busy}
                className="w-full rounded-lg bg-sky-600 px-4 py-2 text-xs font-semibold text-white transition-colors hover:bg-sky-500 disabled:opacity-50"
              >
                {busy ? "Acquiring & Inspecting..." : "Acquire & Validate Evidence"}
              </button>
            </form>
          </Panel>

          <Panel
            title="Upload Public Contractual PDF (Fallback)"
            subtitle="Max 15 MiB · 60 pages · rejects encrypted PDFs, /JavaScript, and /Launch actions · never upload personal statements"
          >
            <form onSubmit={(e) => void handleUploadSubmit(e)} className="space-y-4">
              <label className="flex cursor-pointer flex-col items-center justify-center rounded-lg border border-dashed border-[#24324A] bg-[#162033]/60 px-4 py-6 text-center text-xs transition-colors hover:border-sky-500/50 hover:bg-[#162033]">
                <Upload className="mb-2 h-5 w-5 text-sky-400" />
                <span className="font-medium text-[#F1F5F9]">
                  {uploadFile ? uploadFile.name : "Choose public MITC / KFS / revision notice PDF"}
                </span>
                <span className="mt-1 text-[11px] text-[#64748B]">
                  Public issuer contracts only — never upload personal billing statements
                </span>
                <input
                  type="file"
                  accept="application/pdf,.pdf"
                  className="hidden"
                  onChange={(e) => setUploadFile(e.target.files?.[0] ?? null)}
                />
              </label>

              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block text-xs">
                  <span className="font-medium text-[#F1F5F9]">Issuer</span>
                  <input
                    required
                    value={uploadIssuer}
                    onChange={(e) => setUploadIssuer(e.target.value)}
                    className="mt-1.5 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-2 text-xs text-[#F1F5F9]"
                  />
                </label>
                <label className="block text-xs">
                  <span className="font-medium text-[#F1F5F9]">Document Kind</span>
                  <select
                    value={uploadKind}
                    onChange={(e) => setUploadKind(e.target.value)}
                    className="mt-1.5 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-2 text-xs text-[#F1F5F9]"
                  >
                    <option value="mitc">MITC</option>
                    <option value="kfs">Key Fact Statement (KFS)</option>
                    <option value="schedule_of_charges">Schedule of Charges</option>
                    <option value="revision_notice">Revision Notice</option>
                    <option value="other_contractual">Other Contractual</option>
                  </select>
                </label>
              </div>

              <label className="block text-xs">
                <span className="font-medium text-[#F1F5F9]">Product Name</span>
                <input
                  required
                  placeholder="e.g. SimplyCLICK Credit Card"
                  value={uploadProduct}
                  onChange={(e) => setUploadProduct(e.target.value)}
                  className="mt-1.5 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-2 text-xs text-[#F1F5F9] placeholder-[#64748B]"
                />
              </label>

              <button
                type="submit"
                disabled={busy}
                className="w-full rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white transition-colors hover:bg-indigo-500 disabled:opacity-50"
              >
                {busy ? "Validating & Rendering PDF..." : "Validate, Render & Register PDF"}
              </button>
            </form>
          </Panel>

          {discoveredLinks.length > 0 && (
            <Panel
              title={`Discovered Candidate PDF Links (${discoveredLinks.length})`}
              className="lg:col-span-2"
            >
              <div className="max-h-64 divide-y divide-[#1C2940] overflow-y-auto text-xs">
                {discoveredLinks.map((lnk) => (
                  <div
                    key={lnk.url}
                    className="flex flex-wrap items-center justify-between gap-3 py-2.5"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-medium text-[#F1F5F9]">
                        {lnk.link_text || "(no anchor text)"}
                      </div>
                      <a
                        href={lnk.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 truncate mono text-[11px] text-sky-400 hover:underline"
                      >
                        {lnk.url}
                        <ExternalLink className="h-3 w-3 shrink-0" />
                      </a>
                    </div>
                    <div className="flex items-center gap-2">
                      <Badge tone={lnk.allowed_domain ? "emerald" : "amber"}>
                        {lnk.classified_kind}
                      </Badge>
                      <button
                        type="button"
                        onClick={() => setUrl(lnk.url)}
                        className="rounded-md border border-[#24324A] bg-[#162033] px-2.5 py-1 text-[11px] text-[#F1F5F9] hover:border-sky-500/50"
                      >
                        Use URL
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </Panel>
          )}
        </div>
      ) : documents.length === 0 ? (
        <EmptyState
          icon={<FileSearch className="h-8 w-8" />}
          title="No Contractual Documents Registered"
          description="Acquire an official public issuer MITC/KFS URL or upload a public contractual PDF to inspect rendered pages, extracted fee tables, and verified rules."
          action={
            <button
              type="button"
              onClick={() => setViewMode("acquire")}
              className="rounded-lg bg-sky-600 px-4 py-2 text-xs font-semibold text-white hover:bg-sky-500"
            >
              Acquire or Upload PDF
            </button>
          }
        />
      ) : (
        <div className="space-y-5">
          {/* Registered Document Selector Bar */}
          <Panel
            title="Registered Contract Vault"
            subtitle="Select a SHA-256 content-addressed contractual document to inspect original rendered PDF pages and evidence provenance"
          >
            <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
              {documents.map((doc) => {
                const active = doc.document_id === selectedDocId;
                const repCount = reports.filter((r) => r.document_id === doc.document_id).length;
                return (
                  <button
                    key={doc.document_id}
                    type="button"
                    onClick={() => {
                      setSelectedDocId(doc.document_id);
                      setActivePageNum(1);
                      setHighlightQuote(null);
                    }}
                    className={`flex min-w-0 flex-col items-start rounded-lg border p-3.5 text-left transition-colors ${
                      active
                        ? "border-sky-500/70 bg-sky-950/25 ring-1 ring-inset ring-sky-500/30"
                        : "border-[#24324A] bg-[#162033]/50 hover:border-[#33486B] hover:bg-[#162033]"
                    }`}
                  >
                    <div className="flex w-full items-start justify-between gap-2">
                      <span className="text-xs font-semibold text-[#F1F5F9]">{doc.issuer}</span>
                      <div className="flex shrink-0 items-center gap-1">
                        {repCount > 0 && (
                          <span className="rounded bg-emerald-950/70 px-1.5 py-0.5 mono text-[10px] text-emerald-300 ring-1 ring-inset ring-emerald-500/30">
                            {repCount} compiled
                          </span>
                        )}
                        <span className="rounded bg-[#080C14] px-1.5 py-0.5 mono text-[10px] text-sky-300">
                          {doc.document_kind}
                        </span>
                      </div>
                    </div>
                    <div className="mt-0.5 line-clamp-1 w-full text-xs text-[#94A3B8]">
                      {doc.product_name}
                      {doc.variant ? ` · ${doc.variant}` : ""}
                    </div>
                    <div className="mt-2.5 flex w-full flex-wrap items-center justify-between gap-2 text-[11px] text-[#64748B] tabular-nums">
                      <span>{doc.page_count} pages</span>
                      <span className="mono">{shortHash(doc.document_sha256, 10)}</span>
                    </div>
                  </button>
                );
              })}
            </div>
          </Panel>

          {/* Selected Document Metadata + Provenance */}
          {selectedDoc && (
            <Panel
              title={
                <span className="flex flex-wrap items-center gap-2">
                  <span>
                    {selectedDoc.issuer} — {selectedDoc.product_name}
                  </span>
                  {selectedDoc.variant && (
                    <Badge tone="slate">{selectedDoc.variant}</Badge>
                  )}
                </span>
              }
              subtitle={`Document ID: ${selectedDoc.document_id}`}
              actions={
                <div className="flex flex-wrap items-center gap-2">
                  {selectedDoc.source_url && (
                    <a
                      href={selectedDoc.source_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-lg border border-[#24324A] bg-[#162033] px-3 py-1.5 text-xs font-medium text-sky-300 hover:border-sky-500/50"
                    >
                      Official Source
                      <ExternalLink className="h-3.5 w-3.5" />
                    </a>
                  )}
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleExtractLive(selectedDoc.document_id)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
                  >
                    <Cpu className="h-3.5 w-3.5" />
                    {busy ? "Extracting..." : "Run Gemini Extraction"}
                  </button>
                </div>
              }
            >
              <div className="grid gap-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
                <div className="rounded-lg border border-[#1C2940] bg-[#162033]/50 p-3">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-[#64748B]">
                    SHA-256 Digest
                  </div>
                  <div className="mt-1 flex items-center justify-between gap-2">
                    <span className="truncate mono text-[11px] text-[#F1F5F9]" title={selectedDoc.document_sha256}>
                      {shortHash(selectedDoc.document_sha256, 16)}
                    </span>
                    <CopyButton
                      text={selectedDoc.document_sha256}
                      label="Copy"
                      className="!px-2 !py-0.5 !text-[10px]"
                    />
                  </div>
                </div>

                <div className="rounded-lg border border-[#1C2940] bg-[#162033]/50 p-3">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-[#64748B]">
                    Acquisition &amp; Retrieval (UTC)
                  </div>
                  <div className="mt-1 font-medium text-[#F1F5F9]">
                    {formatHumanLabel(selectedDoc.acquisition_method)}
                  </div>
                  <div className="mt-0.5 mono text-[11px] text-[#94A3B8] tabular-nums">
                    {formatDateShort(selectedDoc.retrieved_at)}
                  </div>
                </div>

                <div className="rounded-lg border border-[#1C2940] bg-[#162033]/50 p-3">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-[#64748B]">
                    Effective Period
                  </div>
                  <div className="mt-1 mono text-[11px] text-[#F1F5F9] tabular-nums">
                    {selectedDoc.effective_from ?? "Unestablished"} →{" "}
                    {selectedDoc.effective_until ?? "Open / Current"}
                  </div>
                  <div className="mt-0.5 text-[11px] text-[#94A3B8]">
                    Provenance: <span className="mono">{selectedDoc.provenance}</span>
                  </div>
                </div>

                <div className="rounded-lg border border-[#1C2940] bg-[#162033]/50 p-3">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-[#64748B]">
                    PDF Security Inspection
                  </div>
                  <div className="mt-1 flex items-center gap-1.5 text-[#F1F5F9]">
                    <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
                    <span className="tabular-nums">
                      {(selectedDoc.security_summary.file_size_bytes / 1024).toFixed(0)} KiB ·{" "}
                      {selectedDoc.page_count}p
                    </span>
                  </div>
                  <div className="mt-0.5 text-[11px] text-[#94A3B8]">
                    JS: {selectedDoc.security_summary.has_javascript ? "detected" : "none"} ·
                    Injection flags: {selectedDoc.security_summary.prompt_injection_signals.length}
                  </div>
                </div>
              </div>

              {selectedDoc.source_url && (
                <div className="mt-3 rounded-lg border border-[#1C2940] bg-[#080C14]/70 px-3 py-2 text-[11px]">
                  <span className="font-semibold uppercase tracking-wider text-[#64748B]">
                    Source URL:{" "}
                  </span>
                  <a
                    href={selectedDoc.source_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="break-all mono text-sky-400 hover:underline"
                  >
                    {selectedDoc.source_url}
                  </a>
                </div>
              )}
            </Panel>
          )}

          {pagesError && <ErrorAlert message={pagesError} />}

          {/* Split Pane: Rendered PDF Image Viewer + Structured Inspector */}
          {selectedDoc && (
            <div className="grid gap-5 xl:grid-cols-12">
              {/* Left: PDF Page Image Viewer */}
              <Panel
                className="xl:col-span-6"
                title={
                  <span className="inline-flex items-center gap-2">
                    <ImageIcon className="h-4 w-4 text-sky-400" />
                    Original Rendered PDF Page
                  </span>
                }
                subtitle={`Page ${activePageNum} of ${selectedDoc.page_count} · Zoom ${zoom}%`}
                actions={
                  <div className="flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      aria-label="Previous page"
                      disabled={activePageNum <= 1}
                      onClick={() => setActivePageNum((p) => Math.max(1, p - 1))}
                      className="rounded-md border border-[#24324A] bg-[#162033] p-1.5 text-[#F1F5F9] hover:border-sky-500/50 disabled:opacity-40"
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                    </button>
                    <label className="inline-flex items-center gap-1 text-xs text-[#94A3B8]">
                      <span className="sr-only">Page number</span>
                      <input
                        type="number"
                        min={1}
                        max={selectedDoc.page_count}
                        value={activePageNum}
                        onChange={(e) => {
                          const val = Number(e.target.value);
                          if (val >= 1 && val <= selectedDoc.page_count) {
                            setActivePageNum(val);
                          }
                        }}
                        className="w-14 rounded-md border border-[#24324A] bg-[#162033] px-2 py-1 text-center text-xs text-[#F1F5F9] tabular-nums"
                      />
                      <span className="tabular-nums">/ {selectedDoc.page_count}</span>
                    </label>
                    <button
                      type="button"
                      aria-label="Next page"
                      disabled={activePageNum >= selectedDoc.page_count}
                      onClick={() =>
                        setActivePageNum((p) => Math.min(selectedDoc.page_count, p + 1))
                      }
                      className="rounded-md border border-[#24324A] bg-[#162033] p-1.5 text-[#F1F5F9] hover:border-sky-500/50 disabled:opacity-40"
                    >
                      <ChevronRight className="h-3.5 w-3.5" />
                    </button>
                    <span className="mx-1 h-4 w-px bg-[#24324A]" />
                    <button
                      type="button"
                      aria-label="Zoom out"
                      disabled={zoom <= ZOOM_STEPS[0]}
                      onClick={() => stepZoom(-1)}
                      className="rounded-md border border-[#24324A] bg-[#162033] p-1.5 text-[#F1F5F9] hover:border-sky-500/50 disabled:opacity-40"
                    >
                      <ZoomOut className="h-3.5 w-3.5" />
                    </button>
                    <span className="w-10 text-center mono text-[11px] text-[#94A3B8] tabular-nums">
                      {zoom}%
                    </span>
                    <button
                      type="button"
                      aria-label="Zoom in"
                      disabled={zoom >= ZOOM_STEPS[ZOOM_STEPS.length - 1]}
                      onClick={() => stepZoom(1)}
                      className="rounded-md border border-[#24324A] bg-[#162033] p-1.5 text-[#F1F5F9] hover:border-sky-500/50 disabled:opacity-40"
                    >
                      <ZoomIn className="h-3.5 w-3.5" />
                    </button>
                  </div>
                }
              >
                {highlightQuote && (
                  <div className="mb-3 rounded-lg border border-sky-500/30 bg-sky-950/30 px-3 py-2 text-xs text-sky-200">
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-sky-400">
                      Referenced Evidence Quote (Page {activePageNum})
                    </div>
                    <p className="mt-1 mono text-[11px] leading-relaxed">“{highlightQuote}”</p>
                  </div>
                )}

                <div className="max-h-[680px] overflow-auto rounded-lg border border-[#1C2940] bg-[#080C14] p-3">
                  {pagesLoading ? (
                    <div className="flex h-96 items-center justify-center text-xs text-[#94A3B8]">
                      Loading rendered page evidence…
                    </div>
                  ) : imageError ? (
                    <div className="flex h-80 flex-col items-center justify-center px-6 text-center text-xs text-[#94A3B8]">
                      <ImageIcon className="mb-2 h-8 w-8 text-[#64748B]" />
                      <p className="font-medium text-[#F1F5F9]">
                        Rendered PNG unavailable for Page {activePageNum}
                      </p>
                      <p className="mt-1 max-w-sm text-[11px]">
                        This document record may be a verified structured reference or rendered
                        images are not stored for this page. Inspect the extracted text layer and
                        verified quotes on the right.
                      </p>
                    </div>
                  ) : (
                    <div className="flex justify-center">
                      <img
                        src={getPageImageUrl(selectedDoc.document_id, activePageNum)}
                        alt={`${selectedDoc.issuer} ${selectedDoc.product_name} PDF page ${activePageNum}`}
                        onError={() => setImageError(true)}
                        style={{ width: `${zoom}%`, maxWidth: "none" }}
                        className="rounded border border-[#24324A] bg-white shadow-lg"
                      />
                    </div>
                  )}
                </div>
              </Panel>

              {/* Right: Quotes, Extracted Tables, and Page Text Layer */}
              <Panel
                className="xl:col-span-6"
                title="Forensic Evidence Inspector"
                subtitle="Verbatim contractual quotations, structured PDF fee tables, and raw page text"
                actions={
                  <div className="inline-flex rounded-lg border border-[#24324A] bg-[#080C14] p-0.5 text-xs">
                    {(
                      [
                        { id: "rules", label: "Rules & Quotes", icon: Layers },
                        {
                          id: "tables",
                          label: `Tables (${currentPage?.tables.length ?? 0}/${allDocTables.length})`,
                          icon: Table2,
                        },
                        { id: "text", label: "Page Text", icon: FileText },
                      ] as const
                    ).map((t) => {
                      const Icon = t.icon;
                      const active = inspectorTab === t.id;
                      return (
                        <button
                          key={t.id}
                          type="button"
                          onClick={() => setInspectorTab(t.id)}
                          className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
                            active
                              ? "bg-[#162033] text-sky-300"
                              : "text-[#94A3B8] hover:text-[#F1F5F9]"
                          }`}
                        >
                          <Icon className="h-3.5 w-3.5" />
                          {t.label}
                        </button>
                      );
                    })}
                  </div>
                }
              >
                <div className="max-h-[680px] space-y-4 overflow-y-auto pr-1">
                  {inspectorTab === "rules" && (
                    <>
                      {docReports.length === 0 ? (
                        <EmptyState
                          title="No Compiled Rule Report Yet"
                          description="Click 'Run Gemini Extraction' above to extract and verify structured contractual rules from this PDF."
                        />
                      ) : (
                        docReports.map((report) => (
                          <div
                            key={report.report_id}
                            className="space-y-3 rounded-lg border border-[#24324A] bg-[#162033]/40 p-3.5"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1C2940] pb-2.5">
                              <div>
                                <div className="flex items-center gap-2">
                                  <span className="mono text-xs font-semibold text-[#F1F5F9]">
                                    {report.report_id}
                                  </span>
                                  <Badge tone={report.is_mock_or_fixture ? "amber" : "sky"}>
                                    {report.origin}
                                  </Badge>
                                </div>
                                <div className="mt-0.5 mono text-[11px] text-[#94A3B8]">
                                  Model: {report.model_id ?? "reference_fixture"} ·{" "}
                                  {formatDateShort(report.compiled_at)}
                                </div>
                              </div>
                              <div className="flex gap-1.5 text-[11px] tabular-nums">
                                <Badge tone="emerald">
                                  Verified: {report.summary_counts.verified_textual_structural ?? 0}
                                </Badge>
                                <Badge tone="amber">
                                  Unverified: {report.summary_counts.unverified ?? 0}
                                </Badge>
                                <Badge tone="rose">
                                  Rejected: {report.summary_counts.rejected ?? 0}
                                </Badge>
                              </div>
                            </div>

                            {report.conflicting_clauses && report.conflicting_clauses.length > 0 && (
                              <ConflictingClausesAlert
                                conflicts={report.conflicting_clauses}
                                documentId={report.document_id}
                                onJumpToEvidence={(target) => {
                                  setActivePageNum(target.pageNumber ?? 1);
                                  setHighlightQuote(target.quote ?? null);
                                }}
                              />
                            )}

                            {report.rules.map((vr) => {
                              const primaryCit = vr.rule?.citations?.[0];
                              const ruleCropUrl =
                                vr.crop_image_url ??
                                (vr.verification_status === "verified_textual_structural" &&
                                primaryCit
                                  ? getPageCropUrl(selectedDoc.document_id, primaryCit.page_number, {
                                      bbox: vr.quote_bbox,
                                      quote: primaryCit.source_quote,
                                    })
                                  : null);
                              const ruleCropPage =
                                vr.matched_page_number ?? primaryCit?.page_number ?? activePageNum;
                              const compiledSchemaPayload =
                                vr.compiled_rule_schema ?? vr.rule?.parameters ?? null;

                              return (
                              <div
                                key={vr.raw_rule_id}
                                className="space-y-2.5 rounded-lg border border-[#24324A] bg-[#0F1624] p-3 text-xs"
                              >
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                  <div className="flex items-center gap-2">
                                    <span className="mono font-semibold text-[#F1F5F9]">
                                      {vr.raw_rule_id}
                                    </span>
                                    <Badge tone="slate">{vr.rule_type}</Badge>
                                  </div>
                                  <VerificationStatusBadge status={vr.verification_status} />
                                </div>

                                {vr.rule?.summary && (
                                  <p className="text-xs text-[#94A3B8]">{vr.rule.summary}</p>
                                )}

                                {ruleCropUrl && (
                                  <CroppedEvidenceImage
                                    src={ruleCropUrl}
                                    alt={`Cropped PDF evidence for ${vr.raw_rule_id} on page ${ruleCropPage}`}
                                    pageNumber={ruleCropPage}
                                    bbox={vr.quote_bbox}
                                    matchStrategy={vr.match_strategy}
                                    isApproximateMatch={vr.is_approximate_match}
                                    compact
                                    onClick={() => {
                                      setActivePageNum(ruleCropPage);
                                      setHighlightQuote(primaryCit?.source_quote ?? null);
                                    }}
                                  />
                                )}

                                {compiledSchemaPayload && (
                                  <details className="rounded border border-[#1C2940] bg-[#080C14]/60 px-2.5 py-1.5">
                                    <summary className="cursor-pointer text-[11px] font-medium text-emerald-400 hover:underline">
                                      Compiled Pydantic Rule Schema (JSON)
                                    </summary>
                                    <pre className="mt-1.5 max-h-48 overflow-auto mono text-[10px] text-[#CBD5E1]">
                                      {JSON.stringify(compiledSchemaPayload, null, 2)}
                                    </pre>
                                  </details>
                                )}

                                {vr.raw_extracted_rule_json && (
                                  <details className="rounded border border-[#1C2940] bg-[#080C14]/60 px-2.5 py-1.5">
                                    <summary className="cursor-pointer text-[11px] font-medium text-indigo-300 hover:underline">
                                      Raw Extracted Gemini Rule JSON
                                    </summary>
                                    <pre className="mt-1.5 max-h-48 overflow-auto mono text-[10px] text-[#CBD5E1]">
                                      {JSON.stringify(vr.raw_extracted_rule_json, null, 2)}
                                    </pre>
                                  </details>
                                )}

                                {vr.rule?.citations?.map((cit, i) => (
                                  <div
                                    key={`${cit.evidence_id}-${i}`}
                                    className="rounded-md border border-[#1C2940] bg-[#080C14]/80 p-2.5"
                                  >
                                    <div className="flex items-center justify-between gap-2 text-[11px]">
                                      <span className="mono text-[#64748B]">
                                        {cit.evidence_id}
                                      </span>
                                      <button
                                        type="button"
                                        onClick={() => {
                                          setActivePageNum(cit.page_number);
                                          setHighlightQuote(cit.source_quote);
                                        }}
                                        className="rounded bg-sky-500/15 px-2 py-0.5 font-medium text-sky-300 hover:bg-sky-500/25 tabular-nums"
                                      >
                                        Jump to Page {cit.page_number}
                                      </button>
                                    </div>
                                    <blockquote className="mt-1.5 border-l-2 border-sky-500/50 pl-2.5 mono text-[11px] leading-relaxed text-[#F1F5F9]">
                                      “{cit.source_quote}”
                                    </blockquote>
                                  </div>
                                ))}

                                {vr.issues.length > 0 && (
                                  <ul className="space-y-1 border-t border-[#1C2940] pt-2 text-[11px] text-amber-300">
                                    {vr.issues.map((iss, idx) => (
                                      <li key={idx}>
                                        <span className="mono font-semibold uppercase">
                                          [{iss.severity}:{iss.code}]
                                        </span>{" "}
                                        {iss.message}
                                      </li>
                                    ))}
                                  </ul>
                                )}
                              </div>
                              );
                            })}
                          </div>
                        ))
                      )}
                    </>
                  )}

                  {inspectorTab === "tables" && (
                    <>
                      {!currentPage || currentPage.tables.length === 0 ? (
                        <EmptyState
                          icon={<Table2 className="h-7 w-7" />}
                          title={`No Extracted Tables on Page ${activePageNum}`}
                          description={
                            allDocTables.length > 0
                              ? `This document has ${allDocTables.length} extracted fee tables across other pages. Use the page switcher or click a page below.`
                              : "No structured PDF tables were detected by pdfplumber in this document."
                          }
                          action={
                            allDocTables.length > 0 ? (
                              <div className="flex flex-wrap justify-center gap-1.5">
                                {Array.from(new Set(allDocTables.map((t) => t.page_number)))
                                  .slice(0, 12)
                                  .map((pg) => (
                                    <button
                                      key={pg}
                                      type="button"
                                      onClick={() => setActivePageNum(pg)}
                                      className="rounded-md border border-[#24324A] bg-[#162033] px-2.5 py-1 text-xs text-sky-300 hover:border-sky-500/50 tabular-nums"
                                    >
                                      Page {pg}
                                    </button>
                                  ))}
                              </div>
                            ) : undefined
                          }
                        />
                      ) : (
                        currentPage.tables.map((tbl) => {
                          const tableCropUrl =
                            tbl.crop_image_url ??
                            getPageCropUrl(selectedDoc.document_id, tbl.page_number, {
                              bbox: tbl.bbox,
                              tableIndex: tbl.table_index,
                            });
                          return (
                            <div
                              key={tbl.table_id}
                              className="space-y-2.5 overflow-hidden rounded-lg border border-[#24324A] bg-[#080C14] p-3"
                            >
                              <div className="flex items-center justify-between text-[11px]">
                                <span className="mono font-semibold text-[#F1F5F9]">
                                  {tbl.table_id}
                                </span>
                                <span className="text-[#94A3B8] tabular-nums">
                                  Page {tbl.page_number} · {tbl.rows.length} rows
                                </span>
                              </div>
                              <CroppedEvidenceImage
                                src={tableCropUrl}
                                alt={`Cropped fee table ${tbl.table_id} on page ${tbl.page_number}`}
                                pageNumber={tbl.page_number}
                                bbox={tbl.bbox}
                                compact
                              />
                              <div className="overflow-x-auto rounded border border-[#1C2940]">
                                <table className="w-full text-left text-xs">
                                  {tbl.headers.length > 0 && (
                                    <thead>
                                      <tr className="border-b border-[#24324A] bg-[#0F1624] text-[11px] text-[#94A3B8]">
                                        {tbl.headers.map((h, i) => (
                                          <th key={i} className="px-3 py-2 font-semibold">
                                            {h || `Col ${i + 1}`}
                                          </th>
                                        ))}
                                      </tr>
                                    </thead>
                                  )}
                                  <tbody className="divide-y divide-[#1C2940]">
                                    {tbl.rows.map((row, rIdx) => (
                                      <tr key={rIdx} className="hover:bg-[#162033]/40">
                                        {row.map((cell, cIdx) => (
                                          <td
                                            key={cIdx}
                                            className="px-3 py-2 align-top text-[#F1F5F9] tabular-nums"
                                          >
                                            {cell}
                                          </td>
                                        ))}
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                              </div>
                            </div>
                          );
                        })
                      )}
                    </>
                  )}

                  {inspectorTab === "text" && (
                    <div className="space-y-2">
                      <div className="flex items-center justify-between text-[11px] text-[#94A3B8]">
                        <span className="mono">
                          {currentPage?.evidence_id ?? "No page selected"}
                        </span>
                        <span className="tabular-nums">
                          {currentPage?.char_count ?? 0} chars · text layer:{" "}
                          {currentPage?.has_text_layer ? "yes" : "no"}
                        </span>
                      </div>
                      <pre className="whitespace-pre-wrap rounded-lg border border-[#1C2940] bg-[#080C14] p-3.5 mono text-[11px] leading-relaxed text-[#CBD5E1]">
                        {currentPage?.text || "(No extracted text on this page.)"}
                      </pre>
                    </div>
                  )}
                </div>
              </Panel>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
