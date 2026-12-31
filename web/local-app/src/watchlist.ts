import { ApiError, requestJson } from './api';

export const TAB_STORAGE_KEY = 'local_watchlist_tab';
export const GROUP_ORDER_STORAGE_KEY = 'local_watchlist_group_order';

export interface WatchGroup {
  id: number;
  name: string;
  sort_order: number;
  is_default: boolean;
  count: number;
}

export interface WatchStock {
  code: string;
  name: string;
  group_ids: number[];
  added_at?: string;
}

export interface WatchlistData {
  groups: WatchGroup[];
  default_group_id: number;
  stocks: WatchStock[];
  /** 组内顺序：groupId -> codes；服务端未建组内排序列时缺省 */
  group_orders?: Record<string, string[]>;
}

export interface WatchQuote {
  code: string;
  name?: string;
  price?: number | null;
  prev_close?: number | null;
  change_pct?: number | null;
  turnover_rate?: number | null;
  float_market_cap?: number | null;
  speed_10s?: number | null;
  speed_30s?: number | null;
  times?: (string | null)[];
  price_series?: (number | null)[];
  avg_series?: (number | null)[];
  error?: string | null;
}

export interface QuotesPayload {
  date?: string | null;
  fetched_at?: string | null;
  degraded?: boolean;
  error?: string | null;
  quotes?: WatchQuote[];
}

export type MoveAction = 'top' | 'up' | 'down' | 'bottom';

const TRADING_SESSIONS: Array<[number, number]> = [
  [9 * 60 + 15, 11 * 60 + 30],
  [13 * 60, 15 * 60],
];

export function shanghaiNow(): Date {
  const now = new Date();
  return new Date(now.getTime() + (now.getTimezoneOffset() + 480) * 60000);
}

export function inTradingSession(now: Date = shanghaiNow()): boolean {
  const weekday = now.getDay();
  if (weekday === 0 || weekday === 6) return false;
  const minute = now.getHours() * 60 + now.getMinutes();
  return TRADING_SESSIONS.some(([start, end]) => minute >= start && minute <= end);
}

export function readStoredTab(): string {
  try {
    return localStorage.getItem(TAB_STORAGE_KEY) || 'all';
  } catch {
    return 'all';
  }
}

export function saveStoredTab(key: string) {
  try {
    localStorage.setItem(TAB_STORAGE_KEY, key);
  } catch {
    /* ignore */
  }
}

export function readStoredGroupOrder(): number[] {
  try {
    const parsed = JSON.parse(localStorage.getItem(GROUP_ORDER_STORAGE_KEY) || '[]');
    if (!Array.isArray(parsed)) return [];
    return parsed.map(Number).filter((id) => Number.isFinite(id) && id > 0);
  } catch {
    return [];
  }
}

export function saveStoredGroupOrder(ids: number[]) {
  try {
    localStorage.setItem(GROUP_ORDER_STORAGE_KEY, JSON.stringify(ids));
  } catch {
    /* ignore */
  }
}

export function orderedGroups(groups: WatchGroup[], order: number[]): WatchGroup[] {
  if (!order.length) return groups.slice();
  const rank = new Map(order.map((id, index) => [id, index]));
  const known = groups
    .filter((group) => rank.has(group.id))
    .sort((a, b) => (rank.get(a.id) as number) - (rank.get(b.id) as number));
  const rest = groups.filter((group) => !rank.has(group.id));
  return [...known, ...rest];
}

export function applyGroupOrder(
  stocks: WatchStock[],
  order: string[] | undefined,
): WatchStock[] {
  if (!order || !order.length) return stocks;
  const rank = new Map(order.map((code, index) => [code, index]));
  const known = stocks
    .filter((stock) => rank.has(stock.code))
    .sort((a, b) => (rank.get(a.code) as number) - (rank.get(b.code) as number));
  const rest = stocks.filter((stock) => !rank.has(stock.code));
  return [...known, ...rest];
}

/** 把 code 移到 gap 位置（0..codes.length，表示插入到第 gap 项之前）；顺序不变时返回原数组。 */
export function moveCodeTo(codes: string[], code: string, gap: number): string[] {
  const from = codes.indexOf(code);
  if (from === -1) return codes;
  const insert = Math.max(0, Math.min(codes.length, Math.round(gap)));
  if (insert === from || insert === from + 1) return codes;
  const next = codes.filter((item) => item !== code);
  next.splice(insert > from ? insert - 1 : insert, 0, code);
  return next;
}

export function groupCounts(data: WatchlistData | null): Record<number, number> {
  const counts: Record<number, number> = {};
  (data?.groups || []).forEach((group) => {
    counts[group.id] = 0;
  });
  (data?.stocks || []).forEach((stock) => {
    (stock.group_ids || []).forEach((groupId) => {
      if (counts[groupId] !== undefined) counts[groupId] += 1;
    });
  });
  return counts;
}

export function findStock(data: WatchlistData | null, code: string): WatchStock | null {
  return (data?.stocks || []).find((stock) => stock.code === code) || null;
}

export function normalizeCode(text: string): string {
  return String(text || '')
    .trim()
    .toUpperCase()
    .replace(/\.(SH|SZ|BJ)$/, '')
    .replace(/^(SH|SZ|BJ)/, '');
}

export const CODE_RE = /^(?:(?:SH|SZ|BJ))?\d{6}(?:\.(?:SH|SZ|BJ))?$/i;

export function formatQuotePrice(value: unknown): string {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return '—';
  return Number(value).toFixed(2);
}

export function formatQuotePercent(value: unknown, signed: boolean): string {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return '—';
  const num = Number(value);
  return `${signed && num > 0 ? '+' : ''}${num.toFixed(2)}%`;
}

export function formatQuoteCap(value: unknown): string {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return '—';
  const num = Number(value);
  if (num <= 0) return '—';
  return `${(num / 1e8).toFixed(2)} 亿`;
}

export function changeTone(value: unknown): 'is-up' | 'is-down' | 'is-flat' {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return 'is-flat';
  const num = Number(value);
  if (num > 0) return 'is-up';
  if (num < 0) return 'is-down';
  return 'is-flat';
}

export function formatSpeed(value: unknown): string {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return '—';
  const num = Number(value);
  return `${num > 0 ? '+' : ''}${num.toFixed(2)}%`;
}

/** 10 秒涨速可用时按 10 秒判定异动，否则退回 30 秒；阈值为 1%。 */
export function isAnomaly(
  speed10: number | null | undefined,
  speed30: number | null | undefined,
): boolean {
  const primary = Number.isFinite(Number(speed10)) ? Number(speed10) : Number(speed30);
  return Number.isFinite(primary) && Math.abs(primary) >= 1;
}

export function timeFromIso(value: string | null | undefined): string {
  const matched = /T(\d{2}:\d{2}:\d{2})/.exec(String(value || ''));
  return matched ? matched[1] : '';
}

export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export async function fetchWatchlist(apiBase: string): Promise<WatchlistData> {
  const payload = await requestJson<WatchlistData>(apiBase, '/api/watchlist');
  if (!payload || !Array.isArray(payload.groups) || !Array.isArray(payload.stocks)) {
    throw new ApiError('接口返回格式异常：缺少 groups/stocks');
  }
  return payload;
}

export async function fetchWatchQuotes(apiBase: string): Promise<QuotesPayload> {
  return requestJson<QuotesPayload>(apiBase, '/api/watchlist/quotes?period=5m&count=60');
}

export async function resolveStockSymbol(
  apiBase: string,
  name: string,
): Promise<{ code: string; name?: string }> {
  const payload = await requestJson<{ code?: string; name?: string }>(
    apiBase,
    `/api/stock-symbol?name=${encodeURIComponent(name)}`,
  );
  if (!payload || !payload.code) throw new Error('未找到对应代码');
  return { code: payload.code, name: payload.name };
}
