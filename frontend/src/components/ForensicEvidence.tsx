import { useEffect, useState } from "react";
import {
  AlertOctagon,
  ArrowUpRight,
  Calculator,
  ChevronDown,
  ChevronRight,
  Code2,
  Cpu,
  Crop,
  ExternalLink,
  ImageOff,
} from "lucide-react";
import type {
  CalculationStep,
  ConflictingClauseFinding,
  EvidenceJumpTarget,
} from "../types";
import { Badge, Panel } from "./ui";
import { Tilt3DCard } from "./Motion3D";
import { shortHash } from "../utils/format";

export type ConflictingClauseItem = ConflictingClauseFinding;

/**
 * Renders an actual PyMuPDF cropped PNG inside a crisp white paper mat
 * (`bg-white p-2 rounded-md border border-zinc-200`) wrapped in subtle 3D
 * perspective lift/glare so real Indian bank PDF tables look sharp and forensic
 * in both Dark and Light themes.
 */
export function CroppedEvidenceImage({
  src,
  alt,
  pageNumber,
  bbox,
  sha256,
  sourceUrl,
  matchStrategy,
  isApproximateMatch,
  onClick,
  compact = false,
}: {
  src: string;
  alt: string;
  pageNumber: number;
  bbox?: [number, number, number, number] | number[] | null;
  sha256?: string | null;
  sourceUrl?: string | null;
  matchStrategy?: string | null;
  isApproximateMatch?: boolean;
  onClick?: () => void;
  compact?: boolean;
}) {
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [src]);

  if (failed) {
    return (
      <div className="flex items-center gap-2 rounded-md border border-dashed border-[var(--border-hairline)] bg-[var(--bg-inset)] px-3 py-2 text-[11px] text-[var(--ink-secondary)]">
        <ImageOff
          style={{ color: "var(--sem-amber-ink)" }}
          className="h-3.5 w-3.5 shrink-0"
        />
        <span>Cropped PDF exhibit unavailable for Page {pageNumber}.</span>
      </div>
    );
  }

  return (
    <Tilt3DCard maxTilt={3.5} liftPx={2} className="rounded-lg">
      <div
        style={
          isApproximateMatch
            ? { borderColor: "var(--sem-amber-border)" }
            : { borderColor: "var(--border-hairline)" }
        }
        className="surface-card overflow-hidden rounded-lg border"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-3 py-1.5 text-[10px]">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1 font-medium text-[var(--ink-primary)] mono tabular-nums">
              <Crop className="h-3 w-3 text-[var(--ink-secondary)]" />
              Exhibit · Page {pageNumber}
            </span>
            {sha256 && (
              <span className="mono text-[var(--ink-muted)] tabular-nums">
                {shortHash(sha256, 10)}
              </span>
            )}
            {isApproximateMatch && (
              <span
                style={{
                  backgroundColor: "var(--sem-amber-bg)",
                  color: "var(--sem-amber-ink)",
                  borderColor: "var(--sem-amber-border)",
                }}
                className="rounded border px-1.5 py-0.5 font-medium"
              >
                Approximate Match (Widened Crop)
              </span>
            )}
            {matchStrategy && (
              <span className="hidden rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-1.5 py-0.5 mono text-[9px] text-[var(--ink-secondary)] sm:inline">
                {matchStrategy}
              </span>
            )}
          </div>
          <div className="flex items-center gap-2.5 mono text-[var(--ink-muted)] tabular-nums">
            {bbox && bbox.length === 4 && (
              <span className="hidden sm:inline">
                [{bbox.map((v) => Math.round(v)).join(", ")}]
              </span>
            )}
            {sourceUrl && (
              <a
                href={sourceUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-0.5 font-sans text-[10px] font-medium text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] no-print"
              >
                Source
                <ExternalLink className="h-2.5 w-2.5" />
              </a>
            )}
            {onClick && (
              <button
                type="button"
                onClick={onClick}
                className="inline-flex items-center gap-0.5 font-sans text-[10px] font-medium text-[var(--ink-primary)] hover:underline no-print"
              >
                Full Page
                <ArrowUpRight className="h-3 w-3" />
              </button>
            )}
          </div>
        </div>
        <div
          className={`bg-[var(--bg-inset)] p-2.5 ${compact ? "max-h-44" : "max-h-72"} overflow-auto`}
        >
          <div
            onClick={onClick}
            role={onClick ? "button" : undefined}
            tabIndex={onClick ? 0 : undefined}
            onKeyDown={
              onClick
                ? (e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onClick();
                    }
                  }
                : undefined
            }
            className={`mx-auto w-fit max-w-full rounded-md border border-zinc-200 bg-white p-2 shadow-sm ${
              onClick ? "cursor-pointer transition-opacity hover:opacity-95" : ""
            }`}
          >
            <img
              src={src}
              alt={alt}
              onError={() => setFailed(true)}
              className="block h-auto max-w-full"
            />
          </div>
        </div>
      </div>
    </Tilt3DCard>
  );
}

/**
 * Explicit CONFLICTING_CLAUSES alert panel distinguishing:
 * - document_metadata_warning (is_blocking=false): amber non-blocking notice; verification still executed.
 * - blocking_rule_conflict (is_blocking=true): rose hard-abstention alert.
 */
export function ConflictingClausesAlert({
  conflicts,
  documentId,
  abstained = false,
  onJumpToEvidence,
}: {
  conflicts: ConflictingClauseItem[];
  documentId?: string | null;
  abstained?: boolean;
  onJumpToEvidence?: (target: EvidenceJumpTarget) => void;
}) {
  if (!conflicts || conflicts.length === 0) return null;

  const isConflictBlocking = (cf: ConflictingClauseItem): boolean => {
    if (cf.conflict_severity === "blocking_rule_conflict" || cf.is_blocking === true) {
      return true;
    }
    if (cf.conflict_severity === "document_metadata_warning" || cf.is_blocking === false) {
      return false;
    }
    return abstained;
  };

  const hasBlocking = conflicts.some(isConflictBlocking);

  return (
    <Panel
      style={{
        borderColor: hasBlocking ? "var(--sem-rose-border)" : "var(--sem-amber-border)",
      }}
      title={
        <span
          style={{ color: hasBlocking ? "var(--sem-rose-ink)" : "var(--sem-amber-ink)" }}
          className="inline-flex items-center gap-2"
        >
          <AlertOctagon className="h-4 w-4 shrink-0" />
          {hasBlocking
            ? `Blocking Rule Conflict (Hard Abstention) — ${conflicts.length} Finding${conflicts.length === 1 ? "" : "s"}`
            : `Document Metadata Warning (Non-Blocking) — ${conflicts.length} Finding${conflicts.length === 1 ? "" : "s"}`}
        </span>
      }
      subtitle={
        hasBlocking
          ? "Contradictory executable contractual parameters detected inside the same PDF. CrashLab enforces hard abstention rather than guessing."
          : "Non-blocking document metadata inconsistency detected across PDF pages (e.g., header publication dates). Deterministic rule verification still executed normally."
      }
    >
      <div className="space-y-3">
        {conflicts.map((cf, idx) => {
          const targetDocId = cf.document_id ?? documentId ?? null;
          const blocking = isConflictBlocking(cf);
          return (
            <div
              key={`${cf.rule_a_id}-${cf.rule_b_id}-${idx}`}
              className="space-y-3 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3 text-xs"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Badge tone={blocking ? "rose" : "amber"}>
                    {blocking
                      ? "Blocking Rule Conflict (Hard Abstention)"
                      : "Document Metadata Warning (Non-Blocking)"}
                  </Badge>
                  <Badge tone="neutral">{cf.finding_code || "CONFLICTING_CLAUSES"}</Badge>
                  <span className="mono text-[11px] text-[var(--ink-muted)]">
                    {cf.conflict_dimension} · {cf.rule_type}
                  </span>
                </div>
                <span
                  style={{ color: blocking ? "var(--sem-rose-ink)" : "var(--sem-amber-ink)" }}
                  className="mono text-[11px] tabular-nums"
                >
                  Page {cf.page_a} vs. Page {cf.page_b}
                </span>
              </div>

              <p className="leading-relaxed text-[var(--ink-secondary)]">{cf.summary}</p>

              <div className="grid gap-3 md:grid-cols-2">
                {/* Clause A */}
                <div className="space-y-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="mono text-[11px] font-medium text-[var(--ink-primary)] tabular-nums">
                      Clause A · Page {cf.page_a}
                    </span>
                    {onJumpToEvidence && targetDocId && (
                      <button
                        type="button"
                        onClick={() =>
                          onJumpToEvidence({
                            documentId: targetDocId,
                            pageNumber: cf.page_a,
                            quote: cf.quote_a,
                          })
                        }
                        className="inline-flex items-center gap-0.5 text-[11px] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] no-print"
                      >
                        Page {cf.page_a}
                        <ArrowUpRight className="h-3 w-3" />
                      </button>
                    )}
                  </div>
                  <div className="rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 mono text-[11px] text-[var(--ink-primary)]">
                    {cf.value_a}
                  </div>
                  <blockquote className="border-l-2 border-[var(--border-strong)] pl-2.5 mono text-[11px] text-[var(--ink-secondary)]">
                    “{cf.quote_a}”
                  </blockquote>
                  {cf.crop_url_a && (
                    <CroppedEvidenceImage
                      src={cf.crop_url_a}
                      alt={`Conflicting Clause A cropped evidence on PDF page ${cf.page_a}`}
                      pageNumber={cf.page_a}
                      compact
                      onClick={
                        onJumpToEvidence && targetDocId
                          ? () =>
                              onJumpToEvidence({
                                documentId: targetDocId,
                                pageNumber: cf.page_a,
                                quote: cf.quote_a,
                              })
                          : undefined
                      }
                    />
                  )}
                </div>

                {/* Clause B */}
                <div className="space-y-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="mono text-[11px] font-medium text-[var(--ink-primary)] tabular-nums">
                      Clause B · Page {cf.page_b}
                    </span>
                    {onJumpToEvidence && targetDocId && (
                      <button
                        type="button"
                        onClick={() =>
                          onJumpToEvidence({
                            documentId: targetDocId,
                            pageNumber: cf.page_b,
                            quote: cf.quote_b,
                          })
                        }
                        className="inline-flex items-center gap-0.5 text-[11px] text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] no-print"
                      >
                        Page {cf.page_b}
                        <ArrowUpRight className="h-3 w-3" />
                      </button>
                    )}
                  </div>
                  <div className="rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 mono text-[11px] text-[var(--ink-primary)]">
                    {cf.value_b}
                  </div>
                  <blockquote className="border-l-2 border-[var(--border-strong)] pl-2.5 mono text-[11px] text-[var(--ink-secondary)]">
                    “{cf.quote_b}”
                  </blockquote>
                  {cf.crop_url_b && (
                    <CroppedEvidenceImage
                      src={cf.crop_url_b}
                      alt={`Conflicting Clause B cropped evidence on PDF page ${cf.page_b}`}
                      pageNumber={cf.page_b}
                      compact
                      onClick={
                        onJumpToEvidence && targetDocId
                          ? () =>
                              onJumpToEvidence({
                                documentId: targetDocId,
                                pageNumber: cf.page_b,
                                quote: cf.quote_b,
                              })
                          : undefined
                      }
                    />
                  )}
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </Panel>
  );
}

type TransparencyTab = "trace" | "compiled" | "raw";

/**
 * Smooth collapsible 3-tab Compiler & Execution Transparency Inspector:
 * (a) Decimal Trace (b) Compiled Pydantic Rule (c) Raw Gemini JSON
 */
export function ExecutionTransparencyInspector({
  calculationSteps,
  compiledRuleSchema,
  rawExtractedRuleJson,
  roundingPolicyText,
  defaultExpanded = true,
}: {
  calculationSteps: CalculationStep[];
  compiledRuleSchema?: Record<string, unknown> | null;
  rawExtractedRuleJson?: Record<string, unknown> | null;
  roundingPolicyText: string;
  defaultExpanded?: boolean;
}) {
  const [activeTab, setActiveTab] = useState<TransparencyTab>("trace");
  const [expanded, setExpanded] = useState<boolean>(defaultExpanded);

  const hasAny =
    calculationSteps.length > 0 ||
    Boolean(compiledRuleSchema) ||
    Boolean(rawExtractedRuleJson);

  if (!hasAny) return null;

  return (
    <section className="print-surface surface-card min-w-0 overflow-hidden rounded-lg border">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border-hairline)] px-4 py-2.5">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
          className="inline-flex items-center gap-1.5 text-[13px] font-semibold tracking-tight text-[var(--ink-primary)] hover:opacity-80"
        >
          {expanded ? (
            <ChevronDown className="h-3.5 w-3.5 text-[var(--ink-muted)]" />
          ) : (
            <ChevronRight className="h-3.5 w-3.5 text-[var(--ink-muted)]" />
          )}
          Compiler &amp; Execution Inspector
        </button>

        <div
          role="tablist"
          aria-label="Compiler and execution transparency views"
          className="inline-flex rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-0.5 text-xs no-print"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "trace"}
            onClick={() => {
              setActiveTab("trace");
              setExpanded(true);
            }}
            className={`inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] font-medium transition-colors ${
              activeTab === "trace"
                ? "bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-xs"
                : "text-[var(--ink-muted)] hover:text-[var(--ink-secondary)]"
            }`}
          >
            <Calculator className="h-3 w-3" />
            Decimal Trace ({calculationSteps.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "compiled"}
            onClick={() => {
              setActiveTab("compiled");
              setExpanded(true);
            }}
            className={`inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] font-medium transition-colors ${
              activeTab === "compiled"
                ? "bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-xs"
                : "text-[var(--ink-muted)] hover:text-[var(--ink-secondary)]"
            }`}
          >
            <Cpu className="h-3 w-3" />
            Compiled Pydantic Rule
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "raw"}
            onClick={() => {
              setActiveTab("raw");
              setExpanded(true);
            }}
            className={`inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] font-medium transition-colors ${
              activeTab === "raw"
                ? "bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-xs"
                : "text-[var(--ink-muted)] hover:text-[var(--ink-secondary)]"
            }`}
          >
            <Code2 className="h-3 w-3" />
            Raw Gemini JSON
          </button>
        </div>
      </div>

      <div className="accordion-grid" data-open={expanded ? "true" : "false"}>
        <div className="accordion-inner">
          <div className="space-y-3 p-4">
            <p className="text-[11px] text-[var(--ink-muted)]">{roundingPolicyText}</p>

            {activeTab === "trace" && (
              <>
                {calculationSteps.length === 0 ? (
                  <p className="text-xs text-[var(--ink-secondary)]">
                    No numerical calculation steps executed (scenario abstained or lacked required
                    inputs).
                  </p>
                ) : (
                  <ol className="space-y-2">
                    {calculationSteps.map((step, idx) => (
                      <li
                        key={idx}
                        className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-medium text-[var(--ink-primary)]">
                            {idx + 1}. {step.step}
                          </span>
                          <span className="rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2 py-0.5 mono font-semibold text-[var(--ink-primary)] tabular-nums">
                            {step.value}
                          </span>
                        </div>
                        {step.description && (
                          <div className="mt-1 text-[11px] text-[var(--ink-secondary)]">
                            {step.description}
                          </div>
                        )}
                        <div className="mt-1 break-words mono text-[11px] text-[var(--ink-muted)]">
                          {step.formula}
                        </div>
                        {(step.rule_id || step.evidence_ids.length > 0) && (
                          <div className="mt-1.5 flex flex-wrap gap-2 break-all mono text-[10px] text-[var(--ink-muted)]">
                            {step.rule_id && <span>rule: {step.rule_id}</span>}
                            {step.evidence_ids.length > 0 && (
                              <span>evidence: {step.evidence_ids.join(", ")}</span>
                            )}
                          </div>
                        )}
                      </li>
                    ))}
                  </ol>
                )}
              </>
            )}

            {activeTab === "compiled" && (
              <>
                {compiledRuleSchema ? (
                  <pre className="max-h-96 overflow-auto rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5 mono text-[11px] leading-relaxed text-[var(--ink-primary)]">
                    {JSON.stringify(compiledRuleSchema, null, 2)}
                  </pre>
                ) : (
                  <p className="text-xs text-[var(--ink-secondary)]">
                    No compiled Pydantic rule schema was attached to this verification result.
                  </p>
                )}
              </>
            )}

            {activeTab === "raw" && (
              <>
                {rawExtractedRuleJson ? (
                  <pre className="max-h-96 overflow-auto rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5 mono text-[11px] leading-relaxed text-[var(--ink-secondary)]">
                    {JSON.stringify(rawExtractedRuleJson, null, 2)}
                  </pre>
                ) : (
                  <p className="text-xs text-[var(--ink-secondary)]">
                    No raw Gemini extracted rule JSON was recorded for this rule.
                  </p>
                )}
              </>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
