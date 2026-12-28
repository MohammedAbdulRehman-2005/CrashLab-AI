import { type MouseEvent, type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle2, FileText, ShieldCheck } from "lucide-react";
import type { ContractVersionSummary, ProductCatalogEntry } from "../types";
import { shortHash } from "../utils/format";

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/**
 * Institutional 3D perspective tilt wrapper (Stripe / Linear precision).
 * Applies subtle pointer-tracked rotateX/rotateY (±maxTilt deg) with a
 * soft radial specular glare and clean reset on leave. Automatically
 * disabled under prefers-reduced-motion: reduce.
 */
export function Tilt3DCard({
  children,
  className = "",
  maxTilt = 5,
  liftPx = 2,
  glare = true,
  disabled = false,
}: {
  children: ReactNode;
  className?: string;
  maxTilt?: number;
  liftPx?: number;
  glare?: boolean;
  disabled?: boolean;
}) {
  const cardRef = useRef<HTMLDivElement | null>(null);
  const [reducedMotion, setReducedMotion] = useState(false);
  const [tilt, setTilt] = useState({ rx: 0, ry: 0, gx: 50, gy: 50, active: false });

  useEffect(() => {
    setReducedMotion(prefersReducedMotion());
  }, []);

  const isDisabled = disabled || reducedMotion;

  const handleMouseMove = useCallback(
    (e: MouseEvent<HTMLDivElement>) => {
      if (isDisabled || !cardRef.current) return;
      const rect = cardRef.current.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const px = (e.clientX - rect.left) / rect.width;
      const py = (e.clientY - rect.top) / rect.height;
      const nx = Math.max(-1, Math.min(1, (px - 0.5) * 2));
      const ny = Math.max(-1, Math.min(1, (py - 0.5) * 2));
      setTilt({
        rx: Number((-ny * maxTilt).toFixed(2)),
        ry: Number((nx * maxTilt).toFixed(2)),
        gx: Math.round(px * 100),
        gy: Math.round(py * 100),
        active: true,
      });
    },
    [isDisabled, maxTilt],
  );

  const handleMouseLeave = useCallback(() => {
    setTilt((prev) => (prev.active ? { rx: 0, ry: 0, gx: 50, gy: 50, active: false } : prev));
  }, []);

  const transformStyle = isDisabled
    ? undefined
    : tilt.active
      ? `rotateX(${tilt.rx}deg) rotateY(${tilt.ry}deg) translateY(-${liftPx}px)`
      : "rotateX(0deg) rotateY(0deg) translateY(0px)";

  return (
    <div className="tilt-3d-root min-w-0">
      <div
        ref={cardRef}
        onMouseMove={handleMouseMove}
        onMouseLeave={handleMouseLeave}
        style={transformStyle ? { transform: transformStyle } : undefined}
        className={`tilt-3d-inner relative ${className}`}
      >
        {children}
        {glare && !isDisabled && (
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 rounded-[inherit] transition-opacity duration-200"
            style={{
              opacity: tilt.active ? 1 : 0,
              background: `radial-gradient(circle at ${tilt.gx}% ${tilt.gy}%, var(--pass-glare), transparent 62%)`,
            }}
          />
        )}
      </div>
    </div>
  );
}

/**
 * Interactive 3D Non-Identifying Contract Pass.
 * Displays ONLY public verified contract metadata (issuer, product/variant,
 * verified rule count, effective window, SHA-256 prefix) — strictly ZERO
 * card numbers, PAN, CVV, expiry, or personal credentials.
 */
export function Contract3DPass({
  product,
  contractVersion,
  compact = false,
}: {
  product?: ProductCatalogEntry | null;
  contractVersion?: ContractVersionSummary | null;
  compact?: boolean;
}) {
  const issuer = contractVersion?.issuer ?? product?.issuer ?? "Registered Issuer";
  const productName =
    contractVersion?.product_name ?? product?.product_name ?? "Public Credit Card Schedule";
  const variant = contractVersion?.variant ?? product?.variant ?? null;
  const verifiedRules =
    contractVersion?.verified_rule_count ?? product?.verified_rule_count ?? 0;
  const effectiveFrom =
    contractVersion?.effective_from ?? product?.latest_effective_from ?? "Unestablished";
  const effectiveUntil = contractVersion?.effective_until ?? "Current";
  const fingerprint = contractVersion?.document_sha256
    ? shortHash(contractVersion.document_sha256, 12)
    : product?.latest_document_id
      ? shortHash(product.latest_document_id, 14)
      : "Public Registry";
  const docKind = contractVersion?.document_kind ?? "MITC / KFS";
  const isVerified = contractVersion
    ? contractVersion.is_verified_report
    : Boolean(product?.has_verified_rules);

  if (compact) {
    return (
      <Tilt3DCard maxTilt={4} liftPx={1.5} className="contract-pass-surface rounded-lg px-3.5 py-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <div className="flex min-w-0 items-center gap-2.5">
            <div
              aria-hidden="true"
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border"
              style={{
                background: "var(--pass-chip-bg)",
                borderColor: "var(--pass-chip-border)",
              }}
            >
              <ShieldCheck className="h-3.5 w-3.5 text-[var(--ink-primary)]" />
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-[var(--ink-primary)]">
                <span className="truncate">{issuer}</span>
                <span className="text-[var(--ink-muted)]">·</span>
                <span className="truncate font-normal text-[var(--ink-secondary)]">
                  {productName}
                </span>
              </div>
              <div className="mt-0.5 flex flex-wrap items-center gap-x-2.5 gap-y-0.5 mono text-[10px] text-[var(--ink-muted)] tabular-nums">
                <span>
                  {effectiveFrom} → {effectiveUntil}
                </span>
                <span>SHA {fingerprint}</span>
                <span>{verifiedRules} verified rules</span>
              </div>
            </div>
          </div>
          <span
            className="inline-flex shrink-0 items-center gap-1 rounded px-2 py-0.5 mono text-[10px] font-medium"
            style={{
              backgroundColor: isVerified ? "var(--sem-emerald-bg)" : "var(--sem-amber-bg)",
              color: isVerified ? "var(--sem-emerald-ink)" : "var(--sem-amber-ink)",
              border: `1px solid ${isVerified ? "var(--sem-emerald-border)" : "var(--sem-amber-border)"}`,
            }}
          >
            <CheckCircle2 className="h-3 w-3" />
            {isVerified ? "Verified Pass" : "Pending"}
          </span>
        </div>
      </Tilt3DCard>
    );
  }

  return (
    <Tilt3DCard
      maxTilt={5}
      liftPx={3}
      className="contract-pass-surface overflow-hidden rounded-xl p-4 sm:p-5"
    >
      <div
        data-testid="contract-3d-pass"
        className="relative flex flex-col justify-between gap-4"
        style={{ transformStyle: "preserve-3d" }}
      >
        {/* Top Row: Issuer + Verified Seal */}
        <div className="tilt-3d-layer-1 flex items-start justify-between gap-3">
          <div className="flex min-w-0 items-center gap-2.5">
            <div
              aria-hidden="true"
              className="flex h-8 w-10 shrink-0 items-center justify-center rounded-md border"
              style={{
                background: "var(--pass-chip-bg)",
                borderColor: "var(--pass-chip-border)",
              }}
            >
              <FileText className="h-4 w-4 text-[var(--ink-primary)]" />
            </div>
            <div className="min-w-0">
              <div className="text-[10px] font-semibold uppercase tracking-[0.14em] text-[var(--ink-muted)]">
                Public Contract Pass · {docKind}
              </div>
              <div className="truncate text-sm font-semibold tracking-tight text-[var(--ink-primary)]">
                {issuer}
              </div>
            </div>
          </div>

          <span
            className="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-0.5 mono text-[10px] font-medium"
            style={{
              backgroundColor: isVerified ? "var(--sem-emerald-bg)" : "var(--sem-amber-bg)",
              color: isVerified ? "var(--sem-emerald-ink)" : "var(--sem-amber-ink)",
              border: `1px solid ${isVerified ? "var(--sem-emerald-border)" : "var(--sem-amber-border)"}`,
            }}
          >
            <ShieldCheck className="h-3 w-3" />
            {isVerified ? "Verified Schedule" : "Unverified"}
          </span>
        </div>

        {/* Middle: Product & Variant */}
        <div className="tilt-3d-layer-2">
          <div className="text-base font-semibold tracking-tight text-[var(--ink-primary)]">
            {productName}
          </div>
          {variant && (
            <div className="mt-0.5 text-xs text-[var(--ink-secondary)]">Variant: {variant}</div>
          )}
        </div>

        {/* Bottom Metadata Grid (Strictly Non-Identifying) */}
        <div className="tilt-3d-layer-1 grid grid-cols-3 gap-2 border-t border-[var(--border-hairline)] pt-3">
          <div>
            <div className="text-[9px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
              Verified Rules
            </div>
            <div className="mt-0.5 mono text-xs font-semibold text-[var(--ink-primary)] tabular-nums">
              {verifiedRules} rules
            </div>
          </div>
          <div>
            <div className="text-[9px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
              Effective Window
            </div>
            <div className="mt-0.5 truncate mono text-xs font-medium text-[var(--ink-primary)] tabular-nums">
              {effectiveFrom}
            </div>
          </div>
          <div>
            <div className="text-[9px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
              Registry Digest
            </div>
            <div className="mt-0.5 truncate mono text-xs font-medium text-[var(--ink-secondary)] tabular-nums">
              {fingerprint}
            </div>
          </div>
        </div>

        <div className="flex items-center justify-between gap-2 text-[10px] text-[var(--ink-muted)]">
          <span className="mono uppercase tracking-wider">
            Non-Identifying · Zero PAN / CVV / Login
          </span>
          {product && (
            <span className="mono tabular-nums">
              {product.version_count} version{product.version_count === 1 ? "" : "s"}
            </span>
          )}
        </div>
      </div>
    </Tilt3DCard>
  );
}
