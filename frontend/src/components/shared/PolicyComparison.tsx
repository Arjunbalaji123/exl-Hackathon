import React, { useMemo, useState } from 'react';
import { AlertTriangle, Download, Plus, Scale, Search } from 'lucide-react';
import { toast } from 'react-toastify';
import {
  useCreatePolicy,
  useCrossPayerComparison,
  usePolicies,
  usePolicyFilters,
  usePolicyMatrix,
} from '../../hooks/usePolicyComparison';
import { policyComparisonService } from '../../services/api';
import { PayerPolicy, PolicySetting, User } from '../../types';

interface PolicyComparisonProps {
  currentUser: User;
}

type Mode = 'rates' | 'matrix' | 'manage';

const formatCurrency = (val?: number | null, currency?: string | null): string => {
  if (val === null || val === undefined) return '—';
  if (currency && currency !== 'USD') return `${val.toLocaleString()} ${currency}`;
  return `$${val.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
};

const formatBool = (val?: boolean | null): string => {
  if (val === null || val === undefined) return '—';
  return val ? 'Yes' : 'No';
};

export const PolicyComparison: React.FC<PolicyComparisonProps> = ({ currentUser }) => {
  const canWrite = currentUser.user_type === 'admin' || currentUser.user_type === 'insurer';

  const [mode, setMode] = useState<Mode>('rates');

  // Rate comparison filters
  const [drgCode, setDrgCode] = useState('470');
  const [billingCode, setBillingCode] = useState('');
  const [hospitalName, setHospitalName] = useState('');
  const [setting, setSetting] = useState('');
  const [benchmarkOnly, setBenchmarkOnly] = useState(true);
  const [includeNonDollar, setIncludeNonDollar] = useState(true);
  const [submittedParams, setSubmittedParams] = useState({
    drg_code: '470',
    billing_code: '',
    hospital_name: '',
    setting: '',
    benchmark_only: true,
    include_non_dollar: true,
  });

  // Matrix state
  const [selectedPolicyIds, setSelectedPolicyIds] = useState<string[]>([]);
  const matrixMutation = usePolicyMatrix();

  // Create policy form state
  const [payerName, setPayerName] = useState('');
  const [planName, setPlanName] = useState('');
  const [planType, setPlanType] = useState('PPO');
  const [annualDeductible, setAnnualDeductible] = useState('');
  const [oopMax, setOopMax] = useState('');
  const [defaultCopay, setDefaultCopay] = useState('');
  const [defaultCoinsurance, setDefaultCoinsurance] = useState('');
  const [requiresPreAuth, setRequiresPreAuth] = useState<string>('unknown');
  const [ruleCode, setRuleCode] = useState('');
  const [ruleSetting, setRuleSetting] = useState<PolicySetting>('INPATIENT');
  const [ruleCovered, setRuleCovered] = useState<string>('true');

  const { data: filters } = usePolicyFilters();
  const { data: policies = [], refetch: refetchPolicies } = usePolicies();
  const createPolicyMutation = useCreatePolicy();

  const compareEnabled = Boolean(submittedParams.billing_code || submittedParams.drg_code);
  const { data: comparison, isFetching, error } = useCrossPayerComparison(
    {
      billing_code: submittedParams.billing_code || undefined,
      drg_code: submittedParams.drg_code || undefined,
      hospital_name: submittedParams.hospital_name || undefined,
      setting: submittedParams.setting || undefined,
      benchmark_only: submittedParams.benchmark_only,
      include_non_dollar: submittedParams.include_non_dollar,
    },
    compareEnabled
  );

  const canEditPolicy = (policy: PayerPolicy) => {
    if (currentUser.user_type === 'admin') return true;
    return currentUser.user_type === 'insurer' && policy.insurer_user_id === currentUser.user_id;
  };

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    if (!drgCode.trim() && !billingCode.trim()) {
      toast.error('Enter a DRG code or billing code to compare.');
      return;
    }
    setSubmittedParams({
      drg_code: drgCode.trim(),
      billing_code: billingCode.trim(),
      hospital_name: hospitalName,
      setting,
      benchmark_only: benchmarkOnly,
      include_non_dollar: includeNonDollar,
    });
  };

  const handleExport = async () => {
    try {
      const blob = await policyComparisonService.exportCsv({
        billing_code: submittedParams.billing_code || undefined,
        drg_code: submittedParams.drg_code || undefined,
        hospital_name: submittedParams.hospital_name || undefined,
        setting: submittedParams.setting || undefined,
        benchmark_only: submittedParams.benchmark_only,
        include_non_dollar: submittedParams.include_non_dollar,
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'cross_payer_comparison.csv';
      a.click();
      URL.revokeObjectURL(url);
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Export failed.');
    }
  };

  const togglePolicySelection = (policyId: string) => {
    setSelectedPolicyIds(prev =>
      prev.includes(policyId) ? prev.filter(id => id !== policyId) : [...prev, policyId]
    );
  };

  const handleCompareMatrix = async () => {
    if (selectedPolicyIds.length < 2) {
      toast.error('Select at least 2 policies to compare.');
      return;
    }
    try {
      await matrixMutation.mutateAsync({ policyIds: selectedPolicyIds });
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Failed to compare policies.');
    }
  };

  const handleCreatePolicy = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!payerName.trim() || !planName.trim()) {
      toast.error('Payer name and plan name are required.');
      return;
    }
    const coverage_rules = ruleCode.trim()
      ? [
          {
            billing_code: ruleCode.trim(),
            setting: ruleSetting,
            is_covered: ruleCovered === 'unknown' ? null : ruleCovered === 'true',
          },
        ]
      : [];
    try {
      await createPolicyMutation.mutateAsync({
        payer_name: payerName.trim(),
        plan_name: planName.trim(),
        plan_type: planType.trim() || null,
        annual_deductible: annualDeductible === '' ? null : Number(annualDeductible),
        oop_max: oopMax === '' ? null : Number(oopMax),
        default_copay: defaultCopay === '' ? null : Number(defaultCopay),
        default_coinsurance_pct: defaultCoinsurance === '' ? null : Number(defaultCoinsurance),
        requires_pre_auth: requiresPreAuth === 'unknown' ? null : requiresPreAuth === 'true',
        coverage_rules,
      });
      toast.success('Payer policy created.');
      setPayerName('');
      setPlanName('');
      setAnnualDeductible('');
      setOopMax('');
      setDefaultCopay('');
      setDefaultCoinsurance('');
      setRequiresPreAuth('unknown');
      setRuleCode('');
      void refetchPolicies();
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Failed to create policy.');
    }
  };

  const inputStyle: React.CSSProperties = {
    padding: '0.55rem 0.7rem',
    borderRadius: 7,
    border: '1px solid var(--border)',
    background: 'var(--bg-primary)',
    color: 'var(--text-primary)',
    fontSize: '0.8rem',
  };

  const matrix = matrixMutation.data;
  const codeOptions = useMemo(() => filters?.codes || [], [filters]);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '1.25rem' }}>
      <div className="flex flex-wrap justify-between items-center gap-3">
        <div>
          <h3 style={{ fontSize: '1.05rem', fontWeight: 800, color: 'var(--text-primary)' }} className="flex items-center gap-2">
            <Scale size={18} /> Cross-Payer Policy Comparison
          </h3>
          <p style={{ marginTop: '0.25rem', fontSize: '0.75rem', color: 'var(--text-secondary)' }}>
            Compare negotiated MRF rates alongside structured payer policy terms and coverage rules. Missing attributes remain null.
          </p>
        </div>

        <div className="flex gap-2">
          {([
            ['rates', 'Rate Comparison'],
            ['matrix', 'Policy Matrix'],
            ...(canWrite ? [['manage', 'Manage Policies']] : []),
          ] as [Mode, string][]).map(([id, label]) => (
            <button
              key={id}
              onClick={() => setMode(id)}
              className="px-3 py-1.5 rounded border text-xs font-bold cursor-pointer"
              style={{
                borderColor: mode === id ? 'var(--accent-primary)' : 'var(--border)',
                color: mode === id ? 'var(--accent-primary)' : 'var(--text-secondary)',
                background: mode === id ? 'var(--fill-sky)' : 'transparent',
              }}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {/* ── Rate & Policy Comparison Mode ── */}
      {mode === 'rates' && (
        <>
          <form onSubmit={handleSearch} className="grid grid-cols-1 md:grid-cols-6 gap-3 items-end" style={{ padding: '1rem', borderRadius: 10, border: '1px solid var(--border)', background: 'var(--bg-primary)' }}>
            <label className="flex flex-col gap-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
              DRG Code
              <input value={drgCode} onChange={e => setDrgCode(e.target.value)} placeholder="e.g. 470" style={inputStyle} list="mrf-drg-codes" />
              <datalist id="mrf-drg-codes">
                {codeOptions.filter(c => c.drg_code).slice(0, 50).map(c => (
                  <option key={`${c.drg_code}-${c.billing_code}`} value={c.drg_code || ''}>{c.service_description || ''}</option>
                ))}
              </datalist>
            </label>
            <label className="flex flex-col gap-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
              Billing Code
              <input value={billingCode} onChange={e => setBillingCode(e.target.value)} placeholder="CPT / HCPCS" style={inputStyle} />
            </label>
            <label className="flex flex-col gap-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
              Hospital
              <select value={hospitalName} onChange={e => setHospitalName(e.target.value)} style={inputStyle}>
                <option value="">All hospitals</option>
                {(filters?.hospitals || []).map(h => (
                  <option key={h} value={h}>{h}</option>
                ))}
              </select>
            </label>
            <label className="flex flex-col gap-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
              Setting
              <select value={setting} onChange={e => setSetting(e.target.value)} style={inputStyle}>
                <option value="">All settings</option>
                <option value="INPATIENT">INPATIENT</option>
                <option value="OUTPATIENT">OUTPATIENT</option>
                <option value="BOTH">BOTH</option>
              </select>
            </label>
            <div className="flex flex-col gap-1.5 text-xs" style={{ color: 'var(--text-secondary)' }}>
              <label className="flex items-center gap-1.5 cursor-pointer">
                <input type="checkbox" checked={benchmarkOnly} onChange={e => setBenchmarkOnly(e.target.checked)} />
                Benchmark only
              </label>
              <label className="flex items-center gap-1.5 cursor-pointer">
                <input type="checkbox" checked={includeNonDollar} onChange={e => setIncludeNonDollar(e.target.checked)} />
                Include non-dollar
              </label>
            </div>
            <div className="flex gap-2">
              <button type="submit" className="px-3 py-2 rounded border text-xs font-bold flex items-center gap-1 cursor-pointer" style={{ borderColor: 'var(--accent-primary)', color: 'var(--accent-primary)' }}>
                <Search size={14} /> Compare
              </button>
              <button type="button" onClick={() => void handleExport()} className="px-2.5 py-2 rounded border text-xs font-bold cursor-pointer" title="Export CSV" style={{ borderColor: 'var(--border)', color: 'var(--text-secondary)' }}>
                <Download size={14} />
              </button>
            </div>
          </form>

          {error && (
            <div style={{ fontSize: '0.8rem', color: 'var(--danger)' }}>
              {(error as any)?.response?.data?.detail || 'Failed to load comparison data.'}
            </div>
          )}

          {comparison && (
            <>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                {[
                  ['Lowest Payer', comparison.summary.lowest_payer ? `${comparison.summary.lowest_payer} (${formatCurrency(comparison.summary.min_price)})` : '—'],
                  ['Highest Payer', comparison.summary.highest_payer ? `${comparison.summary.highest_payer} (${formatCurrency(comparison.summary.max_price)})` : '—'],
                  ['Median Rate', formatCurrency(comparison.summary.median_price)],
                  ['Price Spread', comparison.summary.price_spread != null ? `${formatCurrency(comparison.summary.price_spread)} (${comparison.summary.spread_pct ?? 0}%)` : '—'],
                ].map(([label, value]) => (
                  <div key={String(label)} style={{ padding: '0.85rem', borderRadius: 8, border: '1px solid var(--border)', background: 'var(--bg-primary)' }}>
                    <div style={{ fontSize: '0.65rem', textTransform: 'uppercase', color: 'var(--text-muted)', fontWeight: 700 }}>{label}</div>
                    <div style={{ marginTop: 4, fontSize: '1rem', fontWeight: 800, color: 'var(--text-primary)' }}>{value}</div>
                  </div>
                ))}
              </div>

              {comparison.warnings.length > 0 && (
                <div style={{ padding: '0.75rem 1rem', borderRadius: 8, border: '1px solid var(--warning)', background: 'var(--bg-primary)', display: 'flex', flexDirection: 'column', gap: '0.25rem' }}>
                  {comparison.warnings.map((w, i) => (
                    <div key={i} className="flex items-center gap-2 text-xs" style={{ color: 'var(--warning)' }}>
                      <AlertTriangle size={13} /> {w}
                    </div>
                  ))}
                </div>
              )}

              <div className="overflow-x-auto" style={{ border: '1px solid var(--border)', borderRadius: 10 }}>
                <table className="pro-table w-full">
                  <thead>
                    <tr>
                      <th>Rank</th>
                      <th>Payer / Plan</th>
                      <th>Hospital</th>
                      <th>Price</th>
                      <th>Δ Min</th>
                      <th>Covered</th>
                      <th>Pre-Auth</th>
                      <th>Est. OOP</th>
                      <th>Source</th>
                      <th>Policy Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {isFetching ? (
                      <tr><td colSpan={10} style={{ textAlign: 'center', padding: '1.5rem' }}>Loading comparison…</td></tr>
                    ) : comparison.rows.length === 0 ? (
                      <tr><td colSpan={10} style={{ textAlign: 'center', padding: '1.5rem', color: 'var(--text-muted)' }}>No matching MRF rates or policy rules found.</td></tr>
                    ) : comparison.rows.map((row, idx) => (
                      <tr key={row.mrf_record_id || `${row.policy_id}-${idx}`}>
                        <td className="mono">{row.rank ?? '—'}</td>
                        <td>
                          <div style={{ fontWeight: 700 }}>{row.payer_name || '—'}</div>
                          <div style={{ fontSize: '0.7rem', color: 'var(--text-muted)' }}>{row.plan_name || 'Unspecified plan'}</div>
                        </td>
                        <td>{row.hospital_name || '—'}</td>
                        <td className="mono">
                          {row.price_amount != null
                            ? formatCurrency(row.price_amount, row.currency)
                            : row.price_percentage != null
                              ? `${row.price_percentage}%`
                              : row.price_algorithm || '—'}
                        </td>
                        <td className="mono">
                          {row.delta_from_min != null ? `${formatCurrency(row.delta_from_min)} (${row.delta_from_min_pct ?? 0}%)` : '—'}
                        </td>
                        <td>{formatBool(row.is_covered)}</td>
                        <td>{formatBool(row.requires_pre_auth)}</td>
                        <td className="mono">{formatCurrency(row.estimated_patient_oop)}</td>
                        <td><span className="badge badge-info">{row.source}</span></td>
                        <td>
                          <span title={row.missing_policy_fields.length ? `Missing: ${row.missing_policy_fields.join(', ')}` : 'All core fields present'}>
                            {row.policy_status}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </>
      )}

      {/* ── Policy-to-Policy Matrix Mode ── */}
      {mode === 'matrix' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <div style={{ padding: '1rem', borderRadius: 10, border: '1px solid var(--border)', background: 'var(--bg-primary)' }}>
            <div className="flex flex-wrap justify-between items-center gap-2 mb-3">
              <strong style={{ fontSize: '0.85rem', color: 'var(--text-primary)' }}>Select 2+ Policies to Compare</strong>
              <button onClick={() => void handleCompareMatrix()} disabled={matrixMutation.isPending} className="px-3 py-1.5 rounded border text-xs font-bold cursor-pointer" style={{ borderColor: 'var(--accent-primary)', color: 'var(--accent-primary)' }}>
                Build Matrix
              </button>
            </div>
            {policies.length === 0 ? (
              <div style={{ fontSize: '0.8rem', color: 'var(--text-muted)' }}>No policies stored yet.</div>
            ) : (
              <div className="flex flex-wrap gap-2">
                {policies.map(p => (
                  <label key={p.policy_id} className="flex items-center gap-1.5 px-3 py-1.5 rounded border text-xs cursor-pointer" style={{ borderColor: selectedPolicyIds.includes(p.policy_id) ? 'var(--accent-primary)' : 'var(--border)', color: 'var(--text-primary)' }}>
                    <input type="checkbox" checked={selectedPolicyIds.includes(p.policy_id)} onChange={() => togglePolicySelection(p.policy_id)} />
                    {p.payer_name} — {p.plan_name}
                  </label>
                ))}
              </div>
            )}
          </div>

          {matrix && (
            <>
              <div className="overflow-x-auto" style={{ border: '1px solid var(--border)', borderRadius: 10 }}>
                <table className="pro-table w-full">
                  <thead>
                    <tr>
                      <th>Attribute</th>
                      {matrix.policies.map(p => (
                        <th key={p.policy_id}>{p.payer_name} ({p.plan_name})</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    <tr><td>Plan Type</td>{matrix.policies.map(p => <td key={p.policy_id}>{p.plan_type || '—'}</td>)}</tr>
                    <tr><td>Annual Deductible</td>{matrix.policies.map(p => <td key={p.policy_id} className="mono">{formatCurrency(p.annual_deductible)}</td>)}</tr>
                    <tr><td>OOP Maximum</td>{matrix.policies.map(p => <td key={p.policy_id} className="mono">{formatCurrency(p.oop_max)}</td>)}</tr>
                    <tr><td>Default Copay</td>{matrix.policies.map(p => <td key={p.policy_id} className="mono">{formatCurrency(p.default_copay)}</td>)}</tr>
                    <tr><td>Default Coinsurance</td>{matrix.policies.map(p => <td key={p.policy_id} className="mono">{p.default_coinsurance_pct != null ? `${p.default_coinsurance_pct}%` : '—'}</td>)}</tr>
                    <tr><td>Pre-Auth Required</td>{matrix.policies.map(p => <td key={p.policy_id}>{formatBool(p.requires_pre_auth)}</td>)}</tr>
                  </tbody>
                </table>
              </div>

              {matrix.coverage_rows.length > 0 && (
                <div className="overflow-x-auto" style={{ border: '1px solid var(--border)', borderRadius: 10 }}>
                  <table className="pro-table w-full">
                    <thead>
                      <tr>
                        <th>Code</th>
                        <th>Setting</th>
                        <th>Diff Status</th>
                        {matrix.policies.map(p => (
                          <th key={p.policy_id}>{p.payer_name} / {p.plan_name}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {matrix.coverage_rows.map(row => (
                        <tr key={`${row.billing_code}-${row.setting}`}>
                          <td className="mono">{row.billing_code}</td>
                          <td>{row.setting}</td>
                          <td>{row.comparison_status}</td>
                          {matrix.policies.map(p => {
                            const cell = row.by_policy[p.policy_id];
                            return (
                              <td key={p.policy_id} style={{ fontSize: '0.75rem' }}>
                                Covered: {formatBool(cell?.is_covered)} · Pre-Auth: {formatBool(cell?.requires_pre_auth)} · Copay: {formatCurrency(cell?.copay_amount)}
                              </td>
                            );
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {/* ── Manage Policies Mode (admin / owner-scoped insurer) ── */}
      {mode === 'manage' && canWrite && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '1rem' }}>
          <form onSubmit={handleCreatePolicy} style={{ padding: '1rem', borderRadius: 10, border: '1px solid var(--border)', background: 'var(--bg-primary)' }} className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <input value={payerName} onChange={e => setPayerName(e.target.value)} placeholder="Payer name *" style={inputStyle} />
            <input value={planName} onChange={e => setPlanName(e.target.value)} placeholder="Plan name *" style={inputStyle} />
            <input value={planType} onChange={e => setPlanType(e.target.value)} placeholder="Plan type (PPO/HMO)" style={inputStyle} />
            <select value={requiresPreAuth} onChange={e => setRequiresPreAuth(e.target.value)} style={inputStyle}>
              <option value="unknown">Pre-auth: Unknown (null)</option>
              <option value="true">Pre-auth: Required</option>
              <option value="false">Pre-auth: Not required</option>
            </select>
            <input type="number" min="0" step="0.01" value={annualDeductible} onChange={e => setAnnualDeductible(e.target.value)} placeholder="Annual deductible" style={inputStyle} />
            <input type="number" min="0" step="0.01" value={oopMax} onChange={e => setOopMax(e.target.value)} placeholder="OOP max" style={inputStyle} />
            <input type="number" min="0" step="0.01" value={defaultCopay} onChange={e => setDefaultCopay(e.target.value)} placeholder="Default copay" style={inputStyle} />
            <input type="number" min="0" max="100" step="0.1" value={defaultCoinsurance} onChange={e => setDefaultCoinsurance(e.target.value)} placeholder="Coinsurance %" style={inputStyle} />
            <input value={ruleCode} onChange={e => setRuleCode(e.target.value)} placeholder="Optional rule code (e.g. 470)" style={inputStyle} />
            <select value={ruleSetting} onChange={e => setRuleSetting(e.target.value as PolicySetting)} style={inputStyle}>
              <option value="INPATIENT">INPATIENT</option>
              <option value="OUTPATIENT">OUTPATIENT</option>
              <option value="BOTH">BOTH</option>
            </select>
            <select value={ruleCovered} onChange={e => setRuleCovered(e.target.value)} style={inputStyle}>
              <option value="true">Covered: Yes</option>
              <option value="false">Covered: No</option>
              <option value="unknown">Covered: Unknown (null)</option>
            </select>
            <button type="submit" disabled={createPolicyMutation.isPending} className="px-3 py-2 rounded border text-xs font-bold flex items-center justify-center gap-1 cursor-pointer" style={{ borderColor: 'var(--accent-primary)', color: 'var(--accent-primary)' }}>
              <Plus size={14} /> Add Policy
            </button>
          </form>

          <div className="overflow-x-auto" style={{ border: '1px solid var(--border)', borderRadius: 10 }}>
            <table className="pro-table w-full">
              <thead>
                <tr>
                  <th>Payer</th>
                  <th>Plan</th>
                  <th>Owner</th>
                  <th>Deductible</th>
                  <th>OOP Max</th>
                  <th>Edit Access</th>
                </tr>
              </thead>
              <tbody>
                {policies.length === 0 ? (
                  <tr><td colSpan={6} style={{ textAlign: 'center', padding: '1.5rem', color: 'var(--text-muted)' }}>No policies stored yet.</td></tr>
                ) : policies.map(p => (
                  <tr key={p.policy_id}>
                    <td style={{ fontWeight: 700 }}>{p.payer_name}</td>
                    <td>{p.plan_name}</td>
                    <td className="mono">{p.insurer_user_id || 'Unowned (admin)'}</td>
                    <td className="mono">{formatCurrency(p.annual_deductible)}</td>
                    <td className="mono">{formatCurrency(p.oop_max)}</td>
                    <td>{canEditPolicy(p) ? 'Editable' : 'Read-only'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};
