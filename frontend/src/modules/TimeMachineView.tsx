import { type FormEvent, useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  ArrowUpRight,
  CalendarSearch,
  GitCompare,
  History,
} from "lucide-react";
import {
  fetchContractDiff,
  fetchProductTimeline,
  matchContractVersion,
} from "../api";
import type {
  ContractDiffResponse,
  ContractTimelineResponse,
  ContractVersionMatchResult,
  EvidenceJumpTarget,
  ProductCatalogEntry,
} from "../types";
import { Badge, EmptyState, ErrorAlert, Panel } from "../components/ui";
import { formatHumanLabel, shortHash } from "../utils/format";

interface Props {
  products: ProductCatalogEntry[];
  onJumpToEvidence: (target: EvidenceJumpTarget) => void;
}

export function TimeMachineView({ products, onJumpToEvidence }: Props) {
  const [productId, setProductId] = useState<string>("");
  const [timelineResp, setTimelineResp] = useState<ContractTimelineResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Diff comparison state
  const [beforeDocId, setBeforeDocId] = useState<string>("");
  const [afterDocId, setAfterDocId] = useState<string>("");
  const [diff, setDiff] = useState<ContractDiffResponse | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);

  // Date lookup tester state
  const [lookupDate, setLookupDate] = useState<string>("2025-06-15");
  const [matchResult, setMatchResult] = useState<ContractVersionMatchResult | null>(null);
  const [matchLoading, setMatchLoading] = useState(false);

  const versions = timelineResp?.versions ?? [];
  const quickLookupDates = [
    { label: "Unknown Past (2019-06-15)", date: "2019-06-15" },
    ...versions
      .filter((v) => Boolean(v.effective_from))
      .slice(0, 3)
      .map((v, i) => ({
        label: `v${i + 1} Effective (${v.effective_from})`,
        date: v.effective_from!,
      })),
  ];

  useEffect(() => {
    if (!productId && products.length > 0) {
      const multi = products.find((p) => p.version_count >= 2);
      setProductId((multi ?? products[0]).product_id);
    }
  }, [products, productId]);

  useEffect(() => {
    if (!productId) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    setDiff(null);
    setMatchResult(null);

    fetchProductTimeline(productId)
      .then((resp) => {
        if (cancelled) return;
        setTimelineResp(resp);
        const list = resp.versions ?? [];
        if (list.length >= 2) {
          setBeforeDocId(list[0].document_id);
          setAfterDocId(list[list.length - 1].document_id);
        } else {
          setBeforeDocId(list[0]?.document_id ?? "");
          setAfterDocId(list[0]?.document_id ?? "");
        }
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : String(err));
        setTimelineResp(null);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [productId]);

  useEffect(() => {
    if (!beforeDocId || !afterDocId || beforeDocId === afterDocId) {
      setDiff(null);
      return;
    }
    let cancelled = false;
    setDiffLoading(true);
    fetchContractDiff(beforeDocId, afterDocId)
      .then((d) => {
        if (!cancelled) setDiff(d);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!cancelled) setDiffLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [beforeDocId, afterDocId]);

  async function handleDateLookup(e: FormEvent) {
    e.preventDefault();
    if (!productId || !lookupDate) return;
    setMatchLoading(true);
    setError(null);
    try {
      const m = await matchContractVersion({
        product_id: productId,
        as_of_date: lookupDate,
      });
      setMatchResult(m);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setMatchLoading(false);
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold tracking-tight text-[#F1F5F9]">
            Contract Time Machine — Supersession Lineage &amp; Historical Diff
          </h2>
          <p className="mt-0.5 text-xs text-[#94A3B8]">
            Inspect chronological MITC/KFS revisions, compare exact fee &amp; condition changes, and
            verify strict abstention on unestablished historical dates.
          </p>
        </div>

        <label className="flex items-center gap-2 text-xs">
          <span className="font-medium text-[#94A3B8]">Product:</span>
          <select
            aria-label="Time Machine Product"
            value={productId}
            onChange={(e) => setProductId(e.target.value)}
            className="rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9]"
          >
            {products.map((p) => (
              <option key={p.product_id} value={p.product_id}>
                {p.issuer} — {p.product_name} ({p.version_count} ver)
              </option>
            ))}
          </select>
        </label>
      </div>

      {error && <ErrorAlert message={error} onDismiss={() => setError(null)} />}

      {/* Timeline */}
      <Panel
        title={
          <span className="inline-flex items-center gap-2">
            <History className="h-4 w-4 text-sky-400" />
            Verified Contract Version Timeline ({versions.length})
          </span>
        }
        subtitle="Ordered chronologically by effective date with explicit supersession links"
      >
        {loading ? (
          <div className="py-8 text-center text-xs text-[#94A3B8]">Loading contract timeline…</div>
        ) : versions.length === 0 ? (
          <EmptyState
            title="No Version History Found"
            description="Select a product with registered contractual documents."
          />
        ) : (
          <ol className="relative space-y-4 border-l border-[#24324A] pl-5">
            {versions.map((ver, idx) => {
              const isSuperseded = ver.superseded_by_document_ids.length > 0;
              return (
                <li
                  key={ver.document_id}
                  className="relative rounded-lg border border-[#24324A] bg-[#162033]/50 p-4 text-xs"
                >
                  <span
                    className={`absolute -left-[25px] top-5 h-2.5 w-2.5 rounded-full ring-4 ring-[#0F1624] ${
                      !isSuperseded ? "bg-emerald-400" : "bg-sky-400"
                    }`}
                  />
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="mono font-semibold text-[#F1F5F9]">
                          v{idx + 1} · {ver.title || formatHumanLabel(ver.document_kind)}
                        </span>
                        <Badge tone={!isSuperseded ? "emerald" : "slate"}>
                          {!isSuperseded ? "Active / Latest" : "Superseded"}
                        </Badge>
                        {ver.is_amendment && <Badge tone="indigo">Amendment / Revision</Badge>}
                        {ver.is_hypothetical_demo && <Badge tone="amber">Demo Reference</Badge>}
                        <Badge tone="sky">{ver.verified_rule_count} verified rules</Badge>
                      </div>
                      <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 mono text-[11px] text-[#94A3B8] tabular-nums">
                        <span>
                          Effective: {ver.effective_from ?? "Unestablished"} →{" "}
                          {ver.effective_until ?? "Open"}
                        </span>
                        <span>SHA-256: {shortHash(ver.document_sha256, 12)}</span>
                        <span>Provenance: {ver.provenance}</span>
                      </div>
                      {(ver.supersedes_document_ids.length > 0 ||
                        ver.superseded_by_document_ids.length > 0) && (
                        <div className="mt-1.5 flex flex-wrap gap-3 text-[11px] text-amber-300 mono">
                          {ver.supersedes_document_ids.length > 0 && (
                            <span>Supersedes → {ver.supersedes_document_ids.join(", ")}</span>
                          )}
                          {ver.superseded_by_document_ids.length > 0 && (
                            <span>
                              Superseded by → {ver.superseded_by_document_ids.join(", ")}
                            </span>
                          )}
                        </div>
                      )}
                    </div>
                    <button
                      type="button"
                      onClick={() =>
                        onJumpToEvidence({ documentId: ver.document_id, pageNumber: 1 })
                      }
                      className="inline-flex items-center gap-1 rounded-md border border-[#24324A] bg-[#0F1624] px-2.5 py-1 text-[11px] font-medium text-sky-300 hover:border-sky-500/50 no-print"
                    >
                      Inspect Document
                      <ArrowUpRight className="h-3 w-3" />
                    </button>
                  </div>
                </li>
              );
            })}
          </ol>
        )}
      </Panel>

      <div className="grid gap-5 xl:grid-cols-12">
        {/* Before vs After Contractual Diff */}
        <Panel
          className="xl:col-span-7"
          title={
            <span className="inline-flex items-center gap-2">
              <GitCompare className="h-4 w-4 text-indigo-400" />
              Before vs. After Contractual Diff
            </span>
          }
          subtitle={
            diff
              ? diff.summary
              : "Structured fee, threshold, and condition changes between revisions"
          }
          actions={
            versions.length >= 2 ? (
              <div className="flex flex-wrap items-center gap-1.5 text-xs">
                <select
                  aria-label="Compare From Version"
                  value={beforeDocId}
                  onChange={(e) => setBeforeDocId(e.target.value)}
                  className="rounded-md border border-[#24324A] bg-[#162033] px-2 py-1 text-[11px] text-[#F1F5F9] mono"
                >
                  {versions.map((v) => (
                    <option key={v.document_id} value={v.document_id}>
                      {v.effective_from ?? shortHash(v.document_id, 10)}
                    </option>
                  ))}
                </select>
                <ArrowRight className="h-3.5 w-3.5 text-[#64748B]" />
                <select
                  aria-label="Compare To Version"
                  value={afterDocId}
                  onChange={(e) => setAfterDocId(e.target.value)}
                  className="rounded-md border border-[#24324A] bg-[#162033] px-2 py-1 text-[11px] text-[#F1F5F9] mono"
                >
                  {versions.map((v) => (
                    <option key={v.document_id} value={v.document_id}>
                      {v.effective_from ?? shortHash(v.document_id, 10)}
                    </option>
                  ))}
                </select>
              </div>
            ) : undefined
          }
        >
          {versions.length < 2 ? (
            <EmptyState
              title="Single Version Registered"
              description="At least two contract versions for the same product are required to generate a before-vs-after contractual diff."
            />
          ) : diffLoading ? (
            <div className="py-8 text-center text-xs text-[#94A3B8]">Computing version diff…</div>
          ) : !diff || diff.diffs.length === 0 ? (
            <EmptyState
              title="No Structural Rule Differences Detected"
              description="Select two distinct effective versions above to compare changed fees and conditions."
            />
          ) : (
            <div className="space-y-3">
              <div className="flex flex-wrap gap-2 text-[11px] tabular-nums">
                <Badge tone="amber">Modified: {diff.changed_count}</Badge>
                <Badge tone="emerald">Added: {diff.added_count}</Badge>
                <Badge tone="rose">Removed: {diff.removed_count}</Badge>
                <Badge tone="slate">Unchanged: {diff.unchanged_count}</Badge>
              </div>
              {diff.diffs.map((ch, idx) => {
                const tone =
                  ch.change_kind === "added"
                    ? "emerald"
                    : ch.change_kind === "removed"
                      ? "rose"
                      : ch.change_kind === "modified"
                        ? "amber"
                        : "slate";
                return (
                  <div
                    key={idx}
                    className="rounded-lg border border-[#24324A] bg-[#080C14]/80 p-3.5 text-xs space-y-2"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="font-semibold text-[#F1F5F9]">
                          {formatHumanLabel(ch.rule_type)}
                        </span>
                        <span className="mono text-[11px] text-[#94A3B8]">({ch.field_path})</span>
                      </div>
                      <Badge tone={tone}>{ch.change_kind}</Badge>
                    </div>
                    <p className="text-[#CBD5E1]">{ch.impact_summary}</p>
                    <div className="grid gap-2 sm:grid-cols-2 mono text-[11px]">
                      <div className="rounded border border-rose-500/20 bg-rose-950/20 px-2.5 py-1.5 text-rose-200">
                        <span className="block text-[9px] uppercase text-rose-400">Before</span>
                        {ch.before_value ?? "—"}
                      </div>
                      <div className="rounded border border-emerald-500/20 bg-emerald-950/20 px-2.5 py-1.5 text-emerald-200">
                        <span className="block text-[9px] uppercase text-emerald-400">After</span>
                        {ch.after_value ?? "—"}
                      </div>
                    </div>
                    {ch.after_quote && (
                      <div className="flex items-center justify-between gap-2 border-t border-[#1C2940] pt-2 text-[11px]">
                        <span className="truncate mono text-[#94A3B8]">
                          Revision quote: “{ch.after_quote}”
                        </span>
                        <button
                          type="button"
                          onClick={() =>
                            onJumpToEvidence({
                              documentId: diff.after_version.document_id,
                              pageNumber: 1,
                              quote: ch.after_quote ?? undefined,
                            })
                          }
                          className="shrink-0 text-sky-400 hover:underline no-print"
                        >
                          View Revision
                        </button>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </Panel>

        {/* Historical Date-Lookup Tester */}
        <Panel
          className="xl:col-span-5"
          title={
            <span className="inline-flex items-center gap-2">
              <CalendarSearch className="h-4 w-4 text-emerald-400" />
              Historical Date-Lookup Tester
            </span>
          }
          subtitle="Verify exact date matching — unknown historical dates trigger strict abstention"
        >
          <form onSubmit={(e) => void handleDateLookup(e)} className="space-y-3">
            <label className="block text-xs">
              <span className="font-medium text-[#F1F5F9]">Transaction / Fee Date</span>
              <input
                type="date"
                required
                value={lookupDate}
                onChange={(e) => setLookupDate(e.target.value)}
                className="mt-1.5 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-2 text-xs text-[#F1F5F9] mono"
              />
            </label>

            <div className="flex flex-wrap gap-1.5 text-[11px]">
              {quickLookupDates.map((q) => (
                <button
                  key={`${q.label}-${q.date}`}
                  type="button"
                  onClick={() => setLookupDate(q.date)}
                  className="rounded border border-[#24324A] bg-[#162033] px-2 py-1 text-[#94A3B8] hover:border-sky-500/50 hover:text-[#F1F5F9]"
                >
                  {q.label}
                </button>
              ))}
            </div>

            <button
              type="submit"
              disabled={matchLoading || !productId}
              className="w-full rounded-lg bg-sky-600 px-4 py-2 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
            >
              {matchLoading ? "Matching Version…" : "Test Historical Date Match"}
            </button>
          </form>

          {matchResult && (
            <div
              className={`mt-4 rounded-lg border p-3.5 text-xs ${
                matchResult.status === "matched"
                  ? "border-emerald-500/30 bg-emerald-950/25"
                  : "border-amber-500/40 bg-amber-950/30"
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-[#F1F5F9]">
                  {matchResult.status === "matched"
                    ? "Verified Historical Version Matched"
                    : "Strict Abstention Triggered"}
                </span>
                <Badge tone={matchResult.status === "matched" ? "emerald" : "amber"}>
                  {formatHumanLabel(matchResult.status)}
                </Badge>
              </div>
              {matchResult.matched_version ? (
                <div className="mt-2 space-y-1 mono text-[11px] text-[#CBD5E1]">
                  <div>Document: {matchResult.matched_version.document_id}</div>
                  <div>
                    Effective: {matchResult.matched_version.effective_from ?? "null"} →{" "}
                    {matchResult.matched_version.effective_until ?? "open"}
                  </div>
                  <div>
                    SHA-256: {shortHash(matchResult.matched_version.document_sha256, 16)}
                  </div>
                  <div>Applicable verified rules: {matchResult.applicable_rule_ids.length}</div>
                </div>
              ) : (
                <div className="mt-2 flex items-start gap-2 text-amber-200">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                  <p>
                    {matchResult.abstention_reason ??
                      "No registered contract version covers this date. CrashLab strictly abstains instead of applying a newer contract retroactively."}
                  </p>
                </div>
              )}
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}
