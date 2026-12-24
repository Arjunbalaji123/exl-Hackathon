import React, { useEffect, useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { Download } from 'lucide-react';
import { BoxPlot, Histogram, HospitalChart, PayerChart, signed, usd } from '../components/benchmark/charts';
import { benchmarkService as svc, Confidence, Filters, Options, PayerClass } from '../services/benchmark';
import './benchmark.css';

type Tab = 'drg' | 'anomalies' | 'severity' | 'test' | 'quality';
const TABS: { id: Tab; label: string }[] = [
  { id: 'drg', label: 'Compare a DRG' },
  { id: 'anomalies', label: 'Unusual prices' },
  { id: 'severity', label: 'Severity check' },
  { id: 'test', label: 'Detection test' },
  { id: 'quality', label: 'Data quality' },
];
const CONFIDENCE: Record<Confidence, string> = { high: 'High', medium: 'Medium', low: 'Low' };

/** CMS titles are all capitals; show them in sentence case but keep the medical abbreviations. */
const title = (t: string) => {
  const s = t.toLowerCase().replace(/\b(mcc|cc|mv|ecmo|or|ami|hiv|cns|d&c)\b/g, m => (m === 'or' ? m : m.toUpperCase())).replace(/\bo\.r\./g, 'O.R.');
  return s.charAt(0).toUpperCase() + s.slice(1);
};

/** Rounded, because these are estimates: $27.9M, $212K. */
const rough = (v: number) => v.toLocaleString('en-US', { style: 'currency', currency: 'USD', notation: 'compact', maximumFractionDigits: 1 });

const gap = (v: number) => `${Math.abs(v).toFixed(1)}% ${v < 0 ? 'below' : 'above'}`;

const DrgPicker: React.FC<{ options: Options; cls: PayerClass; value: string; onPick: (d: string) => void }> = ({ options, cls, value, onPick }) => {
  const label = (d: Options['drgs'][number]) => `${d.code} – ${title(d.title)}`;
  const current = options.drgs.find(d => d.code === value);
  const [text, setText] = useState(current ? label(current) : value);
  useEffect(() => { if (current) setText(label(current)); }, [value]);
  const change = (v: string) => {
    setText(v);
    const hit = options.drgs.find(d => label(d) === v || d.code === v.trim());
    if (hit) onPick(hit.code);
  };
  return (
    <label>DRG (type a code or condition)
      <input list="bm-drgs" value={text} onChange={e => change(e.target.value)} onFocus={e => e.target.select()}
        onBlur={() => current && setText(label(current))} />
      <datalist id="bm-drgs">
        {options.drgs.map(d => <option key={d.code} value={label(d)}>{d.hospitals[cls]} hospitals</option>)}
      </datalist>
    </label>
  );
};

const Select: React.FC<{ label: string; value: string; any?: string; items: { id: string; label: string }[]; onChange: (v: string) => void }> =
  ({ label, value, any, items, onChange }) => (
    <label>{label}
      <select value={value} onChange={e => onChange(e.target.value)}>
        {any && <option value="">{any}</option>}
        {items.map(i => <option key={i.id} value={i.id}>{i.label}</option>)}
      </select>
    </label>
  );

const Failure: React.FC<{ error: unknown }> = ({ error }) => {
  const detail = (error as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
  return <div className="bm-panel" role="alert">Could not load the benchmark. {detail ?? 'Check that the API server is running on port 8000.'}</div>;
};

const DrgView: React.FC<{ drg: string; filters: Filters; options: Options }> = ({ drg, filters, options }) => {
  const { data, error, isPlaceholderData } = useQuery({
    queryKey: ['bm-drg', drg, filters], queryFn: () => svc.drg(drg, filters), placeholderData: keepPreviousData,
  });
  if (error) return <Failure error={error} />;
  if (!data) return <div className="bm-panel">Loading prices…</div>;
  const s = data.stats;
  if (!s) return <div className="bm-panel">No hospital published a usable price for DRG {data.drg} with these filters. Try removing a filter.</div>;
  const flagged = data.hospitals.filter(h => h.confidence);
  const top = data.hospitals[0];
  const view = JSON.stringify([data.drg, filters]); // new view, new charts: clears any open tooltip
  const enough = s.count > data.min_peers;
  return (
    <div className={isPlaceholderData ? 'bm-loading' : ''} style={{ display: 'contents' }}>
      {isPlaceholderData && <p className="bm-updating" role="status">Updating prices…</p>}
      <section className={`bm-panel bm-callout ${flagged.length ? '' : 'bm-ok'}`}>
        <h2>DRG {data.drg}: {title(data.title)}</h2>
        <p>
          The typical price is <strong>{usd(s.median)}</strong> across {s.count} hospital{s.count === 1 ? '' : 's'}.
          {top.deviation != null && <> The highest, {top.label} at <strong>{usd(top.price)}</strong>, is <strong>{gap(top.deviation)}</strong>
            {' '}the {usd(top.peer_median!)} median of the other {top.peer_count}.</>}
          {' '}{!enough ? `Fewer than ${data.min_peers + 1} hospitals, so nothing is flagged.`
            : flagged.length ? `${flagged.length} price${flagged.length === 1 ? ' is' : 's are'} flagged for review.`
              : 'No single price is flagged.'}
          {enough && top.scope === 'hospital_wide' && ` ${top.label} is higher than others on most DRGs, so this is part of a hospital-wide pattern.`}
        </p>
      </section>

      <dl className="bm-panel bm-stats">
        {([['Median', s.median], ['Mean', s.mean], ['P25', s.p25], ['P75', s.p75], ['P90', s.p90], ['Lowest', s.min], ['Highest', s.max]] as const)
          .map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{usd(v)}</dd></div>)}
      </dl>

      <div className="bm-two">
        <section className="bm-panel"><h2>Price by hospital</h2><HospitalChart key={view} rows={data.hospitals} stats={s} /></section>
        <section className="bm-panel"><h2>Price by payer</h2><PayerChart key={view} rows={data.payers} selected={filters.payer} /></section>
        <section className="bm-panel"><h2>How prices are spread</h2><Histogram key={view} bins={data.histogram} />
          <p className="bm-note">Each price is one payer at one hospital ({data.prices.length} in total).</p></section>
        <section className="bm-panel"><h2>Box plot of hospital prices</h2><BoxPlot key={view} stats={s} rows={data.hospitals} /></section>
      </div>

      <section className="bm-panel">
        <h2>Hospital comparison</h2>
        <div className="bm-scroll"><table>
          <thead><tr><th>Hospital</th><th>Peer group</th><th className="num">Price</th><th className="num">Others' median</th>
            <th className="num">Deviation</th><th className="num">Medicare est.</th><th>Result</th></tr></thead>
          <tbody>{data.hospitals.map(h => (
            <tr key={h.label}>
              <td><strong>{h.label}</strong></td>
              <td>{h.state}, {options.sizes.find(x => x.id === h.size)?.label.toLowerCase()}, {options.teaching.find(x => x.id === h.teaching)?.label.toLowerCase()}</td>
              <td className="num">{usd(h.price)}</td>
              <td className="num">{h.peer_median == null ? '–' : usd(h.peer_median)}</td>
              <td className="num">{h.deviation == null ? '–' : signed(h.deviation)}</td>
              <td className="num">{usd(h.medicare)}</td>
              <td className="bm-why">
                {h.confidence ? <><span className={`bm-badge ${h.confidence}`}>{CONFIDENCE[h.confidence]} confidence</span> {h.explanation}<small>{h.check_first}</small></>
                  : h.scope === 'hospital_wide' ? 'In line with this hospital’s usual gap on other DRGs'
                    : h.peer_count < data.min_peers ? 'Too few hospitals to test' : 'Within the usual range'}
              </td>
            </tr>))}</tbody>
        </table></div>
      </section>
    </div>
  );
};

const AnomalyView: React.FC<{ filters: Filters; onOpen: (d: string) => void }> = ({ filters, onOpen }) => {
  const [confidence, setConfidence] = useState('');
  const [direction, setDirection] = useState('');
  const [sort, setSort] = useState('impact');
  const { data, error, isPlaceholderData } = useQuery({
    queryKey: ['bm-anom', filters, confidence, direction, sort], queryFn: () => svc.anomalies(filters, confidence, direction, sort), placeholderData: keepPreviousData,
  });
  if (error) return <Failure error={error} />;
  if (!data) return <div className="bm-panel">Testing every DRG…</div>;
  const wide = data.by_hospital.filter(h => h.tested >= 20 && Math.abs(h.median_deviation) >= 25);
  return (
    <div className={isPlaceholderData ? 'bm-loading' : ''} style={{ display: 'contents' }}>
      {isPlaceholderData && <p className="bm-updating" role="status">Updating prices…</p>}
      {wide.length > 0 && (
        <section className="bm-panel bm-callout">
          <h2>Hospitals that differ across the board</h2>
          {wide.map(h => <p key={h.label}><strong>{h.label}</strong> is typically {gap(h.median_deviation)} other hospitals, across {h.tested.toLocaleString()} DRGs.
            Its prices are about {h.vs_medicare.toFixed(1)} times its own Medicare estimate, which already allows for teaching and low-income add-ons.</p>)}
          <p className="bm-note">Each is one hospital-wide pattern, so its DRGs appear below only where they go beyond it. Payer mix can cause this: pick a single payer above to compare like with like.</p>
        </section>
      )}
      <section className="bm-panel">
        <h2>{data.total.toLocaleString()} unusual prices from {data.tested.toLocaleString()} tested</h2>
        <div className="bm-tools">
          <Select label="Confidence" value={confidence} any="All" onChange={setConfidence}
            items={(['high', 'medium', 'low'] as const).map(c => ({ id: c, label: `${CONFIDENCE[c]} (${data.by_confidence[c] ?? 0})` }))} />
          <Select label="Direction" value={direction} any="High and low" onChange={setDirection}
            items={[{ id: 'high', label: 'Unusually high' }, { id: 'low', label: 'Unusually low' }]} />
          <Select label="Order by" value={sort} onChange={setSort}
            items={[{ id: 'impact', label: 'Largest yearly gap' }, { id: 'confidence', label: 'Strongest evidence' }]} />
        </div>
        {data.yearly_high > 0 && <p style={{ marginBottom: '1rem' }}>The unusually high prices below are about <strong>{rough(data.yearly_high)}</strong> a year above other
          hospitals’ typical prices, if each hospital had only its Medicare number of stays. This is a rough guide for deciding what to review first, not a savings figure.</p>}
        {data.items.length === 0 ? <p>Nothing is flagged with these filters.</p> : (
          <div className="bm-scroll"><table>
            <thead><tr><th>DRG</th><th>Hospital</th><th className="num">Price</th><th className="num">Others' median</th><th className="num">Deviation</th><th className="num">Est. yearly gap</th><th>Confidence</th><th>Why it was flagged</th></tr></thead>
            <tbody>{data.items.map(r => (
              <tr key={r.drg + r.label}>
                <td style={{ minWidth: 190 }}><button className="bm-link" onClick={() => onOpen(r.drg)}>{r.drg} – {title(r.title)}</button></td>
                <td>{r.label}</td><td className="num">{usd(r.price)}</td><td className="num">{usd(r.peer_median!)}</td>
                <td className="num">{signed(r.deviation!)}</td>
                <td className="num" style={{ whiteSpace: 'nowrap' }}>{r.est_stays === 0 ? '–' : rough(r.yearly_gap)}<small>{r.est_stays === 0 ? 'no stay count' : r.est_stays < 1 ? 'under 1 stay' : `about ${Math.round(r.est_stays).toLocaleString()} stay${Math.round(r.est_stays) === 1 ? '' : 's'}`}</small></td>
                <td><span className={`bm-badge ${r.confidence}`}>{CONFIDENCE[r.confidence!]}</span></td>
                <td className="bm-why">{r.explanation}<small>{r.check_first}</small></td>
              </tr>))}</tbody>
          </table></div>)}
        <p className="bm-note">Yearly gap = price gap × estimated Medicare stays. Stays are estimated from each hospital’s Medicare total and the national mix of DRGs, so they can be
          far off for specialised care such as transplants. They do not include privately insured patients.</p>
        {data.total > data.items.length && <p className="bm-note">Showing the first {data.items.length}. Export the report for all of them.</p>}
      </section>
    </div>
  );
};

const SeverityView: React.FC<{ cls: PayerClass; onOpen: (d: string) => void }> = ({ cls, onOpen }) => {
  const { data, error } = useQuery({ queryKey: ['bm-sev', cls], queryFn: () => svc.severity(cls) });
  if (error) return <Failure error={error} />;
  if (!data) return <div className="bm-panel">Checking severity levels…</div>;
  return (
    <section className="bm-panel">
      <h2>{data.total} cases where the sicker patient is priced lower</h2>
      <p className="bm-sub" style={{ marginBottom: '1rem' }}>Same hospital, same payer. Uses negotiated rates only. The other filters do not apply here.</p>
      {data.total > 0 && <div className="bm-scroll"><table>
        <thead><tr><th>Condition</th><th>Hospital</th><th>Payer</th><th className="num">More severe</th><th className="num">Milder</th><th>Explanation</th></tr></thead>
        <tbody>{data.items.map(r => (
          <tr key={r.label + r.payer + r.severe_drg}>
            <td style={{ minWidth: 190 }}><button className="bm-link" onClick={() => onOpen(r.severe_drg)}>{title(r.condition)}</button></td>
            <td>{r.label}</td><td>{r.payer}</td>
            <td className="num">{usd(r.severe_price)}</td><td className="num">{usd(r.milder_price)}</td><td className="bm-why">{r.explanation}</td>
          </tr>))}</tbody>
      </table></div>}
    </section>
  );
};

const VIEW_TEXT = {
  'whole hospital': { h: 'Mistake affects every payer at one hospital', p: 'Checked with all payers combined.' },
  'one payer': { h: 'Mistake affects a single payer', p: 'Checked with the filter set to that payer. With all payers combined, one wrong price can be hidden by the others.' },
};

const TestView: React.FC = () => {
  const { data, error } = useQuery({ queryKey: ['bm-eval'], queryFn: svc.evaluation, staleTime: Infinity });
  if (error) return <Failure error={error} />;
  if (!data) return <div className="bm-panel">Loading…</div>;
  return (
    <>
      <section className="bm-panel bm-callout bm-ok">
        <h2>How many planted mistakes does it catch?</h2>
        <p>Known mistakes were added to copies of the real commercial prices, and the benchmark was run on them. It catches large mistakes far more often than small ones.</p>
        <p className="bm-note">This is not an accuracy score. It covers planted mistakes only, and does not show how many everyday flags are real errors.</p>
      </section>
      {data.views.map(v => (
        <section className="bm-panel" key={v.view}>
          <h2>{VIEW_TEXT[v.view].h}</h2>
          <p className="bm-sub" style={{ marginBottom: '1rem' }}>{VIEW_TEXT[v.view].p}</p>
          <div className="bm-scroll"><table>
            <thead><tr><th>Mistake</th><th style={{ width: '35%' }}>Share caught</th><th className="num">Caught</th><th className="num">Planted</th><th className="num">Likely range</th></tr></thead>
            <tbody>{v.rows.map(r => (
              <tr key={r.mistake}><td>{r.mistake}</td>
                <td><div className="bm-meter"><span style={{ width: `${r.caught_pct}%` }} /></div></td>
                <td className="num"><strong>{Math.round(r.caught_pct)}%</strong></td><td className="num">{r.planted}</td>
                <td className="num">{Math.round(r.range[0])}–{Math.round(r.range[1])}%</td></tr>))}</tbody>
          </table></div>
          <p className="bm-note">Correct prices newly flagged because of the planted mistakes: {v.new_alarms_pct}%.</p>
        </section>))}
    </>
  );
};

const QualityView: React.FC = () => {
  const { data, error } = useQuery({ queryKey: ['bm-quality'], queryFn: svc.quality });
  if (error) return <Failure error={error} />;
  if (!data) return <div className="bm-panel">Loading…</div>;
  return (
    <section className="bm-panel">
      <h2>What each hospital file contained</h2>
      <div className="bm-scroll"><table>
        <thead><tr><th>Hospital</th><th>File type</th><th>Updated</th><th className="num">Rows read</th><th className="num">MS-DRG rates</th><th className="num">Usable</th><th>Set aside, and why</th></tr></thead>
        <tbody>{data.hospitals.map(h => (
          <tr key={h.label}>
            <td><strong>{h.label}</strong></td><td>{h.layout.replace('csv-', 'CSV, ').replace('json', 'JSON')}</td><td>{h.last_updated_on}</td>
            <td className="num">{h.rows_read.toLocaleString()}</td><td className="num">{h.drg_rows.toLocaleString()}</td><td className="num">{h.usable.toLocaleString()}</td>
            <td className="bm-why">{h.drg_rows === 0 ? 'The file publishes no MS-DRG prices, so this hospital cannot be compared.' : [
              ...Object.entries(h.set_aside).map(([k, v]) => `${k}: ${v.toLocaleString()}`),
              ...(h.implausible ? [`Implausible against Medicare: ${h.implausible.toLocaleString()}`] : []),
              ...(h.other_drg_system ? [`Another DRG system, such as APR-DRG: ${h.other_drg_system.toLocaleString()}`] : []),
            ].join('. ') || 'Nothing'}</td>
          </tr>))}</tbody>
      </table></div>
      <p className="bm-note">Other hospitals were left out for these reasons: {data.excluded.join('; ')}.</p>
    </section>
  );
};

export const DrgBenchmark: React.FC = () => {
  const [tab, setTab] = useState<Tab>('drg');
  const [drg, setDrg] = useState('470');
  const [filters, setFilters] = useState<Filters>({ payer_class: 'commercial', payer: '', state: '', size: '', teaching: '' });
  const { data: options, error } = useQuery({ queryKey: ['bm-options'], queryFn: svc.options, staleTime: Infinity });
  const set = (patch: Partial<Filters>) => setFilters(f => ({ ...f, ...patch }));
  const open = (d: string) => { setDrg(d); setTab('drg'); window.scrollTo({ top: 0 }); };

  return (
    <div className="bm">
      <header className="bm-head">
        <div>
          <h1>DRG price benchmark</h1>
          <p className="bm-sub">What hospitals charge insurers for the same inpatient stay, from public price files. Hospital names are hidden.</p>
        </div>
        {(tab === 'drg' || tab === 'anomalies') && (
          <a className="btn btn-secondary" href={svc.exportUrl(filters, tab === 'drg' ? drg : undefined)} download>
            <Download size={16} aria-hidden /> Export report (CSV)
          </a>
        )}
      </header>
      {error ? <Failure error={error} /> : !options ? <div className="bm-panel">Loading…</div> : (
        <>
          <nav className="dash-tabs" aria-label="Benchmark views">
            {TABS.map(t => <button key={t.id} className={`dash-tab ${tab === t.id ? 'active' : ''}`} aria-current={tab === t.id ? 'page' : undefined} onClick={() => setTab(t.id)}>{t.label}</button>)}
          </nav>
          {tab !== 'quality' && tab !== 'test' && (
            <div className="bm-panel bm-filters">
              <DrgPicker options={options} cls={filters.payer_class} value={drg} onPick={d => { setDrg(d); if (tab !== 'drg') setTab('drg'); }} />
              <Select label="Coverage type" value={filters.payer_class} items={options.payer_classes} onChange={v => set({ payer_class: v as PayerClass, payer: '' })} />
              <Select label="Payer" value={filters.payer} any="All payers" items={options.payers[filters.payer_class].map(p => ({ id: p, label: p }))} onChange={v => set({ payer: v })} />
              <Select label="State" value={filters.state} any="All states" items={options.states.map(s => ({ id: s, label: s }))} onChange={v => set({ state: v })} />
              <Select label="Hospital size" value={filters.size} any="All sizes" items={options.sizes} onChange={v => set({ size: v })} />
              <Select label="Teaching" value={filters.teaching} any="All" items={options.teaching} onChange={v => set({ teaching: v })} />
            </div>
          )}
          {tab === 'drg' && <DrgView drg={drg} filters={filters} options={options} />}
          {tab === 'anomalies' && <AnomalyView filters={filters} onOpen={open} />}
          {tab === 'severity' && <SeverityView cls={filters.payer_class} onOpen={open} />}
          {tab === 'test' && <TestView />}
          {tab === 'quality' && <QualityView />}
          <p className="bm-sub">{options.disclaimer}</p>
        </>
      )}
    </div>
  );
};

export default DrgBenchmark;
