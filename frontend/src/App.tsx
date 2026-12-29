import { useCallback, useEffect, useRef, useState } from "react";
import {
  BarChart3,
  FileSearch,
  History,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  Scale,
  ShieldCheck,
  Sliders,
  Sun,
  X,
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

export type ThemeMode = "dark" | "light";

const THEME_STORAGE_KEY = "crashlab_theme";
const SIDEBAR_STORAGE_KEY = "crashlab_sidebar_open";

const NAV_ITEMS: Array<{
  id: NavSection;
  label: string;
  icon: typeof ShieldCheck;
}> = [
  { id: "verifier", label: "Charge Verifier", icon: ShieldCheck },
  { id: "simulator", label: "Crash Simulator", icon: Sliders },
  { id: "time-machine", label: "Contract Time Machine", icon: History },
  { id: "evidence", label: "Evidence Explorer", icon: FileSearch },
  { id: "regulatory", label: "Regulatory Assessment", icon: Scale },
  { id: "evaluation", label: "AI Evaluation Lab", icon: BarChart3 },
];

function readInitialTheme(): ThemeMode {
  try {
    const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    // Ignore storage restriction
  }
  return "dark";
}

function readInitialSidebarOpen(): boolean {
  try {
    const saved = window.localStorage.getItem(SIDEBAR_STORAGE_KEY);
    if (saved === "false") return false;
    if (saved === "true") return true;
  } catch {
    // Ignore storage restriction
  }
  return true;
}

function checkIsDesktop(): boolean {
  if (typeof window === "undefined") return true;
  return window.innerWidth >= 1024;
}

export default function App() {
  const [section, setSection] = useState<NavSection>("verifier");
  const [theme, setTheme] = useState<ThemeMode>(readInitialTheme);
  const [sidebarOpen, setSidebarOpen] = useState<boolean>(readInitialSidebarOpen);
  const [isDesktop, setIsDesktop] = useState<boolean>(checkIsDesktop);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [diagOpen, setDiagOpen] = useState(false);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [documents, setDocuments] = useState<DocumentRecord[]>([]);
  const [reports, setReports] = useState<CompilationReport[]>([]);
  const [products, setProducts] = useState<ProductCatalogEntry[]>([]);
  const [presets, setPresets] = useState<ChargeVerifierPreset[]>([]);
  const [loading, setLoading] = useState(true);
  const [bootError, setBootError] = useState<string | null>(null);
  const [evidenceJump, setEvidenceJump] = useState<EvidenceJumpTarget | null>(null);
  const diagRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.style.colorScheme = theme;
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // Ignore storage restriction
    }
  }, [theme]);

  useEffect(() => {
    try {
      window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(sidebarOpen));
    } catch {
      // Ignore storage restriction
    }
  }, [sidebarOpen]);

  useEffect(() => {
    function handleResize() {
      setIsDesktop(checkIsDesktop());
    }
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, []);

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
      else {
        errors.push(
          `health: ${results[0].reason instanceof Error ? results[0].reason.message : String(results[0].reason)}`,
        );
      }

      if (results[1].status === "fulfilled") setDocuments(results[1].value);
      else {
        setDocuments([]);
        errors.push(
          `documents: ${results[1].reason instanceof Error ? results[1].reason.message : String(results[1].reason)}`,
        );
      }

      if (results[2].status === "fulfilled") setReports(results[2].value);
      else {
        setReports([]);
        errors.push(
          `reports: ${results[2].reason instanceof Error ? results[2].reason.message : String(results[2].reason)}`,
        );
      }

      if (results[3].status === "fulfilled") setProducts(results[3].value);
      else {
        setProducts([]);
        errors.push(
          `products: ${results[3].reason instanceof Error ? results[3].reason.message : String(results[3].reason)}`,
        );
      }

      if (results[4].status === "fulfilled") setPresets(results[4].value);
      else {
        setPresets([]);
        errors.push(
          `presets: ${results[4].reason instanceof Error ? results[4].reason.message : String(results[4].reason)}`,
        );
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

  useEffect(() => {
    if (!diagOpen) return;
    function handleOutside(e: MouseEvent) {
      if (diagRef.current && !diagRef.current.contains(e.target as Node)) {
        setDiagOpen(false);
      }
    }
    document.addEventListener("mousedown", handleOutside);
    return () => document.removeEventListener("mousedown", handleOutside);
  }, [diagOpen]);

  const handleJumpToEvidence = useCallback((target: EvidenceJumpTarget) => {
    setEvidenceJump(target);
    setSection("evidence");
    setMobileMenuOpen(false);
  }, []);

  function handleToggleSidebar() {
    if (isDesktop) {
      setSidebarOpen((v) => !v);
    } else {
      setMobileMenuOpen((v) => !v);
    }
  }

  function handleToggleTheme() {
    setTheme((prev) => (prev === "dark" ? "light" : "dark"));
  }

  const activeNav = NAV_ITEMS.find((item) => item.id === section) ?? NAV_ITEMS[0];
  const pdfCount = health?.registry_document_count ?? documents.length;
  const navExpanded = isDesktop ? sidebarOpen : mobileMenuOpen;

  function renderSidebarNav(onSelect?: () => void, interactive = true) {
    return (
      <nav aria-label="Primary navigation" className="flex-1 space-y-0.5 px-2.5 py-3">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = section === item.id;
          return (
            <button
              key={item.id}
              type="button"
              tabIndex={interactive ? 0 : -1}
              aria-current={active ? "page" : undefined}
              onClick={() => {
                setSection(item.id);
                onSelect?.();
              }}
              className={`flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-[13px] font-medium transition-colors ${
                active
                  ? "bg-[var(--bg-elevated)] text-[var(--ink-primary)]"
                  : "text-[var(--ink-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--ink-primary)]"
              }`}
            >
              <Icon
                className={`h-4 w-4 shrink-0 ${
                  active ? "text-[var(--ink-primary)]" : "text-[var(--ink-muted)]"
                }`}
              />
              <span className="truncate">{item.label}</span>
            </button>
          );
        })}
      </nav>
    );
  }

  function renderStatusFooter(interactive = true) {
    return (
      <div
        ref={diagRef}
        className="relative border-t border-[var(--border-hairline)] px-3 py-2.5"
      >
        {diagOpen && health && (
          <div
            role="dialog"
            aria-label="System diagnostics"
            style={{ boxShadow: "var(--shadow-elevated)" }}
            className="animate-popover-in absolute bottom-full left-2.5 right-2.5 z-50 mb-2 space-y-1.5 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-3 text-[11px]"
          >
            <div className="flex items-center justify-between border-b border-[var(--border-hairline)] pb-1.5 font-medium text-[var(--ink-primary)]">
              <span>Diagnostics</span>
              <span style={{ color: "var(--sem-emerald-ink)" }} className="mono">
                {health.status}
              </span>
            </div>
            <div className="flex justify-between text-[var(--ink-secondary)]">
              <span>Environment</span>
              <span className="mono text-[var(--ink-primary)]">{health.environment}</span>
            </div>
            <div className="flex justify-between text-[var(--ink-secondary)]">
              <span>Interactions</span>
              <span className="mono text-[var(--ink-primary)]">
                {health.gemini_api_version} · store={String(health.gemini_store_interactions)}
              </span>
            </div>
            <div className="flex justify-between text-[var(--ink-secondary)]">
              <span>Primary Model</span>
              <span className="mono text-[var(--ink-primary)]">{health.gemini_model_primary}</span>
            </div>
            <div className="flex justify-between text-[var(--ink-secondary)]">
              <span>Allowlist</span>
              <span className="mono tabular-nums text-[var(--ink-primary)]">
                {health.allowed_issuer_domains.length} domains
              </span>
            </div>
          </div>
        )}
        <button
          type="button"
          tabIndex={interactive ? 0 : -1}
          onClick={() => setDiagOpen((v) => !v)}
          aria-expanded={diagOpen}
          className="flex w-full items-center gap-2 rounded px-1 py-0.5 text-left text-[11px] text-[var(--ink-secondary)] transition-colors hover:text-[var(--ink-primary)]"
        >
          <span
            style={{
              backgroundColor: health ? "var(--sem-emerald-solid)" : "var(--sem-amber-solid)",
            }}
            className="h-1.5 w-1.5 shrink-0 rounded-full"
          />
          <span className="truncate mono tabular-nums">
            {pdfCount} official PDFs · API v{health?.version ?? "0.1.0"}
          </span>
        </button>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen overflow-x-clip bg-[var(--bg-canvas)] text-[var(--ink-primary)]">
      {/* Collapsible Desktop Fixed Sidebar (220px <-> 0px) */}
      <aside
        data-testid="desktop-sidebar"
        data-sidebar-open={sidebarOpen ? "true" : "false"}
        aria-hidden={!sidebarOpen}
        className={`hidden shrink-0 flex-col bg-[var(--bg-surface)] transition-[width,opacity] duration-250 ease-out lg:sticky lg:top-0 lg:flex lg:h-screen no-print ${
          sidebarOpen
            ? "w-[220px] border-r border-[var(--border-hairline)] opacity-100"
            : "pointer-events-none w-0 overflow-hidden border-r-0 opacity-0"
        }`}
      >
        <div className="flex h-12 w-[220px] items-center justify-between border-b border-[var(--border-hairline)] px-3.5">
          <div className="flex items-center gap-2">
            <div className="cta-primary flex h-6 w-6 items-center justify-center rounded-md">
              <ShieldCheck className="h-3.5 w-3.5" />
            </div>
            <span className="text-sm font-semibold tracking-tight text-[var(--ink-primary)]">
              CrashLab
            </span>
            <span className="rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-1 py-0.5 mono text-[10px] text-[var(--ink-muted)]">
              v3
            </span>
          </div>
          <button
            type="button"
            tabIndex={sidebarOpen ? 0 : -1}
            aria-label="Collapse navigation sidebar"
            title="Collapse sidebar"
            onClick={() => setSidebarOpen(false)}
            className="inline-flex h-6 w-6 items-center justify-center rounded text-[var(--ink-muted)] transition-colors hover:bg-[var(--bg-elevated)] hover:text-[var(--ink-primary)]"
          >
            <PanelLeftClose className="h-3.5 w-3.5" />
          </button>
        </div>

        <div className="flex w-[220px] flex-1 flex-col overflow-hidden">
          {renderSidebarNav(undefined, sidebarOpen)}
          {renderStatusFooter(sidebarOpen)}
        </div>
      </aside>

      {/* Mobile Slide-Over Drawer */}
      <div
        aria-hidden={!mobileMenuOpen}
        className={`fixed inset-0 z-50 flex transition-opacity duration-250 lg:hidden no-print ${
          mobileMenuOpen ? "pointer-events-auto opacity-100" : "pointer-events-none opacity-0"
        }`}
      >
        <div
          className="fixed inset-0 bg-black/60 backdrop-blur-[1px]"
          onClick={() => setMobileMenuOpen(false)}
          aria-hidden="true"
        />
        <aside
          data-testid="mobile-sidebar"
          className={`relative z-10 flex h-full w-[240px] flex-col border-r border-[var(--border-hairline)] bg-[var(--bg-surface)] transition-transform duration-250 ease-out ${
            mobileMenuOpen ? "translate-x-0" : "-translate-x-full"
          }`}
        >
          <div className="flex h-12 items-center justify-between border-b border-[var(--border-hairline)] px-4">
            <div className="flex items-center gap-2">
              <div className="cta-primary flex h-6 w-6 items-center justify-center rounded-md">
                <ShieldCheck className="h-3.5 w-3.5" />
              </div>
              <span className="text-sm font-semibold tracking-tight text-[var(--ink-primary)]">
                CrashLab
              </span>
            </div>
            <button
              type="button"
              tabIndex={mobileMenuOpen ? 0 : -1}
              aria-label="Close navigation menu"
              onClick={() => setMobileMenuOpen(false)}
              className="rounded-md p-1 text-[var(--ink-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--ink-primary)]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          {renderSidebarNav(() => setMobileMenuOpen(false), mobileMenuOpen)}
          {renderStatusFooter(mobileMenuOpen)}
        </aside>
      </div>

      {/* Right Main Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Compact 48px Top Header */}
        <header
          style={{ backgroundColor: "var(--bg-header)" }}
          className="sticky top-0 z-30 flex h-12 shrink-0 items-center justify-between gap-3 border-b border-[var(--border-hairline)] px-4 backdrop-blur sm:px-6 no-print"
        >
          <div className="flex min-w-0 items-center gap-2.5">
            <button
              type="button"
              aria-label="Toggle navigation sidebar"
              aria-expanded={navExpanded}
              title={navExpanded ? "Close sidebar" : "Open sidebar"}
              onClick={handleToggleSidebar}
              className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
            >
              {navExpanded ? (
                <PanelLeftClose className="h-3.5 w-3.5" />
              ) : (
                <PanelLeftOpen className="h-3.5 w-3.5" />
              )}
            </button>
            {!sidebarOpen && (
              <span className="hidden items-center gap-1.5 text-xs font-semibold text-[var(--ink-secondary)] lg:inline-flex">
                <ShieldCheck className="h-3.5 w-3.5 text-[var(--ink-primary)]" />
                CrashLab
                <span className="text-[var(--ink-muted)]">/</span>
              </span>
            )}
            <h1 className="truncate text-sm font-semibold tracking-tight text-[var(--ink-primary)]">
              {activeNav.label}
            </h1>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            {health && (
              <span className="hidden items-center gap-1.5 text-[11px] text-[var(--ink-secondary)] md:inline-flex">
                <span
                  style={{
                    backgroundColor: health.gemini_credentials_configured
                      ? "var(--sem-emerald-solid)"
                      : "var(--sem-amber-solid)",
                  }}
                  className="h-1.5 w-1.5 rounded-full"
                />
                <span className="mono">
                  {health.gemini_credentials_configured
                    ? health.gemini_model_primary
                    : "Deterministic"}
                </span>
              </span>
            )}

            {/* Crisp Light / Dark Theme Toggle */}
            <button
              type="button"
              onClick={handleToggleTheme}
              aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
              title={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
              className="inline-flex h-7 items-center gap-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2 text-[11px] font-medium text-[var(--ink-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
            >
              {theme === "dark" ? (
                <>
                  <Sun className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">Light</span>
                </>
              ) : (
                <>
                  <Moon className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">Dark</span>
                </>
              )}
            </button>

            <button
              type="button"
              aria-label="Refresh"
              title="Refresh registry and status"
              onClick={() => void refreshCore()}
              disabled={loading}
              className="inline-flex h-7 w-7 items-center justify-center rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            </button>
          </div>
        </header>

        {/* Genuine In-Flight Top Shimmer Bar */}
        {loading && <div className="top-loading-bar shrink-0 no-print" aria-hidden="true" />}

        {/* Active Module Workspace */}
        <main className="mx-auto w-full max-w-[1360px] flex-1 space-y-4 px-4 py-4 sm:px-6">
          {bootError && (
            <ErrorAlert
              message={`Backend error: ${bootError}`}
              onDismiss={() => setBootError(null)}
            />
          )}

          <div key={section} className="animate-view-enter">
            {section === "verifier" && (
              <ChargeVerifierView
                products={products}
                presets={presets}
                reports={reports}
                onJumpToEvidence={handleJumpToEvidence}
                onRefreshCatalog={refreshCore}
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
          </div>
        </main>
      </div>
    </div>
  );
}
