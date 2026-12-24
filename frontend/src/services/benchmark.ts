import { api } from './api';

export type PayerClass = 'commercial' | 'medicare_advantage' | 'medicaid';
export type Confidence = 'high' | 'medium' | 'low';

export interface Filters {
  payer_class: PayerClass;
  payer: string;
  state: string;
  size: string;
  teaching: string;
}

interface Choice { id: string; label: string }

export interface Options {
  drgs: { code: string; title: string; weight: number; hospitals: Record<PayerClass, number> }[];
  payer_classes: Choice[];
  payers: Record<PayerClass, string[]>;
  states: string[];
  sizes: Choice[];
  teaching: Choice[];
  min_peers: number;
  methods: Record<string, string>;
  disclaimer: string;
}

export interface Stats {
  count: number; mean: number; median: number; p25: number; p75: number; p90: number;
  min: number; max: number; iqr: number; std: number;
}

export interface HospitalPrice {
  label: string; state: string; size: string; teaching: string;
  price: number; low: number; high: number; payers: number;
  basis_label: string; medicare: number;
  peer_count: number; peer_median: number | null; deviation: number | null;
  tests: Record<string, boolean>;
  scope: 'drg_specific' | 'hospital_wide' | null;
  confidence: Confidence | null; explanation: string | null; check_first: string | null;
}

export interface DrgDetail {
  drg: string; title: string; weight: number; gmlos: number; min_peers: number;
  stats: Stats | null;
  hospitals: HospitalPrice[];
  payers: { payer: string; hospitals: number; median: number; min: number; max: number }[];
  prices: { label: string; payer: string; price: number }[];
  histogram: { from: number; to: number; count: number }[];
}

export interface Anomalies {
  total: number; tested: number;
  by_confidence: Partial<Record<Confidence, number>>;
  by_hospital: { label: string; tested: number; flagged: number; hospital_wide: number; median_deviation: number; vs_medicare: number }[];
  yearly_high: number;
  items: (HospitalPrice & { drg: string; title: string; gap: number; est_stays: number; yearly_gap: number })[];
}

export interface Severity {
  total: number;
  items: {
    label: string; payer: string; condition: string; severe_drg: string; milder_drg: string;
    severe_price: number; milder_price: number; gap: number; explanation: string;
  }[];
}

export interface Evaluation {
  views: {
    view: 'whole hospital' | 'one payer'; new_alarms_pct: number;
    rows: { mistake: string; planted: number; caught: number; caught_pct: number; range: [number, number] }[];
  }[];
}

export interface Quality {
  hospitals: {
    label: string; layout: string; rows_read: number; drg_rows: number; usable: number; prices: number;
    implausible: number; other_drg_system: number; set_aside: Record<string, number>; last_updated_on: string;
  }[];
  excluded: string[];
}

/** Drop empty filters so the query string only carries real choices. */
const params = (f: object) => Object.fromEntries(Object.entries(f).filter(([, v]) => v !== '' && v != null));

const get = async <T,>(path: string, query: object = {}): Promise<T> =>
  (await api.get<T>(`/benchmark/${path}`, { params: params(query) })).data;

export const benchmarkService = {
  options: () => get<Options>('options'),
  drg: (drg: string, f: Filters) => get<DrgDetail>(`drg/${drg}`, f),
  anomalies: (f: Filters, confidence: string, direction: string, sort: string) =>
    get<Anomalies>('anomalies', { ...f, confidence, direction, sort, limit: 100 }),
  severity: (payer_class: PayerClass) => get<Severity>('severity', { payer_class, limit: 100 }),
  evaluation: () => get<Evaluation>('evaluation'),
  quality: () => get<Quality>('quality'),
  exportUrl: (f: Filters, drg?: string) =>
    `${api.defaults.baseURL}/benchmark/export?${new URLSearchParams(params({ ...f, drg }) as Record<string, string>)}`,
};
