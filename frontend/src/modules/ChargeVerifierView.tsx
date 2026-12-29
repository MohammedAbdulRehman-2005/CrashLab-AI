import {
  type DragEvent,
  type FormEvent,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  Calculator,
  CreditCard,
  Crop,
  FileSearch,
  FileUp,
  ImagePlus,
  MessageSquareText,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  X,
} from "lucide-react";
import {
  exportForensicDossierPdf,
  parseChargeIntake,
  verifyCharge,
} from "../api";
import type {
  BinLookupResponse,
  CardType,
  ChargeType,
  ChargeVerificationRequest,
  ChargeVerificationResponse,
  ChargeVerifierPreset,
  CompilationReport,
  DocumentRecord,
  EvidenceJumpTarget,
  IntakeParseResponse,
  ProductCatalogEntry,
} from "../types";
import { Badge, ErrorAlert, Panel } from "../components/ui";
import { BankPdfUploadModal } from "../components/BankPdfUploadModal";
import {
  CardBinAndUploadBar,
  formatBinBadgeLabel,
} from "../components/CardBinAndUploadBar";
import { Contract3DPass, Tilt3DCard } from "../components/Motion3D";
import { VerdictWorkspace } from "../components/VerdictWorkspace";
import { containsLikelyCardNumber } from "../utils/format";

interface Props {
  products: ProductCatalogEntry[];
  presets: ChargeVerifierPreset[];
  reports?: CompilationReport[];
  onJumpToEvidence: (target: EvidenceJumpTarget) => void;
  onRefreshCatalog?: () => Promise<void>;
}

type InputMode = "sms" | "manual" | "bin";

const CHARGE_TYPES: Array<{
  value: ChargeType;
  label: string;
  hint: string;
  cardTypes: CardType[];
}> = [
  {
    value: "late_payment_fee",
    label: "Late Payment Fee",
    hint: "Slab boundary, due date, credit date, MAD & RBI 3-day grace check",
    cardTypes: ["credit"],
  },
  {
    value: "joining_fee",
    label: "Joining Fee",
    hint: "First-year fee & spend-based reversal window",
    cardTypes: ["credit"],
  },
  {
    value: "renewal_fee",
    label: "Renewal / Annual Fee",
    hint: "Subsequent-year annual charge & spend waiver eligibility",
    cardTypes: ["credit"],
  },
  {
    value: "annual_fee_waiver",
    label: "Annual Fee Waiver",
    hint: "Qualifying annual spend vs threshold & excluded categories",
    cardTypes: ["credit"],
  },
  {
    value: "forex_dcc_fee",
    label: "Forex / DCC Markup Fee",
    hint: "Foreign currency markup & Dynamic Currency Conversion (Credit & Debit)",
    cardTypes: ["credit", "debit"],
  },
  {
    value: "cash_advance_fee",
    label: "Cash Advance Fee",
    hint: "ATM cash withdrawal percentage & min/max fee floor",
    cardTypes: ["credit"],
  },
  {
    value: "cashback_cap_exclusion",
    label: "Cashback Cap / Exclusion",
    hint: "Merchant category eligibility, rate & periodic cap verification",
    cardTypes: ["credit"],
  },
  {
    value: "interest_revolving_charge",
    label: "Interest / Revolving Charge",
    hint: "Finance charge verification where methodology & inputs suffice",
    cardTypes: ["credit"],
  },
  {
    value: "debit_amc",
    label: "Debit Annual Maintenance (AMC)",
    hint: "Debit card annual / issuance fee & spend or MAB waiver check",
    cardTypes: ["debit"],
  },
  {
    value: "atm_withdrawal_fee",
    label: "ATM Withdrawal Fee",
    hint: "Free monthly ATM count, own/other bank & metro/non-metro slab check",
    cardTypes: ["debit"],
  },
  {
    value: "card_replacement_fee",
    label: "Card Replacement Fee",
    hint: "Physical debit card re-issuance / replacement fee + GST",
    cardTypes: ["debit"],
  },
];

interface FormState {
  product_id: string;
  document_id: string;
  variant: string;
  gst_rate_percent: string;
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
  monthly_atm_tx_count: string;
  atm_network_scope: "any" | "own_bank" | "other_bank" | "international";
  location_tier: "any" | "metro" | "non_metro";
  monthly_average_balance_inr: string;
  include_carbon_synthesis: boolean;
  is_hypothetical_simulation: boolean;
}

const DEFAULT_FORM: FormState = {
  product_id: "",
  document_id: "",
  variant: "",
  gst_rate_percent: "",
  charge_type: "late_payment_fee",
  reported_amount_inr: "",
  tax_included: true,
  fee_assessment_date: "2026-08-15",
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
  monthly_atm_tx_count: "",
  atm_network_scope: "other_bank",
  location_tier: "metro",
  monthly_average_balance_inr: "",
  include_carbon_synthesis: true,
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
  pick("HDFC Late Fee Slab", (p) => p.preset_id.includes("hdfc_mitc_late_fee"));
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

export function ChargeVerifierView({
  products,
  presets,
  reports = [],
  onJumpToEvidence,
  onRefreshCatalog,
}: Props) {
  const [inputMode, setInputMode] = useState<InputMode>("sms");
  const [form, setForm] = useState<FormState>(DEFAULT_FORM);
  const [cardTypeFilter, setCardTypeFilter] = useState<"all" | CardType>("all");
  const [identifiedBin, setIdentifiedBin] = useState<BinLookupResponse | null>(null);
  const [pendingUploadedDocId, setPendingUploadedDocId] = useState<string | null>(null);
  const [activePresetId, setActivePresetId] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ChargeVerificationResponse | null>(null);

  // Modal state for "Bank not listed? Upload PDF"
  const [uploadModalOpen, setUploadModalOpen] = useState(false);
  const [uploadModalPrefill, setUploadModalPrefill] = useState<{
    issuer?: string;
    product?: string;
    cardType?: CardType;
  }>({});

  // Multimodal Redacted Intake state
  const [intakeText, setIntakeText] = useState("");
  const [intakeFile, setIntakeFile] = useState<File | null>(null);
  const [intakeDragging, setIntakeDragging] = useState(false);
  const [intakeBusy, setIntakeBusy] = useState(false);
  const [intakeError, setIntakeError] = useState<string | null>(null);
  const [intakeResult, setIntakeResult] = useState<IntakeParseResponse | null>(null);
  const [prefilledFields, setPrefilledFields] = useState<Set<string>>(new Set());
  const intakeFileRef = useRef<HTMLInputElement | null>(null);

  // Forensic Dossier PDF export state
  const [dossierBusy, setDossierBusy] = useState(false);
  const [dossierError, setDossierError] = useState<string | null>(null);

  const quickChips = useMemo(() => buildQuickChips(presets), [presets]);

  const visibleProducts = useMemo(() => {
    if (cardTypeFilter === "all") return products;
    return products.filter((p) => (p.card_type ?? "credit") === cardTypeFilter);
  }, [products, cardTypeFilter]);

  const selectedProduct = useMemo(
    () =>
      products.find((p) => p.product_id === form.product_id) ??
      visibleProducts[0] ??
      products[0] ??
      null,
    [products, visibleProducts, form.product_id],
  );

  const activeCardType: CardType =
    selectedProduct?.card_type ?? (cardTypeFilter === "debit" ? "debit" : "credit");

  const visibleChargeTypes = useMemo(
    () => CHARGE_TYPES.filter((ct) => ct.cardTypes.includes(activeCardType)),
    [activeCardType],
  );

  const selectedReport = useMemo(() => {
    if (!selectedProduct || reports.length === 0) return null;
    if (selectedProduct.latest_report_id) {
      const exact = reports.find((r) => r.report_id === selectedProduct.latest_report_id);
      if (exact) return exact;
    }
    return reports.find((r) => r.document_id === selectedProduct.latest_document_id) ?? null;
  }, [selectedProduct, reports]);

  const availableRuleVariants = useMemo(() => {
    if (!selectedProduct || selectedProduct.variant || !selectedReport) return [];
    const ruleTypeMap: Record<ChargeType, string> = {
      joining_fee: "joining_fee",
      renewal_fee: "renewal_fee",
      annual_fee_waiver: "annual_fee_waiver",
      late_payment_fee: "late_fee_slab",
      forex_dcc_fee: "foreign_transaction_fee",
      cash_advance_fee: "cash_advance_charge",
      cashback_cap_exclusion: "cashback_limit",
      interest_revolving_charge: "interest_rate",
      debit_amc: "debit_amc",
      atm_withdrawal_fee: "atm_withdrawal_fee",
      card_replacement_fee: "card_replacement_fee",
    };
    const targetRuleType = ruleTypeMap[form.charge_type];
    const variants = new Set<string>();
    for (const vr of selectedReport.rules) {
      if (
        vr.verification_status === "verified_textual_structural" &&
        vr.rule &&
        vr.rule.rule_type === targetRuleType &&
        vr.rule.variant
      ) {
        variants.add(vr.rule.variant);
      }
    }
    return Array.from(variants).sort((a, b) => a.localeCompare(b));
  }, [selectedProduct, selectedReport, form.charge_type]);

  const hasVerifiedTaxRule = useMemo(() => {
    if (!selectedReport) return true;
    return selectedReport.rules.some(
      (vr) =>
        vr.verification_status === "verified_textual_structural" &&
        vr.rule?.rule_type === "tax_rule",
    );
  }, [selectedReport]);

  // Auto-select initial product (prefer verified contract with established effective date & richest rules)
  useEffect(() => {
    if (!form.product_id && products.length > 0) {
      const ranked = [...products].sort((a, b) => {
        const scoreA =
          (a.has_verified_rules ? 1000 : 0) +
          (a.latest_effective_from ? 500 : 0) +
          a.verified_rule_count;
        const scoreB =
          (b.has_verified_rules ? 1000 : 0) +
          (b.latest_effective_from ? 500 : 0) +
          b.verified_rule_count;
        return scoreB - scoreA;
      });
      const preferred = ranked[0];
      setForm((prev) => ({
        ...prev,
        product_id: preferred.product_id,
        fee_assessment_date: preferred.latest_effective_from ?? prev.fee_assessment_date,
      }));
    }
  }, [products, form.product_id]);

  // Select newly uploaded & compiled document once catalog refreshes
  useEffect(() => {
    if (!pendingUploadedDocId || products.length === 0) return;
    const match = products.find((p) => p.latest_document_id === pendingUploadedDocId);
    if (match) {
      const cType = match.card_type ?? "credit";
      setCardTypeFilter(cType);
      setForm((prev) => ({
        ...prev,
        product_id: match.product_id,
        document_id: match.latest_document_id,
        charge_type:
          cType === "debit" &&
          !CHARGE_TYPES.find((c) => c.value === prev.charge_type)?.cardTypes.includes("debit")
            ? "debit_amc"
            : prev.charge_type,
        fee_assessment_date: match.latest_effective_from ?? prev.fee_assessment_date,
      }));
      setInputMode("manual");
      setPendingUploadedDocId(null);
    }
  }, [pendingUploadedDocId, products]);

  // Keep charge_type compatible when switching between Credit and Debit products
  useEffect(() => {
    if (visibleChargeTypes.length === 0) return;
    if (!visibleChargeTypes.some((c) => c.value === form.charge_type)) {
      setForm((prev) => ({
        ...prev,
        charge_type: visibleChargeTypes[0].value,
      }));
    }
  }, [visibleChargeTypes, form.charge_type]);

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

  function openUploadModal(prefill?: {
    issuer?: string;
    product?: string;
    cardType?: CardType;
  }) {
    setUploadModalPrefill(prefill ?? {});
    setUploadModalOpen(true);
  }

  function handleCardTypeFilterChange(nextFilter: "all" | CardType) {
    setCardTypeFilter(nextFilter);
    setActivePresetId("");
    if (nextFilter === "all") return;
    const filtered = products.filter((p) => (p.card_type ?? "credit") === nextFilter);
    if (filtered.length > 0 && !filtered.some((p) => p.product_id === form.product_id)) {
      const first = filtered.find((p) => p.has_verified_rules) ?? filtered[0];
      setForm((prev) => ({
        ...prev,
        product_id: first.product_id,
        document_id: "",
        charge_type:
          nextFilter === "debit"
            ? "debit_amc"
            : CHARGE_TYPES.find((c) => c.value === prev.charge_type)?.cardTypes.includes("credit")
              ? prev.charge_type
              : "late_payment_fee",
        fee_assessment_date: first.latest_effective_from ?? prev.fee_assessment_date,
      }));
    }
  }

  function handleBinMatched(binRes: BinLookupResponse) {
    setIdentifiedBin(binRes);
    const detectedType: CardType | null = binRes.card_type;
    if (detectedType) {
      setCardTypeFilter(detectedType);
    }
    if (binRes.recommended_product_id) {
      const chosen =
        products.find((p) => p.product_id === binRes.recommended_product_id) ??
        binRes.matched_products[0];
      const nextVariant =
        !chosen?.variant && binRes.card_tier ? binRes.card_tier : "";
      setForm((prev) => ({
        ...prev,
        product_id: binRes.recommended_product_id!,
        document_id: binRes.recommended_document_id ?? "",
        variant: nextVariant,
        tax_included: true,
        gst_rate_percent: detectedType === "debit" ? "18" : "",
        charge_type:
          detectedType === "debit"
            ? "debit_amc"
            : CHARGE_TYPES.find((c) => c.value === prev.charge_type)?.cardTypes.includes("credit")
              ? prev.charge_type
              : "late_payment_fee",
        fee_assessment_date:
          chosen?.latest_effective_from &&
          (!prev.fee_assessment_date || prev.fee_assessment_date < chosen.latest_effective_from)
            ? chosen.latest_effective_from
            : prev.fee_assessment_date || "2026-08-15",
      }));
      setActivePresetId("");
    }
    setInputMode("manual");
  }

  function handleContractUploaded(doc: DocumentRecord) {
    setPendingUploadedDocId(doc.document_id);
    setInputMode("manual");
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
      const matchedProd = parsed.matched_product_id
        ? products.find((p) => p.product_id === parsed.matched_product_id)
        : null;
      if (matchedProd?.card_type) {
        setCardTypeFilter(matchedProd.card_type);
      }

      setForm((prev) => {
        const next: FormState = {
          ...prev,
          is_hypothetical_simulation: false,
          include_carbon_synthesis: true,
        };
        if (matchedProd) {
          next.product_id = matchedProd.product_id;
          next.document_id = parsed.matched_document_id ?? "";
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
    const matchedProd = products.find((p) => p.product_id === req.product_id);
    if (matchedProd?.card_type) {
      setCardTypeFilter(matchedProd.card_type);
    } else {
      setCardTypeFilter("all");
    }

    const nextForm: FormState = {
      ...DEFAULT_FORM,
      product_id: req.product_id || products[0]?.product_id || "",
      document_id: req.document_id ?? "",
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
      monthly_atm_tx_count:
        req.monthly_atm_tx_count != null ? String(req.monthly_atm_tx_count) : "",
      atm_network_scope: req.atm_network_scope ?? "other_bank",
      location_tier: req.location_tier ?? "metro",
      monthly_average_balance_inr: req.monthly_average_balance_inr ?? "",
      include_carbon_synthesis: true,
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

    if (state.document_id.trim()) {
      payload.document_id = state.document_id.trim();
    }
    if (state.variant.trim()) {
      payload.variant = state.variant.trim();
    }
    if (state.tax_included && state.gst_rate_percent.trim()) {
      payload.gst_rate_percent = state.gst_rate_percent.trim();
    }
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
      case "debit_amc":
        if (state.annual_spend_inr.trim()) {
          payload.annual_spend_inr = state.annual_spend_inr.trim();
        }
        if (state.monthly_average_balance_inr.trim()) {
          payload.monthly_average_balance_inr = state.monthly_average_balance_inr.trim();
        }
        break;
      case "atm_withdrawal_fee":
        if (state.monthly_atm_tx_count.trim()) {
          payload.monthly_atm_tx_count = Number(state.monthly_atm_tx_count);
        }
        payload.atm_network_scope = state.atm_network_scope;
        payload.location_tier = state.location_tier;
        if (state.transaction_amount_inr.trim()) {
          payload.transaction_amount_inr = state.transaction_amount_inr.trim();
        }
        break;
      case "card_replacement_fee":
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

  const isBenefitForm = form.charge_type === "cashback_cap_exclusion";
  const creditCount = products.filter((p) => (p.card_type ?? "credit") === "credit").length;
  const debitCount = products.filter((p) => p.card_type === "debit").length;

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

      {/* Above-the-Fold 40% Sticky Left / 60% Right Split Workspace */}
      <div className="grid items-start gap-4 lg:grid-cols-[2fr_3fr]">
        {/* Left (40%): Single-Mode "Check a Charge" Card */}
        <div
          data-testid="check-charge-panel"
          className="min-w-0 lg:sticky lg:top-16 lg:self-start no-print"
        >
          <Panel
            title="Check a Charge"
            actions={
              <button
                type="button"
                onClick={() => openUploadModal()}
                className="inline-flex items-center gap-1 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2 py-1 text-[11px] font-medium text-[var(--ink-secondary)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)]"
              >
                <FileUp className="h-3 w-3" />
                Bank not listed? Upload PDF
              </button>
            }
          >
            {/* Clean 3-Tab Single-Mode Segmented Control */}
            <div
              role="tablist"
              aria-label="Charge input modes"
              className="mb-3.5 flex flex-wrap items-center gap-1 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-1 sm:flex-nowrap"
            >
              {(
                [
                  { id: "sms", label: "Paste SMS / Screenshot", icon: MessageSquareText },
                  { id: "manual", label: "Enter Manually", icon: SlidersHorizontal },
                  { id: "bin", label: "Find by 6–8 Digits", icon: CreditCard },
                ] as const
              ).map((tab) => {
                const Icon = tab.icon;
                const active = inputMode === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => setInputMode(tab.id)}
                    className={`inline-flex flex-auto items-center justify-center gap-1 whitespace-nowrap rounded px-2 py-1.5 text-[11px] font-medium transition-colors ${
                      active
                        ? "cta-primary"
                        : "text-[var(--ink-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--ink-primary)]"
                    }`}
                  >
                    <Icon className="hidden h-3 w-3 shrink-0 xl:inline" />
                    <span>{tab.label}</span>
                  </button>
                );
              })}
            </div>

            {/* ======================================================= */}
            {/* TAB 1 (Default): Paste SMS / Screenshot + Confirmed Row */}
            {/* ======================================================= */}
            {inputMode === "sms" && (
              <div className="space-y-3">
                <div className="space-y-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-2.5 text-xs">
                  {intakeBusy && <div className="top-loading-bar rounded-full" aria-hidden="true" />}

                  <label className="block">
                    <span className="text-[11px] font-medium text-[var(--ink-secondary)]">
                      Bank SMS / Email Alert Text
                    </span>
                    <textarea
                      rows={3}
                      aria-label="Bank SMS or Email Alert Text"
                      placeholder="Paste bank alert e.g. Rs. 1,062.00 Late Payment Fee debited on HDFC Millennia on 15-Aug-2026. Total Due Rs. 10,001.00."
                      value={intakeText}
                      onChange={(e) => setIntakeText(e.target.value)}
                      className="mt-1 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--border-strong)]"
                    />
                  </label>

                  {/* Compact 1-Line Screenshot Dropzone */}
                  <div
                    onDragOver={(e) => {
                      e.preventDefault();
                      setIntakeDragging(true);
                    }}
                    onDragLeave={() => setIntakeDragging(false)}
                    onDrop={handleIntakeDrop}
                    className={`flex items-center justify-between gap-2 rounded-md border border-dashed px-2.5 py-1.5 transition-colors ${
                      intakeDragging
                        ? "border-[var(--border-strong)] bg-[var(--bg-elevated)]"
                        : "border-[var(--border-hairline)] bg-[var(--bg-surface)]"
                    }`}
                  >
                    <div className="flex min-w-0 items-center gap-1.5">
                      <ImagePlus className="h-3.5 w-3.5 shrink-0 text-[var(--ink-secondary)]" />
                      {intakeFile ? (
                        <span className="truncate mono text-[11px] text-[var(--ink-primary)]">
                          {intakeFile.name} ({(intakeFile.size / 1024).toFixed(0)} KB)
                        </span>
                      ) : (
                        <span className="truncate text-[11px] text-[var(--ink-muted)]">
                          Drop cropped screenshot (PNG/JPG/WebP, max 5 MB)
                        </span>
                      )}
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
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
                      Card numbers, OTPs &amp; phones scrubbed before AI.
                    </span>
                    <button
                      type="button"
                      disabled={intakeBusy || (!intakeText.trim() && !intakeFile)}
                      onClick={() => void handleParseIntake()}
                      className="cta-primary inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11px] font-semibold transition-colors disabled:opacity-40"
                    >
                      <Sparkles className="h-3 w-3" />
                      {intakeBusy ? "Scrubbing & Extracting…" : "Extract & Pre-fill"}
                    </button>
                  </div>

                  {intakeResult && (
                    <div
                      data-testid="intake-review-banner"
                      className="space-y-1 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-2 text-[11px] animate-stagger-1"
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
                        <Badge tone="neutral">Confirm fields &amp; click Check My Charge</Badge>
                      </div>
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

                {/* Compact Confirmed Fields + Above-the-Fold Primary CTA */}
                <form onSubmit={handleSubmit} className="space-y-2.5">
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="font-semibold text-[var(--ink-secondary)]">
                      Confirmed Fields
                    </span>
                    <button
                      type="button"
                      onClick={() => setInputMode("manual")}
                      className="font-medium text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] hover:underline"
                    >
                      Full form →
                    </button>
                  </div>

                  <div className="grid gap-2.5 sm:grid-cols-2">
                    <label className="block text-xs">
                      <span className="text-[11px] text-[var(--ink-secondary)]">Card Contract</span>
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
                            document_id: "",
                            fee_assessment_date:
                              chosen?.latest_effective_from ?? prev.fee_assessment_date,
                          }));
                          setActivePresetId("");
                        }}
                        className={fieldInputClass("product_id")}
                      >
                        {products.length === 0 ? (
                          <option value="">No registered contracts</option>
                        ) : (
                          products.map((p) => (
                            <option key={p.product_id} value={p.product_id}>
                              {p.issuer} — {p.product_name}
                              {p.variant ? ` (${p.variant})` : ""}
                            </option>
                          ))
                        )}
                      </select>
                    </label>

                    <label className="block text-xs">
                      <span className="text-[11px] text-[var(--ink-secondary)]">Category</span>
                      <select
                        aria-label="Charge Type"
                        value={form.charge_type}
                        onChange={(e) => updateField("charge_type", e.target.value as ChargeType)}
                        className={fieldInputClass("charge_type")}
                      >
                        {visibleChargeTypes.map((ct) => (
                          <option key={ct.value} value={ct.value}>
                            {ct.label}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>

                  <div className="grid gap-2.5 sm:grid-cols-2">
                    <label className="block text-xs">
                      <span className="text-[11px] text-[var(--ink-secondary)]">
                        {isBenefitForm ? "Credited Cashback (INR)" : "Billed Charge (INR)"}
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
                      <span className="text-[11px] text-[var(--ink-secondary)]">Date</span>
                      <input
                        type="date"
                        value={form.fee_assessment_date}
                        onChange={(e) => updateField("fee_assessment_date", e.target.value)}
                        className={fieldInputClass("fee_assessment_date", "mono tabular-nums")}
                      />
                    </label>
                  </div>

                  {/* 1-2 Required Category Fields Only */}
                  {form.charge_type === "late_payment_fee" && (
                    <div className="grid gap-2.5 sm:grid-cols-2">
                      <label className="block text-xs">
                        <span className="text-[11px] text-[var(--ink-secondary)]">
                          Statement Balance (INR)
                        </span>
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
                        <span className="text-[11px] text-[var(--ink-secondary)]">Due Date</span>
                        <input
                          type="date"
                          value={form.payment_due_date}
                          onChange={(e) => updateField("payment_due_date", e.target.value)}
                          className={fieldInputClass("payment_due_date", "mono tabular-nums")}
                        />
                      </label>
                    </div>
                  )}

                  {form.charge_type === "cashback_cap_exclusion" && (
                    <div className="grid gap-2.5 sm:grid-cols-2">
                      <label className="block text-xs">
                        <span className="text-[11px] text-[var(--ink-secondary)]">
                          Transaction Spend (INR)
                        </span>
                        <input
                          type="text"
                          inputMode="decimal"
                          placeholder="e.g. 25000.00"
                          value={form.transaction_amount_inr}
                          onChange={(e) => updateField("transaction_amount_inr", e.target.value)}
                          className={fieldInputClass("transaction_amount_inr", "mono tabular-nums")}
                        />
                      </label>
                      <label className="block text-xs">
                        <span className="text-[11px] text-[var(--ink-secondary)]">
                          Merchant Category
                        </span>
                        <input
                          type="text"
                          placeholder="e.g. online, fuel"
                          value={form.transaction_category}
                          onChange={(e) => updateField("transaction_category", e.target.value)}
                          className={fieldInputClass("transaction_category")}
                        />
                      </label>
                    </div>
                  )}

                  {(form.charge_type === "forex_dcc_fee" ||
                    form.charge_type === "cash_advance_fee") && (
                    <label className="block text-xs">
                      <span className="text-[11px] text-[var(--ink-secondary)]">
                        Transaction Amount (INR)
                      </span>
                      <input
                        type="text"
                        inputMode="decimal"
                        placeholder="e.g. 50000.00"
                        value={form.transaction_amount_inr}
                        onChange={(e) => updateField("transaction_amount_inr", e.target.value)}
                        className={fieldInputClass("transaction_amount_inr", "mono tabular-nums")}
                      />
                    </label>
                  )}

                  {(form.charge_type === "renewal_fee" ||
                    form.charge_type === "annual_fee_waiver" ||
                    form.charge_type === "debit_amc") && (
                    <label className="block text-xs">
                      <span className="text-[11px] text-[var(--ink-secondary)]">
                        Annual Spend (INR, optional)
                      </span>
                      <input
                        type="text"
                        inputMode="decimal"
                        placeholder="e.g. 200000.00"
                        value={form.annual_spend_inr}
                        onChange={(e) => updateField("annual_spend_inr", e.target.value)}
                        className={`${INPUT_CLASS} mono tabular-nums`}
                      />
                    </label>
                  )}

                  {form.charge_type === "atm_withdrawal_fee" && (
                    <div className="grid gap-2.5 sm:grid-cols-2">
                      <label className="block text-xs">
                        <span className="text-[11px] text-[var(--ink-secondary)]">
                          Monthly ATM Tx Count
                        </span>
                        <input
                          type="number"
                          min={1}
                          max={500}
                          placeholder="e.g. 6"
                          value={form.monthly_atm_tx_count}
                          onChange={(e) => updateField("monthly_atm_tx_count", e.target.value)}
                          className={`${INPUT_CLASS} mono tabular-nums`}
                        />
                      </label>
                      <label className="block text-xs">
                        <span className="text-[11px] text-[var(--ink-secondary)]">
                          ATM Network
                        </span>
                        <select
                          value={form.atm_network_scope}
                          onChange={(e) =>
                            updateField(
                              "atm_network_scope",
                              e.target.value as FormState["atm_network_scope"],
                            )
                          }
                          className={INPUT_CLASS}
                        >
                          <option value="other_bank">Other Bank ATM</option>
                          <option value="own_bank">Own Bank ATM</option>
                          <option value="international">International ATM</option>
                        </select>
                      </label>
                    </div>
                  )}

                  <button
                    type="submit"
                    disabled={busy || piiWarning || !form.product_id}
                    className="cta-primary flex w-full items-center justify-center gap-2 rounded-md px-4 py-2 text-xs font-semibold transition-colors disabled:opacity-40"
                  >
                    <Calculator className="h-3.5 w-3.5" />
                    {busy ? "Checking Charge..." : "Check My Charge"}
                  </button>

                  <p className="text-center text-[11px] text-[var(--ink-muted)]">
                    No PAN, CVV, OTP, or bank logins required. Technical verification — not legal
                    advice.
                  </p>
                </form>
              </div>
            )}

            {/* ======================================================= */}
            {/* TAB 2: Enter Manually (Full Control Form)               */}
            {/* ======================================================= */}
            {inputMode === "manual" && (
              <form onSubmit={handleSubmit} className="space-y-3">
                {/* Compact 1-line Detected BIN Badge when identified */}
                {identifiedBin && (
                  <div
                    data-testid="manual-bin-badge"
                    className="flex items-center justify-between gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] px-2.5 py-1.5 text-xs"
                  >
                    <Badge
                      tone="emerald"
                      icon={<ShieldCheck className="h-3 w-3 shrink-0" />}
                    >
                      {formatBinBadgeLabel(identifiedBin)}
                    </Badge>
                    <button
                      type="button"
                      onClick={() => setInputMode("bin")}
                      className="text-[11px] font-medium text-[var(--ink-secondary)] hover:text-[var(--ink-primary)] hover:underline"
                    >
                      Change
                    </button>
                  </div>
                )}

                {/* Credit / Debit Filter + Product & Contract */}
                <div className="space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="font-medium text-[var(--ink-secondary)]">
                      Card Issuer &amp; Contract
                    </span>
                    <div
                      role="group"
                      aria-label="Filter contracts by card type"
                      className="inline-flex rounded border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-0.5 text-[10px]"
                    >
                      {(
                        [
                          { id: "all", label: `All (${products.length})` },
                          { id: "credit", label: `Credit (${creditCount})` },
                          { id: "debit", label: `Debit (${debitCount})` },
                        ] as const
                      ).map((opt) => (
                        <button
                          key={opt.id}
                          type="button"
                          onClick={() => handleCardTypeFilterChange(opt.id)}
                          className={`rounded px-2 py-0.5 font-medium transition-colors ${
                            cardTypeFilter === opt.id
                              ? "cta-primary"
                              : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
                          }`}
                        >
                          {opt.label}
                        </button>
                      ))}
                    </div>
                  </div>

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
                        document_id: "",
                        variant: "",
                        gst_rate_percent:
                          (chosen?.card_type ?? "credit") === "debit" ? "18" : "",
                        fee_assessment_date:
                          chosen?.latest_effective_from ?? prev.fee_assessment_date,
                      }));
                      setActivePresetId("");
                    }}
                    className={fieldInputClass("product_id")}
                  >
                    {visibleProducts.length === 0 ? (
                      <option value="">No registered contracts match this filter</option>
                    ) : (
                      visibleProducts.map((p) => (
                        <option key={p.product_id} value={p.product_id}>
                          {p.issuer} — {p.product_name}
                          {p.variant ? ` (${p.variant})` : ""} [
                          {(p.card_type ?? "credit") === "debit" ? "Debit" : "Credit"} ·{" "}
                          {p.verified_rule_count} rules]
                        </option>
                      ))
                    )}
                  </select>
                </div>

                {availableRuleVariants.length > 0 && (
                  <label className="block text-xs">
                    <span className="font-medium text-[var(--ink-secondary)]">
                      Card Tier / Variant
                    </span>
                    <select
                      aria-label="Card Tier or Variant"
                      value={form.variant}
                      onChange={(e) => updateField("variant", e.target.value)}
                      className={INPUT_CLASS}
                    >
                      <option value="">Select card tier / variant…</option>
                      {availableRuleVariants.map((v) => (
                        <option key={v} value={v}>
                          {v}
                        </option>
                      ))}
                    </select>
                  </label>
                )}

                {/* Category */}
                <label className="block text-xs">
                  <span className="font-medium text-[var(--ink-secondary)]">Category</span>
                  <select
                    aria-label="Charge Type"
                    value={form.charge_type}
                    onChange={(e) => updateField("charge_type", e.target.value as ChargeType)}
                    className={fieldInputClass("charge_type")}
                  >
                    {visibleChargeTypes.map((ct) => (
                      <option key={ct.value} value={ct.value}>
                        {ct.label}
                      </option>
                    ))}
                  </select>
                  <span className="mt-1 block text-[11px] text-[var(--ink-muted)]">
                    {CHARGE_TYPES.find((c) => c.value === form.charge_type)?.hint}
                  </span>
                </label>

                {/* Reported Amount & Assessment Date */}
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

                {/* Dynamic Category Inputs */}
                <div className="space-y-2.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                    {CHARGE_TYPES.find((c) => c.value === form.charge_type)?.label} Details
                  </div>

                  {form.charge_type === "late_payment_fee" && (
                    <>
                      <div className="grid gap-2.5 sm:grid-cols-2">
                        <label className="block text-xs">
                          <span className="text-[var(--ink-secondary)]">
                            Statement Balance (INR)
                          </span>
                          <input
                            type="text"
                            inputMode="decimal"
                            placeholder="e.g. 12500.00"
                            value={form.outstanding_balance_inr}
                            onChange={(e) => updateField("outstanding_balance_inr", e.target.value)}
                            className={fieldInputClass(
                              "outstanding_balance_inr",
                              "mono tabular-nums",
                            )}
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
                        <span className="text-[var(--ink-secondary)]">
                          Reversal Window Spend (INR)
                        </span>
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
                          className={fieldInputClass("transaction_amount_inr", "mono tabular-nums")}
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
                      <span className="text-[var(--ink-secondary)]">
                        Cash Withdrawal Amount (INR)
                      </span>
                      <input
                        type="text"
                        inputMode="decimal"
                        placeholder="e.g. 10000.00"
                        value={form.transaction_amount_inr}
                        onChange={(e) => updateField("transaction_amount_inr", e.target.value)}
                        className={fieldInputClass("transaction_amount_inr", "mono tabular-nums")}
                      />
                    </label>
                  )}

                  {form.charge_type === "cashback_cap_exclusion" && (
                    <div className="space-y-2.5">
                      <div className="grid gap-2.5 sm:grid-cols-2">
                        <label className="block text-xs">
                          <span className="text-[var(--ink-secondary)]">
                            Transaction Spend (INR)
                          </span>
                          <input
                            type="text"
                            inputMode="decimal"
                            placeholder="e.g. 25000.00"
                            value={form.transaction_amount_inr}
                            onChange={(e) => updateField("transaction_amount_inr", e.target.value)}
                            className={fieldInputClass(
                              "transaction_amount_inr",
                              "mono tabular-nums",
                            )}
                          />
                        </label>
                        <label className="block text-xs">
                          <span className="text-[var(--ink-secondary)]">Merchant Category</span>
                          <input
                            type="text"
                            placeholder="e.g. online, fuel, rent"
                            value={form.transaction_category}
                            onChange={(e) => updateField("transaction_category", e.target.value)}
                            className={fieldInputClass("transaction_category")}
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
                          onChange={(e) =>
                            updateField("prior_period_cashback_inr", e.target.value)
                          }
                          className={`${INPUT_CLASS} mono tabular-nums`}
                        />
                      </label>
                    </div>
                  )}

                  {form.charge_type === "interest_revolving_charge" && (
                    <div className="space-y-2.5">
                      <div className="grid gap-2.5 sm:grid-cols-2">
                        <label className="block text-xs">
                          <span className="text-[var(--ink-secondary)]">
                            Revolving Balance (INR)
                          </span>
                          <input
                            type="text"
                            inputMode="decimal"
                            placeholder="e.g. 30000.00"
                            value={form.outstanding_balance_inr}
                            onChange={(e) => updateField("outstanding_balance_inr", e.target.value)}
                            className={fieldInputClass(
                              "outstanding_balance_inr",
                              "mono tabular-nums",
                            )}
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
                          onChange={(e) =>
                            updateField("previous_cycle_paid_in_full", e.target.value)
                          }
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

                  {form.charge_type === "debit_amc" && (
                    <div className="space-y-2.5">
                      <div className="grid gap-2.5 sm:grid-cols-2">
                        <label className="block text-xs">
                          <span className="text-[var(--ink-secondary)]">
                            Annual Spend (INR, optional)
                          </span>
                          <input
                            type="text"
                            inputMode="decimal"
                            placeholder="e.g. 50000.00"
                            value={form.annual_spend_inr}
                            onChange={(e) => updateField("annual_spend_inr", e.target.value)}
                            className={`${INPUT_CLASS} mono tabular-nums`}
                          />
                        </label>
                        <label className="block text-xs">
                          <span className="text-[var(--ink-secondary)]">
                            Monthly Avg Balance (INR)
                          </span>
                          <input
                            type="text"
                            inputMode="decimal"
                            placeholder="e.g. 25000.00"
                            value={form.monthly_average_balance_inr}
                            onChange={(e) =>
                              updateField("monthly_average_balance_inr", e.target.value)
                            }
                            className={`${INPUT_CLASS} mono tabular-nums`}
                          />
                        </label>
                      </div>
                      {form.tax_included && !hasVerifiedTaxRule && (
                        <label className="block text-xs">
                          <span className="text-[var(--ink-secondary)]">
                            Applicable GST % (schedule states &quot;+ applicable taxes&quot;)
                          </span>
                          <input
                            type="text"
                            inputMode="decimal"
                            placeholder="18"
                            value={form.gst_rate_percent}
                            onChange={(e) => updateField("gst_rate_percent", e.target.value)}
                            className={`${INPUT_CLASS} mono tabular-nums`}
                          />
                        </label>
                      )}
                    </div>
                  )}

                  {form.charge_type === "atm_withdrawal_fee" && (
                    <div className="space-y-2.5">
                      <div className="grid gap-2.5 sm:grid-cols-2">
                        <label className="block text-xs">
                          <span className="text-[var(--ink-secondary)]">
                            Monthly ATM Tx Count
                          </span>
                          <input
                            type="number"
                            min={1}
                            max={500}
                            placeholder="e.g. 6"
                            value={form.monthly_atm_tx_count}
                            onChange={(e) => updateField("monthly_atm_tx_count", e.target.value)}
                            className={`${INPUT_CLASS} mono tabular-nums`}
                          />
                        </label>
                        <label className="block text-xs">
                          <span className="text-[var(--ink-secondary)]">ATM Network Scope</span>
                          <select
                            value={form.atm_network_scope}
                            onChange={(e) =>
                              updateField(
                                "atm_network_scope",
                                e.target.value as FormState["atm_network_scope"],
                              )
                            }
                            className={INPUT_CLASS}
                          >
                            <option value="other_bank">Other Bank ATM</option>
                            <option value="own_bank">Own Bank ATM</option>
                            <option value="international">International ATM</option>
                            <option value="any">Any / Unspecified</option>
                          </select>
                        </label>
                      </div>
                      <div className="grid gap-2.5 sm:grid-cols-2">
                        <label className="block text-xs">
                          <span className="text-[var(--ink-secondary)]">Location Tier</span>
                          <select
                            value={form.location_tier}
                            onChange={(e) =>
                              updateField(
                                "location_tier",
                                e.target.value as FormState["location_tier"],
                              )
                            }
                            className={INPUT_CLASS}
                          >
                            <option value="metro">Metro City</option>
                            <option value="non_metro">Non-Metro City</option>
                            <option value="any">Any / Unspecified</option>
                          </select>
                        </label>
                        <label className="block text-xs">
                          <span className="text-[var(--ink-secondary)]">
                            Withdrawal Amount (INR)
                          </span>
                          <input
                            type="text"
                            inputMode="decimal"
                            placeholder="optional"
                            value={form.transaction_amount_inr}
                            onChange={(e) => updateField("transaction_amount_inr", e.target.value)}
                            className={`${INPUT_CLASS} mono tabular-nums`}
                          />
                        </label>
                      </div>
                    </div>
                  )}

                  {form.charge_type === "card_replacement_fee" && (
                    <p className="text-[11px] text-[var(--ink-secondary)]">
                      Evaluates the registered bank&apos;s verified physical card replacement fee
                      plus applicable GST.
                    </p>
                  )}
                </div>

                {/* Optional Gemini 4 Carbon Plain-English Summary Checkbox (default ON) */}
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
                      Include Gemini 4 Carbon Plain-English Summary
                    </span>
                    <span className="block text-[11px] text-[var(--ink-muted)]">
                      Surfaces a clear summary at the top; exact Decimal math is never altered.
                    </span>
                  </div>
                </label>

                <button
                  type="submit"
                  disabled={busy || piiWarning || !form.product_id}
                  className="cta-primary flex w-full items-center justify-center gap-2 rounded-md px-4 py-2 text-xs font-semibold transition-colors disabled:opacity-40"
                >
                  <Calculator className="h-3.5 w-3.5" />
                  {busy ? "Checking Charge..." : "Check My Charge"}
                </button>

                <p className="text-center text-[11px] text-[var(--ink-muted)]">
                  No PAN, CVV, OTP, or bank logins required. Technical verification — not legal
                  advice.
                </p>
              </form>
            )}

            {/* ======================================================= */}
            {/* TAB 3: Find by 6–8 Digits (BIN Lookup Only)             */}
            {/* ======================================================= */}
            {inputMode === "bin" && (
              <CardBinAndUploadBar
                onBinMatched={handleBinMatched}
                onRequestUploadModal={openUploadModal}
                onSwitchToManual={() => setInputMode("manual")}
              />
            )}
          </Panel>
        </div>

        {/* Right (60%): Human-First Verdict & 4-Tab Evidence Workspace */}
        <div className="min-w-0 space-y-4">
          {busy && <div className="top-loading-bar rounded-full no-print" aria-hidden="true" />}

          {!result ? (
            <Panel title="Forensic Verdict & Evidence">
              <div className="space-y-4 py-1">
                <Contract3DPass product={selectedProduct} />

                <p className="text-xs text-[var(--ink-secondary)]">
                  Paste a redacted bank SMS, enter details manually, or identify your Credit or
                  Debit card by its first 6–8 digits to check any charge against official Indian
                  bank fee schedules.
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
                        Matches exact issuer, Credit/Debit variant, and Master MITC hierarchy.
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
            <VerdictWorkspace
              result={result}
              selectedProduct={selectedProduct}
              dossierBusy={dossierBusy}
              dossierError={dossierError}
              onDownloadDossierPdf={() => void handleDownloadDossierPdf()}
              onDismissDossierError={() => setDossierError(null)}
              onJumpToEvidence={onJumpToEvidence}
            />
          )}
        </div>
      </div>

      {/* Clean Accessible Modal for Uploading Any Indian Bank PDF */}
      <BankPdfUploadModal
        open={uploadModalOpen}
        initialIssuer={uploadModalPrefill.issuer}
        initialProduct={uploadModalPrefill.product}
        initialCardType={uploadModalPrefill.cardType ?? "credit"}
        onClose={() => setUploadModalOpen(false)}
        onContractUploadedAndCompiled={handleContractUploaded}
        onRefreshCatalog={onRefreshCatalog}
      />
    </div>
  );
}
