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

const SYSTEM_COLORS: Record<
  string,
  { bar: string; badge: "neutral" | "amber" | "white" | "emerald" }
> = {
  A: { bar: "var(--svg-bar-a)", badge: "neutral" },
  B: { bar: "var(--svg-bar-b)", badge: "neutral" },
  C: { bar: "var(--svg-bar-c)", badge: "white" },
  D: { bar: "var(--svg-bar-d)", badge: "emerald" },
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

function SelectiveRiskCoverageChart({
  systems,
  splitLabel,
}: {
  systems: SystemMetricsSummary[];
  splitLabel: string;
}) {
  const plotted = systems
    .map((s) => {
      const cov = toNumber(s.answerable_coverage ?? s.answer_coverage);
      const fpr = toNumber(s.false_positive_rate);
      const condAcc = toNumber(s.conditional_accuracy);
      const condErr = condAcc !== null ? Math.max(0, 1 - condAcc) : null;
      return {
        id: s.system_id,
        label: s.label ?? `System ${s.system_id}`,
        cov,
        fpr,
        condErr,
      };
    })
    .filter((p): p is { id: string; label: string; cov: number; fpr: number; condErr: number | null } =>
      p.cov !== null && p.fpr !== null,
    );

  if (plotted.length === 0) return null;

  const maxObservedFpr = Math.max(...plotted.map((p) => p.fpr), 0);
  const yCeiling = Math.min(1, Math.max(0.4, Math.ceil((maxObservedFpr * 1.2) * 10) / 10));

  const W = 640;
  const H = 250;
  const padL = 58;
  const padR = 28;
  const padT = 22;
  const padB = 42;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const xOf = (cov: number) => padL + Math.max(0, Math.min(1, cov)) * plotW;
  const yOf = (fpr: number) =>
    padT + plotH - Math.max(0, Math.min(1, fpr / yCeiling)) * plotH;

  const xTicks = [0, 0.25, 0.5, 0.75, 1];
  const yTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * yCeiling);

  // Detect overlapping points (e.g. Sys C and Sys D sharing identical coverage & 0% FPR)
  const groupedCoords = new Map<string, string[]>();
  for (const pt of plotted) {
    const key = `${pt.cov.toFixed(3)}:${pt.fpr.toFixed(3)}`;
    groupedCoords.set(key, [...(groupedCoords.get(key) ?? []), pt.id]);
  }

  const zeroRiskSystems = plotted.filter((p) => p.fpr === 0);

  return (
    <div
      data-testid="risk-coverage-chart"
      className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-4"
    >
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-xs font-semibold text-[var(--ink-primary)]">
            Selective Risk (False Positive Rate) vs. Answerable Coverage ({splitLabel})
          </h3>
          <p className="mt-0.5 text-[11px] text-[var(--ink-muted)]">
            Lower-right is optimal: high answerable coverage anchored on the 0.0% false-positive
            abstention floor. Computed live from benchmark artifact metrics.
          </p>
        </div>
        {zeroRiskSystems.length > 0 && (
          <Badge tone="emerald">
            0.0% FPR Floor: Sys {zeroRiskSystems.map((z) => z.id).join(" / ")} (
            {(zeroRiskSystems[0].cov * 100).toFixed(1)}% cov)
          </Badge>
        )}
      </div>

      <svg
        role="img"
        aria-label="Selective Risk versus Answerable Coverage chart comparing Systems A, B, C, and D"
        viewBox={`0 0 ${W} ${H}`}
        className="w-full overflow-visible"
      >
        {/* Subtle 0% FPR optimal safe-zone band */}
        <rect
          x={padL}
          y={yOf(0) - 10}
          width={plotW}
          height={10}
          fill="var(--sem-emerald-bg)"
          opacity="0.85"
        />

        {/* Horizontal gridlines & Y labels */}
        {yTicks.map((val, idx) => {
          const y = yOf(val);
          const isFloor = idx === 0;
          return (
            <g key={`y-${idx}`}>
              <line
                x1={padL}
                y1={y}
                x2={padL + plotW}
                y2={y}
                stroke={isFloor ? "var(--sem-emerald-solid)" : "var(--border-hairline)"}
                strokeWidth={isFloor ? 1.5 : 1}
                strokeDasharray={isFloor ? "4 3" : undefined}
              />
              <text
                x={padL - 8}
                y={y + 4}
                textAnchor="end"
                fill={isFloor ? "var(--sem-emerald-ink)" : "var(--ink-muted)"}
                fontSize="10"
                fontFamily="ui-monospace, monospace"
              >
                {(val * 100).toFixed(0)}%
              </text>
            </g>
          );
        })}

        {/* Vertical gridlines & X labels */}
        {xTicks.map((val, idx) => {
          const x = xOf(val);
          return (
            <g key={`x-${idx}`}>
              <line
                x1={x}
                y1={padT}
                x2={x}
                y2={padT + plotH}
                stroke="var(--border-hairline)"
                strokeWidth="1"
                opacity="0.65"
              />
              <text
                x={x}
                y={padT + plotH + 16}
                textAnchor="middle"
                fill="var(--ink-muted)"
                fontSize="10"
                fontFamily="ui-monospace, monospace"
              >
                {(val * 100).toFixed(0)}%
              </text>
            </g>
          );
        })}

        {/* Axis Titles */}
        <text
          x={padL + plotW / 2}
          y={H - 6}
          textAnchor="middle"
          fill="var(--ink-secondary)"
          fontSize="10.5"
          fontWeight="600"
        >
          Answerable Coverage (%) →
        </text>
        <text
          x={14}
          y={padT + plotH / 2}
          textAnchor="middle"
          fill="var(--ink-secondary)"
          fontSize="10.5"
          fontWeight="600"
          transform={`rotate(-90, 14, ${padT + plotH / 2})`}
        >
          False Positive Rate (%) ↑
        </text>

        {/* System Points */}
        {plotted.map((pt) => {
          const key = `${pt.cov.toFixed(3)}:${pt.fpr.toFixed(3)}`;
          const group = groupedCoords.get(key) ?? [pt.id];
          const indexInGroup = group.indexOf(pt.id);
          const isPrimaryOfGroup = indexInGroup === 0;
          const cx = xOf(pt.cov);
          const cy = yOf(pt.fpr);
          const isZeroRisk = pt.fpr === 0;
          const fillColor = isZeroRisk
            ? "var(--sem-emerald-solid)"
            : pt.fpr >= 0.2
              ? "var(--sem-rose-solid)"
              : "var(--sem-amber-solid)";
          const labelText = isPrimaryOfGroup
            ? `Sys ${group.join("/")} (${(pt.cov * 100).toFixed(1)}% · ${(pt.fpr * 100).toFixed(1)}% FPR)`
            : null;
          const anchorEnd = pt.cov > 0.65;
          const labelX = anchorEnd ? cx - 10 : cx + 10;
          const labelY = isZeroRisk ? cy - 12 : pt.fpr > yCeiling * 0.78 ? cy + 16 : cy - 10;

          return (
            <g
              key={pt.id}
              data-system-point={pt.id}
              data-coverage={pt.cov.toFixed(4)}
              data-fpr={pt.fpr.toFixed(4)}
            >
              <title>
                {`${pt.label}: Answerable Coverage ${(pt.cov * 100).toFixed(1)}%, False Positive Rate ${(pt.fpr * 100).toFixed(1)}%${
                  pt.condErr !== null ? `, Conditional Error ${(pt.condErr * 100).toFixed(1)}%` : ""
                }`}
              </title>
              {isZeroRisk && isPrimaryOfGroup && (
                <circle
                  cx={cx}
                  cy={cy}
                  r={11}
                  fill="var(--sem-emerald-bg)"
                  stroke="var(--sem-emerald-solid)"
                  strokeWidth="1.25"
                />
              )}
              <circle
                cx={cx + (group.length > 1 ? (indexInGroup - 0.5) * 3 : 0)}
                cy={cy}
                r={isZeroRisk ? 5.5 : 5}
                fill={fillColor}
                stroke="var(--bg-surface)"
                strokeWidth="1.75"
              />
              {labelText && (
                <text
                  x={labelX}
                  y={labelY}
                  textAnchor={anchorEnd ? "end" : "start"}
                  fill={isZeroRisk ? "var(--sem-emerald-ink)" : "var(--ink-primary)"}
                  fontSize="10.5"
                  fontWeight="600"
                  fontFamily="ui-monospace, monospace"
                >
                  {labelText}
                </text>
              )}
            </g>
          );
        })}
      </svg>

      {/* Compact Tabular Readout Strip */}
      <div className="mt-3 grid gap-2 border-t border-[var(--border-hairline)] pt-3 sm:grid-cols-2 lg:grid-cols-4">
        {plotted.map((pt) => {
          const riskTone =
            pt.fpr === 0 ? "emerald" : pt.fpr >= 0.2 ? "rose" : "amber";
          return (
            <div
              key={pt.id}
              className="flex items-center justify-between gap-2 rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[11px]"
            >
              <div className="flex items-center gap-1.5">
                <Badge tone={riskTone}>Sys {pt.id}</Badge>
                <span className="mono text-[var(--ink-secondary)] tabular-nums">
                  {(pt.cov * 100).toFixed(1)}% cov
                </span>
              </div>
              <div className="text-right mono tabular-nums">
                <span
                  style={{
                    color:
                      pt.fpr === 0
                        ? "var(--sem-emerald-ink)"
                        : pt.fpr >= 0.2
                          ? "var(--sem-rose-ink)"
                          : "var(--sem-amber-ink)",
                  }}
                  className="font-semibold"
                >
                  {(pt.fpr * 100).toFixed(1)}% FPR
                </span>
                {pt.condErr !== null && (
                  <span className="block text-[9px] text-[var(--ink-muted)]">
                    {(pt.condErr * 100).toFixed(1)}% cond err
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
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
    <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5">
      <div className="mb-2.5">
        <h3 className="text-xs font-medium text-[var(--ink-primary)]">{title}</h3>
        <p className="text-[11px] text-[var(--ink-muted)]">{subtitle}</p>
      </div>
      <svg
        role="img"
        aria-label={title}
        viewBox={`0 0 360 ${Math.max(120, values.length * 34 + 8)}`}
        className="w-full"
      >
        {values.map((item, idx) => {
          const y = idx * 34 + 6;
          const pct = item.val !== null ? Math.min(1, Math.max(0, item.val / dynamicMax)) : 0;
          const barWidth = Math.max(2, pct * 218);
          const color = SYSTEM_COLORS[item.id]?.bar ?? "var(--svg-bar-c)";
          return (
            <g key={item.id} transform={`translate(0, ${y})`}>
              <text
                x="0"
                y="14"
                fill="var(--ink-secondary)"
                fontSize="11"
                fontWeight="600"
                fontFamily="ui-monospace, monospace"
              >
                Sys {item.id}
              </text>
              <rect
                x="52"
                y="3"
                width="218"
                height="15"
                rx="3"
                fill="var(--svg-track-bg)"
                stroke="var(--svg-track-stroke)"
              />
              {item.val !== null && (
                <rect x="52" y="3" width={barWidth} height="15" rx="3" fill={color} />
              )}
              <text
                x="278"
                y="14"
                fill="var(--ink-primary)"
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
    <div className="space-y-4">
      {/* Compact Actions Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 no-print">
        <p className="max-w-3xl text-xs text-[var(--ink-secondary)]">
          {latest?.research_question ??
            "Model-controlled benchmark comparing direct LLM QA (A) against structured extraction + Decimal execution (B/C/D)."}
        </p>
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            onClick={() => void loadSummary()}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)] disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Reload
          </button>
          {latest?.status === "measured" && (
            <>
              <button
                type="button"
                onClick={handleDownloadJson}
                className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
              >
                <FileJson className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                JSON
              </button>
              <a
                href="/api/evaluation/export.csv"
                download="crashlab_evaluation_cases.csv"
                className="cta-primary inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-semibold transition-colors"
              >
                <Download className="h-3.5 w-3.5" />
                Export CSV
              </a>
            </>
          )}
        </div>
      </div>

      {error && <ErrorAlert message={error} onDismiss={() => setError(null)} />}

      {/* Live Side-by-Side Comparison */}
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
          subtitle="CrashLab never fabricates benchmark statistics."
        >
          <EmptyState
            icon={<Clock style={{ color: "var(--sem-amber-ink)" }} className="h-7 w-7" />}
            title="Pending measurement"
            description={
              latest?.message ??
              "No measured benchmark artifact (eval/results/latest_summary.json) is available yet."
            }
            action={
              <code className="block rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 py-2 mono text-[11px] text-[var(--ink-primary)]">
                python -m eval.runner --systems A,B,C,D --output-dir eval/results
              </code>
            }
          />
          {dataset && (
            <div className="mt-4 grid gap-3 sm:grid-cols-4">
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
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <MetricTile
              label="Measurement Status"
              value="Measured"
              accent="emerald"
              subtext={formatDateShort(latest.run_timestamp_utc)}
            />
            <MetricTile
              label="Benchmark Dataset"
              value={`${latest.total_cases ?? dataset?.total_cases ?? 0} cases`}
              subtext={`v${latest.dataset_version ?? "1.0.0"} · dev ${latest.dev_cases ?? dataset?.splits?.dev ?? "?"} / held-out ${latest.held_out_cases ?? dataset?.splits?.held_out ?? "?"}`}
            />
            <MetricTile
              label="Controlled Model"
              value={
                <span className="text-sm">
                  {latest.models?.extraction_and_qa ?? orderedSystems[0]?.model_id ?? "—"}
                </span>
              }
              subtext={`Synthesis: ${latest.models?.synthesis ?? "gemini-4-carbon"}`}
            />
            <MetricTile
              label="Dataset SHA-256"
              value={<span className="text-sm">{shortHash(latest.dataset_sha256, 12)}</span>}
              subtext={`Prompt ${latest.prompt_version ?? "—"} · SDK ${latest.sdk_version ?? "—"}`}
            />
            <MetricTile
              label="Run ID"
              value={<span className="text-sm">{latest.run_id ?? "latest"}</span>}
              subtext="Verbatim disk artifact"
            />
          </div>

          <Panel
            title="Baseline Comparison — System A vs B vs C vs D"
            subtitle="Reports both End-to-End Accuracy and Conditional Accuracy alongside Answer Coverage"
            actions={
              <div className="inline-flex rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-0.5 text-xs">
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
                    className={`rounded px-2.5 py-1 text-[11px] font-medium transition-colors ${
                      splitScope === s.id
                        ? "bg-[var(--bg-surface)] text-[var(--ink-primary)] shadow-xs"
                        : "text-[var(--ink-muted)] hover:text-[var(--ink-secondary)]"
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
                    <tr className="border-b border-[var(--border-hairline)] bg-[var(--bg-elevated)] text-[10px] uppercase tracking-wider text-[var(--ink-muted)]">
                      <th className="px-3 py-2 font-medium">System</th>
                      <th className="px-3 py-2 text-right font-medium">E2E Acc</th>
                      <th className="px-3 py-2 text-right font-medium">Cond Acc</th>
                      <th className="px-3 py-2 text-right font-medium">Coverage</th>
                      <th className="px-3 py-2 text-right font-medium">Field Exact</th>
                      <th className="px-3 py-2 text-right font-medium">Rule P / R / F1</th>
                      <th className="px-3 py-2 text-right font-medium">Num Exact</th>
                      <th className="px-3 py-2 text-right font-medium">MAE (INR)</th>
                      <th className="px-3 py-2 text-right font-medium">Evid Prec</th>
                      <th className="px-3 py-2 text-right font-medium">Ver Acc</th>
                      <th className="px-3 py-2 text-right font-medium">Abstain</th>
                      <th className="px-3 py-2 text-right font-medium">FPR / FNR</th>
                      <th className="px-3 py-2 text-right font-medium">P50 / P95</th>
                      <th className="px-3 py-2 text-right font-medium">Tokens / Cost</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-subtle)] mono tabular-nums">
                    {orderedSystems.map((sys) => {
                      const tone = SYSTEM_COLORS[sys.system_id]?.badge ?? "neutral";
                      return (
                        <tr key={sys.system_id} className="hover:bg-[var(--bg-elevated)]">
                          <td className="px-3 py-2.5 font-sans">
                            <div className="flex items-center gap-2">
                              <Badge tone={tone}>Sys {sys.system_id}</Badge>
                              <div>
                                <div className="font-medium text-[var(--ink-primary)]">
                                  {sys.label ?? `Baseline ${sys.system_id}`}
                                </div>
                                <div className="mono text-[10px] text-[var(--ink-muted)] tabular-nums">
                                  {sys.answered_cases}/{sys.total_cases} ans · {sys.abstained_cases}{" "}
                                  abstain
                                  {sys.error_cases ? ` · ${sys.error_cases} err` : ""}
                                </div>
                              </div>
                            </div>
                          </td>
                          <td className="px-3 py-2.5 text-right font-semibold text-[var(--ink-primary)]">
                            {formatRatioAsPercent(sys.end_to_end_accuracy)}
                          </td>
                          <td className="px-3 py-2.5 text-right text-[var(--ink-primary)]">
                            {formatRatioAsPercent(sys.conditional_accuracy)}
                          </td>
                          <td className="px-3 py-2.5 text-right text-[var(--ink-secondary)]">
                            {formatRatioAsPercent(sys.answer_coverage)}
                          </td>
                          <td className="px-3 py-2.5 text-right text-[var(--ink-secondary)]">
                            {formatRatioAsPercent(sys.field_exact_match_accuracy)}
                          </td>
                          <td className="px-3 py-2.5 text-right text-[11px] text-[var(--ink-secondary)]">
                            {formatRatioAsPercent(sys.rule_precision)} /{" "}
                            {formatRatioAsPercent(sys.rule_recall)} /{" "}
                            <span className="font-semibold text-[var(--ink-primary)]">
                              {formatRatioAsPercent(sys.rule_f1)}
                            </span>
                          </td>
                          <td
                            style={{ color: "var(--sem-emerald-ink)" }}
                            className="px-3 py-2.5 text-right font-medium"
                          >
                            {formatRatioAsPercent(sys.numerical_exact_match_end_to_end)}
                          </td>
                          <td className="px-3 py-2.5 text-right text-[var(--ink-primary)]">
                            {formatInr(sys.monetary_mae_inr)}
                          </td>
                          <td className="px-3 py-2.5 text-right text-[var(--ink-secondary)]">
                            {formatRatioAsPercent(sys.source_evidence_precision)}
                          </td>
                          <td className="px-3 py-2.5 text-right text-[var(--ink-secondary)]">
                            {formatRatioAsPercent(sys.contract_version_selection_accuracy)}
                          </td>
                          <td className="px-3 py-2.5 text-right text-[var(--ink-secondary)]">
                            {formatRatioAsPercent(sys.abstention_accuracy)}
                          </td>
                          <td className="px-3 py-2.5 text-right text-[11px] text-[var(--ink-secondary)]">
                            {formatRatioAsPercent(sys.false_positive_rate)} /{" "}
                            {formatRatioAsPercent(sys.false_negative_rate)}
                          </td>
                          <td className="px-3 py-2.5 text-right text-[11px] text-[var(--ink-muted)]">
                            {formatMs(sys.latency_p50_ms)} / {formatMs(sys.latency_p95_ms)}
                          </td>
                          <td className="px-3 py-2.5 text-right text-[11px]">
                            <div className="text-[var(--ink-primary)]">
                              {formatInt(sys.total_tokens)}
                            </div>
                            {Boolean(sys.synthesis_total_tokens && sys.synthesis_total_tokens > 0) && (
                              <div className="text-[10px] text-[var(--ink-muted)]">
                                incl. {formatInt(sys.synthesis_total_tokens)} synth
                              </div>
                            )}
                            <div className="text-[var(--ink-secondary)]">
                              {formatUsd(sys.estimated_cost_usd)}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>

          {/* Inline SVG Comparison Charts */}
          {orderedSystems.length > 0 && (
            <Panel
              title={
                <span className="inline-flex items-center gap-2">
                  <BarChart3 className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                  Visual Comparison (
                  {splitScope === "all" ? "All Cases" : formatHumanLabel(splitScope)})
                </span>
              }
            >
              <div className="space-y-4">
                <SelectiveRiskCoverageChart
                  systems={orderedSystems}
                  splitLabel={splitScope === "all" ? "All Cases" : formatHumanLabel(splitScope)}
                />

                <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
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
                  subtitle="Zero-tolerance exact INR Decimal agreement"
                  systems={orderedSystems}
                  accessor={(s) => toNumber(s.numerical_exact_match_end_to_end)}
                  formatter={(n) => `${(n * 100).toFixed(1)}%`}
                  maxValue={1}
                />
                <MetricBarChart
                  title="Monetary MAE (INR)"
                  subtitle="Lower is better — exact Decimal INR error"
                  systems={orderedSystems}
                  accessor={(s) => toNumber(s.monetary_mae_inr)}
                  formatter={(n) => formatInr(n.toFixed(2))}
                  maxValue={10}
                />
                <MetricBarChart
                  title="Answer Coverage"
                  subtitle="Fraction answered rather than abstained"
                  systems={orderedSystems}
                  accessor={(s) => toNumber(s.answer_coverage)}
                  formatter={(n) => `${(n * 100).toFixed(1)}%`}
                  maxValue={1}
                />
                <MetricBarChart
                  title="Abstention Accuracy"
                  subtitle="Correct refusal when evidence or dates are missing"
                  systems={orderedSystems}
                  accessor={(s) => toNumber(s.abstention_accuracy)}
                  formatter={(n) => `${(n * 100).toFixed(1)}%`}
                  maxValue={1}
                />
                <MetricBarChart
                  title="P50 Latency (ms)"
                  subtitle="Median wall-clock execution time per case"
                  systems={orderedSystems}
                  accessor={(s) => toNumber(s.latency_p50_ms)}
                  formatter={(n) => `${n.toFixed(0)} ms`}
                  maxValue={1000}
                />
                </div>
              </div>
            </Panel>
          )}

          {/* Per-Case Explorer */}
          <Panel
            title={
              <span className="inline-flex items-center gap-2">
                <FlaskConical className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                Per-Case Benchmark Explorer ({cases.length})
              </span>
            }
            actions={
              <div className="flex flex-wrap items-center gap-1.5 text-xs">
                <Filter className="h-3.5 w-3.5 text-[var(--ink-muted)]" />
                <select
                  aria-label="Filter by system"
                  value={systemFilter}
                  onChange={(e) => setSystemFilter(e.target.value)}
                  className="rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2 py-1 text-xs text-[var(--ink-primary)]"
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
                  className="rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2 py-1 text-xs text-[var(--ink-primary)]"
                >
                  <option value="">All Splits</option>
                  <option value="dev">dev</option>
                  <option value="held_out">held_out</option>
                </select>
                <select
                  aria-label="Filter by outcome"
                  value={outcomeFilter}
                  onChange={(e) => setOutcomeFilter(e.target.value)}
                  className="rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2 py-1 text-xs text-[var(--ink-primary)]"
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
              <div className="py-8 text-center text-xs text-[var(--ink-secondary)]">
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
                  <thead className="sticky top-0 bg-[var(--bg-elevated)]">
                    <tr className="border-b border-[var(--border-hairline)] text-[10px] uppercase tracking-wider text-[var(--ink-muted)]">
                      <th className="px-3 py-2 font-medium">Case ID</th>
                      <th className="px-3 py-2 font-medium">Sys</th>
                      <th className="px-3 py-2 font-medium">Split</th>
                      <th className="px-3 py-2 font-medium">Category</th>
                      <th className="px-3 py-2 font-medium">Outcome</th>
                      <th className="px-3 py-2 text-right font-medium">Expected</th>
                      <th className="px-3 py-2 text-right font-medium">Predicted</th>
                      <th className="px-3 py-2 text-right font-medium">Abs Err</th>
                      <th className="px-3 py-2 text-right font-medium">Latency</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-subtle)] tabular-nums">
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
                          className="hover:bg-[var(--bg-elevated)]"
                        >
                          <td className="px-3 py-2 mono text-[11px] font-medium text-[var(--ink-primary)]">
                            {c.case_id}
                          </td>
                          <td className="px-3 py-2">
                            <Badge tone={SYSTEM_COLORS[c.system_id]?.badge ?? "neutral"}>
                              {c.system_id}
                            </Badge>
                          </td>
                          <td className="px-3 py-2 mono text-[11px] text-[var(--ink-secondary)]">
                            {c.split}
                          </td>
                          <td className="px-3 py-2">
                            <div className="text-[var(--ink-primary)]">
                              {formatHumanLabel(c.category)}
                            </div>
                            {c.title && (
                              <div className="line-clamp-1 max-w-xs text-[11px] text-[var(--ink-muted)]">
                                {c.title}
                              </div>
                            )}
                          </td>
                          <td className="px-3 py-2">
                            <Badge tone={outcomeTone}>{cls}</Badge>
                            {c.failure_category && (
                              <div
                                style={{ color: "var(--sem-rose-ink)" }}
                                className="mt-0.5 mono text-[10px]"
                              >
                                {c.failure_category}
                              </div>
                            )}
                          </td>
                          <td className="px-3 py-2 text-right mono text-[var(--ink-secondary)]">
                            {c.expected_outcome === "abstain"
                              ? "ABSTAIN"
                              : formatInr(c.expected_amount_inr)}
                          </td>
                          <td className="px-3 py-2 text-right mono text-[var(--ink-primary)]">
                            {c.actual_outcome === "abstain"
                              ? "ABSTAIN"
                              : c.actual_outcome === "error"
                                ? "ERROR"
                                : formatInr(c.actual_amount_inr)}
                          </td>
                          <td className="px-3 py-2 text-right mono text-[var(--ink-muted)]">
                            {formatInr(c.absolute_error_inr)}
                          </td>
                          <td className="px-3 py-2 text-right mono text-[11px] text-[var(--ink-muted)]">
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

      {dataset && (
        <Panel
          title={
            <span className="inline-flex items-center gap-2">
              <Database className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
              Benchmark Dataset Provenance (v{dataset.dataset_version})
            </span>
          }
          subtitle="Strict dev / held-out issuer separation; gold answers never enter prompts"
        >
          <div className="flex flex-wrap gap-1.5 text-xs">
            {Object.entries(dataset.categories ?? {}).map(([cat, count]) => (
              <Badge key={cat} tone="neutral" className="mono tabular-nums">
                {formatHumanLabel(cat)}: {count}
              </Badge>
            ))}
          </div>
        </Panel>
      )}
    </div>
  );
}
