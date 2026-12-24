import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { CompareParams, policyComparisonService } from '../services/api';
import { PayerPolicy, PolicyCoverageRule } from '../types';

export function usePolicies() {
  return useQuery({
    queryKey: ['policies'],
    queryFn: () => policyComparisonService.listPolicies(),
  });
}

export function usePolicyFilters() {
  return useQuery({
    queryKey: ['policy-filters'],
    queryFn: () => policyComparisonService.getFilters(),
  });
}

export function useCrossPayerComparison(params: CompareParams, enabled: boolean) {
  return useQuery({
    queryKey: ['policy-compare', params],
    queryFn: () => policyComparisonService.compare(params),
    enabled,
  });
}

export function usePolicyMatrix() {
  return useMutation({
    mutationFn: ({ policyIds, billingCodes }: { policyIds: string[]; billingCodes?: string[] }) =>
      policyComparisonService.compareMatrix(policyIds, billingCodes),
  });
}

export function useCreatePolicy() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: Partial<PayerPolicy> & { payer_name: string; plan_name: string; coverage_rules?: PolicyCoverageRule[] }) =>
      policyComparisonService.createPolicy(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['policies'] });
      queryClient.invalidateQueries({ queryKey: ['policy-filters'] });
      queryClient.invalidateQueries({ queryKey: ['policy-compare'] });
    },
  });
}

export function useUpdatePolicy() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ policyId, payload }: { policyId: string; payload: Partial<PayerPolicy> }) =>
      policyComparisonService.updatePolicy(policyId, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['policies'] });
      queryClient.invalidateQueries({ queryKey: ['policy-compare'] });
    },
  });
}

export function useUpsertPolicyRules() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ policyId, rules }: { policyId: string; rules: PolicyCoverageRule[] }) =>
      policyComparisonService.upsertRules(policyId, rules),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['policies'] });
      queryClient.invalidateQueries({ queryKey: ['policy-compare'] });
    },
  });
}
