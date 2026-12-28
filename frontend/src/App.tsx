import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  BarChart3,
  FileSearch,
  History,
  RefreshCw,
  Scale,
  ShieldCheck,
  Sliders,
} from "lucide-react";
import {
  fetchDocuments,
  fetchHealth,
  fetchProducts,
  fetchReports,
  fetchVerifierPresets,
} from "./api";
import type {
  ChargeVerifierPreset,
  CompilationReport,
  DocumentRecord,
  EvidenceJumpTarget,
  HealthResponse,
  ProductCatalogEntry,
} from "./types";
import { ChargeVerifierView } from "./modules/ChargeVerifierView";
import { SimulatorView } from "./modules/SimulatorView";
import { TimeMachineView } from "./modules/TimeMachineView";
import { EvidenceExplorerView } from "./modules/EvidenceExplorerView";
import { RegulatoryView } from "./modules/RegulatoryView";
import { EvaluationLabView } from "./modules/EvaluationLabView";
import { ErrorAlert } from "./components/ui";

export type NavSection =
  | "verifier"
  | "simulator"
  | "time-machine"
  | "evidence"
  | "regulatory"
  | "evaluation";

const NAV_ITEMS: Array<{
  id: NavSection;
  label: string;
  shortLabel: string;
  description: string;
  icon: typeof ShieldCheck;
}> = [
  {
    id: "verifier",
    label: "Charge Verifier",
    shortLabel: "Verifier",
    description: "Audit reported fees & export draft",
    icon: ShieldCheck,
  },
  {
    id: "simulator",
    label: "Crash Simulator",
    shortLabel: "Simulator",
    description: "Deterministic slab & waiver explorer",
    icon: Sliders,
  },
  {
    id: "time-machine",
    label: "Contract Time Machine",
    shortLabel: "Time Machine",
    description: "Version lineage & revision diffs",
    icon: History,
  },
  {
    id: "evidence",
    label: "Evidence Explorer",
    shortLabel: "Evidence",
    description: "PDF page images, tables & acquisition",
    icon: FileSearch,
  },
  {
    id: "regulatory",
    label: "Regulatory Assessment",
    shortLabel: "RBI Rules",
    description: "Curated RBI Master Direction checks",
    icon: Scale,
  },
  {
    id: "evaluation",
    label: "AI Evaluation Lab",
    shortLabel: "Eval Lab",
    description: "Model-controlled A/B/C/D benchmark",
    icon: BarChart3,
  },
];

export default function App() {
  const [section, setSection] = useState<NavSection>("verifier");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [documents, setDocuments] = useState<DocumentRecord[]>([]);
  const [reports, setReports] = useState<CompilationReport[]>([]);
  const [products, setProducts] = useState<ProductCatalogEntry[]>([]);
  const [presets, setPresets] = useState<ChargeVerifierPreset[]>([]);
  const [loading, setLoading] = useState(true);
  const [bootError, setBootError] = useState<string | null>(null);
  const [evidenceJump, setEvidenceJump] = useState<EvidenceJumpTarget | null>(null);

  const refreshCore = useCallback(async () => {
    setLoading(true);
    setBootError(null);
    try {
      const results = await Promise.allSettled([
        fetchHealth(),
        fetchDocuments(),
        fetchReports(),
        fetchProducts(),
        fetchVerifierPresets(),
      ]);
      const errors: string[] = [];
      if (results[0].status === "fulfilled") setHealth(results[0].value);
      else errors.push(`health: ${results[0].reason instanceof Error ? results[0].reason.message : String(results[0].reason)}`);

      if (results[1].status === "fulfilled") setDocuments(results[1].value);
      else {
        setDocuments([]);
        errors.push(`documents: ${results[1].reason instanceof Error ? results[1].reason.message : String(results[1].reason)}`);
      }

      if (results[2].status === "fulfilled") setReports(results[2].value);
      else {
        setReports([]);
        errors.push(`reports: ${results[2].reason instanceof Error ? results[2].reason.message : String(results[2].reason)}`);
      }

      if (results[3].status === "fulfilled") setProducts(results[3].value);
      else {
        setProducts([]);
        errors.push(`products: ${results[3].reason instanceof Error ? results[3].reason.message : String(results[3].reason)}`);
      }

      if (results[4].status === "fulfilled") setPresets(results[4].value);
      else {
        setPresets([]);
        errors.push(`presets: ${results[4].reason instanceof Error ? results[4].reason.message : String(results[4].reason)}`);
      }

      if (errors.length > 0) {
        setBootError(errors.join(" | "));
      }
    } catch (err) {
      setBootError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshCore();
  }, [refreshCore]);

  const handleJumpToEvidence = useCallback((target: EvidenceJumpTarget) => {
    setEvidenceJump(target);
    setSection("evidence");
  }, []);

  return (
    <div className="min-h-screen overflow-x-clip bg-[#080C14] text-[#F1F5F9]">
      {/* Top Forensic Command Header */}
      <header className="sticky top-0 z-30 border-b border-[#24324A] bg-[#080C14]/95 backdrop-blur no-print">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-sky-500/30 bg-[#0F1624] text-sky-400">
              <ShieldCheck className="h-5 w-5" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-sm font-semibold tracking-tight text-[#F1F5F9] sm:text-base">
                  CrashLab AI v3
                </h1>
                <span className="hidden rounded border border-[#24324A] bg-[#0F1624] px-1.5 py-0.5 mono text-[10px] text-[#94A3B8] sm:inline">
                  DECIMAL + EVIDENCE
                </span>
              </div>
              <p className="text-[11px] text-[#94A3B8]">
                Financial Contract Forensic Verification &amp; Audit Platform
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {health && (
              <div className="hidden items-center gap-2 sm:flex">
                <span className="inline-flex items-center gap-1.5 rounded-md border border-[#24324A] bg-[#0F1624] px-2.5 py-1 text-[11px] text-[#94A3B8] tabular-nums">
                  <Activity className="h-3 w-3 text-sky-400" />
                  {health.registry_document_count} contracts
                </span>
                <span
                  className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11px] font-medium ring-1 ring-inset ${
                    health.gemini_credentials_configured
                      ? "bg-emerald-950/50 text-emerald-300 ring-emerald-500/30"
                      : "bg-amber-950/50 text-amber-300 ring-amber-500/30"
                  }`}
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      health.gemini_credentials_configured ? "bg-emerald-400" : "bg-amber-400"
                    }`}
                  />
                  {health.gemini_credentials_configured
                    ? `Gemini Live (${health.gemini_model_primary})`
                    : "Deterministic Mode"}
                </span>
              </div>
            )}

            <button
              type="button"
              onClick={() => void refreshCore()}
              disabled={loading}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#24324A] bg-[#0F1624] px-2.5 py-1.5 text-xs font-medium text-[#CBD5E1] transition-colors hover:border-sky-500/50 hover:text-[#F1F5F9] disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              <span className="hidden sm:inline">Refresh</span>
            </button>
          </div>
        </div>

        {/* Tablet & Mobile Horizontal Navigation */}
        <nav
          aria-label="Primary sections mobile"
          className="flex gap-1.5 overflow-x-auto border-t border-[#1C2940] px-4 py-2 lg:hidden"
        >
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = section === item.id;
            return (
              <button
                key={item.id}
                type="button"
                aria-current={active ? "page" : undefined}
                onClick={() => setSection(item.id)}
                className={`inline-flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                  active
                    ? "bg-sky-500/20 text-sky-300 ring-1 ring-inset ring-sky-500/40"
                    : "bg-[#0F1624] text-[#94A3B8] hover:text-[#F1F5F9]"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {item.shortLabel}
              </button>
            );
          })}
        </nav>
      </header>

      {/* Main Shell: Desktop Left Rail + Workspace */}
      <div className="mx-auto flex max-w-[1440px] gap-6 px-4 py-5 sm:px-6">
        {/* Desktop Sidebar */}
        <aside
          aria-label="Primary navigation"
          className="hidden w-60 shrink-0 lg:block no-print"
        >
          <div className="sticky top-[76px] space-y-4">
            <nav className="space-y-1">
              {NAV_ITEMS.map((item) => {
                const Icon = item.icon;
                const active = section === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    aria-current={active ? "page" : undefined}
                    onClick={() => setSection(item.id)}
                    className={`flex w-full items-start gap-3 rounded-xl border px-3 py-2.5 text-left transition-colors ${
                      active
                        ? "border-sky-500/40 bg-[#0F1624] text-[#F1F5F9] shadow-sm"
                        : "border-transparent text-[#94A3B8] hover:border-[#24324A] hover:bg-[#0F1624]/60 hover:text-[#F1F5F9]"
                    }`}
                  >
                    <Icon
                      className={`mt-0.5 h-4 w-4 shrink-0 ${
                        active ? "text-sky-400" : "text-[#64748B]"
                      }`}
                    />
                    <div className="min-w-0">
                      <div className="text-xs font-semibold leading-tight">{item.label}</div>
                      <div className="mt-0.5 text-[11px] leading-snug text-[#64748B]">
                        {item.description}
                      </div>
                    </div>
                  </button>
                );
              })}
            </nav>

            {health && (
              <div className="rounded-xl border border-[#24324A] bg-[#0F1624] p-3.5 text-[11px] space-y-2">
                <div className="font-semibold uppercase tracking-wider text-[#64748B]">
                  Engine Telemetry
                </div>
                <div className="flex justify-between text-[#94A3B8]">
                  <span>API</span>
                  <span className="mono text-emerald-400">
                    {health.status} v{health.version}
                  </span>
                </div>
                <div className="flex justify-between text-[#94A3B8]">
                  <span>Interactions</span>
                  <span className="mono text-[#CBD5E1]">
                    {health.gemini_api_version} · store={String(health.gemini_store_interactions)}
                  </span>
                </div>
                <div className="flex justify-between text-[#94A3B8]">
                  <span>Allowlist</span>
                  <span className="mono tabular-nums text-[#CBD5E1]">
                    {health.allowed_issuer_domains.length} issuer domains
                  </span>
                </div>
              </div>
            )}
          </div>
        </aside>

        {/* Active Module Content */}
        <main className="min-w-0 flex-1 space-y-5">
          {bootError && (
            <ErrorAlert
              message={`Backend unreachable or returned an error: ${bootError}`}
              onDismiss={() => setBootError(null)}
            />
          )}

          {section === "verifier" && (
            <ChargeVerifierView
              products={products}
              presets={presets}
              onJumpToEvidence={handleJumpToEvidence}
            />
          )}

          {section === "simulator" && (
            <SimulatorView products={products} onJumpToEvidence={handleJumpToEvidence} />
          )}

          {section === "time-machine" && (
            <TimeMachineView products={products} onJumpToEvidence={handleJumpToEvidence} />
          )}

          {section === "evidence" && (
            <EvidenceExplorerView
              documents={documents}
              reports={reports}
              jumpTarget={evidenceJump}
              onClearJumpTarget={() => setEvidenceJump(null)}
              onRefresh={refreshCore}
            />
          )}

          {section === "regulatory" && <RegulatoryView />}

          {section === "evaluation" && (
            <EvaluationLabView documents={documents} onJumpToEvidence={handleJumpToEvidence} />
          )}
        </main>
      </div>
    </div>
  );
}
