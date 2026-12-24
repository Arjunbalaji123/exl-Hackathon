import React, { useState } from 'react';
import {
  FileText,
  UploadCloud,
  FolderOpen,
  Sparkles,
  Eye,
  GitCompare,
  ShieldCheck,
} from 'lucide-react';
import { PolicyDocument } from '../../types';
import { usePolicies, usePolicySummary } from '../../hooks/usePolicies';
import { PolicyUploadPanel } from './PolicyUploadPanel';
import { PolicyDocumentList } from './PolicyDocumentList';
import { PolicyTextPreview } from './PolicyTextPreview';
import { PolicyClausesPanel } from './PolicyClausesPanel';
import { PolicyEvidenceViewer } from './PolicyEvidenceViewer';
import { PolicyComparisonPanel } from './PolicyComparisonPanel';
import { PolicyValidationPanel } from './PolicyValidationPanel';

type PolicySubTab = 'documents' | 'clauses' | 'review' | 'compare' | 'validate' | 'upload';

export const PolicyIntelligencePanel: React.FC = () => {
  const [subTab, setSubTab] = useState<PolicySubTab>('documents');
  const [payerFilter, setPayerFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [inspectingPolicy, setInspectingPolicy] = useState<PolicyDocument | null>(null);
  const [clausesPolicyId, setClausesPolicyId] = useState<string>('');

  const { data: summary } = usePolicySummary();
  const { data: listResp, isLoading } = usePolicies({
    payer_name: payerFilter || undefined,
    status: statusFilter || undefined,
    search: searchQuery.trim() || undefined,
    limit: 100,
  });

  const policies = listResp?.policies ?? [];
  const payers = summary?.payers ?? [];

  return (
    <div className="space-y-6">
      {/* KPI Summary Strip */}
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        <div className="p-4 rounded-lg border" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
          <div className="text-[11px] font-semibold uppercase tracking-wider mb-1" style={{ color: 'var(--text-secondary)' }}>
            Total Policies
          </div>
          <div className="text-2xl font-extrabold font-mono" style={{ color: 'var(--text-primary)' }}>
            {summary?.total_policies ?? 0}
          </div>
        </div>

        <div className="p-4 rounded-lg border" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
          <div className="text-[11px] font-semibold uppercase tracking-wider mb-1" style={{ color: 'var(--text-secondary)' }}>
            Payers
          </div>
          <div className="text-2xl font-extrabold font-mono" style={{ color: 'var(--accent-secondary)' }}>
            {summary?.total_payers ?? 0}
          </div>
        </div>

        <div className="p-4 rounded-lg border" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
          <div className="text-[11px] font-semibold uppercase tracking-wider mb-1" style={{ color: 'var(--text-secondary)' }}>
            Extracted
          </div>
          <div className="text-2xl font-extrabold font-mono" style={{ color: 'var(--accent-emerald)' }}>
            {summary?.extracted_count ?? 0}
          </div>
        </div>

        <div className="p-4 rounded-lg border" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
          <div className="text-[11px] font-semibold uppercase tracking-wider mb-1" style={{ color: 'var(--text-secondary)' }}>
            Pages / Segments
          </div>
          <div className="text-2xl font-extrabold font-mono" style={{ color: 'var(--text-primary)' }}>
            {summary?.total_pages ?? 0}
            <span className="text-xs font-medium ml-1" style={{ color: 'var(--text-muted)' }}>
              / {summary?.total_segments ?? 0}
            </span>
          </div>
        </div>

        <div className="p-4 rounded-lg border" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
          <div className="text-[11px] font-semibold uppercase tracking-wider mb-1" style={{ color: 'var(--text-secondary)' }}>
            Failed
          </div>
          <div className="text-2xl font-extrabold font-mono" style={{ color: 'var(--danger)' }}>
            {summary?.failed_count ?? 0}
          </div>
        </div>
      </div>

      {/* Main Panel */}
      <div className="p-6 rounded-lg border shadow-sm space-y-5" style={{ borderColor: 'var(--border)', background: 'var(--bg-secondary)' }}>
        {inspectingPolicy ? (
          <PolicyTextPreview policy={inspectingPolicy} onBack={() => setInspectingPolicy(null)} />
        ) : (
          <>
            {/* Header + Sub-tabs */}
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-4" style={{ borderBottom: '1px solid var(--border)' }}>
              <div>
                <h2 className="text-lg font-bold flex items-center gap-2" style={{ color: 'var(--text-primary)' }}>
                  <FileText style={{ width: '18px', height: '18px', color: 'var(--accent-primary)' }} />
                  Policy Intelligence &amp; Document Extraction
                </h2>
                <p className="text-xs mt-0.5" style={{ color: 'var(--text-muted)' }}>
                  Upload policies, extract &amp; verify structured clauses, benchmark payers, and run policy-based claim checks.
                </p>
              </div>

              <div className="dash-tabs" role="tablist" aria-label="Policy module views">
                <button
                  type="button"
                  role="tab"
                  aria-selected={subTab === 'documents'}
                  className={`dash-tab flex items-center gap-1.5 ${subTab === 'documents' ? 'active' : ''}`}
                  onClick={() => setSubTab('documents')}
                >
                  <FolderOpen style={{ width: '13px', height: '13px' }} />
                  Documents
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={subTab === 'clauses'}
                  className={`dash-tab flex items-center gap-1.5 ${subTab === 'clauses' ? 'active' : ''}`}
                  onClick={() => setSubTab('clauses')}
                >
                  <Sparkles style={{ width: '13px', height: '13px' }} />
                  Clauses
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={subTab === 'review'}
                  className={`dash-tab flex items-center gap-1.5 ${subTab === 'review' ? 'active' : ''}`}
                  onClick={() => setSubTab('review')}
                >
                  <Eye style={{ width: '13px', height: '13px' }} />
                  Evidence Review
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={subTab === 'compare'}
                  className={`dash-tab flex items-center gap-1.5 ${subTab === 'compare' ? 'active' : ''}`}
                  onClick={() => setSubTab('compare')}
                >
                  <GitCompare style={{ width: '13px', height: '13px' }} />
                  Compare
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={subTab === 'validate'}
                  className={`dash-tab flex items-center gap-1.5 ${subTab === 'validate' ? 'active' : ''}`}
                  onClick={() => setSubTab('validate')}
                >
                  <ShieldCheck style={{ width: '13px', height: '13px' }} />
                  Validate Claim
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={subTab === 'upload'}
                  className={`dash-tab flex items-center gap-1.5 ${subTab === 'upload' ? 'active' : ''}`}
                  onClick={() => setSubTab('upload')}
                >
                  <UploadCloud style={{ width: '13px', height: '13px' }} />
                  Upload
                </button>
              </div>
            </div>

            {subTab === 'documents' && (
              <PolicyDocumentList
                policies={policies}
                payers={payers}
                isLoading={isLoading}
                payerFilter={payerFilter}
                statusFilter={statusFilter}
                searchQuery={searchQuery}
                onPayerFilterChange={setPayerFilter}
                onStatusFilterChange={setStatusFilter}
                onSearchQueryChange={setSearchQuery}
                onInspect={(policy) => setInspectingPolicy(policy)}
                onOpenClauses={(policy) => {
                  setClausesPolicyId(policy.document_id);
                  setSubTab('clauses');
                }}
              />
            )}
            {subTab === 'clauses' && (
              <PolicyClausesPanel
                key={clausesPolicyId}
                policies={policies}
                payers={payers}
                initialPolicyId={clausesPolicyId}
              />
            )}
            {subTab === 'review' && (
              <PolicyEvidenceViewer
                policies={policies}
                initialPolicyId={clausesPolicyId || undefined}
              />
            )}
            {subTab === 'compare' && (
              <PolicyComparisonPanel policies={policies} />
            )}
            {subTab === 'validate' && (
              <PolicyValidationPanel policies={policies} />
            )}
            {subTab === 'upload' && (
              <PolicyUploadPanel onUploadComplete={() => setSubTab('documents')} />
            )}
          </>
        )}
      </div>
    </div>
  );
};
