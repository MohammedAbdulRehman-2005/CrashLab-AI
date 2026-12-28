import { type CSSProperties, type ReactNode, useState } from "react";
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
  XCircle,
} from "lucide-react";
import { copyToClipboard, formatHumanLabel } from "../utils/format";

export type BadgeTone = "emerald" | "amber" | "rose" | "neutral" | "white";

const BADGE_STYLES: Record<BadgeTone, CSSProperties> = {
  emerald: {
    backgroundColor: "var(--sem-emerald-bg)",
    color: "var(--sem-emerald-ink)",
    borderColor: "var(--sem-emerald-border)",
  },
  amber: {
    backgroundColor: "var(--sem-amber-bg)",
    color: "var(--sem-amber-ink)",
    borderColor: "var(--sem-amber-border)",
  },
  rose: {
    backgroundColor: "var(--sem-rose-bg)",
    color: "var(--sem-rose-ink)",
    borderColor: "var(--sem-rose-border)",
  },
  neutral: {
    backgroundColor: "var(--bg-elevated)",
    color: "var(--ink-secondary)",
    borderColor: "var(--border-hairline)",
  },
  white: {
    backgroundColor: "var(--sem-white-bg)",
    color: "var(--sem-white-ink)",
    borderColor: "var(--sem-white-border)",
  },
};

export function Badge({
  tone = "neutral",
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
      style={BADGE_STYLES[tone]}
      className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] font-medium ${className}`}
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
        <Badge tone="neutral" icon={<Info className="h-3.5 w-3.5 shrink-0" />}>
          Not Applicable
        </Badge>
      );
    default:
      return <Badge tone="neutral">{formatHumanLabel(status)}</Badge>;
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
        <Badge tone="neutral" icon={<Info className="h-3.5 w-3.5 shrink-0" />}>
          Not Applicable
        </Badge>
      );
    default:
      return <Badge tone="neutral">{formatHumanLabel(status)}</Badge>;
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
  tone = "neutral",
}: {
  label: string;
  value: string;
  tone?: BadgeTone;
}) {
  const valueColor: Record<BadgeTone, string> = {
    emerald: "var(--sem-emerald-ink)",
    amber: "var(--sem-amber-ink)",
    rose: "var(--sem-rose-ink)",
    neutral: "var(--ink-primary)",
    white: "var(--ink-primary)",
  };
  return (
    <div className="flex flex-col rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-3 py-2">
      <span className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
        {label}
      </span>
      <span style={{ color: valueColor[tone] }} className="mt-0.5 text-xs font-medium">
        {formatHumanLabel(value)}
      </span>
    </div>
  );
}

export function impactTone(impact: string | null | undefined): BadgeTone {
  if (impact === "high") return "rose";
  if (impact === "medium") return "amber";
  if (impact === "low") return "neutral";
  return "neutral";
}

export function confidenceTone(confidence: string | null | undefined): BadgeTone {
  if (confidence === "high") return "emerald";
  if (confidence === "medium") return "white";
  if (confidence === "low" || confidence === "abstain") return "amber";
  return "neutral";
}

export function evidenceQualityTone(quality: string | null | undefined): BadgeTone {
  if (quality === "verified_primary") return "emerald";
  if (quality === "partial") return "amber";
  if (quality === "unverified" || quality === "missing") return "rose";
  return "neutral";
}

export function Panel({
  title,
  subtitle,
  actions,
  children,
  className = "",
  style,
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  style?: CSSProperties;
}) {
  return (
    <section
      style={style}
      className={`print-surface surface-card min-w-0 overflow-hidden rounded-lg border ${className}`}
    >
      {(title || actions) && (
        <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-[var(--border-hairline)] px-4 py-3">
          <div className="min-w-0">
            {title && (
              <h2 className="text-[13px] font-semibold tracking-tight text-[var(--ink-primary)]">
                {title}
              </h2>
            )}
            {subtitle && <p className="mt-0.5 text-[11px] text-[var(--ink-muted)]">{subtitle}</p>}
          </div>
          {actions && <div className="flex shrink-0 items-center gap-2 no-print">{actions}</div>}
        </div>
      )}
      <div className="p-4">{children}</div>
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
  accent?: "default" | "emerald" | "amber" | "rose";
}) {
  const valueColors = {
    default: "var(--ink-primary)",
    emerald: "var(--sem-emerald-ink)",
    amber: "var(--sem-amber-ink)",
    rose: "var(--sem-rose-ink)",
  };
  return (
    <div className="rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-3.5 py-2.5">
      <div className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
        {label}
      </div>
      <div
        style={{ color: valueColors[accent] }}
        className="mt-1 mono text-lg font-semibold tabular-nums"
      >
        {value}
      </div>
      {subtext && <div className="mt-0.5 text-[11px] text-[var(--ink-secondary)]">{subtext}</div>}
    </div>
  );
}

export function HypotheticalBanner({
  label = "Hypothetical Simulation",
}: {
  label?: string;
}) {
  return (
    <div
      style={{
        backgroundColor: "var(--sem-amber-bg)",
        borderColor: "var(--sem-amber-border)",
      }}
      className="flex items-center gap-2 rounded-md border px-3 py-2 text-xs text-[var(--ink-secondary)]"
    >
      <FlaskConical
        style={{ color: "var(--sem-amber-ink)" }}
        className="h-3.5 w-3.5 shrink-0"
      />
      <span>
        <strong style={{ color: "var(--sem-amber-ink)" }} className="font-medium">
          {label}:
        </strong>{" "}
        Deterministic model from verified contractual rules — not an actual billing statement.
      </span>
    </div>
  );
}

export function ErrorAlert({ message, onDismiss }: { message: string; onDismiss?: () => void }) {
  return (
    <div
      role="alert"
      style={{
        backgroundColor: "var(--sem-rose-bg)",
        borderColor: "var(--sem-rose-border)",
        color: "var(--ink-primary)",
      }}
      className="flex items-start justify-between gap-3 rounded-lg border px-3.5 py-2.5 text-xs"
    >
      <div className="flex items-start gap-2">
        <AlertCircle
          style={{ color: "var(--sem-rose-ink)" }}
          className="mt-0.5 h-3.5 w-3.5 shrink-0"
        />
        <div>
          <strong style={{ color: "var(--sem-rose-ink)" }} className="font-medium">
            Error:{" "}
          </strong>
          {message}
        </div>
      </div>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          style={{ color: "var(--sem-rose-ink)" }}
          className="shrink-0 rounded px-2 py-0.5 text-[11px] font-medium hover:underline"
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
    <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-[var(--border-hairline)] bg-[var(--bg-inset)] px-6 py-9 text-center">
      {icon && <div className="mb-2.5 text-[var(--ink-muted)]">{icon}</div>}
      <h3 className="text-xs font-semibold text-[var(--ink-primary)]">{title}</h3>
      <p className="mt-1 max-w-md text-xs text-[var(--ink-secondary)]">{description}</p>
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
      className={`inline-flex items-center gap-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs font-medium text-[var(--ink-primary)] transition-colors hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)] ${className}`}
    >
      {copied ? (
        <>
          <Check style={{ color: "var(--sem-emerald-ink)" }} className="h-3.5 w-3.5" />
          <span style={{ color: "var(--sem-emerald-ink)" }}>{copiedLabel}</span>
        </>
      ) : (
        <>
          <Copy className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
          <span>{label}</span>
        </>
      )}
    </button>
  );
}
