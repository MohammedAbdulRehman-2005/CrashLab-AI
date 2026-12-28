import { describe, expect, it } from "vitest";
import {
  containsLikelyCardNumber,
  formatInr,
  formatRatioAsPercent,
  shortHash,
} from "../utils/format";

describe("format utilities", () => {
  it("formats INR strings accurately with Indian digit grouping without float rounding errors", () => {
    expect(formatInr("0")).toBe("₹0.00");
    expect(formatInr("1180.00")).toBe("₹1,180.00");
    expect(formatInr("125000.5")).toBe("₹1,25,000.50");
    expect(formatInr("-590.25")).toBe("-₹590.25");
    expect(formatInr("590.00", true)).toBe("+₹590.00");
    expect(formatInr(null)).toBe("—");
  });

  it("formats ratio strings into percentage strings", () => {
    expect(formatRatioAsPercent("0.925")).toBe("92.5%");
    expect(formatRatioAsPercent(1)).toBe("100.0%");
    expect(formatRatioAsPercent(null)).toBe("—");
  });

  it("truncates SHA-256 digests cleanly", () => {
    expect(shortHash("abcdef0123456789abcdef", 10)).toBe("abcdef0123…");
    expect(shortHash(null)).toBe("—");
  });

  it("detects Luhn-valid 16-digit PANs while ignoring normal currency figures", () => {
    // 4111-1111-1111-1111 is a well-known Luhn-valid test number
    expect(containsLikelyCardNumber("4111 1111 1111 1111")).toBe(true);
    expect(containsLikelyCardNumber("12500.00")).toBe(false);
    expect(containsLikelyCardNumber("2025-05-15")).toBe(false);
  });
});
