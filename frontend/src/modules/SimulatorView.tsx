import { useEffect, useRef, useState } from "react";
import {
  Activity,
  ArrowUpRight,
  Calculator,
  CreditCard,
  Globe,
  Percent,
  Sliders,
  Wallet,
} from "lucide-react";
import { runRepaymentSimulation, runSimulator } from "../api";
import type {
  ChargeType,
  EvidenceJumpTarget,
  ProductCatalogEntry,
  RepaymentSimulationResponse,
  SimulatorRequest,
  SimulatorResponse,
} from "../types";
import {
  Badge,
  EmptyState,
  ErrorAlert,
  HypotheticalBanner,
  MetricTile,
  Panel,
} from "../components/ui";
import { formatHumanLabel, formatInr, formatPercent } from "../utils/format";

interface Props {
  products: ProductCatalogEntry[];
  onJumpToEvidence: (target: EvidenceJumpTarget) => void;
}

type SimMode =
  | "late_payment_fee"
  | "annual_fee_waiver"
  | "cashback_cap_exclusion"
  | "forex_dcc_fee"
  | "cash_advance_fee"
  | "repayment";

const SIM_MODES: Array<{ id: SimMode; label: string; icon: typeof Sliders }> = [
  { id: "late_payment_fee", label: "Late Fee Slabs", icon: Activity },
  { id: "annual_fee_waiver", label: "Spend Waiver", icon: CreditCard },
  { id: "cashback_cap_exclusion", label: "Cashback Caps", icon: Percent },
  { id: "forex_dcc_fee", label: "Forex & DCC", icon: Globe },
  { id: "cash_advance_fee", label: "Cash Advance", icon: Wallet },
  { id: "repayment", label: "Revolving Repayment", icon: Calculator },
];

const INPUT_CLASS =
  "mt-1 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--border-strong)]";

export function SimulatorView({ products, onJumpToEvidence }: Props) {
  const [mode, setMode] = useState<SimMode>("late_payment_fee");
  const [productId, setProductId] = useState<string>("");
  const [asOfDate, setAsOfDate] = useState<string>("2025-05-15");

  const [statementBalance, setStatementBalance] = useState<string>("12500");
  const [overdueDays, setOverdueDays] = useState<string>("10");
  const [annualSpend, setAnnualSpend] = useState<string>("180000");
  const [cashbackSpend, setCashbackSpend] = useState<string>("35000");
  const [spendCategory, setSpendCategory] = useState<string>("online");
  const [foreignTxAmount, setForeignTxAmount] = useState<string>("50000");
  const [isDcc, setIsDcc] = useState<boolean>(false);
  const [cashWithdrawal, setCashWithdrawal] = useState<string>("10000");

  const [openingBalance, setOpeningBalance] = useState<string>("40000");
  const [monthlyPayment, setMonthlyPayment] = useState<string>("6000");
  const [payMinimumOnly, setPayMinimumOnly] = useState<boolean>(false);
  const [cycles, setCycles] = useState<string>("12");

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [simResult, setSimResult] = useState<SimulatorResponse | null>(null);
  const [repaymentResult, setRepaymentResult] = useState<RepaymentSimulationResponse | null>(null);

  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!productId && products.length > 0) {
      const ranked = [...products].sort((a, b) => {
        const score = (p: ProductCatalogEntry) =>
          ((p.card_type ?? "credit") === "credit" ? 2000 : 0) +
          (p.has_verified_rules ? 1000 : 0) +
          (p.latest_effective_from ? 800 : 0) +
          (p.latest_effective_from && p.latest_effective_from >= "2024-01-01" ? 300 : 0) +
          (p.product_id.includes("master-mitc") ? 500 : 0) +
          p.verified_rule_count;
        return score(b) - score(a);
      });
      const preferred = ranked[0];
      setProductId(preferred.product_id);
      if (preferred.latest_effective_from) {
        setAsOfDate(
          preferred.latest_effective_from <= "2026-08-15"
            ? "2026-08-15"
            : preferred.latest_effective_from,
        );
      }
    }
  }, [products, productId]);

  function handleProductChange(nextId: string) {
    setProductId(nextId);
    const chosen = products.find((p) => p.product_id === nextId);
    if (chosen?.latest_effective_from) {
      setAsOfDate(chosen.latest_effective_from);
    }
  }

  useEffect(() => {
    if (!productId) return;

    const timer = window.setTimeout(() => {
      abortRef.current?.abort();
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      setBusy(true);
      setError(null);

      if (mode === "repayment") {
        runRepaymentSimulation(
          {
            product_id: productId,
            as_of_date: asOfDate || undefined,
            opening_balance_inr: openingBalance || "0",
            monthly_payment_inr: payMinimumOnly ? undefined : monthlyPayment || "0",
            pay_minimum_only: payMinimumOnly,
            cycles: Math.min(36, Math.max(1, Number(cycles) || 12)),
            days_per_cycle: 30,
            is_hypothetical_simulation: true,
          },
          ctrl.signal,
        )
          .then((res) => setRepaymentResult(res))
          .catch((err) => {
            if (err instanceof DOMException && err.name === "AbortError") return;
            setError(err instanceof Error ? err.message : String(err));
          })
          .finally(() => {
            if (!ctrl.signal.aborted) setBusy(false);
          });
      } else {
        const payload: SimulatorRequest = {
          product_id: productId,
          charge_type: mode as ChargeType,
          as_of_date: asOfDate || undefined,
          tax_included: true,
          is_hypothetical_simulation: true,
        };
        if (mode === "late_payment_fee") {
          payload.statement_balance_inr = statementBalance;
          payload.overdue_days = Number(overdueDays) || 0;
        } else if (mode === "annual_fee_waiver") {
          payload.annual_spend_inr = annualSpend;
        } else if (mode === "cashback_cap_exclusion") {
          payload.transaction_amount_inr = cashbackSpend;
          payload.transaction_category = spendCategory;
        } else if (mode === "forex_dcc_fee") {
          payload.transaction_amount_inr = foreignTxAmount;
          payload.is_dcc_transaction = isDcc;
        } else if (mode === "cash_advance_fee") {
          payload.transaction_amount_inr = cashWithdrawal;
        }

        runSimulator(payload, ctrl.signal)
          .then((res) => setSimResult(res))
          .catch((err) => {
            if (err instanceof DOMException && err.name === "AbortError") return;
            setError(err instanceof Error ? err.message : String(err));
          })
          .finally(() => {
            if (!ctrl.signal.aborted) setBusy(false);
          });
      }
    }, 150);

    return () => {
      window.clearTimeout(timer);
    };
  }, [
    mode,
    productId,
    asOfDate,
    statementBalance,
    overdueDays,
    annualSpend,
    cashbackSpend,
    spendCategory,
    foreignTxAmount,
    isDcc,
    cashWithdrawal,
    openingBalance,
    monthlyPayment,
    payMinimumOnly,
    cycles,
  ]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 no-print">
        <div
          className="surface-card inline-flex flex-wrap gap-1 rounded-lg border p-1"
          role="tablist"
          aria-label="Simulator modes"
        >
          {SIM_MODES.map((m) => {
            const Icon = m.icon;
            const active = mode === m.id;
            return (
              <button
                key={m.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setMode(m.id)}
                className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium transition-colors ${
                  active
                    ? "cta-primary"
                    : "text-[var(--ink-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--ink-primary)]"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                {m.label}
              </button>
            );
          })}
        </div>
      </div>

      <HypotheticalBanner label="Hypothetical Financial Simulation" />

      {error && <ErrorAlert message={error} onDismiss={() => setError(null)} />}

      <div className="grid items-start gap-4 lg:grid-cols-[2fr_3fr]">
        {/* Controls Column */}
        <Panel
          title="Simulation Controls"
          subtitle="Deterministic Decimal recalculation (zero AI calls)"
        >
          <div className="space-y-3.5">
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block text-xs">
                <span className="font-medium text-[var(--ink-secondary)]">
                  Contract / Product
                </span>
                <select
                  aria-label="Simulation Contract"
                  value={productId}
                  onChange={(e) => handleProductChange(e.target.value)}
                  className={INPUT_CLASS}
                >
                  {products.map((p) => (
                    <option key={p.product_id} value={p.product_id}>
                      {p.issuer} — {p.product_name}
                    </option>
                  ))}
                </select>
              </label>

              <label className="block text-xs">
                <span className="font-medium text-[var(--ink-secondary)]">
                  As-Of Contract Date
                </span>
                <input
                  type="date"
                  value={asOfDate}
                  onChange={(e) => setAsOfDate(e.target.value)}
                  className={`${INPUT_CLASS} mono tabular-nums`}
                />
              </label>
            </div>

            {mode === "late_payment_fee" && (
              <div className="space-y-3 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5">
                <div>
                  <div className="flex items-center justify-between text-xs">
                    <label
                      htmlFor="sim-outstanding"
                      className="font-medium text-[var(--ink-secondary)]"
                    >
                      Statement Outstanding Balance (INR)
                    </label>
                    <span className="mono font-semibold text-[var(--ink-primary)] tabular-nums">
                      {formatInr(statementBalance)}
                    </span>
                  </div>
                  <input
                    id="sim-outstanding"
                    type="range"
                    min={0}
                    max={100000}
                    step={250}
                    value={Number(statementBalance) || 0}
                    onChange={(e) => setStatementBalance(e.target.value)}
                    style={{ accentColor: "var(--cta-bg)" }}
                    className="mt-2 w-full"
                  />
                  <input
                    aria-label="Exact Outstanding Balance INR"
                    type="text"
                    inputMode="decimal"
                    value={statementBalance}
                    onChange={(e) => setStatementBalance(e.target.value)}
                    className={`${INPUT_CLASS} mono tabular-nums`}
                  />
                </div>
                <label className="block text-xs">
                  <span className="font-medium text-[var(--ink-secondary)]">
                    Days Past Due Date
                  </span>
                  <input
                    type="number"
                    min={0}
                    max={90}
                    value={overdueDays}
                    onChange={(e) => setOverdueDays(e.target.value)}
                    className={`${INPUT_CLASS} mono tabular-nums`}
                  />
                </label>
              </div>
            )}

            {mode === "annual_fee_waiver" && (
              <div className="space-y-3 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5">
                <div className="flex items-center justify-between text-xs">
                  <label htmlFor="sim-spend" className="font-medium text-[var(--ink-secondary)]">
                    Annual Qualifying Spend (INR)
                  </label>
                  <span className="mono font-semibold text-[var(--ink-primary)] tabular-nums">
                    {formatInr(annualSpend)}
                  </span>
                </div>
                <input
                  id="sim-spend"
                  type="range"
                  min={0}
                  max={500000}
                  step={5000}
                  value={Number(annualSpend) || 0}
                  onChange={(e) => setAnnualSpend(e.target.value)}
                  style={{ accentColor: "var(--cta-bg)" }}
                  className="w-full"
                />
                <input
                  aria-label="Exact Annual Qualifying Spend INR"
                  type="text"
                  inputMode="decimal"
                  value={annualSpend}
                  onChange={(e) => setAnnualSpend(e.target.value)}
                  className={`${INPUT_CLASS} mono tabular-nums`}
                />
              </div>
            )}

            {mode === "cashback_cap_exclusion" && (
              <div className="space-y-3 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5">
                <div className="flex items-center justify-between text-xs">
                  <label
                    htmlFor="sim-cb-spend"
                    className="font-medium text-[var(--ink-secondary)]"
                  >
                    Category Transaction Spend (INR)
                  </label>
                  <span className="mono font-semibold text-[var(--ink-primary)] tabular-nums">
                    {formatInr(cashbackSpend)}
                  </span>
                </div>
                <input
                  id="sim-cb-spend"
                  type="range"
                  min={0}
                  max={150000}
                  step={1000}
                  value={Number(cashbackSpend) || 0}
                  onChange={(e) => setCashbackSpend(e.target.value)}
                  style={{ accentColor: "var(--cta-bg)" }}
                  className="w-full"
                />
                <label className="block text-xs">
                  <span className="font-medium text-[var(--ink-secondary)]">
                    Merchant Spend Category
                  </span>
                  <select
                    value={spendCategory}
                    onChange={(e) => setSpendCategory(e.target.value)}
                    className={INPUT_CLASS}
                  >
                    <option value="online">Online Retail</option>
                    <option value="dining">Dining</option>
                    <option value="general">General Retail</option>
                    <option value="fuel">Fuel (often excluded)</option>
                    <option value="rent">Rent (often excluded)</option>
                    <option value="wallet">Wallet Load (often excluded)</option>
                    <option value="utilities">Utilities</option>
                  </select>
                </label>
              </div>
            )}

            {mode === "forex_dcc_fee" && (
              <div className="space-y-3 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5">
                <div className="flex items-center justify-between text-xs">
                  <label htmlFor="sim-fx" className="font-medium text-[var(--ink-secondary)]">
                    International Transaction (INR)
                  </label>
                  <span className="mono font-semibold text-[var(--ink-primary)] tabular-nums">
                    {formatInr(foreignTxAmount)}
                  </span>
                </div>
                <input
                  id="sim-fx"
                  type="range"
                  min={1000}
                  max={250000}
                  step={1000}
                  value={Number(foreignTxAmount) || 1000}
                  onChange={(e) => setForeignTxAmount(e.target.value)}
                  style={{ accentColor: "var(--cta-bg)" }}
                  className="w-full"
                />
                <label className="inline-flex items-center gap-2 text-xs text-[var(--ink-secondary)]">
                  <input
                    type="checkbox"
                    checked={isDcc}
                    onChange={(e) => setIsDcc(e.target.checked)}
                  />
                  Apply Dynamic Currency Conversion (DCC) markup
                </label>
              </div>
            )}

            {mode === "cash_advance_fee" && (
              <div className="space-y-3 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5">
                <div className="flex items-center justify-between text-xs">
                  <label htmlFor="sim-cash" className="font-medium text-[var(--ink-secondary)]">
                    ATM Cash Withdrawal (INR)
                  </label>
                  <span className="mono font-semibold text-[var(--ink-primary)] tabular-nums">
                    {formatInr(cashWithdrawal)}
                  </span>
                </div>
                <input
                  id="sim-cash"
                  type="range"
                  min={500}
                  max={100000}
                  step={500}
                  value={Number(cashWithdrawal) || 500}
                  onChange={(e) => setCashWithdrawal(e.target.value)}
                  style={{ accentColor: "var(--cta-bg)" }}
                  className="w-full"
                />
              </div>
            )}

            {mode === "repayment" && (
              <div className="space-y-3 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5">
                <label className="block text-xs">
                  <span className="font-medium text-[var(--ink-secondary)]">
                    Opening Balance (INR)
                  </span>
                  <input
                    type="text"
                    inputMode="decimal"
                    value={openingBalance}
                    onChange={(e) => setOpeningBalance(e.target.value)}
                    className={`${INPUT_CLASS} mono tabular-nums`}
                  />
                </label>
                <label className="inline-flex items-center gap-2 text-xs text-[var(--ink-secondary)]">
                  <input
                    type="checkbox"
                    checked={payMinimumOnly}
                    onChange={(e) => setPayMinimumOnly(e.target.checked)}
                  />
                  Simulate Minimum Amount Due (MAD) only
                </label>
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="block text-xs">
                    <span className="font-medium text-[var(--ink-secondary)]">
                      Monthly Payment (INR)
                    </span>
                    <input
                      type="text"
                      inputMode="decimal"
                      disabled={payMinimumOnly}
                      value={monthlyPayment}
                      onChange={(e) => setMonthlyPayment(e.target.value)}
                      className={`${INPUT_CLASS} mono tabular-nums disabled:opacity-40`}
                    />
                  </label>
                  <label className="block text-xs">
                    <span className="font-medium text-[var(--ink-secondary)]">Billing Cycles</span>
                    <input
                      type="number"
                      min={1}
                      max={36}
                      value={cycles}
                      onChange={(e) => setCycles(e.target.value)}
                      className={`${INPUT_CLASS} mono tabular-nums`}
                    />
                  </label>
                </div>
              </div>
            )}

            <div className="flex items-center justify-between text-[11px] text-[var(--ink-muted)]">
              <span>Python Decimal Engine</span>
              <span className="mono">{busy ? "Recalculating…" : "Synced"}</span>
            </div>
          </div>
        </Panel>

        {/* Results Column */}
        <div className="min-w-0 space-y-4">
          {mode === "repayment" ? (
            repaymentResult ? (
              <Panel
                title="Revolving Repayment Simulation"
                subtitle={
                  repaymentResult.annual_apr_percent
                    ? `APR ${formatPercent(repaymentResult.annual_apr_percent)} · ${formatHumanLabel(repaymentResult.interest_methodology)}`
                    : "Deterministic cycle-by-cycle amortization"
                }
                actions={
                  <Badge tone={repaymentResult.status === "computed" ? "emerald" : "amber"}>
                    {formatHumanLabel(repaymentResult.status)}
                  </Badge>
                }
              >
                {repaymentResult.status !== "computed" ? (
                  <EmptyState
                    title="Repayment Simulation Abstained"
                    description={
                      repaymentResult.abstention_reason ??
                      "Verified finance rate or billing methodology is not available for this contract version."
                    }
                  />
                ) : (
                  <div className="space-y-4">
                    <div className="grid gap-3 sm:grid-cols-4">
                      <MetricTile
                        label="Payoff"
                        value={
                          repaymentResult.paid_off
                            ? `${repaymentResult.cycles_simulated} cycles`
                            : `>${repaymentResult.cycles_simulated} cycles`
                        }
                        accent={repaymentResult.paid_off ? "emerald" : "amber"}
                      />
                      <MetricTile
                        label="Total Interest"
                        value={formatInr(repaymentResult.total_interest_inr)}
                        accent="rose"
                      />
                      <MetricTile
                        label="Total GST"
                        value={formatInr(repaymentResult.total_gst_inr)}
                        accent="amber"
                      />
                      <MetricTile
                        label="Ending Balance"
                        value={formatInr(repaymentResult.ending_outstanding_inr)}
                        subtext={`Paid: ${formatInr(repaymentResult.total_paid_inr)}`}
                      />
                    </div>

                    {repaymentResult.schedule.length > 0 && (
                      <div className="max-h-72 overflow-auto rounded-md border border-[var(--border-hairline)]">
                        <table className="w-full text-left text-xs">
                          <thead className="sticky top-0 bg-[var(--bg-elevated)]">
                            <tr className="border-b border-[var(--border-hairline)] text-[10px] uppercase tracking-wider text-[var(--ink-muted)]">
                              <th className="px-3 py-2">Cycle</th>
                              <th className="px-3 py-2 text-right">Opening</th>
                              <th className="px-3 py-2 text-right">Interest</th>
                              <th className="px-3 py-2 text-right">GST</th>
                              <th className="px-3 py-2 text-right">Payment</th>
                              <th className="px-3 py-2 text-right">Closing</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[var(--border-subtle)] mono tabular-nums">
                            {repaymentResult.schedule.map((row) => (
                              <tr
                                key={row.cycle_number}
                                className="hover:bg-[var(--bg-elevated)]"
                              >
                                <td className="px-3 py-1.5 text-[var(--ink-muted)]">
                                  C{row.cycle_number}
                                </td>
                                <td className="px-3 py-1.5 text-right text-[var(--ink-secondary)]">
                                  {formatInr(row.opening_principal_inr)}
                                </td>
                                <td
                                  style={{ color: "var(--sem-rose-ink)" }}
                                  className="px-3 py-1.5 text-right"
                                >
                                  {formatInr(row.interest_charge_inr)}
                                </td>
                                <td
                                  style={{ color: "var(--sem-amber-ink)" }}
                                  className="px-3 py-1.5 text-right"
                                >
                                  {formatInr(row.gst_on_charges_inr)}
                                </td>
                                <td
                                  style={{ color: "var(--sem-emerald-ink)" }}
                                  className="px-3 py-1.5 text-right"
                                >
                                  {formatInr(row.payment_applied_inr)}
                                </td>
                                <td className="px-3 py-1.5 text-right font-semibold text-[var(--ink-primary)]">
                                  {formatInr(row.total_closing_outstanding_inr)}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                    <p className="text-[11px] text-[var(--ink-muted)]">
                      {repaymentResult.disclaimer}
                    </p>
                  </div>
                )}
              </Panel>
            ) : (
              <Panel title="Revolving Repayment Output">
                <div className="py-10 text-center text-xs text-[var(--ink-secondary)]">
                  Select a product to compute deterministic repayment projection.
                </div>
              </Panel>
            )
          ) : simResult ? (
            <Panel
              title={`Simulated Result — ${formatHumanLabel(simResult.charge_type)}`}
              subtitle={
                simResult.rule_summary ??
                `Cost horizon: ${formatHumanLabel(simResult.cost_horizon)}`
              }
              actions={
                <Badge tone={simResult.status === "computed" ? "emerald" : "amber"}>
                  {formatHumanLabel(simResult.status)}
                </Badge>
              }
            >
              {simResult.status !== "computed" ? (
                <EmptyState
                  title="Simulation Abstained"
                  description={
                    simResult.abstention_reason ??
                    "This contract version does not contain a verified rule for the selected charge type or date."
                  }
                />
              ) : (
                <div className="space-y-4">
                  <div className="grid gap-3 sm:grid-cols-3">
                    {simResult.financial_direction === "benefit" ||
                    mode === "cashback_cap_exclusion" ? (
                      <>
                        <MetricTile
                          label="Expected Cashback / Benefit"
                          value={formatInr(simResult.total_amount_inr ?? simResult.base_amount_inr)}
                          accent="emerald"
                        />
                        <MetricTile
                          label="Benefit Eligibility"
                          value={simResult.waived ? "Excluded / Capped" : "Eligible"}
                          accent={simResult.waived ? "amber" : "emerald"}
                        />
                        <MetricTile
                          label="Applied Benefit Rate"
                          value={formatPercent(simResult.rate_percent)}
                        />
                      </>
                    ) : (
                      <>
                        <MetricTile
                          label="Base Contractual Fee"
                          value={formatInr(simResult.base_amount_inr)}
                          subtext={
                            simResult.waived === true
                              ? "Waived under spend threshold"
                              : mode === "annual_fee_waiver" && simResult.waived === false
                                ? "Spend threshold not met"
                                : undefined
                          }
                        />
                        <MetricTile
                          label="Applicable GST"
                          value={formatInr(simResult.gst_amount_inr)}
                          accent="amber"
                        />
                        <MetricTile
                          label="Total Charge (Incl. GST)"
                          value={formatInr(simResult.total_amount_inr)}
                          accent={simResult.waived ? "emerald" : "default"}
                        />
                      </>
                    )}
                  </div>

                  {/* Separated Cost Horizons */}
                  <div>
                    <div className="mb-2 text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                      Separated Cost Horizons
                    </div>
                    <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
                      {(
                        [
                          { key: "one_time", label: "One-Time" },
                          { key: "monthly_recurring", label: "Monthly" },
                          { key: "annual", label: "Annual" },
                          { key: "first_year", label: "First Year" },
                          { key: "subsequent_year", label: "Subsequent Yr" },
                        ] as const
                      ).map((h) => {
                        const isCurrent = simResult.cost_horizon === h.key;
                        const explicit = simResult.cost_breakdown_by_horizon[h.key];
                        const displayVal =
                          explicit !== undefined
                            ? formatInr(explicit)
                            : isCurrent
                              ? formatInr(simResult.total_amount_inr)
                              : "—";
                        return (
                          <div
                            key={h.key}
                            className={`rounded-md border px-2.5 py-2 text-xs ${
                              isCurrent
                                ? "border-[var(--border-strong)] bg-[var(--bg-elevated)]"
                                : "border-[var(--border-hairline)] bg-[var(--bg-inset)]"
                            }`}
                          >
                            <div className="text-[10px] uppercase tracking-wider text-[var(--ink-muted)]">
                              {h.label}
                            </div>
                            <div className="mt-0.5 mono font-semibold text-[var(--ink-primary)] tabular-nums">
                              {displayVal}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  {/* Trace */}
                  {simResult.calculation_steps.length > 0 && (
                    <div className="space-y-1.5 border-t border-[var(--border-hairline)] pt-3">
                      <div className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                        Deterministic Decimal Trace
                      </div>
                      {simResult.calculation_steps.map((st, idx) => (
                        <div
                          key={idx}
                          className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] px-3 py-2 text-xs"
                        >
                          <div>
                            <span className="font-medium text-[var(--ink-primary)]">{st.step}</span>
                            <span className="ml-2 mono text-[11px] text-[var(--ink-muted)]">
                              {st.formula}
                            </span>
                          </div>
                          <span className="mono font-semibold text-[var(--ink-primary)] tabular-nums">
                            {st.value}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}

                  {/* Evidence links */}
                  {simResult.evidence_references.length > 0 && (
                    <div className="flex flex-wrap gap-2 border-t border-[var(--border-hairline)] pt-3 no-print">
                      {simResult.evidence_references.map((ev, i) => (
                        <button
                          key={`${ev.evidence_id}-${i}`}
                          type="button"
                          onClick={() =>
                            onJumpToEvidence({
                              documentId: ev.document_id,
                              pageNumber: ev.page_number,
                              quote: ev.source_quote,
                            })
                          }
                          className="inline-flex items-center gap-1 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1 text-[11px] text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
                        >
                          Page {ev.page_number}
                          {ev.rule_id ? ` · ${ev.rule_id}` : ""}
                          <ArrowUpRight className="h-3 w-3" />
                        </button>
                      ))}
                    </div>
                  )}

                  <p className="text-[11px] text-[var(--ink-muted)]">{simResult.disclaimer}</p>
                </div>
              )}
            </Panel>
          ) : (
            <Panel title="Simulation Output">
              <div className="py-10 text-center text-xs text-[var(--ink-secondary)]">
                Select a registered contract to simulate fee rules.
              </div>
            </Panel>
          )}
        </div>
      </div>
    </div>
  );
}
