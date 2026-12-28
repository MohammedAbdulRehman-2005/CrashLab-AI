import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { TimeMachineView } from "../modules/TimeMachineView";
import { RegulatoryView } from "../modules/RegulatoryView";
import type { ProductCatalogEntry } from "../types";

const MOCK_PRODUCT: ProductCatalogEntry = {
  product_id: "hdfc-bank__personal-credit-card__mitc",
  issuer: "HDFC Bank",
  product_name: "HDFC Personal Credit Cards",
  variant: "MITC",
  version_count: 2,
  has_verified_rules: true,
  verified_rule_count: 8,
  earliest_effective_from: "2024-04-01",
  latest_effective_from: "2025-04-01",
  provenance_kinds: ["live_official_fetch"],
  is_demo_reference: false,
  latest_document_id: "doc_v2",
  latest_report_id: "rep_v2",
};

describe("TimeMachineView & RegulatoryView", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders contract timeline, before-vs-after diff, and strict abstention for unknown historical dates", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/time-machine/timeline")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              product_id: MOCK_PRODUCT.product_id,
              issuer: MOCK_PRODUCT.issuer,
              product_name: MOCK_PRODUCT.product_name,
              variant: MOCK_PRODUCT.variant,
              versions: [
                {
                  document_id: "doc_v1",
                  report_id: "rep_v1",
                  product_id: MOCK_PRODUCT.product_id,
                  issuer: MOCK_PRODUCT.issuer,
                  product_name: MOCK_PRODUCT.product_name,
                  variant: MOCK_PRODUCT.variant,
                  document_kind: "mitc",
                  title: "Schedule FY24-25",
                  provenance: "verified_demo_reference",
                  origin: "verified_reference_fixture",
                  source_url: null,
                  document_sha256: "1111111111111111",
                  publication_date: "2024-03-15",
                  effective_from: "2024-04-01",
                  effective_until: "2025-03-31",
                  is_verified_report: true,
                  verified_rule_count: 7,
                  total_rule_count: 7,
                  supersedes_document_ids: [],
                  superseded_by_document_ids: ["doc_v2"],
                  is_amendment: false,
                  is_hypothetical_demo: true,
                  date_notes: null,
                },
                {
                  document_id: "doc_v2",
                  report_id: "rep_v2",
                  product_id: MOCK_PRODUCT.product_id,
                  issuer: MOCK_PRODUCT.issuer,
                  product_name: MOCK_PRODUCT.product_name,
                  variant: MOCK_PRODUCT.variant,
                  document_kind: "revision_notice",
                  title: "Revised Schedule FY25-26",
                  provenance: "verified_demo_reference",
                  origin: "verified_reference_fixture",
                  source_url: null,
                  document_sha256: "2222222222222222",
                  publication_date: "2025-03-01",
                  effective_from: "2025-04-01",
                  effective_until: null,
                  is_verified_report: true,
                  verified_rule_count: 8,
                  total_rule_count: 8,
                  supersedes_document_ids: ["doc_v1"],
                  superseded_by_document_ids: [],
                  is_amendment: true,
                  is_hypothetical_demo: true,
                  date_notes: null,
                },
              ],
              supersession_edges: [{ from: "doc_v1", to: "doc_v2" }],
              notes: [],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      if (url.includes("/api/time-machine/diff")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              product_id: MOCK_PRODUCT.product_id,
              before_version: { document_id: "doc_v1" },
              after_version: { document_id: "doc_v2" },
              changed_count: 1,
              added_count: 0,
              removed_count: 0,
              unchanged_count: 5,
              summary: "1 contractual parameter modified.",
              diffs: [
                {
                  rule_type: "annual_fee_waiver",
                  field_path: "spend_threshold_inr",
                  change_kind: "modified",
                  before_value: "150000.00",
                  after_value: "200000.00",
                  before_rule_id: "r1",
                  after_rule_id: "r2",
                  before_evidence_ids: [],
                  after_evidence_ids: [],
                  before_quote: null,
                  after_quote: "Annual fee waiver threshold revised to Rs. 2,00,000.",
                  impact_summary: "Annual spend waiver threshold increased by ₹50,000.",
                },
              ],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      if (url.includes("/api/time-machine/match")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              status: "abstain_unknown_historical",
              product_id: MOCK_PRODUCT.product_id,
              as_of_date: "2021-06-15",
              matched_version: null,
              applicable_rule_ids: [],
              abstention_reason:
                "Date 2021-06-15 predates earliest known effective_from (2024-04-01); refusing to substitute current contract.",
              candidate_versions_checked: 2,
              product_exceptions_noted: [],
              amendment_precedence_applied: false,
              warnings: [],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });

    render(<TimeMachineView products={[MOCK_PRODUCT]} onJumpToEvidence={vi.fn()} />);

    await waitFor(
      () => {
        expect(screen.getByText(/Schedule FY24-25/i)).toBeInTheDocument();
        expect(screen.getByText(/Annual spend waiver threshold increased/i)).toBeInTheDocument();
      },
      { timeout: 5000 },
    );

    await user.click(screen.getByRole("button", { name: /Unknown Past \(2019-06-15\)/i }));
    await user.click(screen.getByRole("button", { name: /Test Historical Date Match/i }));

    await waitFor(() => {
      expect(screen.getByText(/Strict Abstention Triggered/i)).toBeInTheDocument();
      expect(screen.getByText(/refusing to substitute current contract/i)).toBeInTheDocument();
    });
  });

  it("renders curated RBI registry rules with official rbi.org.in links and runs scenario assessment", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = String(input);
      if (url.includes("/api/regulatory/rules")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              registry_version: "2024.03.07",
              count: 1,
              rules: [
                {
                  rbi_rule_id: "RBI_MD_CC_2022_P9B_III",
                  title: "3-Day Grace Period Before Past Due Reporting",
                  direction_name: "Master Direction – Credit Card and Debit Card",
                  circular_reference: "RBI/2022-23/92",
                  paragraph_reference: "Para 9(b)(iii)",
                  official_source_url:
                    "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12300",
                  effective_date: "2022-07-01",
                  amendment_date: "2024-03-07",
                  applicable_issuer_categories: ["scheduled_commercial_bank"],
                  excluded_issuer_categories: [],
                  applicable_products: ["credit_card"],
                  applicable_charge_types: ["late_payment_fee"],
                  summary: "Card-issuers must allow a 3-day grace period past payment due date.",
                  preconditions: ["Valid payment due date documented"],
                  exceptions: ["Grace days do not waive contractual interest where applicable"],
                  required_evidence_fields: ["payment_due_date", "payment_credit_date"],
                  assessment_criteria: "Check payment_credit_date - payment_due_date <= 3 days.",
                },
              ],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      if (url.includes("/api/regulatory/assess")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              assessed_at: "2026-12-28T10:00:00Z",
              registry_version: "2024.03.07",
              assessment_date: "2025-05-12",
              summary_counts: { potential_inconsistency: 1 },
              disclaimer: "Qualified regulatory assessment only; not legal advice.",
              findings: [
                {
                  rbi_rule_id: "RBI_MD_CC_2022_P9B_III",
                  title: "3-Day Grace Period Before Past Due Reporting",
                  paragraph_reference: "Para 9(b)(iii)",
                  circular_reference: "RBI/2022-23/92",
                  official_source_url:
                    "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12300",
                  effective_date: "2022-07-01",
                  status: "potential_inconsistency",
                  severity: "medium",
                  certainty: "high",
                  rationale: "Fee assessed 2 days after due date, within the 3-day RBI grace period.",
                  evidence_checked: ["payment_due_date", "fee_assessment_date"],
                  missing_evidence: [],
                  relevant_exceptions: [],
                  disclaimer: "Qualified check only.",
                },
              ],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });

    render(<RegulatoryView />);

    await waitFor(() => {
      expect(screen.getByText(/3-Day Grace Period Before Past Due Reporting/i)).toBeInTheDocument();
    });
    expect(screen.getByRole("link", { name: /rbi\.org\.in/i })).toHaveAttribute(
      "href",
      "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12300",
    );

    await user.click(screen.getByRole("button", { name: /Run Qualified Regulatory Assessment/i }));

    await waitFor(() => {
      expect(screen.getByText("Potential Inconsistency")).toBeInTheDocument();
      expect(screen.getByText(/Severity: Medium/i)).toBeInTheDocument();
      expect(screen.getByText(/Certainty: High/i)).toBeInTheDocument();
    });
  });
});
