import type { ChargeVerificationResponse } from "../types";
import { formatHumanLabel, formatInr } from "./format";

export const BIN_VALIDATION_ERROR =
  "Enter only the first 6\u20138 digits (BIN) \u2014 never a full card number";

export function isBenefitVerification(result: ChargeVerificationResponse): boolean {
  return (
    result.financial_direction === "benefit" ||
    result.charge_type === "cashback_cap_exclusion"
  );
}

export function humanContractTitle(result: ChargeVerificationResponse): string {
  const cv =
    result.inherited_master_mitc_document ??
    result.applicable_contract_version ??
    result.primary_product_document;
  if (!cv) return "the applicable card schedule";
  if (cv.issuer && cv.product_name) {
    return `${cv.issuer} \u2014 ${cv.product_name}`;
  }
  return cv.title || cv.product_name || cv.issuer;
}

/**
 * Strips raw internal compiler/report/document IDs (`rep_doc_...`, `doc_...`, `(report_id=...)`)
 * from consumer-facing headline prose while preserving exact Decimal INR figures, dates, and percentages.
 */
export function humanizeContractText(
  text: string | null | undefined,
  result: ChargeVerificationResponse,
): string {
  if (!text) return "";
  const title = humanContractTitle(result);
  let cleaned = text;
  cleaned = cleaned.replace(/\(\s*(?:report_id|document_id|rule_id)\s*=\s*[^)]+\)/gi, "");
  cleaned = cleaned.replace(/\brep_doc_[A-Za-z0-9_-]+\b/g, title);
  cleaned = cleaned.replace(/\brep_[A-Za-z0-9_-]{6,}\b/g, title);
  cleaned = cleaned.replace(/\bdoc_[A-Za-z0-9_]{6,}\b/g, title);
  cleaned = cleaned.replace(/\brule_[A-Za-z0-9_-]{4,}\b/g, "the governing contract clause");
  cleaned = cleaned.replace(/\s{2,}/g, " ").replace(/\s+([.,;:])/g, "$1").trim();
  return cleaned;
}

export function buildExecutiveHeadline(result: ChargeVerificationResponse): {
  headline: string;
  tone: "emerald" | "rose" | "amber" | "neutral";
} {
  const isBenefit = isBenefitVerification(result);
  const diffNum =
    result.monetary_difference_inr !== null && result.monetary_difference_inr !== undefined
      ? Number(result.monetary_difference_inr)
      : null;
  const absDiff =
    result.monetary_difference_inr != null
      ? formatInr(String(Math.abs(Number(result.monetary_difference_inr)).toFixed(2)))
      : null;

  if (result.finding_status === "consistent") {
    return {
      headline: isBenefit
        ? "Cashback Matches Contract \u2014 \u20b90.00 Difference"
        : "Charge Matches Contract \u2014 \u20b90.00 Difference",
      tone: "emerald",
    };
  }

  if (result.finding_status === "potential_discrepancy") {
    if (isBenefit) {
      if (diffNum !== null && diffNum < 0 && absDiff) {
        return {
          headline: `Cashback Shortfall of ${absDiff}`,
          tone: "rose",
        };
      }
      if (diffNum !== null && diffNum > 0 && absDiff) {
        return {
          headline: `Cashback Exceeds Contract by ${absDiff}`,
          tone: "amber",
        };
      }
      return {
        headline: "Potential Cashback Discrepancy",
        tone: "rose",
      };
    }

    if (diffNum !== null && diffNum > 0 && absDiff) {
      return {
        headline: `Overcharged by ${absDiff}`,
        tone: "rose",
      };
    }
    if (diffNum !== null && diffNum < 0 && absDiff) {
      return {
        headline: `Billed ${absDiff} Below Contract`,
        tone: "amber",
      };
    }
    return {
      headline: "Potential Contractual Discrepancy",
      tone: "rose",
    };
  }

  if (
    result.finding_status === "insufficient_evidence" ||
    result.finding_status === "unsupported_scenario"
  ) {
    if (result.missing_information.length > 0 && result.version_match_status === "matched") {
      return {
        headline: "Cannot Verify \u2014 Missing Inputs",
        tone: "amber",
      };
    }
    return {
      headline: "Cannot Verify \u2014 Missing Schedule",
      tone: "amber",
    };
  }

  return {
    headline: `${formatHumanLabel(result.charge_type)} \u2014 ${formatHumanLabel(result.finding_status)}`,
    tone: "neutral",
  };
}

export function buildPlainEnglishSummary(result: ChargeVerificationResponse): string {
  const cleanedReason = humanizeContractText(result.abstention_or_status_reason, result);
  const contractName = humanContractTitle(result);
  const isBenefit = isBenefitVerification(result);
  const expected =
    result.expected_charge_compared_inr ??
    (result.tax_included_in_reported
      ? result.expected_total_charge_inr
      : result.expected_base_charge_inr);

  if (result.finding_status === "consistent" && expected != null) {
    if (isBenefit) {
      return `Your credited cashback of ${formatInr(result.reported_charge_inr)} matches the expected contractual benefit of ${formatInr(expected)} under ${contractName}.`;
    }
    return `Your billed charge of ${formatInr(result.reported_charge_inr)} matches the verified schedule amount of ${formatInr(expected)} under ${contractName}${
      result.expected_base_charge_inr && result.expected_gst_inr
        ? ` (${formatInr(result.expected_base_charge_inr)} base + ${formatInr(result.expected_gst_inr)} GST)`
        : ""
    }.`;
  }

  if (result.finding_status === "potential_discrepancy" && expected != null) {
    if (isBenefit) {
      return `Under ${contractName}, the expected cashback benefit is ${formatInr(expected)}, compared to ${formatInr(result.reported_charge_inr)} credited (difference of ${formatInr(result.monetary_difference_inr, true)}). ${cleanedReason}`;
    }
    return `Under ${contractName}, the expected contractual charge is ${formatInr(expected)}, compared to ${formatInr(result.reported_charge_inr)} billed (difference of ${formatInr(result.monetary_difference_inr, true)}).`;
  }

  return cleanedReason || `Verification could not be completed against ${contractName}.`;
}

export function buildSimpleMathEquation(result: ChargeVerificationResponse): string | null {
  const isBenefit = isBenefitVerification(result);
  const expected =
    result.expected_charge_compared_inr ??
    (result.tax_included_in_reported
      ? result.expected_total_charge_inr
      : result.expected_base_charge_inr);

  if (expected == null) return null;

  if (isBenefit) {
    return `Expected Cashback ${formatInr(expected)} vs. Credited ${formatInr(result.reported_charge_inr)} \u2192 Difference ${formatInr(result.monetary_difference_inr, true)}`;
  }

  if (result.expected_base_charge_inr != null && result.expected_gst_inr != null) {
    return `Base ${formatInr(result.expected_base_charge_inr)} + GST ${formatInr(result.expected_gst_inr)} = ${formatInr(result.expected_total_charge_inr ?? expected)} (Billed ${formatInr(result.reported_charge_inr)} \u2192 Diff ${formatInr(result.monetary_difference_inr, true)})`;
  }

  return `Expected ${formatInr(expected)} vs. Billed ${formatInr(result.reported_charge_inr)} \u2192 Diff ${formatInr(result.monetary_difference_inr, true)}`;
}
