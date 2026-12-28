import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SimulatorView } from "../modules/SimulatorView";
import type { ProductCatalogEntry, SimulatorResponse } from "../types";

const MOCK_PRODUCT: ProductCatalogEntry = {
  product_id: "icici-bank__coral-credit-card__mitc",
  issuer: "ICICI Bank",
  product_name: "ICICI Credit Cards (Master MITC)",
  variant: "General Personal",
  version_count: 2,
  has_verified_rules: true,
  verified_rule_count: 8,
  earliest_effective_from: "2024-04-01",
  latest_effective_from: "2025-04-01",
  provenance_kinds: ["live_official_fetch"],
  is_demo_reference: false,
  latest_document_id: "doc_icici_v2",
  latest_report_id: "rep_icici_v2",
};

describe("SimulatorView", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("recalculates deterministically via /api/simulator/run and separates cost horizons", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      if (url.includes("/api/simulator/run")) {
        const body = JSON.parse(String(init?.body ?? "{}")) as {
          charge_type?: string;
          annual_spend_inr?: string;
        };
        const waived =
          body.charge_type === "annual_fee_waiver" && Number(body.annual_spend_inr ?? 0) >= 200000;
        const resp: SimulatorResponse = {
          is_hypothetical_simulation: true,
          status: "computed",
          charge_type: (body.charge_type as SimulatorResponse["charge_type"]) ?? "late_payment_fee",
          cost_horizon: body.charge_type === "annual_fee_waiver" ? "subsequent_year" : "one_time",
          rounding_policy: {
            mode: "ROUND_HALF_UP",
            decimal_places: 2,
            currency: "INR",
            currency_unit_policy: "Decimal 2dp",
          },
          contract_version: null,
          version_match_status: "matched",
          rule_id: "rule_sim_1",
          rule_summary: "Verified slab / waiver rule",
          base_amount_inr: waived ? "0.00" : "750.00",
          gst_amount_inr: waived ? "0.00" : "135.00",
          total_amount_inr: waived ? "0.00" : "885.00",
          rate_percent: null,
          waived,
          cost_breakdown_by_horizon:
            body.charge_type === "annual_fee_waiver"
              ? { subsequent_year: waived ? "0.00" : "1180.00" }
              : { one_time: "885.00" },
          calculation_steps: [
            {
              step: "deterministic_eval",
              description: "Evaluated verified rule",
              formula: waived ? "spend >= 200000 -> waived" : "750 + 18% GST = 885",
              value: waived ? "0.00 INR" : "885.00 INR",
              rule_id: "rule_sim_1",
              evidence_ids: [],
            },
          ],
          evidence_references: [],
          missing_fields: [],
          abstention_reason: null,
          disclaimer: "Hypothetical simulation only.",
        };
        return Promise.resolve(
          new Response(JSON.stringify(resp), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });

    render(<SimulatorView products={[MOCK_PRODUCT]} onJumpToEvidence={vi.fn()} />);

    // Initial late fee simulation
    await waitFor(() => {
      expect(screen.getAllByText("₹885.00").length).toBeGreaterThanOrEqual(1);
    });
    expect(screen.getByText(/Hypothetical Financial Simulation/i)).toBeInTheDocument();

    // Switch to Spend Waiver tab and set annual spend above threshold
    await user.click(screen.getByRole("tab", { name: /Spend Waiver/i }));
    const spendInput = screen.getByLabelText(/Exact Annual Qualifying Spend INR/i);
    await user.clear(spendInput);
    await user.type(spendInput, "250000");

    await waitFor(() => {
      expect(screen.getByText(/Waived under spend threshold/i)).toBeInTheDocument();
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/simulator/run",
      expect.objectContaining({ method: "POST" }),
    );
  });
});
