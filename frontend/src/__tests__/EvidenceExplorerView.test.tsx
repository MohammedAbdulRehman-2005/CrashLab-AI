import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EvidenceExplorerView } from "../modules/EvidenceExplorerView";
import type { CompilationReport, DocumentRecord } from "../types";

const MOCK_DOC: DocumentRecord = {
  document_id: "doc_sbi_kfs_01",
  issuer: "SBI Card",
  product_name: "SimplyCLICK Credit Card",
  variant: "KFS",
  document_kind: "kfs",
  title: "Key Fact Statement",
  source_url: "https://www.sbicard.com/sbi-card-en/assets/docs/pdf/kfs.pdf",
  redirect_chain: [],
  retrieved_at: "2026-12-28T08:00:00Z",
  document_sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  acquisition_method: "httpx_direct",
  provenance: "official_issuer_pdf",
  page_count: 3,
  publication_date: "2025-04-01",
  effective_from: "2025-04-01",
  effective_until: null,
  date_notes: null,
  security_summary: {
    file_size_bytes: 204800,
    page_count: 3,
    is_encrypted: false,
    has_javascript: false,
    has_launch_action: false,
    has_embedded_files: false,
    has_open_action: false,
    prompt_injection_signals: [],
    warnings: [],
  },
};

const MOCK_REPORT: CompilationReport = {
  report_id: "rep_01",
  document_id: "doc_sbi_kfs_01",
  document_sha256: MOCK_DOC.document_sha256,
  origin: "live_gemini_extracted",
  model_id: "gemini-helium",
  api_version: "v1",
  compiled_at: "2026-12-28T08:10:00Z",
  is_mock_or_fixture: false,
  summary_counts: { verified_textual_structural: 1, unverified: 0, rejected: 0 },
  rules: [
    {
      raw_rule_id: "rule_late_01",
      rule_type: "late_fee_slab",
      verification_status: "verified_textual_structural",
      textual_match_status: "exact_normalized_match",
      table_match_status: "matched_table",
      semantic_status: "passed",
      matched_page_number: 2,
      quote_bbox: [20, 100, 400, 150],
      crop_image_url:
        "/api/registry/documents/doc_sbi_kfs_01/pages/2/crop?bbox=20.00,100.00,400.00,150.00",
      issues: [],
      rule: {
        rule_id: "rule_late_01",
        rule_type: "late_fee_slab",
        issuer: "SBI Card",
        product_name: "SimplyCLICK Credit Card",
        contract_version_id: "doc_sbi_kfs_01",
        summary: "Late payment fee ₹750 for balances Rs. 10,001 to Rs. 25,000",
        parameters: { kind: "late_fee_slab" },
        citations: [
          {
            evidence_id: "ev_p2",
            document_id: "doc_sbi_kfs_01",
            page_number: 2,
            source_quote: "Rs. 10,001 to Rs. 25,000: Late Payment Charge Rs. 750",
          },
        ],
        origin: "live_gemini_extracted",
        verification_status: "verified_textual_structural",
      },
    },
  ],
  abstentions: [],
  document_effective_from: "2025-04-01",
  document_effective_until: null,
  document_publication_date: "2025-04-01",
  warnings: [],
};

describe("EvidenceExplorerView", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders empty state gracefully when no documents are registered", () => {
    render(
      <EvidenceExplorerView
        documents={[]}
        reports={[]}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
      />,
    );
    expect(screen.getByText(/No Contractual Documents Registered/i)).toBeInTheDocument();
  });

  it("loads PDF page images, switches pages via citation jump, zooms, and displays extracted fee tables", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify([
          {
            evidence_id: "ev_p1",
            document_id: "doc_sbi_kfs_01",
            page_number: 1,
            text: "Page 1 Summary",
            char_count: 14,
            has_text_layer: true,
            rendered_image_path: "/pages/1.png",
            image_width: 1200,
            image_height: 1600,
            tables: [],
          },
          {
            evidence_id: "ev_p2",
            document_id: "doc_sbi_kfs_01",
            page_number: 2,
            text: "Rs. 10,001 to Rs. 25,000: Late Payment Charge Rs. 750",
            char_count: 53,
            has_text_layer: true,
            rendered_image_path: "/pages/2.png",
            image_width: 1200,
            image_height: 1600,
            tables: [
              {
                table_id: "tbl_p2_0",
                page_number: 2,
                table_index: 0,
                headers: ["Total Amount Due", "Late Payment Fee"],
                rows: [["Rs. 10,001 to Rs. 25,000", "Rs. 750"]],
                bbox: [15, 90, 500, 260],
                crop_image_url:
                  "/api/registry/documents/doc_sbi_kfs_01/pages/2/crop?bbox=15.00,90.00,500.00,260.00",
              },
            ],
          },
        ]),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );

    render(
      <EvidenceExplorerView
        documents={[MOCK_DOC]}
        reports={[MOCK_REPORT]}
        onRefresh={vi.fn().mockResolvedValue(undefined)}
      />,
    );

    await waitFor(() => {
      const img = screen.getByRole("img", { name: /PDF page 1/i });
      expect(img).toHaveAttribute(
        "src",
        "/api/registry/documents/doc_sbi_kfs_01/pages/1/image",
      );
    });

    // Click citation jump to page 2
    await user.click(screen.getByRole("button", { name: /Jump to Page 2/i }));
    await waitFor(() => {
      const img = screen.getByRole("img", { name: /PDF page 2/i });
      expect(img).toHaveAttribute(
        "src",
        "/api/registry/documents/doc_sbi_kfs_01/pages/2/image",
      );
    });

    // Zoom in
    await user.click(screen.getByRole("button", { name: /Zoom in/i }));
    expect(screen.getByText("125%")).toBeInTheDocument();

    // Rule card displays real cropped PDF evidence PNG
    expect(
      screen.getByRole("img", { name: /Cropped PDF evidence for rule_late_01 on page 2/i }),
    ).toHaveAttribute(
      "src",
      "/api/registry/documents/doc_sbi_kfs_01/pages/2/crop?bbox=20.00,100.00,400.00,150.00",
    );

    // Switch to extracted fee tables tab and verify cropped table PNG + cells
    await user.click(screen.getByRole("button", { name: /Tables/i }));
    expect(
      screen.getByRole("img", { name: /Cropped fee table tbl_p2_0 on page 2/i }),
    ).toHaveAttribute(
      "src",
      "/api/registry/documents/doc_sbi_kfs_01/pages/2/crop?bbox=15.00,90.00,500.00,260.00",
    );
    expect(screen.getByText("Total Amount Due")).toBeInTheDocument();
    expect(screen.getByText("Rs. 750")).toBeInTheDocument();
  });
});
