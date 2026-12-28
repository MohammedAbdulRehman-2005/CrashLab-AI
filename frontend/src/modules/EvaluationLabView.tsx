import { useCallback, useEffect, useMemo, useState } from "react";
import {
  BarChart3,
  Clock,
  Database,
  Download,
  FileJson,
  Filter,
  FlaskConical,
  RefreshCw,
} from "lucide-react";
import {
  fetchEvaluationCases,
  fetchEvaluationDataset,
  fetchEvaluationLatest,
} from "../api";
import type {
  DocumentRecord,
  EvaluationCaseResult,
  EvaluationDatasetInfo,
  EvaluationLatestResponse,
  EvidenceJumpTarget,
  SystemMetricsSummary,
} from "../types";
import { Badge, EmptyState, ErrorAlert, MetricTile, Panel } from "../components/ui";
import { LiveSideBySidePanel } from "../components/LiveSideBySidePanel";
import {
  downloadTextFile,
  formatDateShort,
  formatHumanLabel,
  formatInr,
  formatRatioAsPercent,
  shortHash,
} from "../utils/format";

type SplitScope = "all" | "dev" | "held_out";

const SYSTEM_ORDER = ["A", "B", "C", "D"];

const SYSTEM_COLORS: Record<string, { bar: string; stroke: string; badge: "slate" | "sky" | "indigo" | "emerald" }> = {
  A: { bar: "#64748B", stroke: "#94A3B8", badge: "slate" },
  B: { bar: "#38BDF8", stroke: "#7DD3FC", badge: "sky" },
  C: { bar: "#818CF8", stroke: "#A5B4FC", badge: "indigo" },
  D: { bar: "#10B981", stroke: "#34D399", badge: "emerald" },
};

function toNumber(v: string | number | null | undefined): number | null {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(v);
  return Number.isNaN(n) ? null : n;
}

function formatMs(v: string | number | null | undefined): string {
  const n = toNumber(v);
  if (n === null) return "—";
  return `${n.toFixed(0)} ms`;
}

function formatUsd(v: string | number | null | undefined): string {
  const n = toNumber(v);
  if (n === null) return "—";
  return `$${n.toFixed(6)}`;
}

function formatInt(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return v.toLocaleString("en-IN");
}

function MetricBarChart({
  title,
  subtitle,
  systems,
  accessor,
  formatter,
  maxValue = 1,
}: {
  title: string;
  subtitle: string;
  systems: SystemMetricsSummary[];
  accessor: (s: SystemMetricsSummary) => number | null;
  formatter: (n: number) => string;
  maxValue?: number;
}) {
  const values = systems.map((s) => ({
    id: s.system_id,
    label: s.label ?? `System ${s.system_id}`,
    val: accessor(s),
  }));

  const dynamicMax = Math.max(
    maxValue,
    ...values.map((v) => (v.val !== null ? v.val : 0)),
    0.0001,
  );

  return (
    <div className="rounded-lg border border-[#24324A] bg-[#162033]/50 p-4">
      <div className="mb-3">
        <h3 className="text-xs font-semibold text-[#F1F5F9]">{title}</h3>
        <p className="text-[11px] text-[#94A3B8]">{subtitle}</p>
      </div>
      <svg
        role="img"
        aria-label={title}
        viewBox={`0 0 360 ${Math.max(120, values.length * 36 + 10)}`}
        className="w-full"
      >
        {values.map((item, idx) => {
          const y = idx * 36 + 8;
          const pct = item.val !== null ? Math.min(1, Math.max(0, item.val / dynamicMax)) : 0;
          const barWidth = Math.max(2, pct * 220);
          const color = SYSTEM_COLORS[item.id]?.bar ?? "#38BDF8";
          return (
            <g key={item.id} transform={`translate(0, ${y})`}>
              <text
                x="0"
                y="14"
                fill="#CBD5E1"
                fontSize="11"
                fontWeight="600"
                fontFamily="ui-monospace, monospace"
              >
                Sys {item.id}
              </text>
              <rect x="52" y="3" width="220" height="16" rx="4" fill="#080C14" stroke="#24324A" />
              {item.val !== null && (
                <rect x="52" y="3" width={barWidth} height="16" rx="4" fill={color} />
              )}
              <text
                x="280"
                y="15"
                fill="#F1F5F9"
                fontSize="11"
                fontFamily="ui-monospace, monospace"
              >
                {item.val !== null ? formatter(item.val) : "—"}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

export function EvaluationLabView({
  documents = [],
  onJumpToEvidence,
}: {
  documents?: DocumentRecord[];
  onJumpToEvidence?: (target: EvidenceJumpTarget) => void;
} = {}) {
  const [latest, setLatest] = useState<EvaluationLatestResponse | null>(null);
  const [dataset, setDataset] = useState<EvaluationDatasetInfo | null>(null);
  const [cases, setCases] = useState<EvaluationCaseResult[]>([]);
  const [loading, setLoading] = useState(true);
  const [casesLoading, setCasesLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [splitScope, setSplitScope] = useState<SplitScope>("all");
  const [systemFilter, setSystemFilter] = useState<string>("");
  const [splitFilter, setSplitFilter] = useState<string>("");
  const [outcomeFilter, setOutcomeFilter] = useState<string>("");

  const loadSummary = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [latRes, dsRes] = await Promise.allSettled([
        fetchEvaluationLatest(),
        fetchEvaluationDataset(),
      ]);
      if (latRes.status === "fulfilled") {
        setLatest(latRes.value);
      } else {
        setError(
          latRes.reason instanceof Error ? latRes.reason.message : String(latRes.reason),
        );
      }
      if (dsRes.status === "fulfilled") {
        setDataset(dsRes.value);
      } else {
        setDataset(null);
        if (latRes.status === "fulfilled") {
          setError(
            dsRes.reason instanceof Error ? dsRes.reason.message : String(dsRes.reason),
          );
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  const loadCases = useCallback(async () => {
    if (!latest || latest.status !== "measured") {
      setCases([]);
      return;
    }
    setCasesLoading(true);
    try {
      const res = await fetchEvaluationCases({
        system: systemFilter || undefined,
        split: splitFilter || undefined,
        outcome: outcomeFilter || undefined,
      });
      setCases(res.cases ?? []);
    } catch (err) {
      setCases([]);
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setCasesLoading(false);
    }
  }, [latest, systemFilter, splitFilter, outcomeFilter]);

  useEffect(() => {
    void loadSummary();
  }, [loadSummary]);

  useEffect(() => {
    void loadCases();
  }, [loadCases]);

  const activeSystemsMap = useMemo(() => {
    if (!latest || latest.status !== "measured") return {};
    if (splitScope === "dev" && latest.splits?.dev) return latest.splits.dev;
    if (splitScope === "held_out" && latest.splits?.held_out) return latest.splits.held_out;
    return latest.systems ?? {};
  }, [latest, splitScope]);

  const orderedSystems = useMemo(() => {
    const keys = Object.keys(activeSystemsMap);
    const sorted = [
      ...SYSTEM_ORDER.filter((k) => keys.includes(k)),
      ...keys.filter((k) => !SYSTEM_ORDER.includes(k)),
    ];
    return sorted.map((k) => activeSystemsMap[k]).filter(Boolean);
  }, [activeSystemsMap]);

  function handleDownloadJson() {
    if (!latest) return;
    downloadTextFile(
      `crashlab-evaluation-${latest.run_id ?? "latest"}.json`,
      JSON.stringify({ summary: latest, filtered_cases: cases }, null, 2),
      "application/json",
    );
  }

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold tracking-tight text-[#F1F5F9]">
            AI Evaluation Lab — Model-Controlled Baseline Benchmark
          </h2>
          <p className="mt-0.5 max-w-3xl text-xs text-[#94A3B8]">
            {latest?.research_question ??
              "Does evidence-grounded structured financial rule extraction combined with deterministic execution improve reliability compared with direct LLM-based financial document analysis?"}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 no-print">
          <button
            type="button"
            onClick={() => void loadSummary()}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[#24324A] bg-[#162033] px-3 py-1.5 text-xs font-medium text-[#F1F5F9] hover:border-sky-500/50 disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Reload
          </button>
          {latest?.status === "measured" && (
            <>
              <button
                type="button"
                onClick={handleDownloadJson}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#24324A] bg-[#162033] px-3 py-1.5 text-xs font-medium text-[#F1F5F9] hover:border-sky-500/50"
              >
                <FileJson className="h-3.5 w-3.5 text-sky-400" />
                JSON
              </button>
              <a
                href="/api/evaluation/export.csv"
                download="crashlab_evaluation_cases.csv"
                className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500"
              >
                <Download className="h-3.5 w-3.5" />
                Export CSV
              </a>
            </>
          )}
        </div>
      </div>

      {error && <ErrorAlert message={error} onDismiss={() => setError(null)} />}

      {/* Live Side-by-Side Comparison (System A vs System C/D) */}
      <LiveSideBySidePanel
        documents={documents}
        datasetCases={dataset?.cases ?? []}
        defaultShowcaseCaseId={dataset?.default_showcase_case_id}
        onJumpToEvidence={onJumpToEvidence}
      />

      {/* Pending measurement honest empty state */}
      {!loading && (!latest || latest.status === "pending_measurement") && (
        <Panel
          title="Benchmark Status: Pending measurement"
          subtitle="CrashLab never fabricates benchmark statistics. Run the reproducible evaluation runner to populate live results."
        >
          <EmptyState
            icon={<Clock className="h-8 w-8 text-amber-400" />}
            title="Pending measurement"
            description={
              latest?.message ??
              "No measured benchmark artifact (eval/results/latest_summary.json) is available yet. Execute the reproducible CLI runner against the configured Gemini API key to measure Systems A, B, C, and D."
            }
            action={
              <code className="block rounded-lg border border-[#24324A] bg-[#080C14] px-3.5 py-2 mono text-[11px] text-sky-300">
                python -m eval.runner --systems A,B,C,D --output-dir eval/results
              </code>
            }
          />
          {dataset && (
            <div className="mt-5 grid gap-3 sm:grid-cols-4">
              <MetricTile
                label="Dataset Version"
                value={dataset.dataset_version}
                subtext={shortHash(dataset.dataset_sha256, 12)}
              />
              <MetricTile label="Total Benchmark Cases" value={dataset.total_cases} />
              <MetricTile label="Dev Split" value={dataset.splits?.dev ?? 0} />
              <MetricTile label="Held-Out Split" value={dataset.splits?.held_out ?? 0} />
            </div>
          )}
        </Panel>
      )}

      {/* Measured Results */}
      {latest && latest.status === "measured" && (
        <>
          {/* Provenance & Metadata Strip */}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <MetricTile
              label="Measurement Status"
              value="Measured (Live)"
              accent="emerald"
              subtext={formatDateShort(latest.run_timestamp_utc)}
            />
            <MetricTile
              label="Benchmark Dataset"
              value={`${latest.total_cases ?? dataset?.total_cases ?? 0} cases`}
              subtext={`v${latest.dataset_version ?? "1.0.0"} · dev ${latest.dev_cases ?? dataset?.splits?.dev ?? "?"} / held-out ${latest.held_out_cases ?? dataset?.splits?.held_out ?? "?"}`}
            />
            <MetricTile
              label="Controlled Extraction Model"
              value={
                <span className="mono text-sm">
                  {latest.models?.extraction_and_qa ?? orderedSystems[0]?.model_id ?? "—"}
                </span>
              }
              subtext={`Synthesis: ${latest.models?.synthesis ?? "gemini-4-carbon"}`}
            />
            <MetricTile
              label="Dataset SHA-256"
              value={
                <span className="mono text-sm">{shortHash(latest.dataset_sha256, 12)}</span>
              }
              subtext={`Prompt ${latest.prompt_version ?? "—"} · SDK ${latest.sdk_version ?? "—"}`}
            />
            <MetricTile
              label="Run Identifier"
              value={<span className="mono text-sm">{latest.run_id ?? "latest"}</span>}
              subtext="Zero fabricated or cached scores"
            />
          </div>

          {/* Split Scope Selector + Baseline Comparison Table */}
          <Panel
            title="Baseline Comparison — System A vs B vs C vs D"
            subtitle="Reports BOTH End-to-End Accuracy and Conditional Accuracy (on answered cases) alongside Answer Coverage so abstentions are never hidden"
            actions={
              <div className="inline-flex rounded-lg border border-[#24324A] bg-[#080C14] p-0.5 text-xs">
                {(
                  [
                    { id: "all", label: "All Cases" },
                    { id: "dev", label: "Dev Split" },
                    { id: "held_out", label: "Held-Out Split" },
                  ] as const
                ).map((s) => (
                  <button
                    key={s.id}
                    type="button"
                    onClick={() => setSplitScope(s.id)}
                    className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors ${
                      splitScope === s.id
                        ? "bg-[#162033] text-sky-300"
                        : "text-[#94A3B8] hover:text-[#F1F5F9]"
                    }`}
                  >
                    {s.label}
                  </button>
                ))}
              </div>
            }
          >
            {orderedSystems.length === 0 ? (
              <EmptyState
                title={`No system rows for ${splitScope} split`}
                description="Switch split scope to All Cases to view overall benchmark results."
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-[#24324A] bg-[#162033]/70 text-[10px] uppercase tracking-wider text-[#94A3B8]">
                      <th className="px-3 py-2.5 font-semibold">System</th>
                      <th className="px-3 py-2.5 text-right font-semibold">End-to-End Acc</th>
                      <th className="px-3 py-2.5 text-right font-semibold">Conditional Acc</th>
                      <th className="px-3 py-2.5 text-right font-semibold">Coverage</th>
                      <th className="px-3 py-2.5 text-right font-semibold">Field Exact</th>
                      <th className="px-3 py-2.5 text-right font-semibold">Rule P / R / F1</th>
                      <th className="px-3 py-2.5 text-right font-semibold">Num Exact</th>
                      <th className="px-3 py-2.5 text-right font-semibold">MAE (INR)</th>
                      <th className="px-3 py-2.5 text-right font-semibold">Evid Prec</th>
                      <th className="px-3 py-2.5 text-right font-semibold">Ver Acc</th>
                      <th className="px-3 py-2.5 text-right font-semibold">Abstain Acc</th>
                      <th className="px-3 py-2.5 text-right font-semibold">FPR / FNR</th>
                      <th className="px-3 py-2.5 text-right font-semibold">P50 / P95</th>
                      <th className="px-3 py-2.5 text-right font-semibold">Tokens / Cost</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1C2940] tabular-nums">
                    {orderedSystems.map((sys) => {
                      const tone = SYSTEM_COLORS[sys.system_id]?.badge ?? "slate";
                      return (
                        <tr key={sys.system_id} className="hover:bg-[#162033]/40">
                          <td className="px-3 py-3">
                            <div className="flex items-center gap-2">
                              <Badge tone={tone}>Sys {sys.system_id}</Badge>
                              <div>
                                <div className="font-semibold text-[#F1F5F9]">
                                  {sys.label ?? `Baseline ${sys.system_id}`}
                                </div>
                                <div className="mono text-[10px] text-[#64748B]">
                                  {sys.answered_cases}/{sys.total_cases} ans · {sys.abstained_cases}{" "}
                                  abstain
                                  {sys.error_cases ? ` · ${sys.error_cases} err` : ""}
                                </div>
                              </div>
                            </div>
                          </td>
                          <td className="px-3 py-3 text-right font-semibold text-[#F1F5F9]">
                            {formatRatioAsPercent(sys.end_to_end_accuracy)}
                          </td>
                          <td className="px-3 py-3 text-right text-sky-300">
                            {formatRatioAsPercent(sys.conditional_accuracy)}
                          </td>
                          <td className="px-3 py-3 text-right text-[#CBD5E1]">
                            {formatRatioAsPercent(sys.answer_coverage)}
                          </td>
                          <td className="px-3 py-3 text-right text-[#CBD5E1]">
                            {formatRatioAsPercent(sys.field_exact_match_accuracy)}
                          </td>
                          <td className="px-3 py-3 text-right mono text-[11px] text-[#CBD5E1]">
                            {formatRatioAsPercent(sys.rule_precision)} /{" "}
                            {formatRatioAsPercent(sys.rule_recall)} /{" "}
                            <span className="font-semibold text-[#F1F5F9]">
                              {formatRatioAsPercent(sys.rule_f1)}
                            </span>
                          </td>
                          <td className="px-3 py-3 text-right text-emerald-300">
                            {formatRatioAsPercent(sys.numerical_exact_match_end_to_end)}
                          </td>
                          <td className="px-3 py-3 text-right mono text-[#F1F5F9]">
                            {formatInr(sys.monetary_mae_inr)}
                          </td>
                          <td className="px-3 py-3 text-right text-[#CBD5E1]">
                            {formatRatioAsPercent(sys.source_evidence_precision)}
                          </td>
                          <td className="px-3 py-3 text-right text-[#CBD5E1]">
                            {formatRatioAsPercent(sys.contract_version_selection_accuracy)}
                          </td>
                          <td className="px-3 py-3 text-right text-[#CBD5E1]">
                            {formatRatioAsPercent(sys.abstention_accuracy)}
                          </td>
                          <td className="px-3 py-3 text-right mono text-[11px] text-[#CBD5E1]">
                            {formatRatioAsPercent(sys.false_positive_rate)} /{" "}
                            {formatRatioAsPercent(sys.false_negative_rate)}
                          </td>
                          <td className="px-3 py-3 text-right mono text-[11px] text-[#94A3B8]">
                            {formatMs(sys.latency_p50_ms)} / {formatMs(sys.latency_p95_ms)}
                          </td>
                          <td className="px-3 py-3 text-right mono text-[11px]">
                            <div className="text-[#F1F5F9]">
                              {formatInt(sys.total_tokens)}
                            </div>
                            {Boolean(sys.synthesis_total_tokens && sys.synthesis_total_tokens > 0) && (
                              <div className="text-[10px] text-indigo-300">
                                incl. {formatInt(sys.synthesis_total_tokens)} synth
                              </div>
                            )}
                            <div className="text-[#94A3B8]">{formatUsd(sys.estimated_cost_usd)}</div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>

          {/* Clean Inline SVG Bar Visualizations */}
          {orderedSystems.length > 0 && (
            <Panel
              title={
                <span className="inline-flex items-center gap-2">
                  <BarChart3 className="h-4 w-4 text-sky-400" />
                  Visual Comparison ({splitScope === "all" ? "All Cases" : formatHumanLabel(splitScope)})
                </span>
              }
            >
              <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
                <MetricBarChart
                  title="End-to-End Accuracy"
                  subtitle="Correct outcomes across all cases including required abstentions"
                  systems={orderedSystems}
                  accessor={(s) => toNumber(s.end_to_end_accuracy)}
                  formatter={(n) => `${(n * 100).toFixed(1)}%`}
                  maxValue={1}
                />
                <MetricBarChart
                  title="Numerical Exact Match (End-to-End)"
                  subtitle="Zero-tolerance exact INR Decimal agreement with gold answer"
                  systems={orderedSystems}
                  accessor={(s) => toNumber(s.numerical_exact_match_end_to_end)}
                  formatter={(n) => `${(n * 100).toFixed(1)}%`}
                  maxValue={1}
                />
                <MetricBarChart
                  title="Monetary Mean Absolute Error (INR)"
                  subtitle="Lower is better — exact Decimal INR error on numeric answers"
                  systems={orderedSystems}
                  accessor={(s) => toNumber(s.monetary_mae_inr)}
                  formatter={(n) => formatInr(n.toFixed(2))}
                  maxValue={10}
                />
                <MetricBarChart
                  title="Answer Coverage"
                  subtitle="Fraction of cases answered rather than abstained/errored"
                  systems={orderedSystems}
                  accessor={(s) => toNumber(s.answer_coverage)}
                  formatter={(n) => `${(n * 100).toFixed(1)}%`}
                  maxValue={1}
                />
                <MetricBarChart
                  title="Abstention Accuracy"
                  subtitle="Correct refusal when evidence/version/inputs are missing"
                  systems={orderedSystems}
                  accessor={(s) => toNumber(s.abstention_accuracy)}
                  formatter={(n) => `${(n * 100).toFixed(1)}%`}
                  maxValue={1}
                />
                <MetricBarChart
                  title="P50 Latency (ms)"
                  subtitle="Median wall-clock execution time per benchmark case"
                  systems={orderedSystems}
                  accessor={(s) => toNumber(s.latency_p50_ms)}
                  formatter={(n) => `${n.toFixed(0)} ms`}
                  maxValue={1000}
                />
              </div>
            </Panel>
          )}

          {/* Case Explorer */}
          <Panel
            title={
              <span className="inline-flex items-center gap-2">
                <FlaskConical className="h-4 w-4 text-indigo-400" />
                Per-Case Benchmark Explorer ({cases.length})
              </span>
            }
            subtitle="Filter individual evaluation runs by system, dev/held-out split, and outcome"
            actions={
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <Filter className="h-3.5 w-3.5 text-[#64748B]" />
                <select
                  aria-label="Filter by system"
                  value={systemFilter}
                  onChange={(e) => setSystemFilter(e.target.value)}
                  className="rounded-md border border-[#24324A] bg-[#162033] px-2.5 py-1 text-xs text-[#F1F5F9]"
                >
                  <option value="">All Systems</option>
                  {SYSTEM_ORDER.map((s) => (
                    <option key={s} value={s}>
                      System {s}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="Filter by split"
                  value={splitFilter}
                  onChange={(e) => setSplitFilter(e.target.value)}
                  className="rounded-md border border-[#24324A] bg-[#162033] px-2.5 py-1 text-xs text-[#F1F5F9]"
                >
                  <option value="">All Splits</option>
                  <option value="dev">dev</option>
                  <option value="held_out">held_out</option>
                </select>
                <select
                  aria-label="Filter by outcome"
                  value={outcomeFilter}
                  onChange={(e) => setOutcomeFilter(e.target.value)}
                  className="rounded-md border border-[#24324A] bg-[#162033] px-2.5 py-1 text-xs text-[#F1F5F9]"
                >
                  <option value="">All Outcomes</option>
                  <option value="correct">correct</option>
                  <option value="abstained_correctly">abstained_correctly</option>
                  <option value="incorrect">incorrect</option>
                  <option value="false_positive">false_positive</option>
                  <option value="false_negative">false_negative</option>
                  <option value="error">error</option>
                </select>
              </div>
            }
          >
            {casesLoading ? (
              <div className="py-8 text-center text-xs text-[#94A3B8]">
                Loading evaluation case runs…
              </div>
            ) : cases.length === 0 ? (
              <EmptyState
                title="No Matching Benchmark Cases"
                description="Adjust the system, split, or outcome filter above."
              />
            ) : (
              <div className="max-h-[480px] overflow-auto">
                <table className="w-full text-left text-xs">
                  <thead className="sticky top-0 bg-[#162033]">
                    <tr className="border-b border-[#24324A] text-[10px] uppercase tracking-wider text-[#94A3B8]">
                      <th className="px-3 py-2 font-semibold">Case ID</th>
                      <th className="px-3 py-2 font-semibold">Sys</th>
                      <th className="px-3 py-2 font-semibold">Split</th>
                      <th className="px-3 py-2 font-semibold">Category / Charge</th>
                      <th className="px-3 py-2 font-semibold">Outcome</th>
                      <th className="px-3 py-2 text-right font-semibold">Expected</th>
                      <th className="px-3 py-2 text-right font-semibold">Predicted</th>
                      <th className="px-3 py-2 text-right font-semibold">Abs Err</th>
                      <th className="px-3 py-2 text-right font-semibold">Latency</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#1C2940] tabular-nums">
                    {cases.map((c, idx) => {
                      const cls = c.outcome_classification ?? "recorded";
                      const outcomeTone =
                        cls === "correct" || cls === "abstained_correctly"
                          ? "emerald"
                          : cls === "error" ||
                              cls === "false_positive" ||
                              cls === "incorrect"
                            ? "rose"
                            : "amber";
                      return (
                        <tr
                          key={`${c.case_id}-${c.system_id}-${idx}`}
                          className="hover:bg-[#162033]/40"
                        >
                          <td className="px-3 py-2 mono text-[11px] font-medium text-[#F1F5F9]">
                            {c.case_id}
                          </td>
                          <td className="px-3 py-2">
                            <Badge tone={SYSTEM_COLORS[c.system_id]?.badge ?? "slate"}>
                              {c.system_id}
                            </Badge>
                          </td>
                          <td className="px-3 py-2 mono text-[11px] text-[#94A3B8]">{c.split}</td>
                          <td className="px-3 py-2">
                            <div className="text-[#F1F5F9]">
                              {formatHumanLabel(c.category)}
                            </div>
                            {c.title && (
                              <div className="line-clamp-1 max-w-xs text-[11px] text-[#64748B]">
                                {c.title}
                              </div>
                            )}
                          </td>
                          <td className="px-3 py-2">
                            <Badge tone={outcomeTone}>{cls}</Badge>
                            {c.failure_category && (
                              <div className="mt-0.5 mono text-[10px] text-rose-300">
                                {c.failure_category}
                              </div>
                            )}
                          </td>
                          <td className="px-3 py-2 text-right mono text-[#CBD5E1]">
                            {c.expected_outcome === "abstain"
                              ? "ABSTAIN"
                              : formatInr(c.expected_amount_inr)}
                          </td>
                          <td className="px-3 py-2 text-right mono text-[#F1F5F9]">
                            {c.actual_outcome === "abstain"
                              ? "ABSTAIN"
                              : c.actual_outcome === "error"
                                ? "ERROR"
                                : formatInr(c.actual_amount_inr)}
                          </td>
                          <td className="px-3 py-2 text-right mono text-[#94A3B8]">
                            {formatInr(c.absolute_error_inr)}
                          </td>
                          <td className="px-3 py-2 text-right mono text-[11px] text-[#94A3B8]">
                            {formatMs(c.latency_ms)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </>
      )}

      {/* Dataset Composition Card (shown when available) */}
      {dataset && (
        <Panel
          title={
            <span className="inline-flex items-center gap-2">
              <Database className="h-4 w-4 text-sky-400" />
              Benchmark Dataset Provenance (v{dataset.dataset_version})
            </span>
          }
          subtitle="Strict separation between dev and held-out splits; gold answers are never exposed to LLM prompts"
        >
          <div className="flex flex-wrap gap-2 text-xs">
            {Object.entries(dataset.categories ?? {}).map(([cat, count]) => (
              <Badge key={cat} tone="slate" className="tabular-nums">
                {formatHumanLabel(cat)}: {count}
              </Badge>
            ))}
          </div>
        </Panel>
      )}
    </div>
  );
}
