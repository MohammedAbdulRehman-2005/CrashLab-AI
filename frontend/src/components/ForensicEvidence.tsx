import { useEffect, useState } from "react";
import {
  AlertOctagon,
  ArrowUpRight,
  Calculator,
  Code2,
  Cpu,
  Crop,
  ImageOff,
} from "lucide-react";
import type {
  CalculationStep,
  ConflictingClauseFinding,
  EvidenceJumpTarget,
} from "../types";
import { Badge, Panel } from "./ui";

export type ConflictingClauseItem = ConflictingClauseFinding;

/**
 * Renders an actual cropped PNG snippet fetched from PyMuPDF `/api/registry/documents/{id}/pages/{n}/crop`.
 * Displays an explicit unavailable state if the backend returns an error — never substitutes mock images.
 */
export function CroppedEvidenceImage({
  src,
  alt,
  pageNumber,
  bbox,
  matchStrategy,
  isApproximateMatch,
  onClick,
  compact = false,
}: {
  src: string;
  alt: string;
  pageNumber: number;
  bbox?: [number, number, number, number] | number[] | null;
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
      <div className="flex items-center gap-2 rounded-lg border border-dashed border-[#24324A] bg-[#080C14]/70 px-3 py-2 text-[11px] text-[#94A3B8]">
        <ImageOff className="h-3.5 w-3.5 shrink-0 text-amber-400" />
        <span>Cropped PDF snippet unavailable for Page {pageNumber}.</span>
      </div>
    );
  }

  const content = (
    <div
      className={`overflow-hidden rounded-lg border bg-[#080C14] ${
        isApproximateMatch ? "border-amber-500/40" : "border-sky-500/30"
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#1C2940] bg-[#162033]/80 px-2.5 py-1.5 text-[10px]">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="inline-flex items-center gap-1 font-semibold uppercase tracking-wider text-sky-300">
            <Crop className="h-3 w-3" />
            Cropped PDF Evidence · Page {pageNumber}
          </span>
          {isApproximateMatch && (
            <span className="rounded bg-amber-950/80 px-1.5 py-0.5 font-semibold text-amber-300 ring-1 ring-inset ring-amber-500/40">
              Approximate Match (Widened Crop)
            </span>
          )}
          {matchStrategy && !isApproximateMatch && (
            <span className="hidden rounded bg-[#080C14] px-1.5 py-0.5 mono text-[9px] text-[#94A3B8] sm:inline">
              {matchStrategy}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2 mono text-[#94A3B8] tabular-nums">
          {matchStrategy && isApproximateMatch && (
            <span className="hidden text-[9px] text-amber-300/80 sm:inline">{matchStrategy}</span>
          )}
          {bbox && bbox.length === 4 && (
            <span className="hidden sm:inline">
              bbox [{bbox.map((v) => Math.round(v)).join(", ")}]
            </span>
          )}
          {onClick && (
            <span className="inline-flex items-center gap-0.5 font-sans font-medium text-sky-400">
              Full Page
              <ArrowUpRight className="h-3 w-3" />
            </span>
          )}
        </div>
      </div>
      <div className={`bg-[#0B1220] p-2 ${compact ? "max-h-44" : "max-h-72"} overflow-auto`}>
        <img
          src={src}
          alt={alt}
          loading="lazy"
          onError={() => setFailed(true)}
          className="mx-auto block h-auto max-w-full rounded border border-[#24324A] bg-white shadow"
        />
      </div>
    </div>
  );

  if (onClick) {
    return (
      <button
        type="button"
        onClick={onClick}
        className="block w-full text-left transition-opacity hover:opacity-95"
      >
        {content}
      </button>
    );
  }

  return content;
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
      className={
        hasBlocking
          ? "border-rose-500/45 bg-rose-950/15"
          : "border-amber-500/40 bg-amber-950/15"
      }
      title={
        <span
          className={`inline-flex items-center gap-2 ${
            hasBlocking ? "text-rose-300" : "text-amber-300"
          }`}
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
      <div className="space-y-4">
        {conflicts.map((cf, idx) => {
          const targetDocId = cf.document_id ?? documentId ?? null;
          const blocking = isConflictBlocking(cf);
          return (
            <div
              key={`${cf.rule_a_id}-${cf.rule_b_id}-${idx}`}
              className={`space-y-3 rounded-lg border bg-[#080C14]/85 p-3.5 text-xs ${
                blocking ? "border-rose-500/35" : "border-amber-500/30"
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={blocking ? "rose" : "amber"}>
                    {blocking
                      ? "Blocking Rule Conflict (Hard Abstention)"
                      : "Document Metadata Warning (Non-Blocking)"}
                  </Badge>
                  <Badge tone="slate">{cf.finding_code || "CONFLICTING_CLAUSES"}</Badge>
                  <span className="mono text-[11px] text-[#94A3B8]">
                    {cf.conflict_dimension} · {cf.rule_type}
                  </span>
                </div>
                <span
                  className={`mono text-[11px] tabular-nums ${
                    blocking ? "text-rose-300" : "text-amber-300"
                  }`}
                >
                  Page {cf.page_a} vs. Page {cf.page_b}
                </span>
              </div>

              <p className="text-[#F1F5F9] leading-relaxed">{cf.summary}</p>

              <div className="grid gap-3 md:grid-cols-2">
                {/* Clause A */}
                <div className="space-y-2 rounded-lg border border-[#24324A] bg-[#0F1624] p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="mono text-[11px] font-semibold text-sky-300">
                      Clause A · Page {cf.page_a} ({cf.rule_a_id})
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
                        className="inline-flex items-center gap-1 text-[11px] text-sky-400 hover:underline no-print"
                      >
                        Page {cf.page_a}
                        <ArrowUpRight className="h-3 w-3" />
                      </button>
                    )}
                  </div>
                  <div className="rounded border border-rose-500/25 bg-rose-950/25 px-2.5 py-1.5 mono text-[11px] text-rose-200">
                    Value A: {cf.value_a}
                  </div>
                  <blockquote className="border-l-2 border-rose-400/50 pl-2.5 mono text-[11px] text-[#CBD5E1]">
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
                <div className="space-y-2 rounded-lg border border-[#24324A] bg-[#0F1624] p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="mono text-[11px] font-semibold text-amber-300">
                      Clause B · Page {cf.page_b} ({cf.rule_b_id})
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
                        className="inline-flex items-center gap-1 text-[11px] text-sky-400 hover:underline no-print"
                      >
                        Page {cf.page_b}
                        <ArrowUpRight className="h-3 w-3" />
                      </button>
                    )}
                  </div>
                  <div className="rounded border border-amber-500/25 bg-amber-950/25 px-2.5 py-1.5 mono text-[11px] text-amber-200">
                    Value B: {cf.value_b}
                  </div>
                  <blockquote className="border-l-2 border-amber-400/50 pl-2.5 mono text-[11px] text-[#CBD5E1]">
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
 * Tabbed Compiler & Execution Transparency Inspector:
 * (a) Step-by-Step Python Decimal Calculation Trace
 * (b) Compiled Pydantic Rule Schema JSON
 * (c) Raw Extracted Gemini JSON
 */
export function ExecutionTransparencyInspector({
  calculationSteps,
  compiledRuleSchema,
  rawExtractedRuleJson,
  roundingPolicyText,
}: {
  calculationSteps: CalculationStep[];
  compiledRuleSchema?: Record<string, unknown> | null;
  rawExtractedRuleJson?: Record<string, unknown> | null;
  roundingPolicyText: string;
}) {
  const [activeTab, setActiveTab] = useState<TransparencyTab>("trace");

  const hasAny =
    calculationSteps.length > 0 ||
    Boolean(compiledRuleSchema) ||
    Boolean(rawExtractedRuleJson);

  if (!hasAny) return null;

  return (
    <Panel
      title={
        <span className="inline-flex items-center gap-2">
          <Calculator className="h-4 w-4 text-sky-400" />
          Compiler &amp; Execution Transparency Inspector
        </span>
      }
      subtitle={roundingPolicyText}
      actions={
        <div
          role="tablist"
          aria-label="Compiler and execution transparency views"
          className="inline-flex rounded-lg border border-[#24324A] bg-[#080C14] p-0.5 text-xs"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "trace"}
            onClick={() => setActiveTab("trace")}
            className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
              activeTab === "trace"
                ? "bg-[#162033] text-sky-300"
                : "text-[#94A3B8] hover:text-[#F1F5F9]"
            }`}
          >
            <Calculator className="h-3 w-3" />
            Decimal Trace ({calculationSteps.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "compiled"}
            onClick={() => setActiveTab("compiled")}
            className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
              activeTab === "compiled"
                ? "bg-[#162033] text-emerald-300"
                : "text-[#94A3B8] hover:text-[#F1F5F9]"
            }`}
          >
            <Cpu className="h-3 w-3" />
            Compiled Pydantic Rule
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "raw"}
            onClick={() => setActiveTab("raw")}
            className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
              activeTab === "raw"
                ? "bg-[#162033] text-indigo-300"
                : "text-[#94A3B8] hover:text-[#F1F5F9]"
            }`}
          >
            <Code2 className="h-3 w-3" />
            Raw Gemini JSON
          </button>
        </div>
      }
    >
      {activeTab === "trace" && (
        <>
          {calculationSteps.length === 0 ? (
            <p className="text-xs text-[#94A3B8]">
              No numerical calculation steps executed (scenario abstained or lacked required inputs).
            </p>
          ) : (
            <ol className="space-y-2.5">
              {calculationSteps.map((step, idx) => (
                <li
                  key={idx}
                  className="rounded-lg border border-[#1C2940] bg-[#080C14]/80 p-3 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-[#F1F5F9]">
                      {idx + 1}. {step.step}
                    </span>
                    <span className="rounded bg-sky-950/70 px-2 py-0.5 mono font-semibold text-sky-300 tabular-nums">
                      {step.value}
                    </span>
                  </div>
                  {step.description && (
                    <div className="mt-1 text-[11px] text-[#CBD5E1]">{step.description}</div>
                  )}
                  <div className="mt-1 break-words mono text-[11px] text-[#94A3B8]">
                    {step.formula}
                  </div>
                  {(step.rule_id || step.evidence_ids.length > 0) && (
                    <div className="mt-1.5 flex flex-wrap gap-2 break-all mono text-[10px] text-[#64748B]">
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
            <pre className="max-h-96 overflow-auto rounded-lg border border-[#1C2940] bg-[#080C14] p-3.5 mono text-[11px] leading-relaxed text-emerald-200">
              {JSON.stringify(compiledRuleSchema, null, 2)}
            </pre>
          ) : (
            <p className="text-xs text-[#94A3B8]">
              No compiled Pydantic rule schema was attached to this verification result.
            </p>
          )}
        </>
      )}

      {activeTab === "raw" && (
        <>
          {rawExtractedRuleJson ? (
            <pre className="max-h-96 overflow-auto rounded-lg border border-[#1C2940] bg-[#080C14] p-3.5 mono text-[11px] leading-relaxed text-indigo-200">
              {JSON.stringify(rawExtractedRuleJson, null, 2)}
            </pre>
          ) : (
            <p className="text-xs text-[#94A3B8]">
              No raw Gemini extracted rule JSON was recorded for this rule (re-run live extraction to
              capture full raw Gemini output).
            </p>
          )}
        </>
      )}
    </Panel>
  );
}
