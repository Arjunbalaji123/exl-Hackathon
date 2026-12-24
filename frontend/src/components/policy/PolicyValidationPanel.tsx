import React, { useState } from 'react';
import { ShieldCheck, AlertTriangle, Loader2, Info } from 'lucide-react';
import { toast } from 'react-toastify';
import { ClaimValidationResponse, PolicyDocument } from '../../types';
import { useValidateClaim } from '../../hooks/usePolicies';
import { useUserClaims } from '../../hooks/useClaims';

interface PolicyValidationPanelProps {
  policies: PolicyDocument[];
}

const RULE_BADGE: Record<string, string> = {
  pass: 'badge badge-success',
  flag_for_review: 'badge badge-danger',
  requires_review: 'badge badge-warning',
  not_applicable: 'badge badge-neutral',
};

export const PolicyValidationPanel: React.FC<PolicyValidationPanelProps> = ({ policies }) => {
  const { data: claims = [] } = useUserClaims();
  const validateMutation = useValidateClaim();

  const [claimId, setClaimId] = useState('');
  const [policyId, setPolicyId] = useState(policies[0]?.document_id || '');
  const [procedureName, setProcedureName] = useState('');
  const [drgCode, setDrgCode] = useState('');
  const [claimedAmount, setClaimedAmount] = useState('');
  const [currency, setCurrency] = useState('USD');
  const [serviceDate, setServiceDate] = useState('');
  const [submissionDate, setSubmissionDate] = useState('');
  const [priorAuth, setPriorAuth] = useState<'unknown' | 'true' | 'false'>('unknown');
  const [isEmergency, setIsEmergency] = useState(false);
  const [submittedDocs, setSubmittedDocs] = useState('');
  const [response, setResponse] = useState<ClaimValidationResponse | null>(null);

  const handleSelectClaim = (id: string) => {
    setClaimId(id);
    const match = claims.find((c) => c.claim_id === id);
    if (match) {
      setClaimedAmount(String(match.total_amount));
    }
  };

  const handleValidate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!claimId.trim()) {
      toast.info('Enter or select a Claim ID.');
      return;
    }
    if (!policyId) {
      toast.info('Select a policy document.');
      return;
    }
    try {
      const res = await validateMutation.mutateAsync({
        claim_id: claimId.trim(),
        policy_id: policyId,
        procedure_name: procedureName.trim() || undefined,
        drg_code: drgCode.trim() || undefined,
        claimed_amount: claimedAmount ? Number(claimedAmount) : undefined,
        currency: currency || 'USD',
        service_date: serviceDate || undefined,
        submission_date: submissionDate || undefined,
        prior_authorization_provided:
          priorAuth === 'unknown' ? undefined : priorAuth === 'true',
        is_emergency: isEmergency,
        submitted_documents: submittedDocs.trim()
          ? submittedDocs.split(',').map((s) => s.trim()).filter(Boolean)
          : undefined,
      });
      setResponse(res);
      toast.success(`Validated ${res.claim_id} against ${res.policy_id || 'policy'}.`);
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Claim validation failed.');
    }
  };

  return (
    <div className="space-y-4">
      <div
        className="flex items-start gap-2.5 p-3 rounded-lg border text-xs"
        style={{ borderColor: 'rgba(59, 130, 246, 0.35)', background: 'var(--fill-sky)', color: 'var(--accent-secondary)' }}
      >
        <Info style={{ width: '15px', height: '15px', flexShrink: 0, marginTop: '1px' }} />
        <span>
          Only <strong>analyst-approved</strong> clauses are evaluated automatically. Validation results are advisory flags for human review and never auto-deny claims.
        </span>
      </div>

      <form
        onSubmit={handleValidate}
        className="p-4 rounded-lg border space-y-4"
        style={{ borderColor: 'var(--border)', background: 'var(--bg-card)' }}
      >
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
          <div className="form-group">
            <label className="form-label">Select Existing Claim (Optional)</label>
            <select
              className="form-input"
              value={claims.some((c) => c.claim_id === claimId) ? claimId : ''}
              onChange={(e) => handleSelectClaim(e.target.value)}
            >
              <option value="">Manual / Synthetic Claim</option>
              {claims.map((c) => (
                <option key={c.claim_id} value={c.claim_id}>
                  {c.claim_number} — ${c.total_amount.toFixed(2)} ({c.claim_status})
                </option>
              ))}
            </select>
          </div>

          <div className="form-group">
            <label className="form-label">Claim ID *</label>
            <input
              type="text"
              className="form-input font-mono"
              placeholder="e.g. CLM-DEMO-001"
              value={claimId}
              onChange={(e) => setClaimId(e.target.value)}
              required
            />
          </div>

          <div className="form-group">
            <label className="form-label">Applicable Policy *</label>
            <select
              className="form-input"
              value={policyId}
              onChange={(e) => setPolicyId(e.target.value)}
              required
            >
              <option value="">Select Policy...</option>
              {policies.map((p) => (
                <option key={p.document_id} value={p.document_id}>
                  {p.document_id} — {p.payer_name} ({p.processing_status})
                </option>
              ))}
            </select>
          </div>

          <div className="form-group">
            <label className="form-label">Procedure</label>
            <input
              type="text"
              className="form-input"
              placeholder="e.g. Joint Replacement"
              value={procedureName}
              onChange={(e) => setProcedureName(e.target.value)}
            />
          </div>

          <div className="form-group">
            <label className="form-label">DRG Code (Optional)</label>
            <input
              type="text"
              className="form-input font-mono"
              placeholder="e.g. DRG-470"
              value={drgCode}
              onChange={(e) => setDrgCode(e.target.value)}
            />
          </div>

          <div className="form-group">
            <label className="form-label">Claimed Amount &amp; Currency</label>
            <div className="flex gap-2">
              <input
                type="number"
                className="form-input font-mono"
                placeholder="25000"
                value={claimedAmount}
                onChange={(e) => setClaimedAmount(e.target.value)}
              />
              <input
                type="text"
                className="form-input font-mono"
                style={{ width: '80px' }}
                value={currency}
                onChange={(e) => setCurrency(e.target.value)}
              />
            </div>
          </div>

          <div className="form-group">
            <label className="form-label">Service / Discharge Date</label>
            <input
              type="date"
              className="form-input"
              value={serviceDate}
              onChange={(e) => setServiceDate(e.target.value)}
            />
          </div>

          <div className="form-group">
            <label className="form-label">Submission Date</label>
            <input
              type="date"
              className="form-input"
              value={submissionDate}
              onChange={(e) => setSubmissionDate(e.target.value)}
            />
          </div>

          <div className="form-group">
            <label className="form-label">Prior Authorization Status</label>
            <select
              className="form-input"
              value={priorAuth}
              onChange={(e) => setPriorAuth(e.target.value as any)}
            >
              <option value="unknown">Not Provided / Unknown</option>
              <option value="true">Provided / Approved</option>
              <option value="false">Missing</option>
            </select>
          </div>
        </div>

        <div className="flex flex-col md:flex-row md:items-end gap-3">
          <div className="form-group flex-1">
            <label className="form-label">Submitted Documents (comma-separated)</label>
            <input
              type="text"
              className="form-input"
              placeholder="e.g. Discharge Summary, Itemized Bill"
              value={submittedDocs}
              onChange={(e) => setSubmittedDocs(e.target.value)}
            />
          </div>

          <label className="flex items-center gap-2 text-xs pb-2 cursor-pointer" style={{ color: 'var(--text-secondary)' }}>
            <input
              type="checkbox"
              checked={isEmergency}
              onChange={(e) => setIsEmergency(e.target.checked)}
            />
            Emergency case
          </label>

          <button
            type="submit"
            className="btn btn-primary btn-sm"
            disabled={validateMutation.isPending}
          >
            {validateMutation.isPending ? (
              <Loader2 className="animate-spin" style={{ width: '14px', height: '14px' }} />
            ) : (
              <ShieldCheck style={{ width: '14px', height: '14px' }} />
            )}
            Validate Claim
          </button>
        </div>
      </form>

      {/* Results */}
      {response && (
        <div className="space-y-3">
          <div
            className="p-3.5 rounded-lg border flex flex-wrap items-center justify-between gap-3 text-xs"
            style={{ borderColor: 'var(--border)', background: 'var(--bg-card)' }}
          >
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono font-bold" style={{ color: 'var(--text-primary)' }}>
                {response.claim_id}
              </span>
              <span className={RULE_BADGE[response.overall_status] || 'badge badge-neutral'}>
                {response.overall_status.replace(/_/g, ' ')}
              </span>
              <span className="badge badge-info font-mono">
                risk score: {Math.round((response.risk_score ?? 0) * 100)}/100
              </span>
              <span style={{ color: 'var(--text-muted)' }}>
                Evaluated {response.verified_clauses_evaluated} verified clause(s) &middot; skipped{' '}
                {response.unverified_clauses_skipped} unverified
              </span>
            </div>
          </div>

          <div className="space-y-2">
            {response.results.map((r) => (
              <div
                key={r.validation_id}
                className="p-3.5 rounded-lg border space-y-1.5 text-xs"
                style={{ borderColor: 'var(--border)', background: 'var(--bg-card)' }}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="font-mono font-bold" style={{ color: 'var(--accent-primary)' }}>
                      {r.rule_id}
                    </span>
                    <span className={RULE_BADGE[r.rule_result] || 'badge badge-neutral'}>
                      {r.rule_result.replace(/_/g, ' ')}
                    </span>
                    <span className="badge badge-neutral">severity: {r.risk_severity}</span>
                  </div>
                  {r.source_page && (
                    <span className="font-mono text-[10px]" style={{ color: 'var(--text-muted)' }}>
                      {r.clause_id} &middot; p.{r.source_page}
                    </span>
                  )}
                </div>

                <div style={{ color: 'var(--text-primary)' }}>{r.explanation}</div>
                {r.source_evidence && (
                  <div
                    className="text-[11px] p-2 rounded border italic"
                    style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-elevated)', color: 'var(--text-secondary)' }}
                  >
                    &ldquo;{r.source_evidence}&rdquo;
                  </div>
                )}
                <div className="text-[11px] flex items-center gap-1.5" style={{ color: 'var(--text-secondary)' }}>
                  <AlertTriangle style={{ width: '12px', height: '12px', color: 'var(--warning)' }} />
                  <strong>Recommended action:</strong> {r.recommended_action}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
