import { type DragEvent, type FormEvent, useEffect, useRef, useState } from "react";
import { CheckCircle2, FileUp, Upload, X } from "lucide-react";
import { runLiveExtraction, uploadPublicPdf } from "../api";
import type { CardType, DocumentRecord } from "../types";
import { ErrorAlert } from "./ui";

interface Props {
  open: boolean;
  initialIssuer?: string;
  initialProduct?: string;
  initialCardType?: CardType;
  onClose: () => void;
  onContractUploadedAndCompiled: (doc: DocumentRecord) => void;
  onRefreshCatalog?: () => Promise<void>;
}

const INPUT_CLASS =
  "mt-1 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--border-strong)]";

export function BankPdfUploadModal({
  open,
  initialIssuer = "",
  initialProduct = "",
  initialCardType = "credit",
  onClose,
  onContractUploadedAndCompiled,
  onRefreshCatalog,
}: Props) {
  const [dragging, setDragging] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [issuer, setIssuer] = useState(initialIssuer);
  const [productName, setProductName] = useState(initialProduct);
  const [cardType, setCardType] = useState<CardType>(initialCardType);
  const [docKind, setDocKind] = useState("mitc");
  const [stage, setStage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) return;
    setIssuer(initialIssuer);
    setProductName(initialProduct);
    setCardType(initialCardType);
    setDocKind(initialCardType === "debit" ? "schedule_of_charges" : "mitc");
    setError(null);
    setNotice(null);
  }, [open, initialIssuer, initialProduct, initialCardType]);

  useEffect(() => {
    if (!open) return;
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape" && !stage) {
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [open, stage, onClose]);

  if (!open) return null;

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setDragging(false);
    const dropped = e.dataTransfer.files?.[0] ?? null;
    if (!dropped) return;
    if (
      dropped.type !== "application/pdf" &&
      !dropped.name.toLowerCase().endsWith(".pdf")
    ) {
      setError("Please upload an official public bank PDF schedule (.pdf).");
      return;
    }
    setError(null);
    setFile(dropped);
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!file) {
      setError("Choose an official bank MITC or Debit Card Schedule PDF first.");
      return;
    }
    if (!issuer.trim() || !productName.trim()) {
      setError("Enter both Bank / Issuer and Card / Schedule Name.");
      return;
    }

    setError(null);
    setNotice(null);
    try {
      setStage("Step 1/2: Validating & rendering PDF…");
      const fd = new FormData();
      fd.append("file", file);
      fd.append("issuer", issuer.trim());
      fd.append("product_name", productName.trim());
      fd.append("card_type", cardType);
      fd.append("document_kind", docKind);
      const uploaded = await uploadPublicPdf(fd);
      const doc = uploaded.document;
      if (!doc) {
        throw new Error(uploaded.message || "PDF upload did not return a document record.");
      }

      setStage("Step 2/2: Compiling verified rules with Gemini…");
      const report = await runLiveExtraction(doc.document_id);
      const verifiedCount = report.summary_counts.verified_textual_structural ?? 0;

      if (onRefreshCatalog) {
        await onRefreshCatalog();
      }
      onContractUploadedAndCompiled(doc);
      setNotice(`Compiled ${doc.issuer} — ${doc.product_name} (${verifiedCount} verified rules).`);
      setFile(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setStage(null);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 no-print"
      role="dialog"
      aria-modal="true"
      aria-labelledby="upload-pdf-modal-title"
    >
      <div
        className="fixed inset-0 bg-black/65 backdrop-blur-[1px]"
        onClick={() => {
          if (!stage) onClose();
        }}
        aria-hidden="true"
      />

      <div
        style={{ boxShadow: "var(--shadow-elevated)" }}
        className="surface-card animate-popover-in relative z-10 w-full max-w-lg overflow-hidden rounded-xl border"
      >
        <div className="flex items-center justify-between gap-3 border-b border-[var(--border-hairline)] px-4 py-3">
          <div className="flex items-center gap-2">
            <FileUp className="h-4 w-4 text-[var(--ink-secondary)]" />
            <h2
              id="upload-pdf-modal-title"
              className="text-sm font-semibold tracking-tight text-[var(--ink-primary)]"
            >
              Upload Indian Bank Fee Schedule PDF
            </h2>
          </div>
          <button
            type="button"
            disabled={Boolean(stage)}
            aria-label="Close upload modal"
            onClick={onClose}
            className="rounded-md p-1 text-[var(--ink-muted)] hover:bg-[var(--bg-elevated)] hover:text-[var(--ink-primary)] disabled:opacity-40"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-3.5 p-4 text-xs">
          {stage && (
            <div className="space-y-1">
              <div className="top-loading-bar rounded-full" aria-hidden="true" />
              <p className="mono text-[11px] text-[var(--ink-secondary)]">{stage}</p>
            </div>
          )}

          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={handleDrop}
            onClick={() => fileInputRef.current?.click()}
            role="button"
            tabIndex={0}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                fileInputRef.current?.click();
              }
            }}
            className={`flex cursor-pointer flex-col items-center justify-center rounded-lg border border-dashed px-4 py-5 text-center transition-colors ${
              dragging
                ? "border-[var(--border-strong)] bg-[var(--bg-elevated)]"
                : "border-[var(--border-hairline)] bg-[var(--bg-inset)] hover:border-[var(--border-strong)]"
            }`}
          >
            <Upload className="mb-1.5 h-5 w-5 text-[var(--ink-secondary)]" />
            <span className="font-medium text-[var(--ink-primary)]">
              {file
                ? `${file.name} (${(file.size / 1024).toFixed(0)} KB)`
                : "Drop public bank MITC or Debit Schedule PDF, or click to browse"}
            </span>
            <span className="mt-1 text-[11px] text-[var(--ink-muted)]">
              Public bank schedules only — never upload personal monthly statements
            </span>
            <input
              ref={fileInputRef}
              type="file"
              aria-label="Upload public bank MITC or Debit Schedule PDF"
              accept="application/pdf,.pdf"
              className="hidden"
              onChange={(e) => {
                setError(null);
                setFile(e.target.files?.[0] ?? null);
              }}
            />
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="font-medium text-[var(--ink-secondary)]">Bank / Issuer</span>
              <input
                required
                placeholder="e.g. State Bank of India"
                value={issuer}
                onChange={(e) => setIssuer(e.target.value)}
                className={INPUT_CLASS}
              />
            </label>
            <label className="block">
              <span className="font-medium text-[var(--ink-secondary)]">
                Card / Schedule Name
              </span>
              <input
                required
                placeholder="e.g. RuPay Debit Card Schedule"
                value={productName}
                onChange={(e) => setProductName(e.target.value)}
                className={INPUT_CLASS}
              />
            </label>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="font-medium text-[var(--ink-secondary)]">Card Type</span>
              <select
                aria-label="Uploaded Schedule Card Type"
                value={cardType}
                onChange={(e) => setCardType(e.target.value as CardType)}
                className={INPUT_CLASS}
              >
                <option value="credit">Credit Card</option>
                <option value="debit">Debit Card</option>
              </select>
            </label>
            <label className="block">
              <span className="font-medium text-[var(--ink-secondary)]">Document Kind</span>
              <select
                aria-label="Uploaded Schedule Document Kind"
                value={docKind}
                onChange={(e) => setDocKind(e.target.value)}
                className={INPUT_CLASS}
              >
                <option value="mitc">MITC</option>
                <option value="schedule_of_charges">Schedule of Charges</option>
                <option value="kfs">Key Fact Statement (KFS)</option>
                <option value="revision_notice">Revision Notice</option>
              </select>
            </label>
          </div>

          {error && <ErrorAlert message={error} onDismiss={() => setError(null)} />}

          {notice && (
            <div
              style={{
                backgroundColor: "var(--sem-emerald-bg)",
                borderColor: "var(--sem-emerald-border)",
                color: "var(--sem-emerald-ink)",
              }}
              className="flex items-start gap-2 rounded-md border px-3 py-2 text-[11px]"
            >
              <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{notice}</span>
            </div>
          )}

          <div className="flex items-center justify-end gap-2 border-t border-[var(--border-hairline)] pt-3">
            <button
              type="button"
              disabled={Boolean(stage)}
              onClick={onClose}
              className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-3 py-1.5 text-xs font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)] disabled:opacity-40"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={Boolean(stage) || !file}
              className="cta-primary rounded-md px-3.5 py-1.5 text-xs font-semibold transition-colors disabled:opacity-40"
            >
              {stage ?? "Upload & Compile PDF"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
