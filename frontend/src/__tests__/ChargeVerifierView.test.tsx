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

    // Idle 3-step empty state & concise 1-line privacy caption are visible
    expect(
      screen.getByText(/Pick a verified case or upload an official MITC PDF/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/Inspect exact Decimal math/i)).toBeInTheDocument();
    expect(screen.getByText(/Verify against cropped PDF pixels/i)).toBeInTheDocument();
    expect(
      screen.getByText(/No PAN, CVV, OTP, or bank logins required/i),
    ).toBeInTheDocument();
    expect(screen.getByLabelText(/All Verified Cases/i)).toBeInTheDocument();

    // Trigger quick-load Case Toolbar preset chip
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

    await user.click(screen.getByRole("button", { name: /Run Forensic Audit/i }));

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

    await user.click(screen.getByRole("button", { name: /Run Forensic Audit/i }));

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

    await user.click(screen.getByRole("button", { name: /Run Forensic Audit/i }));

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
      screen.getByRole("button", { name: /Run Forensic Audit/i }),
    ).toBeDisabled();
  });

  it("renders the 3 canonical non-truncated quick-load case chips and All Verified Cases selector", () => {
    const canonicalPresets: ChargeVerifierPreset[] = [
      {
        ...MOCK_PRESET,
        preset_id: "official_hdfc_millennia_v2_online_cap_doc1",
        label: "HDFC Millennia Online Cashback Cap (v2)",
        request: { ...MOCK_PRESET.request, charge_type: "cashback_cap_exclusion" },
      },
      {
        ...MOCK_PRESET,
        preset_id: "official_hdfc_mitc_late_fee_doc2",
        label: "HDFC Personal MITC Late Payment Fee Slab",
      },
      {
        ...MOCK_PRESET,
        preset_id: "official_icici_mitc_forex_doc3",
        label: "ICICI Master MITC Historical Forex Abstain",
      },
      {
        ...MOCK_PRESET,
        preset_id: "official_sbi_kfs_cash_advance_doc4",
        label: "SBI Card KFS Cash Advance Fee",
      },
    ];

    render(
      <ChargeVerifierView
        products={[MOCK_PRODUCT]}
        presets={canonicalPresets}
        onJumpToEvidence={vi.fn()}
      />,
    );

    expect(
      screen.getByRole("button", { name: "HDFC Millennia Cashback" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "HDFC Late Fee Slab" })).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "ICICI Historical Abstain" }),
    ).toBeInTheDocument();
    const dropdown = screen.getByLabelText("All Verified Cases");
    expect(dropdown).toBeInTheDocument();
    expect(screen.getByText(/All 4 Verified Cases/i)).toBeInTheDocument();
  });

  it("parses redacted SMS via POST /api/charge-verifier/parse-intake, pre-fills fields, shows PII badge, and NEVER auto-executes audit", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/charge-verifier/parse-intake")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              intake_id: "intk_001",
              parsed_at: "2026-12-29T03:00:00Z",
              source_modality: "text",
              sanitized_text_preview:
                "Alert: Rs. 1,062.00 Late Payment Fee debited on SBI SimplyCLICK [REDACTED_ID]",
              issuer: "SBI Card",
              card_variant: "SimplyCLICK Credit Card",
              matched_product_id: MOCK_PRODUCT.product_id,
              matched_document_id: "doc_sbi_mitc_v2",
              charge_type: "late_payment_fee",
              reported_amount_inr: "1062.00",
              tax_included: true,
              statement_date: "2025-05-01",
              transaction_date: "2025-05-15",
              payment_due_date: "2025-05-10",
              outstanding_balance_inr: "12500.00",
              transaction_amount_inr: null,
              transaction_category: null,
              is_dcc_transaction: null,
              missing_fields: ["payment_credit_date"],
              confidence_notes: ["Extracted late payment fee and balance from redacted SMS."],
              pii_redacted_count: 2,
              pii_redacted_categories: ["phone", "otp_or_cvv"],
              requires_user_confirmation: true,
              model_id: "gemini-helium",
              api_version: "v1",
              interaction_id: "inter_intake_01",
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });

    render(
      <ChargeVerifierView
        products={[MOCK_PRODUCT]}
        presets={[]}
        onJumpToEvidence={vi.fn()}
      />,
    );

    await user.click(
      screen.getByRole("button", {
        name: /Paste Redacted Bank SMS or Drop Charge Screenshot/i,
      }),
    );

    const smsBox = screen.getByLabelText(/Bank SMS or Email Alert Text/i);
    await user.click(smsBox);
    await user.paste(
      "Alert: Rs. 1,062.00 Late Payment Fee debited on 15-May-2025. Call 9876543210 OTP 123456",
    );

    await user.click(screen.getByRole("button", { name: /Extract & Pre-fill/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/Auto-scrubbed 2 PII item\(s\) before AI/i),
      ).toBeInTheDocument();
    });

    // Fields are pre-filled for explicit review
    expect(screen.getByPlaceholderText("e.g. 1180.00")).toHaveValue("1062.00");
    expect(screen.getByPlaceholderText("e.g. 12500.00")).toHaveValue("12500.00");
    expect(screen.getByText(/Still needed: payment_credit_date/i)).toBeInTheDocument();

    // Strictly verify parse-intake was called and /verify was NEVER auto-executed
    const calledUrls = fetchMock.mock.calls.map(([u]) => String(u));
    expect(calledUrls).toContain("/api/charge-verifier/parse-intake");
    expect(calledUrls.some((u) => u.includes("/api/charge-verifier/verify"))).toBe(false);
  });

  it("downloads Forensic Evidence Dossier PDF via POST /api/charge-verifier/export-dossier", async () => {
    const user = userEvent.setup();
    const createObjectURLSpy = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValue("blob:http://localhost/dossier-test");
    const revokeObjectURLSpy = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    const anchorClickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/charge-verifier/verify")) {
        return Promise.resolve(
          new Response(JSON.stringify(MOCK_DISCREPANCY_RESP), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      if (url.includes("/api/charge-verifier/export-dossier")) {
        return Promise.resolve(
          new Response(new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d]), {
            status: 200,
            headers: {
              "Content-Type": "application/pdf",
              "Content-Disposition":
                'attachment; filename="crashlab-forensic-dossier-ver_001.pdf"',
            },
          }),
        );
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });

    render(
      <ChargeVerifierView
        products={[MOCK_PRODUCT]}
        presets={[MOCK_PRESET]}
        onJumpToEvidence={vi.fn()}
      />,
    );

    await user.click(screen.getByRole("button", { name: /Late Fee Slab Mismatch/i }));
    const dossierBtn = await screen.findByRole("button", {
      name: /Download Evidence Dossier \(PDF\)/i,
    });

    await user.click(dossierBtn);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/charge-verifier/export-dossier",
        expect.objectContaining({ method: "POST" }),
      );
      expect(createObjectURLSpy).toHaveBeenCalled();
      expect(anchorClickSpy).toHaveBeenCalled();
      expect(revokeObjectURLSpy).toHaveBeenCalledWith("blob:http://localhost/dossier-test");
    });
  });
});
