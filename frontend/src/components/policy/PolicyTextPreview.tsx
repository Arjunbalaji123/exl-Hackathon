import React, { useState } from 'react';
import { ArrowLeft, Search, Loader2, AlertTriangle, Clock, Layers, MapPin } from 'lucide-react';
import { PolicyDocument } from '../../types';
import { usePolicyDetail, usePolicySegments } from '../../hooks/usePolicies';

interface PolicyTextPreviewProps {
  policy: PolicyDocument;
  onBack: () => void;
}

export const PolicyTextPreview: React.FC<PolicyTextPreviewProps> = ({ policy, onBack }) => {
  const [selectedPage, setSelectedPage] = useState<string>('');
  const [search, setSearch] = useState('');
  const [showRaw, setShowRaw] = useState(false);
  const [showBbox, setShowBbox] = useState(false);

  const { data: detail } = usePolicyDetail(policy.document_id);
  const pageNum = selectedPage ? Number(selectedPage) : undefined;
  const { data: segResp, isLoading } = usePolicySegments(policy.document_id, {
    page_number: pageNum,
    search: search.trim() || undefined,
    limit: 300,
  });

  const doc = detail?.document ?? policy;
  const latestJob = detail?.latest_job;
  const segments = segResp?.segments ?? [];
  const pageOptions = Array.from({ length: Math.max(0, doc.page_count) }, (_, i) => i + 1);

  return (
    <div className="space-y-4">
      {/* Top Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 pb-4" style={{ borderBottom: '1px solid var(--border)' }}>
        <div className="flex items-center gap-3 min-w-0">
          <button type="button" className="btn btn-outline btn-sm" onClick={onBack}>
            <ArrowLeft style={{ width: '14px', height: '14px' }} />
            Back
          </button>
          <div className="min-w-0">
            <div className="text-sm font-bold truncate" style={{ color: 'var(--text-primary)' }}>
              {doc.policy_name}
            </div>
            <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
              <span className="font-mono">{doc.document_id}</span> &middot; {doc.payer_name} &middot; v{doc.current_version}
            </div>
          </div>
        </div>

        {/* Job metrics */}
        {latestJob && (
          <div className="flex flex-wrap items-center gap-3 text-[11px] font-mono" style={{ color: 'var(--text-secondary)' }}>
            <span className="inline-flex items-center gap-1">
              <Layers style={{ width: '12px', height: '12px', color: 'var(--accent-primary)' }} />
              {latestJob.pages_processed}/{latestJob.pages_total} pages
            </span>
            {latestJob.latency_ms !== null && (
              <span className="inline-flex items-center gap-1">
                <Clock style={{ width: '12px', height: '12px', color: 'var(--accent-secondary)' }} />
                {latestJob.latency_ms.toFixed(1)} ms
              </span>
            )}
            <span className="badge badge-neutral">
              {latestJob.extraction_method || doc.extraction_method || 'none'}
            </span>
            {latestJob.headers_removed_count > 0 && (
              <span className="badge badge-info">
                {latestJob.headers_removed_count} header/footer lines stripped
              </span>
            )}
          </div>
        )}
      </div>

      {/* Warning if scanned or failed */}
      {doc.error_message && (
        <div
          className="flex items-start gap-2.5 p-3 rounded-lg border text-xs"
          style={{
            borderColor: doc.processing_status === 'failed' ? 'rgba(239, 68, 68, 0.35)' : 'rgba(245, 158, 11, 0.35)',
            background: doc.processing_status === 'failed' ? 'var(--fill-danger)' : 'var(--fill-amber)',
            color: doc.processing_status === 'failed' ? 'var(--danger)' : 'var(--warning)',
          }}
        >
          <AlertTriangle style={{ width: '15px', height: '15px', flexShrink: 0, marginTop: '1px' }} />
          <span>{doc.error_message}</span>
        </div>
      )}

      {/* Filter Toolbar */}
      <div className="flex flex-col md:flex-row gap-3 items-stretch md:items-center">
        <div className="relative flex-1">
          <Search
            style={{
              width: '14px',
              height: '14px',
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
            style={{ paddingLeft: '2.3rem' }}
            placeholder="Search extracted text or section headings..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>

        <select
          className="form-input"
          style={{ width: 'auto', minWidth: '140px' }}
          value={selectedPage}
          onChange={(e) => setSelectedPage(e.target.value)}
        >
          <option value="">All Pages ({doc.page_count})</option>
          {pageOptions.map((p) => (
            <option key={p} value={String(p)}>
              Page {p}
            </option>
          ))}
        </select>

        <label className="flex items-center gap-1.5 text-xs whitespace-nowrap cursor-pointer" style={{ color: 'var(--text-secondary)' }}>
          <input type="checkbox" checked={showRaw} onChange={(e) => setShowRaw(e.target.checked)} />
          Raw text
        </label>
        <label className="flex items-center gap-1.5 text-xs whitespace-nowrap cursor-pointer" style={{ color: 'var(--text-secondary)' }}>
          <input type="checkbox" checked={showBbox} onChange={(e) => setShowBbox(e.target.checked)} />
          Bounding boxes
        </label>
      </div>

      {/* Segment Count */}
      <div className="text-[11px] font-mono" style={{ color: 'var(--text-muted)' }}>
        Showing {segments.length} of {segResp?.total ?? 0} extracted text segment(s)
      </div>

      {/* Segments */}
      {isLoading ? (
        <div className="py-12 text-center text-xs" style={{ color: 'var(--text-muted)' }}>
          <Loader2 className="animate-spin inline mr-2" style={{ width: '14px', height: '14px' }} />
          Loading extracted segments...
        </div>
      ) : segments.length === 0 ? (
        <div
          className="py-12 text-center rounded-lg border border-dashed text-xs"
          style={{ borderColor: 'var(--border)', color: 'var(--text-muted)' }}
        >
          No extracted text segments match your filter.
        </div>
      ) : (
        <div className="space-y-2.5 max-h-[560px] overflow-y-auto pr-1">
          {segments.map((seg) => (
            <div
              key={seg.segment_id}
              className="p-3.5 rounded-lg border space-y-2"
              style={{ background: 'var(--bg-card)', borderColor: 'var(--border)' }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="badge badge-info font-mono">Page {seg.page_number}</span>
                  <span className="text-[10px] font-mono" style={{ color: 'var(--text-muted)' }}>
                    #{seg.segment_index}
                  </span>
                  {seg.section_heading && (
                    <span
                      className="text-[11px] font-semibold px-2 py-0.5 rounded"
                      style={{ background: 'var(--fill-violet)', color: 'var(--accent-primary)' }}
                    >
                      {seg.section_heading}
                    </span>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  {seg.is_scanned_page && (
                    <span className="badge badge-warning">Scanned</span>
                  )}
                  <span className="badge badge-neutral font-mono">{seg.extraction_method}</span>
                </div>
              </div>

              {seg.extraction_method === 'empty' ? (
                <div className="text-xs italic" style={{ color: 'var(--text-muted)' }}>
                  (Empty page — no extractable text detected)
                </div>
              ) : (
                <pre
                  className="text-xs whitespace-pre-wrap break-words font-sans leading-relaxed"
                  style={{ color: 'var(--text-primary)', margin: 0 }}
                >
                  {showRaw ? seg.raw_text : seg.text_content}
                </pre>
              )}

              {showBbox && seg.bbox && (
                <div className="flex items-center gap-1.5 text-[10px] font-mono pt-1" style={{ color: 'var(--text-muted)', borderTop: '1px solid var(--border-subtle)' }}>
                  <MapPin style={{ width: '11px', height: '11px' }} />
                  bbox: [{seg.bbox.map((v) => v.toFixed(1)).join(', ')}]
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
