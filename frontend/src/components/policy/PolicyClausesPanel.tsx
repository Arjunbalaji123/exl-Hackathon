import React, { useState } from 'react';
import {
  Search,
  Sparkles,
  Download,
  Loader2,
  AlertTriangle,
  ShieldCheck,
  ShieldAlert,
  ChevronDown,
  ChevronUp,
} from 'lucide-react';
import { toast } from 'react-toastify';
import { PolicyClause, PolicyDocument } from '../../types';
import { useExtractClauses, usePolicyClauses, usePolicyMetadata } from '../../hooks/usePolicies';
import { policyService } from '../../services/policyApi';

interface PolicyClausesPanelProps {
  policies: PolicyDocument[];
  payers: string[];
  initialPolicyId?: string;
}

const COVERAGE_BADGE: Record<string, string> = {
  covered: 'badge badge-success',
  conditional: 'badge badge-warning',
  excluded: 'badge badge-danger',
  requires_review: 'badge badge-warning',
  not_specified: 'badge badge-neutral',
};

const VALIDATION_BADGE: Record<string, string> = {
  grounded: 'badge badge-success',
  requires_review: 'badge badge-warning',
  unverified: 'badge badge-danger',
};

export const PolicyClausesPanel: React.FC<PolicyClausesPanelProps> = ({
  policies,
  payers,
  initialPolicyId = '',
}) => {
  const [selectedPolicyId, setSelectedPolicyId] = useState(initialPolicyId);
  const [payerFilter, setPayerFilter] = useState('');
  const [categoryFilter, setCategoryFilter] = useState('');
  const [coverageFilter, setCoverageFilter] = useState('');
  const [validationFilter, setValidationFilter] = useState('');
  const [drgFilter, setDrgFilter] = useState('');
  const [search, setSearch] = useState('');
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [forceRefresh, setForceRefresh] = useState(false);

  const extractMutation = useExtractClauses();
  const { data: metaResp } = usePolicyMetadata(selectedPolicyId || null);
  const { data: clausesResp, isLoading } = usePolicyClauses({
    document_id: selectedPolicyId || undefined,
    payer_name: !selectedPolicyId && payerFilter ? payerFilter : undefined,
    category: categoryFilter || undefined,
    coverage_status: coverageFilter || undefined,
    validation_status: validationFilter || undefined,
    drg_code: drgFilter.trim() || undefined,
    search: search.trim() || undefined,
    limit: 200,
  });

  const clauses = clausesResp?.clauses ?? [];

  const handleRunExtraction = async () => {
    if (!selectedPolicyId) {
      toast.info('Select a policy document first to extract clauses.');
      return;
    }
    try {
      const res = await extractMutation.mutateAsync({
        policyId: selectedPolicyId,
        force_refresh: forceRefresh,
      });
      if (res.llm_warning) {
        toast.info(`${res.message} (${res.llm_warning})`);
      } else {
        toast.success(res.message);
      }
      if (res.validation_summary.contradictions.length > 0) {
        toast.warning(
          `${res.validation_summary.contradictions.length} potential contradiction(s) flagged for review.`
        );
      }
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Clause extraction failed.');
    }
  };

  const handleExport = async () => {
    if (!selectedPolicyId) return;
    try {
      const data = await policyService.exportPolicyJson(selectedPolicyId);
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${selectedPolicyId}_clauses.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
      toast.success(`Exported ${selectedPolicyId}_clauses.json`);
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Export failed.');
    }
  };

  const formatMoney = (c: PolicyClause) => {
    if (c.reimbursement_limit !== null && c.reimbursement_limit !== undefined) {
      return `${c.currency || ''} ${c.reimbursement_limit.toLocaleString()}`.trim();
    }
    if (c.reimbursement_pct !== null && c.reimbursement_pct !== undefined) {
      return `${c.reimbursement_pct}%`;
    }
    if (c.deductible !== null && c.deductible !== undefined) {
      return `Ded: ${c.currency || ''} ${c.deductible.toLocaleString()}`.trim();
    }
    if (c.copayment !== null && c.copayment !== undefined) {
      return `Copay: ${c.currency || ''} ${c.copayment.toLocaleString()}`.trim();
    }
    return '—';
  };

  const detectedMeta = metaResp?.extracted_metadata;

  return (
    <div className="space-y-4">
      {/* Action Bar */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <select
            className="form-input"
            style={{ width: 'auto', minWidth: '240px' }}
            value={selectedPolicyId}
            onChange={(e) => setSelectedPolicyId(e.target.value)}
          >
            <option value="">All Extracted Policies</option>
            {policies.map((p) => (
              <option key={p.document_id} value={p.document_id}>
                {p.document_id} — {p.payer_name}: {p.policy_name}
              </option>
            ))}
          </select>

          {selectedPolicyId && (
            <label
              className="flex items-center gap-1.5 text-xs cursor-pointer"
              style={{ color: 'var(--text-secondary)' }}
            >
              <input
                type="checkbox"
                checked={forceRefresh}
                onChange={(e) => setForceRefresh(e.target.checked)}
              />
              Bypass cache
            </label>
          )}
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={!selectedPolicyId || extractMutation.isPending}
            onClick={handleRunExtraction}
          >
            {extractMutation.isPending ? (
              <Loader2 className="animate-spin" style={{ width: '13px', height: '13px' }} />
            ) : (
              <Sparkles style={{ width: '13px', height: '13px' }} />
            )}
            Extract Clauses
          </button>
          <button
            type="button"
            className="btn btn-outline btn-sm"
            disabled={!selectedPolicyId || clauses.length === 0}
            onClick={handleExport}
          >
            <Download style={{ width: '13px', height: '13px' }} />
            Export JSON
          </button>
        </div>
      </div>

      {/* Detected Metadata Summary (when a policy is selected) */}
      {selectedPolicyId && detectedMeta && (
        <div
          className="p-3.5 rounded-lg border grid grid-cols-2 md:grid-cols-4 gap-3 text-xs"
          style={{ borderColor: 'var(--border)', background: 'var(--bg-card)' }}
        >
          <div>
            <div className="text-[10px] uppercase font-bold" style={{ color: 'var(--text-muted)' }}>
              Detected Policy No.
            </div>
            <div className="font-mono mt-0.5" style={{ color: 'var(--text-primary)' }}>
              {detectedMeta.detected_policy_number || '—'}
            </div>
          </div>
          <div>
            <div className="text-[10px] uppercase font-bold" style={{ color: 'var(--text-muted)' }}>
              Category / Plan
            </div>
            <div className="mt-0.5" style={{ color: 'var(--text-primary)' }}>
              {detectedMeta.policy_category || detectedMeta.applicable_plan || '—'}
            </div>
          </div>
          <div>
            <div className="text-[10px] uppercase font-bold" style={{ color: 'var(--text-muted)' }}>
              Detected Effective Dates
            </div>
            <div className="font-mono mt-0.5" style={{ color: 'var(--text-primary)' }}>
              {detectedMeta.detected_effective_date || '—'}
              {detectedMeta.detected_expiration_date ? ` → ${detectedMeta.detected_expiration_date}` : ''}
            </div>
          </div>
          <div>
            <div className="text-[10px] uppercase font-bold" style={{ color: 'var(--text-muted)' }}>
              Geography / Method
            </div>
            <div className="mt-0.5 flex items-center gap-2" style={{ color: 'var(--text-primary)' }}>
              <span>{detectedMeta.geographic_applicability || '—'}</span>
              <span className="badge badge-neutral font-mono">{detectedMeta.extraction_method}</span>
            </div>
          </div>
        </div>
      )}

      {/* Filters */}
      <div className="grid grid-cols-1 md:grid-cols-3 lg:grid-cols-6 gap-2.5">
        <div className="relative md:col-span-2">
          <Search
            style={{
              width: '14px',
              height: '14px',
              position: 'absolute',
              left: '0.75rem',
              top: '50%',
              transform: 'translateY(-50%)',
              color: 'var(--text-muted)',
              pointerEvents: 'none',
            }}
          />
          <input
            type="text"
            className="form-input"
            style={{ paddingLeft: '2.2rem' }}
            placeholder="Search procedure, source quote, or ID..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>

        {!selectedPolicyId && (
          <select
            className="form-input"
            value={payerFilter}
            onChange={(e) => setPayerFilter(e.target.value)}
          >
            <option value="">All Payers</option>
            {payers.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        )}

        <select
          className="form-input"
          value={categoryFilter}
          onChange={(e) => setCategoryFilter(e.target.value)}
        >
          <option value="">All Categories</option>
          <option value="coverage">Coverage</option>
          <option value="exclusion">Exclusion</option>
          <option value="financial">Financial</option>
          <option value="authorization">Authorization</option>
          <option value="medical_necessity">Medical Necessity</option>
          <option value="claim_submission">Claim Submission</option>
          <option value="drg_rule">DRG Rule</option>
        </select>

        <select
          className="form-input"
          value={coverageFilter}
          onChange={(e) => setCoverageFilter(e.target.value)}
        >
          <option value="">All Coverage</option>
          <option value="covered">Covered</option>
          <option value="conditional">Conditional</option>
          <option value="excluded">Excluded</option>
          <option value="requires_review">Requires Review</option>
          <option value="not_specified">Not Specified</option>
        </select>

        <select
          className="form-input"
          value={validationFilter}
          onChange={(e) => setValidationFilter(e.target.value)}
        >
          <option value="">All Validation</option>
          <option value="grounded">Grounded</option>
          <option value="requires_review">Needs Review</option>
          <option value="unverified">Unverified</option>
        </select>

        <input
          type="text"
          className="form-input font-mono"
          placeholder="DRG-470"
          value={drgFilter}
          onChange={(e) => setDrgFilter(e.target.value)}
        />
      </div>

      {/* Table */}
      <div className="pro-table-wrap overflow-x-auto">
        <table className="pro-table">
          <thead>
            <tr>
              <th>Clause</th>
              <th>Category / Procedure</th>
              <th>Coverage</th>
              <th>Financial / Limit</th>
              <th>Auth / Deadline</th>
              <th>Validation</th>
              <th className="col-right">Page</th>
            </tr>
          </thead>
          <tbody>
            {isLoading ? (
              <tr>
                <td colSpan={7} className="text-center py-8 text-xs" style={{ color: 'var(--text-muted)' }}>
                  <Loader2 className="animate-spin inline mr-2" style={{ width: '14px', height: '14px' }} />
                  Loading extracted clauses...
                </td>
              </tr>
            ) : clauses.length === 0 ? (
              <tr>
                <td colSpan={7} className="text-center py-10 text-xs" style={{ color: 'var(--text-muted)' }}>
                  No clauses extracted yet. Select a policy above and click &ldquo;Extract Clauses&rdquo;.
                </td>
              </tr>
            ) : (
              clauses.map((c) => {
                const isExpanded = expandedId === c.clause_id;
                return (
                  <React.Fragment key={c.clause_id}>
                    <tr
                      onClick={() => setExpandedId(isExpanded ? null : c.clause_id)}
                      style={{ cursor: 'pointer' }}
                    >
                      <td>
                        <div className="col-mono font-semibold" style={{ color: 'var(--accent-primary)' }}>
                          {c.clause_id}
                        </div>
                        <div className="text-[10px]" style={{ color: 'var(--text-muted)' }}>
                          {c.payer_name || c.document_id}
                        </div>
                      </td>
                      <td>
                        <div className="col-bold">
                          {c.procedure_name || c.category.replace(/_/g, ' ')}
                        </div>
                        <div className="flex flex-wrap items-center gap-1 mt-1">
                          <span className="badge badge-neutral text-[9px]">
                            {c.category.replace(/_/g, ' ')}
                          </span>
                          {c.drg_codes.map((d) => (
                            <span key={d} className="badge badge-info font-mono text-[9px]">
                              {d}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td>
                        <span className={COVERAGE_BADGE[c.coverage_status] || 'badge badge-neutral'}>
                          {c.coverage_status.replace(/_/g, ' ')}
                        </span>
                      </td>
                      <td className="col-mono">
                        <div>{formatMoney(c)}</div>
                        {c.limit_type && (
                          <div className="text-[10px]" style={{ color: 'var(--text-muted)' }}>
                            {c.limit_type.replace(/_/g, ' ')}
                          </div>
                        )}
                      </td>
                      <td className="text-xs">
                        {c.prior_authorization === true && (
                          <span className="badge badge-warning">Prior Auth</span>
                        )}
                        {c.emergency_exception === true && (
                          <span className="badge badge-info ml-1">Emerg. Exempt</span>
                        )}
                        {c.submission_deadline_days !== null && c.submission_deadline_days !== undefined && (
                          <div className="text-[11px] font-mono mt-0.5" style={{ color: 'var(--text-secondary)' }}>
                            {c.submission_deadline_days}d deadline
                          </div>
                        )}
                        {c.prior_authorization !== true &&
                          c.emergency_exception !== true &&
                          (c.submission_deadline_days === null || c.submission_deadline_days === undefined) && (
                            <span style={{ color: 'var(--text-muted)' }}>—</span>
                          )}
                      </td>
                      <td>
                        <span className={VALIDATION_BADGE[c.validation_status] || 'badge badge-neutral'}>
                          {c.validation_status === 'grounded' ? (
                            <ShieldCheck style={{ width: '10px', height: '10px' }} />
                          ) : (
                            <ShieldAlert style={{ width: '10px', height: '10px' }} />
                          )}
                          {c.validation_status.replace(/_/g, ' ')}
                        </span>
                        <div className="text-[10px] font-mono mt-0.5" style={{ color: 'var(--text-muted)' }}>
                          {c.extraction_method}
                        </div>
                      </td>
                      <td className="col-right col-mono">
                        <span className="inline-flex items-center gap-1">
                          p.{c.source_page ?? '—'}
                          {isExpanded ? (
                            <ChevronUp style={{ width: '13px', height: '13px' }} />
                          ) : (
                            <ChevronDown style={{ width: '13px', height: '13px' }} />
                          )}
                        </span>
                      </td>
                    </tr>
                    {isExpanded && (
                      <tr>
                        <td colSpan={7} style={{ background: 'var(--bg-card)', padding: '1rem 1.25rem' }}>
                          <div className="space-y-3 text-xs">
                            <div>
                              <div className="text-[10px] font-bold uppercase tracking-wider mb-1" style={{ color: 'var(--text-muted)' }}>
                                Verbatim Source Evidence (Page {c.source_page ?? '—'})
                              </div>
                              <div
                                className="p-2.5 rounded border leading-relaxed"
                                style={{
                                  background: 'var(--bg-elevated)',
                                  borderColor: 'var(--border)',
                                  color: 'var(--text-primary)',
                                }}
                              >
                                &ldquo;{c.source_text}&rdquo;
                              </div>
                            </div>

                            {c.validation_flags.length > 0 && (
                              <div className="flex flex-wrap items-center gap-1.5">
                                <AlertTriangle style={{ width: '13px', height: '13px', color: 'var(--warning)' }} />
                                <span className="font-semibold" style={{ color: 'var(--warning)' }}>
                                  Validation flags:
                                </span>
                                {c.validation_flags.map((f) => (
                                  <span key={f} className="badge badge-warning font-mono text-[10px]">
                                    {f}
                                  </span>
                                ))}
                              </div>
                            )}

                            {(c.age_restriction || c.frequency_limit || c.length_of_stay_days) && (
                              <div className="flex flex-wrap gap-2 text-[11px]">
                                {c.age_restriction && (
                                  <span className="badge badge-info">Age: {c.age_restriction}</span>
                                )}
                                {c.frequency_limit && (
                                  <span className="badge badge-neutral">Freq: {c.frequency_limit}</span>
                                )}
                                {c.length_of_stay_days !== null && c.length_of_stay_days !== undefined && (
                                  <span className="badge badge-neutral">Max stay: {c.length_of_stay_days}d</span>
                                )}
                              </div>
                            )}

                            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                              {c.conditions.length > 0 && (
                                <div>
                                  <div className="text-[10px] font-bold uppercase mb-1" style={{ color: 'var(--text-muted)' }}>
                                    Conditions
                                  </div>
                                  <ul className="list-disc pl-4 space-y-0.5" style={{ color: 'var(--text-secondary)' }}>
                                    {c.conditions.map((cond, idx) => (
                                      <li key={idx}>
                                        <span className="font-semibold uppercase text-[10px] mr-1">
                                          [{cond.condition_type}]
                                        </span>
                                        {cond.description}
                                      </li>
                                    ))}
                                  </ul>
                                </div>
                              )}
                              {(c.required_documentation.length > 0 || c.exceptions.length > 0) && (
                                <div className="space-y-2">
                                  {c.required_documentation.length > 0 && (
                                    <div>
                                      <div className="text-[10px] font-bold uppercase mb-1" style={{ color: 'var(--text-muted)' }}>
                                        Required Documentation
                                      </div>
                                      <div className="flex flex-wrap gap-1">
                                        {c.required_documentation.map((doc) => (
                                          <span key={doc} className="badge badge-neutral">
                                            {doc}
                                          </span>
                                        ))}
                                      </div>
                                    </div>
                                  )}
                                  {c.exceptions.length > 0 && (
                                    <div>
                                      <div className="text-[10px] font-bold uppercase mb-1" style={{ color: 'var(--text-muted)' }}>
                                        Exceptions
                                      </div>
                                      <div style={{ color: 'var(--text-secondary)' }}>
                                        {c.exceptions.join(' · ')}
                                      </div>
                                    </div>
                                  )}
                                </div>
                              )}
                            </div>
                          </div>
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
