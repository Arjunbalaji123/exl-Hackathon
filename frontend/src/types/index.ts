export interface User {
  user_id: string;
  email: string;
  user_type: 'patient' | 'hospital' | 'insurer' | 'admin';
  full_name: string;
  is_verified?: boolean;
}

export interface BillItem {
  id?: number;
  bill_id?: string;
  bill_category: string;
  bill_item_name: string;
  quantity: number;
  unit_price: number;
  total_price: number;
  price_deviation: number;
  is_validated: boolean;
  xai_reason?: string;
  patient_evidence?: string;
  is_overturned?: boolean;
}

export interface Claim {
  claim_id: string;
  claim_number: string;
  patient_id: string;
  patient_name?: string;
  hospital_id: string;
  hospital_name?: string;
  total_amount: number;
  claim_status: 'pending' | 'approved' | 'rejected' | 'fraud_detected';
  fraud_score: number;
  fraud_risk_level: 'low' | 'medium' | 'high' | 'critical';
  ai_verification_result: string;
  blockchain_tx_hash: string | null;
  blockchain_verified: boolean;
  created_at: string;
  items?: BillItem[];
}

export interface PricingItem {
  id: number;
  bill_category: string;
  bill_item_name: string;
  standard_price: number;
}

export interface HospitalPerformanceRow {
  hospital_id: string;
  hospital_name: string;
  total_claims: number;
  approved_claims: number;
  rejected_claims: number;
  fraud_claims: number;
  avg_fraud_score: number;
}

export interface AuditEvent {
  id: number;
  action: string;
  status: string;
  bill_hash: string | null;
  block_index: number | null;
  actor: string | null;
  detail: string | null;
  created_at: string;
}

export interface LedgerChainError {
  index: number;
  reason: string;
}

export interface AddBillResponse {
  success: boolean;
  hash: string;
  timestamp: string;
  block_index: number;
  message: string;
}

export interface LedgerAuditResponse {
  is_valid: boolean;
  total_blocks: number;
  tampered: boolean;
  broken_links: LedgerChainError[];
  summary: string;
}

export interface LedgerVerifyResponse {
  verified: boolean;
  tampered: boolean;
  message: string;
  block_index?: number;
  checked_at: string;
  chain_errors: LedgerChainError[];
}

export interface DeepAuditIssue {
  type: string;
  severity: string;
  block_index?: number | null;
  bill_hash?: string | null;
  reason: string;
}

export interface DeepAuditResponse {
  integrity: 'SAFE' | 'WARNING' | 'COMPROMISED' | string;
  issues: DeepAuditIssue[];
  total_blocks: number;
  events_logged: number;
  checked_at: string;
  summary: string;
}

export interface MRFFile {
  id: string;
  file_name: string;
  file_type: string;
  hospital_name?: string;
  schema_version?: string;
  source_type: string;
  source_url?: string;
  file_hash: string;
  file_size: number;
  record_count: number;
  processing_status: string;
  created_at: string;
}

export interface MRFQuality {
  file_id: string;
  total_records: number;
  valid_records: number;
  warning_records: number;
  rejected_records: number;
  overall_quality: number;
  structural_quality: number;
  financial_quality: number;
  code_quality: number;
  payer_quality: number;
  errors: Record<string, unknown>[];
  warnings: Record<string, unknown>[];
}

// ── Cross-Payer Policy Comparison ──────────────────────────────────────────

export type PolicySetting = 'INPATIENT' | 'OUTPATIENT' | 'BOTH' | 'UNKNOWN';

export interface PolicyCoverageRule {
  id?: number;
  policy_id?: string;
  billing_code: string;
  billing_code_type?: string | null;
  service_description?: string | null;
  setting: PolicySetting;
  is_covered?: boolean | null;
  requires_pre_auth?: boolean | null;
  copay_amount?: number | null;
  coinsurance_pct?: number | null;
  coverage_limit?: number | null;
  exclusion_reason?: string | null;
}

export interface PayerPolicy {
  policy_id: string;
  payer_name: string;
  plan_name: string;
  plan_type?: string | null;
  insurer_user_id?: string | null;
  effective_date?: string | null;
  expiry_date?: string | null;
  annual_deductible?: number | null;
  oop_max?: number | null;
  default_coinsurance_pct?: number | null;
  default_copay?: number | null;
  requires_pre_auth?: boolean | null;
  is_default_for_payer: boolean;
  is_active: boolean;
  notes?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  coverage_rules?: PolicyCoverageRule[];
}

export interface ComparisonCodeFacet {
  billing_code?: string | null;
  drg_code?: string | null;
  billing_code_type?: string | null;
  service_description?: string | null;
  record_count: number;
}

export interface ComparisonFilters {
  payers: string[];
  hospitals: string[];
  settings: string[];
  codes: ComparisonCodeFacet[];
}

export interface PayerOfferRow {
  mrf_record_id?: string | null;
  payer_name?: string | null;
  plan_name?: string | null;
  policy_id?: string | null;
  hospital_name?: string | null;
  setting: string;
  source: 'mrf_and_policy' | 'mrf_only' | 'policy_only';
  match_type: 'exact_plan' | 'payer_fallback' | 'unmatched';
  policy_status: 'complete' | 'partial' | 'missing';
  missing_policy_fields: string[];
  price_type?: string | null;
  price_representation?: string | null;
  price_amount?: number | null;
  price_percentage?: number | null;
  price_algorithm?: string | null;
  currency?: string | null;
  rank?: number | null;
  delta_from_min?: number | null;
  delta_from_min_pct?: number | null;
  delta_from_median?: number | null;
  delta_from_median_pct?: number | null;
  is_covered?: boolean | null;
  requires_pre_auth?: boolean | null;
  annual_deductible?: number | null;
  oop_max?: number | null;
  copay_amount?: number | null;
  coinsurance_pct?: number | null;
  coverage_limit?: number | null;
  exclusion_reason?: string | null;
  estimated_patient_oop?: number | null;
  oop_assumption?: string | null;
  validation_status?: string | null;
  quality_score?: number | null;
  is_benchmark_eligible?: boolean | null;
  record_warnings: string[];
}

export interface ComparisonSummaryStats {
  payer_count: number;
  offer_count: number;
  dollar_offer_count: number;
  non_dollar_offer_count: number;
  min_price?: number | null;
  max_price?: number | null;
  median_price?: number | null;
  mean_price?: number | null;
  price_spread?: number | null;
  spread_pct?: number | null;
  lowest_payer?: string | null;
  highest_payer?: string | null;
}

export interface CrossPayerComparisonResponse {
  billing_code?: string | null;
  drg_code?: string | null;
  service_description?: string | null;
  hospital_name?: string | null;
  setting?: string | null;
  filters_applied: Record<string, unknown>;
  summary: ComparisonSummaryStats;
  rows: PayerOfferRow[];
  warnings: string[];
}

export interface PolicyCoverageCell {
  is_covered?: boolean | null;
  requires_pre_auth?: boolean | null;
  copay_amount?: number | null;
  coinsurance_pct?: number | null;
  coverage_limit?: number | null;
  exclusion_reason?: string | null;
  source: 'rule_override' | 'policy_default' | 'missing';
}

export interface PolicyCoverageMatrixRow {
  billing_code: string;
  billing_code_type?: string | null;
  service_description?: string | null;
  setting: string;
  comparison_status:
    | 'identical'
    | 'coverage_differs'
    | 'pre_auth_differs'
    | 'cost_sharing_differs'
    | 'multiple_differences'
    | 'incomplete';
  by_policy: Record<string, PolicyCoverageCell>;
}

export interface PolicyMatrixResponse {
  policies: PayerPolicy[];
  plan_differences: Record<string, any>;
  coverage_rows: PolicyCoverageMatrixRow[];
  summary: {
    total_codes_compared: number;
    covered_by_all: number;
    covered_by_some: number;
    pre_auth_differences: number;
    cost_sharing_differences: number;
  };
  warnings: string[];
}
