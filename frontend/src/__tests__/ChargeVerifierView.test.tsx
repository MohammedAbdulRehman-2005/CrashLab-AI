import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ChargeVerifierView } from "../modules/ChargeVerifierView";
import type {
  ChargeVerificationResponse,
  ChargeVerifierPreset,
  ProductCatalogEntry,
} from "../types";

const MOCK_PRODUCT: ProductCatalogEntry = {
  product_id: "sbi-card__simplyclick-credit-card__mitc",
  issuer: "SBI Card",
  product_name: "SimplyCLICK Credit Card",
  variant: "Official MITC",
  version_count: 2,
  has_verified_rules: true,
  verified_rule_count: 8,
  earliest_effective_from: "2024-04-01",
  latest_effective_from: "2025-04-01",
  provenance_kinds: ["live_official_fetch"],
  is_demo_reference: false,
  latest_document_id: "doc_sbi_mitc_v2",
  latest_report_id: "rep_sbi_mitc_v2",
};

const MOCK_PRESET: ChargeVerifierPreset = {
  preset_id: "demo_late_fee_mismatch",
  label: "Late Fee Slab Mismatch",
  description: "Hypothetical late payment fee mismatch on ₹12,500 statement balance.",
  is_hypothetical_demo: true,
  is_real_official_contract: false,
  badge_text: "Hypothetical Demo",
  request: {
    product_id: MOCK_PRODUCT.product_id,
    charge_type: "late_payment_fee",
    reported_amount_inr: "1534.00",
    tax_included: true,
    outstanding_balance_inr: "12500.00",
    payment_due_date: "2025-05-05",
    payment_credit_date: "2025-05-12",
    fee_assessment_date: "2025-05-15",
    payment_amount_inr: "0.00",
    is_hypothetical_simulation: true,
  },
};

const MOCK_DISCREPANCY_RESP: ChargeVerificationResponse = {
  verification_id: "ver_001",
  verified_at: "2026-12-28T10:00:00Z",
  charge_type: "late_payment_fee",
  financial_direction: "charge",
  cost_horizon: "one_time",
  is_hypothetical_simulation: true,
  rounding_policy: {
    mode: "ROUND_HALF_UP",
    decimal_places: 2,
    currency: "INR",
    currency_unit_policy: "Exact Decimal 2dp ROUND_HALF_UP",
  },
  finding_status: "potential_discrepancy",
  financial_impact: "medium",
  confidence: "high",
  evidence_quality: "verified_primary",
  applicable_contract_version: {
    document_id: "doc_sbi_mitc_v2",
    report_id: "rep_sbi_mitc_v2",
    product_id: MOCK_PRODUCT.product_id,
    issuer: "SBI Card",
    product_name: "SimplyCLICK Credit Card",
    variant: "Official MITC",
    document_kind: "mitc",
    title: "SBI Card Master MITC",
    provenance: "live_official_fetch",
    origin: "live_gemini_extracted",
    source_url: "https://www.sbicard.com/sbi-card-en/assets/docs/pdf/kfs/key-fact-statement.pdf",
    document_sha256: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    publication_date: "2025-03-01",
    effective_from: "2025-04-01",
    effective_until: null,
    is_verified_report: true,
    verified_rule_count: 8,
    total_rule_count: 8,
    supersedes_document_ids: ["doc_sbi_mitc_v1"],
    superseded_by_document_ids: [],
    is_amendment: true,
    is_hypothetical_demo: false,
    date_notes: null,
  },
  version_match_status: "matched",
  applicable_rule_id: "rule_late_v2",
  applicable_rule_summary: "Late fee ₹750 for balances Rs. 10,001 to Rs. 25,000 + 18% GST",
  applicable_rule_parameters: null,
  expected_base_charge_inr: "750.00",
  expected_gst_inr: "135.00",
  expected_total_charge_inr: "885.00",
  expected_charge_compared_inr: "885.00",
  reported_charge_inr: "1534.00",
  tax_included_in_reported: true,
  monetary_difference_inr: "649.00",
  waived_expected: false,
  calculation_steps: [
    {
      step: "slab_lookup",
      description: "Matched slab Rs. 10,001–25,000",
      formula: "balance 12500.00 in [10000.01, 25000.00] -> 750.00",
      value: "750.00 INR",
      rule_id: "rule_late_v2",
      evidence_ids: ["ev_v2_p1"],
    },
    {
      step: "gst_application",
      description: "Applied 18% GST",
      formula: "750.00 * 0.18 = 135.00; total = 885.00",
      value: "885.00 INR",
      rule_id: "rule_late_v2",
      evidence_ids: ["ev_v2_p1"],
    },
  ],
  evidence_references: [
    {
      evidence_id: "ev_v2_p1",
      document_id: "doc_sbi_mitc_v2",
      document_sha256: "bbbbbbbbbbbbbbbb",
      page_number: 1,
      source_quote: "Statement balance Rs. 10,001 to Rs. 25,000: Late Payment Fee Rs. 750 + GST",
      document_title: "SBI Card Master MITC",
      source_url: null,
      rule_id: "rule_late_v2",
      table_ref: null,
      quote_bbox: [40, 120, 480, 165],
      crop_image_url:
        "/api/registry/documents/doc_sbi_mitc_v2/pages/1/crop?bbox=40.00,120.00,480.00,165.00",
    },
  ],
  relevant_exceptions: [],
  missing_information: [],
  conflicting_clauses: [],
  raw_extracted_rule_json: {
    raw_rule_id: "rule_late_v2",
    rule_type: "late_fee_slab",
    raw_quote: "Rs. 10,001 to Rs. 25,000: Rs. 750",
  },
  compiled_rule_schema: {
    schema_model: "FinancialRule",
    parameters_model: "LateFeeSlabParams",
    rule_type: "late_fee_slab",
  },
  abstention_or_status_reason: "Reported charge exceeds expected contractual charge by ₹649.00.",
  regulatory_findings: [
    {
      rbi_rule_id: "RBI_MD_CC_2022_P9B_III",
      title: "3-Day Grace Period Before Reporting Past Due",
      paragraph_reference: "Para 9(b)(iii)",
      circular_reference: "RBI/2022-23/92",
      official_source_url: "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12300",
      effective_date: "2022-07-01",
      status: "consistent",
      severity: "informational",
      certainty: "high",
      rationale: "Payment credit occurred 7 days after due date (beyond 3-day grace window).",
      evidence_checked: ["payment_due_date", "payment_credit_date"],
      missing_evidence: [],
      relevant_exceptions: [],
      disclaimer: "Automated check only.",
    },
  ],
  carbon_synthesis: null,
  carbon_synthesis_error: null,
  consumer_clarification_template:
    "Dear SBI Card Customer Care, please clarify the ₹649.00 difference.",
  disclaimer: "Deterministic verification only; not legal advice.",
};

describe("ChargeVerifierView", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("verifies a supported hypothetical demo preset and displays comparison, trace, evidence jump, and clarification draft", async () => {
    const user = userEvent.setup();
    const onJump = vi.fn();

    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(MOCK_DISCREPANCY_RESP), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    render(
      <ChargeVerifierView
        products={[MOCK_PRODUCT]}
        presets={[MOCK_PRESET]}
        onJumpToEvidence={onJump}
      />,
    );

    // Privacy notice is always visible
    expect(screen.getByText(/Non-identifying inputs only/i)).toBeInTheDocument();

    // Trigger Hypothetical Demo Preset
    await user.click(screen.getByRole("button", { name: /Late Fee Slab Mismatch/i }));

    await waitFor(() => {
      expect(screen.getByText("Potential Discrepancy")).toBeInTheDocument();
    });

    expect(screen.getByText("Billed / Reported Charge")).toBeInTheDocument();
    expect(screen.getByText("Expected Contractual Charge")).toBeInTheDocument();
    expect(screen.getByText("₹1,534.00")).toBeInTheDocument();
    expect(screen.getByText("₹885.00")).toBeInTheDocument();
    expect(screen.getByText("+₹649.00")).toBeInTheDocument();
    expect(screen.getByText(/slab_lookup/i)).toBeInTheDocument();
    expect(screen.getAllByText(/Para 9\(b\)\(iii\)/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/please clarify the ₹649\.00 difference/i)).toBeInTheDocument();

    // Actual cropped PDF evidence PNG is rendered inline
    const cropImg = screen.getByRole("img", {
      name: /Cropped PDF evidence snippet from page 1/i,
    });
    expect(cropImg).toHaveAttribute(
      "src",
      "/api/registry/documents/doc_sbi_mitc_v2/pages/1/crop?bbox=40.00,120.00,480.00,165.00",
    );

    // Tabbed Compiler & Execution Transparency Inspector tabs work
    await user.click(screen.getByRole("tab", { name: /Compiled Pydantic Rule/i }));
    expect(screen.getByText(/"parameters_model": "LateFeeSlabParams"/i)).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: /Raw Gemini JSON/i }));
    expect(screen.getByText(/"raw_quote": "Rs\. 10,001 to Rs\. 25,000: Rs\. 750"/i)).toBeInTheDocument();

    // Click evidence quote jump button
    await user.click(screen.getByRole("button", { name: /Inspect PDF Page 1/i }));
    expect(onJump).toHaveBeenCalledWith(
      expect.objectContaining({
        documentId: "doc_sbi_mitc_v2",
        pageNumber: 1,
      }),
    );
  });

  it("renders benefit semantics (never 'charge') for financial_direction='benefit' and non-blocking Document Metadata Warning vs Blocking Rule Conflict", async () => {
    const user = userEvent.setup();
    const benefitResp: ChargeVerificationResponse = {
      ...MOCK_DISCREPANCY_RESP,
      charge_type: "cashback_cap_exclusion",
      financial_direction: "benefit",
      finding_status: "potential_discrepancy",
      reported_charge_inr: "750.00",
      expected_base_charge_inr: "1000.00",
      expected_gst_inr: "0.00",
      expected_total_charge_inr: "1000.00",
      expected_charge_compared_inr: "1000.00",
      monetary_difference_inr: "-250.00",
      evidence_references: [
        {
          ...MOCK_DISCREPANCY_RESP.evidence_references[0],
          match_strategy: "pymupdf_start_phrase",
          is_approximate_match: true,
        },
      ],
      conflicting_clauses: [
        {
          finding_code: "CONFLICTING_CLAUSES",
          conflict_severity: "document_metadata_warning",
          is_blocking: false,
          conflict_dimension: "effective_or_publication_dates",
          rule_type: "document_applicability",
          rule_a_id: "doc_app_p1",
          page_a: 1,
          quote_a: "Published on 20th Jul 2026",
          value_a: "2026-07-20",
          crop_url_a: "/api/registry/documents/doc_sbi_mitc_v2/pages/1/crop?bbox=10,10,200,40",
          rule_b_id: "doc_app_p2",
          page_b: 2,
          quote_b: "Published on 25th Apr 2025",
          value_b: "2025-04-25",
          crop_url_b: "/api/registry/documents/doc_sbi_mitc_v2/pages/2/crop?bbox=10,10,200,40",
          summary: "Header publication date mismatch across pages 1 and 2.",
        },
      ],
      abstention_or_status_reason:
        "Credited cashback (INR 750.00) is lower than expected cashback benefit (INR 1000.00).",
    };

    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(benefitResp), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    render(
      <ChargeVerifierView
        products={[MOCK_PRODUCT]}
        presets={[]}
        onJumpToEvidence={vi.fn()}
      />,
    );

    await user.click(screen.getByRole("button", { name: /Verify Charge Deterministically/i }));

    await waitFor(() => {
      expect(screen.getByText("Credited Cashback / Benefit")).toBeInTheDocument();
    });
    expect(screen.getByText("Expected Cashback / Benefit")).toBeInTheDocument();
    expect(screen.getByText("Cashback / Benefit Difference")).toBeInTheDocument();
    expect(screen.queryByText("Billed / Reported Charge")).not.toBeInTheDocument();
    expect(screen.queryByText("Expected Contractual Charge")).not.toBeInTheDocument();

    // Non-blocking Document Metadata Warning rendered distinctly from blocking conflicts
    expect(
      screen.getAllByText(/Document Metadata Warning \(Non-Blocking\)/i).length,
    ).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText(/Blocking Rule Conflict \(Hard Abstention\)/i)).not.toBeInTheDocument();

    // Approximate match transparency badge rendered on cropped evidence image
    expect(screen.getByText(/Approximate Match \(Widened Crop\)/i)).toBeInTheDocument();
  });

  it("renders Blocking Rule Conflict (Hard Abstention) with dual page references and side-by-side cropped PDF PNGs", async () => {
    const user = userEvent.setup();
    const conflictResp: ChargeVerificationResponse = {
      ...MOCK_DISCREPANCY_RESP,
      finding_status: "insufficient_evidence",
      confidence: "abstain",
      conflicting_clauses: [
        {
          finding_code: "CONFLICTING_CLAUSES",
          conflict_severity: "blocking_rule_conflict",
          is_blocking: true,
          conflict_dimension: "renewal_fee_amount_or_terms",
          rule_type: "renewal_fee",
          rule_a_id: "renewal_p1",
          page_a: 1,
          quote_a: "Renewal fee Rs. 500 + GST",
          value_a: "500.00",
          crop_url_a: "/api/registry/documents/doc_sbi_mitc_v2/pages/1/crop?bbox=10,10,200,40",
          rule_b_id: "renewal_p2",
          page_b: 2,
          quote_b: "Renewal fee Rs. 1000 + GST",
          value_b: "1000.00",
          crop_url_b: "/api/registry/documents/doc_sbi_mitc_v2/pages/2/crop?bbox=10,10,200,40",
          summary: "CONFLICTING_CLAUSES: Page 1 states Rs. 500 while Page 2 states Rs. 1000.",
        },
      ],
      abstention_or_status_reason: "CONFLICTING_CLAUSES detected across pages 1 and 2.",
    };

    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(conflictResp), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    render(
      <ChargeVerifierView
        products={[MOCK_PRODUCT]}
        presets={[]}
        onJumpToEvidence={vi.fn()}
      />,
    );

    await user.click(screen.getByRole("button", { name: /Verify Charge Deterministically/i }));

    await waitFor(() => {
      expect(
        screen.getAllByText(/Blocking Rule Conflict \(Hard Abstention\)/i).length,
      ).toBeGreaterThanOrEqual(1);
    });
    expect(screen.getByText(/Page 1 vs\. Page 2/i)).toBeInTheDocument();
    expect(
      screen.getByRole("img", { name: /Conflicting Clause A cropped evidence on PDF page 1/i }),
    ).toHaveAttribute(
      "src",
      "/api/registry/documents/doc_sbi_mitc_v2/pages/1/crop?bbox=10,10,200,40",
    );
    expect(
      screen.getByRole("img", { name: /Conflicting Clause B cropped evidence on PDF page 2/i }),
    ).toHaveAttribute(
      "src",
      "/api/registry/documents/doc_sbi_mitc_v2/pages/2/crop?bbox=10,10,200,40",
    );
  });

  it("distinguishes missing inputs (insufficient_evidence) from discrepancies with a Missing Information Checklist", async () => {
    const user = userEvent.setup();
    const incompleteResp: ChargeVerificationResponse = {
      ...MOCK_DISCREPANCY_RESP,
      is_hypothetical_simulation: false,
      finding_status: "insufficient_evidence",
      financial_impact: "none",
      confidence: "abstain",
      evidence_quality: "partial",
      expected_base_charge_inr: null,
      expected_gst_inr: null,
      expected_total_charge_inr: null,
      expected_charge_compared_inr: null,
      monetary_difference_inr: null,
      calculation_steps: [],
      missing_information: [
        "outstanding_balance_inr: Statement outstanding balance is required to match the late fee slab.",
      ],
      abstention_or_status_reason: "Required statement balance input is missing; abstaining.",
    };

    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(incompleteResp), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    render(
      <ChargeVerifierView
        products={[MOCK_PRODUCT]}
        presets={[]}
        onJumpToEvidence={vi.fn()}
      />,
    );

    await user.click(screen.getByRole("button", { name: /Verify Charge Deterministically/i }));

    await waitFor(() => {
      expect(screen.getByText("Insufficient Evidence")).toBeInTheDocument();
    });
    expect(
      screen.getByText(/Missing Information Checklist \(Not a Discrepancy\)/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/Statement outstanding balance is required/i)).toBeInTheDocument();
  });

  it("warns and disables submission if a user accidentally enters a Luhn-valid payment card number", async () => {
    const user = userEvent.setup();

    render(
      <ChargeVerifierView
        products={[MOCK_PRODUCT]}
        presets={[]}
        onJumpToEvidence={vi.fn()}
      />,
    );

    const reportedInput = screen.getByPlaceholderText("e.g. 1180.00");
    await user.type(reportedInput, "4111111111111111");

    expect(screen.getByRole("alert")).toHaveTextContent(/payment card number/i);
    expect(
      screen.getByRole("button", { name: /Verify Charge Deterministically/i }),
    ).toBeDisabled();
  });
});
