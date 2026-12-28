import { Download, FileCode2, FileText, Mail, Printer } from "lucide-react";
import type { ChargeVerificationResponse } from "../types";
import { CopyButton, Panel } from "./ui";
import {
  downloadTextFile,
  formatHumanLabel,
  formatInr,
  shortHash,
} from "../utils/format";

export function buildClarificationRequestText(result: ChargeVerificationResponse): string {
  if (result.carbon_synthesis?.consumer_clarification_request_text?.trim()) {
    return result.carbon_synthesis.consumer_clarification_request_text.trim();
  }
  if (result.consumer_clarification_template?.trim()) {
    return result.consumer_clarification_template.trim();
  }

  const isBenefit =
    result.financial_direction === "benefit" ||
    result.charge_type === "cashback_cap_exclusion";
  const version = result.applicable_contract_version;
  const issuer = version?.issuer ?? "Card Issuer";
  const product = version?.product_name ?? "Credit Card";
  const chargeLabel = formatHumanLabel(result.charge_type);
  const taxBasis = result.tax_included_in_reported
    ? "inclusive of applicable GST"
    : "excluding GST";

  const lines: string[] = [
    `Subject: Clarification Request Regarding ${chargeLabel} on ${product}`,
    "",
    `Dear ${issuer} Customer Care Team,`,
    "",
    isBenefit
      ? `I am writing to politely request clarification regarding the ${chargeLabel.toLowerCase()} benefit credited on my ${product} account.`
      : `I am writing to politely request clarification regarding a ${chargeLabel.toLowerCase()} reflected on my ${product} account.`,
    "",
    isBenefit
      ? "Summary of Non-Identifying Cashback / Benefit Details:"
      : "Summary of Non-Identifying Charge Details:",
    `- Category: ${chargeLabel}`,
    isBenefit
      ? `- Credited Cashback / Benefit: ${formatInr(result.reported_charge_inr)}`
      : `- Billed / Reported Charge (${taxBasis}): ${formatInr(result.reported_charge_inr)}`,
    isBenefit
      ? `- Expected Cashback / Benefit: ${formatInr(result.expected_charge_compared_inr ?? result.expected_total_charge_inr ?? result.expected_base_charge_inr)}`
      : `- Expected Contractual Charge (${taxBasis}): ${formatInr(result.expected_charge_compared_inr ?? result.expected_total_charge_inr ?? result.expected_base_charge_inr)}`,
    isBenefit
      ? `- Cashback / Benefit Difference: ${formatInr(result.monetary_difference_inr, true)}`
      : `- Observed Monetary Difference: ${formatInr(result.monetary_difference_inr, true)}`,
  ];

  if (version) {
    lines.push(
      `- Referenced Public Schedule: ${version.document_kind} (Effective from: ${version.effective_from ?? "unestablished"}, SHA-256: ${shortHash(version.document_sha256, 12)})`,
    );
  }

  if (result.evidence_references.length > 0) {
    lines.push("", "Referenced Schedule Excerpt(s):");
    for (const ref of result.evidence_references.slice(0, 2)) {
      lines.push(`- Page ${ref.page_number}: "${ref.source_quote}"`);
    }
  }

  lines.push(
    "",
    "Could you please share the exact fee slab, calculation breakdown, GST treatment, and applicable Schedule of Charges / MITC revision date used to compute this entry?",
    "",
    "Thank you for your assistance.",
    "",
    "Sincerely,",
    "[Cardholder Name — do not include full card number, CVV, or PIN]",
  );

  return lines.join("\n");
}

export function buildMarkdownReport(result: ChargeVerificationResponse): string {
  const isBenefit =
    result.financial_direction === "benefit" ||
    result.charge_type === "cashback_cap_exclusion";
  const taxBasis = result.tax_included_in_reported ? "Tax Included" : "Tax Excluded";
  const ver = result.applicable_contract_version;
  const lines: string[] = [
    isBenefit
      ? "# CrashLab AI v3 — Cashback / Benefit Verification Report"
      : "# CrashLab AI v3 — Charge Verification Report",
    "",
    `- **Verification ID**: \`${result.verification_id}\``,
    `- **Product**: ${ver ? `${ver.issuer} ${ver.product_name}` : "Unmatched"}`,
    `- **Category**: ${formatHumanLabel(result.charge_type)} (\`${result.cost_horizon}\`, direction: \`${result.financial_direction ?? (isBenefit ? "benefit" : "charge")}\`)`,
    `- **Scenario Type**: ${result.is_hypothetical_simulation ? "Hypothetical Demonstration / Simulation" : "Non-Identifying User Scenario"}`,
    `- **Finding Status**: \`${result.finding_status}\``,
    `- **Financial Impact**: \`${result.financial_impact}\` | **Confidence**: \`${result.confidence}\` | **Evidence Quality**: \`${result.evidence_quality}\``,
    "",
    "## Monetary Comparison (INR)",
    "",
    "| Metric | Amount (INR) |",
    "| --- | ---: |",
    ...(isBenefit
      ? [
          `| Credited Cashback / Benefit | ${formatInr(result.reported_charge_inr)} |`,
          `| Expected Cashback / Benefit | ${formatInr(result.expected_charge_compared_inr ?? result.expected_total_charge_inr ?? result.expected_base_charge_inr)} |`,
          `| **Cashback / Benefit Difference** | **${formatInr(result.monetary_difference_inr, true)}** |`,
        ]
      : [
          `| Billed / Reported Charge (${taxBasis}) | ${formatInr(result.reported_charge_inr)} |`,
          `| Expected Base Charge | ${formatInr(result.expected_base_charge_inr)} |`,
          `| Expected GST | ${formatInr(result.expected_gst_inr)} |`,
          `| Expected Total (Incl. GST) | ${formatInr(result.expected_total_charge_inr)} |`,
          `| Expected Compared (${taxBasis}) | ${formatInr(result.expected_charge_compared_inr)} |`,
          `| **Exact Monetary Difference** | **${formatInr(result.monetary_difference_inr, true)}** |`,
        ]),
    "",
    `> ${result.abstention_or_status_reason}`,
    "",
  ];

  if (ver) {
    lines.push(
      "## Applicable Contract Version",
      "",
      `- Match Status: \`${result.version_match_status}\``,
      `- Document ID: \`${ver.document_id}\``,
      `- Effective Period: \`${ver.effective_from ?? "unestablished"}\` to \`${ver.effective_until ?? "current"}\``,
      `- SHA-256: \`${ver.document_sha256}\``,
      "",
    );
  }

  if (result.calculation_steps.length > 0) {
    lines.push("## Deterministic Decimal Calculation Trace", "");
    result.calculation_steps.forEach((step, idx) => {
      lines.push(
        `${idx + 1}. **${step.step}** (${step.description}): \`${step.formula}\` → **${step.value}**${step.rule_id ? ` [rule \`${step.rule_id}\`]` : ""}`,
      );
    });
    lines.push("");
  }

  if (result.missing_information.length > 0) {
    lines.push("## Missing Information Checklist", "");
    for (const item of result.missing_information) {
      lines.push(`- [ ] ${item}`);
    }
    lines.push("");
  }

  if (result.evidence_references.length > 0) {
    lines.push("## Source Evidence Citations", "");
    for (const ref of result.evidence_references) {
      lines.push(
        `- **Document** \`${ref.document_id}\`, **Page ${ref.page_number}**: "${ref.source_quote}"`,
      );
    }
    lines.push("");
  }

  if (result.regulatory_findings.length > 0) {
    lines.push("## Curated RBI Regulatory Findings (Qualified)", "");
    for (const rf of result.regulatory_findings) {
      lines.push(
        `- **${rf.title}** (${rf.paragraph_reference}) — Status: \`${rf.status}\`, Severity: \`${rf.severity}\`, Certainty: \`${rf.certainty}\` — ${rf.rationale} ([RBI Source](${rf.official_source_url}))`,
      );
    }
    lines.push("");
  }

  lines.push(
    "## Consumer Issuer Clarification Request",
    "",
    "```text",
    buildClarificationRequestText(result),
    "```",
    "",
    `> **Disclaimer:** ${result.disclaimer}`,
  );

  return lines.join("\n");
}

export function ExportPanel({ result }: { result: ChargeVerificationResponse }) {
  const clarificationText = buildClarificationRequestText(result);

  function handleDownloadJson() {
    downloadTextFile(
      `crashlab-verification-${result.charge_type}-${result.verification_id}.json`,
      JSON.stringify(result, null, 2),
      "application/json",
    );
  }

  function handleDownloadMarkdown() {
    downloadTextFile(
      `crashlab-verification-${result.charge_type}-${result.verification_id}.md`,
      buildMarkdownReport(result),
      "text/markdown",
    );
  }

  return (
    <Panel
      title={
        <span className="inline-flex items-center gap-2">
          <Mail className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
          Export &amp; Issuer Clarification Request
        </span>
      }
      subtitle="Client-side export only — never auto-submits complaints and requires no login."
      actions={
        <div className="flex flex-wrap items-center gap-1.5">
          <CopyButton
            text={clarificationText}
            label="Copy Clarification Draft"
            copiedLabel="Draft Copied"
          />
          <button
            type="button"
            onClick={handleDownloadJson}
            className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink-primary)] transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)]"
          >
            <FileCode2 className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
            JSON
          </button>
          <button
            type="button"
            onClick={handleDownloadMarkdown}
            className="inline-flex items-center gap-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink-primary)] transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)]"
          >
            <FileText className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
            Markdown
          </button>
          <button
            type="button"
            onClick={() => window.print()}
            className="cta-primary inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium transition-colors"
          >
            <Printer className="h-3.5 w-3.5" />
            Print
          </button>
        </div>
      }
    >
      <div className="space-y-2.5">
        <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5 mono text-[11px] leading-relaxed text-[var(--ink-secondary)]">
          {clarificationText}
        </pre>
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--ink-muted)]">
          <span>Review dates and INR amounts offline against your statement before sending.</span>
          <span className="inline-flex items-center gap-1">
            <Download className="h-3 w-3" />
            Local draft
          </span>
        </div>
      </div>
    </Panel>
  );
}
