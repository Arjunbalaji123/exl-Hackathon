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
