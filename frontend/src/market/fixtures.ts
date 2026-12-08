export type AssetId = 'demo-stock' | 'demo-etf';
export type Range = '3m' | '1y' | 'all';
export type Scenario = 'normal' | 'loading' | 'empty' | 'error' | 'stale' | 'insufficient';
export type DataMode = 'demo' | 'real';

export interface Bar {
  date: string;
  close: number;
}
export interface Metric {
  label: string;
  value: string;
  unit?: string;
  note?: string;
}
export interface Asset {
  id: AssetId;
  name: string;
  code: string;
  kind: 'stock' | 'etf';
  price: string;
  change: string;
  percent: string;
  intro: string;
  extendedIntro: string;
  classification: string;
  metrics: Metric[];
  trading: Metric[];
  additional: Metric[];
  bars: Bar[];
}
export interface Distribution {
  id: string;
  period: string;
  amount: string;
  exDate: string;
  status: string;
}
export interface Observation {
  id: string;
  date: string;
  generatedAt: string;
  state: '偏多' | '中性';
  ma5: string;
  ma20: string;
  snapshot: string;
}

export const FIXTURE_VERSION = 'demo-2026-09-15-v1';
export const AS_OF = '2026-09-15';

// This deliberately synthetic curve is versioned and repeatable, not a market data feed.
function makeBars(finalPrice: number): Bar[] {
  const days: string[] = [];
  for (
    let day = new Date('2025-09-16T00:00:00Z');
    day <= new Date('2026-09-15T00:00:00Z');
    day = new Date(day.getTime() + 86_400_000)
  ) {
    if (day.getUTCDay() !== 0 && day.getUTCDay() !== 6) days.push(day.toISOString().slice(0, 10));
  }
  return days.map((date, i) => {
    const t = i / (days.length - 1);
    const anchors = [
      [0, 0.83],
      [0.2, 0.91],
      [0.44, 0.85],
      [0.66, 0.92],
      [0.78, 0.885],
      [0.86, 0.91],
      [0.93, 0.97],
      [1, 1],
    ];
    const right = anchors.findIndex(([x]) => x >= t);
    const start = anchors[Math.max(0, right - 1)];
    const end = anchors[Math.max(1, right)];
    const baseline = start[1] + ((t - start[0]) / (end[0] - start[0])) * (end[1] - start[1]);
    const price = finalPrice * (baseline + 0.007 * Math.sin(i * 0.61) + 0.003 * Math.cos(i * 1.71));
    return {
      date,
      close: Number(
        (i === days.length - 1
          ? finalPrice
          : i === days.length - 2
            ? finalPrice * (42.22 / 42.6)
            : price
        ).toFixed(finalPrice > 10 ? 2 : 3),
      ),
    };
  });
}

export const ASSETS: Record<AssetId, Asset> = {
  'demo-stock': {
    id: 'demo-stock',
    name: '示例股份',
    code: 'DEMO · A 股 · CNY',
    kind: 'stock',
    price: '42.60',
    change: '+0.38',
    percent: '+0.90%',
    intro: '专注工业设备与配套技术服务，为制造业客户提供产品及全生命周期维护支持。',
    extendedIntro:
      '公司以精密制造、工业自动化和技术服务为主要业务方向。此处为虚构公司简介，仅用于验证信息层级与长文本展示，不对应任何上市公司。',
    classification: '专用设备',
    metrics: [
      { label: '总市值', value: '860', unit: '亿' },
      { label: '市盈率 TTM', value: '12.8', unit: '倍' },
      { label: '股息率 TTM（税前）', value: '3.20', unit: '%' },
      { label: '成交额', value: '12.4', unit: '亿' },
    ],
    trading: [
      { label: '今开', value: '42.25' },
      { label: '最高', value: '43.08' },
      { label: '最低', value: '42.12' },
      { label: '成交量', value: '2,925', unit: '万股' },
      { label: '换手率', value: '1.80', unit: '%' },
      { label: '市净率', value: '1.62', unit: '倍' },
    ],
    additional: [
      { label: '昨收', value: '42.22' },
      { label: '振幅', value: '2.27', unit: '%' },
      { label: '财报期', value: '2026 中报' },
    ],
    bars: makeBars(42.6),
  },
  'demo-etf': {
    id: 'demo-etf',
    name: '宽基 ETF 示例',
    code: 'DEMO-ETF · 上交所 · CNY',
    kind: 'etf',
    price: '4.260',
    change: '+0.038',
    percent: '+0.90%',
    intro: '跟踪示例宽基指数的被动指数型基金，通过复制指数成份与权重，观察一篮子股票的价格表现。',
    extendedIntro:
      '管理人为示例基金管理有限公司。该基金与指数均为演示夹具，不映射真实产品；费率、规模和分配数字不构成任何真实基金资料。',
    classification: '示例宽基指数',
    metrics: [
      { label: '成交额', value: '8.62', unit: '亿' },
      { label: '基金规模', value: '156.8', unit: '亿', note: '截至 2026-06-30' },
      { label: '近 12 月现金分配率', value: '—', note: '分配覆盖尚未验证' },
      { label: '管理费率 / 年', value: '0.15', unit: '%' },
    ],
    trading: [
      { label: '今开', value: '4.225' },
      { label: '最高', value: '4.308' },
      { label: '最低', value: '4.212' },
      { label: '成交量', value: '20,260', unit: '万份' },
      { label: '托管费率 / 年', value: '0.05', unit: '%' },
      { label: '规模时点', value: '2026-06-30' },
    ],
    additional: [
      { label: '昨收', value: '4.222' },
      { label: '管理方式', value: '被动指数' },
      { label: '交易单位', value: '份' },
    ],
    bars: makeBars(4.26),
  },
};

export function movingAverage(bars: Bar[], window: number): (number | null)[] {
  return bars.map((_, i) =>
    i < window - 1
      ? null
      : Number(
          (
            bars.slice(i - window + 1, i + 1).reduce((sum, bar) => sum + bar.close, 0) / window
          ).toFixed(3),
        ),
  );
}

export function barsForRange(asset: Asset, range: Range, scenario: Scenario = 'normal') {
  if (scenario === 'insufficient') return asset.bars.slice(-12);
  return range === '3m' ? asset.bars.slice(-66) : asset.bars;
}

export function makeObservations(asset: Asset, scenario: Scenario): Observation[] {
  if (scenario === 'empty' || scenario === 'insufficient') return [];
  const fast = movingAverage(asset.bars, 5);
  const slow = movingAverage(asset.bars, 20);
  const observations = asset.bars
    .slice(-43)
    .map((bar, i) => {
      const index = asset.bars.length - 43 + i;
      const ma5 = fast[index]!;
      const ma20 = slow[index]!;
      return {
        id: `${asset.id}-${bar.date}`,
        date: bar.date,
        generatedAt: `${bar.date} 16:08:00`,
        state: ma5 > ma20 ? '偏多' : '中性',
        ma5: ma5.toFixed(3),
        ma20: ma20.toFixed(3),
        snapshot: `${FIXTURE_VERSION}/${asset.id}/${bar.date}`,
      } as Observation;
    })
    .reverse();
  return scenario === 'stale' ? observations.filter((row) => row.date < AS_OF) : observations;
}

export const DISTRIBUTIONS: Distribution[] = [
  {
    id: '2026-half',
    period: '2026 中期',
    amount: '每 10 股派 5.63 元',
    exDate: '2026-09-02',
    status: '已实施',
  },
  {
    id: '2025-year',
    period: '2025 年度',
    amount: '每 10 股派 8.00 元',
    exDate: '2026-06-30',
    status: '已实施',
  },
  ...Array.from({ length: 22 }, (_, i) => ({
    id: `history-${i}`,
    period: `${2025 - Math.floor(i / 2)} ${i % 2 === 0 ? '中期' : '年度'}`,
    amount: `每 10 股派 ${(4 + (i % 5) * 0.3).toFixed(2)} 元`,
    exDate: `${2025 - Math.floor(i / 2)}-${i % 2 === 0 ? '09-02' : '06-30'}`,
    status: '已实施',
  })),
];

export async function fixtureQuery<T>(value: T, signal?: AbortSignal): Promise<T> {
  if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException('Aborted', 'AbortError'));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve(value);
    }, 80);
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

export function readSession<T>(key: string, fallback: T): T {
  try {
    const raw = sessionStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

export function writeSession(key: string, value: unknown) {
  try {
    sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* Private or restricted storage must not prevent reading the page. */
  }
}
