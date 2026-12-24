import React, { useEffect, useState } from 'react';
import {
  CheckCircle2,
  XCircle,
  Edit3,
  History,
  FileText,
  Save,
  ChevronLeft,
  ChevronRight,
  Loader2,
} from 'lucide-react';
import { toast } from 'react-toastify';
import { PolicyClause, PolicyDocument } from '../../types';
import {
  useApproveClause,
  useClauseRevisions,
  usePolicyClauses,
  usePolicySegments,
  useRejectClause,
  useUpdateClause,
} from '../../hooks/usePolicies';
import { policyService } from '../../services/policyApi';

interface PolicyEvidenceViewerProps {
  policies: PolicyDocument[];
  initialPolicyId?: string;
}

const REVIEW_BADGE: Record<string, string> = {
  approved: 'badge badge-success',
  rejected: 'badge badge-danger',
  edited: 'badge badge-info',
  pending: 'badge badge-warning',
};

function highlightMatch(text: string, snippet: string) {
  if (!snippet || snippet.trim().length < 6) return text;
  const idx = text.toLowerCase().indexOf(snippet.trim().toLowerCase());
  if (idx === -1) return text;
  return (
    <>
      {text.slice(0, idx)}
      <mark
        style={{
          background: 'rgba(245, 158, 11, 0.35)',
          color: 'var(--text-primary)',
          padding: '0 2px',
          borderRadius: '3px',
        }}
      >
        {text.slice(idx, idx + snippet.trim().length)}
      </mark>
      {text.slice(idx + snippet.trim().length)}
    </>
  );
}

export const PolicyEvidenceViewer: React.FC<PolicyEvidenceViewerProps> = ({
  policies,
  initialPolicyId,
}) => {
  const [policyId, setPolicyId] = useState(initialPolicyId || policies[0]?.document_id || '');
  const [currentPage, setCurrentPage] = useState(1);
  const [viewerMode, setViewerMode] = useState<'highlighted' | 'pdf'>('highlighted');
  const [pdfBlobUrl, setPdfBlobUrl] = useState<string | null>(null);
  const [selectedClause, setSelectedClause] = useState<PolicyClause | null>(null);
  const [comment, setComment] = useState('');
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState<Record<string, any>>({});
  const [showRevisionsFor, setShowRevisionsFor] = useState<string | null>(null);

  const selectedDoc = policies.find((p) => p.document_id === policyId);
  const pageCount = Math.max(1, selectedDoc?.page_count ?? 1);

  const { data: clausesResp, isLoading: loadingClauses } = usePolicyClauses({
    document_id: policyId || undefined,
    limit: 200,
  });
  const { data: segResp, isLoading: loadingSegs } = usePolicySegments(policyId || null, {
    page_number: currentPage,
    limit: 200,
  });
  const { data: revResp } = useClauseRevisions(showRevisionsFor);

  const approveMutation = useApproveClause();
  const rejectMutation = useRejectClause();
  const updateMutation = useUpdateClause();

  const clauses = clausesResp?.clauses ?? [];
  const pageSegments = segResp?.segments ?? [];

  useEffect(() => {
    if (!policyId && policies.length > 0) {
      setPolicyId(policies[0].document_id);
    }
  }, [policies, policyId]);

  // Fetch private PDF via authenticated blob URL when PDF iframe mode is active
  useEffect(() => {
    if (viewerMode !== 'pdf' || !policyId) return;
    let active = true;
    let createdUrl: string | null = null;
    policyService
      .downloadDocumentBlob(policyId)
      .then((blob) => {
        if (!active) return;
        createdUrl = URL.createObjectURL(blob);
        setPdfBlobUrl(createdUrl);
      })
      .catch(() => {
        if (active) toast.error('Could not load PDF preview.');
      });
    return () => {
      active = false;
      if (createdUrl) URL.revokeObjectURL(createdUrl);
    };
  }, [viewerMode, policyId]);

  const jumpToClause = (clause: PolicyClause) => {
    setSelectedClause(clause);
    if (clause.source_page && clause.source_page >= 1) {
      setCurrentPage(clause.source_page);
    }
  };

  const startEdit = (clause: PolicyClause) => {
    setEditingId(clause.clause_id);
    setEditDraft({
      procedure_name: clause.procedure_name ?? '',
      coverage_status: clause.coverage_status,
      reimbursement_limit: clause.reimbursement_limit ?? '',
      currency: clause.currency ?? '',
      prior_authorization:
        clause.prior_authorization === null || clause.prior_authorization === undefined
          ? ''
          : String(clause.prior_authorization),
      submission_deadline_days: clause.submission_deadline_days ?? '',
      review_comment: '',
    });
  };

  const saveEdit = async (clauseId: string) => {
    const patch: Record<string, any> = {
      procedure_name: editDraft.procedure_name || null,
      coverage_status: editDraft.coverage_status,
      currency: editDraft.currency || null,
      review_comment: editDraft.review_comment || undefined,
    };
    if (editDraft.reimbursement_limit !== '') {
      patch.reimbursement_limit = Number(editDraft.reimbursement_limit);
    }
    if (editDraft.submission_deadline_days !== '') {
      patch.submission_deadline_days = Number(editDraft.submission_deadline_days);
    }
    if (editDraft.prior_authorization === 'true') patch.prior_authorization = true;
    else if (editDraft.prior_authorization === 'false') patch.prior_authorization = false;
    else patch.prior_authorization = null;

    try {
      await updateMutation.mutateAsync({ clauseId, patch });
      toast.success(`Saved edits for ${clauseId}.`);
      setEditingId(null);
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Failed to update clause.');
    }
  };

  const handleApprove = async (clauseId: string) => {
    try {
      await approveMutation.mutateAsync({ clauseId, comment: comment.trim() || undefined });
      toast.success(`Clause ${clauseId} approved.`);
      setComment('');
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Approval failed.');
    }
  };

  const handleReject = async (clauseId: string) => {
    try {
      await rejectMutation.mutateAsync({ clauseId, comment: comment.trim() || undefined });
      toast.info(`Clause ${clauseId} rejected.`);
      setComment('');
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Rejection failed.');
    }
  };

  return (
    <div className="space-y-4">
      {/* Selector Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <select
          className="form-input"
          style={{ width: 'auto', minWidth: '280px' }}
          value={policyId}
          onChange={(e) => {
            setPolicyId(e.target.value);
            setCurrentPage(1);
            setSelectedClause(null);
            setEditingId(null);
          }}
        >
          {policies.length === 0 && <option value="">No policies uploaded</option>}
          {policies.map((p) => (
            <option key={p.document_id} value={p.document_id}>
              {p.document_id} — {p.payer_name}: {p.policy_name} ({p.processing_status})
            </option>
          ))}
        </select>

        <div className="flex items-center gap-2">
          <div className="dash-tabs">
            <button
              type="button"
              className={`dash-tab ${viewerMode === 'highlighted' ? 'active' : ''}`}
              onClick={() => setViewerMode('highlighted')}
            >
              Highlighted Evidence
            </button>
            <button
              type="button"
              className={`dash-tab ${viewerMode === 'pdf' ? 'active' : ''}`}
              onClick={() => setViewerMode('pdf')}
            >
              Original PDF
            </button>
          </div>
        </div>
      </div>

      {/* Split Pane */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* LEFT PANEL: PDF / Highlighted Page Viewer */}
        <div
          className="rounded-lg border flex flex-col overflow-hidden"
          style={{ borderColor: 'var(--border)', background: 'var(--bg-card)', minHeight: '540px' }}
        >
          <div
            className="flex items-center justify-between px-3.5 py-2.5 border-b text-xs"
            style={{ borderColor: 'var(--border)', background: 'var(--bg-elevated)' }}
          >
            <span className="font-semibold flex items-center gap-1.5" style={{ color: 'var(--text-primary)' }}>
              <FileText style={{ width: '14px', height: '14px', color: 'var(--accent-primary)' }} />
              {selectedDoc ? `${selectedDoc.original_filename}` : 'Document Viewer'}
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                className="btn btn-outline btn-sm"
                style={{ padding: '0.2rem 0.45rem' }}
                disabled={currentPage <= 1}
                onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
              >
                <ChevronLeft style={{ width: '13px', height: '13px' }} />
              </button>
              <span className="font-mono text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                Page {currentPage} / {pageCount}
              </span>
              <button
                type="button"
                className="btn btn-outline btn-sm"
                style={{ padding: '0.2rem 0.45rem' }}
                disabled={currentPage >= pageCount}
                onClick={() => setCurrentPage((p) => Math.min(pageCount, p + 1))}
              >
                <ChevronRight style={{ width: '13px', height: '13px' }} />
              </button>
            </div>
          </div>

          {viewerMode === 'pdf' ? (
            pdfBlobUrl ? (
              <iframe
                key={`${pdfBlobUrl}-${currentPage}`}
                src={`${pdfBlobUrl}#page=${currentPage}`}
                title="Policy PDF Viewer"
                style={{ width: '100%', height: '520px', border: 'none' }}
              />
            ) : (
              <div className="flex-1 flex items-center justify-center text-xs" style={{ color: 'var(--text-muted)' }}>
                <Loader2 className="animate-spin mr-2" style={{ width: '14px', height: '14px' }} />
                Loading authenticated PDF...
              </div>
            )
          ) : (
            <div className="p-4 space-y-3 overflow-y-auto max-h-[520px]">
              {loadingSegs ? (
                <div className="text-xs text-center py-8" style={{ color: 'var(--text-muted)' }}>
                  Loading page text...
                </div>
              ) : pageSegments.length === 0 ? (
                <div className="text-xs text-center py-8" style={{ color: 'var(--text-muted)' }}>
                  No extracted text on page {currentPage}.
                </div>
              ) : (
                pageSegments.map((seg) => (
                  <div
                    key={seg.segment_id}
                    className="p-3 rounded border text-xs leading-relaxed"
                    style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-elevated)' }}
                  >
                    {seg.section_heading && (
                      <div className="text-[10px] font-bold uppercase mb-1" style={{ color: 'var(--accent-primary)' }}>
                        {seg.section_heading}
                      </div>
                    )}
                    <div className="whitespace-pre-wrap" style={{ color: 'var(--text-primary)' }}>
                      {selectedClause && selectedClause.source_page === currentPage
                        ? highlightMatch(seg.text_content, selectedClause.source_text)
                        : seg.text_content}
                    </div>
                  </div>
                ))
              )}
            </div>
          )}
        </div>

        {/* RIGHT PANEL: Extracted Clauses + Review Controls */}
        <div
          className="rounded-lg border flex flex-col overflow-hidden"
          style={{ borderColor: 'var(--border)', background: 'var(--bg-card)', minHeight: '540px' }}
        >
          <div
            className="px-3.5 py-2.5 border-b flex items-center justify-between text-xs"
            style={{ borderColor: 'var(--border)', background: 'var(--bg-elevated)' }}
          >
            <span className="font-semibold" style={{ color: 'var(--text-primary)' }}>
              Extracted Clauses ({clauses.length})
            </span>
            <input
              type="text"
              className="form-input"
              style={{ width: '210px', padding: '0.25rem 0.6rem', fontSize: '0.75rem' }}
              placeholder="Optional review comment..."
              value={comment}
              onChange={(e) => setComment(e.target.value)}
            />
          </div>

          <div className="p-3 space-y-2.5 overflow-y-auto max-h-[520px]">
            {loadingClauses ? (
              <div className="text-center py-8 text-xs" style={{ color: 'var(--text-muted)' }}>
                Loading clauses...
              </div>
            ) : clauses.length === 0 ? (
              <div className="text-center py-10 text-xs" style={{ color: 'var(--text-muted)' }}>
                No extracted clauses for this policy yet. Run clause extraction in the Clauses tab first.
              </div>
            ) : (
              clauses.map((c) => {
                const isSelected = selectedClause?.clause_id === c.clause_id;
                const isEditing = editingId === c.clause_id;
                return (
                  <div
                    key={c.clause_id}
                    className="p-3 rounded-lg border space-y-2"
                    style={{
                      borderColor: isSelected ? 'var(--accent-primary)' : 'var(--border)',
                      background: isSelected ? 'var(--fill-violet)' : 'var(--bg-elevated)',
                    }}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => jumpToClause(c)}
                        className="text-left flex-1 cursor-pointer"
                        style={{ background: 'transparent', border: 'none', padding: 0 }}
                      >
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="font-mono text-[11px] font-bold" style={{ color: 'var(--accent-primary)' }}>
                            {c.clause_id}
                          </span>
                          <span className="badge badge-info text-[9px]">p.{c.source_page ?? '—'}</span>
                          <span className={REVIEW_BADGE[c.review_status] || 'badge badge-neutral'}>
                            {c.review_status}
                          </span>
                        </div>
                        <div className="text-xs font-bold mt-1" style={{ color: 'var(--text-primary)' }}>
                          {c.procedure_name || c.category.replace(/_/g, ' ')} &middot;{' '}
                          <span style={{ color: 'var(--text-secondary)', fontWeight: 500 }}>
                            {c.coverage_status.replace(/_/g, ' ')}
                          </span>
                        </div>
                      </button>
                    </div>

                    {isEditing ? (
                      <div className="space-y-2 pt-1 text-xs">
                        <div className="grid grid-cols-2 gap-2">
                          <input
                            className="form-input"
                            style={{ padding: '0.3rem 0.5rem', fontSize: '0.75rem' }}
                            placeholder="Procedure name"
                            value={editDraft.procedure_name}
                            onChange={(e) => setEditDraft({ ...editDraft, procedure_name: e.target.value })}
                          />
                          <select
                            className="form-input"
                            style={{ padding: '0.3rem 0.5rem', fontSize: '0.75rem' }}
                            value={editDraft.coverage_status}
                            onChange={(e) => setEditDraft({ ...editDraft, coverage_status: e.target.value })}
                          >
                            <option value="covered">covered</option>
                            <option value="conditional">conditional</option>
                            <option value="excluded">excluded</option>
                            <option value="requires_review">requires_review</option>
                            <option value="not_specified">not_specified</option>
                          </select>
                          <input
                            type="number"
                            className="form-input font-mono"
                            style={{ padding: '0.3rem 0.5rem', fontSize: '0.75rem' }}
                            placeholder="Reimb. limit"
                            value={editDraft.reimbursement_limit}
                            onChange={(e) => setEditDraft({ ...editDraft, reimbursement_limit: e.target.value })}
                          />
                          <select
                            className="form-input"
                            style={{ padding: '0.3rem 0.5rem', fontSize: '0.75rem' }}
                            value={editDraft.prior_authorization}
                            onChange={(e) => setEditDraft({ ...editDraft, prior_authorization: e.target.value })}
                          >
                            <option value="">Prior Auth: Unspecified</option>
                            <option value="true">Prior Auth: Required</option>
                            <option value="false">Prior Auth: Not Required</option>
                          </select>
                        </div>
                        <input
                          className="form-input"
                          style={{ padding: '0.3rem 0.5rem', fontSize: '0.75rem' }}
                          placeholder="Reason for edit..."
                          value={editDraft.review_comment}
                          onChange={(e) => setEditDraft({ ...editDraft, review_comment: e.target.value })}
                        />
                        <div className="flex justify-end gap-2">
                          <button type="button" className="btn btn-outline btn-sm" onClick={() => setEditingId(null)}>
                            Cancel
                          </button>
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            onClick={() => saveEdit(c.clause_id)}
                            disabled={updateMutation.isPending}
                          >
                            <Save style={{ width: '12px', height: '12px' }} /> Save
                          </button>
                        </div>
                      </div>
                    ) : (
                      <>
                        <div className="text-[11px] leading-snug" style={{ color: 'var(--text-secondary)' }}>
                          &ldquo;{c.source_text}&rdquo;
                        </div>
                        <div className="flex flex-wrap gap-2 text-[11px] font-mono" style={{ color: 'var(--text-primary)' }}>
                          {c.reimbursement_limit !== null && c.reimbursement_limit !== undefined && (
                            <span>Limit: {c.currency || ''} {c.reimbursement_limit.toLocaleString()}</span>
                          )}
                          {c.prior_authorization === true && <span>Prior Auth: Required</span>}
                          {c.submission_deadline_days !== null && c.submission_deadline_days !== undefined && (
                            <span>Deadline: {c.submission_deadline_days}d</span>
                          )}
                        </div>
                        <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              className="btn btn-success btn-sm"
                              style={{ padding: '0.25rem 0.6rem' }}
                              onClick={() => handleApprove(c.clause_id)}
                            >
                              <CheckCircle2 style={{ width: '12px', height: '12px' }} /> Approve
                            </button>
                            <button
                              type="button"
                              className="btn btn-danger btn-sm"
                              style={{ padding: '0.25rem 0.6rem' }}
                              onClick={() => handleReject(c.clause_id)}
                            >
                              <XCircle style={{ width: '12px', height: '12px' }} /> Reject
                            </button>
                            <button
                              type="button"
                              className="btn btn-outline btn-sm"
                              style={{ padding: '0.25rem 0.6rem' }}
                              onClick={() => startEdit(c)}
                            >
                              <Edit3 style={{ width: '12px', height: '12px' }} /> Edit
                            </button>
                          </div>
                          <button
                            type="button"
                            className="text-[11px] inline-flex items-center gap-1 cursor-pointer"
                            style={{ background: 'transparent', border: 'none', color: 'var(--text-muted)' }}
                            onClick={() =>
                              setShowRevisionsFor(showRevisionsFor === c.clause_id ? null : c.clause_id)
                            }
                          >
                            <History style={{ width: '12px', height: '12px' }} /> History
                          </button>
                        </div>

                        {c.reviewer_id && (
                          <div className="text-[10px]" style={{ color: 'var(--text-muted)' }}>
                            Last reviewed by <span className="font-mono">{c.reviewer_id}</span>
                            {c.review_comment ? ` — "${c.review_comment}"` : ''}
                          </div>
                        )}

                        {showRevisionsFor === c.clause_id && revResp && (
                          <div
                            className="mt-1 p-2 rounded border text-[10px] space-y-1"
                            style={{ borderColor: 'var(--border)', background: 'var(--bg-card)' }}
                          >
                            {revResp.revisions.length === 0 ? (
                              <div style={{ color: 'var(--text-muted)' }}>No review revisions yet.</div>
                            ) : (
                              revResp.revisions.map((r) => (
                                <div key={r.review_id} className="flex justify-between gap-2">
                                  <span>
                                    <strong className="uppercase">{r.action}</strong> by {r.reviewer_id}
                                    {r.comment ? ` — "${r.comment}"` : ''}
                                  </span>
                                  <span className="font-mono" style={{ color: 'var(--text-muted)' }}>
                                    {r.created_at ? new Date(r.created_at).toLocaleString() : ''}
                                  </span>
                                </div>
                              ))
                            )}
                          </div>
                        )}
                      </>
                    )}
                  </div>
                );
              })
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
