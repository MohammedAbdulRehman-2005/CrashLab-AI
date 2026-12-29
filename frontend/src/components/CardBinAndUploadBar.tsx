import { type ClipboardEvent, type FormEvent, useState } from "react";
import { CreditCard, FileUp, Search, ShieldCheck, SlidersHorizontal } from "lucide-react";
import { identifyCardBin } from "../api";
import type { BinLookupResponse, CardType } from "../types";
import { Badge, ErrorAlert } from "./ui";
import { BIN_VALIDATION_ERROR } from "../utils/verdictHumanizer";

interface Props {
  onBinMatched: (result: BinLookupResponse) => void;
  onRequestUploadModal: (prefill?: {
    issuer?: string;
    product?: string;
    cardType?: CardType;
  }) => void;
  onSwitchToManual: () => void;
}

/**
 * Formats detected BIN summary in crisp human-first form:
 * `<Issuer> · <Network> <Credit|Debit>` (e.g. `State Bank of India · RuPay Debit`,
 * `HDFC Bank · Visa Credit`).
 */
export function formatBinBadgeLabel(res: BinLookupResponse): string {
  const typeLabel =
    res.card_type === "debit" ? "Debit" : res.card_type === "credit" ? "Credit" : "Card";
  const networkPart =
    res.network && res.network !== "Unknown" ? `${res.network} ${typeLabel}` : typeLabel;
  if (res.issuer) {
    return `${res.issuer} · ${networkPart}`;
  }
  return networkPart;
}

export function CardBinAndUploadBar({
  onBinMatched,
  onRequestUploadModal,
  onSwitchToManual,
}: Props) {
  const [binInput, setBinInput] = useState("");
  const [binBusy, setBinBusy] = useState(false);
  const [binError, setBinError] = useState<string | null>(null);
  const [binResult, setBinResult] = useState<BinLookupResponse | null>(null);

  function handleBinChange(raw: string) {
    setBinError(null);
    const digitsOnly = raw.replace(/[\s-]/g, "");
    if (!digitsOnly) {
      setBinInput("");
      return;
    }
    if (!/^\d+$/.test(digitsOnly)) {
      setBinError(BIN_VALIDATION_ERROR);
      return;
    }
    if (digitsOnly.length > 8) {
      // Never retain >8 digits in state or logs
      setBinInput("");
      setBinResult(null);
      setBinError(BIN_VALIDATION_ERROR);
      return;
    }
    setBinInput(digitsOnly);
  }

  function handleBinPaste(e: ClipboardEvent<HTMLInputElement>) {
    const pasted = e.clipboardData.getData("text");
    const digitsOnly = pasted.replace(/[\s-]/g, "");
    if (!/^\d+$/.test(digitsOnly) || digitsOnly.length > 8) {
      e.preventDefault();
      setBinInput("");
      setBinResult(null);
      setBinError(BIN_VALIDATION_ERROR);
    }
  }

  async function handleIdentifyBin(e?: FormEvent) {
    e?.preventDefault();
    const cleaned = binInput.replace(/[\s-]/g, "");
    if (!/^\d{6,8}$/.test(cleaned)) {
      setBinError(BIN_VALIDATION_ERROR);
      return;
    }
    setBinBusy(true);
    setBinError(null);
    try {
      const res = await identifyCardBin(cleaned);
      setBinResult(res);
      if (res.registry_match) {
        onBinMatched(res);
      }
    } catch (err) {
      setBinResult(null);
      setBinError(err instanceof Error ? err.message : String(err));
    } finally {
      setBinBusy(false);
    }
  }

  const formattedPrefix =
    binInput.length > 4 ? `${binInput.slice(0, 4)} ${binInput.slice(4)}` : binInput;
  const maskedTail =
    binInput.length >= 8
      ? "•••• ••••"
      : binInput.length >= 6
        ? "•• •••• ••••"
        : "XXXX XX•• •••• ••••";

  return (
    <div className="space-y-3">
      <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3">
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <label
            htmlFor="bin-prefix-input"
            className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--ink-primary)]"
          >
            <CreditCard className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
            Enter First 6–8 Digits of Your Card
          </label>
          <span className="mono text-[10px] text-[var(--ink-muted)]">Credit or Debit</span>
        </div>

        <form onSubmit={(e) => void handleIdentifyBin(e)} className="mt-2.5 flex items-center gap-2">
          <div className="relative flex min-w-0 flex-1 items-center rounded-md border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-2.5 py-2 focus-within:border-[var(--border-strong)]">
            <input
              id="bin-prefix-input"
              type="text"
              inputMode="numeric"
              autoComplete="off"
              aria-label="First 6 to 8 card digits (BIN)"
              placeholder="e.g. 438628"
              value={binInput}
              onChange={(e) => handleBinChange(e.target.value)}
              onPaste={handleBinPaste}
              className="w-24 shrink-0 bg-transparent mono text-xs font-medium tracking-wider text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:outline-none tabular-nums"
            />
            <span
              aria-hidden="true"
              className="ml-auto hidden truncate mono text-[11px] tracking-wider text-[var(--ink-muted)] select-none sm:inline"
            >
              {binInput ? `${formattedPrefix} ${maskedTail}` : maskedTail}
            </span>
          </div>

          <button
            type="submit"
            disabled={binBusy || binInput.length < 6}
            className="cta-primary inline-flex shrink-0 items-center gap-1 rounded-md px-3.5 py-2 text-xs font-semibold transition-colors disabled:opacity-40"
          >
            <Search className="h-3.5 w-3.5" />
            {binBusy ? "Checking…" : "Identify"}
          </button>
        </form>

        <p className="mt-2 text-[11px] text-[var(--ink-muted)]">
          Checked using only the first 6–8 digits — never enter a full card number.
        </p>

        {binError && (
          <div className="mt-2.5">
            <ErrorAlert message={binError} onDismiss={() => setBinError(null)} />
          </div>
        )}
      </div>

      {/* Unmatched BIN Result (e.g. 817406 -> State Bank of India · RuPay Debit) */}
      {binResult && !binResult.registry_match && (
        <div
          data-testid="bin-identified-badge"
          className="space-y-2.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3 text-xs animate-stagger-1"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Badge
              tone="amber"
              icon={<ShieldCheck className="h-3.5 w-3.5 shrink-0" />}
            >
              {formatBinBadgeLabel(binResult)}
            </Badge>
            <span className="mono text-[10px] text-[var(--ink-muted)] tabular-nums">
              BIN {binResult.bin_prefix}••
            </span>
          </div>

          {binResult.upload_prompt && (
            <p className="text-xs leading-relaxed text-[var(--ink-secondary)]">
              {binResult.upload_prompt}
            </p>
          )}

          <div className="flex flex-wrap gap-2 pt-0.5">
            <button
              type="button"
              onClick={() =>
                onRequestUploadModal({
                  issuer: binResult.issuer ?? "",
                  product: binResult.product_hint ?? "",
                  cardType: binResult.card_type ?? "debit",
                })
              }
              className="cta-primary inline-flex flex-1 items-center justify-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors"
            >
              <FileUp className="h-3.5 w-3.5" />
              Upload Fee Schedule PDF
            </button>
            <button
              type="button"
              onClick={onSwitchToManual}
              className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-3 py-1.5 text-xs font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
            >
              <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
              Pick Bank Manually
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
