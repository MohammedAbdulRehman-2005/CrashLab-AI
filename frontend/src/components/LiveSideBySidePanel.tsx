import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowUpRight,
  Calculator,
  Clock,
  Code2,
  Cpu,
  ExternalLink,
  GitCompare,
  Play,
  Sparkles,
} from "lucide-react";
import { fetchLatestSideBySide, getPageCropUrl, runLiveSideBySide } from "../api";
import type {
  DocumentRecord,
  EvaluationDatasetCaseMeta,
  EvidenceJumpTarget,
  LiveSideBySideRequest,
  LiveSideBySideResponse,
  LiveSideBySideSystemResult,
} from "../types";
import { Badge, EmptyState, ErrorAlert, Panel } from "./ui";
import { ConflictingClausesAlert, CroppedEvidenceImage } from "./ForensicEvidence";
import {
  formatDateShort,
  formatHumanLabel,
  formatInr,
  shortHash,
} from "../utils/format";

const DEFAULT_SHOWCASE_CASE_ID = "ho_06_icici_mmt_pre_nov2026_historical_abstain";

interface Props {
  documents: DocumentRecord[];
  datasetCases: EvaluationDatasetCaseMeta[];
  defaultShowcaseCaseId?: string | null;
  onJumpToEvidence?: (target: EvidenceJumpTarget) => void;
}

function outcomeBadgeTone(outcome: string): "emerald" | "amber" | "rose" | "neutral" {
  if (outcome === "computed") return "emerald";
  if (outcome === "abstain") return "amber";
  if (outcome === "error") return "rose";
  return "neutral";
}

function formatMs(val: string | number | null | undefined): string {
  if (val === null || val === undefined || val === "") return "—";
  const n = Number(val);
  return Number.isNaN(n) ? String(val) : `${n.toFixed(0)} ms`;
}

function formatUsd(val: string | number | null | undefined): string {
  if (val === null || val === undefined || val === "") return "—";
  const n = Number(val);
  return Number.isNaN(n) ? String(val) : `$${n.toFixed(5)}`;
}

function SystemResultCard({
  title,
  subtitle,
  accent,
  data,
  onJumpToEvidence,
}: {
  title: string;
  subtitle: string;
  accent: "neutral" | "emerald";
  data: LiveSideBySideSystemResult;
  onJumpToEvidence?: (target: EvidenceJumpTarget) => void;
}) {
  return (
    <div className="min-w-0 space-y-3.5 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-4">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-[var(--border-hairline)] pb-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={accent === "emerald" ? "emerald" : "neutral"}>
              Sys {data.system_id}
            </Badge>
            <h3 className="text-xs font-semibold text-[var(--ink-primary)]">{title}</h3>
          </div>
          <p className="mt-1 mono text-[11px] text-[var(--ink-muted)]">
            {subtitle} · {data.model_id}
          </p>
        </div>
        <Badge tone={outcomeBadgeTone(data.outcome)}>{formatHumanLabel(data.outcome)}</Badge>
      </div>

      {/* Monetary & Error Strip */}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
        <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-2.5">
          <div className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
            Output
          </div>
          <div className="mt-1 mono text-base font-semibold text-[var(--ink-primary)] tabular-nums">
            {data.outcome === "abstain" ? "ABSTAIN" : formatInr(data.total_amount_inr)}
          </div>
          <div className="mt-0.5 mono text-[10px] text-[var(--ink-muted)] tabular-nums">
            Base {formatInr(data.base_amount_inr)} · GST {formatInr(data.gst_amount_inr)}
          </div>
        </div>

        <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-2.5">
          <div className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
            Exact INR Error
          </div>
          <div
            style={{
              color:
                data.exact_inr_error === "0.00"
                  ? "var(--sem-emerald-ink)"
                  : data.exact_inr_error != null
                    ? "var(--sem-rose-ink)"
                    : "var(--ink-secondary)",
            }}
            className="mt-1 mono text-base font-semibold tabular-nums"
          >
            {data.exact_inr_error != null ? formatInr(data.exact_inr_error) : "—"}
          </div>
          {data.delta_vs_direct_gemini_inr != null && (
            <div className="mt-0.5 mono text-[10px] text-[var(--ink-secondary)] tabular-nums">
              Δ vs Sys A: {formatInr(data.delta_vs_direct_gemini_inr)}
            </div>
          )}
        </div>

        <div className="col-span-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-2.5 sm:col-span-1">
          <div className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
            Verified Evidence
          </div>
          <div className="mt-1 mono text-base font-semibold text-[var(--ink-primary)] tabular-nums">
            {data.evidence_verified_count} / {data.evidence_total_count}
          </div>
          <div className="mt-0.5 text-[10px] text-[var(--ink-muted)]">PDF citations</div>
        </div>
      </div>

      {/* Telemetry Strip */}
      <div className="grid grid-cols-2 gap-2 text-[11px] sm:grid-cols-4">
        <div className="rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5">
          <span className="block text-[9px] uppercase tracking-wider text-[var(--ink-muted)]">
            Latency
          </span>
          <span className="mono font-medium text-[var(--ink-primary)] tabular-nums">
            {formatMs(data.latency_ms)}
          </span>
        </div>
        <div className="rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5">
          <span className="block text-[9px] uppercase tracking-wider text-[var(--ink-muted)]">
            P50 / P95
          </span>
          <span className="mono text-[var(--ink-secondary)] tabular-nums">
            {formatMs(data.latency_p50_ms)} / {formatMs(data.latency_p95_ms)}
          </span>
        </div>
        <div className="rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5">
          <span className="block text-[9px] uppercase tracking-wider text-[var(--ink-muted)]">
            Tokens
          </span>
          <span className="mono font-medium text-[var(--ink-primary)] tabular-nums">
            {data.total_tokens.toLocaleString("en-IN")}
          </span>
          <span className="block mono text-[9px] text-[var(--ink-muted)] tabular-nums">
            {data.input_tokens} in / {data.output_tokens} out
          </span>
        </div>
        <div className="rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5">
          <span className="block text-[9px] uppercase tracking-wider text-[var(--ink-muted)]">
            Est. Cost
          </span>
          <span className="mono text-[var(--ink-secondary)] tabular-nums">
            {formatUsd(data.estimated_cost_usd)}
          </span>
        </div>
      </div>

      {data.abstention_reason && (
        <div
          style={{
            backgroundColor: "var(--sem-amber-bg)",
            borderColor: "var(--sem-amber-border)",
            color: "var(--sem-amber-ink)",
          }}
          className="rounded-md border px-3 py-2 text-xs"
        >
          <strong className="font-medium">Abstention / Note: </strong>
          {data.abstention_reason}
        </div>
      )}

      {data.validation_failures.length > 0 && (
        <div
          style={{
            backgroundColor: "var(--sem-rose-bg)",
            borderColor: "var(--sem-rose-border)",
            color: "var(--sem-rose-ink)",
          }}
          className="rounded-md border px-3 py-2 text-[11px]"
        >
          <div className="font-medium uppercase tracking-wider">
            Validation Issues ({data.validation_failures.length})
          </div>
          <ul className="mt-1 list-disc space-y-0.5 pl-4">
            {data.validation_failures.map((vf, idx) => (
              <li key={idx}>{vf}</li>
            ))}
          </ul>
        </div>
      )}

      {/* Deterministic Decimal Trace */}
      {(() => {
        const traceSteps = data.decimal_calculation_trace ?? data.decimal_trace ?? [];
        if (traceSteps.length === 0) return null;
        return (
          <div className="space-y-1.5">
            <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-secondary)]">
              <Calculator className="h-3.5 w-3.5" />
              Step-by-Step Python Decimal Trace
            </div>
            <ol className="space-y-1.5">
              {traceSteps.map((st, idx) => (
                <li
                  key={idx}
                  className="rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-2 text-[11px]"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-medium text-[var(--ink-primary)]">
                      {idx + 1}. {st.step ?? "step"}
                    </span>
                    <span className="mono font-semibold text-[var(--ink-primary)] tabular-nums">
                      {st.value ?? "—"}
                    </span>
                  </div>
                  {st.formula && (
                    <div className="mt-0.5 break-words mono text-[10px] text-[var(--ink-muted)]">
                      {st.formula}
                    </div>
                  )}
                </li>
              ))}
            </ol>
          </div>
        );
      })()}

      {/* Verified Citations with White-Matted Cropped PDF PNGs */}
      {data.verified_citations && data.verified_citations.length > 0 && (
        <div className="space-y-2">
          <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-secondary)]">
            Verified Cropped Evidence ({data.verified_citations.length})
          </div>
          {data.verified_citations.slice(0, 3).map((cit, idx) => {
            const docTarget = cit.registry_document_id ?? cit.document_id ?? null;
            const cropSrc =
              cit.crop_image_url ??
              (docTarget
                ? getPageCropUrl(docTarget, cit.page_number, {
                    bbox: cit.quote_bbox,
                    quote: cit.source_quote,
                  })
                : null);
            return (
              <div
                key={idx}
                className="space-y-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-2.5 text-[11px]"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="mono text-[var(--ink-secondary)] tabular-nums">
                    Page {cit.page_number}
                  </span>
                  {onJumpToEvidence && docTarget && (
                    <button
                      type="button"
                      onClick={() =>
                        onJumpToEvidence({
                          documentId: docTarget,
                          pageNumber: cit.page_number,
                          quote: cit.source_quote,
                        })
                      }
                      className="inline-flex items-center gap-0.5 text-[10px] font-medium text-[var(--ink-primary)] hover:underline no-print"
                    >
                      Inspect PDF Page {cit.page_number}
                      <ArrowUpRight className="h-3 w-3" />
                    </button>
                  )}
                </div>
                {cropSrc && (
                  <CroppedEvidenceImage
                    src={cropSrc}
                    alt={`Cropped live side-by-side PDF evidence on page ${cit.page_number}`}
                    pageNumber={cit.page_number}
                    bbox={cit.quote_bbox}
                    matchStrategy={cit.match_strategy}
                    isApproximateMatch={cit.is_approximate_match}
                    compact
                    onClick={
                      onJumpToEvidence && docTarget
                        ? () =>
                            onJumpToEvidence({
                              documentId: docTarget,
                              pageNumber: cit.page_number,
                              quote: cit.source_quote,
                            })
                        : undefined
                    }
                  />
                )}
                <blockquote className="border-l-2 border-[var(--border-strong)] pl-2 mono text-[10px] text-[var(--ink-secondary)]">
                  “{cit.source_quote}”
                </blockquote>
              </div>
            );
          })}
        </div>
      )}

      {/* Expandable Forensic JSON Artifacts */}
      <div className="space-y-2 border-t border-[var(--border-hairline)] pt-3">
        {(() => {
          const compiledRules =
            data.compiled_pydantic_rules ?? data.compiled_rule_schemas ?? [];
          if (compiledRules.length === 0) return null;
          return (
            <details className="rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2">
              <summary className="flex cursor-pointer items-center gap-1.5 text-[11px] font-medium text-[var(--ink-primary)] hover:underline">
                <Cpu className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                Compiled Pydantic Rule Schemas ({compiledRules.length})
              </summary>
              <pre className="mt-2 max-h-56 overflow-auto mono text-[10px] text-[var(--ink-secondary)]">
                {JSON.stringify(compiledRules, null, 2)}
              </pre>
            </details>
          );
        })()}

        {data.raw_extracted_json !== undefined && data.raw_extracted_json !== null && (
          <details className="rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2">
            <summary className="flex cursor-pointer items-center gap-1.5 text-[11px] font-medium text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]">
              <Code2 className="h-3.5 w-3.5" />
              Raw Extracted JSON (Gemini Helium)
            </summary>
            <pre className="mt-2 max-h-56 overflow-auto mono text-[10px] text-[var(--ink-secondary)]">
              {JSON.stringify(data.raw_extracted_json, null, 2)}
            </pre>
          </details>
        )}

        {data.raw_response !== undefined && data.raw_response !== null && (
          <details className="rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2">
            <summary className="flex cursor-pointer items-center gap-1.5 text-[11px] font-medium text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]">
              <Code2 className="h-3.5 w-3.5" />
              Raw Direct Gemini Response JSON
            </summary>
            <pre className="mt-2 max-h-56 overflow-auto mono text-[10px] text-[var(--ink-secondary)]">
              {JSON.stringify(data.raw_response, null, 2)}
            </pre>
          </details>
        )}
      </div>
    </div>
  );
}

export function LiveSideBySidePanel({
  documents,
  datasetCases,
  defaultShowcaseCaseId,
  onJumpToEvidence,
}: Props) {
  const [targetType, setTargetType] = useState<"case" | "document">("case");
  const [selectedCaseId, setSelectedCaseId] = useState<string>("");
  const [userPickedCase, setUserPickedCase] = useState<boolean>(false);
  const [selectedDocId, setSelectedDocId] = useState<string>("");
  const [chargeType, setChargeType] = useState<string>("foreign_transaction_fee");
  const [includeCarbon, setIncludeCarbon] = useState<boolean>(false);

  const [latest, setLatest] = useState<LiveSideBySideResponse | null>(null);
  const [loadingLatest, setLoadingLatest] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const officialDocs = useMemo(
    () => documents.filter((d) => d.provenance === "live_official_fetch"),
    [documents],
  );

  useEffect(() => {
    if (userPickedCase || datasetCases.length === 0) return;
    const preferredIds = [
      latest?.case_id,
      latest?.default_showcase_case_id,
      defaultShowcaseCaseId,
      DEFAULT_SHOWCASE_CASE_ID,
    ].filter((v): v is string => Boolean(v));
    const matched = preferredIds.find((id) =>
      datasetCases.some((c) => c.case_id === id),
    );
    const chosen = matched ?? datasetCases[0].case_id;
    if (chosen && chosen !== selectedCaseId) {
      setSelectedCaseId(chosen);
    }
  }, [
    datasetCases,
    latest?.case_id,
    latest?.default_showcase_case_id,
    defaultShowcaseCaseId,
    selectedCaseId,
    userPickedCase,
  ]);

  useEffect(() => {
    if (!selectedDocId && officialDocs.length > 0) {
      setSelectedDocId(officialDocs[0].document_id);
    }
  }, [officialDocs, selectedDocId]);

  const loadLatest = useCallback(async () => {
    setLoadingLatest(true);
    try {
      const data = await fetchLatestSideBySide();
      setLatest(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoadingLatest(false);
    }
  }, []);

  useEffect(() => {
    void loadLatest();
  }, [loadLatest]);

  async function handleRunLive() {
    setRunning(true);
    setError(null);
    try {
      const payload: LiveSideBySideRequest = {
        include_carbon: includeCarbon,
      };
      if (targetType === "case" && selectedCaseId) {
        payload.case_id = selectedCaseId;
      } else if (targetType === "document" && selectedDocId) {
        payload.document_id = selectedDocId;
        payload.charge_type = chargeType;
      }
      const res = await runLiveSideBySide(payload);
      setLatest(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRunning(false);
    }
  }

  return (
    <Panel
      title={
        <span className="inline-flex items-center gap-2">
          <GitCompare className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
          Live Side-by-Side Proof — Direct Gemini (Sys A) vs. CrashLab Compiler (Sys C/D)
        </span>
      }
      subtitle="Live Gemini Interactions API execution strictly on registered official PDFs"
    >
      <div className="space-y-4">
        {running && <div className="top-loading-bar rounded-full" aria-hidden="true" />}

        {/* Controls Bar */}
        <div className="flex flex-wrap items-end gap-3 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3 text-xs no-print">
          <div className="inline-flex rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-0.5">
            <button
              type="button"
              onClick={() => setTargetType("case")}
              className={`rounded px-2.5 py-1 text-[11px] font-medium transition-colors ${
                targetType === "case"
                  ? "bg-[var(--bg-elevated)] text-[var(--ink-primary)]"
                  : "text-[var(--ink-muted)] hover:text-[var(--ink-secondary)]"
              }`}
            >
              Benchmark Case
            </button>
            <button
              type="button"
              onClick={() => setTargetType("document")}
              disabled={officialDocs.length === 0}
              className={`rounded px-2.5 py-1 text-[11px] font-medium transition-colors disabled:opacity-40 ${
                targetType === "document"
                  ? "bg-[var(--bg-elevated)] text-[var(--ink-primary)]"
                  : "text-[var(--ink-muted)] hover:text-[var(--ink-secondary)]"
              }`}
            >
              Official PDF ({officialDocs.length})
            </button>
          </div>

          {targetType === "case" ? (
            <label className="min-w-[220px] flex-1">
              <span className="block text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                Real-PDF Benchmark Case
              </span>
              <select
                aria-label="Live Side-by-Side Case"
                value={selectedCaseId}
                onChange={(e) => {
                  setUserPickedCase(true);
                  setSelectedCaseId(e.target.value);
                }}
                className="mt-1 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)]"
              >
                {datasetCases.length === 0 ? (
                  <option value="">Default real-PDF case</option>
                ) : (
                  datasetCases.map((c) => (
                    <option key={c.case_id} value={c.case_id}>
                      [{c.split}] {c.case_id} — {c.issuer} ({formatHumanLabel(c.charge_type)})
                    </option>
                  ))
                )}
              </select>
            </label>
          ) : (
            <>
              <label className="min-w-[200px] flex-1">
                <span className="block text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                  Official PDF
                </span>
                <select
                  aria-label="Live Side-by-Side Official PDF"
                  value={selectedDocId}
                  onChange={(e) => setSelectedDocId(e.target.value)}
                  className="mt-1 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)]"
                >
                  {officialDocs.map((d) => (
                    <option key={d.document_id} value={d.document_id}>
                      {d.issuer} — {d.product_name} ({d.page_count}p)
                    </option>
                  ))}
                </select>
              </label>
              <label className="min-w-[160px]">
                <span className="block text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                  Rule / Charge Type
                </span>
                <select
                  aria-label="Live Side-by-Side Charge Type"
                  value={chargeType}
                  onChange={(e) => setChargeType(e.target.value)}
                  className="mt-1 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)]"
                >
                  <option value="foreign_transaction_fee">Foreign Transaction Fee</option>
                  <option value="late_fee_slab">Late Fee Slab</option>
                  <option value="cash_advance_charge">Cash Advance Charge</option>
                  <option value="tax_rule">Tax Rule (GST)</option>
                  <option value="renewal_fee">Renewal Fee</option>
                </select>
              </label>
            </>
          )}

          <label className="inline-flex items-center gap-1.5 py-1.5 text-xs text-[var(--ink-secondary)]">
            <input
              type="checkbox"
              checked={includeCarbon}
              onChange={(e) => setIncludeCarbon(e.target.checked)}
            />
            Include Carbon (Sys D)
          </label>

          <button
            type="button"
            disabled={running}
            onClick={() => void handleRunLive()}
            className="cta-primary inline-flex items-center gap-1.5 rounded-md px-3.5 py-1.5 text-xs font-semibold transition-colors disabled:opacity-40"
          >
            <Play className="h-3.5 w-3.5" />
            {running ? "Running Live A vs C…" : "Run Live Side-by-Side"}
          </button>
        </div>

        {error && <ErrorAlert message={error} onDismiss={() => setError(null)} />}

        {/* Pending State */}
        {!loadingLatest && (!latest || latest.status === "pending_measurement") && (
          <EmptyState
            icon={<Clock style={{ color: "var(--sem-amber-ink)" }} className="h-7 w-7" />}
            title="Live Side-by-Side: Pending measurement"
            description={
              latest?.message ??
              "No live side-by-side comparison recorded yet. Select a benchmark case or official PDF above and run live."
            }
          />
        )}

        {/* Measured Output */}
        {latest && latest.status === "measured" && latest.direct_gemini && latest.crashlab_compiler && (
          <div className="space-y-3.5 animate-stagger-1">
            {latest.source_document && (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] px-3 py-2 text-[11px]">
                <div className="flex flex-wrap items-center gap-2 text-[var(--ink-secondary)]">
                  <Badge tone="emerald">
                    {latest.source_document.provenance ?? "live_official_fetch"}
                  </Badge>
                  <span className="font-medium text-[var(--ink-primary)]">
                    {latest.source_document.issuer} — {latest.source_document.product_name}
                  </span>
                  <span className="mono text-[var(--ink-muted)] tabular-nums">
                    SHA-256: {shortHash(latest.source_document.document_sha256, 12)}
                  </span>
                  {latest.expected_outcome && (
                    <Badge tone={latest.expected_outcome === "abstain" ? "amber" : "neutral"}>
                      Gold:{" "}
                      {latest.expected_outcome === "abstain"
                        ? "ABSTAIN"
                        : formatInr(latest.expected_amount_inr)}
                    </Badge>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-3 mono text-[10px] text-[var(--ink-muted)] tabular-nums">
                  <span>
                    {latest.run_id} · {formatDateShort(latest.run_timestamp_utc)}
                  </span>
                  {latest.source_document.source_url && (
                    <a
                      href={latest.source_document.source_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1 font-sans text-[var(--ink-primary)] hover:underline"
                    >
                      Official PDF
                      <ExternalLink className="h-3 w-3" />
                    </a>
                  )}
                </div>
              </div>
            )}

            {/* Conflicts if present */}
            {(() => {
              const allConflicts = [
                ...(latest.conflicting_clauses ?? []),
                ...(latest.crashlab_compiler.conflicting_clauses ?? []),
              ];
              if (allConflicts.length === 0) return null;
              return (
                <ConflictingClausesAlert
                  conflicts={allConflicts}
                  documentId={
                    latest.source_document?.registry_document_id ??
                    latest.source_document?.document_id
                  }
                  onJumpToEvidence={onJumpToEvidence}
                />
              );
            })()}

            <div className="grid gap-3.5 lg:grid-cols-2">
              <SystemResultCard
                title="Direct Gemini QA & Calculation"
                subtitle="Unverified single-pass LLM"
                accent="neutral"
                data={latest.direct_gemini}
                onJumpToEvidence={onJumpToEvidence}
              />
              <SystemResultCard
                title="CrashLab Evidence-Grounded Compiler"
                subtitle="Structured Pydantic + Verifier + Python Decimal"
                accent="emerald"
                data={latest.crashlab_compiler}
                onJumpToEvidence={onJumpToEvidence}
              />
            </div>

            {latest.carbon_synthesis && (
              <div className="space-y-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5 font-medium text-[var(--ink-primary)]">
                    <Sparkles className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                    System D: Gemini 4 Carbon Synthesis ({latest.carbon_synthesis.model_id ?? "gemini-4-carbon"})
                  </div>
                  <div className="mono text-[11px] text-[var(--ink-muted)] tabular-nums">
                    +{formatMs(latest.carbon_synthesis.synthesis_latency_ms)} ·{" "}
                    {latest.carbon_synthesis.synthesis_total_tokens.toLocaleString("en-IN")} tokens
                  </div>
                </div>
                {latest.carbon_synthesis.plain_language_assessment && (
                  <p className="leading-relaxed text-[var(--ink-secondary)]">
                    {latest.carbon_synthesis.plain_language_assessment}
                  </p>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </Panel>
  );
}
