/**
 * Deterministic-safe formatting & report export utilities.
 * Never performs floating-point arithmetic on INR currency strings; formats Decimal strings cleanly.
 */

export function formatInr(value: string | number | null | undefined, showSign = false): string {
  if (value === null || value === undefined || value === "") {
    return "—";
  }
  const raw = String(value).trim();
  if (!raw || raw === "NaN") return "—";

  const negative = raw.startsWith("-");
  const unsigned = raw.replace(/^[+-]/, "");
  const parts = unsigned.split(".");
  const intPart = parts[0] || "0";
  const fracPart = (parts[1] ?? "").padEnd(2, "0").slice(0, 2);

  // Indian numbering system formatting (e.g. 1,25,000.00) using string operations only
  let formattedInt = intPart;
  if (intPart.length > 3) {
    const lastThree = intPart.slice(-3);
    const rest = intPart.slice(0, -3);
    const groupedRest = rest.replace(/\B(?=(\d{2})+(?!\d))/g, ",");
    formattedInt = `${groupedRest},${lastThree}`;
  }

  const sign = negative ? "-" : showSign && unsigned !== "0" && unsigned !== "0.00" ? "+" : "";
  return `${sign}₹${formattedInt}.${fracPart}`;
}

export function formatPercent(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const num = Number(value);
  if (Number.isNaN(num)) return String(value);
  return `${num.toFixed(2)}%`;
}

export function formatRatioAsPercent(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const num = Number(value);
  if (Number.isNaN(num)) return String(value);
  // Ratios in [0, 1] scale to percentage
  const pct = num <= 1 && num >= 0 ? num * 100 : num;
  return `${pct.toFixed(1)}%`;
}

export function formatDateShort(value: string | null | undefined): string {
  if (!value) return "Unestablished";
  const trimmed = value.trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(trimmed)) return trimmed;
  try {
    const d = new Date(trimmed);
    if (Number.isNaN(d.getTime())) return trimmed;
    return d.toISOString().replace("T", " ").slice(0, 19) + " UTC";
  } catch {
    return trimmed;
  }
}

export function shortHash(hash: string | null | undefined, length = 12): string {
  if (!hash) return "—";
  if (hash.length <= length) return hash;
  return `${hash.slice(0, length)}…`;
}

export function formatHumanLabel(slug: string | null | undefined): string {
  if (!slug) return "Unknown";
  return slug
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

/**
 * Client-side defense-in-depth check for accidental PAN/card-number paste.
 * Mirrors backend PII guard (13-19 digits passing Luhn) so users get immediate privacy feedback.
 */
export function containsLikelyCardNumber(text: string): boolean {
  const candidates = text.match(/(?:\d[ -]?){13,19}/g);
  if (!candidates) return false;
  for (const raw of candidates) {
    const digits = raw.replace(/\D/g, "");
    if (digits.length < 13 || digits.length > 19) continue;
    let sum = 0;
    let alt = false;
    for (let i = digits.length - 1; i >= 0; i--) {
      let n = Number(digits[i]);
      if (alt) {
        n *= 2;
        if (n > 9) n -= 9;
      }
      sum += n;
      alt = !alt;
    }
    if (sum % 10 === 0) return true;
  }
  return false;
}

export async function copyToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fallback below
  }
  try {
    const el = document.createElement("textarea");
    el.value = text;
    el.setAttribute("readonly", "");
    el.style.position = "fixed";
    el.style.opacity = "0";
    document.body.appendChild(el);
    el.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(el);
    return ok;
  } catch {
    return false;
  }
}

export function downloadTextFile(filename: string, content: string, mimeType: string): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
