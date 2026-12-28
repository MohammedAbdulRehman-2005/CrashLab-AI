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

export function RegulatoryView() {
  const [registryVersion, setRegistryVersion] = useState<string>("");
  const [rules, setRules] = useState<RbiRegulatoryRule[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Interactive scenario assessment inputs aligned verbatim with RegulatoryAssessmentRequest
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
    <div className="space-y-5">
      <div>
        <h2 className="text-base font-semibold tracking-tight text-[#F1F5F9]">
          Regulatory Assessment — Curated RBI Master Direction Registry
        </h2>
        <p className="mt-0.5 text-xs text-[#94A3B8]">
          Deterministic, evidence-based checks against curated paragraphs of the RBI Credit Card and
          Debit Card – Issuance and Conduct Directions (2022 &amp; March 7, 2024 Amendment). Missing
          evidence yields <span className="mono text-amber-300">insufficient_evidence</span>, never
          automatic violations.
        </p>
      </div>

      {error && <ErrorAlert message={error} onDismiss={() => setError(null)} />}

      <div className="grid gap-5 xl:grid-cols-12">
        {/* Interactive Scenario Assessment */}
        <Panel
          className="xl:col-span-5"
          title={
            <span className="inline-flex items-center gap-2">
              <Scale className="h-4 w-4 text-sky-400" />
              Interactive Scenario Assessment
            </span>
          }
          subtitle="Provide verified non-identifying facts; missing facts cleanly yield insufficient_evidence"
        >
          <form onSubmit={(e) => void handleAssess(e)} className="space-y-3.5 text-xs">
            <label className="block">
              <span className="font-semibold text-[#F1F5F9]">Charge / Conduct Category</span>
              <select
                value={chargeType}
                onChange={(e) => setChargeType(e.target.value as ChargeType)}
                className="mt-1.5 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-2 text-[#F1F5F9]"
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

            <div className="grid gap-3 sm:grid-cols-3">
              <label className="block">
                <span className="font-medium text-[#CBD5E1]">Payment Due Date</span>
                <input
                  type="date"
                  value={paymentDueDate}
                  onChange={(e) => setPaymentDueDate(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#162033] px-2 py-1.5 text-[#F1F5F9] mono"
                />
              </label>
              <label className="block">
                <span className="font-medium text-[#CBD5E1]">Payment Credit Date</span>
                <input
                  type="date"
                  value={paymentCreditDate}
                  onChange={(e) => setPaymentCreditDate(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#162033] px-2 py-1.5 text-[#F1F5F9] mono"
                />
              </label>
              <label className="block">
                <span className="font-medium text-[#CBD5E1]">Fee Assessment Date</span>
                <input
                  type="date"
                  value={feeAssessmentDate}
                  onChange={(e) => setFeeAssessmentDate(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#162033] px-2 py-1.5 text-[#F1F5F9] mono"
                />
              </label>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block">
                <span className="font-medium text-[#CBD5E1]">
                  Revision Notice Given (Days)
                </span>
                <input
                  type="number"
                  min={0}
                  max={365}
                  value={noticeDaysGiven}
                  onChange={(e) => setNoticeDaysGiven(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-1.5 text-[#F1F5F9] mono tabular-nums"
                />
              </label>

              <label className="block">
                <span className="font-medium text-[#CBD5E1]">Prior KFS / MITC Disclosed?</span>
                <select
                  value={kfsDisclosed}
                  onChange={(e) => setKfsDisclosed(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-1.5 text-[#F1F5F9]"
                >
                  <option value="unknown">Unknown / Not Verified</option>
                  <option value="yes">Yes — Disclosed</option>
                  <option value="no">No — Missing</option>
                </select>
              </label>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block">
                <span className="font-medium text-[#CBD5E1]">
                  Closure Request Days Elapsed
                </span>
                <input
                  type="number"
                  min={0}
                  max={180}
                  placeholder="optional"
                  value={closureDaysElapsed}
                  onChange={(e) => setClosureDaysElapsed(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-1.5 text-[#F1F5F9] mono tabular-nums"
                />
              </label>
              <label className="block">
                <span className="font-medium text-[#CBD5E1]">Dues Cleared for Closure?</span>
                <select
                  value={duesCleared}
                  onChange={(e) => setDuesCleared(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-1.5 text-[#F1F5F9]"
                >
                  <option value="unknown">Unknown</option>
                  <option value="yes">Yes</option>
                  <option value="no">No</option>
                </select>
              </label>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block">
                <span className="font-medium text-[#CBD5E1]">Card Activated by Customer?</span>
                <select
                  value={cardActivated}
                  onChange={(e) => setCardActivated(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-1.5 text-[#F1F5F9]"
                >
                  <option value="unknown">Unknown</option>
                  <option value="yes">Yes</option>
                  <option value="no">No</option>
                </select>
              </label>
              <label className="block">
                <span className="font-medium text-[#CBD5E1]">Days Since Issuance</span>
                <input
                  type="number"
                  min={0}
                  max={365}
                  placeholder="optional"
                  value={daysSinceIssuance}
                  onChange={(e) => setDaysSinceIssuance(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-[#24324A] bg-[#162033] px-3 py-1.5 text-[#F1F5F9] mono tabular-nums"
                />
              </label>
            </div>

            <label className="flex items-center gap-2 rounded-lg border border-[#1C2940] bg-[#080C14]/70 p-3 text-[#CBD5E1]">
              <input
                type="checkbox"
                checked={interestOnTaxes}
                onChange={(e) => setInterestOnTaxes(e.target.checked)}
              />
              Interest charged / compounded on unpaid taxes, levies, or penal charges
            </label>

            <button
              type="submit"
              disabled={assessing}
              className="w-full rounded-lg bg-sky-600 px-4 py-2 font-semibold text-white hover:bg-sky-500 disabled:opacity-50"
            >
              {assessing ? "Evaluating Curated RBI Rules…" : "Run Qualified Regulatory Assessment"}
            </button>
          </form>

          {assessment && (
            <div className="mt-5 space-y-3 border-t border-[#1C2940] pt-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-[#94A3B8]">
                  Assessment Findings ({assessment.findings.length})
                </span>
                <div className="flex flex-wrap gap-1 text-[10px] tabular-nums">
                  {Object.entries(assessment.summary_counts).map(([k, v]) => (
                    <Badge key={k} tone="slate">
                      {k}: {v}
                    </Badge>
                  ))}
                </div>
              </div>

              {assessment.findings.map((f) => (
                <div
                  key={f.rbi_rule_id}
                  className="space-y-2 rounded-lg border border-[#24324A] bg-[#080C14]/80 p-3 text-xs"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div>
                      <div className="font-semibold text-[#F1F5F9]">{f.title}</div>
                      <div className="mono text-[11px] text-[#94A3B8]">{f.paragraph_reference}</div>
                    </div>
                    <RegulatoryStatusBadge status={f.status} />
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <Badge tone="slate">Severity: {formatHumanLabel(f.severity)}</Badge>
                    <Badge tone="sky">Certainty: {formatHumanLabel(f.certainty)}</Badge>
                  </div>
                  <p className="leading-relaxed text-[#CBD5E1]">{f.rationale}</p>
                  {f.missing_evidence.length > 0 && (
                    <div className="text-[11px] text-amber-300">
                      Missing evidence: {f.missing_evidence.join("; ")}
                    </div>
                  )}
                  <a
                    href={f.official_source_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 text-[11px] font-medium text-sky-400 hover:underline"
                  >
                    Official RBI Circular ({f.circular_reference})
                    <ExternalLink className="h-3 w-3" />
                  </a>
                </div>
              ))}
              <p className="text-[11px] text-[#64748B]">{assessment.disclaimer}</p>
            </div>
          )}
        </Panel>

        {/* Curated RBI Master Direction Rule Registry */}
        <Panel
          className="xl:col-span-7"
          title={
            <span className="inline-flex items-center gap-2">
              <BookMarked className="h-4 w-4 text-emerald-400" />
              Curated RBI Master Direction Registry ({rules.length})
            </span>
          }
          subtitle={
            registryVersion
              ? `Registry ${registryVersion} · Primary-source rbi.org.in links, preconditions & exceptions`
              : "Versioned primary-source regulatory clauses"
          }
        >
          {loading ? (
            <div className="py-10 text-center text-xs text-[#94A3B8]">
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
                  className="rounded-lg border border-[#24324A] bg-[#162033]/40 p-4 text-xs space-y-2.5"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="font-semibold text-[#F1F5F9]">{rule.title}</h3>
                        <Badge tone="indigo">{rule.paragraph_reference}</Badge>
                      </div>
                      <div className="mt-0.5 break-all mono text-[11px] text-[#94A3B8]">
                        {rule.rbi_rule_id} · Effective {rule.effective_date}
                        {rule.amendment_date ? ` · Amended ${rule.amendment_date}` : ""}
                      </div>
                    </div>
                    <a
                      href={rule.official_source_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex shrink-0 items-center gap-1 rounded-md border border-[#24324A] bg-[#0F1624] px-2.5 py-1 text-[11px] font-medium text-sky-400 hover:border-sky-500/50"
                    >
                      rbi.org.in
                      <ExternalLink className="h-3 w-3" />
                    </a>
                  </div>

                  <p className="leading-relaxed text-[#CBD5E1]">{rule.summary}</p>

                  <div className="grid gap-2.5 sm:grid-cols-2 text-[11px]">
                    {rule.preconditions.length > 0 && (
                      <div className="rounded border border-[#1C2940] bg-[#080C14]/70 p-2.5">
                        <div className="font-semibold uppercase tracking-wider text-[#94A3B8]">
                          Preconditions
                        </div>
                        <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[#CBD5E1]">
                          {rule.preconditions.map((pre, i) => (
                            <li key={i}>{pre}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                    {rule.exceptions.length > 0 && (
                      <div className="rounded border border-[#1C2940] bg-[#080C14]/70 p-2.5">
                        <div className="font-semibold uppercase tracking-wider text-amber-400/90">
                          Exceptions &amp; Qualifications
                        </div>
                        <ul className="mt-1 list-disc space-y-0.5 pl-4 text-[#CBD5E1]">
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
