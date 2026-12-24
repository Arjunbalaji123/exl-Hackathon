import React, { useState } from 'react';
import { DrgDetail, HospitalPrice, Stats } from '../../services/benchmark';

export const usd = (v: number) => `$${Math.round(v).toLocaleString('en-US')}`;
const compact = (v: number) => (v >= 1000 ? `$${+(v / 1000).toFixed(v < 10000 ? 1 : 0)}K` : `$${Math.round(v)}`);
export const signed = (v: number) => `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(1)}%`;

/** Round tick values covering 0 (or `from`) to `max`. */
const ticks = (max: number, from = 0, want = 5) => {
  const raw = (max - from) / want || 1;
  const pow = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(m => m * pow).find(s => s >= raw)!;
  const start = Math.floor(from / step) * step;
  const out: number[] = [];
  for (let v = start; v < max + step; v += step) out.push(v);
  return out;
};

type Tip = { x: number; y: number; lines: string[] } | null;

/** Shared hover and keyboard-focus tooltip. */
const useTip = () => {
  const [tip, setTip] = useState<Tip>(null);
  const bind = (lines: string[]) => ({
    tabIndex: 0,
    'aria-label': lines.join('. '),
    onMouseMove: (e: React.MouseEvent) => setTip({ x: e.clientX, y: e.clientY, lines }),
    onMouseLeave: () => setTip(null),
    onFocus: (e: React.FocusEvent) => {
      const r = e.currentTarget.getBoundingClientRect();
      setTip({ x: r.left + r.width / 2, y: r.top, lines });
    },
    onBlur: () => setTip(null),
  });
  const node = tip && (
    <div className="bm-tip" style={{ left: Math.min(tip.x + 12, window.innerWidth - 260), top: tip.y + 14 }}>
      {tip.lines.map((l, i) => (i ? <div key={i}>{l}</div> : <strong key={i}>{l}</strong>))}
    </div>
  );
  return { bind, node };
};

const Axis: React.FC<{ values: number[]; at: (v: number) => number }> = ({ values, at }) => (
  <div className="bm-row bm-axis" aria-hidden>
    <span />
    <div className="bm-track">
      {values.map(v => <span key={v} className="bm-tick" style={{ left: `${at(v)}%` }}>{compact(v)}</span>)}
    </div>
    <span />
  </div>
);

const Grid: React.FC<{ values: number[]; at: (v: number) => number }> = ({ values, at }) => (
  <>{values.map(v => <i key={v} className="bm-grid" style={{ left: `${at(v)}%` }} />)}</>
);

export const HospitalChart: React.FC<{ rows: HospitalPrice[]; stats: Stats }> = ({ rows, stats }) => {
  const { bind, node } = useTip();
  const t = ticks(stats.max);
  const at = (v: number) => (v / t[t.length - 1]) * 100;
  return (
    <div>
      <div className="bm-legend">
        <span><i className="bm-key" /> Not flagged</span>
        <span><i className="bm-key bm-flag" /> ⚑ Flagged for review</span>
        <span><i className="bm-key-line" /> Median {usd(stats.median)}</span>
      </div>
      {rows.map(r => (
        <div className="bm-row" key={r.label} {...bind([
          r.label, `Price per stay: ${usd(r.price)}`,
          r.deviation == null ? 'No other hospital to compare' : `${signed(r.deviation)} vs median of ${r.peer_count} others (${usd(r.peer_median!)})`,
          `Medicare estimate: ${usd(r.medicare)}`, r.basis_label,
          `${r.payers} payer${r.payers === 1 ? '' : 's'}`,
        ])}>
          <span className="bm-name">{r.confidence && <b aria-label="Flagged">⚑ </b>}{r.label}</span>
          <div className="bm-track">
            <Grid values={t} at={at} />
            <div className={`bm-bar ${r.confidence ? 'bm-flag' : ''}`} style={{ width: `${at(r.price)}%` }} />
            <i className="bm-ref" style={{ left: `${at(stats.median)}%` }} />
          </div>
          <span className="bm-value">{usd(r.price)}</span>
        </div>
      ))}
      <Axis values={t} at={at} />
      {node}
    </div>
  );
};

export const PayerChart: React.FC<{ rows: DrgDetail['payers']; selected: string }> = ({ rows, selected }) => {
  const { bind, node } = useTip();
  const t = ticks(Math.max(...rows.map(r => r.max)));
  const at = (v: number) => (v / t[t.length - 1]) * 100;
  return (
    <div>
      <div className="bm-legend">
        <span><i className="bm-key bm-dotkey" /> Median across hospitals</span>
        <span><i className="bm-key bm-range-key" /> Lowest to highest</span>
      </div>
      {rows.map(r => (
        <div className={`bm-row ${selected && selected !== r.payer ? 'bm-dim' : ''}`} key={r.payer} {...bind([
          r.payer, `Median: ${usd(r.median)}`, `Range: ${usd(r.min)} to ${usd(r.max)}`,
          `${r.hospitals} hospital${r.hospitals === 1 ? '' : 's'}`,
        ])}>
          <span className="bm-name">{r.payer}</span>
          <div className="bm-track">
            <Grid values={t} at={at} />
            <div className="bm-range" style={{ left: `${at(r.min)}%`, width: `${at(r.max) - at(r.min)}%` }} />
            <i className="bm-dot" style={{ left: `${at(r.median)}%` }} />
          </div>
          <span className="bm-value">{usd(r.median)}</span>
        </div>
      ))}
      <Axis values={t} at={at} />
      {node}
    </div>
  );
};

export const Histogram: React.FC<{ bins: DrgDetail['histogram'] }> = ({ bins }) => {
  const { bind, node } = useTip();
  const top = Math.max(...bins.map(b => b.count));
  const every = Math.ceil(bins.length / 6);
  return (
    <div>
      <div className="bm-hist">
        {bins.map((b, i) => (
          <div className="bm-col" key={i} {...bind([
            `${usd(b.from)} to ${usd(b.to)}`, `${b.count} price${b.count === 1 ? '' : 's'}`,
          ])}>
            <span className="bm-cap">{b.count === top ? b.count : ''}</span>
            <div className="bm-colbar" style={{ height: `${(b.count / top) * 100}%` }} />
          </div>
        ))}
      </div>
      <div className="bm-hist bm-histaxis" aria-hidden>
        {bins.map((b, i) => <span className="bm-col" key={i}>{i % every === 0 ? compact(b.from) : ''}</span>)}
      </div>
      {node}
    </div>
  );
};

export const BoxPlot: React.FC<{ stats: Stats; rows: HospitalPrice[] }> = ({ stats, rows }) => {
  const { bind, node } = useTip();
  const t = ticks(stats.max, stats.min);
  const lo = t[0], span = t[t.length - 1] - lo;
  const at = (v: number) => ((v - lo) / span) * 100;
  const inside = rows.map(r => r.price).filter(p => p >= stats.p25 - 1.5 * stats.iqr && p <= stats.p75 + 1.5 * stats.iqr);
  const [w0, w1] = [Math.min(...inside), Math.max(...inside)];
  return (
    <div>
      <div className="bm-box" {...bind(['Middle half of hospitals', `P25: ${usd(stats.p25)}`, `Median: ${usd(stats.median)}`, `P75: ${usd(stats.p75)}`])}>
        <Grid values={t} at={at} />
        <i className="bm-whisker" style={{ left: `${at(w0)}%`, width: `${at(w1) - at(w0)}%` }} />
        <div className="bm-boxbody" style={{ left: `${at(stats.p25)}%`, width: `${at(stats.p75) - at(stats.p25)}%` }} />
        <i className="bm-boxmed" style={{ left: `${at(stats.median)}%` }} />
      </div>
      <div className="bm-dots">
        {rows.map(r => (
          <i key={r.label} className={`bm-dot ${r.confidence ? 'bm-flag' : ''}`} style={{ left: `${at(r.price)}%` }}
            {...bind([r.label, usd(r.price)])} />
        ))}
      </div>
      <div className="bm-boxaxis" aria-hidden>
        {t.map(v => <span key={v} className="bm-tick" style={{ left: `${at(v)}%` }}>{compact(v)}</span>)}
      </div>
      <p className="bm-note">Box: middle half of hospitals. Line inside: median. Dots: one per hospital.</p>
      {node}
    </div>
  );
};
