import { useState } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  BookOpen,
  Calculator,
  Check,
  CheckSquare,
  ChevronDown,
  ChevronRight,
  Copy,
  ExternalLink,
  FileCode2,
  FileDown,
  FileText,
  GitBranch,
  Mail,
  Printer,
  Scale,
  Sparkles,
  Terminal,
} from "lucide-react";
import { getPageCropUrl } from "../api";
import type {
  ChargeVerificationResponse,
  EvidenceJumpTarget,
  ProductCatalogEntry,
} from "../types";
import {
  AttributePill,
  Badge,
  confidenceTone,
  ErrorAlert,
  evidenceQualityTone,
  FindingStatusBadge,
  HypotheticalBanner,
  impactTone,
  Panel,
  RegulatoryStatusBadge,
} from "./ui";
import {
  ConflictingClausesAlert,
  CroppedEvidenceImage,
  ExecutionTransparencyInspector,
} from "./ForensicEvidence";
import { buildClarificationRequestText, buildMarkdownReport } from "./ExportPanel";
import { Contract3DPass, Tilt3DCard } from "./Motion3D";
import {
  copyToClipboard,
  downloadTextFile,
  formatInr,
  shortHash,
} from "../utils/format";
import {
  buildExecutiveHeadline,
  buildPlainEnglishSummary,
  buildSimpleMathEquation,
  humanizeContractText,
  isBenefitVerification,
} from "../utils/verdictHumanizer";

type VerdictTab = "proof" | "rbi" | "email" | "trace";

interface Props {
  result: ChargeVerificationResponse;
  selectedProduct: ProductCatalogEntry | null;
  dossierBusy: boolean;
  dossierError: string | null;
  onDownloadDossierPdf: () => void;
  onDismissDossierError: () => void;
  onJumpToEvidence: (target: EvidenceJumpTarget) => void;
}

export function VerdictWorkspace({
  result,
  selectedProduct,
  dossierBusy,
  dossierError,
  onDownloadDossierPdf,
  onDismissDossierError,
  onJumpToEvidence,
}: Props) {
  const [activeTab, setActiveTab] = useState<VerdictTab>("proof");
  const [aiDetailsOpen, setAiDetailsOpen] = useState(false);
  const [metadataWarningOpen, setMetadataWarningOpen] = useState(false);
  const [showNonApplicableRbi, setShowNonApplicableRbi] = useState(false);
  const [emailCopied, setEmailCopied] = useState(false);

  const isBenefit = isBenefitVerification(result);
  const { headline, tone: headlineTone } = buildExecutiveHeadline(result);
  const diffNumber =
    result.monetary_difference_inr != null ? Number(result.monetary_difference_inr) : null;
  const diffColor =
    result.finding_status === "potential_discrepancy"
      ? "var(--sem-rose-ink)"
      : diffNumber === 0
        ? "var(--sem-emerald-ink)"
        : "var(--sem-amber-ink)";

  const headlineColor =
    headlineTone === "emerald"
      ? "var(--sem-emerald-ink)"
      : headlineTone === "rose"
        ? "var(--sem-rose-ink)"
        : headlineTone === "amber"
          ? "var(--sem-amber-ink)"
          : "var(--ink-primary)";

  const conflicts = result.conflicting_clauses ?? [];
  const hasBlockingConflict = conflicts.some(
    (cf) => cf.conflict_severity === "blocking_rule_conflict" || cf.is_blocking === true,
  );
  const nonBlockingConflicts = conflicts.filter(
    (cf) => !(cf.conflict_severity === "blocking_rule_conflict" || cf.is_blocking === true),
  );

  // Separate relevant / triggered RBI checks from non-applicable / insufficient ones
  const triggeredRbi = result.regulatory_findings.filter(
    (rf) => rf.status === "consistent" || rf.status === "potential_inconsistency",
  );
  const skippedRbi = result.regulatory_findings.filter(
    (rf) => rf.status !== "consistent" && rf.status !== "potential_inconsistency",
  );

  const humanizedClarification = humanizeContractText(
    buildClarificationRequestText(result),
    result,
  );

  const equationLine = buildSimpleMathEquation(result);
  const carbon = result.carbon_synthesis;
  const topPlainSummary = carbon
    ? humanizeContractText(carbon.plain_language_assessment, result)
    : buildPlainEnglishSummary(result);

  const hierarchicalNote =
    result.hierarchical_resolution_note ??
    (result.inherited_master_mitc_document && result.primary_product_document
      ? `Resolved via ${result.inherited_master_mitc_document.product_name} (applies to ${result.primary_product_document.product_name})`
      : null);

  async function handleCopyEmail() {
    const ok = await copyToClipboard(humanizedClarification);
    if (ok) {
      setEmailCopied(true);
      setTimeout(() => setEmailCopied(false), 2000);
    }
  }

  function handleDownloadJson() {
    downloadTextFile(
      `crashlab-verification-${result.charge_type}-${result.verification_id}.json`,
      JSON.stringify(result, null, 2),
      "application/json",
    );
  }

  function handleDownloadMarkdown() {
    downloadTextFile(
      `crashlab-verification-${result.charge_type}-${result.verification_id}.md`,
      buildMarkdownReport(result),
      "text/markdown",
    );
  }

  const governingDoc =
    result.inherited_master_mitc_document ?? result.applicable_contract_version;

  return (
    <div key={result.verification_id} className="space-y-4">
      {result.is_hypothetical_simulation && <HypotheticalBanner />}

      {/* ================================================================= */}
      {/* TOP VERDICT CARD (Always Visible — 5-Second Human-First Answer)   */}
      {/* ================================================================= */}
      <div className="animate-stagger-1">
        <Panel>
          <div className="space-y-3.5">
            {/* 1. Big Plain-English Verdict Headline + Status Pill */}
            <div className="flex flex-wrap items-start justify-between gap-2.5">
              <div className="min-w-0 flex-1">
                <h2
                  data-testid="verdict-headline"
                  style={{ color: headlineColor }}
                  className="text-lg font-bold tracking-tight sm:text-xl"
                >
                  {headline}
                </h2>
                {governingDoc && (
                  <p className="mt-0.5 text-xs text-[var(--ink-secondary)]">
                    {governingDoc.issuer} — {governingDoc.product_name}
                    {governingDoc.effective_from
                      ? ` · Effective ${governingDoc.effective_from}`
                      : ""}
                  </p>
                )}
              </div>
              <FindingStatusBadge status={result.finding_status} />
            </div>

            {/* Hierarchical Master MITC Inheritance Banner (when resolved via issuer Master MITC) */}
            {hierarchicalNote && (
              <div
                data-testid="hierarchical-provenance-banner"
                style={{
                  backgroundColor: "var(--sem-emerald-bg)",
                  borderColor: "var(--sem-emerald-border)",
                  color: "var(--sem-emerald-ink)",
                }}
                className="flex items-start gap-2 rounded-md border px-3 py-2 text-xs"
              >
                <GitBranch className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span className="font-medium leading-snug">{hierarchicalNote}</span>
              </div>
            )}

            {/* 2. Clean 3-Number tabular-nums Strip */}
            <div className="grid gap-3 sm:grid-cols-3">
              <Tilt3DCard
                maxTilt={3.5}
                liftPx={2}
                className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] p-3.5"
              >
                <div className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                  {isBenefit ? "Credited Cashback / Benefit" : "Billed / Reported Charge"}
                </div>
                <div className="mt-1.5 mono text-2xl font-semibold text-[var(--ink-primary)] tabular-nums">
                  {formatInr(result.reported_charge_inr)}
                </div>
                <div className="mt-1 text-[11px] text-[var(--ink-muted)]">
                  {isBenefit
                    ? "Benefit credit basis"
                    : result.tax_included_in_reported
                      ? "Tax included (GST)"
                      : "Tax excluded (base)"}
                </div>
              </Tilt3DCard>

              <Tilt3DCard
                maxTilt={3.5}
                liftPx={2}
                className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] p-3.5"
              >
                <div className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                  {isBenefit ? "Expected Cashback / Benefit" : "Expected Contractual Charge"}
                </div>
                <div className="mt-1.5 mono text-2xl font-semibold text-[var(--ink-primary)] tabular-nums">
                  {formatInr(
                    result.expected_charge_compared_inr ??
                      (result.tax_included_in_reported
                        ? result.expected_total_charge_inr
                        : result.expected_base_charge_inr),
                  )}
                </div>
                <div className="mt-1 mono text-[11px] text-[var(--ink-secondary)] tabular-nums">
                  {isBenefit
                    ? "Verified rate & cycle cap"
                    : `Base ${formatInr(result.expected_base_charge_inr)} + GST ${formatInr(result.expected_gst_inr)}`}
                </div>
              </Tilt3DCard>

              <Tilt3DCard
                maxTilt={3.5}
                liftPx={2}
                className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] p-3.5"
              >
                <div className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                  {isBenefit ? "Cashback / Benefit Difference" : "Exact Monetary Difference"}
                </div>
                <div
                  style={{ color: diffColor }}
                  className="mt-1.5 mono text-2xl font-semibold tabular-nums"
                >
                  {formatInr(result.monetary_difference_inr, true)}
                </div>
                <div className="mt-1 mono text-[11px] text-[var(--ink-muted)]">
                  {isBenefit ? "Credited \u2212 Expected" : "Reported \u2212 Expected"}
                </div>
              </Tilt3DCard>
            </div>

            {/* 3. Plain-English AI Summary (Gemini 4 Carbon) RIGHT AT THE TOP */}
            <div
              data-testid="top-plain-summary"
              className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5 text-xs"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold text-[var(--ink-primary)]">
                  <Sparkles className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                  {carbon
                    ? "Plain-English Summary · Gemini 4 Carbon"
                    : "Plain-English Verification Summary"}
                </span>
                {carbon &&
                  (carbon.reasons.length > 0 ||
                    carbon.relevant_exceptions.length > 0 ||
                    carbon.suggested_clarification_questions.length > 0) && (
                    <button
                      type="button"
                      aria-expanded={aiDetailsOpen}
                      onClick={() => setAiDetailsOpen((v) => !v)}
                      className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] no-print"
                    >
                      {aiDetailsOpen ? "Hide details ▴" : "Expand details ▾"}
                    </button>
                  )}
              </div>

              <p className="mt-1.5 leading-relaxed text-[var(--ink-primary)]">
                {topPlainSummary}
              </p>

              {result.carbon_synthesis_error && !carbon && (
                <p
                  style={{ color: "var(--sem-amber-ink)" }}
                  className="mt-1.5 text-[11px]"
                >
                  Gemini 4 Carbon briefing unavailable ({result.carbon_synthesis_error});
                  deterministic figures above are unaffected.
                </p>
              )}

              {carbon && aiDetailsOpen && (
                <div className="mt-3 space-y-2.5 border-t border-[var(--border-hairline)] pt-2.5 text-[11px]">
                  {carbon.reasons.length > 0 && (
                    <div>
                      <div className="font-semibold text-[var(--ink-primary)]">Key Reasons</div>
                      <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[var(--ink-secondary)]">
                        {carbon.reasons.map((r, i) => (
                          <li key={i}>{humanizeContractText(r, result)}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {carbon.relevant_exceptions.length > 0 && (
                    <div>
                      <div className="font-semibold text-[var(--ink-primary)]">
                        Exceptions &amp; Nuances
                      </div>
                      <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[var(--ink-secondary)]">
                        {carbon.relevant_exceptions.map((ex, i) => (
                          <li key={i}>{humanizeContractText(ex, result)}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {carbon.missing_evidence.length > 0 && (
                    <div>
                      <div style={{ color: "var(--sem-amber-ink)" }} className="font-semibold">
                        Missing Evidence
                      </div>
                      <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[var(--ink-secondary)]">
                        {carbon.missing_evidence.map((me, i) => (
                          <li key={i}>{me}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {carbon.suggested_clarification_questions.length > 0 && (
                    <div>
                      <div className="font-semibold text-[var(--ink-primary)]">
                        Suggested Clarification Questions
                      </div>
                      <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[var(--ink-secondary)]">
                        {carbon.suggested_clarification_questions.map((q, i) => (
                          <li key={i}>{q}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* 4. Primary Action Row */}
            <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5 no-print">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={dossierBusy}
                  onClick={onDownloadDossierPdf}
                  className="cta-primary inline-flex items-center gap-1.5 rounded-md px-3.5 py-2 text-xs font-semibold transition-colors disabled:opacity-40"
                >
                  <FileDown className="h-3.5 w-3.5" />
                  {dossierBusy ? "Generating PDF Dossier…" : "Download Evidence Dossier (PDF)"}
                </button>

                <button
                  type="button"
                  onClick={() => void handleCopyEmail()}
                  className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-3 py-2 text-xs font-medium text-[var(--ink-primary)] transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)]"
                >
                  {emailCopied ? (
                    <>
                      <Check
                        style={{ color: "var(--sem-emerald-ink)" }}
                        className="h-3.5 w-3.5"
                      />
                      <span style={{ color: "var(--sem-emerald-ink)" }}>Copied!</span>
                    </>
                  ) : (
                    <>
                      <Copy className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                      <span>Copy Bank Clarification Email</span>
                    </>
                  )}
                </button>
              </div>

              {governingDoc?.document_id && (
                <button
                  type="button"
                  onClick={() =>
                    onJumpToEvidence({
                      documentId: governingDoc.document_id,
                      pageNumber: result.evidence_references[0]?.page_number ?? 1,
                    })
                  }
                  className="inline-flex items-center gap-1 text-xs font-medium text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] hover:underline"
                >
                  Evidence Explorer
                  <ArrowUpRight className="h-3.5 w-3.5" />
                </button>
              )}
            </div>

            {dossierError && (
              <ErrorAlert
                message={`Dossier PDF export failed: ${dossierError}`}
                onDismiss={onDismissDossierError}
              />
            )}
          </div>
        </Panel>
      </div>

      {/* Missing Information Checklist (Always prominent when inputs are missing) */}
      {result.missing_information.length > 0 && (
        <div className="animate-stagger-2">
          <Panel
            style={{ borderColor: "var(--sem-amber-border)" }}
            title={
              <span
                style={{ color: "var(--sem-amber-ink)" }}
                className="inline-flex items-center gap-2"
              >
                <CheckSquare className="h-3.5 w-3.5" />
                Missing Information Checklist (Not a Discrepancy)
              </span>
            }
            subtitle="Provide these non-identifying inputs to complete verification"
          >
            <ul className="space-y-1.5 text-xs text-[var(--ink-primary)]">
              {result.missing_information.map((item, idx) => (
                <li
                  key={idx}
                  className="flex items-start gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] px-3 py-2"
                >
                  <AlertTriangle
                    style={{ color: "var(--sem-amber-ink)" }}
                    className="mt-0.5 h-3.5 w-3.5 shrink-0"
                  />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          </Panel>
        </div>
      )}

      {/* ================================================================= */}
      {/* 4-TAB EVIDENCE WORKSPACE (Directly Below Top Card — Zero Bloat)   */}
      {/* ================================================================= */}
      <section className="print-surface surface-card animate-stagger-2 min-w-0 overflow-hidden rounded-lg border">
        <div
          role="tablist"
          aria-label="Forensic verification evidence tabs"
          className="flex flex-wrap items-center gap-1 border-b border-[var(--border-hairline)] bg-[var(--bg-inset)] px-3 py-2 no-print"
        >
          {(
            [
              { id: "proof", label: "Proof & Math", icon: BookOpen, count: null },
              {
                id: "rbi",
                label: "RBI Checks",
                icon: Scale,
                count: triggeredRbi.length,
              },
              { id: "email", label: "Bank Email Draft", icon: Mail, count: null },
              { id: "trace", label: "Compiler Trace (Dev)", icon: Terminal, count: null },
            ] as const
          ).map((tab) => {
            const Icon = tab.icon;
            const selected = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={selected}
                onClick={() => setActiveTab(tab.id)}
                className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
                  selected
                    ? "cta-primary"
                    : "text-[var(--ink-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--ink-primary)]"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{tab.label}</span>
                {tab.count !== null && (
                  <span
                    className={`rounded px-1.5 py-0.5 mono text-[10px] tabular-nums ${
                      selected
                        ? "bg-black/15 text-current"
                        : "bg-[var(--bg-surface)] text-[var(--ink-secondary)] border border-[var(--border-hairline)]"
                    }`}
                  >
                    {tab.count}
                  </span>
                )}
              </button>
            );
          })}
        </div>

        <div className="p-4">
          {/* TAB 1: Proof & Math (Default) */}
          {activeTab === "proof" && (
            <div className="space-y-4">
              {/* Blocking conflicts ALWAYS stay expanded for safety */}
              {hasBlockingConflict && (
                <ConflictingClausesAlert
                  conflicts={conflicts.filter(
                    (cf) =>
                      cf.conflict_severity === "blocking_rule_conflict" ||
                      cf.is_blocking === true,
                  )}
                  documentId={governingDoc?.document_id}
                  abstained={result.finding_status === "insufficient_evidence"}
                  onJumpToEvidence={onJumpToEvidence}
                />
              )}

              {/* White-Matted PyMuPDF Bank PDF Crop(s) */}
              {result.evidence_references.length > 0 ? (
                <div className="space-y-3">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                    Official Bank Schedule Proof ({result.evidence_references.length})
                  </div>
                  {result.evidence_references.map((ref, idx) => {
                    const cropSrc =
                      ref.crop_image_url ??
                      getPageCropUrl(ref.document_id, ref.page_number, {
                        bbox: ref.quote_bbox,
                        quote: ref.source_quote,
                      });
                    const officialUrl = ref.source_url ?? governingDoc?.source_url;
                    return (
                      <div key={`${ref.evidence_id}-${idx}`} className="space-y-2 text-xs">
                        <CroppedEvidenceImage
                          src={cropSrc}
                          alt={`Cropped PDF evidence snippet from page ${ref.page_number}`}
                          pageNumber={ref.page_number}
                          bbox={ref.quote_bbox}
                          sha256={ref.document_sha256 ?? governingDoc?.document_sha256}
                          sourceUrl={officialUrl}
                          matchStrategy={ref.match_strategy}
                          isApproximateMatch={ref.is_approximate_match}
                          onClick={() =>
                            onJumpToEvidence({
                              documentId: ref.document_id,
                              pageNumber: ref.page_number,
                              quote: ref.source_quote,
                            })
                          }
                        />
                        <div className="flex flex-wrap items-start justify-between gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] px-3 py-2">
                          <blockquote className="min-w-0 flex-1 border-l-2 border-[var(--border-strong)] pl-2.5 mono text-[11px] leading-relaxed text-[var(--ink-secondary)]">
                            “{ref.source_quote}”
                          </blockquote>
                          <button
                            type="button"
                            onClick={() =>
                              onJumpToEvidence({
                                documentId: ref.document_id,
                                pageNumber: ref.page_number,
                                quote: ref.source_quote,
                              })
                            }
                            className="inline-flex shrink-0 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2 py-1 text-[11px] font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)] no-print"
                          >
                            Inspect PDF Page {ref.page_number}
                            <ArrowUpRight className="h-3 w-3" />
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <div className="rounded-md border border-dashed border-[var(--border-hairline)] bg-[var(--bg-inset)] px-4 py-5 text-center text-xs text-[var(--ink-secondary)]">
                  No cropped PDF schedule snippet was matched for this scenario.
                </div>
              )}

              {/* Simple Human-Readable Step-by-Step Decimal Breakdown */}
              {(equationLine || result.calculation_steps.length > 0) && (
                <div className="space-y-2.5 border-t border-[var(--border-hairline)] pt-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                      <Calculator className="h-3.5 w-3.5" />
                      Step-by-Step Exact Decimal Math
                    </span>
                    <span className="mono text-[10px] text-[var(--ink-muted)]">
                      INR · ROUND_HALF_UP
                    </span>
                  </div>

                  {equationLine && (
                    <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-3 py-2 mono text-xs font-medium text-[var(--ink-primary)] tabular-nums">
                      {equationLine}
                    </div>
                  )}

                  {result.calculation_steps.length > 0 && (
                    <ol className="space-y-1.5">
                      {result.calculation_steps.map((step, idx) => (
                        <li
                          key={idx}
                          className="flex flex-wrap items-start justify-between gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] px-3 py-2 text-xs"
                        >
                          <div className="min-w-0 flex-1">
                            <span className="font-medium text-[var(--ink-primary)]">
                              {idx + 1}. {step.description || step.step}
                            </span>
                            <div className="mt-0.5 break-words mono text-[11px] text-[var(--ink-muted)]">
                              {step.formula}
                            </div>
                          </div>
                          <span className="shrink-0 rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 py-0.5 mono font-semibold text-[var(--ink-primary)] tabular-nums">
                            {step.value}
                          </span>
                        </li>
                      ))}
                    </ol>
                  )}
                </div>
              )}

              {/* Compact 1-Line Expandable Amber Strip for Non-Blocking Metadata Warnings */}
              {nonBlockingConflicts.length > 0 && (
                <div
                  style={{
                    borderColor: "var(--sem-amber-border)",
                    backgroundColor: "var(--sem-amber-bg)",
                  }}
                  className="overflow-hidden rounded-md border"
                >
                  <button
                    type="button"
                    aria-expanded={metadataWarningOpen}
                    onClick={() => setMetadataWarningOpen((v) => !v)}
                    className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs"
                  >
                    <span
                      style={{ color: "var(--sem-amber-ink)" }}
                      className="inline-flex min-w-0 items-center gap-1.5 font-medium"
                    >
                      <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                      <span className="truncate">
                        Document Metadata Warning (Non-Blocking) — {nonBlockingConflicts.length}{" "}
                        header date note{nonBlockingConflicts.length === 1 ? "" : "s"}
                      </span>
                    </span>
                    <span
                      style={{ color: "var(--sem-amber-ink)" }}
                      className="inline-flex shrink-0 items-center gap-1 text-[11px] font-medium"
                    >
                      {metadataWarningOpen ? "Hide" : "Details"}
                      {metadataWarningOpen ? (
                        <ChevronDown className="h-3.5 w-3.5" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5" />
                      )}
                    </span>
                  </button>
                  {metadataWarningOpen && (
                    <div className="border-t border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3">
                      <ConflictingClausesAlert
                        conflicts={nonBlockingConflicts}
                        documentId={governingDoc?.document_id}
                        abstained={false}
                        onJumpToEvidence={onJumpToEvidence}
                      />
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {/* TAB 2: RBI Checks (Triggered only by default; non-applicable collapsed) */}
          {activeTab === "rbi" && (
            <div className="space-y-3">
              {triggeredRbi.length > 0 ? (
                <div className="space-y-2.5">
                  {triggeredRbi.map((rf) => (
                    <div
                      key={rf.rbi_rule_id}
                      className="space-y-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3 text-xs"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <div className="font-medium text-[var(--ink-primary)]">{rf.title}</div>
                          <div className="mt-0.5 mono text-[11px] text-[var(--ink-muted)] tabular-nums">
                            {rf.paragraph_reference} · Effective {rf.effective_date}
                          </div>
                        </div>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <RegulatoryStatusBadge status={rf.status} />
                          <Badge tone="neutral">Severity: {rf.severity}</Badge>
                          <Badge tone="neutral">Certainty: {rf.certainty}</Badge>
                        </div>
                      </div>
                      <p className="leading-relaxed text-[var(--ink-secondary)]">
                        {humanizeContractText(rf.rationale, result)}
                      </p>
                      <a
                        href={rf.official_source_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--ink-primary)] hover:underline"
                      >
                        Official RBI Source ({rf.paragraph_reference})
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="rounded-md border border-dashed border-[var(--border-hairline)] bg-[var(--bg-inset)] px-4 py-4 text-xs text-[var(--ink-secondary)]">
                  No curated RBI Master Direction rules were triggered by the provided scenario
                  dates or conditions.
                </div>
              )}

              {skippedRbi.length > 0 && (
                <div className="space-y-2 border-t border-[var(--border-hairline)] pt-3">
                  <button
                    type="button"
                    aria-expanded={showNonApplicableRbi}
                    onClick={() => setShowNonApplicableRbi((v) => !v)}
                    className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-3 py-1.5 text-xs font-medium text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
                  >
                    {showNonApplicableRbi ? (
                      <ChevronDown className="h-3.5 w-3.5" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5" />
                    )}
                    {showNonApplicableRbi
                      ? `Hide ${skippedRbi.length} non-applicable RBI checks`
                      : `Show ${skippedRbi.length} non-applicable RBI checks`}
                  </button>

                  {showNonApplicableRbi && (
                    <div className="space-y-2">
                      {skippedRbi.map((rf) => (
                        <div
                          key={rf.rbi_rule_id}
                          className="space-y-1 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-2.5 text-xs opacity-85"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="font-medium text-[var(--ink-primary)]">
                              {rf.title} ({rf.paragraph_reference})
                            </span>
                            <RegulatoryStatusBadge status={rf.status} />
                          </div>
                          <p className="text-[11px] text-[var(--ink-secondary)]">
                            {rf.rationale}
                          </p>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {/* TAB 3: Bank Email Draft */}
          {activeTab === "email" && (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2 no-print">
                <p className="text-xs text-[var(--ink-secondary)]">
                  Polite consumer inquiry — client-side only, never auto-submits complaints.
                </p>
                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => void handleCopyEmail()}
                    className="cta-primary inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors"
                  >
                    {emailCopied ? (
                      <>
                        <Check className="h-3.5 w-3.5" />
                        Copied!
                      </>
                    ) : (
                      <>
                        <Copy className="h-3.5 w-3.5" />
                        Copy Clarification Draft
                      </>
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={handleDownloadJson}
                    className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
                  >
                    <FileCode2 className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                    JSON
                  </button>
                  <button
                    type="button"
                    onClick={handleDownloadMarkdown}
                    className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
                  >
                    <FileText className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                    Markdown
                  </button>
                  <button
                    type="button"
                    onClick={() => window.print()}
                    className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
                  >
                    <Printer className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                    Print
                  </button>
                </div>
              </div>

              <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5 mono text-[11px] leading-relaxed text-[var(--ink-primary)]">
                {humanizedClarification}
              </pre>
            </div>
          )}

          {/* TAB 4: Compiler Trace (Dev) */}
          {activeTab === "trace" && (
            <div className="space-y-4">
              {/* Compact Forensic Metadata Attributes */}
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                <AttributePill
                  label="Financial Impact"
                  value={result.financial_impact}
                  tone={impactTone(result.financial_impact)}
                />
                <AttributePill
                  label="Confidence"
                  value={result.confidence}
                  tone={confidenceTone(result.confidence)}
                />
                <AttributePill
                  label="Evidence Quality"
                  value={result.evidence_quality}
                  tone={evidenceQualityTone(result.evidence_quality)}
                />
                <AttributePill label="Cost Horizon" value={result.cost_horizon} tone="neutral" />
              </div>

              {governingDoc && (
                <Contract3DPass
                  product={selectedProduct}
                  contractVersion={governingDoc}
                  compact
                />
              )}

              {/* Technical Identifiers & Provenance */}
              <div className="grid gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3 mono text-[11px] text-[var(--ink-secondary)] sm:grid-cols-2">
                <div>
                  <span className="text-[var(--ink-muted)]">verification_id: </span>
                  <span className="text-[var(--ink-primary)]">{result.verification_id}</span>
                </div>
                <div>
                  <span className="text-[var(--ink-muted)]">version_match_status: </span>
                  <span className="text-[var(--ink-primary)]">{result.version_match_status}</span>
                </div>
                {governingDoc && (
                  <>
                    <div>
                      <span className="text-[var(--ink-muted)]">document_id: </span>
                      <span className="text-[var(--ink-primary)]">{governingDoc.document_id}</span>
                    </div>
                    <div>
                      <span className="text-[var(--ink-muted)]">report_id: </span>
                      <span className="text-[var(--ink-primary)]">
                        {governingDoc.report_id ?? "—"}
                      </span>
                    </div>
                    <div className="sm:col-span-2 break-all">
                      <span className="text-[var(--ink-muted)]">document_sha256: </span>
                      <span className="text-[var(--ink-primary)]">
                        {governingDoc.document_sha256}
                      </span>
                    </div>
                  </>
                )}
                {result.primary_product_document && (
                  <div className="sm:col-span-2">
                    <span className="text-[var(--ink-muted)]">primary_product_doc: </span>
                    <span className="text-[var(--ink-primary)]">
                      {result.primary_product_document.document_id} (
                      {shortHash(result.primary_product_document.document_sha256, 12)})
                    </span>
                  </div>
                )}
              </div>

              <ExecutionTransparencyInspector
                calculationSteps={result.calculation_steps}
                compiledRuleSchema={
                  result.compiled_rule_schema ?? result.applicable_rule_parameters ?? null
                }
                rawExtractedRuleJson={result.raw_extracted_rule_json ?? null}
                roundingPolicyText={result.rounding_policy.currency_unit_policy}
              />
            </div>
          )}
        </div>
      </section>

      <p className="text-[11px] text-[var(--ink-muted)]">{result.disclaimer}</p>
    </div>
  );
}
