export interface DependencyStatus {
  name: string;
  available: boolean;
  version: string | null;
  detail: string | null;
}

export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  environment: string;
  gemini_credentials_configured: boolean;
  gemini_api_version: string;
  gemini_model_primary: string;
  gemini_model_reasoning: string;
  gemini_store_interactions: boolean;
  playwright_enabled: boolean;
  allowed_issuer_domains: string[];
  dependencies: DependencyStatus[];
  registry_document_count: number;
}

export interface SecurityInspectionSummary {
  file_size_bytes: number;
  page_count: number;
  is_encrypted: boolean;
  has_javascript: boolean;
  has_launch_action: boolean;
  has_embedded_files: boolean;
  has_open_action: boolean;
  prompt_injection_signals: string[];
  warnings: string[];
}

export interface DocumentRelationship {
  relation_type: string;
  target_document_id: string;
  note: string | null;
}

export interface TableEvidence {
  table_id: string;
  page_number: number;
  table_index: number;
  headers: string[];
  rows: string[][];
  bbox: [number, number, number, number] | null;
  crop_image_url?: string | null;
}

export interface ConflictingClauseFinding {
  finding_code: string;
  conflict_severity?: "document_metadata_warning" | "blocking_rule_conflict";
  is_blocking?: boolean;
  conflict_dimension: string;
  rule_type: string;
  rule_a_id: string;
  page_a: number;
  quote_a: string;
  value_a: string;
  crop_url_a?: string | null;
  rule_b_id: string;
  page_b: number;
  quote_b: string;
  value_b: string;
  crop_url_b?: string | null;
  summary: string;
  document_id?: string | null;
}

export interface PageEvidence {
  evidence_id: string;
  document_id: string;
  page_number: number;
  text: string;
  char_count: number;
  has_text_layer: boolean;
  rendered_image_path: string | null;
  image_width: number | null;
  image_height: number | null;
  tables: TableEvidence[];
}

export interface DiscoveredLink {
  url: string;
  link_text: string;
  classified_kind: string;
  source_page_url: string;
  allowed_domain: boolean;
}

export type CardType = "credit" | "debit";

export type CardNetwork =
  | "Visa"
  | "Mastercard"
  | "RuPay"
  | "Amex"
  | "Diners"
  | "Discover"
  | "Unknown";

export interface DocumentRecord {
  document_id: string;
  issuer: string;
  product_name: string;
  variant: string | null;
  card_type?: CardType;
  document_kind: string;
  title: string | null;
  source_url: string | null;
  redirect_chain: string[];
  retrieved_at: string;
  document_sha256: string;
  file_path?: string;
  acquisition_method: string;
  provenance: string;
  page_count: number;
  publication_date: string | null;
  effective_from: string | null;
  effective_until: string | null;
  date_notes: string | null;
  relationships?: DocumentRelationship[];
  security_summary: SecurityInspectionSummary;
  discovered_links?: DiscoveredLink[];
}

export interface AcquisitionResponse {
  document: DocumentRecord | null;
  discovered_links: DiscoveredLink[];
  pages_summary?: Array<Record<string, unknown>>;
  acquisition_method_used: string | null;
  status: string;
  message: string;
}

export interface VerificationIssue {
  code: string;
  severity: "error" | "warning" | "info";
  message: string;
  field_name: string | null;
}

export interface TableReference {
  table_id?: string | null;
  row_index?: number | null;
  column_headers?: string[];
  row_key_text?: string | null;
  expected_cell_values?: string[];
}

export interface SourceCitation {
  evidence_id: string;
  document_id: string;
  document_sha256?: string | null;
  page_number: number;
  source_quote: string;
  table_ref?: TableReference | null;
}

export interface FinancialRule {
  rule_id: string;
  rule_type: string;
  issuer: string;
  product_name: string;
  variant?: string | null;
  contract_version_id: string;
  summary: string;
  parameters: Record<string, unknown>;
  exceptions?: string[];
  prerequisites?: string[];
  effective_dates?: {
    effective_from?: string | null;
    effective_until?: string | null;
    publication_date?: string | null;
  };
  citations: SourceCitation[];
  origin: string;
  verification_status: string;
}

export interface VerifiedRuleResult {
  rule: FinancialRule | null;
  raw_rule_id: string;
  rule_type: string;
  verification_status: "verified_textual_structural" | "unverified" | "rejected";
  textual_match_status: string;
  table_match_status: string;
  semantic_status: string;
  matched_page_number: number | null;
  matched_char_span?: [number, number] | null;
  quote_bbox?: [number, number, number, number] | null;
  crop_image_url?: string | null;
  match_strategy?: string | null;
  is_approximate_match?: boolean;
  raw_extracted_rule_json?: Record<string, unknown> | null;
  compiled_rule_schema?: Record<string, unknown> | null;
  issues: VerificationIssue[];
}

export interface CompilationReport {
  report_id: string;
  document_id: string;
  document_sha256: string;
  origin: string;
  model_id: string | null;
  api_version: string | null;
  compiled_at: string;
  is_mock_or_fixture: boolean;
  summary_counts: Record<string, number>;
  rules: VerifiedRuleResult[];
  conflicting_clauses?: ConflictingClauseFinding[];
  abstentions: string[];
  document_effective_from: string | null;
  document_effective_until: string | null;
  document_publication_date: string | null;
  warnings: string[];
}

export interface EvidenceJumpTarget {
  documentId: string;
  pageNumber?: number;
  quote?: string;
}

// ---------------------------------------------------------------------------
// Exact Core-Engine Schemas (backend/schemas/charge_verification.py)
// ---------------------------------------------------------------------------

export type ChargeType =
  | "joining_fee"
  | "renewal_fee"
  | "annual_fee_waiver"
  | "late_payment_fee"
  | "forex_dcc_fee"
  | "cash_advance_fee"
  | "cashback_cap_exclusion"
  | "interest_revolving_charge"
  | "debit_amc"
  | "atm_withdrawal_fee"
  | "card_replacement_fee";

export type CostHorizon =
  | "one_time"
  | "monthly_recurring"
  | "annual"
  | "first_year"
  | "subsequent_year";

export type VersionMatchStatus =
  | "matched"
  | "abstain_unknown_historical"
  | "abstain_product_mismatch"
  | "abstain_ambiguous_versions"
  | "abstain_unverified_contract"
  | "abstain_missing_date";

export type FindingStatus =
  | "consistent"
  | "potential_discrepancy"
  | "insufficient_evidence"
  | "unsupported_scenario"
  | "not_applicable";

export type FinancialDirection = "charge" | "benefit";

export type FinancialImpact = "none" | "low" | "medium" | "high";
export type AssessmentConfidence = "high" | "medium" | "low" | "abstain";
export type EvidenceQuality = "verified_primary" | "partial" | "unverified" | "missing";

export interface RoundingPolicy {
  mode: "ROUND_HALF_UP";
  decimal_places: number;
  currency: "INR";
  currency_unit_policy: string;
}

export interface ContractVersionSummary {
  document_id: string;
  report_id: string | null;
  product_id: string;
  issuer: string;
  product_name: string;
  variant: string | null;
  card_type?: CardType;
  document_kind: string;
  title: string | null;
  provenance: string;
  origin: string | null;
  source_url: string | null;
  document_sha256: string;
  publication_date: string | null;
  effective_from: string | null;
  effective_until: string | null;
  is_verified_report: boolean;
  verified_rule_count: number;
  total_rule_count: number;
  supersedes_document_ids: string[];
  superseded_by_document_ids: string[];
  is_amendment: boolean;
  is_hypothetical_demo: boolean;
  date_notes: string | null;
}

export interface ProductCatalogEntry {
  product_id: string;
  issuer: string;
  product_name: string;
  variant: string | null;
  card_type?: CardType;
  version_count: number;
  has_verified_rules: boolean;
  verified_rule_count: number;
  earliest_effective_from: string | null;
  latest_effective_from: string | null;
  provenance_kinds: string[];
  is_demo_reference: boolean;
  latest_document_id: string;
  latest_report_id: string | null;
}

export interface ContractTimelineResponse {
  product_id: string;
  issuer: string;
  product_name: string;
  variant: string | null;
  card_type?: CardType;
  versions: ContractVersionSummary[];
  supersession_edges: Array<Record<string, string>>;
  notes: string[];
}

export interface RuleFieldDiff {
  rule_type: string;
  field_path: string;
  change_kind: "added" | "removed" | "modified" | "unchanged";
  before_value: string | null;
  after_value: string | null;
  before_rule_id: string | null;
  after_rule_id: string | null;
  before_evidence_ids: string[];
  after_evidence_ids: string[];
  before_quote: string | null;
  after_quote: string | null;
  impact_summary: string;
}

export interface ContractDiffResponse {
  product_id: string;
  before_version: ContractVersionSummary;
  after_version: ContractVersionSummary;
  changed_count: number;
  added_count: number;
  removed_count: number;
  unchanged_count: number;
  diffs: RuleFieldDiff[];
  summary: string;
}

export interface ContractVersionMatchRequest {
  product_id?: string | null;
  issuer?: string | null;
  product_name?: string | null;
  variant?: string | null;
  document_id?: string | null;
  as_of_date?: string | null;
  rule_type?: string | null;
}

export interface ContractVersionMatchResult {
  status: VersionMatchStatus;
  product_id: string | null;
  as_of_date: string | null;
  matched_version: ContractVersionSummary | null;
  applicable_rule_ids: string[];
  abstention_reason: string | null;
  candidate_versions_checked: number;
  product_exceptions_noted: string[];
  amendment_precedence_applied: boolean;
  warnings: string[];
}

// --- Curated RBI Regulatory Registry & Assessment ---

export interface RbiRegulatoryRule {
  rbi_rule_id: string;
  title: string;
  direction_name: string;
  circular_reference: string;
  paragraph_reference: string;
  official_source_url: string;
  effective_date: string;
  amendment_date: string | null;
  applicable_issuer_categories: string[];
  excluded_issuer_categories: string[];
  applicable_products: string[];
  applicable_charge_types: ChargeType[];
  summary: string;
  preconditions: string[];
  exceptions: string[];
  required_evidence_fields: string[];
  assessment_criteria: string;
}

export interface RbiRulesRegistryResponse {
  registry_version: string;
  count: number;
  rules: RbiRegulatoryRule[];
}

export interface RegulatoryFinding {
  rbi_rule_id: string;
  title: string;
  paragraph_reference: string;
  circular_reference: string;
  official_source_url: string;
  effective_date: string;
  status: "consistent" | "potential_inconsistency" | "not_applicable" | "insufficient_evidence";
  severity: "informational" | "low" | "medium" | "high";
  certainty: "high" | "medium" | "low" | "abstain";
  rationale: string;
  evidence_checked: string[];
  missing_evidence: string[];
  relevant_exceptions: string[];
  disclaimer: string;
}

export interface RegulatoryAssessmentRequest {
  product_id?: string | null;
  document_id?: string | null;
  report_id?: string | null;
  charge_type?: ChargeType | null;
  issuer_category?: string;
  product_category?: string;
  assessment_date?: string | null;
  statement_date?: string | null;
  payment_due_date?: string | null;
  payment_credit_date?: string | null;
  fee_assessment_date?: string | null;
  outstanding_balance_inr?: string | null;
  payment_amount_inr?: string | null;
  minimum_amount_due_inr?: string | null;
  reported_charge_inr?: string | null;
  expected_charge_inr?: string | null;
  notice_days_given?: number | null;
  prior_kfs_or_mitc_disclosed?: boolean | null;
  card_activated_by_customer?: boolean | null;
  days_since_card_issuance?: number | null;
  interest_charged_on_unpaid_taxes_or_penalties?: boolean | null;
  past_due_days_reported_to_cic?: number | null;
  prior_cic_intimation_sent?: boolean | null;
  billing_cycle_modification_requested?: boolean | null;
  billing_cycle_modification_honored?: boolean | null;
  closure_request_days_elapsed?: number | null;
  dues_cleared_for_closure?: boolean | null;
}

export interface RegulatoryAssessmentResponse {
  assessed_at: string;
  registry_version: string;
  assessment_date: string | null;
  findings: RegulatoryFinding[];
  summary_counts: Record<string, number>;
  disclaimer: string;
}

// --- Charge Verifier & Carbon Synthesis ---

export interface ChargeFieldDescriptor {
  field_name: string;
  label: string;
  field_type: "decimal_inr" | "date" | "boolean" | "integer" | "string" | "decimal_percent";
  required: boolean;
  help_text: string;
  unit: string | null;
  placeholder: string | null;
}

export interface ChargeTypeSchemaResponse {
  charge_type: ChargeType;
  card_types?: CardType[];
  financial_direction?: FinancialDirection;
  title: string;
  description: string;
  cost_horizon: CostHorizon;
  mapped_rule_type: string;
  privacy_notice: string;
  fields: ChargeFieldDescriptor[];
}

export interface EvidenceReference {
  evidence_id: string;
  document_id: string;
  document_sha256: string | null;
  page_number: number;
  source_quote: string;
  document_title: string | null;
  source_url: string | null;
  rule_id: string | null;
  table_ref: TableReference | null;
  quote_bbox?: [number, number, number, number] | null;
  crop_image_url?: string | null;
  match_strategy?: string | null;
  is_approximate_match?: boolean;
}

export interface CalculationStep {
  step: string;
  description: string;
  formula: string;
  value: string;
  rule_id: string | null;
  evidence_ids: string[];
}

export interface CarbonSynthesisOutput {
  plain_language_assessment: string;
  reasons: string[];
  relevant_exceptions: string[];
  missing_evidence: string[];
  suggested_clarification_questions: string[];
  consumer_clarification_request_text: string;
  disclaimer: string;
  model_id: string;
  api_version: string;
  interaction_id: string;
  deterministic_numbers_preserved: boolean;
  token_usage?: Record<string, number> | null;
}

export interface ChargeVerificationRequest {
  product_id: string;
  document_id?: string | null;
  report_id?: string | null;
  issuer?: string | null;
  product_name?: string | null;
  variant?: string | null;
  charge_type: ChargeType;
  reported_amount_inr?: string | null;
  tax_included: boolean;
  gst_rate_percent?: string | null;
  outstanding_balance_inr?: string | null;
  statement_date?: string | null;
  payment_due_date?: string | null;
  payment_amount_inr?: string | null;
  payment_credit_date?: string | null;
  fee_assessment_date?: string | null;
  card_membership_year?: number | null;
  annual_spend_inr?: string | null;
  excluded_spend_inr?: string | null;
  spend_within_window_inr?: string | null;
  days_since_issuance?: number | null;
  transaction_amount_inr?: string | null;
  transaction_category?: string | null;
  is_dcc_transaction?: boolean;
  revolving_days?: number | null;
  missed_payment_cycles?: number | null;
  cycle_balances_inr?: string[] | null;
  minimum_amount_due_inr?: string | null;
  prior_period_cashback_inr?: string | null;
  previous_cycle_paid_in_full?: boolean | null;
  credit_limit_inr?: string | null;
  monthly_atm_tx_count?: number | null;
  atm_network_scope?: "any" | "own_bank" | "other_bank" | "international" | null;
  location_tier?: "any" | "metro" | "non_metro" | null;
  monthly_average_balance_inr?: string | null;
  notice_days_given?: number | null;
  interest_charged_on_unpaid_taxes_or_penalties?: boolean | null;
  is_hypothetical_simulation?: boolean;
  include_carbon_synthesis?: boolean;
  include_regulatory_assessment?: boolean;
  user_context_note?: string | null;
}

export interface ChargeVerificationResponse {
  verification_id: string;
  verified_at: string;
  charge_type: ChargeType;
  financial_direction?: FinancialDirection;
  cost_horizon: CostHorizon;
  is_hypothetical_simulation: boolean;
  rounding_policy: RoundingPolicy;
  finding_status: FindingStatus;
  financial_impact: FinancialImpact;
  confidence: AssessmentConfidence;
  evidence_quality: EvidenceQuality;
  applicable_contract_version: ContractVersionSummary | null;
  primary_product_document?: ContractVersionSummary | null;
  inherited_master_mitc_document?: ContractVersionSummary | null;
  hierarchical_resolution_note?: string | null;
  version_match_status: VersionMatchStatus;
  applicable_rule_id: string | null;
  applicable_rule_summary: string | null;
  applicable_rule_parameters: Record<string, unknown> | null;
  expected_base_charge_inr: string | null;
  expected_gst_inr: string | null;
  expected_total_charge_inr: string | null;
  expected_charge_compared_inr: string | null;
  reported_charge_inr: string | null;
  tax_included_in_reported: boolean;
  monetary_difference_inr: string | null;
  waived_expected: boolean | null;
  calculation_steps: CalculationStep[];
  evidence_references: EvidenceReference[];
  relevant_exceptions: string[];
  missing_information: string[];
  conflicting_clauses?: ConflictingClauseFinding[];
  raw_extracted_rule_json?: Record<string, unknown> | null;
  compiled_rule_schema?: Record<string, unknown> | null;
  abstention_or_status_reason: string;
  regulatory_findings: RegulatoryFinding[];
  carbon_synthesis: CarbonSynthesisOutput | null;
  carbon_synthesis_error: string | null;
  consumer_clarification_template: string;
  disclaimer: string;
}

export interface ChargeVerifierPreset {
  preset_id: string;
  label: string;
  description: string;
  is_hypothetical_demo: boolean;
  is_real_official_contract: boolean;
  badge_text: string;
  request: ChargeVerificationRequest;
}

// --- Simulator ---

export interface SimulatorRequest {
  product_id?: string | null;
  document_id?: string | null;
  report_id?: string | null;
  as_of_date?: string | null;
  charge_type: ChargeType;
  tax_included?: boolean;
  gst_rate_percent?: string | null;
  statement_balance_inr?: string | null;
  payment_amount_inr?: string | null;
  minimum_amount_due_inr?: string | null;
  overdue_days?: number | null;
  missed_payment_cycles?: number | null;
  cycle_balances_inr?: string[] | null;
  annual_spend_inr?: string | null;
  excluded_spend_inr?: string | null;
  transaction_amount_inr?: string | null;
  transaction_category?: string | null;
  is_dcc_transaction?: boolean;
  revolving_days?: number | null;
  prior_period_cashback_inr?: string | null;
  credit_limit_inr?: string | null;
  previous_cycle_paid_in_full?: boolean | null;
  card_membership_year?: number | null;
  is_hypothetical_simulation?: boolean;
}

export interface SimulatorResponse {
  is_hypothetical_simulation: boolean;
  status: "computed" | "abstain";
  charge_type: ChargeType;
  financial_direction?: FinancialDirection;
  cost_horizon: CostHorizon;
  rounding_policy: RoundingPolicy;
  contract_version: ContractVersionSummary | null;
  version_match_status: VersionMatchStatus;
  rule_id: string | null;
  rule_summary: string | null;
  base_amount_inr: string | null;
  gst_amount_inr: string | null;
  total_amount_inr: string | null;
  rate_percent: string | null;
  waived: boolean | null;
  cost_breakdown_by_horizon: Record<string, string>;
  calculation_steps: CalculationStep[];
  evidence_references: EvidenceReference[];
  missing_fields: string[];
  abstention_reason: string | null;
  disclaimer: string;
}

export interface RepaymentSimulationRequest {
  product_id?: string | null;
  document_id?: string | null;
  report_id?: string | null;
  as_of_date?: string | null;
  opening_balance_inr: string;
  monthly_payment_inr?: string | null;
  pay_minimum_only?: boolean;
  cycles?: number;
  days_per_cycle?: number;
  gst_rate_percent?: string | null;
  is_hypothetical_simulation?: boolean;
}

export interface RepaymentCycleBreakdown {
  cycle_number: number;
  opening_principal_inr: string;
  interest_charge_inr: string;
  late_fee_inr: string;
  gst_on_charges_inr: string;
  minimum_amount_due_inr: string | null;
  payment_applied_inr: string;
  closing_principal_inr: string;
  unpaid_charges_and_tax_inr: string;
  total_closing_outstanding_inr: string;
}

export interface RepaymentSimulationResponse {
  is_hypothetical_simulation: boolean;
  status: "computed" | "abstain";
  cost_horizon: CostHorizon;
  rounding_policy: RoundingPolicy;
  contract_version: ContractVersionSummary | null;
  version_match_status: VersionMatchStatus;
  interest_methodology: string | null;
  annual_apr_percent: string | null;
  cycles_simulated: number;
  paid_off: boolean;
  total_interest_inr: string | null;
  total_late_fees_inr: string | null;
  total_gst_inr: string | null;
  total_paid_inr: string | null;
  ending_outstanding_inr: string | null;
  schedule: RepaymentCycleBreakdown[];
  evidence_references: EvidenceReference[];
  missing_fields: string[];
  abstention_reason: string | null;
  notes: string[];
  disclaimer: string;
}

// --- AI Evaluation Lab (exact @eval-lab contract #7) ---

export interface SystemMetricsSummary {
  system_id: string;
  label?: string;
  model_id?: string | null;
  synthesis_model_id?: string | null;
  total_cases: number;
  answerable_cases?: number;
  abstain_expected_cases?: number;
  answered_cases: number;
  abstained_cases: number;
  error_cases?: number;
  field_exact_match_accuracy?: string | number | null;
  rule_precision?: string | number | null;
  rule_recall?: string | number | null;
  rule_f1?: string | number | null;
  numerical_exact_match_end_to_end?: string | number | null;
  numerical_exact_match_conditional?: string | number | null;
  end_to_end_accuracy: string | number;
  conditional_accuracy: string | number;
  answer_coverage: string | number;
  answerable_coverage?: string | number | null;
  monetary_mae_inr?: string | number | null;
  source_evidence_precision?: string | number | null;
  contract_version_selection_accuracy?: string | number | null;
  abstention_accuracy?: string | number | null;
  false_positive_rate?: string | number | null;
  false_negative_rate?: string | number | null;
  latency_p50_ms?: string | number | null;
  latency_p95_ms?: string | number | null;
  synthesis_latency_p50_ms?: string | number | null;
  synthesis_latency_p95_ms?: string | number | null;
  total_input_tokens?: number | null;
  total_output_tokens?: number | null;
  total_thought_tokens?: number | null;
  total_tokens?: number | null;
  synthesis_input_tokens?: number | null;
  synthesis_output_tokens?: number | null;
  synthesis_thought_tokens?: number | null;
  synthesis_total_tokens?: number | null;
  estimated_cost_usd?: string | number | null;
  failure_categories?: Record<string, number>;
  unsupported_cases?: string[];
}

export interface EvaluationLatestResponse {
  status: "measured" | "pending_measurement" | string;
  message?: string | null;
  research_question?: string | null;
  run_id?: string | null;
  run_timestamp_utc?: string | null;
  dataset_version?: string | null;
  dataset_sha256?: string | null;
  sdk_version?: string | null;
  prompt_version?: string | null;
  total_cases?: number;
  dev_cases?: number;
  held_out_cases?: number;
  models?: {
    extraction_and_qa?: string | null;
    synthesis?: string | null;
  } | null;
  pricing_table?: Record<string, unknown> | null;
  systems?: Record<string, SystemMetricsSummary> | null;
  splits?: {
    dev?: Record<string, SystemMetricsSummary>;
    held_out?: Record<string, SystemMetricsSummary>;
  } | null;
  failure_categories?: Record<string, unknown> | null;
  unsupported_cases?: string[] | null;
}

export interface EvaluationCaseResult {
  case_id: string;
  system_id: string;
  split: string;
  category: string;
  title?: string;
  provenance_kind?: string;
  expected_outcome?: "computed" | "abstain";
  actual_outcome?: "computed" | "abstain" | "error";
  outcome_classification?:
    | "correct"
    | "incorrect"
    | "abstained_correctly"
    | "false_positive"
    | "false_negative"
    | "error";
  expected_amount_inr?: string | null;
  actual_amount_inr?: string | null;
  absolute_error_inr?: string | null;
  version_selection_correct?: boolean;
  numerical_exact_match?: boolean | null;
  abstention_correct?: boolean | null;
  failure_category?: string | null;
  abstention_reason?: string | null;
  latency_ms?: string | number | null;
  synthesis_latency_ms?: string | number | null;
  total_tokens?: number | null;
  synthesis_total_tokens?: number | null;
  estimated_cost_usd?: string | number | null;
}

export interface EvaluationCasesResponse {
  status: "measured" | "pending_measurement" | string;
  run_id?: string | null;
  dataset_version?: string | null;
  total: number;
  cases: EvaluationCaseResult[];
}

export interface EvaluationDatasetCaseMeta {
  case_id: string;
  split: string;
  category: string;
  title?: string | null;
  issuer: string;
  product_name: string;
  variant?: string | null;
  charge_type: string;
  as_of_date?: string | null;
  provenance_kind: string;
  independent_validation_status: string;
  source_document_sha256?: string | null;
  source_url?: string | null;
  registry_document_id?: string | null;
  document_count?: number;
  expects_abstention: boolean;
}

export interface EvaluationDatasetInfo {
  dataset_version: string;
  dataset_sha256?: string;
  default_showcase_case_id?: string | null;
  total_cases: number;
  splits: Record<string, number>;
  categories?: Record<string, number>;
  provenance_counts?: Record<string, number>;
  cases?: EvaluationDatasetCaseMeta[];
}

export interface LiveSideBySideRequest {
  case_id?: string;
  document_id?: string;
  page_numbers?: number[];
  charge_type?: string;
  variant?: string;
  as_of_date?: string;
  context?: Record<string, string | int_or_bool | null>;
  reported_charge_inr?: string;
  reported_tax_included?: boolean;
  question?: string;
  include_carbon?: boolean;
}

type int_or_bool = number | boolean;

export interface LiveSideBySideCitation {
  evidence_id?: string;
  document_id?: string;
  registry_document_id?: string;
  page_number: number;
  source_quote: string;
  page_image_url?: string;
  quote_bbox?: [number, number, number, number] | null;
  crop_image_url?: string | null;
  match_strategy?: string | null;
  is_approximate_match?: boolean;
  rule_id?: string | null;
}

export interface LiveSideBySideTraceStep {
  step?: string;
  description?: string;
  formula?: string;
  value?: string;
  rule_id?: string | null;
  evidence_ids?: string[];
}

export interface LiveSideBySideSystemResult {
  system_id: string;
  model_id: string;
  outcome: "computed" | "abstain" | "error" | string;
  selected_document_id?: string | null;
  base_amount_inr?: string | null;
  gst_amount_inr?: string | null;
  total_amount_inr?: string | null;
  waived?: boolean | null;
  discrepancy_detected?: boolean | null;
  exact_inr_error?: string | null;
  delta_vs_direct_gemini_inr?: string | null;
  evidence_verified_count: number;
  evidence_total_count: number;
  latency_ms: string;
  latency_p50_ms?: string | null;
  latency_p95_ms?: string | null;
  input_tokens: number;
  output_tokens: number;
  thought_tokens: number;
  total_tokens: number;
  estimated_cost_usd: string;
  abstention_reason?: string | null;
  validation_failures: string[];
  raw_response?: Record<string, unknown> | null;
  raw_extracted_json?: unknown;
  compiled_rule_schemas?: unknown[];
  compiled_pydantic_rules?: unknown[];
  decimal_calculation_trace?: LiveSideBySideTraceStep[];
  decimal_trace?: LiveSideBySideTraceStep[];
  conflicting_clauses?: ConflictingClauseFinding[];
  verified_citations?: LiveSideBySideCitation[];
}

export interface LiveSideBySideCarbonResult {
  system_id: string;
  model_id: string | null;
  plain_language_assessment: string | null;
  synthesis_latency_ms: string;
  synthesis_total_tokens: number;
  raw_synthesis?: unknown;
}

export interface LiveSideBySideResponse {
  status: "measured" | "pending_measurement" | string;
  message?: string | null;
  run_id?: string | null;
  run_timestamp_utc?: string | null;
  sdk_version?: string | null;
  prompt_version?: string | null;
  case_id?: string | null;
  default_showcase_case_id?: string | null;
  history_count?: number;
  source_document?: {
    document_id: string;
    registry_document_id?: string | null;
    issuer: string;
    product_name: string;
    variant?: string | null;
    document_sha256: string;
    source_url?: string | null;
    provenance?: string | null;
    pages_evaluated?: number[];
  } | null;
  scenario?: Record<string, unknown> | null;
  expected_outcome?: string | null;
  expected_amount_inr?: string | null;
  conflicting_clauses?: ConflictingClauseFinding[];
  direct_gemini: LiveSideBySideSystemResult | null;
  crashlab_compiler: LiveSideBySideSystemResult | null;
  carbon_synthesis: LiveSideBySideCarbonResult | null;
}

// ---------------------------------------------------------------------------
// Phase 1 Locked Contracts (backend/schemas/phase1.py)
// ---------------------------------------------------------------------------

export type IntakeImageMime = "image/png" | "image/jpeg" | "image/webp";

export interface IntakeParseResponse {
  intake_id: string;
  parsed_at: string;
  source_modality: "text" | "image" | "multimodal";
  sanitized_text_preview: string | null;
  issuer: string | null;
  card_variant: string | null;
  matched_product_id: string | null;
  matched_document_id: string | null;
  charge_type: ChargeType | null;
  reported_amount_inr: string | null;
  tax_included: boolean | null;
  statement_date: string | null;
  transaction_date: string | null;
  payment_due_date: string | null;
  outstanding_balance_inr: string | null;
  transaction_amount_inr: string | null;
  transaction_category: string | null;
  is_dcc_transaction: boolean | null;
  missing_fields: string[];
  confidence_notes: string[];
  pii_redacted_count: number;
  pii_redacted_categories: string[];
  requires_user_confirmation: true;
  model_id: string;
  api_version: string;
  interaction_id: string;
}

export interface DossierExportRequest {
  verification_id?: string | null;
  verification?: ChargeVerificationResponse | null;
  verification_request?: ChargeVerificationRequest | null;
  recipient_label?: string;
}

export interface BinLookupResponse {
  bin_prefix: string;
  bin_known: boolean;
  issuer: string | null;
  card_type: CardType | null;
  network: CardNetwork;
  card_tier: string | null;
  product_hint: string | null;
  country_code: string | null;
  registry_match: boolean;
  matched_products: ProductCatalogEntry[];
  recommended_product_id: string | null;
  recommended_document_id: string | null;
  upload_prompt: string | null;
  privacy_note: string;
}
