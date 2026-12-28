import { type FormEvent, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  BookOpen,
  Calculator,
  CheckSquare,
  ExternalLink,
  FlaskConical,
  Scale,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { getPageCropUrl, verifyCharge } from "../api";
import type {
  ChargeType,
  ChargeVerificationRequest,
  ChargeVerificationResponse,
  ChargeVerifierPreset,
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
  PrivacyNotice,
  RegulatoryStatusBadge,
} from "../components/ui";
import { ExportPanel } from "../components/ExportPanel";
import {
  ConflictingClausesAlert,
  CroppedEvidenceImage,
  ExecutionTransparencyInspector,
} from "../components/ForensicEvidence";
import {
  containsLikelyCardNumber,
  formatHumanLabel,
  formatInr,
  shortHash,
} from "../utils/format";

interface Props {
  products: ProductCatalogEntry[];
  presets: ChargeVerifierPreset[];
  onJumpToEvidence: (target: EvidenceJumpTarget) => void;
}

const CHARGE_TYPES: Array<{ value: ChargeType; label: string; hint: string }> = [
  {
    value: "late_payment_fee",
    label: "Late Payment Fee",
    hint: "Slab boundary, due date, payment credit date, MAD & RBI 3-day grace check",
  },
  {
    value: "joining_fee",
    label: "Joining Fee",
    hint: "First-year fee & spend-based reversal window",
  },
  {
    value: "renewal_fee",
    label: "Renewal / Annual Fee",
    hint: "Subsequent-year annual charge & spend waiver eligibility",
  },
  {
    value: "annual_fee_waiver",
    label: "Annual Fee Waiver",
    hint: "Qualifying annual spend vs threshold & excluded categories",
  },
  {
    value: "forex_dcc_fee",
    label: "Forex / DCC Markup Fee",
    hint: "Foreign currency markup & Dynamic Currency Conversion",
  },
  {
    value: "cash_advance_fee",
    label: "Cash Advance Fee",
    hint: "ATM cash withdrawal percentage & min/max fee floor",
  },
  {
    value: "cashback_cap_exclusion",
    label: "Cashback Cap / Exclusion",
    hint: "Merchant category eligibility, rate & periodic cap verification",
  },
  {
    value: "interest_revolving_charge",
    label: "Interest / Revolving Charge",
    hint: "Finance charge verification where methodology & inputs suffice",
  },
];

interface FormState {
  product_id: string;
  charge_type: ChargeType;
  reported_amount_inr: string;
  tax_included: boolean;
  fee_assessment_date: string;
  outstanding_balance_inr: string;
  statement_date: string;
  payment_due_date: string;
  payment_amount_inr: string;
  payment_credit_date: string;
  minimum_amount_due_inr: string;
  missed_payment_cycles: string;
  card_membership_year: string;
  annual_spend_inr: string;
  excluded_spend_inr: string;
  spend_within_window_inr: string;
  days_since_issuance: string;
  transaction_amount_inr: string;
  transaction_category: string;
  is_dcc_transaction: boolean;
  prior_period_cashback_inr: string;
  revolving_days: string;
  previous_cycle_paid_in_full: string;
  interest_charged_on_unpaid_taxes_or_penalties: boolean;
  include_carbon_synthesis: boolean;
  is_hypothetical_simulation: boolean;
}

const DEFAULT_FORM: FormState = {
  product_id: "",
  charge_type: "late_payment_fee",
  reported_amount_inr: "",
  tax_included: true,
  fee_assessment_date: "2025-05-15",
  outstanding_balance_inr: "",
  statement_date: "",
  payment_due_date: "",
  payment_amount_inr: "",
  payment_credit_date: "",
  minimum_amount_due_inr: "",
  missed_payment_cycles: "1",
  card_membership_year: "1",
  annual_spend_inr: "",
  excluded_spend_inr: "",
  spend_within_window_inr: "",
  days_since_issuance: "",
  transaction_amount_inr: "",
  transaction_category: "",
  is_dcc_transaction: false,
  prior_period_cashback_inr: "",
  revolving_days: "",
  previous_cycle_paid_in_full: "no",
  interest_charged_on_unpaid_taxes_or_penalties: false,
  include_carbon_synthesis: false,
  is_hypothetical_simulation: false,
};

export function ChargeVerifierView({ products, presets, onJumpToEvidence }: Props) {
  const [form, setForm] = useState<FormState>(DEFAULT_FORM);
  const [activePresetLabel, setActivePresetLabel] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ChargeVerificationResponse | null>(null);

  useEffect(() => {
    if (!form.product_id && products.length > 0) {
      const preferred = products.find((p) => p.has_verified_rules) ?? products[0];
      setForm((prev) => ({
        ...prev,
        product_id: preferred.product_id,
        fee_assessment_date: preferred.latest_effective_from ?? prev.fee_assessment_date,
      }));
    }
  }, [products, form.product_id]);

  const piiWarning = useMemo(() => {
    const textValues = [
      form.reported_amount_inr,
      form.outstanding_balance_inr,
      form.transaction_category,
      form.annual_spend_inr,
      form.transaction_amount_inr,
    ].join(" ");
    return containsLikelyCardNumber(textValues);
  }, [form]);

  function updateField<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
    setActivePresetLabel(null);
  }

  function applyPreset(preset: ChargeVerifierPreset, autoRun = true) {
    const req = preset.request;
    const nextForm: FormState = {
      ...DEFAULT_FORM,
      product_id: req.product_id || products[0]?.product_id || "",
      charge_type: req.charge_type,
      reported_amount_inr: req.reported_amount_inr ?? "",
      tax_included: req.tax_included ?? true,
      fee_assessment_date: req.fee_assessment_date ?? "",
      outstanding_balance_inr: req.outstanding_balance_inr ?? "",
      statement_date: req.statement_date ?? "",
      payment_due_date: req.payment_due_date ?? "",
      payment_amount_inr: req.payment_amount_inr ?? "",
      payment_credit_date: req.payment_credit_date ?? "",
      minimum_amount_due_inr: req.minimum_amount_due_inr ?? "",
      missed_payment_cycles:
        req.missed_payment_cycles != null ? String(req.missed_payment_cycles) : "1",
      card_membership_year:
        req.card_membership_year != null ? String(req.card_membership_year) : "1",
      annual_spend_inr: req.annual_spend_inr ?? "",
      excluded_spend_inr: req.excluded_spend_inr ?? "",
      spend_within_window_inr: req.spend_within_window_inr ?? "",
      days_since_issuance:
        req.days_since_issuance != null ? String(req.days_since_issuance) : "",
      transaction_amount_inr: req.transaction_amount_inr ?? "",
      transaction_category: req.transaction_category ?? "",
      is_dcc_transaction: Boolean(req.is_dcc_transaction),
      prior_period_cashback_inr: req.prior_period_cashback_inr ?? "",
      revolving_days: req.revolving_days != null ? String(req.revolving_days) : "",
      previous_cycle_paid_in_full:
        req.previous_cycle_paid_in_full === true
          ? "yes"
          : req.previous_cycle_paid_in_full === false
            ? "no"
            : "unknown",
      interest_charged_on_unpaid_taxes_or_penalties: Boolean(
        req.interest_charged_on_unpaid_taxes_or_penalties,
      ),
      include_carbon_synthesis: Boolean(req.include_carbon_synthesis),
      is_hypothetical_simulation: Boolean(
        preset.is_hypothetical_demo || req.is_hypothetical_simulation,
      ),
    };
    setForm(nextForm);
    setActivePresetLabel(preset.label);
    if (autoRun) {
      void executeVerification(nextForm);
    }
  }

  function buildPayload(state: FormState): ChargeVerificationRequest {
    const payload: ChargeVerificationRequest = {
      product_id: state.product_id,
      charge_type: state.charge_type,
      tax_included: state.tax_included,
      include_carbon_synthesis: state.include_carbon_synthesis,
      include_regulatory_assessment: true,
      is_hypothetical_simulation: state.is_hypothetical_simulation,
    };

    if (state.reported_amount_inr.trim()) {
      payload.reported_amount_inr = state.reported_amount_inr.trim();
    }
    if (state.fee_assessment_date.trim()) {
      payload.fee_assessment_date = state.fee_assessment_date.trim();
    }

    switch (state.charge_type) {
      case "late_payment_fee":
        if (state.outstanding_balance_inr.trim()) {
          payload.outstanding_balance_inr = state.outstanding_balance_inr.trim();
        }
        if (state.statement_date.trim()) payload.statement_date = state.statement_date.trim();
        if (state.payment_due_date.trim()) payload.payment_due_date = state.payment_due_date.trim();
        if (state.payment_amount_inr.trim()) {
          payload.payment_amount_inr = state.payment_amount_inr.trim();
        }
        if (state.payment_credit_date.trim()) {
          payload.payment_credit_date = state.payment_credit_date.trim();
        }
        if (state.minimum_amount_due_inr.trim()) {
          payload.minimum_amount_due_inr = state.minimum_amount_due_inr.trim();
        }
        if (state.missed_payment_cycles.trim()) {
          payload.missed_payment_cycles = Number(state.missed_payment_cycles);
        }
        break;
      case "joining_fee":
        payload.card_membership_year = 1;
        if (state.spend_within_window_inr.trim()) {
          payload.spend_within_window_inr = state.spend_within_window_inr.trim();
        }
        if (state.days_since_issuance.trim()) {
          payload.days_since_issuance = Number(state.days_since_issuance);
        }
        break;
      case "renewal_fee":
        payload.card_membership_year = Math.max(2, Number(state.card_membership_year) || 2);
        if (state.annual_spend_inr.trim()) payload.annual_spend_inr = state.annual_spend_inr.trim();
        if (state.excluded_spend_inr.trim()) {
          payload.excluded_spend_inr = state.excluded_spend_inr.trim();
        }
        break;
      case "annual_fee_waiver":
        if (state.annual_spend_inr.trim()) payload.annual_spend_inr = state.annual_spend_inr.trim();
        if (state.excluded_spend_inr.trim()) {
          payload.excluded_spend_inr = state.excluded_spend_inr.trim();
        }
        break;
      case "forex_dcc_fee":
        if (state.transaction_amount_inr.trim()) {
          payload.transaction_amount_inr = state.transaction_amount_inr.trim();
        }
        payload.is_dcc_transaction = state.is_dcc_transaction;
        break;
      case "cash_advance_fee":
        if (state.transaction_amount_inr.trim()) {
          payload.transaction_amount_inr = state.transaction_amount_inr.trim();
        }
        break;
      case "cashback_cap_exclusion":
        if (state.transaction_amount_inr.trim()) {
          payload.transaction_amount_inr = state.transaction_amount_inr.trim();
        }
        if (state.transaction_category.trim()) {
          payload.transaction_category = state.transaction_category.trim();
        }
        if (state.prior_period_cashback_inr.trim()) {
          payload.prior_period_cashback_inr = state.prior_period_cashback_inr.trim();
        }
        break;
      case "interest_revolving_charge":
        if (state.outstanding_balance_inr.trim()) {
          payload.outstanding_balance_inr = state.outstanding_balance_inr.trim();
        }
        if (state.revolving_days.trim()) {
          payload.revolving_days = Number(state.revolving_days);
        }
        if (state.previous_cycle_paid_in_full === "yes") {
          payload.previous_cycle_paid_in_full = true;
        } else if (state.previous_cycle_paid_in_full === "no") {
          payload.previous_cycle_paid_in_full = false;
        }
        payload.interest_charged_on_unpaid_taxes_or_penalties =
          state.interest_charged_on_unpaid_taxes_or_penalties;
        break;
    }

    return payload;
  }

  async function executeVerification(state: FormState) {
    if (!state.product_id) {
      setError("Please select a registered card contract first.");
      return;
    }
    if (containsLikelyCardNumber(JSON.stringify(state))) {
      setError(
        "Potential payment card number detected. Remove all 13-19 digit card numbers before verifying.",
      );
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const response = await verifyCharge(buildPayload(state));
      setResult(response);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    void executeVerification(form);
  }

  const diffNumber =
    result?.monetary_difference_inr != null ? Number(result.monetary_difference_inr) : null;
  const diffAccent =
    result?.finding_status === "potential_discrepancy"
      ? "text-rose-400"
      : diffNumber === 0
        ? "text-emerald-400"
        : "text-amber-300";

  const versionMatched = result?.version_match_status === "matched";
  const isBenefitResult =
    result?.financial_direction === "benefit" ||
    result?.charge_type === "cashback_cap_exclusion";
  const isBenefitForm = form.charge_type === "cashback_cap_exclusion";

  return (
    <div className="space-y-5">
      {/* Header */}
      <div>
        <h2 className="text-base font-semibold tracking-tight text-[#F1F5F9]">
          Charge Verifier — Evidence-Grounded Forensic Audit
        </h2>
        <p className="mt-0.5 text-xs text-[#94A3B8]">
          Verify a reported credit card fee against exact historical MITC/KFS contract rules using
          deterministic Decimal arithmetic and verbatim PDF citations.
        </p>
      </div>

      {/* Compact Quick-Launch Scenario Presets Strip */}
      {presets.length > 0 && (
        <div className="rounded-xl border border-[#24324A] bg-[#0F1624] p-3 no-print">
          <div className="mb-2 flex items-center justify-between gap-2 text-[11px]">
            <span className="font-semibold uppercase tracking-wider text-[#94A3B8]">
              Quick Verification Scenarios
            </span>
            <span className="text-[#64748B]">One-click deterministic audit</span>
          </div>
          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
            {presets.map((preset) => {
              const cleanLabel = preset.label.replace(/^Hypothetical Demo\s*[—-]\s*/i, "");
              return (
                <button
                  key={preset.preset_id}
                  type="button"
                  disabled={busy}
                  onClick={() => applyPreset(preset, true)}
                  className={`flex min-w-0 flex-col items-start gap-1.5 rounded-lg border px-3 py-2 text-left text-xs transition-colors disabled:opacity-50 ${
                    preset.is_hypothetical_demo
                      ? "border-amber-500/35 bg-amber-950/20 text-amber-100 hover:border-amber-400/60 hover:bg-amber-950/40"
                      : "border-emerald-500/35 bg-emerald-950/20 text-emerald-100 hover:border-emerald-400/60 hover:bg-emerald-950/40"
                  }`}
                  title={preset.description}
                >
                  <div className="flex w-full min-w-0 items-center justify-between gap-2">
                    <span
                      className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
                        preset.is_hypothetical_demo
                          ? "bg-amber-500/20 text-amber-300"
                          : "bg-emerald-500/20 text-emerald-300"
                      }`}
                    >
                      <FlaskConical className="h-3 w-3 shrink-0" />
                      {preset.badge_text}
                    </span>
                  </div>
                  <span className="line-clamp-1 w-full font-medium">{cleanLabel}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}

      <PrivacyNotice compact />

      {piiWarning && (
        <ErrorAlert message="Input appears to contain a 13–19 digit payment card number (PAN). Remove it immediately — CrashLab accepts only non-identifying amounts and dates." />
      )}
      {error && <ErrorAlert message={error} onDismiss={() => setError(null)} />}

      {/* Main Two-Column Forensic Workspace */}
      <div className="grid gap-5 xl:grid-cols-12">
        {/* Left: Guided Dynamic Input Form */}
        <Panel
          className="xl:col-span-5 no-print"
          title="Scenario Parameters"
          subtitle={
            activePresetLabel
              ? `Loaded preset: ${activePresetLabel}`
              : "Requests only the non-identifying inputs required for the chosen charge type"
          }
        >
          <form onSubmit={handleSubmit} className="space-y-4">
            {/* Step 1: Product & Contract */}
            <label className="block text-xs">
              <span className="font-semibold text-[#F1F5F9]">1. Card Issuer &amp; Contract</span>
              <select
                aria-label="Card Issuer and Contract"
                required
                value={form.product_id}
                onChange={(e) => {
                  const nextId = e.target.value;
                  const chosen = products.find((p) => p.product_id === nextId);
                  setForm((prev) => ({
                    ...prev,
                    product_id: nextId,
                    fee_assessment_date:
                      chosen?.latest_effective_from ?? prev.fee_assessment_date,
                  }));
                  setActivePresetLabel(null);
                }}
                className="mt-1.5 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-2 text-xs text-[#F1F5F9]"
              >
                {products.length === 0 ? (
                  <option value="">No registered products found</option>
                ) : (
                  products.map((p) => (
                    <option key={p.product_id} value={p.product_id}>
                      {p.issuer} — {p.product_name}
                      {p.variant ? ` (${p.variant})` : ""}
                      {p.is_demo_reference
                        ? " [Verified Demo Reference]"
                        : ` [${p.verified_rule_count} verified rules]`}
                    </option>
                  ))
                )}
              </select>
            </label>

            {/* Step 2: Charge Type */}
            <label className="block text-xs">
              <span className="font-semibold text-[#F1F5F9]">2. Charge Type</span>
              <select
                aria-label="Charge Type"
                value={form.charge_type}
                onChange={(e) => updateField("charge_type", e.target.value as ChargeType)}
                className="mt-1.5 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-2 text-xs text-[#F1F5F9]"
              >
                {CHARGE_TYPES.map((ct) => (
                  <option key={ct.value} value={ct.value}>
                    {ct.label}
                  </option>
                ))}
              </select>
              <span className="mt-1 block text-[11px] text-[#64748B]">
                {CHARGE_TYPES.find((c) => c.value === form.charge_type)?.hint}
              </span>
            </label>

            {/* Step 3: Reported Charge & Fee Date */}
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block text-xs">
                <span className="font-semibold text-[#F1F5F9]">
                  {isBenefitForm
                    ? "Credited Cashback / Benefit (INR)"
                    : "Billed / Reported Charge (INR)"}
                </span>
                <input
                  type="text"
                  inputMode="decimal"
                  placeholder="e.g. 1180.00"
                  value={form.reported_amount_inr}
                  onChange={(e) => updateField("reported_amount_inr", e.target.value)}
                  className="mt-1.5 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-2 text-xs text-[#F1F5F9] placeholder-[#64748B] mono tabular-nums"
                />
              </label>

              <label className="block text-xs">
                <span className="font-semibold text-[#F1F5F9]">Fee Assessment Date</span>
                <input
                  type="date"
                  value={form.fee_assessment_date}
                  onChange={(e) => updateField("fee_assessment_date", e.target.value)}
                  className="mt-1.5 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-2 text-xs text-[#F1F5F9] mono tabular-nums"
                />
              </label>
            </div>

            {/* Tax Included vs Excluded Toggle */}
            {form.charge_type !== "cashback_cap_exclusion" && (
              <div className="rounded-lg border border-[#1C2940] bg-[#080C14]/70 p-3">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="font-medium text-[#F1F5F9]">Reported Amount Tax Basis</span>
                  <div className="inline-flex rounded-md border border-[#24324A] bg-[#0F1624] p-0.5">
                    <button
                      type="button"
                      onClick={() => updateField("tax_included", true)}
                      className={`rounded px-2.5 py-1 text-[11px] font-medium transition-colors ${
                        form.tax_included
                          ? "bg-sky-500/20 text-sky-300"
                          : "text-[#94A3B8] hover:text-[#F1F5F9]"
                      }`}
                    >
                      Tax Included (GST)
                    </button>
                    <button
                      type="button"
                      onClick={() => updateField("tax_included", false)}
                      className={`rounded px-2.5 py-1 text-[11px] font-medium transition-colors ${
                        !form.tax_included
                          ? "bg-sky-500/20 text-sky-300"
                          : "text-[#94A3B8] hover:text-[#F1F5F9]"
                      }`}
                    >
                      Tax Excluded (Base)
                    </button>
                  </div>
                </div>
              </div>
            )}

            {/* Dynamic Charge-Type Specific Inputs */}
            <div className="space-y-3 rounded-lg border border-[#24324A] bg-[#162033]/35 p-3.5">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-sky-400">
                Required Context — {CHARGE_TYPES.find((c) => c.value === form.charge_type)?.label}
              </div>

              {form.charge_type === "late_payment_fee" && (
                <>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <label className="block text-xs">
                      <span className="font-medium text-[#CBD5E1]">
                        Statement Balance (INR)
                      </span>
                      <input
                        type="text"
                        inputMode="decimal"
                        placeholder="e.g. 12500.00"
                        value={form.outstanding_balance_inr}
                        onChange={(e) => updateField("outstanding_balance_inr", e.target.value)}
                        className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9] mono tabular-nums"
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="font-medium text-[#CBD5E1]">Payment Made (INR)</span>
                      <input
                        type="text"
                        inputMode="decimal"
                        placeholder="e.g. 0.00"
                        value={form.payment_amount_inr}
                        onChange={(e) => updateField("payment_amount_inr", e.target.value)}
                        className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9] mono tabular-nums"
                      />
                    </label>
                  </div>
                  <div className="grid gap-3 sm:grid-cols-3">
                    <label className="block text-xs">
                      <span className="font-medium text-[#CBD5E1]">Statement Date</span>
                      <input
                        type="date"
                        value={form.statement_date}
                        onChange={(e) => updateField("statement_date", e.target.value)}
                        className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-2.5 py-1.5 text-xs text-[#F1F5F9] mono"
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="font-medium text-[#CBD5E1]">Payment Due Date</span>
                      <input
                        type="date"
                        value={form.payment_due_date}
                        onChange={(e) => updateField("payment_due_date", e.target.value)}
                        className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-2.5 py-1.5 text-xs text-[#F1F5F9] mono"
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="font-medium text-[#CBD5E1]">Payment Credit Date</span>
                      <input
                        type="date"
                        value={form.payment_credit_date}
                        onChange={(e) => updateField("payment_credit_date", e.target.value)}
                        className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-2.5 py-1.5 text-xs text-[#F1F5F9] mono"
                      />
                    </label>
                  </div>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <label className="block text-xs">
                      <span className="font-medium text-[#CBD5E1]">
                        Minimum Amount Due (INR, optional)
                      </span>
                      <input
                        type="text"
                        inputMode="decimal"
                        placeholder="e.g. 625.00"
                        value={form.minimum_amount_due_inr}
                        onChange={(e) => updateField("minimum_amount_due_inr", e.target.value)}
                        className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9] mono tabular-nums"
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="font-medium text-[#CBD5E1]">Missed Payment Cycles</span>
                      <input
                        type="number"
                        min={1}
                        max={24}
                        value={form.missed_payment_cycles}
                        onChange={(e) => updateField("missed_payment_cycles", e.target.value)}
                        className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9] mono tabular-nums"
                      />
                    </label>
                  </div>
                </>
              )}

              {form.charge_type === "joining_fee" && (
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="block text-xs">
                    <span className="font-medium text-[#CBD5E1]">
                      Spend in Reversal Window (INR)
                    </span>
                    <input
                      type="text"
                      inputMode="decimal"
                      placeholder="e.g. 30000.00"
                      value={form.spend_within_window_inr}
                      onChange={(e) => updateField("spend_within_window_inr", e.target.value)}
                      className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9] mono tabular-nums"
                    />
                  </label>
                  <label className="block text-xs">
                    <span className="font-medium text-[#CBD5E1]">Days Since Card Issuance</span>
                    <input
                      type="number"
                      min={0}
                      max={365}
                      placeholder="e.g. 60"
                      value={form.days_since_issuance}
                      onChange={(e) => updateField("days_since_issuance", e.target.value)}
                      className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9] mono tabular-nums"
                    />
                  </label>
                </div>
              )}

              {(form.charge_type === "renewal_fee" ||
                form.charge_type === "annual_fee_waiver") && (
                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="block text-xs">
                    <span className="font-medium text-[#CBD5E1]">Annual Spend (INR)</span>
                    <input
                      type="text"
                      inputMode="decimal"
                      placeholder="e.g. 225000.00"
                      value={form.annual_spend_inr}
                      onChange={(e) => updateField("annual_spend_inr", e.target.value)}
                      className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9] mono tabular-nums"
                    />
                  </label>
                  <label className="block text-xs">
                    <span className="font-medium text-[#CBD5E1]">
                      Excluded Spend (INR, optional)
                    </span>
                    <input
                      type="text"
                      inputMode="decimal"
                      placeholder="e.g. 10000.00"
                      value={form.excluded_spend_inr}
                      onChange={(e) => updateField("excluded_spend_inr", e.target.value)}
                      className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9] mono tabular-nums"
                    />
                  </label>
                </div>
              )}

              {form.charge_type === "forex_dcc_fee" && (
                <>
                  <label className="block text-xs">
                    <span className="font-medium text-[#CBD5E1]">
                      Foreign Transaction Amount (INR equivalent)
                    </span>
                    <input
                      type="text"
                      inputMode="decimal"
                      placeholder="e.g. 50000.00"
                      value={form.transaction_amount_inr}
                      onChange={(e) => updateField("transaction_amount_inr", e.target.value)}
                      className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9] mono tabular-nums"
                    />
                  </label>
                  <label className="inline-flex items-center gap-2 text-xs text-[#CBD5E1]">
                    <input
                      type="checkbox"
                      checked={form.is_dcc_transaction}
                      onChange={(e) => updateField("is_dcc_transaction", e.target.checked)}
                    />
                    Dynamic Currency Conversion (DCC — INR billing at overseas merchant)
                  </label>
                </>
              )}

              {form.charge_type === "cash_advance_fee" && (
                <label className="block text-xs">
                  <span className="font-medium text-[#CBD5E1]">
                    Cash Withdrawal Amount (INR)
                  </span>
                  <input
                    type="text"
                    inputMode="decimal"
                    placeholder="e.g. 10000.00"
                    value={form.transaction_amount_inr}
                    onChange={(e) => updateField("transaction_amount_inr", e.target.value)}
                    className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9] mono tabular-nums"
                  />
                </label>
              )}

              {form.charge_type === "cashback_cap_exclusion" && (
                <div className="space-y-3">
                  <div className="grid gap-3 sm:grid-cols-2">
                    <label className="block text-xs">
                      <span className="font-medium text-[#CBD5E1]">Transaction Spend (INR)</span>
                      <input
                        type="text"
                        inputMode="decimal"
                        placeholder="e.g. 40000.00"
                        value={form.transaction_amount_inr}
                        onChange={(e) => updateField("transaction_amount_inr", e.target.value)}
                        className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9] mono tabular-nums"
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="font-medium text-[#CBD5E1]">Merchant Category</span>
                      <input
                        type="text"
                        placeholder="e.g. online, fuel, rent, wallet"
                        value={form.transaction_category}
                        onChange={(e) => updateField("transaction_category", e.target.value)}
                        className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9]"
                      />
                    </label>
                  </div>
                  <label className="block text-xs">
                    <span className="font-medium text-[#CBD5E1]">
                      Prior Cashback Already Credited This Cycle (INR, optional)
                    </span>
                    <input
                      type="text"
                      inputMode="decimal"
                      placeholder="e.g. 0.00"
                      value={form.prior_period_cashback_inr}
                      onChange={(e) => updateField("prior_period_cashback_inr", e.target.value)}
                      className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9] mono tabular-nums"
                    />
                  </label>
                </div>
              )}

              {form.charge_type === "interest_revolving_charge" && (
                <div className="space-y-3">
                  <div className="grid gap-3 sm:grid-cols-2">
                    <label className="block text-xs">
                      <span className="font-medium text-[#CBD5E1]">Revolving Balance (INR)</span>
                      <input
                        type="text"
                        inputMode="decimal"
                        placeholder="e.g. 30000.00"
                        value={form.outstanding_balance_inr}
                        onChange={(e) => updateField("outstanding_balance_inr", e.target.value)}
                        className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9] mono tabular-nums"
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="font-medium text-[#CBD5E1]">Days Revolved</span>
                      <input
                        type="number"
                        min={1}
                        max={365}
                        placeholder="e.g. 30"
                        value={form.revolving_days}
                        onChange={(e) => updateField("revolving_days", e.target.value)}
                        className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9] mono tabular-nums"
                      />
                    </label>
                  </div>
                  <label className="block text-xs">
                    <span className="font-medium text-[#CBD5E1]">
                      Was Previous Statement Paid in Full?
                    </span>
                    <select
                      value={form.previous_cycle_paid_in_full}
                      onChange={(e) => updateField("previous_cycle_paid_in_full", e.target.value)}
                      className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#0F1624] px-3 py-1.5 text-xs text-[#F1F5F9]"
                    >
                      <option value="no">No — Revolving Balance</option>
                      <option value="yes">Yes — Paid in Full</option>
                      <option value="unknown">Unknown</option>
                    </select>
                  </label>
                  <label className="inline-flex items-center gap-2 text-xs text-[#CBD5E1]">
                    <input
                      type="checkbox"
                      checked={form.interest_charged_on_unpaid_taxes_or_penalties}
                      onChange={(e) =>
                        updateField(
                          "interest_charged_on_unpaid_taxes_or_penalties",
                          e.target.checked,
                        )
                      }
                    />
                    Interest appears compounded on unpaid taxes or late penalties
                  </label>
                </div>
              )}
            </div>

            {/* Optional Gemini 4 Carbon Synthesis toggle */}
            <label className="flex items-start gap-2.5 rounded-lg border border-[#24324A] bg-[#080C14]/70 p-3 text-xs">
              <input
                type="checkbox"
                checked={form.include_carbon_synthesis}
                onChange={(e) => updateField("include_carbon_synthesis", e.target.checked)}
                className="mt-0.5"
              />
              <div>
                <div className="flex items-center gap-1.5 font-medium text-[#F1F5F9]">
                  <Sparkles className="h-3.5 w-3.5 text-indigo-400" />
                  Include Gemini 4 Carbon Synthesis (optional)
                </div>
                <p className="mt-0.5 text-[11px] text-[#94A3B8]">
                  Generates plain-language assessment &amp; clarification questions strictly from
                  verified evidence. Deterministic INR numbers are never altered by AI.
                </p>
              </div>
            </label>

            <button
              type="submit"
              disabled={busy || piiWarning || !form.product_id}
              className="flex w-full items-center justify-center gap-2 rounded-lg bg-sky-600 px-4 py-2.5 text-xs font-semibold text-white transition-colors hover:bg-sky-500 disabled:opacity-50"
            >
              <Calculator className="h-4 w-4" />
              {busy ? "Verifying Against Contract Rules…" : "Verify Charge Deterministically"}
            </button>
          </form>
        </Panel>

        {/* Right: Forensic Audit Output */}
        <div className="min-w-0 space-y-5 xl:col-span-7">
          {!result ? (
            <Panel
              title="Verification Output"
              subtitle="Deterministic Decimal audit trace, contract version match, and evidence citations appear here"
            >
              <div className="flex flex-col items-center justify-center py-12 text-center">
                <ShieldCheck className="mb-3 h-10 w-10 text-[#24324A]" />
                <h3 className="text-sm font-semibold text-[#F1F5F9]">
                  Ready for Deterministic Verification
                </h3>
                <p className="mt-1.5 max-w-md text-xs text-[#94A3B8]">
                  Enter non-identifying fee details on the left or select a preset above (including
                  the clearly labeled <strong className="text-amber-300">Hypothetical Demo</strong>)
                  to inspect a complete evidence-grounded calculation trace.
                </p>
              </div>
            </Panel>
          ) : (
            <>
              {result.is_hypothetical_simulation && <HypotheticalBanner />}

              {/* Core Comparison & Separated Status Badges */}
              <Panel
                title={
                  isBenefitResult
                    ? "Forensic Cashback / Benefit Comparison"
                    : "Forensic Charge Comparison"
                }
                subtitle={result.abstention_or_status_reason}
                actions={<FindingStatusBadge status={result.finding_status} />}
              >
                {/* Side-by-Side Monetary Cards */}
                <div className="grid gap-3 sm:grid-cols-3">
                  <div className="rounded-lg border border-[#24324A] bg-[#162033]/70 p-4">
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-[#94A3B8]">
                      {isBenefitResult
                        ? "Credited Cashback / Benefit"
                        : "Billed / Reported Charge"}
                    </div>
                    <div className="mt-1.5 text-2xl font-semibold text-[#F1F5F9] mono tabular-nums">
                      {formatInr(result.reported_charge_inr)}
                    </div>
                    <div className="mt-1 text-[11px] text-[#64748B]">
                      {isBenefitResult
                        ? "Cashback / reward benefit credited"
                        : result.tax_included_in_reported
                          ? "Tax included (GST) basis"
                          : "Tax excluded (base) basis"}
                    </div>
                  </div>

                  <div className="rounded-lg border border-[#24324A] bg-[#162033]/70 p-4">
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-[#94A3B8]">
                      {isBenefitResult
                        ? "Expected Cashback / Benefit"
                        : "Expected Contractual Charge"}
                    </div>
                    <div className="mt-1.5 text-2xl font-semibold text-sky-300 mono tabular-nums">
                      {formatInr(
                        result.expected_charge_compared_inr ??
                          (result.tax_included_in_reported
                            ? result.expected_total_charge_inr
                            : result.expected_base_charge_inr),
                      )}
                    </div>
                    <div className="mt-1 text-[11px] text-[#94A3B8] tabular-nums">
                      {isBenefitResult
                        ? "Per verified rate & periodic cap"
                        : `Base ${formatInr(result.expected_base_charge_inr)} + GST ${formatInr(result.expected_gst_inr)}`}
                    </div>
                  </div>

                  <div className="rounded-lg border border-[#24324A] bg-[#162033]/70 p-4">
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-[#94A3B8]">
                      {isBenefitResult
                        ? "Cashback / Benefit Difference"
                        : "Exact Monetary Difference"}
                    </div>
                    <div className={`mt-1.5 text-2xl font-semibold mono tabular-nums ${diffAccent}`}>
                      {formatInr(result.monetary_difference_inr, true)}
                    </div>
                    <div className="mt-1 text-[11px] text-[#94A3B8]">
                      {isBenefitResult
                        ? `Credited − Expected (${result.rounding_policy.mode})`
                        : `Reported − Expected (${result.rounding_policy.mode})`}
                    </div>
                  </div>
                </div>

                {/* Visually Separated Impact / Confidence / Evidence Quality / Horizon Strip */}
                <div className="mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-4">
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
                  <AttributePill
                    label="Cost Horizon"
                    value={result.cost_horizon}
                    tone="slate"
                  />
                </div>

                {/* Applicable Contract Version Badge */}
                <div
                  className={`mt-4 rounded-lg border px-3.5 py-3 text-xs ${
                    versionMatched
                      ? "border-emerald-500/25 bg-emerald-950/20"
                      : "border-amber-500/35 bg-amber-950/25"
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[10px] font-semibold uppercase tracking-wider text-[#94A3B8]">
                        Applicable Contract Version
                      </span>
                      <Badge tone={versionMatched ? "emerald" : "amber"}>
                        {versionMatched
                          ? result.applicable_contract_version?.title ??
                            result.applicable_contract_version?.document_kind ??
                            "Matched"
                          : formatHumanLabel(result.version_match_status)}
                      </Badge>
                    </div>
                    {result.applicable_contract_version?.document_id && (
                      <button
                        type="button"
                        onClick={() =>
                          onJumpToEvidence({
                            documentId: result.applicable_contract_version!.document_id,
                            pageNumber: result.evidence_references[0]?.page_number ?? 1,
                          })
                        }
                        className="inline-flex items-center gap-1 text-[11px] font-medium text-sky-400 hover:underline no-print"
                      >
                        Open in Evidence Explorer
                        <ArrowUpRight className="h-3 w-3" />
                      </button>
                    )}
                  </div>
                  {result.applicable_contract_version ? (
                    <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-[#CBD5E1] mono">
                      <span>
                        {result.applicable_contract_version.issuer} ·{" "}
                        {result.applicable_contract_version.product_name}
                      </span>
                      <span>
                        Effective:{" "}
                        {result.applicable_contract_version.effective_from ?? "unestablished"} →{" "}
                        {result.applicable_contract_version.effective_until ?? "current"}
                      </span>
                      <span>
                        SHA-256: {shortHash(result.applicable_contract_version.document_sha256, 12)}
                      </span>
                    </div>
                  ) : (
                    <p className="mt-1.5 text-xs text-amber-200">
                      {result.abstention_or_status_reason}
                    </p>
                  )}
                </div>
              </Panel>

              {/* Explicit CONFLICTING_CLAUSES Alert Panel */}
              {result.conflicting_clauses && result.conflicting_clauses.length > 0 && (
                <ConflictingClausesAlert
                  conflicts={result.conflicting_clauses}
                  documentId={result.applicable_contract_version?.document_id}
                  abstained={result.finding_status === "insufficient_evidence"}
                  onJumpToEvidence={onJumpToEvidence}
                />
              )}

              {/* Missing Information Checklist — Visually Distinct from Discrepancies */}
              {result.missing_information.length > 0 && (
                <Panel
                  title={
                    <span className="inline-flex items-center gap-2 text-amber-300">
                      <CheckSquare className="h-4 w-4" />
                      Missing Information Checklist (Not a Discrepancy)
                    </span>
                  }
                  subtitle="Provide these non-identifying details to complete verification; missing inputs never trigger a discrepancy flag"
                  className="border-amber-500/35"
                >
                  <ul className="space-y-2 text-xs text-amber-100">
                    {result.missing_information.map((item, idx) => (
                      <li
                        key={idx}
                        className="flex items-start gap-2 rounded-md border border-amber-500/20 bg-amber-950/25 px-3 py-2"
                      >
                        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
                        <span>{item}</span>
                      </li>
                    ))}
                  </ul>
                </Panel>
              )}

              {/* Tabbed Compiler & Execution Transparency Inspector */}
              <ExecutionTransparencyInspector
                calculationSteps={result.calculation_steps}
                compiledRuleSchema={
                  result.compiled_rule_schema ?? result.applicable_rule_parameters ?? null
                }
                rawExtractedRuleJson={result.raw_extracted_rule_json ?? null}
                roundingPolicyText={result.rounding_policy.currency_unit_policy}
              />

              {/* Linked Source Evidence Citations with Actual Cropped PDF PNGs */}
              {result.evidence_references.length > 0 && (
                <Panel
                  title={
                    <span className="inline-flex items-center gap-2">
                      <BookOpen className="h-4 w-4 text-emerald-400" />
                      Linked Source Evidence &amp; Cropped PDF Snippets ({result.evidence_references.length})
                    </span>
                  }
                  subtitle="Actual PyMuPDF cropped PDF evidence regions and verbatim quotations matched against registered schedules"
                >
                  <div className="space-y-3.5">
                    {result.evidence_references.map((ref, idx) => {
                      const cropSrc =
                        ref.crop_image_url ??
                        getPageCropUrl(ref.document_id, ref.page_number, {
                          bbox: ref.quote_bbox,
                          quote: ref.source_quote,
                        });
                      return (
                        <div
                          key={`${ref.evidence_id}-${idx}`}
                          className="space-y-2.5 rounded-lg border border-[#24324A] bg-[#080C14]/80 p-3.5 text-xs"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex min-w-0 flex-wrap items-center gap-2 break-all mono text-[11px] text-[#94A3B8]">
                              <span>{ref.document_id}</span>
                              <span>·</span>
                              <span className="text-emerald-300">Page {ref.page_number}</span>
                              {ref.document_sha256 && (
                                <span>· {shortHash(ref.document_sha256, 10)}</span>
                              )}
                            </div>
                            <button
                              type="button"
                              onClick={() =>
                                onJumpToEvidence({
                                  documentId: ref.document_id,
                                  pageNumber: ref.page_number,
                                  quote: ref.source_quote,
                                })
                              }
                              className="inline-flex items-center gap-1 rounded-md bg-sky-500/15 px-2.5 py-1 text-[11px] font-medium text-sky-300 hover:bg-sky-500/25 no-print"
                            >
                              Inspect PDF Page {ref.page_number}
                              <ArrowUpRight className="h-3 w-3" />
                            </button>
                          </div>
                          <CroppedEvidenceImage
                            src={cropSrc}
                            alt={`Cropped PDF evidence snippet from page ${ref.page_number}`}
                            pageNumber={ref.page_number}
                            bbox={ref.quote_bbox}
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
                          <blockquote className="border-l-2 border-emerald-500/50 pl-3 mono text-[11px] leading-relaxed text-[#F1F5F9]">
                            “{ref.source_quote}”
                          </blockquote>
                        </div>
                      );
                    })}
                  </div>
                </Panel>
              )}

              {/* Curated RBI Regulatory Findings */}
              {result.regulatory_findings.length > 0 && (
                <Panel
                  title={
                    <span className="inline-flex items-center gap-2">
                      <Scale className="h-4 w-4 text-indigo-400" />
                      Applicable Curated RBI Regulatory Findings
                    </span>
                  }
                  subtitle="Qualified evidence-based observations against curated RBI Master Direction paragraphs — not legal determinations"
                >
                  <div className="space-y-3">
                    {result.regulatory_findings.map((rf) => (
                      <div
                        key={rf.rbi_rule_id}
                        className="rounded-lg border border-[#24324A] bg-[#162033]/50 p-3.5 text-xs space-y-2"
                      >
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div>
                            <div className="font-semibold text-[#F1F5F9]">{rf.title}</div>
                            <div className="mt-0.5 mono text-[11px] text-[#94A3B8]">
                              {rf.paragraph_reference} · Effective {rf.effective_date}
                            </div>
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <RegulatoryStatusBadge status={rf.status} />
                            <Badge tone="slate">Severity: {rf.severity}</Badge>
                            <Badge tone="sky">Certainty: {rf.certainty}</Badge>
                          </div>
                        </div>
                        <p className="text-[#CBD5E1] leading-relaxed">{rf.rationale}</p>
                        <a
                          href={rf.official_source_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1 text-[11px] font-medium text-sky-400 hover:underline"
                        >
                          Official RBI Source ({rf.paragraph_reference})
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      </div>
                    ))}
                  </div>
                </Panel>
              )}

              {/* Optional Gemini 4 Carbon Synthesis Panel */}
              {(result.carbon_synthesis || result.carbon_synthesis_error) && (
                <Panel
                  title={
                    <span className="inline-flex items-center gap-2">
                      <Sparkles className="h-4 w-4 text-indigo-400" />
                      Gemini 4 Carbon Synthesis
                    </span>
                  }
                  subtitle={
                    result.carbon_synthesis
                      ? `Model: ${result.carbon_synthesis.model_id} · Interaction: ${result.carbon_synthesis.interaction_id} · Deterministic numbers preserved unmodified`
                      : "Plain-language forensic synthesis"
                  }
                >
                  {result.carbon_synthesis_error && !result.carbon_synthesis ? (
                    <ErrorAlert
                      message={`Carbon synthesis unavailable (${result.carbon_synthesis_error}). Deterministic verification figures above remain complete and unaffected.`}
                    />
                  ) : result.carbon_synthesis ? (
                    <div className="space-y-4 text-xs">
                      <p className="rounded-lg border border-indigo-500/25 bg-indigo-950/20 p-3.5 leading-relaxed text-[#F1F5F9]">
                        {result.carbon_synthesis.plain_language_assessment}
                      </p>

                      {result.carbon_synthesis.reasons.length > 0 && (
                        <div>
                          <h4 className="font-semibold text-[#F1F5F9]">Key Reasons</h4>
                          <ul className="mt-1.5 list-disc space-y-1 pl-5 text-[#CBD5E1]">
                            {result.carbon_synthesis.reasons.map((r, i) => (
                              <li key={i}>{r}</li>
                            ))}
                          </ul>
                        </div>
                      )}

                      {result.carbon_synthesis.relevant_exceptions.length > 0 && (
                        <div>
                          <h4 className="font-semibold text-[#F1F5F9]">
                            Contractual Exceptions &amp; Nuances
                          </h4>
                          <ul className="mt-1.5 list-disc space-y-1 pl-5 text-[#CBD5E1]">
                            {result.carbon_synthesis.relevant_exceptions.map((ex, i) => (
                              <li key={i}>{ex}</li>
                            ))}
                          </ul>
                        </div>
                      )}

                      {result.carbon_synthesis.missing_evidence.length > 0 && (
                        <div>
                          <h4 className="font-semibold text-amber-300">Missing Evidence</h4>
                          <ul className="mt-1.5 list-disc space-y-1 pl-5 text-amber-100">
                            {result.carbon_synthesis.missing_evidence.map((me, i) => (
                              <li key={i}>{me}</li>
                            ))}
                          </ul>
                        </div>
                      )}

                      {result.carbon_synthesis.suggested_clarification_questions.length > 0 && (
                        <div>
                          <h4 className="font-semibold text-[#F1F5F9]">
                            Suggested Issuer Clarification Questions
                          </h4>
                          <ul className="mt-1.5 list-disc space-y-1 pl-5 text-sky-200">
                            {result.carbon_synthesis.suggested_clarification_questions.map(
                              (q, i) => (
                                <li key={i}>{q}</li>
                              ),
                            )}
                          </ul>
                        </div>
                      )}

                      <p className="border-t border-[#1C2940] pt-2 text-[11px] text-[#64748B]">
                        {result.carbon_synthesis.disclaimer}
                      </p>
                    </div>
                  ) : null}
                </Panel>
              )}

              {/* Export & Clarification Panel */}
              <ExportPanel result={result} />

              <p className="text-[11px] text-[#64748B]">{result.disclaimer}</p>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
