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

const INPUT_CLASS =
  "mt-1 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--border-strong)]";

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

  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [discoveredLinks, setDiscoveredLinks] = useState<DiscoveredLink[]>([]);

  const [url, setUrl] = useState("");
  const [issuer, setIssuer] = useState("ICICI Bank");
  const [productName, setProductName] = useState("");
  const [variant, setVariant] = useState("");
  const [docKind, setDocKind] = useState("mitc");
  const [preferPlaywright, setPreferPlaywright] = useState(false);
  const [followFirstPdf, setFollowFirstPdf] = useState(true);

  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadIssuer, setUploadIssuer] = useState("SBI Card");
  const [uploadProduct, setUploadProduct] = useState("");
  const [uploadKind, setUploadKind] = useState("mitc");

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

  const allDocTables = useMemo(() => pages.flatMap((p) => p.tables), [pages]);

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
    <div className="space-y-4">
      {/* Compact Mode Switcher Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 no-print">
        <div className="surface-card inline-flex rounded-lg border p-1">
          <button
            type="button"
            onClick={() => setViewMode("explorer")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
              viewMode === "explorer"
                ? "cta-primary"
                : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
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
                ? "cta-primary"
                : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
            }`}
          >
            <GlobeLock className="h-3.5 w-3.5" />
            Acquire / Upload PDF
          </button>
        </div>
      </div>

      {actionError && <ErrorAlert message={actionError} onDismiss={() => setActionError(null)} />}
      {actionNotice && (
        <div
          style={{
            backgroundColor: "var(--sem-emerald-bg)",
            borderColor: "var(--sem-emerald-border)",
            color: "var(--sem-emerald-ink)",
          }}
          className="rounded-lg border px-3.5 py-2.5 text-xs"
        >
          {actionNotice}
        </div>
      )}

      {viewMode === "acquire" ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Panel
            title="Acquire Official Issuer URL"
            subtitle="HTTPS-only · DNS-pinned HTTPX · Playwright allowlist · blocks private IPs"
          >
            <form onSubmit={(e) => void handleAcquireSubmit(e)} className="space-y-3.5">
              <label className="block text-xs">
                <span className="font-medium text-[var(--ink-secondary)]">
                  Official Public HTTPS URL
                </span>
                <input
                  required
                  type="url"
                  placeholder="https://www.sbicard.com/.../mitc.pdf"
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                  className={`${INPUT_CLASS} mono`}
                />
              </label>

              <div className="grid gap-3 sm:grid-cols-2">
                <label className="block text-xs">
                  <span className="font-medium text-[var(--ink-secondary)]">Issuer</span>
                  <input
                    required
                    value={issuer}
                    onChange={(e) => setIssuer(e.target.value)}
                    className={INPUT_CLASS}
                  />
                </label>
                <label className="block text-xs">
                  <span className="font-medium text-[var(--ink-secondary)]">Document Kind</span>
                  <select
                    value={docKind}
                    onChange={(e) => setDocKind(e.target.value)}
                    className={INPUT_CLASS}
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
                  <span className="font-medium text-[var(--ink-secondary)]">Product Name</span>
                  <input
                    required
                    placeholder="e.g. Coral Credit Card"
                    value={productName}
                    onChange={(e) => setProductName(e.target.value)}
                    className={INPUT_CLASS}
                  />
                </label>
                <label className="block text-xs">
                  <span className="font-medium text-[var(--ink-secondary)]">
                    Variant (optional)
                  </span>
                  <input
                    placeholder="e.g. Master MITC"
                    value={variant}
                    onChange={(e) => setVariant(e.target.value)}
                    className={INPUT_CLASS}
                  />
                </label>
              </div>

              <div className="flex flex-wrap gap-4 text-xs text-[var(--ink-secondary)]">
                <label className="inline-flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={preferPlaywright}
                    onChange={(e) => setPreferPlaywright(e.target.checked)}
                  />
                  Prefer Playwright (JS portal)
                </label>
                <label className="inline-flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={followFirstPdf}
                    onChange={(e) => setFollowFirstPdf(e.target.checked)}
                  />
                  Follow first allowlisted PDF link
                </label>
              </div>

              <button
                type="submit"
                disabled={busy}
                className="cta-primary w-full rounded-md px-4 py-2 text-xs font-semibold transition-colors disabled:opacity-40"
              >
                {busy ? "Acquiring & Inspecting…" : "Acquire & Validate Evidence"}
              </button>
            </form>
          </Panel>

          <Panel
            title="Upload Public Contractual PDF"
            subtitle="Max 15 MiB · 60 pages · rejects encrypted PDFs, /JavaScript, and /Launch actions"
          >
            <form onSubmit={(e) => void handleUploadSubmit(e)} className="space-y-3.5">
              <label className="flex cursor-pointer flex-col items-center justify-center rounded-md border border-dashed border-[var(--border-hairline)] bg-[var(--bg-inset)] px-4 py-6 text-center text-xs transition-colors hover:border-[var(--border-strong)]">
                <Upload className="mb-2 h-5 w-5 text-[var(--ink-secondary)]" />
                <span className="font-medium text-[var(--ink-primary)]">
                  {uploadFile ? uploadFile.name : "Choose public MITC / KFS / revision PDF"}
                </span>
                <span className="mt-1 text-[11px] text-[var(--ink-muted)]">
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
                  <span className="font-medium text-[var(--ink-secondary)]">Issuer</span>
                  <input
                    required
                    value={uploadIssuer}
                    onChange={(e) => setUploadIssuer(e.target.value)}
                    className={INPUT_CLASS}
                  />
                </label>
                <label className="block text-xs">
                  <span className="font-medium text-[var(--ink-secondary)]">Document Kind</span>
                  <select
                    value={uploadKind}
                    onChange={(e) => setUploadKind(e.target.value)}
                    className={INPUT_CLASS}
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
                <span className="font-medium text-[var(--ink-secondary)]">Product Name</span>
                <input
                  required
                  placeholder="e.g. SimplyCLICK Credit Card"
                  value={uploadProduct}
                  onChange={(e) => setUploadProduct(e.target.value)}
                  className={INPUT_CLASS}
                />
              </label>

              <button
                type="submit"
                disabled={busy}
                className="cta-primary w-full rounded-md px-4 py-2 text-xs font-semibold transition-colors disabled:opacity-40"
              >
                {busy ? "Validating & Rendering PDF…" : "Validate, Render & Register PDF"}
              </button>
            </form>
          </Panel>

          {discoveredLinks.length > 0 && (
            <Panel
              title={`Discovered Candidate PDF Links (${discoveredLinks.length})`}
              className="lg:col-span-2"
            >
              <div className="max-h-64 divide-y divide-[var(--border-hairline)] overflow-y-auto text-xs">
                {discoveredLinks.map((lnk) => (
                  <div
                    key={lnk.url}
                    className="flex flex-wrap items-center justify-between gap-3 py-2"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="truncate font-medium text-[var(--ink-primary)]">
                        {lnk.link_text || "(no anchor text)"}
                      </div>
                      <a
                        href={lnk.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 truncate mono text-[11px] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] hover:underline"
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
                        className="rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1 text-[11px] text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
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
          icon={<FileSearch className="h-7 w-7" />}
          title="No Contractual Documents Registered"
          description="Acquire an official public issuer MITC/KFS URL or upload a public contractual PDF to inspect rendered pages and verified rules."
          action={
            <button
              type="button"
              onClick={() => setViewMode("acquire")}
              className="cta-primary rounded-md px-4 py-2 text-xs font-semibold transition-colors"
            >
              Acquire or Upload PDF
            </button>
          }
        />
      ) : (
        <div className="space-y-4">
          {/* Registered Contract Vault */}
          <Panel title="Registered Contract Vault">
            <div className="grid gap-2.5 md:grid-cols-2 xl:grid-cols-4">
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
                    className={`flex min-w-0 flex-col items-start rounded-md border p-3 text-left transition-colors ${
                      active
                        ? "border-[var(--border-strong)] bg-[var(--bg-elevated)]"
                        : "border-[var(--border-hairline)] bg-[var(--bg-inset)] hover:border-[var(--border-strong)] hover:bg-[var(--bg-elevated)]"
                    }`}
                  >
                    <div className="flex w-full items-start justify-between gap-2">
                      <span className="text-xs font-semibold text-[var(--ink-primary)]">
                        {doc.issuer}
                      </span>
                      <div className="flex shrink-0 items-center gap-1">
                        {repCount > 0 && (
                          <span
                            style={{
                              backgroundColor: "var(--sem-emerald-bg)",
                              color: "var(--sem-emerald-ink)",
                              borderColor: "var(--sem-emerald-border)",
                            }}
                            className="rounded border px-1.5 py-0.5 mono text-[10px]"
                          >
                            {repCount} compiled
                          </span>
                        )}
                        <span className="rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-1.5 py-0.5 mono text-[10px] text-[var(--ink-secondary)]">
                          {doc.document_kind}
                        </span>
                      </div>
                    </div>
                    <div className="mt-0.5 line-clamp-1 w-full text-xs text-[var(--ink-secondary)]">
                      {doc.product_name}
                      {doc.variant ? ` · ${doc.variant}` : ""}
                    </div>
                    <div className="mt-2 flex w-full flex-wrap items-center justify-between gap-2 mono text-[10px] text-[var(--ink-muted)] tabular-nums">
                      <span>{doc.page_count} pages</span>
                      <span>{shortHash(doc.document_sha256, 10)}</span>
                    </div>
                  </button>
                );
              })}
            </div>
          </Panel>

          {/* Selected Document Metadata */}
          {selectedDoc && (
            <Panel
              title={
                <span className="flex flex-wrap items-center gap-2">
                  <span>
                    {selectedDoc.issuer} — {selectedDoc.product_name}
                  </span>
                  {selectedDoc.variant && <Badge tone="neutral">{selectedDoc.variant}</Badge>}
                </span>
              }
              subtitle={selectedDoc.document_id}
              actions={
                <div className="flex flex-wrap items-center gap-2">
                  {selectedDoc.source_url && (
                    <a
                      href={selectedDoc.source_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
                    >
                      Official Source
                      <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleExtractLive(selectedDoc.document_id)}
                    className="cta-primary inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors disabled:opacity-40"
                  >
                    <Cpu className="h-3.5 w-3.5" />
                    {busy ? "Extracting…" : "Run Gemini Extraction"}
                  </button>
                </div>
              }
            >
              <div className="grid gap-2.5 text-xs sm:grid-cols-2 lg:grid-cols-4">
                <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-2.5">
                  <div className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                    SHA-256 Digest
                  </div>
                  <div className="mt-1 flex items-center justify-between gap-2">
                    <span
                      className="truncate mono text-[11px] text-[var(--ink-primary)]"
                      title={selectedDoc.document_sha256}
                    >
                      {shortHash(selectedDoc.document_sha256, 16)}
                    </span>
                    <CopyButton
                      text={selectedDoc.document_sha256}
                      label="Copy"
                      className="!px-2 !py-0.5 !text-[10px]"
                    />
                  </div>
                </div>

                <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-2.5">
                  <div className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                    Retrieval (UTC)
                  </div>
                  <div className="mt-1 font-medium text-[var(--ink-primary)]">
                    {formatHumanLabel(selectedDoc.acquisition_method)}
                  </div>
                  <div className="mt-0.5 mono text-[10px] text-[var(--ink-muted)] tabular-nums">
                    {formatDateShort(selectedDoc.retrieved_at)}
                  </div>
                </div>

                <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-2.5">
                  <div className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                    Effective Period
                  </div>
                  <div className="mt-1 mono text-[11px] text-[var(--ink-primary)] tabular-nums">
                    {selectedDoc.effective_from ?? "Unestablished"} →{" "}
                    {selectedDoc.effective_until ?? "Open"}
                  </div>
                  <div className="mt-0.5 mono text-[10px] text-[var(--ink-muted)]">
                    {selectedDoc.provenance}
                  </div>
                </div>

                <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-2.5">
                  <div className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                    PDF Security
                  </div>
                  <div className="mt-1 flex items-center gap-1.5 text-[var(--ink-primary)] mono tabular-nums">
                    <ShieldCheck
                      style={{ color: "var(--sem-emerald-ink)" }}
                      className="h-3.5 w-3.5"
                    />
                    <span>
                      {(selectedDoc.security_summary.file_size_bytes / 1024).toFixed(0)} KiB ·{" "}
                      {selectedDoc.page_count}p
                    </span>
                  </div>
                  <div className="mt-0.5 text-[10px] text-[var(--ink-muted)]">
                    JS: {selectedDoc.security_summary.has_javascript ? "detected" : "none"} ·
                    Injection flags: {selectedDoc.security_summary.prompt_injection_signals.length}
                  </div>
                </div>
              </div>
            </Panel>
          )}

          {pagesError && <ErrorAlert message={pagesError} />}

          {/* Split Pane: Rendered PDF Image Viewer + Structured Inspector */}
          {selectedDoc && (
            <div className="grid gap-4 xl:grid-cols-12">
              {/* Left: PDF Page Viewer */}
              <Panel
                className="xl:col-span-6"
                title={
                  <span className="inline-flex items-center gap-2">
                    <ImageIcon className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                    Original Rendered PDF Page
                  </span>
                }
                subtitle={`Page ${activePageNum} of ${selectedDoc.page_count} · Zoom ${zoom}%`}
                actions={
                  <div className="flex flex-wrap items-center gap-1">
                    <button
                      type="button"
                      aria-label="Previous page"
                      disabled={activePageNum <= 1}
                      onClick={() => setActivePageNum((p) => Math.max(1, p - 1))}
                      className="rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] p-1 text-[var(--ink-primary)] hover:border-[var(--border-strong)] disabled:opacity-40"
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                    </button>
                    <label className="inline-flex items-center gap-1 text-xs text-[var(--ink-secondary)]">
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
                        className="w-12 rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-1.5 py-0.5 text-center mono text-xs text-[var(--ink-primary)] tabular-nums"
                      />
                      <span className="mono tabular-nums">/ {selectedDoc.page_count}</span>
                    </label>
                    <button
                      type="button"
                      aria-label="Next page"
                      disabled={activePageNum >= selectedDoc.page_count}
                      onClick={() =>
                        setActivePageNum((p) => Math.min(selectedDoc.page_count, p + 1))
                      }
                      className="rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] p-1 text-[var(--ink-primary)] hover:border-[var(--border-strong)] disabled:opacity-40"
                    >
                      <ChevronRight className="h-3.5 w-3.5" />
                    </button>
                    <span className="mx-1 h-4 w-px bg-[var(--border-hairline)]" />
                    <button
                      type="button"
                      aria-label="Zoom out"
                      disabled={zoom <= ZOOM_STEPS[0]}
                      onClick={() => stepZoom(-1)}
                      className="rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] p-1 text-[var(--ink-primary)] hover:border-[var(--border-strong)] disabled:opacity-40"
                    >
                      <ZoomOut className="h-3.5 w-3.5" />
                    </button>
                    <span className="w-10 text-center mono text-[11px] text-[var(--ink-secondary)] tabular-nums">
                      {zoom}%
                    </span>
                    <button
                      type="button"
                      aria-label="Zoom in"
                      disabled={zoom >= ZOOM_STEPS[ZOOM_STEPS.length - 1]}
                      onClick={() => stepZoom(1)}
                      className="rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] p-1 text-[var(--ink-primary)] hover:border-[var(--border-strong)] disabled:opacity-40"
                    >
                      <ZoomIn className="h-3.5 w-3.5" />
                    </button>
                  </div>
                }
              >
                {highlightQuote && (
                  <div className="mb-3 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] px-3 py-2 text-xs text-[var(--ink-primary)]">
                    <div className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                      Referenced Quote (Page {activePageNum})
                    </div>
                    <p className="mt-1 mono text-[11px] leading-relaxed text-[var(--ink-secondary)]">
                      “{highlightQuote}”
                    </p>
                  </div>
                )}

                <div className="max-h-[680px] overflow-auto rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3">
                  {pagesLoading ? (
                    <div className="flex h-96 items-center justify-center text-xs text-[var(--ink-secondary)]">
                      Loading rendered page evidence…
                    </div>
                  ) : imageError ? (
                    <div className="flex h-80 flex-col items-center justify-center px-6 text-center text-xs text-[var(--ink-secondary)]">
                      <ImageIcon className="mb-2 h-7 w-7 text-[var(--ink-muted)]" />
                      <p className="font-medium text-[var(--ink-primary)]">
                        Rendered PNG unavailable for Page {activePageNum}
                      </p>
                      <p className="mt-1 max-w-sm text-[11px]">
                        Inspect the extracted text layer and verified quotes on the right.
                      </p>
                    </div>
                  ) : (
                    <div className="flex justify-center">
                      <div className="rounded-md border border-zinc-200 bg-white p-2 shadow-sm">
                        <img
                          src={getPageImageUrl(selectedDoc.document_id, activePageNum)}
                          alt={`${selectedDoc.issuer} ${selectedDoc.product_name} PDF page ${activePageNum}`}
                          onError={() => setImageError(true)}
                          style={{ width: `${zoom}%`, maxWidth: "none" }}
                          className="block"
                        />
                      </div>
                    </div>
                  )}
                </div>
              </Panel>

              {/* Right: Rules & Quotes, Tables, Page Text */}
              <Panel
                className="xl:col-span-6"
                title="Forensic Evidence Inspector"
                actions={
                  <div className="inline-flex rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-0.5 text-xs">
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
                          className={`inline-flex items-center gap-1 rounded px-2.5 py-1 text-[11px] font-medium transition-colors ${
                            active
                              ? "bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-xs"
                              : "text-[var(--ink-muted)] hover:text-[var(--ink-secondary)]"
                          }`}
                        >
                          <Icon className="h-3 w-3" />
                          {t.label}
                        </button>
                      );
                    })}
                  </div>
                }
              >
                <div className="max-h-[680px] space-y-3 overflow-y-auto pr-1">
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
                            className="space-y-3 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] pb-2.5">
                              <div>
                                <div className="flex items-center gap-2">
                                  <span className="mono text-xs font-semibold text-[var(--ink-primary)]">
                                    {report.report_id}
                                  </span>
                                  <Badge tone={report.is_mock_or_fixture ? "amber" : "neutral"}>
                                    {report.origin}
                                  </Badge>
                                </div>
                                <div className="mt-0.5 mono text-[10px] text-[var(--ink-muted)] tabular-nums">
                                  {report.model_id ?? "reference"} ·{" "}
                                  {formatDateShort(report.compiled_at)}
                                </div>
                              </div>
                              <div className="flex gap-1.5 text-[11px] mono tabular-nums">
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
                                  className="space-y-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3 text-xs"
                                >
                                  <div className="flex flex-wrap items-center justify-between gap-2">
                                    <div className="flex items-center gap-2">
                                      <span className="mono font-medium text-[var(--ink-primary)]">
                                        {vr.raw_rule_id}
                                      </span>
                                      <Badge tone="neutral">{vr.rule_type}</Badge>
                                    </div>
                                    <VerificationStatusBadge status={vr.verification_status} />
                                  </div>

                                  {vr.rule?.summary && (
                                    <p className="text-xs text-[var(--ink-secondary)]">
                                      {vr.rule.summary}
                                    </p>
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
                                    <details className="rounded border border-[var(--border-hairline)] bg-[var(--bg-inset)] px-2.5 py-1.5">
                                      <summary className="cursor-pointer text-[11px] font-medium text-[var(--ink-primary)] hover:underline">
                                        Compiled Pydantic Rule Schema (JSON)
                                      </summary>
                                      <pre className="mt-1.5 max-h-48 overflow-auto mono text-[10px] text-[var(--ink-secondary)]">
                                        {JSON.stringify(compiledSchemaPayload, null, 2)}
                                      </pre>
                                    </details>
                                  )}

                                  {vr.raw_extracted_rule_json && (
                                    <details className="rounded border border-[var(--border-hairline)] bg-[var(--bg-inset)] px-2.5 py-1.5">
                                      <summary className="cursor-pointer text-[11px] font-medium text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]">
                                        Raw Extracted Gemini Rule JSON
                                      </summary>
                                      <pre className="mt-1.5 max-h-48 overflow-auto mono text-[10px] text-[var(--ink-secondary)]">
                                        {JSON.stringify(vr.raw_extracted_rule_json, null, 2)}
                                      </pre>
                                    </details>
                                  )}

                                  {vr.rule?.citations?.map((cit, i) => (
                                    <div
                                      key={`${cit.evidence_id}-${i}`}
                                      className="rounded border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-2.5"
                                    >
                                      <div className="flex items-center justify-between gap-2 text-[11px]">
                                        <span className="mono text-[var(--ink-muted)]">
                                          {cit.evidence_id}
                                        </span>
                                        <button
                                          type="button"
                                          onClick={() => {
                                            setActivePageNum(cit.page_number);
                                            setHighlightQuote(cit.source_quote);
                                          }}
                                          className="rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2 py-0.5 font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)] tabular-nums"
                                        >
                                          Jump to Page {cit.page_number}
                                        </button>
                                      </div>
                                      <blockquote className="mt-1.5 border-l-2 border-[var(--border-strong)] pl-2.5 mono text-[11px] leading-relaxed text-[var(--ink-secondary)]">
                                        “{cit.source_quote}”
                                      </blockquote>
                                    </div>
                                  ))}

                                  {vr.issues.length > 0 && (
                                    <ul
                                      style={{ color: "var(--sem-amber-ink)" }}
                                      className="space-y-1 border-t border-[var(--border-hairline)] pt-2 text-[11px]"
                                    >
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
                              ? `This document has ${allDocTables.length} extracted fee tables across other pages.`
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
                                      className="rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1 mono text-xs text-[var(--ink-primary)] hover:border-[var(--border-strong)] tabular-nums"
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
                              className="space-y-2.5 overflow-hidden rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3"
                            >
                              <div className="flex items-center justify-between text-[11px]">
                                <span className="mono font-semibold text-[var(--ink-primary)]">
                                  {tbl.table_id}
                                </span>
                                <span className="mono text-[var(--ink-muted)] tabular-nums">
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
                              <div className="overflow-x-auto rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)]">
                                <table className="w-full text-left text-xs">
                                  {tbl.headers.length > 0 && (
                                    <thead>
                                      <tr className="border-b border-[var(--border-hairline)] bg-[var(--bg-elevated)] text-[11px] text-[var(--ink-secondary)]">
                                        {tbl.headers.map((h, i) => (
                                          <th key={i} className="px-3 py-2 font-medium">
                                            {h || `Col ${i + 1}`}
                                          </th>
                                        ))}
                                      </tr>
                                    </thead>
                                  )}
                                  <tbody className="divide-y divide-[var(--border-subtle)]">
                                    {tbl.rows.map((row, rIdx) => (
                                      <tr
                                        key={rIdx}
                                        className="hover:bg-[var(--bg-elevated)]"
                                      >
                                        {row.map((cell, cIdx) => (
                                          <td
                                            key={cIdx}
                                            className="px-3 py-2 align-top text-[var(--ink-primary)] tabular-nums"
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
                      <div className="flex items-center justify-between text-[11px] text-[var(--ink-muted)]">
                        <span className="mono">{currentPage?.evidence_id ?? "No page"}</span>
                        <span className="mono tabular-nums">
                          {currentPage?.char_count ?? 0} chars · text layer:{" "}
                          {currentPage?.has_text_layer ? "yes" : "no"}
                        </span>
                      </div>
                      <pre className="whitespace-pre-wrap rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5 mono text-[11px] leading-relaxed text-[var(--ink-secondary)]">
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
