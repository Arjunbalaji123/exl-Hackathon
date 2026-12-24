import { api } from './api';
import {
  ClaimValidationResponse,
  ExtractClausesResponse,
  PolicyBatchUploadResponse,
  PolicyClause,
  PolicyClausesListResponse,
  PolicyCompareResponse,
  PolicyDetailResponse,
  PolicyListResponse,
  PolicyMetadataResponse,
  PolicyRevision,
  PolicySegmentsResponse,
  PolicySummary,
  PolicyUploadResponse,
  ValidationRuleResult,
} from '../types';

export interface PolicyUploadPayload {
  file: File;
  payer_name: string;
  policy_name: string;
  policy_version?: string;
  policy_number?: string;
  effective_date?: string;
  expiration_date?: string;
  auto_extract?: boolean;
  use_ocr?: boolean;
}

export interface PolicyBatchUploadPayload {
  files: File[];
  payer_name: string;
  policy_name_prefix?: string;
  policy_version?: string;
  effective_date?: string;
  expiration_date?: string;
  auto_extract?: boolean;
  use_ocr?: boolean;
}

export interface PolicyListParams {
  payer_name?: string;
  status?: string;
  search?: string;
  skip?: number;
  limit?: number;
}

export const policyService = {
  async getSummary(): Promise<PolicySummary> {
    const res = await api.get<PolicySummary>('/policies/summary');
    return res.data;
  },

  async listPolicies(params: PolicyListParams = {}): Promise<PolicyListResponse> {
    const cleanParams: Record<string, string | number> = {};
    if (params.payer_name) cleanParams.payer_name = params.payer_name;
    if (params.status) cleanParams.status = params.status;
    if (params.search) cleanParams.search = params.search;
    if (params.skip !== undefined) cleanParams.skip = params.skip;
    if (params.limit !== undefined) cleanParams.limit = params.limit;
    const res = await api.get<PolicyListResponse>('/policies', { params: cleanParams });
    return res.data;
  },

  async getPolicyDetail(policyId: string): Promise<PolicyDetailResponse> {
    const res = await api.get<PolicyDetailResponse>(`/policies/${policyId}`);
    return res.data;
  },

  async getSegments(
    policyId: string,
    params: { page_number?: number; search?: string; skip?: number; limit?: number } = {}
  ): Promise<PolicySegmentsResponse> {
    const cleanParams: Record<string, string | number> = {};
    if (params.page_number !== undefined) cleanParams.page_number = params.page_number;
    if (params.search) cleanParams.search = params.search;
    if (params.skip !== undefined) cleanParams.skip = params.skip;
    if (params.limit !== undefined) cleanParams.limit = params.limit;
    const res = await api.get<PolicySegmentsResponse>(`/policies/${policyId}/segments`, {
      params: cleanParams,
    });
    return res.data;
  },

  async uploadPolicy(
    payload: PolicyUploadPayload,
    onProgress?: (percent: number) => void
  ): Promise<PolicyUploadResponse> {
    const form = new FormData();
    form.append('file', payload.file);
    form.append('payer_name', payload.payer_name);
    form.append('policy_name', payload.policy_name);
    form.append('policy_version', payload.policy_version || '1.0');
    if (payload.policy_number) form.append('policy_number', payload.policy_number);
    if (payload.effective_date) form.append('effective_date', payload.effective_date);
    if (payload.expiration_date) form.append('expiration_date', payload.expiration_date);
    form.append('auto_extract', String(payload.auto_extract ?? true));
    if (payload.use_ocr !== undefined) form.append('use_ocr', String(payload.use_ocr));

    const res = await api.post<PolicyUploadResponse>('/policies/upload', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      onUploadProgress: (evt) => {
        if (onProgress && evt.total) {
          onProgress(Math.round((evt.loaded * 100) / evt.total));
        }
      },
    });
    return res.data;
  },

  async uploadPolicyBatch(
    payload: PolicyBatchUploadPayload,
    onProgress?: (percent: number) => void
  ): Promise<PolicyBatchUploadResponse> {
    const form = new FormData();
    payload.files.forEach((f) => form.append('files', f));
    form.append('payer_name', payload.payer_name);
    if (payload.policy_name_prefix) form.append('policy_name_prefix', payload.policy_name_prefix);
    form.append('policy_version', payload.policy_version || '1.0');
    if (payload.effective_date) form.append('effective_date', payload.effective_date);
    if (payload.expiration_date) form.append('expiration_date', payload.expiration_date);
    form.append('auto_extract', String(payload.auto_extract ?? true));
    if (payload.use_ocr !== undefined) form.append('use_ocr', String(payload.use_ocr));

    const res = await api.post<PolicyBatchUploadResponse>('/policies/upload-batch', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      onUploadProgress: (evt) => {
        if (onProgress && evt.total) {
          onProgress(Math.round((evt.loaded * 100) / evt.total));
        }
      },
    });
    return res.data;
  },

  async extractPolicy(policyId: string, useOcr?: boolean): Promise<PolicyUploadResponse> {
    const body = useOcr !== undefined ? { use_ocr: useOcr } : {};
    const res = await api.post<PolicyUploadResponse>(`/policies/${policyId}/extract`, body);
    return res.data;
  },

  async deletePolicy(policyId: string): Promise<{ success: boolean; document_id: string; message: string }> {
    const res = await api.delete(`/policies/${policyId}`);
    return res.data;
  },

  async downloadDocumentBlob(policyId: string): Promise<Blob> {
    const res = await api.get(`/policies/${policyId}/document`, { responseType: 'blob' });
    return res.data;
  },

  // ── Phase 3: Clause Extraction ────────────────────────────────────────────

  async extractClauses(
    policyId: string,
    opts: { use_llm?: boolean; force_refresh?: boolean } = {}
  ): Promise<ExtractClausesResponse> {
    const res = await api.post<ExtractClausesResponse>(`/policies/${policyId}/extract-clauses`, opts);
    return res.data;
  },

  async listClauses(params: {
    document_id?: string;
    payer_name?: string;
    category?: string;
    coverage_status?: string;
    review_status?: string;
    validation_status?: string;
    drg_code?: string;
    search?: string;
    skip?: number;
    limit?: number;
  } = {}): Promise<PolicyClausesListResponse> {
    const cleanParams: Record<string, string | number> = {};
    if (params.payer_name) cleanParams.payer_name = params.payer_name;
    if (params.category) cleanParams.category = params.category;
    if (params.coverage_status) cleanParams.coverage_status = params.coverage_status;
    if (params.review_status) cleanParams.review_status = params.review_status;
    if (params.validation_status) cleanParams.validation_status = params.validation_status;
    if (params.drg_code) cleanParams.drg_code = params.drg_code;
    if (params.search) cleanParams.search = params.search;
    if (params.skip !== undefined) cleanParams.skip = params.skip;
    if (params.limit !== undefined) cleanParams.limit = params.limit;

    const url = params.document_id
      ? `/policies/${params.document_id}/clauses`
      : '/policies/clauses/all';
    const res = await api.get<PolicyClausesListResponse>(url, { params: cleanParams });
    return res.data;
  },

  async getPolicyMetadata(policyId: string): Promise<PolicyMetadataResponse> {
    const res = await api.get<PolicyMetadataResponse>(`/policies/${policyId}/metadata`);
    return res.data;
  },

  async exportPolicyJson(policyId: string): Promise<any> {
    const res = await api.get(`/policies/${policyId}/export`);
    return res.data;
  },

  // ── Phase 4: Analyst Review & Revision History ────────────────────────────

  async updateClause(clauseId: string, patch: Record<string, any>): Promise<PolicyClause> {
    const res = await api.patch<PolicyClause>(`/policies/clauses/${clauseId}`, patch);
    return res.data;
  },

  async approveClause(clauseId: string, comment?: string): Promise<PolicyClause> {
    const res = await api.post<PolicyClause>(`/policies/clauses/${clauseId}/approve`, {
      comment: comment || undefined,
    });
    return res.data;
  },

  async rejectClause(clauseId: string, comment?: string): Promise<PolicyClause> {
    const res = await api.post<PolicyClause>(`/policies/clauses/${clauseId}/reject`, {
      comment: comment || undefined,
    });
    return res.data;
  },

  async getClauseRevisions(clauseId: string): Promise<{ clause_id: string; revisions: PolicyRevision[] }> {
    const res = await api.get(`/policies/clauses/${clauseId}/revisions`);
    return res.data;
  },

  // ── Phase 5: Cross-Payer Policy Comparison ────────────────────────────────

  async comparePolicies(payload: {
    policy_ids: string[];
    procedure?: string;
    drg_code?: string;
    categories?: string[];
  }): Promise<PolicyCompareResponse> {
    const res = await api.post<PolicyCompareResponse>('/policies/compare', payload);
    return res.data;
  },

  async exportComparisonCsvBlob(comparisonId: string): Promise<Blob> {
    const res = await api.get(`/policies/comparisons/${comparisonId}/export`, {
      responseType: 'blob',
    });
    return res.data;
  },

  // ── Phase 6: Policy-Based Claim Validation ────────────────────────────────

  async validateClaim(payload: {
    claim_id: string;
    policy_id?: string;
    payer_name?: string;
    procedure_name?: string;
    drg_code?: string;
    claimed_amount?: number;
    currency?: string;
    service_date?: string;
    submission_date?: string;
    prior_authorization_provided?: boolean;
    is_emergency?: boolean;
    submitted_documents?: string[];
  }): Promise<ClaimValidationResponse> {
    const res = await api.post<ClaimValidationResponse>('/policies/validate-claim', payload);
    return res.data;
  },

  async getClaimValidations(claimId: string): Promise<ValidationRuleResult[]> {
    const res = await api.get<ValidationRuleResult[]>(`/policies/validations/${claimId}`);
    return res.data;
  },
};
