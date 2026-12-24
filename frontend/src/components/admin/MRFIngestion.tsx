import React, { useEffect, useState } from 'react';
import { Download, RefreshCw, UploadCloud } from 'lucide-react';
import { mrfService } from '../../services/api';
import { MRFFile, MRFQuality } from '../../types';

export const MRFIngestion: React.FC = () => {
  const [files, setFiles] = useState<MRFFile[]>([]);
  const [quality, setQuality] = useState<MRFQuality | null>(null);
  const [preview, setPreview] = useState<Record<string, unknown>[]>([]);
  const [hospitalName, setHospitalName] = useState('');
  const [sourceUrl, setSourceUrl] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');

  const refresh = async () => {
    const result = await mrfService.listFiles();
    setFiles(result);
  };

  useEffect(() => { void refresh(); }, []);

  const openFile = async (file: MRFFile) => {
    setQuality(await mrfService.getQuality(file.id));
    setPreview(await mrfService.getPreview(file.id));
  };

  const upload = async (fileList: FileList | null) => {
    if (!fileList?.length) return;
    setBusy(true);
    setMessage('');
    try {
      for (let i = 0; i < fileList.length; i++) {
        await mrfService.upload(fileList[i], hospitalName || undefined);
      }
      setMessage(`${fileList.length} MRF file(s) imported.`);
      await refresh();
    } catch (error: any) {
      setMessage(error?.response?.data?.detail || 'MRF import failed.');
    } finally {
      setBusy(false);
    }
  };

  const ingestUrl = async () => {
    if (!sourceUrl.trim()) return;
    setBusy(true);
    setMessage('');
    try {
      await mrfService.ingestUrl(sourceUrl.trim(), hospitalName || undefined);
      setMessage('MRF URL imported and processed.');
      setSourceUrl('');
      await refresh();
    } catch (error: any) {
      setMessage(error?.response?.data?.detail || 'MRF URL import failed.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '1.25rem' }}>
      <div>
        <h3 style={{ fontSize: '1rem', fontWeight: 800, color: 'var(--text-primary)' }}>Hospital MRF Ingestion</h3>
        <p style={{ marginTop: '0.25rem', fontSize: '0.75rem', color: 'var(--text-secondary)' }}>
          CMS JSON, CSV Tall/Wide, ZIP, and GZIP support with provenance and quality reporting.
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <label style={{ minHeight: 150, border: '1px dashed var(--border)', borderRadius: 10, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', cursor: 'pointer', background: 'var(--bg-primary)' }}>
          <UploadCloud size={28} color="var(--accent-primary)" />
          <strong style={{ marginTop: 8, color: 'var(--text-primary)' }}>Drop or select MRF files</strong>
          <span style={{ marginTop: 4, fontSize: '0.72rem', color: 'var(--text-muted)' }}>JSON, CSV, ZIP, GZIP · 250 MB each</span>
          <input type="file" accept=".json,.csv,.zip,.gz" multiple style={{ display: 'none' }} onChange={e => void upload(e.target.files)} />
        </label>

        <div style={{ border: '1px solid var(--border)', borderRadius: 10, padding: '1rem', background: 'var(--bg-primary)' }}>
          <input
            value={hospitalName}
            onChange={e => setHospitalName(e.target.value)}
            placeholder="Hospital name (optional)"
            style={{ width: '100%', marginBottom: '0.65rem', padding: '0.65rem', borderRadius: 7, border: '1px solid var(--border)', background: 'var(--bg-secondary)', color: 'var(--text-primary)' }}
          />
          <div style={{ display: 'flex', gap: '0.65rem' }}>
            <input
              value={sourceUrl}
              onChange={e => setSourceUrl(e.target.value)}
              placeholder="https://hospital.example/mrf.json.gz"
              style={{ flex: 1, minWidth: 0, padding: '0.65rem', borderRadius: 7, border: '1px solid var(--border)', background: 'var(--bg-secondary)', color: 'var(--text-primary)' }}
            />
            <button className="px-3 py-2 text-xs font-bold rounded border cursor-pointer" disabled={busy} onClick={() => void ingestUrl()} style={{ borderColor: 'var(--accent-primary)', color: 'var(--accent-primary)' }}>
              Import URL
            </button>
          </div>
        </div>
      </div>

      {message && <div style={{ fontSize: '0.75rem', color: 'var(--text-secondary)' }}>{message}</div>}

      {quality && (
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
          {[
            ['Overall', quality.overall_quality],
            ['Valid', quality.valid_records],
            ['Warnings', quality.warning_records],
            ['Rejected', quality.rejected_records],
            ['Records', quality.total_records],
          ].map(([label, value]) => (
            <div key={String(label)} style={{ padding: '0.8rem', borderRadius: 8, border: '1px solid var(--border)', background: 'var(--bg-primary)' }}>
              <div style={{ fontSize: '0.62rem', textTransform: 'uppercase', color: 'var(--text-muted)' }}>{label}</div>
              <div style={{ marginTop: 3, fontSize: '1.25rem', fontWeight: 800, color: 'var(--text-primary)' }}>{value}{label === 'Overall' ? '%' : ''}</div>
            </div>
          ))}
        </div>
      )}

      <div className="overflow-x-auto" style={{ border: '1px solid var(--border)', borderRadius: 10 }}>
        <table className="pro-table w-full">
          <thead><tr><th>File</th><th>Hospital</th><th>Format</th><th>Records</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>
            {files.length === 0 ? (
              <tr><td colSpan={6} style={{ textAlign: 'center', padding: '1.5rem', color: 'var(--text-muted)' }}>No MRF imports yet.</td></tr>
            ) : files.map(file => (
              <tr key={file.id}>
                <td><button onClick={() => void openFile(file)} style={{ border: 0, background: 'none', color: 'var(--accent-primary)', cursor: 'pointer', fontWeight: 700 }}>{file.file_name}</button></td>
                <td>{file.hospital_name || 'Unspecified'}</td>
                <td>{file.file_type}</td>
                <td>{file.record_count}</td>
                <td>{file.processing_status}</td>
                <td>
                  <button title="Reprocess" disabled={busy} onClick={async () => { await mrfService.reprocess(file.id); await refresh(); }} style={{ border: '1px solid var(--border)', borderRadius: 6, background: 'transparent', color: 'var(--text-secondary)', padding: '0.35rem', cursor: 'pointer' }}>
                    <RefreshCw size={14} />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {preview.length > 0 && (
        <div className="overflow-x-auto">
          <div style={{ marginBottom: 8, display: 'flex', alignItems: 'center', gap: 6, color: 'var(--text-secondary)', fontSize: '0.75rem' }}>
            <Download size={14} /> Normalized preview (first 100 records)
          </div>
          <table className="pro-table w-full">
            <thead><tr><th>Code</th><th>Type</th><th>Payer</th><th>Plan</th><th>Representation</th><th>Amount</th><th>Status</th></tr></thead>
            <tbody>
              {preview.slice(0, 20).map((record: any) => (
                <tr key={record.id}>
                  <td>{record.billing_code || '—'}</td><td>{record.billing_code_type || '—'}</td><td>{record.payer_name || '—'}</td><td>{record.plan_name || '—'}</td>
                  <td>{record.price_representation}</td><td>{record.price_amount ?? record.price_percentage ?? record.price_algorithm ?? '—'}</td><td>{record.validation_status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};
