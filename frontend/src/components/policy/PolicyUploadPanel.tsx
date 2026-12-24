import React, { useRef, useState } from 'react';
import { UploadCloud, FileText, X, AlertCircle, CheckCircle2, Loader2 } from 'lucide-react';
import { toast } from 'react-toastify';
import { useUploadPolicy, useUploadPolicyBatch } from '../../hooks/usePolicies';
import { BatchUploadItemResult } from '../../types';

const MAX_FILE_SIZE_MB = 25;
const MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024;

interface PolicyUploadPanelProps {
  onUploadComplete?: () => void;
}

export const PolicyUploadPanel: React.FC<PolicyUploadPanelProps> = ({ onUploadComplete }) => {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const uploadSingle = useUploadPolicy();
  const uploadBatch = useUploadPolicyBatch();

  const [files, setFiles] = useState<File[]>([]);
  const [isDragging, setIsDragging] = useState(false);
  const [payerName, setPayerName] = useState('');
  const [policyName, setPolicyName] = useState('');
  const [policyVersion, setPolicyVersion] = useState('1.0');
  const [policyNumber, setPolicyNumber] = useState('');
  const [effectiveDate, setEffectiveDate] = useState('');
  const [expirationDate, setExpirationDate] = useState('');
  const [autoExtract, setAutoExtract] = useState(true);
  const [useOcr, setUseOcr] = useState(false);
  const [progress, setProgress] = useState<number>(0);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [batchResults, setBatchResults] = useState<BatchUploadItemResult[] | null>(null);

  const isUploading = uploadSingle.isPending || uploadBatch.isPending;

  const validateAndAddFiles = (incoming: FileList | File[]) => {
    setValidationError(null);
    setBatchResults(null);
    const list = Array.from(incoming);
    const accepted: File[] = [];
    const errors: string[] = [];

    for (const file of list) {
      if (!file.name.toLowerCase().endsWith('.pdf')) {
        errors.push(`"${file.name}" rejected: only .pdf files are supported.`);
        continue;
      }
      if (file.size === 0) {
        errors.push(`"${file.name}" rejected: file is empty.`);
        continue;
      }
      if (file.size > MAX_FILE_SIZE_BYTES) {
        errors.push(`"${file.name}" rejected: exceeds ${MAX_FILE_SIZE_MB} MB limit.`);
        continue;
      }
      accepted.push(file);
    }

    if (errors.length > 0) {
      setValidationError(errors.join(' '));
    }

    if (accepted.length > 0) {
      setFiles((prev) => {
        const existingKeys = new Set(prev.map((f) => `${f.name}:${f.size}:${f.lastModified}`));
        const deduped = accepted.filter(
          (f) => !existingKeys.has(`${f.name}:${f.size}:${f.lastModified}`)
        );
        const next = [...prev, ...deduped];
        if (next.length === 1 && !policyName.trim()) {
          const stem = next[0].name.replace(/\.pdf$/i, '').replace(/[_-]+/g, ' ').trim();
          setPolicyName(stem);
        }
        return next;
      });
    }
  };

  const removeFile = (index: number) => {
    setFiles((prev) => prev.filter((_, idx) => idx !== index));
  };

  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);
    if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
      validateAndAddFiles(e.dataTransfer.files);
    }
  };

  const resetForm = () => {
    setFiles([]);
    setPolicyName('');
    setPolicyNumber('');
    setPolicyVersion('1.0');
    setEffectiveDate('');
    setExpirationDate('');
    setProgress(0);
    setValidationError(null);
    if (fileInputRef.current) fileInputRef.current.value = '';
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setValidationError(null);
    setBatchResults(null);

    if (files.length === 0) {
      setValidationError('Please select at least one PDF policy document.');
      return;
    }
    if (!payerName.trim()) {
      setValidationError('Payer name is required.');
      return;
    }
    if (files.length === 1 && !policyName.trim()) {
      setValidationError('Policy name is required.');
      return;
    }
    if (effectiveDate && expirationDate && expirationDate < effectiveDate) {
      setValidationError('Expiration date cannot be earlier than effective date.');
      return;
    }

    setProgress(0);

    try {
      if (files.length === 1) {
        const res = await uploadSingle.mutateAsync({
          payload: {
            file: files[0],
            payer_name: payerName.trim(),
            policy_name: policyName.trim(),
            policy_version: policyVersion.trim() || '1.0',
            policy_number: policyNumber.trim() || undefined,
            effective_date: effectiveDate || undefined,
            expiration_date: expirationDate || undefined,
            auto_extract: autoExtract,
            use_ocr: useOcr,
          },
          onProgress: (pct) => setProgress(pct),
        });
        toast.success(res.message);
        resetForm();
        onUploadComplete?.();
      } else {
        const res = await uploadBatch.mutateAsync({
          payload: {
            files,
            payer_name: payerName.trim(),
            policy_name_prefix: policyName.trim() || undefined,
            policy_version: policyVersion.trim() || '1.0',
            effective_date: effectiveDate || undefined,
            expiration_date: expirationDate || undefined,
            auto_extract: autoExtract,
            use_ocr: useOcr,
          },
          onProgress: (pct) => setProgress(pct),
        });
        setBatchResults(res.results);
        if (res.succeeded > 0) {
          toast.success(
            `Uploaded ${res.succeeded}/${res.total} policy PDF(s).` +
              (res.duplicates ? ` (${res.duplicates} duplicate)` : '') +
              (res.failed ? ` (${res.failed} failed)` : '')
          );
          setFiles([]);
          if (fileInputRef.current) fileInputRef.current.value = '';
          onUploadComplete?.();
        } else {
          toast.warning(`No new policies uploaded (${res.duplicates} duplicate, ${res.failed} failed).`);
        }
      }
    } catch (err: any) {
      const detail =
        err?.response?.data?.detail || err?.message || 'Failed to upload policy document.';
      setValidationError(detail);
      toast.error(detail);
    }
  };

  const formatBytes = (bytes: number) => {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-5">
      {/* Drop Zone */}
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setIsDragging(true);
        }}
        onDragLeave={() => setIsDragging(false)}
        onDrop={handleDrop}
        className="drop-zone"
        style={{
          padding: '2rem 1.25rem',
          borderColor: isDragging ? 'var(--accent-primary)' : 'var(--border)',
          background: isDragging ? 'var(--fill-violet)' : 'var(--bg-elevated)',
        }}
      >
        <input
          ref={fileInputRef}
          type="file"
          accept=".pdf,application/pdf"
          multiple
          disabled={isUploading}
          onChange={(e) => {
            if (e.target.files) validateAndAddFiles(e.target.files);
          }}
          aria-label="Upload policy PDF documents"
        />
        <UploadCloud
          style={{
            width: '34px',
            height: '34px',
            color: isDragging ? 'var(--accent-primary)' : 'var(--text-muted)',
          }}
        />
        <div className="text-sm font-semibold" style={{ color: 'var(--text-primary)' }}>
          Drag and drop policy PDFs here, or click to browse
        </div>
        <div className="text-xs" style={{ color: 'var(--text-muted)' }}>
          Supports multiple PDF uploads &middot; Max {MAX_FILE_SIZE_MB} MB per file &middot; SHA-256 duplicate detection
        </div>
      </div>

      {/* Selected Files */}
      {files.length > 0 && (
        <div className="space-y-2">
          <div className="text-xs font-bold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
            Selected Documents ({files.length})
          </div>
          <div className="space-y-1.5">
            {files.map((file, idx) => (
              <div
                key={`${file.name}-${file.size}-${idx}`}
                className="flex items-center justify-between gap-3 px-3 py-2 rounded-lg border"
                style={{ background: 'var(--bg-card)', borderColor: 'var(--border)' }}
              >
                <div className="flex items-center gap-2.5 min-w-0">
                  <FileText style={{ width: '16px', height: '16px', color: 'var(--accent-primary)', flexShrink: 0 }} />
                  <span className="text-xs font-medium truncate" style={{ color: 'var(--text-primary)' }}>
                    {file.name}
                  </span>
                  <span className="text-[11px] font-mono shrink-0" style={{ color: 'var(--text-muted)' }}>
                    {formatBytes(file.size)}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => removeFile(idx)}
                  disabled={isUploading}
                  className="p-1 rounded hover:opacity-80 cursor-pointer"
                  style={{ background: 'transparent', border: 'none', color: 'var(--text-muted)' }}
                  aria-label={`Remove ${file.name}`}
                >
                  <X style={{ width: '14px', height: '14px' }} />
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Metadata Form */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        <div className="form-group">
          <label className="form-label">
            Payer Name <span className="label-required">*</span>
          </label>
          <input
            type="text"
            className="form-input"
            placeholder="e.g. Shield Health Insurance"
            value={payerName}
            onChange={(e) => setPayerName(e.target.value)}
            disabled={isUploading}
            required
          />
        </div>

        <div className="form-group">
          <label className="form-label">
            {files.length > 1 ? 'Policy Name Prefix (Optional)' : 'Policy Name'}
            {files.length <= 1 && <span className="label-required">*</span>}
          </label>
          <input
            type="text"
            className="form-input"
            placeholder={
              files.length > 1 ? 'Defaults to filename' : 'e.g. Comprehensive Hospitalization'
            }
            value={policyName}
            onChange={(e) => setPolicyName(e.target.value)}
            disabled={isUploading}
            required={files.length <= 1}
          />
        </div>

        <div className="form-group">
          <label className="form-label">Policy Version</label>
          <input
            type="text"
            className="form-input"
            placeholder="1.0"
            value={policyVersion}
            onChange={(e) => setPolicyVersion(e.target.value)}
            disabled={isUploading}
          />
        </div>

        {files.length <= 1 && (
          <div className="form-group">
            <label className="form-label">Policy Number</label>
            <input
              type="text"
              className="form-input"
              placeholder="e.g. HOSP-2026-001"
              value={policyNumber}
              onChange={(e) => setPolicyNumber(e.target.value)}
              disabled={isUploading}
            />
          </div>
        )}

        <div className="form-group">
          <label className="form-label">Effective Date</label>
          <input
            type="date"
            className="form-input"
            value={effectiveDate}
            onChange={(e) => setEffectiveDate(e.target.value)}
            disabled={isUploading}
          />
        </div>

        <div className="form-group">
          <label className="form-label">Expiration Date</label>
          <input
            type="date"
            className="form-input"
            value={expirationDate}
            onChange={(e) => setExpirationDate(e.target.value)}
            disabled={isUploading}
          />
        </div>
      </div>

      {/* Extraction options */}
      <div className="flex flex-wrap items-center gap-6 pt-1">
        <label className="flex items-center gap-2 text-xs font-medium cursor-pointer" style={{ color: 'var(--text-secondary)' }}>
          <input
            type="checkbox"
            checked={autoExtract}
            onChange={(e) => setAutoExtract(e.target.checked)}
            disabled={isUploading}
          />
          Extract text page-by-page immediately after upload
        </label>
        <label className="flex items-center gap-2 text-xs font-medium cursor-pointer" style={{ color: 'var(--text-secondary)' }}>
          <input
            type="checkbox"
            checked={useOcr}
            onChange={(e) => setUseOcr(e.target.checked)}
            disabled={isUploading}
          />
          Enable Tesseract OCR fallback for scanned pages
        </label>
      </div>

      {/* Validation / Error Banner */}
      {validationError && (
        <div
          className="flex items-start gap-2.5 p-3 rounded-lg border text-xs"
          style={{
            borderColor: 'rgba(239, 68, 68, 0.35)',
            background: 'var(--fill-danger)',
            color: 'var(--danger)',
          }}
        >
          <AlertCircle style={{ width: '16px', height: '16px', flexShrink: 0, marginTop: '1px' }} />
          <span>{validationError}</span>
        </div>
      )}

      {/* Upload Progress */}
      {isUploading && (
        <div className="space-y-1.5">
          <div className="flex justify-between text-xs font-semibold" style={{ color: 'var(--text-secondary)' }}>
            <span className="flex items-center gap-1.5">
              <Loader2 className="animate-spin" style={{ width: '13px', height: '13px' }} />
              {progress < 100 ? 'Uploading policy document(s)...' : 'Extracting PDF text...'}
            </span>
            <span className="font-mono">{progress}%</span>
          </div>
          <div className="w-full h-2 rounded-full overflow-hidden" style={{ background: 'var(--bg-hover)' }}>
            <div
              className="h-full transition-all"
              style={{
                width: `${Math.max(5, progress)}%`,
                background: 'var(--accent-primary)',
              }}
            />
          </div>
        </div>
      )}

      {/* Batch Upload Results */}
      {batchResults && (
        <div className="space-y-2 pt-2">
          <div className="text-xs font-bold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
            Batch Processing Results
          </div>
          <div className="space-y-1.5">
            {batchResults.map((res, idx) => (
              <div
                key={`${res.filename}-${idx}`}
                className="flex items-center justify-between gap-3 px-3 py-2 rounded-lg border text-xs"
                style={{
                  borderColor: res.success ? 'rgba(16, 185, 129, 0.35)' : 'rgba(239, 68, 68, 0.35)',
                  background: res.success ? 'var(--fill-emerald)' : 'var(--fill-danger)',
                }}
              >
                <div className="flex items-center gap-2 min-w-0">
                  {res.success ? (
                    <CheckCircle2 style={{ width: '15px', height: '15px', color: 'var(--accent-emerald)', flexShrink: 0 }} />
                  ) : (
                    <AlertCircle style={{ width: '15px', height: '15px', color: 'var(--danger)', flexShrink: 0 }} />
                  )}
                  <span className="font-semibold truncate" style={{ color: 'var(--text-primary)' }}>
                    {res.filename}
                  </span>
                </div>
                <span className="text-[11px] shrink-0" style={{ color: res.success ? 'var(--accent-emerald)' : 'var(--danger)' }}>
                  {res.success
                    ? `${res.document_id} · ${res.processing_status} (${res.page_count ?? 0}p)`
                    : res.error || 'Failed'}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Actions */}
      <div className="flex items-center justify-end gap-3 pt-2">
        <button
          type="button"
          className="btn btn-outline btn-sm"
          onClick={resetForm}
          disabled={isUploading}
        >
          Clear
        </button>
        <button
          type="submit"
          className="btn btn-primary btn-sm"
          disabled={isUploading || files.length === 0}
        >
          {isUploading ? (
            <>
              <Loader2 className="animate-spin" style={{ width: '14px', height: '14px' }} />
              Processing...
            </>
          ) : (
            <>
              <UploadCloud style={{ width: '14px', height: '14px' }} />
              Upload {files.length > 1 ? `${files.length} Policies` : 'Policy'}
            </>
          )}
        </button>
      </div>
    </form>
  );
};
