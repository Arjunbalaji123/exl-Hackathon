import React, { useState } from 'react';
import { GitCompare, Download, AlertTriangle, Loader2 } from 'lucide-react';
import { toast } from 'react-toastify';
import { PolicyCompareResponse, PolicyDocument } from '../../types';
import { useComparePolicies } from '../../hooks/usePolicies';
import { policyService } from '../../services/policyApi';

interface PolicyComparisonPanelProps {
  policies: PolicyDocument[];
}

const CMP_BADGE: Record<string, string> = {
  same: 'badge badge-success',
  different: 'badge badge-info',
  conditional: 'badge badge-warning',
  requires_review: 'badge badge-warning',
  not_specified: 'badge badge-neutral',
};

export const PolicyComparisonPanel: React.FC<PolicyComparisonPanelProps> = ({ policies }) => {
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [procedure, setProcedure] = useState('');
  const [drgCode, setDrgCode] = useState('');
  const [result, setResult] = useState<PolicyCompareResponse | null>(null);

  const compareMutation = useComparePolicies();

  const togglePolicy = (id: string) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  const handleCompare = async () => {
    if (selectedIds.length < 2) {
      toast.info('Select at least 2 policies to compare.');
      return;
    }
    try {
      const res = await compareMutation.mutateAsync({
        policy_ids: selectedIds,
        procedure: procedure.trim() || undefined,
        drg_code: drgCode.trim() || undefined,
      });
      setResult(res);
      toast.success(`Comparison ${res.comparison_id} generated.`);
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Comparison failed.');
    }
  };

  const handleExportCsv = async () => {
    if (!result) return;
    try {
      const blob = await policyService.exportComparisonCsvBlob(result.comparison_id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `${result.comparison_id}_comparison.csv`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'CSV export failed.');
    }
  };

  const handleExportJson = () => {
    if (!result) return;
    const blob = new Blob([JSON.stringify(result, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${result.comparison_id}_comparison.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  };

  return (
    <div className="space-y-4">
      {/* Selection Controls */}
      <div className="p-4 rounded-lg border space-y-3" style={{ borderColor: 'var(--border)', background: 'var(--bg-card)' }}>
        <div className="text-xs font-bold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
          Select 2 or more policies to benchmark
        </div>
        <div className="flex flex-wrap gap-2">
          {policies.length === 0 ? (
            <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
              Upload and extract at least two policies first.
            </div>
          ) : (
            policies.map((p) => {
              const active = selectedIds.includes(p.document_id);
              return (
                <button
                  key={p.document_id}
                  type="button"
                  onClick={() => togglePolicy(p.document_id)}
                  className="px-3 py-1.5 rounded-lg border text-xs font-medium cursor-pointer"
                  style={{
                    borderColor: active ? 'var(--accent-primary)' : 'var(--border)',
                    background: active ? 'var(--fill-violet)' : 'var(--bg-elevated)',
                    color: active ? 'var(--accent-primary)' : 'var(--text-primary)',
                  }}
                >
                  {p.payer_name} — {p.policy_name} (v{p.current_version})
                </button>
              );
            })
          )}
        </div>

        <div className="flex flex-col md:flex-row gap-3 pt-1">
          <input
            type="text"
            className="form-input"
            placeholder="Procedure filter (e.g. Joint Replacement)"
            value={procedure}
            onChange={(e) => setProcedure(e.target.value)}
          />
          <input
            type="text"
            className="form-input font-mono"
            style={{ maxWidth: '180px' }}
            placeholder="DRG-470"
            value={drgCode}
            onChange={(e) => setDrgCode(e.target.value)}
          />
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={selectedIds.length < 2 || compareMutation.isPending}
            onClick={handleCompare}
          >
            {compareMutation.isPending ? (
              <Loader2 className="animate-spin" style={{ width: '14px', height: '14px' }} />
            ) : (
              <GitCompare style={{ width: '14px', height: '14px' }} />
            )}
            Compare ({selectedIds.length})
          </button>
        </div>
      </div>

      {/* Results */}
      {result && (
        <div className="space-y-3">
          {/* Summary */}
          <div
            className="p-3.5 rounded-lg border flex flex-col md:flex-row md:items-center justify-between gap-3"
            style={{ borderColor: 'var(--border)', background: 'var(--bg-card)' }}
          >
            <div className="text-xs leading-relaxed" style={{ color: 'var(--text-primary)' }}>
              <strong>Summary:</strong> {result.summary}{' '}
              <span className="font-mono text-[10px]" style={{ color: 'var(--text-muted)' }}>
                ({result.latency_ms.toFixed(1)} ms)
              </span>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <button type="button" className="btn btn-outline btn-sm" onClick={handleExportCsv}>
                <Download style={{ width: '13px', height: '13px' }} /> CSV
              </button>
              <button type="button" className="btn btn-outline btn-sm" onClick={handleExportJson}>
                <Download style={{ width: '13px', height: '13px' }} /> JSON
              </button>
            </div>
          </div>

          {/* Compatibility warnings */}
          {result.compatibility_warnings.length > 0 && (
            <div
              className="p-3 rounded-lg border text-xs space-y-1"
              style={{ borderColor: 'rgba(245, 158, 11, 0.35)', background: 'var(--fill-amber)', color: 'var(--warning)' }}
            >
              {result.compatibility_warnings.map((w, idx) => (
                <div key={idx} className="flex items-center gap-2">
                  <AlertTriangle style={{ width: '14px', height: '14px', flexShrink: 0 }} />
                  <span>{w}</span>
                </div>
              ))}
            </div>
          )}

          {/* Matrix Table */}
          <div className="pro-table-wrap overflow-x-auto">
            <table className="pro-table">
              <thead>
                <tr>
                  <th>Requirement</th>
                  <th>Status</th>
                  {result.policies.map((p) => (
                    <th key={p.document_id}>
                      {p.payer_name}
                      <div className="text-[9px] font-normal normal-case" style={{ color: 'var(--text-muted)' }}>
                        {p.policy_name} v{p.policy_version}
                      </div>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {result.matrix.map((row) => (
                  <tr key={row.requirement_key}>
                    <td>
                      <div className="col-bold">{row.requirement_label}</div>
                      {row.note && (
                        <div className="text-[10px]" style={{ color: 'var(--text-muted)' }}>
                          {row.note}
                        </div>
                      )}
                    </td>
                    <td>
                      <span className={CMP_BADGE[row.status] || 'badge badge-neutral'}>
                        {row.status.replace(/_/g, ' ')}
                      </span>
                    </td>
                    {result.policies.map((p) => {
                      const cell = row.values[p.document_id];
                      return (
                        <td key={p.document_id} title={cell?.source_text || undefined}>
                          <div className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                            {cell?.display_value || 'Not specified'}
                          </div>
                          {cell?.source_page && (
                            <div className="text-[10px] font-mono" style={{ color: 'var(--text-muted)' }}>
                              {cell.clause_id} &middot; p.{cell.source_page}
                            </div>
                          )}
                        </td>
                      );
                    })}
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
