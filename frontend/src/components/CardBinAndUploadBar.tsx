import {
  type ClipboardEvent,
  type DragEvent,
  type FormEvent,
  useRef,
  useState,
} from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  CreditCard,
  FileUp,
  Search,
  ShieldCheck,
  Upload,
} from "lucide-react";
import { identifyCardBin, runLiveExtraction, uploadPublicPdf } from "../api";
import type { BinLookupResponse, CardType, DocumentRecord } from "../types";
import { Badge, ErrorAlert } from "./ui";
import { BIN_VALIDATION_ERROR } from "../utils/verdictHumanizer";

interface Props {
  onBinIdentified: (result: BinLookupResponse) => void;
  onContractUploadedAndCompiled?: (doc: DocumentRecord) => void;
  onRefreshCatalog?: () => Promise<void>;
}

const INPUT_CLASS =
  "mt-1 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--border-strong)]";

export function CardBinAndUploadBar({
  onBinIdentified,
  onContractUploadedAndCompiled,
  onRefreshCatalog,
}: Props) {
  // 6-8 digit BIN lookup state
  const [binInput, setBinInput] = useState("");
  const [binBusy, setBinBusy] = useState(false);
  const [binError, setBinError] = useState<string | null>(null);
  const [binResult, setBinResult] = useState<BinLookupResponse | null>(null);

  // 1-Click Any-Bank Live PDF Upload & Compile state
  const [uploadOpen, setUploadOpen] = useState(false);
  const [uploadDragging, setUploadDragging] = useState(false);
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadIssuer, setUploadIssuer] = useState("");
  const [uploadProduct, setUploadProduct] = useState("");
  const [uploadCardType, setUploadCardType] = useState<CardType>("credit");
  const [uploadKind, setUploadKind] = useState("mitc");
  const [uploadStage, setUploadStage] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploadSuccess, setUploadSuccess] = useState<string | null>(null);
  const uploadFileRef = useRef<HTMLInputElement | null>(null);

  function handleBinChange(raw: string) {
    setBinError(null);
    const digitsOnly = raw.replace(/[\s-]/g, "");
    if (!digitsOnly) {
      setBinInput("");
      return;
    }
    if (!/^\d+$/.test(digitsOnly)) {
      setBinError(BIN_VALIDATION_ERROR);
      return;
    }
    if (digitsOnly.length > 8) {
      // Never retain >8 digits in state or logs
      setBinInput("");
      setBinResult(null);
      setBinError(BIN_VALIDATION_ERROR);
      return;
    }
    setBinInput(digitsOnly);
  }

  function handleBinPaste(e: ClipboardEvent<HTMLInputElement>) {
    const pasted = e.clipboardData.getData("text");
    const digitsOnly = pasted.replace(/[\s-]/g, "");
    if (!/^\d+$/.test(digitsOnly) || digitsOnly.length > 8) {
      e.preventDefault();
      setBinInput("");
      setBinResult(null);
      setBinError(BIN_VALIDATION_ERROR);
    }
  }

  async function handleIdentifyBin(e?: FormEvent) {
    e?.preventDefault();
    const cleaned = binInput.replace(/[\s-]/g, "");
    if (!/^\d{6,8}$/.test(cleaned)) {
      setBinError(BIN_VALIDATION_ERROR);
      return;
    }
    setBinBusy(true);
    setBinError(null);
    try {
      const res = await identifyCardBin(cleaned);
      setBinResult(res);
      onBinIdentified(res);
      if (!res.registry_match) {
        if (res.issuer) setUploadIssuer(res.issuer);
        if (res.card_type) setUploadCardType(res.card_type);
        if (res.product_hint && !uploadProduct) setUploadProduct(res.product_hint);
        setUploadOpen(true);
      }
    } catch (err) {
      setBinResult(null);
      setBinError(err instanceof Error ? err.message : String(err));
    } finally {
      setBinBusy(false);
    }
  }

  function handlePdfDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setUploadDragging(false);
    const dropped = e.dataTransfer.files?.[0] ?? null;
    if (!dropped) return;
    if (
      dropped.type !== "application/pdf" &&
      !dropped.name.toLowerCase().endsWith(".pdf")
    ) {
      setUploadError("Please upload an official public bank PDF schedule (.pdf).");
      return;
    }
    setUploadError(null);
    setUploadFile(dropped);
  }

  async function handleLivePdfUpload(e: FormEvent) {
    e.preventDefault();
    if (!uploadFile) {
      setUploadError("Choose an official bank MITC or Debit Card Schedule PDF first.");
      return;
    }
    if (!uploadIssuer.trim() || !uploadProduct.trim()) {
      setUploadError("Enter both Bank / Issuer and Card / Schedule Name.");
      return;
    }

    setUploadError(null);
    setUploadSuccess(null);
    try {
      setUploadStage("Step 1/2: Validating & rendering PDF…");
      const fd = new FormData();
      fd.append("file", uploadFile);
      fd.append("issuer", uploadIssuer.trim());
      fd.append("product_name", uploadProduct.trim());
      fd.append("card_type", uploadCardType);
      fd.append("document_kind", uploadKind);
      const uploaded = await uploadPublicPdf(fd);
      const doc = uploaded.document;
      if (!doc) {
        throw new Error(uploaded.message || "PDF upload did not return a document record.");
      }

      setUploadStage("Step 2/2: Compiling verified rules with Gemini…");
      const report = await runLiveExtraction(doc.document_id);
      const verifiedCount = report.summary_counts.verified_textual_structural ?? 0;

      if (onRefreshCatalog) {
        await onRefreshCatalog();
      }
      onContractUploadedAndCompiled?.(doc);

      setUploadSuccess(
        `Compiled ${doc.issuer} — ${doc.product_name} (${verifiedCount} verified rules) and selected it below.`,
      );
      setUploadFile(null);
      if (uploadFileRef.current) uploadFileRef.current.value = "";
    } catch (err) {
      setUploadError(err instanceof Error ? err.message : String(err));
    } finally {
      setUploadStage(null);
    }
  }

  // Visual prefix display showing masked tail
  const formattedPrefix =
    binInput.length > 4
      ? `${binInput.slice(0, 4)} ${binInput.slice(4)}`
      : binInput;
  const maskedTail =
    binInput.length >= 8
      ? "•••• ••••"
      : binInput.length >= 6
        ? "•• •••• ••••"
        : "XXXX XX•• •••• ••••";

  return (
    <div className="mb-3.5 space-y-2.5">
      {/* 1. Safe 6-8 Digit BIN Identification Bar */}
      <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3">
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <label
            htmlFor="bin-prefix-input"
            className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--ink-primary)]"
          >
            <CreditCard className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
            Identify Card by First 6–8 Digits (Credit or Debit)
          </label>
          <span className="mono text-[10px] text-[var(--ink-muted)]">BIN / IIN only</span>
        </div>

        <form onSubmit={(e) => void handleIdentifyBin(e)} className="mt-2 flex items-center gap-2">
          <div className="relative flex min-w-0 flex-1 items-center rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5 focus-within:border-[var(--border-strong)]">
            <input
              id="bin-prefix-input"
              type="text"
              inputMode="numeric"
              autoComplete="off"
              aria-label="First 6 to 8 card digits (BIN)"
              placeholder="e.g. 438628"
              value={binInput}
              onChange={(e) => handleBinChange(e.target.value)}
              onPaste={handleBinPaste}
              className="w-24 shrink-0 bg-transparent mono text-xs font-medium tracking-wider text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:outline-none tabular-nums"
            />
            <span
              aria-hidden="true"
              className="ml-auto hidden truncate mono text-[11px] tracking-wider text-[var(--ink-muted)] select-none sm:inline"
            >
              {binInput ? `${formattedPrefix} ${maskedTail}` : maskedTail}
            </span>
          </div>

          <button
            type="submit"
            disabled={binBusy || binInput.length < 6}
            className="cta-primary inline-flex shrink-0 items-center gap-1 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors disabled:opacity-40"
          >
            <Search className="h-3 w-3" />
            {binBusy ? "Checking…" : "Identify"}
          </button>
        </form>

        {binError && (
          <div className="mt-2">
            <ErrorAlert message={binError} onDismiss={() => setBinError(null)} />
          </div>
        )}

        {binResult && (
          <div
            data-testid="bin-identified-badge"
            className="mt-2 space-y-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-2 text-[11px] animate-stagger-1"
          >
            <div className="flex flex-wrap items-center justify-between gap-1.5">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge
                  tone={binResult.registry_match ? "emerald" : "amber"}
                  icon={<ShieldCheck className="h-3 w-3 shrink-0" />}
                >
                  {[
                    binResult.issuer ?? "Unlisted Bank",
                    binResult.card_type === "debit"
                      ? "Debit"
                      : binResult.card_type === "credit"
                        ? "Credit"
                        : "Card",
                    binResult.network,
                    binResult.card_tier,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </Badge>
                <span className="mono text-[10px] text-[var(--ink-muted)] tabular-nums">
                  BIN {binResult.bin_prefix}••
                </span>
              </div>
              {binResult.registry_match && (
                <span
                  style={{ color: "var(--sem-emerald-ink)" }}
                  className="text-[10px] font-medium"
                >
                  Contract auto-selected
                </span>
              )}
            </div>
            {binResult.upload_prompt && !binResult.registry_match && (
              <p style={{ color: "var(--sem-amber-ink)" }} className="text-[11px] leading-snug">
                {binResult.upload_prompt}
              </p>
            )}
          </div>
        )}
      </div>

      {/* 2. 1-Click Any-Bank Live MITC / Debit Schedule PDF Upload Dropzone */}
      <div className="overflow-hidden rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)]">
        <button
          type="button"
          aria-expanded={uploadOpen}
          onClick={() => setUploadOpen((v) => !v)}
          className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs font-medium text-[var(--ink-primary)] transition-colors hover:bg-[var(--bg-elevated)]"
        >
          <span className="inline-flex min-w-0 items-center gap-1.5">
            <FileUp className="h-3.5 w-3.5 shrink-0 text-[var(--ink-secondary)]" />
            <span className="truncate">
              Bank not listed? Upload any Indian Bank MITC / Debit Schedule PDF
            </span>
          </span>
          {uploadOpen ? (
            <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[var(--ink-muted)]" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[var(--ink-muted)]" />
          )}
        </button>

        <div className="accordion-grid" data-open={uploadOpen ? "true" : "false"}>
          <div className="accordion-inner">
            <form
              onSubmit={(e) => void handleLivePdfUpload(e)}
              className="space-y-2.5 border-t border-[var(--border-hairline)] p-3 text-xs"
            >
              {uploadStage && (
                <div className="space-y-1">
                  <div className="top-loading-bar rounded-full" aria-hidden="true" />
                  <p className="mono text-[11px] text-[var(--ink-secondary)]">{uploadStage}</p>
                </div>
              )}

              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setUploadDragging(true);
                }}
                onDragLeave={() => setUploadDragging(false)}
                onDrop={handlePdfDrop}
                onClick={() => uploadFileRef.current?.click()}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    uploadFileRef.current?.click();
                  }
                }}
                className={`flex cursor-pointer flex-col items-center justify-center rounded-md border border-dashed px-3 py-3 text-center transition-colors ${
                  uploadDragging
                    ? "border-[var(--border-strong)] bg-[var(--bg-elevated)]"
                    : "border-[var(--border-hairline)] bg-[var(--bg-surface)] hover:border-[var(--border-strong)]"
                }`}
              >
                <Upload className="mb-1 h-4 w-4 text-[var(--ink-secondary)]" />
                <span className="font-medium text-[var(--ink-primary)]">
                  {uploadFile
                    ? `${uploadFile.name} (${(uploadFile.size / 1024).toFixed(0)} KB)`
                    : "Drop public bank MITC / Debit Schedule PDF or click to browse"}
                </span>
                <span className="mt-0.5 text-[10px] text-[var(--ink-muted)]">
                  Public issuer fee schedules only — live Gemini compilation runs immediately
                </span>
                <input
                  ref={uploadFileRef}
                  type="file"
                  aria-label="Upload public bank MITC or Debit Schedule PDF"
                  accept="application/pdf,.pdf"
                  className="hidden"
                  onChange={(e) => {
                    setUploadError(null);
                    setUploadFile(e.target.files?.[0] ?? null);
                  }}
                />
              </div>

              <div className="grid gap-2 sm:grid-cols-2">
                <label className="block">
                  <span className="text-[11px] font-medium text-[var(--ink-secondary)]">
                    Bank / Issuer
                  </span>
                  <input
                    required
                    placeholder="e.g. Kotak Mahindra Bank"
                    value={uploadIssuer}
                    onChange={(e) => setUploadIssuer(e.target.value)}
                    className={INPUT_CLASS}
                  />
                </label>
                <label className="block">
                  <span className="text-[11px] font-medium text-[var(--ink-secondary)]">
                    Card / Schedule Name
                  </span>
                  <input
                    required
                    placeholder="e.g. 811 Debit Card SOC"
                    value={uploadProduct}
                    onChange={(e) => setUploadProduct(e.target.value)}
                    className={INPUT_CLASS}
                  />
                </label>
              </div>

              <div className="grid gap-2 sm:grid-cols-2">
                <label className="block">
                  <span className="text-[11px] font-medium text-[var(--ink-secondary)]">
                    Card Type
                  </span>
                  <select
                    aria-label="Uploaded Schedule Card Type"
                    value={uploadCardType}
                    onChange={(e) => setUploadCardType(e.target.value as CardType)}
                    className={INPUT_CLASS}
                  >
                    <option value="credit">Credit Card</option>
                    <option value="debit">Debit Card</option>
                  </select>
                </label>
                <label className="block">
                  <span className="text-[11px] font-medium text-[var(--ink-secondary)]">
                    Document Kind
                  </span>
                  <select
                    aria-label="Uploaded Schedule Document Kind"
                    value={uploadKind}
                    onChange={(e) => setUploadKind(e.target.value)}
                    className={INPUT_CLASS}
                  >
                    <option value="mitc">MITC</option>
                    <option value="schedule_of_charges">Schedule of Charges</option>
                    <option value="kfs">Key Fact Statement (KFS)</option>
                    <option value="revision_notice">Revision Notice</option>
                  </select>
                </label>
              </div>

              {uploadError && (
                <ErrorAlert message={uploadError} onDismiss={() => setUploadError(null)} />
              )}

              {uploadSuccess && (
                <div
                  style={{
                    backgroundColor: "var(--sem-emerald-bg)",
                    borderColor: "var(--sem-emerald-border)",
                    color: "var(--sem-emerald-ink)",
                  }}
                  className="flex items-start gap-2 rounded-md border px-2.5 py-2 text-[11px]"
                >
                  <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>{uploadSuccess}</span>
                </div>
              )}

              <button
                type="submit"
                disabled={Boolean(uploadStage) || !uploadFile}
                className="cta-primary w-full rounded-md px-3 py-1.5 text-xs font-semibold transition-colors disabled:opacity-40"
              >
                {uploadStage ?? "Upload & Compile Live Contract"}
              </button>
            </form>
          </div>
        </div>
      </div>
    </div>
  );
}
