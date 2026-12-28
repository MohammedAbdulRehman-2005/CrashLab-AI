import { type FormEvent, useEffect, useState } from "react";
import { BookMarked, ExternalLink, Scale, ShieldCheck } from "lucide-react";
import { assessRegulatoryScenario, fetchRegulatoryRules } from "../api";
import type {
  ChargeType,
  RbiRegulatoryRule,
  RegulatoryAssessmentRequest,
  RegulatoryAssessmentResponse,
} from "../types";
import {
  Badge,
  EmptyState,
  ErrorAlert,
  Panel,
  RegulatoryStatusBadge,
} from "../components/ui";
import { formatHumanLabel } from "../utils/format";

const INPUT_CLASS =
  "mt-1 w-full rounded-md border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2.5 py-1.5 text-xs text-[var(--ink-primary)] placeholder:text-[var(--ink-muted)] focus:border-[var(--border-strong)]";

export function RegulatoryView() {
  const [registryVersion, setRegistryVersion] = useState<string>("");
  const [rules, setRules] = useState<RbiRegulatoryRule[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [chargeType, setChargeType] = useState<ChargeType>("late_payment_fee");
  const [paymentDueDate, setPaymentDueDate] = useState<string>("2025-05-10");
  const [paymentCreditDate, setPaymentCreditDate] = useState<string>("2025-05-12");
  const [feeAssessmentDate, setFeeAssessmentDate] = useState<string>("2025-05-12");
  const [noticeDaysGiven, setNoticeDaysGiven] = useState<string>("15");
  const [closureDaysElapsed, setClosureDaysElapsed] = useState<string>("");
  const [duesCleared, setDuesCleared] = useState<string>("unknown");
  const [kfsDisclosed, setKfsDisclosed] = useState<string>("unknown");
  const [interestOnTaxes, setInterestOnTaxes] = useState<boolean>(false);
  const [cardActivated, setCardActivated] = useState<string>("unknown");
  const [daysSinceIssuance, setDaysSinceIssuance] = useState<string>("");

  const [assessing, setAssessing] = useState(false);
  const [assessment, setAssessment] = useState<RegulatoryAssessmentResponse | null>(null);

  useEffect(() => {
    setLoading(true);
    fetchRegulatoryRules()
      .then((data) => {
        setRegistryVersion(data.registry_version);
        setRules(data.rules);
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)))
      .finally(() => setLoading(false));
  }, []);

  async function handleAssess(e: FormEvent) {
    e.preventDefault();
    setAssessing(true);
    setError(null);
    try {
      const payload: RegulatoryAssessmentRequest = {
        charge_type: chargeType,
        assessment_date: feeAssessmentDate || undefined,
        payment_due_date: paymentDueDate || undefined,
        payment_credit_date: paymentCreditDate || undefined,
        fee_assessment_date: feeAssessmentDate || undefined,
        notice_days_given: noticeDaysGiven !== "" ? Number(noticeDaysGiven) : undefined,
        closure_request_days_elapsed:
          closureDaysElapsed !== "" ? Number(closureDaysElapsed) : undefined,
        dues_cleared_for_closure:
          duesCleared === "yes" ? true : duesCleared === "no" ? false : undefined,
        prior_kfs_or_mitc_disclosed:
          kfsDisclosed === "yes" ? true : kfsDisclosed === "no" ? false : undefined,
        interest_charged_on_unpaid_taxes_or_penalties: interestOnTaxes,
        card_activated_by_customer:
          cardActivated === "yes" ? true : cardActivated === "no" ? false : undefined,
        days_since_card_issuance:
          daysSinceIssuance !== "" ? Number(daysSinceIssuance) : undefined,
      };
      const res = await assessRegulatoryScenario(payload);
      setAssessment(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setAssessing(false);
    }
  }

  return (
    <div className="space-y-4">
      {error && <ErrorAlert message={error} onDismiss={() => setError(null)} />}

      <div className="grid items-start gap-4 lg:grid-cols-[2fr_3fr]">
        {/* Interactive Scenario Assessment */}
        <Panel
          title={
            <span className="inline-flex items-center gap-2">
              <Scale className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
              Interactive Scenario Assessment
            </span>
          }
          subtitle="Missing facts yield insufficient_evidence — never automatic violations"
        >
          <form onSubmit={(e) => void handleAssess(e)} className="space-y-3 text-xs">
            <label className="block">
              <span className="font-medium text-[var(--ink-secondary)]">
                Charge / Conduct Category
              </span>
              <select
                value={chargeType}
                onChange={(e) => setChargeType(e.target.value as ChargeType)}
                className={INPUT_CLASS}
              >
                <option value="late_payment_fee">Late Payment Fee &amp; 3-Day Grace Period</option>
                <option value="interest_revolving_charge">
                  Interest &amp; Non-Capitalization of Taxes/Charges
                </option>
                <option value="renewal_fee">Renewal Fee Revision Notice &amp; KFS</option>
                <option value="joining_fee">Joining Fee &amp; Card Activation Consent</option>
                <option value="forex_dcc_fee">Forex / DCC Disclosure</option>
                <option value="cash_advance_fee">Cash Advance Terms</option>
                <option value="annual_fee_waiver">Annual Fee Waiver Terms</option>
                <option value="cashback_cap_exclusion">Cashback / Reward Terms</option>
              </select>
            </label>

            <div className="grid gap-2.5 sm:grid-cols-3">
              <label className="block">
                <span className="text-[var(--ink-secondary)]">Due Date</span>
                <input
                  type="date"
                  value={paymentDueDate}
                  onChange={(e) => setPaymentDueDate(e.target.value)}
                  className={`${INPUT_CLASS} mono tabular-nums`}
                />
              </label>
              <label className="block">
                <span className="text-[var(--ink-secondary)]">Credit Date</span>
                <input
                  type="date"
                  value={paymentCreditDate}
                  onChange={(e) => setPaymentCreditDate(e.target.value)}
                  className={`${INPUT_CLASS} mono tabular-nums`}
                />
              </label>
              <label className="block">
                <span className="text-[var(--ink-secondary)]">Fee Date</span>
                <input
                  type="date"
                  value={feeAssessmentDate}
                  onChange={(e) => setFeeAssessmentDate(e.target.value)}
                  className={`${INPUT_CLASS} mono tabular-nums`}
                />
              </label>
            </div>

            <div className="grid gap-2.5 sm:grid-cols-2">
              <label className="block">
                <span className="text-[var(--ink-secondary)]">Revision Notice (Days)</span>
                <input
                  type="number"
                  min={0}
                  max={365}
                  value={noticeDaysGiven}
                  onChange={(e) => setNoticeDaysGiven(e.target.value)}
                  className={`${INPUT_CLASS} mono tabular-nums`}
                />
              </label>
              <label className="block">
                <span className="text-[var(--ink-secondary)]">Prior KFS / MITC Disclosed?</span>
                <select
                  value={kfsDisclosed}
                  onChange={(e) => setKfsDisclosed(e.target.value)}
                  className={INPUT_CLASS}
                >
                  <option value="unknown">Unknown / Not Verified</option>
                  <option value="yes">Yes — Disclosed</option>
                  <option value="no">No — Missing</option>
                </select>
              </label>
            </div>

            <div className="grid gap-2.5 sm:grid-cols-2">
              <label className="block">
                <span className="text-[var(--ink-secondary)]">Closure Days Elapsed</span>
                <input
                  type="number"
                  min={0}
                  max={180}
                  placeholder="optional"
                  value={closureDaysElapsed}
                  onChange={(e) => setClosureDaysElapsed(e.target.value)}
                  className={`${INPUT_CLASS} mono tabular-nums`}
                />
              </label>
              <label className="block">
                <span className="text-[var(--ink-secondary)]">Dues Cleared?</span>
                <select
                  value={duesCleared}
                  onChange={(e) => setDuesCleared(e.target.value)}
                  className={INPUT_CLASS}
                >
                  <option value="unknown">Unknown</option>
                  <option value="yes">Yes</option>
                  <option value="no">No</option>
                </select>
              </label>
            </div>

            <div className="grid gap-2.5 sm:grid-cols-2">
              <label className="block">
                <span className="text-[var(--ink-secondary)]">Card Activated?</span>
                <select
                  value={cardActivated}
                  onChange={(e) => setCardActivated(e.target.value)}
                  className={INPUT_CLASS}
                >
                  <option value="unknown">Unknown</option>
                  <option value="yes">Yes</option>
                  <option value="no">No</option>
                </select>
              </label>
              <label className="block">
                <span className="text-[var(--ink-secondary)]">Days Since Issuance</span>
                <input
                  type="number"
                  min={0}
                  max={365}
                  placeholder="optional"
                  value={daysSinceIssuance}
                  onChange={(e) => setDaysSinceIssuance(e.target.value)}
                  className={`${INPUT_CLASS} mono tabular-nums`}
                />
              </label>
            </div>

            <label className="flex items-center gap-2 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] px-3 py-2 text-[var(--ink-secondary)]">
              <input
                type="checkbox"
                checked={interestOnTaxes}
                onChange={(e) => setInterestOnTaxes(e.target.checked)}
              />
              Interest charged on unpaid taxes, levies, or penal charges
            </label>

            <button
              type="submit"
              disabled={assessing}
              className="cta-primary w-full rounded-md px-4 py-2 font-semibold transition-colors disabled:opacity-40"
            >
              {assessing ? "Evaluating Curated RBI Rules…" : "Run Qualified Regulatory Assessment"}
            </button>
          </form>

          {assessment && (
            <div className="mt-4 space-y-2.5 border-t border-[var(--border-hairline)] pt-4 animate-stagger-1">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[10px] font-semibold uppercase tracking-wider text-[var(--ink-muted)]">
                  Assessment Findings ({assessment.findings.length})
                </span>
                <div className="flex flex-wrap gap-1 mono text-[10px] tabular-nums">
                  {Object.entries(assessment.summary_counts).map(([k, v]) => (
                    <Badge key={k} tone="neutral">
                      {k}: {v}
                    </Badge>
                  ))}
                </div>
              </div>

              {assessment.findings.map((f) => (
                <div
                  key={f.rbi_rule_id}
                  className="space-y-1.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3 text-xs"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="font-medium text-[var(--ink-primary)]">{f.title}</div>
                      <div className="mono text-[11px] text-[var(--ink-muted)]">
                        {f.paragraph_reference}
                      </div>
                    </div>
                    <RegulatoryStatusBadge status={f.status} />
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <Badge tone="neutral">Severity: {formatHumanLabel(f.severity)}</Badge>
                    <Badge tone="neutral">Certainty: {formatHumanLabel(f.certainty)}</Badge>
                  </div>
                  <p className="leading-relaxed text-[var(--ink-secondary)]">{f.rationale}</p>
                  {f.missing_evidence.length > 0 && (
                    <div
                      style={{ color: "var(--sem-amber-ink)" }}
                      className="text-[11px]"
                    >
                      Missing evidence: {f.missing_evidence.join("; ")}
                    </div>
                  )}
                  <a
                    href={f.official_source_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--ink-primary)] hover:underline"
                  >
                    Official RBI Circular ({f.circular_reference})
                    <ExternalLink className="h-3 w-3" />
                  </a>
                </div>
              ))}
              <p className="text-[11px] text-[var(--ink-muted)]">{assessment.disclaimer}</p>
            </div>
          )}
        </Panel>

        {/* Curated RBI Master Direction Rule Registry */}
        <Panel
          title={
            <span className="inline-flex items-center gap-2">
              <BookMarked className="h-3.5 w-3.5 text-[var(--ink-secondary)]" />
              Curated RBI Master Direction Registry ({rules.length})
            </span>
          }
          subtitle={
            registryVersion
              ? `${registryVersion} · Primary-source rbi.org.in references`
              : "Versioned primary-source regulatory clauses"
          }
        >
          {loading ? (
            <div className="py-10 text-center text-xs text-[var(--ink-secondary)]">
              Loading curated RBI rules…
            </div>
          ) : rules.length === 0 ? (
            <EmptyState
              icon={<ShieldCheck className="h-7 w-7" />}
              title="No Regulatory Rules Loaded"
              description="Ensure the backend regulatory registry router is reachable."
            />
          ) : (
            <div className="space-y-3">
              {rules.map((rule) => (
                <article
                  key={rule.rbi_rule_id}
                  className="space-y-2.5 rounded-md border border-[var(--border-hairline)] bg-[var(--bg-inset)] p-3.5 text-xs"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="font-medium text-[var(--ink-primary)]">{rule.title}</h3>
                        <Badge tone="neutral">{rule.paragraph_reference}</Badge>
                      </div>
                      <div className="mt-0.5 break-all mono text-[10px] text-[var(--ink-muted)] tabular-nums">
                        {rule.rbi_rule_id} · Effective {rule.effective_date}
                        {rule.amendment_date ? ` · Amended ${rule.amendment_date}` : ""}
                      </div>
                    </div>
                    <a
                      href={rule.official_source_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex shrink-0 items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--bg-elevated)] px-2 py-1 text-[11px] font-medium text-[var(--ink-primary)] hover:border-[var(--border-strong)]"
                    >
                      rbi.org.in
                      <ExternalLink className="h-3 w-3" />
                    </a>
                  </div>

                  <p className="leading-relaxed text-[var(--ink-secondary)]">{rule.summary}</p>

                  <div className="grid gap-2 sm:grid-cols-2 text-[11px]">
                    {rule.preconditions.length > 0 && (
                      <div className="rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-2.5">
                        <div className="text-[10px] font-medium uppercase tracking-wider text-[var(--ink-muted)]">
                          Preconditions
                        </div>
                        <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[var(--ink-secondary)]">
                          {rule.preconditions.map((pre, i) => (
                            <li key={i}>{pre}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                    {rule.exceptions.length > 0 && (
                      <div className="rounded border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-2.5">
                        <div
                          style={{ color: "var(--sem-amber-ink)" }}
                          className="text-[10px] font-medium uppercase tracking-wider"
                        >
                          Exceptions &amp; Qualifications
                        </div>
                        <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[var(--ink-secondary)]">
                          {rule.exceptions.map((ex, i) => (
                            <li key={i}>{ex}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>
                </article>
              ))}
            </div>
          )}
        </Panel>
      </div>
    </div>
  );
}
