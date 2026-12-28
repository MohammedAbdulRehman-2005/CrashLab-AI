import { type ReactNode, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  FileWarning,
  FlaskConical,
  HelpCircle,
  Info,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import { copyToClipboard, formatHumanLabel } from "../utils/format";

export type BadgeTone = "emerald" | "amber" | "rose" | "sky" | "slate" | "indigo";

const TONE_CLASSES: Record<BadgeTone, string> = {
  emerald: "bg-emerald-950/60 text-emerald-300 ring-emerald-500/30",
  amber: "bg-amber-950/60 text-amber-300 ring-amber-500/30",
  rose: "bg-rose-950/60 text-rose-300 ring-rose-500/30",
  sky: "bg-sky-950/60 text-sky-300 ring-sky-500/30",
  indigo: "bg-indigo-950/60 text-indigo-300 ring-indigo-500/30",
  slate: "bg-[#162033] text-[#94A3B8] ring-[#24324A]",
};

export function Badge({
  tone = "slate",
  icon,
  children,
  className = "",
}: {
  tone?: BadgeTone;
  icon?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium ring-1 ring-inset ${TONE_CLASSES[tone]} ${className}`}
    >
      {icon}
      {children}
    </span>
  );
}

export function FindingStatusBadge({ status }: { status: string }) {
  switch (status) {
    case "consistent":
      return (
        <Badge tone="emerald" icon={<CheckCircle2 className="h-3.5 w-3.5 shrink-0" />}>
          Consistent with Contract
        </Badge>
      );
    case "potential_discrepancy":
      return (
        <Badge tone="rose" icon={<XCircle className="h-3.5 w-3.5 shrink-0" />}>
          Potential Discrepancy
        </Badge>
      );
    case "insufficient_evidence":
      return (
        <Badge tone="amber" icon={<FileWarning className="h-3.5 w-3.5 shrink-0" />}>
          Insufficient Evidence
        </Badge>
      );
    case "unsupported_scenario":
      return (
        <Badge tone="amber" icon={<HelpCircle className="h-3.5 w-3.5 shrink-0" />}>
          Unsupported Scenario
        </Badge>
      );
    case "not_applicable":
      return (
        <Badge tone="slate" icon={<Info className="h-3.5 w-3.5 shrink-0" />}>
          Not Applicable
        </Badge>
      );
    default:
      return <Badge tone="slate">{formatHumanLabel(status)}</Badge>;
  }
}

export function RegulatoryStatusBadge({ status }: { status: string }) {
  switch (status) {
    case "consistent":
      return (
        <Badge tone="emerald" icon={<CheckCircle2 className="h-3.5 w-3.5 shrink-0" />}>
          Consistent
        </Badge>
      );
    case "potential_inconsistency":
      return (
        <Badge tone="rose" icon={<AlertTriangle className="h-3.5 w-3.5 shrink-0" />}>
          Potential Inconsistency
        </Badge>
      );
    case "insufficient_evidence":
      return (
        <Badge tone="amber" icon={<FileWarning className="h-3.5 w-3.5 shrink-0" />}>
          Insufficient Evidence
        </Badge>
      );
    case "not_applicable":
      return (
        <Badge tone="slate" icon={<Info className="h-3.5 w-3.5 shrink-0" />}>
          Not Applicable
        </Badge>
      );
    default:
      return <Badge tone="slate">{formatHumanLabel(status)}</Badge>;
  }
}

export function VerificationStatusBadge({ status }: { status: string }) {
  if (status === "verified_textual_structural") {
    return (
      <Badge tone="emerald" icon={<CheckCircle2 className="h-3.5 w-3.5 shrink-0" />}>
        Verified (Text + Table)
      </Badge>
    );
  }
  if (status === "rejected") {
    return (
      <Badge tone="rose" icon={<XCircle className="h-3.5 w-3.5 shrink-0" />}>
        Rejected
      </Badge>
    );
  }
  return (
    <Badge tone="amber" icon={<FileWarning className="h-3.5 w-3.5 shrink-0" />}>
      Unverified / Abstain
    </Badge>
  );
}

export function AttributePill({
  label,
  value,
  tone = "slate",
}: {
  label: string;
  value: string;
  tone?: BadgeTone;
}) {
  return (
    <div
      className={`flex flex-col rounded-lg px-3 py-2 ring-1 ring-inset ${TONE_CLASSES[tone]}`}
    >
      <span className="text-[10px] font-semibold uppercase tracking-wider opacity-75">
        {label}
      </span>
      <span className="mt-0.5 text-xs font-semibold">{formatHumanLabel(value)}</span>
    </div>
  );
}

export function impactTone(impact: string | null | undefined): BadgeTone {
  if (impact === "high") return "rose";
  if (impact === "medium") return "amber";
  if (impact === "low") return "sky";
  return "slate";
}

export function confidenceTone(confidence: string | null | undefined): BadgeTone {
  if (confidence === "high") return "emerald";
  if (confidence === "medium") return "sky";
  if (confidence === "low" || confidence === "abstain") return "amber";
  return "slate";
}

export function evidenceQualityTone(quality: string | null | undefined): BadgeTone {
  if (quality === "verified_primary") return "emerald";
  if (quality === "partial") return "amber";
  if (quality === "unverified" || quality === "missing") return "rose";
  return "slate";
}

export function Panel({
  title,
  subtitle,
  actions,
  children,
  className = "",
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`print-surface min-w-0 overflow-hidden rounded-xl border border-[#24324A] bg-[#0F1624] ${className}`}
    >
      {(title || actions) && (
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#1C2940] px-5 py-3.5">
          <div className="min-w-0">
            {title && (
              <h2 className="text-sm font-semibold tracking-tight text-[#F1F5F9]">{title}</h2>
            )}
            {subtitle && <p className="mt-0.5 text-xs text-[#94A3B8]">{subtitle}</p>}
          </div>
          {actions && <div className="flex shrink-0 items-center gap-2 no-print">{actions}</div>}
        </div>
      )}
      <div className="p-5">{children}</div>
    </section>
  );
}

export function MetricTile({
  label,
  value,
  subtext,
  accent = "default",
}: {
  label: string;
  value: ReactNode;
  subtext?: ReactNode;
  accent?: "default" | "emerald" | "amber" | "rose" | "sky";
}) {
  const valueColors = {
    default: "text-[#F1F5F9]",
    emerald: "text-emerald-400",
    amber: "text-amber-300",
    rose: "text-rose-400",
    sky: "text-sky-400",
  };
  return (
    <div className="rounded-lg border border-[#24324A] bg-[#162033]/70 px-4 py-3">
      <div className="text-[11px] font-medium uppercase tracking-wider text-[#94A3B8]">
        {label}
      </div>
      <div className={`mt-1 text-xl font-semibold tabular-nums ${valueColors[accent]}`}>
        {value}
      </div>
      {subtext && <div className="mt-1 text-[11px] text-[#94A3B8]">{subtext}</div>}
    </div>
  );
}

export function PrivacyNotice({ compact = false }: { compact?: boolean }) {
  if (compact) {
    return (
      <div
        role="note"
        aria-label="Privacy and non-identifying input notice"
        className="flex items-start gap-2.5 rounded-lg border border-[#24324A] bg-[#162033]/60 px-3.5 py-2.5 text-xs text-[#94A3B8]"
      >
        <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
        <p>
          <strong className="font-semibold text-[#F1F5F9]">Non-identifying inputs only:</strong>{" "}
          Never enter full card numbers (PAN), CVV, expiry dates, OTPs, or bank logins. Technical
          contractual verification — not legal advice.
        </p>
      </div>
    );
  }
  return (
    <div
      role="note"
      aria-label="Privacy and forensic scope notice"
      className="flex items-start gap-3 rounded-xl border border-amber-500/25 bg-amber-950/20 px-4 py-3 text-xs text-[#94A3B8]"
    >
      <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
      <p>
        <strong className="font-semibold text-[#F1F5F9]">Privacy &amp; Verification Boundary:</strong>{" "}
        CrashLab AI accepts only non-identifying scenario parameters and public contractual PDFs.
        Never enter full card numbers, CVV/CVC, expiry dates, bank login credentials, or personal
        statements. All deterministic calculations and regulatory checks are qualified technical
        assessments — not legal advice or definitive regulatory determinations.
      </p>
    </div>
  );
}

export function HypotheticalBanner({ label = "Hypothetical Demonstration Scenario" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 rounded-lg border border-amber-500/30 bg-amber-950/30 px-3.5 py-2 text-xs text-amber-200">
      <FlaskConical className="h-4 w-4 shrink-0 text-amber-400" />
      <span>
        <strong className="font-semibold">{label}:</strong> Modeled deterministically from
        verified contractual rules for educational/forensic comparison — not an actual customer
        billing record.
      </span>
    </div>
  );
}

export function ErrorAlert({ message, onDismiss }: { message: string; onDismiss?: () => void }) {
  return (
    <div
      role="alert"
      className="flex items-start justify-between gap-3 rounded-xl border border-rose-500/40 bg-rose-950/40 px-4 py-3 text-xs text-rose-200"
    >
      <div className="flex items-start gap-2.5">
        <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
        <div>
          <strong className="font-semibold text-rose-100">Request Error: </strong>
          {message}
        </div>
      </div>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          className="shrink-0 rounded px-2 py-0.5 text-[11px] font-medium text-rose-300 hover:bg-rose-900/50"
        >
          Dismiss
        </button>
      )}
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon?: ReactNode;
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-[#24324A] bg-[#0F1624]/60 px-6 py-10 text-center">
      {icon && <div className="mb-3 text-[#64748B]">{icon}</div>}
      <h3 className="text-sm font-semibold text-[#F1F5F9]">{title}</h3>
      <p className="mt-1 max-w-md text-xs text-[#94A3B8]">{description}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function CopyButton({
  text,
  label = "Copy",
  copiedLabel = "Copied",
  className = "",
}: {
  text: string;
  label?: string;
  copiedLabel?: string;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);

  async function handleCopy() {
    const ok = await copyToClipboard(text);
    if (ok) {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  }

  return (
    <button
      type="button"
      onClick={() => void handleCopy()}
      className={`inline-flex items-center gap-1.5 rounded-lg border border-[#24324A] bg-[#162033] px-3 py-1.5 text-xs font-medium text-[#F1F5F9] transition-colors hover:border-sky-500/50 hover:bg-[#1D2A42] ${className}`}
    >
      {copied ? (
        <>
          <Check className="h-3.5 w-3.5 text-emerald-400" />
          <span className="text-emerald-300">{copiedLabel}</span>
        </>
      ) : (
        <>
          <Copy className="h-3.5 w-3.5 text-[#94A3B8]" />
          <span>{label}</span>
        </>
      )}
    </button>
  );
}
