import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EvaluationLabView } from "../modules/EvaluationLabView";

describe("EvaluationLabView", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("displays honest 'Pending measurement' state when results are absent and never fabricates numbers", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/evaluation/latest")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              status: "pending_measurement",
              message: "No benchmark run recorded yet.",
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      if (url.includes("/api/evaluation/side-by-side/latest")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              status: "pending_measurement",
              message: "No live side-by-side run recorded yet.",
              direct_gemini: null,
              crashlab_compiler: null,
              carbon_synthesis: null,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      if (url.includes("/api/evaluation/dataset")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              dataset_version: "1.0.0",
              dataset_sha256: "abc123def4567890",
              total_cases: 28,
              splits: { dev: 14, held_out: 14 },
              categories: { late_fee_slab: 6 },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });

    render(<EvaluationLabView />);

    await waitFor(() => {
      expect(
        screen.getAllByRole("heading", { name: /Pending measurement/i }).length,
      ).toBeGreaterThanOrEqual(2);
    });
    expect(screen.getByText(/python -m eval\.runner/i)).toBeInTheDocument();
    expect(screen.getByText("28")).toBeInTheDocument();
    expect(screen.queryByText(/Baseline Comparison/i)).not.toBeInTheDocument();
  });

  it("renders measured A/B/C/D baseline comparison table, SVG charts, and case explorer", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/evaluation/latest")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              status: "measured",
              run_id: "run_2026_test",
              run_timestamp_utc: "2026-12-28T10:00:00Z",
              dataset_version: "1.0.0",
              dataset_sha256: "1234567890abcdef1234567890abcdef",
              sdk_version: "1.73.0",
              prompt_version: "v3.0",
              total_cases: 28,
              dev_cases: 14,
              held_out_cases: 14,
              models: { extraction_and_qa: "gemini-helium", synthesis: "gemini-4-carbon" },
              systems: {
                A: {
                  system_id: "A",
                  label: "Direct Gemini QA",
                  model_id: "gemini-helium",
                  total_cases: 28,
                  answered_cases: 28,
                  abstained_cases: 0,
                  end_to_end_accuracy: "0.5357",
                  conditional_accuracy: "0.5357",
                  answer_coverage: "1.0000",
                  answerable_coverage: "0.9474",
                  field_exact_match_accuracy: "0.6000",
                  rule_precision: "0.5500",
                  rule_recall: "0.5000",
                  rule_f1: "0.5238",
                  numerical_exact_match_end_to_end: "0.5000",
                  monetary_mae_inr: "145.50",
                  source_evidence_precision: "0.4000",
                  contract_version_selection_accuracy: "0.5000",
                  abstention_accuracy: "0.1000",
                  false_positive_rate: "0.3500",
                  false_negative_rate: "0.1500",
                  latency_p50_ms: "1120",
                  latency_p95_ms: "2150",
                  total_tokens: 18500,
                  estimated_cost_usd: "0.01240",
                },
                D: {
                  system_id: "D",
                  label: "Full CrashLab + Carbon",
                  model_id: "gemini-helium",
                  synthesis_model_id: "gemini-4-carbon",
                  total_cases: 28,
                  answered_cases: 22,
                  abstained_cases: 6,
                  end_to_end_accuracy: "0.9286",
                  conditional_accuracy: "0.9545",
                  answer_coverage: "0.7857",
                  answerable_coverage: "0.8947",
                  field_exact_match_accuracy: "0.9300",
                  rule_precision: "0.9600",
                  rule_recall: "0.9100",
                  rule_f1: "0.9343",
                  numerical_exact_match_end_to_end: "0.9286",
                  monetary_mae_inr: "0.00",
                  source_evidence_precision: "0.9800",
                  contract_version_selection_accuracy: "1.0000",
                  abstention_accuracy: "1.0000",
                  false_positive_rate: "0.0000",
                  false_negative_rate: "0.0455",
                  latency_p50_ms: "1650",
                  latency_p95_ms: "2980",
                  total_tokens: 21000,
                  synthesis_total_tokens: 9400,
                  estimated_cost_usd: "0.02410",
                },
              },
              splits: {
                held_out: {
                  D: {
                    system_id: "D",
                    label: "Full CrashLab + Carbon",
                    total_cases: 14,
                    answered_cases: 11,
                    abstained_cases: 3,
                    end_to_end_accuracy: "0.9286",
                    conditional_accuracy: "0.9091",
                    answer_coverage: "0.7857",
                    monetary_mae_inr: "0.00",
                  },
                },
              },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      if (url.includes("/api/evaluation/side-by-side/latest")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              status: "pending_measurement",
              direct_gemini: null,
              crashlab_compiler: null,
              carbon_synthesis: null,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      if (url.includes("/api/evaluation/cases")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              status: "measured",
              total: 1,
              cases: [
                {
                  case_id: "case_late_fee_01",
                  system_id: "D",
                  split: "held_out",
                  category: "late_fee_slab",
                  title: "SBI Card SimplyCLICK Late Fee Slab",
                  expected_outcome: "computed",
                  actual_outcome: "computed",
                  outcome_classification: "correct",
                  expected_amount_inr: "885.00",
                  actual_amount_inr: "885.00",
                  absolute_error_inr: "0.00",
                  latency_ms: "1420",
                },
              ],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      if (url.includes("/api/evaluation/dataset")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              dataset_version: "1.0.0",
              total_cases: 28,
              splits: { dev: 14, held_out: 14 },
              categories: { late_fee_slab: 6 },
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });

    render(<EvaluationLabView />);

    await waitFor(() => {
      expect(screen.getAllByText(/Direct Gemini QA/i).length).toBeGreaterThanOrEqual(1);
      expect(screen.getAllByText(/Full CrashLab \+ Carbon/i).length).toBeGreaterThanOrEqual(1);
    });

    expect(screen.getAllByText("₹145.50").length).toBeGreaterThanOrEqual(1);
    expect(await screen.findByText("case_late_fee_01")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Export CSV/i })).toHaveAttribute(
      "href",
      "/api/evaluation/export.csv",
    );

    // Dynamic Selective Risk–Coverage SVG chart renders exact coordinates from /api/evaluation/latest
    const riskChart = screen.getByTestId("risk-coverage-chart");
    expect(riskChart).toBeInTheDocument();
    const pointA = riskChart.querySelector('[data-system-point="A"]');
    const pointD = riskChart.querySelector('[data-system-point="D"]');
    expect(pointA).toHaveAttribute("data-coverage", "0.9474");
    expect(pointA).toHaveAttribute("data-fpr", "0.3500");
    expect(pointD).toHaveAttribute("data-coverage", "0.8947");
    expect(pointD).toHaveAttribute("data-fpr", "0.0000");

    await user.click(screen.getByRole("button", { name: /Held-Out Split/i }));
    await waitFor(() => {
      expect(screen.getByText("90.9%")).toBeInTheDocument();
    });
  });

  it("shows a clean error alert if the evaluation endpoint fails", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ detail: "Evaluation service unavailable" }), {
          status: 503,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );

    render(<EvaluationLabView />);

    await waitFor(() => {
      expect(screen.getAllByRole("alert")[0]).toHaveTextContent("Evaluation service unavailable");
    });
  });

  it("runs POST /api/evaluation/run-live side-by-side comparison and renders A vs C trace, schemas, tokens, and INR error", async () => {
    const user = userEvent.setup();
    const onJump = vi.fn();

    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      if (url.includes("/api/evaluation/latest")) {
        return Promise.resolve(
          new Response(JSON.stringify({ status: "pending_measurement" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      if (url.includes("/api/evaluation/dataset")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              dataset_version: "1.0.0",
              default_showcase_case_id: "ho_06_icici_mmt_pre_nov2026_historical_abstain",
              total_cases: 2,
              splits: { dev: 1, held_out: 1 },
              cases: [
                {
                  case_id: "sbi_fx_01",
                  split: "dev",
                  category: "forex_dcc",
                  issuer: "SBI Card",
                  product_name: "SBI Card Master MITC",
                  charge_type: "foreign_transaction_fee",
                  provenance_kind: "real_official_pdf_excerpt",
                  independent_validation_status: "verified",
                  expects_abstention: false,
                },
                {
                  case_id: "ho_06_icici_mmt_pre_nov2026_historical_abstain",
                  split: "held_out",
                  category: "historical_version_selection",
                  issuer: "ICICI Bank",
                  product_name: "ICICI Bank Master MITC",
                  charge_type: "forex_dcc_fee",
                  provenance_kind: "real_official_pdf_excerpt",
                  independent_validation_status: "verified",
                  expects_abstention: true,
                },
              ],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      if (url.includes("/api/evaluation/side-by-side/latest")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              status: "pending_measurement",
              direct_gemini: null,
              crashlab_compiler: null,
              carbon_synthesis: null,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      if (url.includes("/api/evaluation/run-live") && init?.method === "POST") {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              status: "measured",
              run_id: "live_sbs_20261228",
              run_timestamp_utc: "2026-12-28T10:15:00Z",
              case_id: "sbi_fx_01",
              expected_outcome: "computed",
              expected_amount_inr: "1032.50",
              source_document: {
                document_id: "doc_sbi_mitc",
                registry_document_id: "doc_sbi_mitc",
                issuer: "SBI Card",
                product_name: "SBI Card Master MITC",
                document_sha256: "969c162577a967e789",
                source_url: "https://www.sbicard.com/mitc.pdf",
                provenance: "live_official_fetch",
                pages_evaluated: [4],
              },
              direct_gemini: {
                system_id: "A",
                model_id: "gemini-helium",
                outcome: "computed",
                base_amount_inr: "875.00",
                gst_amount_inr: "0.00",
                total_amount_inr: "875.00",
                exact_inr_error: "157.50",
                evidence_verified_count: 0,
                evidence_total_count: 1,
                latency_ms: "980.00",
                latency_p50_ms: "980.00",
                latency_p95_ms: "980.00",
                input_tokens: 1200,
                output_tokens: 140,
                thought_tokens: 0,
                total_tokens: 1340,
                estimated_cost_usd: "0.000264",
                validation_failures: [],
                raw_response: { total_amount_inr: "875.00" },
              },
              crashlab_compiler: {
                system_id: "C",
                model_id: "gemini-helium",
                outcome: "computed",
                base_amount_inr: "875.00",
                gst_amount_inr: "157.50",
                total_amount_inr: "1032.50",
                exact_inr_error: "0.00",
                delta_vs_direct_gemini_inr: "157.50",
                evidence_verified_count: 2,
                evidence_total_count: 2,
                latency_ms: "1450.00",
                latency_p50_ms: "1450.00",
                latency_p95_ms: "1450.00",
                input_tokens: 1400,
                output_tokens: 280,
                thought_tokens: 0,
                total_tokens: 1680,
                estimated_cost_usd: "0.000378",
                validation_failures: [],
                raw_extracted_json: { rules: [{ rule_id: "fx_1" }] },
                compiled_rule_schemas: [{ rule_id: "fx_1", markup_percent: "3.50" }],
                decimal_calculation_trace: [
                  {
                    step: "forex_markup",
                    formula: "25000.00 * 3.50% = 875.00; + 18% GST = 1032.50",
                    value: "1032.50 INR",
                  },
                ],
                verified_citations: [
                  {
                    document_id: "doc_sbi_mitc",
                    registry_document_id: "doc_sbi_mitc",
                    page_number: 4,
                    source_quote: "Foreign Currency Transaction Fee: 3.5% + applicable GST",
                    quote_bbox: [30, 200, 520, 260],
                    crop_image_url:
                      "/api/registry/documents/doc_sbi_mitc/pages/4/crop?bbox=30.00,200.00,520.00,260.00",
                  },
                ],
              },
              carbon_synthesis: null,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });

    render(<EvaluationLabView onJumpToEvidence={onJump} />);

    await waitFor(() => {
      expect(screen.getByLabelText(/Live Side-by-Side Case/i)).toHaveValue(
        "ho_06_icici_mmt_pre_nov2026_historical_abstain",
      );
      expect(screen.getByRole("button", { name: /Run Live Side-by-Side/i })).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /Run Live Side-by-Side/i }));

    await waitFor(() => {
      expect(screen.getByText("₹1,032.50")).toBeInTheDocument();
      expect(screen.getByText("₹875.00")).toBeInTheDocument();
    });

    expect(screen.getByText(/Step-by-Step Python Decimal Trace/i)).toBeInTheDocument();
    expect(screen.getByText(/Compiled Pydantic Rule Schemas \(1\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Raw Extracted JSON \(Gemini Helium\)/i)).toBeInTheDocument();
    expect(
      screen.getByRole("img", { name: /Cropped live side-by-side PDF evidence on page 4/i }),
    ).toHaveAttribute(
      "src",
      "/api/registry/documents/doc_sbi_mitc/pages/4/crop?bbox=30.00,200.00,520.00,260.00",
    );

    await user.click(screen.getByRole("button", { name: /Inspect PDF Page 4/i }));
    expect(onJump).toHaveBeenCalledWith(
      expect.objectContaining({
        documentId: "doc_sbi_mitc",
        pageNumber: 4,
      }),
    );
  });

  it("displays real structured error on POST /api/evaluation/run-live failure without fabricating results", async () => {
    const user = userEvent.setup();

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/evaluation/run-live")) {
        return Promise.resolve(
          new Response(JSON.stringify({ detail: "Live Gemini quota exceeded (502)" }), {
            status: 502,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify({ status: "pending_measurement" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    });

    render(<EvaluationLabView />);
    await user.click(screen.getByRole("button", { name: /Run Live Side-by-Side/i }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("Live Gemini quota exceeded (502)");
    });
  });
});
