import { type DragEvent, type FormEvent, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  BookOpen,
  Calculator,
  CheckSquare,
  ChevronDown,
  ChevronRight,
  Crop,
  ExternalLink,
  FileDown,
  FileSearch,
  ImagePlus,
  MessageSquareText,
  Scale,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import {
  exportForensicDossierPdf,
  getPageCropUrl,
  parseChargeIntake,
  verifyCharge,
} from "../api";
import type {
  ChargeType,
  ChargeVerificationRequest,
  ChargeVerificationResponse,
  ChargeVerifierPreset,
  EvidenceJumpTarget,
  IntakeParseResponse,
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
} from "../components/ui";
import { ExportPanel } from "../components/ExportPanel";
import {
  ConflictingClausesAlert,
  CroppedEvidenceImage,
  ExecutionTransparencyInspector,
} from "../components/ForensicEvidence";
import { Contract3DPass, Tilt3DCard } from "../components/Motion3D";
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
    hint: "Slab boundary, due date, credit date, MAD & RBI 3-day grace check",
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

interface QuickChip {
  chipLabel: string;
  preset: ChargeVerifierPreset;
}

function buildQuickChips(presets: ChargeVerifierPreset[]): QuickChip[] {
  if (presets.length === 0) return [];
  const chips: QuickChip[] = [];
  const usedIds = new Set<string>();

  const pick = (chipLabel: string, predicate: (p: ChargeVerifierPreset) => boolean) => {
    const found = presets.find((p) => !usedIds.has(p.preset_id) && predicate(p));
    if (found) {
      usedIds.add(found.preset_id);
      chips.push({ chipLabel, preset: found });
    }
  };

  pick(
    "HDFC Millennia Cashback",
    (p) =>
      p.preset_id.includes("millennia_v2_online_cap") ||
      (p.preset_id.includes("millennia") && p.request.charge_type === "cashback_cap_exclusion"),
  );
  pick(
    "HDFC Late Fee Slab",
    (p) => p.preset_id.includes("hdfc_mitc_late_fee"),
  );
  pick(
    "ICICI Historical Abstain",
    (p) => p.preset_id.includes("icici") || p.preset_id.includes("historical_abstain"),
  );

  if (chips.length === 0) {
    for (const p of presets.slice(0, 3)) {
      chips.push({ chipLabel: p.label, preset: p });
    }
  }
  return chips;
}

const ALLOWED_INTAKE_MIMES = new Set(["image/png", "image/jpeg", "image/webp"]);
const MAX_INTAKE_IMAGE_BYTES = 5 * 1024 * 1024;

const INPUT_CLASS =
  "mt-1 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--border-strong)]";

export function ChargeVerifierView({ products, presets, onJumpToEvidence }: Props) {
  const [form, setForm] = useState<FormState>(DEFAULT_FORM);
  const [activePresetId, setActivePresetId] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ChargeVerificationResponse | null>(null);

  // Phase 1: Multimodal Redacted Intake Bar state
  const [intakeOpen, setIntakeOpen] = useState(false);
  const [intakeText, setIntakeText] = useState("");
  const [intakeFile, setIntakeFile] = useState<File | null>(null);
  const [intakeDragging, setIntakeDragging] = useState(false);
  const [intakeBusy, setIntakeBusy] = useState(false);
  const [intakeError, setIntakeError] = useState<string | null>(null);
  const [intakeResult, setIntakeResult] = useState<IntakeParseResponse | null>(null);
  const [prefilledFields, setPrefilledFields] = useState<Set<string>>(new Set());
  const intakeFileRef = useRef<HTMLInputElement | null>(null);

  // Phase 1: One-click Forensic Dossier PDF export state
  const [dossierBusy, setDossierBusy] = useState(false);
  const [dossierError, setDossierError] = useState<string | null>(null);

  const quickChips = useMemo(() => buildQuickChips(presets), [presets]);

  const selectedProduct = useMemo(
    () => products.find((p) => p.product_id === form.product_id) ?? products[0] ?? null,
    [products, form.product_id],
  );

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
    setActivePresetId("");
    setPrefilledFields((prev) => {
      if (!prev.has(key)) return prev;
      const next = new Set(prev);
      next.delete(key);
      return next;
    });
  }

  function fieldInputClass(key: keyof FormState, extra = ""): string {
    const highlight = prefilledFields.has(key)
      ? "ring-1 ring-[var(--sem-emerald-solid)] border-[var(--sem-emerald-solid)]"
      : "";
    return `${INPUT_CLASS} ${extra} ${highlight}`.trim();
  }

  function validateAndSetIntakeFile(file: File | null) {
    setIntakeError(null);
    if (!file) {
      setIntakeFile(null);
      return;
    }
    if (!ALLOWED_INTAKE_MIMES.has(file.type)) {
      setIntakeError("Unsupported image format. Upload a PNG, JPEG, or WebP screenshot.");
      return;
    }
    if (file.size > MAX_INTAKE_IMAGE_BYTES) {
      setIntakeError("Screenshot exceeds the 5 MB limit. Crop to just the charge line and retry.");
      return;
    }
    setIntakeFile(file);
  }

  function handleIntakeDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    setIntakeDragging(false);
    const dropped = e.dataTransfer.files?.[0] ?? null;
    if (dropped) validateAndSetIntakeFile(dropped);
  }

  async function handleParseIntake() {
    if (!intakeText.trim() && !intakeFile) {
      setIntakeError("Paste a bank SMS/email alert or attach a cropped charge screenshot first.");
      return;
    }
    setIntakeBusy(true);
    setIntakeError(null);
    try {
      const parsed = await parseChargeIntake({
        alertText: intakeText,
        screenshot: intakeFile,
      });
      setIntakeResult(parsed);

      const filled = new Set<string>();
      setForm((prev) => {
        const next: FormState = { ...prev, is_hypothetical_simulation: false };
        if (
          parsed.matched_product_id &&
          products.some((p) => p.product_id === parsed.matched_product_id)
        ) {
          next.product_id = parsed.matched_product_id;
          filled.add("product_id");
        }
        if (parsed.charge_type) {
          next.charge_type = parsed.charge_type;
          filled.add("charge_type");
        }
        if (parsed.reported_amount_inr != null) {
          next.reported_amount_inr = String(parsed.reported_amount_inr);
          filled.add("reported_amount_inr");
        }
        if (parsed.tax_included != null) {
          next.tax_included = parsed.tax_included;
          filled.add("tax_included");
        }
        const effectiveDate = parsed.transaction_date ?? parsed.statement_date;
        if (effectiveDate) {
          next.fee_assessment_date = effectiveDate;
          filled.add("fee_assessment_date");
        }
        if (parsed.statement_date) {
          next.statement_date = parsed.statement_date;
          filled.add("statement_date");
        }
        if (parsed.payment_due_date) {
          next.payment_due_date = parsed.payment_due_date;
          filled.add("payment_due_date");
        }
        if (parsed.outstanding_balance_inr != null) {
          next.outstanding_balance_inr = String(parsed.outstanding_balance_inr);
          filled.add("outstanding_balance_inr");
        }
        if (parsed.transaction_amount_inr != null) {
          next.transaction_amount_inr = String(parsed.transaction_amount_inr);
          filled.add("transaction_amount_inr");
        }
        if (parsed.transaction_category) {
          next.transaction_category = parsed.transaction_category;
          filled.add("transaction_category");
        }
        if (parsed.is_dcc_transaction != null) {
          next.is_dcc_transaction = parsed.is_dcc_transaction;
          filled.add("is_dcc_transaction");
        }
        return next;
      });
      setActivePresetId("");
      setPrefilledFields(filled);
    } catch (err) {
      setIntakeError(err instanceof Error ? err.message : String(err));
    } finally {
      setIntakeBusy(false);
    }
  }

  async function handleDownloadDossierPdf() {
    if (!result) return;
    setDossierBusy(true);
    setDossierError(null);
    try {
      const { blob, filename } = await exportForensicDossierPdf({
        verification_id: result.verification_id,
        verification: result,
      });
      const blobUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = blobUrl;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(blobUrl);
    } catch (err) {
      setDossierError(err instanceof Error ? err.message : String(err));
    } finally {
      setDossierBusy(false);
    }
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
    setActivePresetId(preset.preset_id);
    setPrefilledFields(new Set());
    setIntakeResult(null);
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
    setDossierError(null);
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
  const diffColor =
    result?.finding_status === "potential_discrepancy"
      ? "var(--sem-rose-ink)"
      : diffNumber === 0
        ? "var(--sem-emerald-ink)"
        : "var(--sem-amber-ink)";

  const versionMatched = result?.version_match_status === "matched";
  const isBenefitResult =
    result?.financial_direction === "benefit" ||
    result?.charge_type === "cashback_cap_exclusion";
  const isBenefitForm = form.charge_type === "cashback_cap_exclusion";

  return (
    <div className="space-y-4">
      {/* Compact Single-Row Case Toolbar */}
      {presets.length > 0 && (
        <div className="surface-card flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2 no-print">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="mr-1 text-[11px] font-medium text-[var(--ink-muted)]">
              Quick cases
            </span>
            {quickChips.map(({ chipLabel, preset }) => {
              const isActive = activePresetId === preset.preset_id;
              return (
                <button
                  key={preset.preset_id}
                  type="button"
                  disabled={busy}
                  onClick={() => applyPreset(preset, true)}
                  title={preset.description}
                  className={`whitespace-nowrap rounded-md border px-2.5 py-1 text-xs font-medium transition-colors disabled:opacity-50 ${
                    isActive
                      ? "cta-primary border-transparent"
                      : "border-[var(--border-hairline)] bg-[var(--bg-elevated)] text-[var(--ink-primary)] hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)]"
                  }`}
                >
                  {chipLabel}
                </button>
              );
            })}
          </div>

          <select
            aria-label="All Verified Cases"
            value={activePresetId}
            disabled={busy}
            onChange={(e) => {
              const chosen = presets.find((p) => p.preset_id === e.target.value);
              if (chosen) applyPreset(chosen, true);
            }}
            className="max-w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1 text-xs text-[var(--ink-primary)] hover:border-[var(--border-strong)] sm:w-auto"
          >
            <option value="">All {presets.length} Verified Cases ▾</option>
            {presets.map((preset) => (
              <option key={preset.preset_id} value={preset.preset_id}>
                {preset.label}
              </option>
            ))}
          </select>
        </div>
      )}

      {piiWarning && (
        <ErrorAlert message="Input appears to contain a 13–19 digit payment card number (PAN). Remove it immediately — enter only non-identifying amounts and dates." />
      )}
      {error && <ErrorAlert message={error} onDismiss={() => setError(null)} />}

      {/* Above-the-Fold 40% Left / 60% Right Forensic Split Workspace */}
      <div className="grid items-start gap-4 lg:grid-cols-[2fr_3fr]">
        {/* Left (40%): Scenario Parameters Form */}
        <Panel className="no-print" title="Scenario Parameters">
          {/* Phase 1: Collapsible Multimodal Redacted Intake Bar */}
          <div className="mb-3.5 overflow-hidden rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)]">
            <button
              type="button"
              aria-expanded={intakeOpen}
              onClick={() => setIntakeOpen((v) => !v)}
              className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs font-medium text-[var(--ink-primary)] transition-colors hover:bg-[var(--bg-elevated)]"
            >
              <span className="inline-flex min-w-0 items-center gap-1.5">
                <MessageSquareText className="h-3.5 w-3.5 shrink-0 text-[var(--ink-secondary)]" />
                <span className="truncate">
                  Paste Redacted Bank SMS or Drop Charge Screenshot
                </span>
              </span>
              {intakeOpen ? (
                <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[var(--ink-muted)]" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[var(--ink-muted)]" />
              )}
            </button>

            <div className="accordion-grid" data-open={intakeOpen ? "true" : "false"}>
              <div className="accordion-inner">
                <div className="space-y-2.5 border-t border-[var(--border-hairline)] p-3 text-xs">
                  {intakeBusy && <div className="top-loading-bar rounded-full" aria-hidden="true" />}

                  <label className="block">
                    <span className="text-[11px] font-medium text-[var(--ink-secondary)]">
                      Bank SMS / Email Alert Text
                    </span>
                    <textarea
                      rows={3}
                      aria-label="Bank SMS or Email Alert Text"
                      placeholder="e.g. Alert: Rs. 1,062.00 Late Payment Fee (incl. GST) debited on HDFC Millennia xx4111 on 15-Aug-2026. Total Due Rs. 12,500.00."
                      value={intakeText}
                      onChange={(e) => setIntakeText(e.target.value)}
                      className="mt-1 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--border-strong)]"
                    />
                  </label>

                  {/* Drag & Drop / File Picker for Cropped Charge Screenshot */}
                  <div
                    onDragOver={(e) => {
                      e.preventDefault();
                      setIntakeDragging(true);
                    }}
                    onDragLeave={() => setIntakeDragging(false)}
                    onDrop={handleIntakeDrop}
                    className={`flex flex-wrap items-center justify-between gap-2 rounded-md border border-dashed px-2.5 py-2 transition-colors ${
                      intakeDragging
                        ? "border-[var(--border-strong)] bg-[var(--bg-elevated)]"
                        : "border-[var(--border-hairline)] bg-[var(--bg-surface)]"
                    }`}
                  >
                    <div className="flex min-w-0 items-center gap-2">
                      <ImagePlus className="h-3.5 w-3.5 shrink-0 text-[var(--ink-secondary)]" />
                      {intakeFile ? (
                        <span className="truncate mono text-[11px] text-[var(--ink-primary)]">
                          {intakeFile.name} ({(intakeFile.size / 1024).toFixed(0)} KB)
                        </span>
                      ) : (
                        <span className="text-[11px] text-[var(--ink-muted)]">
                          Drop cropped charge screenshot (PNG/JPG/WebP, max 5 MB)
                        </span>
                      )}
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {intakeFile && (
                        <button
                          type="button"
                          aria-label="Remove screenshot"
                          onClick={() => {
                            setIntakeFile(null);
                            if (intakeFileRef.current) intakeFileRef.current.value = "";
                          }}
                          className="rounded p-0.5 text-[var(--ink-muted)] hover:bg-[var(--bg-elevated)] hover:text-[var(--ink-primary)]"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => intakeFileRef.current?.click()}
                        className="rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2 py-0.5 text-[11px] font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
                      >
                        Browse
                      </button>
                      <input
                        ref={intakeFileRef}
                        type="file"
                        aria-label="Upload charge screenshot"
                        accept="image/png,image/jpeg,image/webp"
                        className="hidden"
                        onChange={(e) => validateAndSetIntakeFile(e.target.files?.[0] ?? null)}
                      />
                    </div>
                  </div>

                  {intakeError && (
                    <ErrorAlert message={intakeError} onDismiss={() => setIntakeError(null)} />
                  )}

                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[10px] text-[var(--ink-muted)]">
                      Card numbers, OTPs, emails &amp; phones are scrubbed pre-AI.
                    </span>
                    <button
                      type="button"
                      disabled={intakeBusy || (!intakeText.trim() && !intakeFile)}
                      onClick={() => void handleParseIntake()}
                      className="cta-primary inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-[11px] font-semibold transition-colors disabled:opacity-40"
                    >
                      <Sparkles className="h-3 w-3" />
                      {intakeBusy ? "Scrubbing & Extracting…" : "Extract & Pre-fill"}
                    </button>
                  </div>

                  {/* Extracted Review Banner (Never Auto-Executes) */}
                  {intakeResult && (
                    <div
                      data-testid="intake-review-banner"
                      className="space-y-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-2.5 text-[11px] animate-stagger-1"
                    >
                      <div className="flex flex-wrap items-center gap-1.5">
                        {intakeResult.pii_redacted_count > 0 && (
                          <Badge
                            tone="emerald"
                            icon={<ShieldCheck className="h-3 w-3 shrink-0" />}
                          >
                            Auto-scrubbed {intakeResult.pii_redacted_count} PII item(s) before AI
                          </Badge>
                        )}
                        <Badge tone="neutral">
                          Review pre-filled fields &amp; click Run Forensic Audit
                        </Badge>
                      </div>
                      {intakeResult.confidence_notes.length > 0 && (
                        <ul className="list-disc space-y-0.5 pl-4 text-[var(--ink-secondary)]">
                          {intakeResult.confidence_notes.slice(0, 3).map((note, idx) => (
                            <li key={idx}>{note}</li>
                          ))}
                        </ul>
                      )}
                      {intakeResult.missing_fields.length > 0 && (
                        <div
                          style={{ color: "var(--sem-amber-ink)" }}
                          className="mono text-[10px]"
                        >
                          Still needed: {intakeResult.missing_fields.join(", ")}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </div>
            </div>
          </div>

          <form onSubmit={handleSubmit} className="space-y-3.5">
            {/* 1. Product & Contract */}
            <label className="block text-xs">
              <span className="font-medium text-[var(--ink-secondary)]">
                Card Issuer &amp; Contract
              </span>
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
                  setActivePresetId("");
                  setPrefilledFields((prev) => {
                    const next = new Set(prev);
                    next.delete("product_id");
                    return next;
                  });
                }}
                className={fieldInputClass("product_id")}
              >
                {products.length === 0 ? (
                  <option value="">No registered products found</option>
                ) : (
                  products.map((p) => (
                    <option key={p.product_id} value={p.product_id}>
                      {p.issuer} — {p.product_name}
                      {p.variant ? ` (${p.variant})` : ""} [{p.verified_rule_count} rules]
                    </option>
                  ))
                )}
              </select>
            </label>

            {/* 2. Charge Type */}
            <label className="block text-xs">
              <span className="font-medium text-[var(--ink-secondary)]">Category</span>
              <select
                aria-label="Charge Type"
                value={form.charge_type}
                onChange={(e) => updateField("charge_type", e.target.value as ChargeType)}
                className={fieldInputClass("charge_type")}
              >
                {CHARGE_TYPES.map((ct) => (
                  <option key={ct.value} value={ct.value}>
                    {ct.label}
                  </option>
                ))}
              </select>
              <span className="mt-1 block text-[11px] text-[var(--ink-muted)]">
                {CHARGE_TYPES.find((c) => c.value === form.charge_type)?.hint}
              </span>
            </label>

            {/* 3. Reported Amount & Assessment Date */}
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block text-xs">
                <span className="font-medium text-[var(--ink-secondary)]">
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
                  className={fieldInputClass("reported_amount_inr", "mono tabular-nums")}
                />
              </label>

              <label className="block text-xs">
                <span className="font-medium text-[var(--ink-secondary)]">Assessment Date</span>
                <input
                  type="date"
                  value={form.fee_assessment_date}
                  onChange={(e) => updateField("fee_assessment_date", e.target.value)}
                  className={fieldInputClass("fee_assessment_date", "mono tabular-nums")}
                />
              </label>
            </div>

            {/* Tax Basis Toggle */}
            {!isBenefitForm && (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] px-3 py-2 text-xs">
                <span className="text-[var(--ink-secondary)]">Tax basis</span>
                <div className="inline-flex rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-0.5">
                  <button
                    type="button"
                    onClick={() => updateField("tax_included", true)}
                    className={`rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                      form.tax_included
                        ? "cta-primary"
                        : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
                    }`}
                  >
                    Tax Included (GST)
                  </button>
                  <button
                    type="button"
                    onClick={() => updateField("tax_included", false)}
                    className={`rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                      !form.tax_included
                        ? "cta-primary"
                        : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
                    }`}
                  >
                    Tax Excluded (Base)
                  </button>
                </div>
              </div>
            )}

            {/* Dynamic Charge-Type Specific Inputs */}
            <div className="space-y-2.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3">
              <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                {CHARGE_TYPES.find((c) => c.value === form.charge_type)?.label} Parameters
              </div>

              {form.charge_type === "late_payment_fee" && (
                <>
                  <div className="grid gap-2.5 sm:grid-cols-2">
                    <label className="block text-xs">
                      <span className="text-[var(--ink-secondary)]">Statement Balance (INR)</span>
                      <input
                        type="text"
                        inputMode="decimal"
                        placeholder="e.g. 12500.00"
                        value={form.outstanding_balance_inr}
                        onChange={(e) => updateField("outstanding_balance_inr", e.target.value)}
                        className={fieldInputClass("outstanding_balance_inr", "mono tabular-nums")}
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="text-[var(--ink-secondary)]">Payment Made (INR)</span>
                      <input
                        type="text"
                        inputMode="decimal"
                        placeholder="e.g. 0.00"
                        value={form.payment_amount_inr}
                        onChange={(e) => updateField("payment_amount_inr", e.target.value)}
                        className={`${INPUT_CLASS} mono tabular-nums`}
                      />
                    </label>
                  </div>
                  <div className="grid gap-2.5 sm:grid-cols-3">
                    <label className="block text-xs">
                      <span className="text-[var(--ink-secondary)]">Statement Date</span>
                      <input
                        type="date"
                        value={form.statement_date}
                        onChange={(e) => updateField("statement_date", e.target.value)}
                        className={fieldInputClass("statement_date", "mono tabular-nums")}
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="text-[var(--ink-secondary)]">Due Date</span>
                      <input
                        type="date"
                        value={form.payment_due_date}
                        onChange={(e) => updateField("payment_due_date", e.target.value)}
                        className={fieldInputClass("payment_due_date", "mono tabular-nums")}
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="text-[var(--ink-secondary)]">Credit Date</span>
                      <input
                        type="date"
                        value={form.payment_credit_date}
                        onChange={(e) => updateField("payment_credit_date", e.target.value)}
                        className={`${INPUT_CLASS} mono tabular-nums`}
                      />
                    </label>
                  </div>
                  <div className="grid gap-2.5 sm:grid-cols-2">
                    <label className="block text-xs">
                      <span className="text-[var(--ink-secondary)]">
                        Minimum Due (INR, optional)
                      </span>
                      <input
                        type="text"
                        inputMode="decimal"
                        placeholder="e.g. 625.00"
                        value={form.minimum_amount_due_inr}
                        onChange={(e) => updateField("minimum_amount_due_inr", e.target.value)}
                        className={`${INPUT_CLASS} mono tabular-nums`}
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="text-[var(--ink-secondary)]">Missed Cycles</span>
                      <input
                        type="number"
                        min={1}
                        max={24}
                        value={form.missed_payment_cycles}
                        onChange={(e) => updateField("missed_payment_cycles", e.target.value)}
                        className={`${INPUT_CLASS} mono tabular-nums`}
                      />
                    </label>
                  </div>
                </>
              )}

              {form.charge_type === "joining_fee" && (
                <div className="grid gap-2.5 sm:grid-cols-2">
                  <label className="block text-xs">
                    <span className="text-[var(--ink-secondary)]">Reversal Window Spend (INR)</span>
                    <input
                      type="text"
                      inputMode="decimal"
                      placeholder="e.g. 30000.00"
                      value={form.spend_within_window_inr}
                      onChange={(e) => updateField("spend_within_window_inr", e.target.value)}
                      className={`${INPUT_CLASS} mono tabular-nums`}
                    />
                  </label>
                  <label className="block text-xs">
                    <span className="text-[var(--ink-secondary)]">Days Since Issuance</span>
                    <input
                      type="number"
                      min={0}
                      max={365}
                      placeholder="e.g. 60"
                      value={form.days_since_issuance}
                      onChange={(e) => updateField("days_since_issuance", e.target.value)}
                      className={`${INPUT_CLASS} mono tabular-nums`}
                    />
                  </label>
                </div>
              )}

              {(form.charge_type === "renewal_fee" ||
                form.charge_type === "annual_fee_waiver") && (
                <div className="grid gap-2.5 sm:grid-cols-2">
                  <label className="block text-xs">
                    <span className="text-[var(--ink-secondary)]">Annual Spend (INR)</span>
                    <input
                      type="text"
                      inputMode="decimal"
                      placeholder="e.g. 225000.00"
                      value={form.annual_spend_inr}
                      onChange={(e) => updateField("annual_spend_inr", e.target.value)}
                      className={`${INPUT_CLASS} mono tabular-nums`}
                    />
                  </label>
                  <label className="block text-xs">
                    <span className="text-[var(--ink-secondary)]">Excluded Spend (INR)</span>
                    <input
                      type="text"
                      inputMode="decimal"
                      placeholder="e.g. 10000.00"
                      value={form.excluded_spend_inr}
                      onChange={(e) => updateField("excluded_spend_inr", e.target.value)}
                      className={`${INPUT_CLASS} mono tabular-nums`}
                    />
                  </label>
                </div>
              )}

              {form.charge_type === "forex_dcc_fee" && (
                <>
                  <label className="block text-xs">
                    <span className="text-[var(--ink-secondary)]">
                      Foreign Transaction Amount (INR)
                    </span>
                    <input
                      type="text"
                      inputMode="decimal"
                      placeholder="e.g. 50000.00"
                      value={form.transaction_amount_inr}
                      onChange={(e) => updateField("transaction_amount_inr", e.target.value)}
                      className={`${INPUT_CLASS} mono tabular-nums`}
                    />
                  </label>
                  <label className="inline-flex items-center gap-2 text-xs text-[var(--ink-secondary)]">
                    <input
                      type="checkbox"
                      checked={form.is_dcc_transaction}
                      onChange={(e) => updateField("is_dcc_transaction", e.target.checked)}
                    />
                    Dynamic Currency Conversion (DCC)
                  </label>
                </>
              )}

              {form.charge_type === "cash_advance_fee" && (
                <label className="block text-xs">
                  <span className="text-[var(--ink-secondary)]">Cash Withdrawal Amount (INR)</span>
                  <input
                    type="text"
                    inputMode="decimal"
                    placeholder="e.g. 10000.00"
                    value={form.transaction_amount_inr}
                    onChange={(e) => updateField("transaction_amount_inr", e.target.value)}
                    className={`${INPUT_CLASS} mono tabular-nums`}
                  />
                </label>
              )}

              {form.charge_type === "cashback_cap_exclusion" && (
                <div className="space-y-2.5">
                  <div className="grid gap-2.5 sm:grid-cols-2">
                    <label className="block text-xs">
                      <span className="text-[var(--ink-secondary)]">Transaction Spend (INR)</span>
                      <input
                        type="text"
                        inputMode="decimal"
                        placeholder="e.g. 25000.00"
                        value={form.transaction_amount_inr}
                        onChange={(e) => updateField("transaction_amount_inr", e.target.value)}
                        className={`${INPUT_CLASS} mono tabular-nums`}
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="text-[var(--ink-secondary)]">Merchant Category</span>
                      <input
                        type="text"
                        placeholder="e.g. online, fuel, rent"
                        value={form.transaction_category}
                        onChange={(e) => updateField("transaction_category", e.target.value)}
                        className={INPUT_CLASS}
                      />
                    </label>
                  </div>
                  <label className="block text-xs">
                    <span className="text-[var(--ink-secondary)]">
                      Prior Cycle Cashback Credited (INR)
                    </span>
                    <input
                      type="text"
                      inputMode="decimal"
                      placeholder="e.g. 0.00"
                      value={form.prior_period_cashback_inr}
                      onChange={(e) => updateField("prior_period_cashback_inr", e.target.value)}
                      className={`${INPUT_CLASS} mono tabular-nums`}
                    />
                  </label>
                </div>
              )}

              {form.charge_type === "interest_revolving_charge" && (
                <div className="space-y-2.5">
                  <div className="grid gap-2.5 sm:grid-cols-2">
                    <label className="block text-xs">
                      <span className="text-[var(--ink-secondary)]">Revolving Balance (INR)</span>
                      <input
                        type="text"
                        inputMode="decimal"
                        placeholder="e.g. 30000.00"
                        value={form.outstanding_balance_inr}
                        onChange={(e) => updateField("outstanding_balance_inr", e.target.value)}
                        className={`${INPUT_CLASS} mono tabular-nums`}
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="text-[var(--ink-secondary)]">Days Revolved</span>
                      <input
                        type="number"
                        min={1}
                        max={365}
                        placeholder="e.g. 30"
                        value={form.revolving_days}
                        onChange={(e) => updateField("revolving_days", e.target.value)}
                        className={`${INPUT_CLASS} mono tabular-nums`}
                      />
                    </label>
                  </div>
                  <label className="block text-xs">
                    <span className="text-[var(--ink-secondary)]">
                      Previous Statement Paid in Full?
                    </span>
                    <select
                      value={form.previous_cycle_paid_in_full}
                      onChange={(e) => updateField("previous_cycle_paid_in_full", e.target.value)}
                      className={INPUT_CLASS}
                    >
                      <option value="no">No — Revolving Balance</option>
                      <option value="yes">Yes — Paid in Full</option>
                      <option value="unknown">Unknown</option>
                    </select>
                  </label>
                  <label className="inline-flex items-center gap-2 text-xs text-[var(--ink-secondary)]">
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
                    Interest compounded on unpaid taxes / penalties
                  </label>
                </div>
              )}
            </div>

            {/* Optional Gemini 4 Carbon Synthesis */}
            <label className="flex items-start gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] px-3 py-2 text-xs">
              <input
                type="checkbox"
                checked={form.include_carbon_synthesis}
                onChange={(e) => updateField("include_carbon_synthesis", e.target.checked)}
                className="mt-0.5"
              />
              <div className="min-w-0">
                <span className="inline-flex items-center gap-1 font-medium text-[var(--ink-primary)]">
                  <Sparkles className="h-3 w-3 text-[var(--ink-secondary)]" />
                  Include Gemini 4 Carbon Synthesis
                </span>
                <span className="block text-[11px] text-[var(--ink-muted)]">
                  Optional plain-language briefing (~12s); Decimal math is never altered.
                </span>
              </div>
            </label>

            {/* Primary High-Contrast Inverted CTA */}
            <button
              type="submit"
              disabled={busy || piiWarning || !form.product_id}
              className="cta-primary flex w-full items-center justify-center gap-2 rounded-md px-4 py-2 text-xs font-semibold transition-colors disabled:opacity-40"
            >
              <Calculator className="h-3.5 w-3.5" />
              {busy ? "Running Forensic Audit…" : "Run Forensic Audit"}
            </button>

            {/* Subtle 1-Line Privacy Caption */}
            <p className="text-center text-[11px] text-[var(--ink-muted)]">
              No PAN, CVV, OTP, or bank logins required. Technical verification — not legal advice.
            </p>
          </form>
        </Panel>

        {/* Right (60%): Forensic Verdict & Evidence Panel */}
        <div className="min-w-0 space-y-4">
          {busy && <div className="top-loading-bar rounded-full no-print" aria-hidden="true" />}

          {!result ? (
            <Panel title="Forensic Verdict & Evidence">
              <div className="space-y-4 py-1">
                {/* Interactive 3D Non-Identifying Contract Pass */}
                <Contract3DPass product={selectedProduct} />

                <p className="text-xs text-[var(--ink-secondary)]">
                  Select a verified case in the toolbar above or configure non-identifying parameters
                  on the left to run a deterministic audit against official bank PDFs.
                </p>

                <ol className="grid gap-3 sm:grid-cols-3">
                  <li className="min-w-0">
                    <Tilt3DCard
                      maxTilt={4}
                      liftPx={2}
                      className="h-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5 hover:border-[var(--border-strong)]"
                    >
                      <div className="flex items-center gap-2 text-xs font-medium text-[var(--ink-primary)]">
                        <span className="flex h-5 w-5 items-center justify-center rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] mono text-[10px]">
                          1
                        </span>
                        <FileSearch className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                      </div>
                      <p className="mt-2.5 text-xs font-medium text-[var(--ink-primary)]">
                        Pick a verified case or upload an official MITC PDF
                      </p>
                      <p className="mt-1 text-[11px] text-[var(--ink-muted)]">
                        Matches exact issuer, card variant, and effective revision window.
                      </p>
                    </Tilt3DCard>
                  </li>
                  <li className="min-w-0">
                    <Tilt3DCard
                      maxTilt={4}
                      liftPx={2}
                      className="h-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5 hover:border-[var(--border-strong)]"
                    >
                      <div className="flex items-center gap-2 text-xs font-medium text-[var(--ink-primary)]">
                        <span className="flex h-5 w-5 items-center justify-center rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] mono text-[10px]">
                          2
                        </span>
                        <Calculator className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                      </div>
                      <p className="mt-2.5 text-xs font-medium text-[var(--ink-primary)]">
                        Inspect exact Decimal math
                      </p>
                      <p className="mt-1 text-[11px] text-[var(--ink-muted)]">
                        Zero floating-point drift; strict abstention when historical terms are
                        missing.
                      </p>
                    </Tilt3DCard>
                  </li>
                  <li className="min-w-0">
                    <Tilt3DCard
                      maxTilt={4}
                      liftPx={2}
                      className="h-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5 hover:border-[var(--border-strong)]"
                    >
                      <div className="flex items-center gap-2 text-xs font-medium text-[var(--ink-primary)]">
                        <span className="flex h-5 w-5 items-center justify-center rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] mono text-[10px]">
                          3
                        </span>
                        <Crop className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                      </div>
                      <p className="mt-2.5 text-xs font-medium text-[var(--ink-primary)]">
                        Verify against cropped PDF pixels
                      </p>
                      <p className="mt-1 text-[11px] text-[var(--ink-muted)]">
                        PyMuPDF bounding-box crops link every figure directly to the source
                        schedule.
                      </p>
                    </Tilt3DCard>
                  </li>
                </ol>
              </div>
            </Panel>
          ) : (
            <div key={result.verification_id} className="space-y-4">
              {result.is_hypothetical_simulation && <HypotheticalBanner />}

              {/* 1. Top Verdict Strip */}
              <div className="animate-stagger-1">
                <Panel
                  title={
                    isBenefitResult
                      ? "Cashback / Benefit Verdict"
                      : "Contractual Charge Verdict"
                  }
                  subtitle={result.abstention_or_status_reason}
                  actions={<FindingStatusBadge status={result.finding_status} />}
                >
                  <div className="grid gap-3 sm:grid-cols-3">
                    <Tilt3DCard
                      maxTilt={3.5}
                      liftPx={2}
                      className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] p-3.5"
                    >
                      <div className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                        {isBenefitResult
                          ? "Credited Cashback / Benefit"
                          : "Billed / Reported Charge"}
                      </div>
                      <div className="mt-1.5 mono text-2xl font-semibold text-[var(--ink-primary)] tabular-nums">
                        {formatInr(result.reported_charge_inr)}
                      </div>
                      <div className="mt-1 text-[11px] text-[var(--ink-muted)]">
                        {isBenefitResult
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
                        {isBenefitResult
                          ? "Expected Cashback / Benefit"
                          : "Expected Contractual Charge"}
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
                        {isBenefitResult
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
                        {isBenefitResult
                          ? "Cashback / Benefit Difference"
                          : "Exact Monetary Difference"}
                      </div>
                      <div
                        style={{ color: diffColor }}
                        className="mt-1.5 mono text-2xl font-semibold tabular-nums"
                      >
                        {formatInr(result.monetary_difference_inr, true)}
                      </div>
                      <div className="mt-1 mono text-[11px] text-[var(--ink-muted)]">
                        {isBenefitResult ? "Credited − Expected" : "Reported − Expected"}
                      </div>
                    </Tilt3DCard>
                  </div>

                  {/* Compact Forensic Attributes Strip */}
                  <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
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
                      tone="neutral"
                    />
                  </div>

                  {/* Governing Contract Version Line / Compact 3D Pass */}
                  {result.applicable_contract_version ? (
                    <div className="mt-3 space-y-2">
                      <Contract3DPass
                        product={selectedProduct}
                        contractVersion={result.applicable_contract_version}
                        compact
                      />
                      <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] px-3 py-2 text-xs">
                        <div className="flex min-w-0 flex-wrap items-center gap-2">
                          <Badge tone={versionMatched ? "emerald" : "amber"}>
                            {versionMatched
                              ? result.applicable_contract_version.document_kind
                              : formatHumanLabel(result.version_match_status)}
                          </Badge>
                          <span className="truncate mono text-[11px] text-[var(--ink-muted)] tabular-nums">
                            {shortHash(result.applicable_contract_version.document_sha256, 12)}
                          </span>
                        </div>
                        <div className="flex flex-wrap items-center gap-2 no-print">
                          <button
                            type="button"
                            disabled={dossierBusy}
                            onClick={() => void handleDownloadDossierPdf()}
                            className="cta-primary inline-flex shrink-0 items-center gap-1.5 rounded-md px-2.5 py-1 text-[11px] font-semibold transition-colors disabled:opacity-40"
                          >
                            <FileDown className="h-3.5 w-3.5" />
                            {dossierBusy
                              ? "Generating PDF Dossier…"
                              : "Download Evidence Dossier (PDF)"}
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              onJumpToEvidence({
                                documentId: result.applicable_contract_version!.document_id,
                                pageNumber: result.evidence_references[0]?.page_number ?? 1,
                              })
                            }
                            className="inline-flex shrink-0 items-center gap-1 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2 py-1 text-[11px] font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
                          >
                            Evidence Explorer
                            <ArrowUpRight className="h-3 w-3" />
                          </button>
                        </div>
                      </div>
                    </div>
                  ) : (
                    <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] px-3 py-2 text-xs">
                      <div className="flex min-w-0 flex-wrap items-center gap-2">
                        <Badge tone="amber">
                          {formatHumanLabel(result.version_match_status)}
                        </Badge>
                        <span
                          style={{ color: "var(--sem-amber-ink)" }}
                          className="text-[11px]"
                        >
                          {result.abstention_or_status_reason}
                        </span>
                      </div>
                      <button
                        type="button"
                        disabled={dossierBusy}
                        onClick={() => void handleDownloadDossierPdf()}
                        className="cta-primary inline-flex shrink-0 items-center gap-1.5 rounded-md px-2.5 py-1 text-[11px] font-semibold transition-colors disabled:opacity-40 no-print"
                      >
                        <FileDown className="h-3.5 w-3.5" />
                        {dossierBusy
                          ? "Generating PDF Dossier…"
                          : "Download Evidence Dossier (PDF)"}
                      </button>
                    </div>
                  )}

                  {dossierError && (
                    <div className="mt-3">
                      <ErrorAlert
                        message={`Dossier PDF export failed: ${dossierError}`}
                        onDismiss={() => setDossierError(null)}
                      />
                    </div>
                  )}
                </Panel>
              </div>

              {/* 2. Document Exhibit Card (White-Matted PyMuPDF Cropped PNGs) */}
              {result.evidence_references.length > 0 && (
                <div className="animate-stagger-2">
                  <Panel
                    title={
                      <span className="inline-flex items-center gap-2">
                        <BookOpen className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                        Document Exhibit ({result.evidence_references.length})
                      </span>
                    }
                    subtitle="Cropped PDF pixels rendered directly from the registered official schedule"
                  >
                    <div className="space-y-3">
                      {result.evidence_references.map((ref, idx) => {
                        const cropSrc =
                          ref.crop_image_url ??
                          getPageCropUrl(ref.document_id, ref.page_number, {
                            bbox: ref.quote_bbox,
                            quote: ref.source_quote,
                          });
                        const officialUrl =
                          ref.source_url ?? result.applicable_contract_version?.source_url;
                        return (
                          <div key={`${ref.evidence_id}-${idx}`} className="space-y-2 text-xs">
                            <CroppedEvidenceImage
                              src={cropSrc}
                              alt={`Cropped PDF evidence snippet from page ${ref.page_number}`}
                              pageNumber={ref.page_number}
                              bbox={ref.quote_bbox}
                              sha256={
                                ref.document_sha256 ??
                                result.applicable_contract_version?.document_sha256
                              }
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
                  </Panel>
                </div>
              )}

              {/* 3. Conflict Badge & Side-by-Side Exhibit */}
              {result.conflicting_clauses && result.conflicting_clauses.length > 0 && (
                <div className="animate-stagger-3">
                  <ConflictingClausesAlert
                    conflicts={result.conflicting_clauses}
                    documentId={result.applicable_contract_version?.document_id}
                    abstained={result.finding_status === "insufficient_evidence"}
                    onJumpToEvidence={onJumpToEvidence}
                  />
                </div>
              )}

              {/* Missing Information Checklist (Distinct from Discrepancies) */}
              {result.missing_information.length > 0 && (
                <div className="animate-stagger-3">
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

              {/* 4. Collapsible 3-Tab Compiler & Execution Inspector */}
              <div className="animate-stagger-4">
                <ExecutionTransparencyInspector
                  calculationSteps={result.calculation_steps}
                  compiledRuleSchema={
                    result.compiled_rule_schema ?? result.applicable_rule_parameters ?? null
                  }
                  rawExtractedRuleJson={result.raw_extracted_rule_json ?? null}
                  roundingPolicyText={result.rounding_policy.currency_unit_policy}
                />
              </div>

              {/* Curated RBI Regulatory Findings */}
              {result.regulatory_findings.length > 0 && (
                <Panel
                  title={
                    <span className="inline-flex items-center gap-2">
                      <Scale className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                      Curated RBI Regulatory Findings ({result.regulatory_findings.length})
                    </span>
                  }
                  subtitle="Qualified checks against RBI Master Direction paragraphs — not legal advice"
                >
                  <div className="space-y-2.5">
                    {result.regulatory_findings.map((rf) => (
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
                          {rf.rationale}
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
                </Panel>
              )}

              {/* Optional Gemini 4 Carbon Synthesis */}
              {(result.carbon_synthesis || result.carbon_synthesis_error) && (
                <Panel
                  title={
                    <span className="inline-flex items-center gap-2">
                      <Sparkles className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
                      Gemini 4 Carbon Synthesis
                    </span>
                  }
                  subtitle={
                    result.carbon_synthesis
                      ? `${result.carbon_synthesis.model_id} · Deterministic numbers preserved unmodified`
                      : undefined
                  }
                >
                  {result.carbon_synthesis_error && !result.carbon_synthesis ? (
                    <ErrorAlert
                      message={`Carbon synthesis unavailable (${result.carbon_synthesis_error}). Deterministic figures above are unaffected.`}
                    />
                  ) : result.carbon_synthesis ? (
                    <div className="space-y-3 text-xs">
                      <p className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3 leading-relaxed text-[var(--ink-primary)]">
                        {result.carbon_synthesis.plain_language_assessment}
                      </p>
                      {result.carbon_synthesis.reasons.length > 0 && (
                        <div>
                          <h4 className="font-medium text-[var(--ink-primary)]">Key Reasons</h4>
                          <ul className="mt-1 list-disc space-y-1 pl-5 text-[var(--ink-secondary)]">
                            {result.carbon_synthesis.reasons.map((r, i) => (
                              <li key={i}>{r}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {result.carbon_synthesis.relevant_exceptions.length > 0 && (
                        <div>
                          <h4 className="font-medium text-[var(--ink-primary)]">
                            Exceptions &amp; Nuances
                          </h4>
                          <ul className="mt-1 list-disc space-y-1 pl-5 text-[var(--ink-secondary)]">
                            {result.carbon_synthesis.relevant_exceptions.map((ex, i) => (
                              <li key={i}>{ex}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {result.carbon_synthesis.missing_evidence.length > 0 && (
                        <div>
                          <h4
                            style={{ color: "var(--sem-amber-ink)" }}
                            className="font-medium"
                          >
                            Missing Evidence
                          </h4>
                          <ul className="mt-1 list-disc space-y-1 pl-5 text-[var(--ink-secondary)]">
                            {result.carbon_synthesis.missing_evidence.map((me, i) => (
                              <li key={i}>{me}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {result.carbon_synthesis.suggested_clarification_questions.length > 0 && (
                        <div>
                          <h4 className="font-medium text-[var(--ink-primary)]">
                            Suggested Clarification Questions
                          </h4>
                          <ul className="mt-1 list-disc space-y-1 pl-5 text-[var(--ink-secondary)]">
                            {result.carbon_synthesis.suggested_clarification_questions.map(
                              (q, i) => (
                                <li key={i}>{q}</li>
                              ),
                            )}
                          </ul>
                        </div>
                      )}
                      <p className="border-t border-[var(--border-hairline)] pt-2 text-[11px] text-[var(--ink-muted)]">
                        {result.carbon_synthesis.disclaimer}
                      </p>
                    </div>
                  ) : null}
                </Panel>
              )}

              {/* Export & Clarification Panel */}
              <ExportPanel result={result} />

              <p className="text-[11px] text-[var(--ink-muted)]">{result.disclaimer}</p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
