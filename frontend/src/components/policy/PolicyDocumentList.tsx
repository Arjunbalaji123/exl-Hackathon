import React, { useState } from 'react';
import {
  Search,
  RefreshCw,
  Eye,
  Download,
  Trash2,
  ScanLine,
  Loader2,
  FileText,
  Sparkles,
} from 'lucide-react';
import { toast } from 'react-toastify';
import { PolicyDocument, PolicyProcessingStatus } from '../../types';
import { useDeletePolicy, useExtractPolicy } from '../../hooks/usePolicies';
import { policyService } from '../../services/policyApi';

interface PolicyDocumentListProps {
  policies: PolicyDocument[];
  payers: string[];
  isLoading: boolean;
  payerFilter: string;
  statusFilter: string;
  searchQuery: string;
  onPayerFilterChange: (val: string) => void;
  onStatusFilterChange: (val: string) => void;
  onSearchQueryChange: (val: string) => void;
  onInspect: (policy: PolicyDocument) => void;
  onOpenClauses?: (policy: PolicyDocument) => void;
}

const STATUS_BADGE_MAP: Record<PolicyProcessingStatus, { label: string; className: string }> = {
  uploaded: { label: 'Uploaded', className: 'badge badge-info' },
  processing: { label: 'Processing', className: 'badge badge-warning' },
  extracted: { label: 'Extracted', className: 'badge badge-success' },
  pending_review: { label: 'Pending Review', className: 'badge badge-warning' },
  verified: { label: 'Verified', className: 'badge badge-success' },
  failed: { label: 'Failed', className: 'badge badge-danger' },
};

export const PolicyDocumentList: React.FC<PolicyDocumentListProps> = ({
  policies,
  payers,
  isLoading,
  payerFilter,
  statusFilter,
  searchQuery,
  onPayerFilterChange,
  onStatusFilterChange,
  onSearchQueryChange,
  onInspect,
  onOpenClauses,
}) => {
  const extractMutation = useExtractPolicy();
  const deleteMutation = useDeletePolicy();
  const [busyId, setBusyId] = useState<string | null>(null);

  const handleReExtract = async (doc: PolicyDocument) => {
    setBusyId(doc.document_id);
    try {
      const res = await extractMutation.mutateAsync({ policyId: doc.document_id });
      if (res.success) {
        toast.success(res.message);
      } else {
        toast.warning(res.message);
      }
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Failed to re-extract document.');
    } finally {
      setBusyId(null);
    }
  };

  const handleDownload = async (doc: PolicyDocument) => {
    try {
      const blob = await policyService.downloadDocumentBlob(doc.document_id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = doc.original_filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Failed to download PDF document.');
    }
  };

  const handleDelete = async (doc: PolicyDocument) => {
    const confirmed = window.confirm(
      `Delete policy "${doc.policy_name}" (${doc.document_id})? This removes its extracted text segments and stored PDF permanently.`
    );
    if (!confirmed) return;

    setBusyId(doc.document_id);
    try {
      await deleteMutation.mutateAsync(doc.document_id);
      toast.success(`Deleted ${doc.document_id}.`);
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Failed to delete policy.');
    } finally {
      setBusyId(null);
    }
  };

  const formatSize = (bytes: number) => {
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  };

  return (
    <div className="space-y-4">
      {/* Filters */}
      <div className="flex flex-col md:flex-row gap-3">
        <div className="relative flex-1">
          <Search
            style={{
              width: '15px',
              height: '15px',
              position: 'absolute',
              left: '0.8rem',
              top: '50%',
              transform: 'translateY(-50%)',
              color: 'var(--text-muted)',
              pointerEvents: 'none',
            }}
          />
          <input
            type="text"
            className="form-input"
            style={{ paddingLeft: '2.4rem' }}
            placeholder="Search policy name, payer, filename, or ID..."
            value={searchQuery}
            onChange={(e) => onSearchQueryChange(e.target.value)}
          />
        </div>

        <select
          className="form-input"
          style={{ width: 'auto', minWidth: '170px' }}
          value={payerFilter}
          onChange={(e) => onPayerFilterChange(e.target.value)}
        >
          <option value="">All Payers</option>
          {payers.map((payer) => (
            <option key={payer} value={payer}>
              {payer}
            </option>
          ))}
        </select>

        <select
          className="form-input"
          style={{ width: 'auto', minWidth: '165px' }}
          value={statusFilter}
          onChange={(e) => onStatusFilterChange(e.target.value)}
        >
          <option value="">All Statuses</option>
          <option value="uploaded">Uploaded</option>
          <option value="processing">Processing</option>
          <option value="extracted">Extracted</option>
          <option value="pending_review">Pending Review</option>
          <option value="verified">Verified</option>
          <option value="failed">Failed</option>
        </select>
      </div>

      {/* Table */}
      <div className="pro-table-wrap overflow-x-auto">
        <table className="pro-table">
          <thead>
            <tr>
              <th>Policy ID</th>
              <th>Payer / Policy</th>
              <th>Version</th>
              <th>Pages</th>
              <th>Status</th>
              <th>SHA-256</th>
              <th className="col-right">Actions</th>
            </tr>
          </thead>
          <tbody>
            {isLoading ? (
              <tr>
                <td colSpan={7} className="text-center py-8" style={{ color: 'var(--text-muted)' }}>
                  <span className="inline-flex items-center gap-2 text-xs">
                    <Loader2 className="animate-spin" style={{ width: '14px', height: '14px' }} />
                    Loading policies...
                  </span>
                </td>
              </tr>
            ) : policies.length === 0 ? (
              <tr>
                <td colSpan={7} className="text-center py-10" style={{ color: 'var(--text-muted)' }}>
                  <div className="flex flex-col items-center gap-2">
                    <FileText style={{ width: '24px', height: '24px', opacity: 0.5 }} />
                    <span className="text-xs">
                      No policy documents found. Upload a PDF policy to begin text extraction.
                    </span>
                  </div>
                </td>
              </tr>
            ) : (
              policies.map((doc) => {
                const badge = STATUS_BADGE_MAP[doc.processing_status] ?? {
                  label: doc.processing_status,
                  className: 'badge badge-neutral',
                };
                const isBusy = busyId === doc.document_id;
                return (
                  <tr key={doc.document_id}>
                    <td>
                      <div className="col-mono font-semibold" style={{ color: 'var(--accent-primary)' }}>
                        {doc.document_id}
                      </div>
                      <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        {formatSize(doc.file_size_bytes)}
                      </div>
                    </td>
                    <td>
                      <div className="col-bold">{doc.policy_name}</div>
                      <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                        {doc.payer_name} &middot; {doc.original_filename}
                      </div>
                      {doc.error_message && (
                        <div className="text-[11px] mt-0.5" style={{ color: doc.processing_status === 'failed' ? 'var(--danger)' : 'var(--warning)' }}>
                          {doc.error_message}
                        </div>
                      )}
                    </td>
                    <td>
                      <span className="col-mono">v{doc.current_version}</span>
                      {doc.effective_date && (
                        <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                          eff. {doc.effective_date}
                        </div>
                      )}
                    </td>
                    <td>
                      <div className="flex items-center gap-1.5">
                        <span className="col-mono">{doc.page_count}</span>
                        {doc.is_scanned && (
                          <span className="badge badge-warning" title="Scanned PDF detected">
                            <ScanLine style={{ width: '10px', height: '10px' }} />
                            Scanned
                          </span>
                        )}
                      </div>
                      <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                        {doc.segment_count ?? 0} seg.
                      </div>
                    </td>
                    <td>
                      <span className={badge.className}>{badge.label}</span>
                      {doc.extraction_method && (
                        <div className="text-[10px] font-mono mt-1" style={{ color: 'var(--text-muted)' }}>
                          {doc.extraction_method}
                        </div>
                      )}
                    </td>
                    <td>
                      <span className="col-mono" title={doc.file_hash}>
                        {doc.file_hash.slice(0, 10)}&hellip;
                      </span>
                    </td>
                    <td className="col-right">
                      <div className="inline-flex items-center gap-1.5">
                        <button
                          type="button"
                          className="btn btn-outline btn-sm"
                          onClick={() => onInspect(doc)}
                          title="Inspect extracted text"
                        >
                          <Eye style={{ width: '13px', height: '13px' }} />
                          Text
                        </button>
                        {onOpenClauses && (
                          <button
                            type="button"
                            className="btn btn-outline btn-sm"
                            onClick={() => onOpenClauses(doc)}
                            title="View or extract structured clauses"
                          >
                            <Sparkles style={{ width: '13px', height: '13px', color: 'var(--accent-primary)' }} />
                            Clauses
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn-outline btn-sm"
                          onClick={() => handleReExtract(doc)}
                          disabled={isBusy}
                          title="Re-run PDF text extraction"
                        >
                          <RefreshCw
                            className={isBusy ? 'animate-spin' : ''}
                            style={{ width: '13px', height: '13px' }}
                          />
                        </button>
                        <button
                          type="button"
                          className="btn btn-outline btn-sm"
                          onClick={() => handleDownload(doc)}
                          title="Download original PDF"
                        >
                          <Download style={{ width: '13px', height: '13px' }} />
                        </button>
                        <button
                          type="button"
                          className="btn btn-outline btn-sm"
                          onClick={() => handleDelete(doc)}
                          disabled={isBusy}
                          style={{ color: 'var(--danger)', borderColor: 'rgba(239, 68, 68, 0.3)' }}
                          title="Delete policy document"
                        >
                          <Trash2 style={{ width: '13px', height: '13px' }} />
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
