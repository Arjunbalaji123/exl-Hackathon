import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  policyService,
  PolicyBatchUploadPayload,
  PolicyListParams,
  PolicyUploadPayload,
} from '../services/policyApi';

export function usePolicySummary() {
  return useQuery({
    queryKey: ['policy-summary'],
    queryFn: () => policyService.getSummary(),
  });
}

export function usePolicies(params: PolicyListParams = {}) {
  return useQuery({
    queryKey: ['policies', params],
    queryFn: () => policyService.listPolicies(params),
  });
}

export function usePolicyDetail(policyId: string | null) {
  return useQuery({
    queryKey: ['policy-detail', policyId],
    queryFn: () => policyService.getPolicyDetail(policyId!),
    enabled: !!policyId,
  });
}

export function usePolicySegments(
  policyId: string | null,
  params: { page_number?: number; search?: string; skip?: number; limit?: number } = {}
) {
  return useQuery({
    queryKey: ['policy-segments', policyId, params],
    queryFn: () => policyService.getSegments(policyId!, params),
    enabled: !!policyId,
  });
}

export function useUploadPolicy() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      payload,
      onProgress,
    }: {
      payload: PolicyUploadPayload;
      onProgress?: (pct: number) => void;
    }) => policyService.uploadPolicy(payload, onProgress),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['policies'] });
      qc.invalidateQueries({ queryKey: ['policy-summary'] });
    },
  });
}

export function useUploadPolicyBatch() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      payload,
      onProgress,
    }: {
      payload: PolicyBatchUploadPayload;
      onProgress?: (pct: number) => void;
    }) => policyService.uploadPolicyBatch(payload, onProgress),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['policies'] });
      qc.invalidateQueries({ queryKey: ['policy-summary'] });
    },
  });
}

export function useExtractPolicy() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ policyId, useOcr }: { policyId: string; useOcr?: boolean }) =>
      policyService.extractPolicy(policyId, useOcr),
    onSuccess: (_, variables) => {
      qc.invalidateQueries({ queryKey: ['policies'] });
      qc.invalidateQueries({ queryKey: ['policy-summary'] });
      qc.invalidateQueries({ queryKey: ['policy-detail', variables.policyId] });
      qc.invalidateQueries({ queryKey: ['policy-segments', variables.policyId] });
    },
  });
}

export function useDeletePolicy() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (policyId: string) => policyService.deletePolicy(policyId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['policies'] });
      qc.invalidateQueries({ queryKey: ['policy-summary'] });
      qc.invalidateQueries({ queryKey: ['policy-clauses'] });
    },
  });
}

// ── Phase 3: Clause Extraction Hooks ─────────────────────────────────────────

export function useExtractClauses() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({
      policyId,
      use_llm,
      force_refresh,
    }: {
      policyId: string;
      use_llm?: boolean;
      force_refresh?: boolean;
    }) => policyService.extractClauses(policyId, { use_llm, force_refresh }),
    onSuccess: (_, vars) => {
      qc.invalidateQueries({ queryKey: ['policies'] });
      qc.invalidateQueries({ queryKey: ['policy-summary'] });
      qc.invalidateQueries({ queryKey: ['policy-detail', vars.policyId] });
      qc.invalidateQueries({ queryKey: ['policy-clauses'] });
      qc.invalidateQueries({ queryKey: ['policy-metadata', vars.policyId] });
    },
  });
}

export function usePolicyClauses(params: {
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
} = {}) {
  return useQuery({
    queryKey: ['policy-clauses', params],
    queryFn: () => policyService.listClauses(params),
  });
}

export function usePolicyMetadata(policyId: string | null) {
  return useQuery({
    queryKey: ['policy-metadata', policyId],
    queryFn: () => policyService.getPolicyMetadata(policyId!),
    enabled: !!policyId,
  });
}

// ── Phase 4: Review Hooks ────────────────────────────────────────────────────

export function useUpdateClause() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ clauseId, patch }: { clauseId: string; patch: Record<string, any> }) =>
      policyService.updateClause(clauseId, patch),
    onSuccess: (_, vars) => {
      qc.invalidateQueries({ queryKey: ['policy-clauses'] });
      qc.invalidateQueries({ queryKey: ['policies'] });
      qc.invalidateQueries({ queryKey: ['policy-summary'] });
      qc.invalidateQueries({ queryKey: ['clause-revisions', vars.clauseId] });
    },
  });
}

export function useApproveClause() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ clauseId, comment }: { clauseId: string; comment?: string }) =>
      policyService.approveClause(clauseId, comment),
    onSuccess: (_, vars) => {
      qc.invalidateQueries({ queryKey: ['policy-clauses'] });
      qc.invalidateQueries({ queryKey: ['policies'] });
      qc.invalidateQueries({ queryKey: ['policy-summary'] });
      qc.invalidateQueries({ queryKey: ['clause-revisions', vars.clauseId] });
    },
  });
}

export function useRejectClause() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ clauseId, comment }: { clauseId: string; comment?: string }) =>
      policyService.rejectClause(clauseId, comment),
    onSuccess: (_, vars) => {
      qc.invalidateQueries({ queryKey: ['policy-clauses'] });
      qc.invalidateQueries({ queryKey: ['policies'] });
      qc.invalidateQueries({ queryKey: ['policy-summary'] });
      qc.invalidateQueries({ queryKey: ['clause-revisions', vars.clauseId] });
    },
  });
}

export function useClauseRevisions(clauseId: string | null) {
  return useQuery({
    queryKey: ['clause-revisions', clauseId],
    queryFn: () => policyService.getClauseRevisions(clauseId!),
    enabled: !!clauseId,
  });
}

// ── Phase 5: Comparison Hook ─────────────────────────────────────────────────

export function useComparePolicies() {
  return useMutation({
    mutationFn: (payload: {
      policy_ids: string[];
      procedure?: string;
      drg_code?: string;
      categories?: string[];
    }) => policyService.comparePolicies(payload),
  });
}

// ── Phase 6: Claim Validation Hook ───────────────────────────────────────────

export function useValidateClaim() {
  return useMutation({
    mutationFn: (payload: {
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
    }) => policyService.validateClaim(payload),
  });
}
