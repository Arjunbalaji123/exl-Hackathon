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

// ─────────────────────────────────────────────────────────────────────────────
// Policy Intelligence & Document Extraction (Phase 2)
// ─────────────────────────────────────────────────────────────────────────────

export type PolicyProcessingStatus =
  | 'uploaded'
  | 'processing'
  | 'extracted'
  | 'pending_review'
  | 'verified'
  | 'failed';

export interface ExtractionJob {
  job_id: string;
  document_id: string;
  job_type: string;
  status: string;
  pages_total: number;
  pages_processed: number;
  scanned_pages: number;
  empty_pages: number;
  headers_removed_count: number;
  ocr_used: boolean;
  extraction_method: string | null;
  latency_ms: number | null;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string | null;
}

export interface PolicyVersion {
  version_id: string;
  document_id: string;
  version_label: string;
  effective_date: string | null;
  expiration_date: string | null;
  file_hash: string;
  file_size_bytes: number;
  page_count: number;
  created_by: string | null;
  created_at: string | null;
}

export interface PolicyDocument {
  document_id: string;
  payer_name: string;
  policy_name: string;
  policy_number: string | null;
  current_version: string;
  effective_date: string | null;
  expiration_date: string | null;
  original_filename: string;
  file_hash: string;
  file_size_bytes: number;
  mime_type: string;
  page_count: number;
  is_scanned: boolean;
  extraction_method: string | null;
  processing_status: PolicyProcessingStatus;
  error_message: string | null;
  uploaded_by: string | null;
  created_at: string | null;
  updated_at: string | null;
  segment_count?: number;
}

export interface PolicyUploadResponse {
  success: boolean;
  message: string;
  document: PolicyDocument;
  extraction_job: ExtractionJob | null;
}

export interface BatchUploadItemResult {
  filename: string;
  success: boolean;
  status_code: number;
  document_id: string | null;
  processing_status: string | null;
  duplicate_of: string | null;
  error: string | null;
  page_count: number | null;
}

export interface PolicyBatchUploadResponse {
  total: number;
  succeeded: number;
  failed: number;
  duplicates: number;
  results: BatchUploadItemResult[];
}

export interface PolicyListResponse {
  total: number;
  skip: number;
  limit: number;
  policies: PolicyDocument[];
}

export interface PolicyDetailResponse {
  document: PolicyDocument;
  versions: PolicyVersion[];
  latest_job: ExtractionJob | null;
  segment_count: number;
}

export interface PolicyTextSegment {
  segment_id: number;
  document_id: string;
  page_number: number;
  segment_index: number;
  section_heading: string | null;
  text_content: string;
  raw_text: string;
  bbox: number[] | null;
  extraction_method: 'pymupdf' | 'tesseract_ocr' | 'empty' | string;
  is_scanned_page: boolean;
  char_count: number;
  created_at: string | null;
}

export interface PolicySegmentsResponse {
  document_id: string;
  total: number;
  skip: number;
  limit: number;
  page_number: number | null;
  segments: PolicyTextSegment[];
}

export interface PolicySummary {
  total_policies: number;
  total_payers: number;
  uploaded_count: number;
  processing_count: number;
  extracted_count: number;
  pending_review_count: number;
  verified_count: number;
  failed_count: number;
  scanned_count: number;
  total_pages: number;
  total_segments: number;
  payers: string[];
}

// ─────────────────────────────────────────────────────────────────────────────
// Policy Intelligence — Structured Clause Extraction (Phase 3)
// ─────────────────────────────────────────────────────────────────────────────

export interface ClauseCondition {
  condition_id?: number | null;
  condition_type: string;
  description: string;
  operator?: string | null;
  threshold_value?: number | null;
  threshold_unit?: string | null;
}

export interface ClauseEvidence {
  evidence_id?: number | null;
  page_number: number;
  segment_id?: number | null;
  section_heading?: string | null;
  quoted_text: string;
  bbox?: number[] | null;
  match_type: 'exact' | 'normalized' | 'partial' | 'unverified' | string;
}

export interface PolicyClause {
  clause_id: string;
  document_id: string;
  payer_name?: string | null;
  policy_name?: string | null;
  version_id?: string | null;
  category: string;
  procedure_name?: string | null;
  coverage_status: string;
  drg_codes: string[];
  procedure_codes: string[];
  diagnosis_codes: string[];
  prior_authorization?: boolean | null;
  precertification_required?: boolean | null;
  referral_required?: boolean | null;
  emergency_exception?: boolean | null;
  reimbursement_limit?: number | null;
  min_reimbursement?: number | null;
  reimbursement_pct?: number | null;
  deductible?: number | null;
  copayment?: number | null;
  coinsurance_pct?: number | null;
  currency?: string | null;
  limit_type?: string | null;
  submission_deadline_days?: number | null;
  length_of_stay_days?: number | null;
  frequency_limit?: string | null;
  age_restriction?: string | null;
  medical_necessity_required?: boolean | null;
  required_documentation: string[];
  exceptions: string[];
  conditions: ClauseCondition[];
  evidence: ClauseEvidence[];
  source_page?: number | null;
  source_text: string;
  extraction_method: string;
  validation_status: 'grounded' | 'requires_review' | 'unverified' | string;
  validation_flags: string[];
  review_status: string;
  reviewer_id?: string | null;
  review_comment?: string | null;
  reviewed_at?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface ExtractedPolicyMetadata {
  document_id?: string | null;
  detected_payer_name?: string | null;
  detected_policy_name?: string | null;
  detected_policy_number?: string | null;
  detected_policy_version?: string | null;
  detected_effective_date?: string | null;
  detected_expiration_date?: string | null;
  policy_category?: string | null;
  applicable_plan?: string | null;
  geographic_applicability?: string | null;
  extraction_method: string;
  source_pages: Record<string, number>;
  updated_at?: string | null;
}

export interface ContradictionWarning {
  procedure_name: string;
  clause_ids: string[];
  statuses: string[];
  detail: string;
}

export interface ValidationSummary {
  total_clauses: number;
  grounded_count: number;
  requires_review_count: number;
  unverified_count: number;
  contradictions: ContradictionWarning[];
  currencies_detected: string[];
  date_consistency_ok: boolean;
  flags_breakdown: Record<string, number>;
}

export interface ExtractClausesResponse {
  success: boolean;
  document_id: string;
  extraction_method: string;
  cache_hit: boolean;
  llm_used: boolean;
  llm_provider?: string | null;
  llm_warning?: string | null;
  clause_count: number;
  metadata: ExtractedPolicyMetadata;
  validation_summary: ValidationSummary;
  job_id?: string | null;
  latency_ms: number;
  message: string;
}

export interface PolicyClausesListResponse {
  document_id?: string | null;
  total: number;
  skip: number;
  limit: number;
  clauses: PolicyClause[];
}

export interface PolicyMetadataResponse {
  document_id: string;
  analyst_metadata: Record<string, string | null>;
  extracted_metadata?: ExtractedPolicyMetadata | null;
}

// ─────────────────────────────────────────────────────────────────────────────
// Policy Intelligence — Review, Comparison & Validation (Phases 4-6)
// ─────────────────────────────────────────────────────────────────────────────

export interface PolicyRevision {
  review_id: number;
  clause_id: string;
  document_id: string;
  action: 'edited' | 'approved' | 'rejected' | string;
  reviewer_id?: string | null;
  comment?: string | null;
  previous_snapshot?: Record<string, any> | null;
  new_snapshot?: Record<string, any> | null;
  created_at?: string | null;
}

export interface ComparisonPayerCell {
  document_id: string;
  payer_name: string;
  policy_name: string;
  policy_version: string;
  display_value: string;
  raw_value?: any;
  clause_id?: string | null;
  source_page?: number | null;
  source_text?: string | null;
  review_status?: string | null;
  currency?: string | null;
  limit_type?: string | null;
}

export interface ComparisonMatrixRow {
  requirement_key: string;
  requirement_label: string;
  category: string;
  status: 'same' | 'different' | 'conditional' | 'not_specified' | 'requires_review' | string;
  note?: string | null;
  values: Record<string, ComparisonPayerCell>;
}

export interface PolicyCompareResponse {
  comparison_id: string;
  policy_ids: string[];
  policies: Array<{
    document_id: string;
    payer_name: string;
    policy_name: string;
    policy_version: string;
    effective_date?: string | null;
    expiration_date?: string | null;
  }>;
  procedure?: string | null;
  drg_code?: string | null;
  matrix: ComparisonMatrixRow[];
  compatibility_warnings: string[];
  summary: string;
  latency_ms: number;
  created_at?: string | null;
}

export interface ValidationRuleResult {
  validation_id: string;
  claim_id: string;
  policy_id?: string | null;
  policy_version?: string | null;
  rule_id: string;
  rule_result: 'pass' | 'flag_for_review' | 'requires_review' | 'not_applicable' | string;
  risk_severity: 'low' | 'medium' | 'high' | 'critical' | string;
  explanation: string;
  clause_id?: string | null;
  source_page?: number | null;
  source_evidence?: string | null;
  recommended_action: string;
  created_at?: string | null;
}

export interface ClaimValidationResponse {
  claim_id: string;
  policy_id?: string | null;
  policy_name?: string | null;
  policy_version?: string | null;
  overall_status: string;
  risk_score: number;
  verified_clauses_evaluated: number;
  unverified_clauses_skipped: number;
  results: ValidationRuleResult[];
  advisory_notice: string;
}
