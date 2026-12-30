import { ApiError, requestJson } from './api';

export const LATEST = 'latest';

const EMPTY_MARKS = new Set(['', '—', '-', '--', '暂无']);

export function isEmptyValue(value: unknown): boolean {
  if (value === null || value === undefined) return true;
  return EMPTY_MARKS.has(String(value).trim());
}

export function formatNumber(value: unknown): string {
  if (isEmptyValue(value)) return '—';
  const num = Number(value);
  if (!Number.isFinite(num)) return String(value);
  const rounded = Math.round(num * 100) / 100;
  const parts = String(rounded).split('.');
  const sign = parts[0].startsWith('-') ? '-' : '';
  const digits = sign ? parts[0].slice(1) : parts[0];
  const grouped = digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return `${sign}${grouped}${parts[1] ? `.${parts[1]}` : ''}`;
}

export function isNumberRank(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

export interface StockTagItem {
  name: string;
  board: number | null;
  target: string;
}

function splitTokens(raw: unknown): string[] {
  if (!raw) return [];
  const text = String(raw).trim();
  if (isEmptyValue(text)) return [];
  return text
    .split('、')
    .map((token) => token.trim())
    .filter((token) => token && !isEmptyValue(token));
}

function parseChange(text: string): number | null {
  return /^[+-]?\d+(?:\.\d+)?%$/.test(text) ? Number(text.replace('%', '')) : null;
}

export function parseStockList(raw: unknown): StockTagItem[] {
  return splitTokens(raw).map((token) => {
    const matched = /^(.*?)[(（](\d+)\s*板[)）]$/.exec(token);
    const name = matched ? matched[1].trim() : token;
    return {
      name,
      board: matched ? Number(matched[2]) : null,
      target: name.replace(/^龙[一二三]\s+/, ''),
    };
  });
}

export interface HistoryItem {
  name: string;
  date: string;
  change: number | null;
}

export function parseHistoryList(raw: unknown): HistoryItem[] {
  return splitTokens(raw).map((token) => {
    const matched = /^(.*?)[(（](\d{2}-\d{2})\s+(.+?)[)）]$/.exec(token);
    if (!matched) return { name: token, date: '', change: null };
    return {
      name: matched[1].trim(),
      date: matched[2],
      change: parseChange(matched[3].trim()),
    };
  });
}

export interface YesterdayItem {
  name: string;
  date: string;
  board: number | null;
  change: number | null;
}

export function parseYesterdayList(raw: unknown): YesterdayItem[] {
  return splitTokens(raw).map((token) => {
    const matched = /^(.*?)[(（](?:(\d{2}-\d{2})\s+)?(\d+)\s*板\s+(.+?)[)）]$/.exec(token);
    if (!matched) return { name: token, date: '', board: null, change: null };
    return {
      name: matched[1].trim(),
      date: matched[2] || '',
      board: Number(matched[3]),
      change: parseChange(matched[4].trim()),
    };
  });
}

export type BoardLevel = 'base' | 'mild' | 'warm' | 'hot';

export function boardLevel(board: number | null | undefined): BoardLevel {
  if (board === null || board === undefined) return 'base';
  if (board >= 5) return 'hot';
  if (board >= 3) return 'warm';
  if (board >= 2) return 'mild';
  return 'base';
}

export function validateDate(value: string): string | null {
  const date = String(value || '').trim();
  if (!date) return '请输入交易日期';
  if (!/^\d{8}$/.test(date)) return '日期需为 8 位数字，格式 YYYYMMDD';
  const year = Number(date.slice(0, 4));
  const month = Number(date.slice(4, 6));
  const day = Number(date.slice(6, 8));
  const parsed = new Date(year, month - 1, day);
  if (
    parsed.getFullYear() !== year ||
    parsed.getMonth() !== month - 1 ||
    parsed.getDate() !== day
  ) {
    return '日期不存在，请检查 YYYYMMDD 是否合法';
  }
  return null;
}

export function changeClass(change: number | null): 'up' | 'down' | 'flat' {
  if (change === null) return 'flat';
  return change > 0 ? 'up' : change < 0 ? 'down' : 'flat';
}

export function changeText(change: number | null): string {
  if (change === null) return '—';
  return `${change > 0 ? '+' : ''}${change.toFixed(2)}%`;
}

export function formatRate(rate: unknown): string {
  if (rate === null || rate === undefined || rate === '') return '—';
  const num = Number(rate);
  if (!Number.isFinite(num)) return '—';
  return `${Math.round(num * 100) / 100}%`;
}

export function formatAmount(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—';
  const num = Number(value);
  if (!Number.isFinite(num)) return '—';
  if (Math.abs(num) >= 1e8) return `${(num / 1e8).toFixed(2)}亿`;
  if (Math.abs(num) >= 1e4) return `${(num / 1e4).toFixed(2)}万`;
  return String(Math.round(num));
}

export function formatSealTime(value: unknown): string {
  const text = String(value || '').replace(/\D/g, '');
  if (text.length < 6) return '—';
  return `${text.slice(0, 2)}:${text.slice(2, 4)}:${text.slice(4, 6)}`;
}

export function levelLabel(board: number): string {
  return board === 1 ? '首板' : `${board}板`;
}

export function pctText(value: unknown, digits = 2, withSign = false): string {
  if (value === null || value === undefined || value === '') return '—';
  const num = Number(value);
  if (!Number.isFinite(num)) return '—';
  const factor = 10 ** digits;
  const rounded = Math.round(num * factor) / factor;
  return `${withSign && num > 0 ? '+' : ''}${rounded}%`;
}

export function readableDate(value: unknown): string {
  const text = String(value || '');
  return /^\d{8}$/.test(text)
    ? `${text.slice(0, 4)}-${text.slice(4, 6)}-${text.slice(6, 8)}`
    : text;
}

export interface StrongStock {
  code?: string;
  name?: string;
  added_date?: string;
  change_pct?: number | null;
}

/** 题材看板「近期」列：自选「近期」分组成员，按排名同口径归类 */
export interface RecentStock {
  code?: string;
  name?: string;
  change_pct?: number | null;
}

export interface BrokenStock {
  code: string;
  name: string;
  break_count: number;
  change_pct?: number | null;
  ths?: boolean;
  manual?: boolean;
}

export interface RankingRow {
  排名?: number | string;
  题材?: string;
  涨停数?: number;
  最高板?: number;
  评分?: number | string;
  合计热度?: number;
  连板高度和?: number;
  龙头?: string;
  历史龙头?: string;
  近三日涨停表现?: string;
  中军?: string;
  跟风?: string;
  成分股?: string;
  强势股?: StrongStock[];
  近期?: RecentStock[];
  弱归属?: string[];
  同花顺归属?: string[];
  手工归属?: string[];
  炸板数?: number;
  炸板率?: number | string | null;
  炸板股?: BrokenStock[];
  子板块?: boolean;
  父题材?: string;
}

export interface RankingPayload {
  date?: string;
  source?: string;
  config_version?: string;
  broken_available?: boolean;
  ranking: RankingRow[];
  /** 全部展示标的的涨跌幅 {名称: 涨跌幅%}；竞价窗口内为实时值，其余为交易日存储值 */
  stock_changes?: Record<string, number | null>;
  children?: Record<string, string[]>;
  child_ranking?: Record<string, RankingRow>;
}

export interface LadderStock {
  code: string;
  name: string;
  first_seal?: string;
  break_count?: number;
  turnover?: number | null;
  amount?: number | null;
  stat_days?: number;
  stat_boards?: number;
  themes?: string[];
}

export interface LadderLevel {
  board: number;
  count: number;
  stocks: LadderStock[];
}

export interface PromotionStock {
  code?: string;
  name: string;
  prev_board?: number;
  today_board?: number;
  change_pct?: number | null;
}

export interface PromotionLevel {
  from_board: number;
  to_board: number;
  promoted: number;
  prev_count: number;
  rate: number | null;
  promoted_stocks?: PromotionStock[];
  failed_stocks?: PromotionStock[];
}

export interface LadderPayload {
  date?: string;
  prev_date?: string | null;
  config_version?: string;
  total: number;
  max_board?: number;
  max_count?: number;
  consecutive_count: number;
  first_board_count: number;
  multi_count: number;
  levels: LadderLevel[];
  multi_group?: LadderStock[];
  promotion?: {
    overall?: { promoted?: number; prev_total?: number; rate?: number | null };
    levels?: PromotionLevel[];
  };
}

export interface StrengthStock {
  code?: string;
  name?: string;
  board?: number;
}

export interface StrengthThemeRow {
  rank: number;
  theme: string;
  attack_score?: number | null;
  rank_score?: number | null;
  limit_up_count?: number;
  new_5m?: number;
  break_rate?: number | null;
  max_board?: number;
  seal_ratio?: number | null;
  amount_share?: number | null;
  prev_premium?: number | null;
  top_stocks?: StrengthStock[];
}

export type StrengthStatus = 'ok' | 'stale' | 'error' | 'disabled' | 'empty';

export interface StrengthPayload {
  date?: string;
  status?: StrengthStatus;
  snapshot_ts?: string | null;
  snapshot_time?: string | null;
  age_seconds?: number | null;
  trade_state?: 'pre_open' | 'trading' | 'lunch' | 'closed' | string;
  enabled?: boolean;
  collector?: { enabled?: boolean; interval?: number; error?: string };
  market?: {
    limit_up?: number;
    broken?: number;
    break_rate?: number | null;
    prev_premium?: number | null;
    prev_positive?: number | null;
    amount_sum?: number | null;
    other_count?: number;
  } | null;
  themes?: StrengthThemeRow[];
}

export interface StrengthHistorySeries {
  theme: string;
  rank?: number | null;
  values: Array<number | null>;
}

export interface StrengthHistoryPayload {
  times: string[];
  start_time?: string;
  end_time?: string;
  series: StrengthHistorySeries[];
}

export interface CollectorState {
  enabled: boolean;
  interval: number;
}

export interface StockMark {
  code?: string;
  name?: string;
}

export interface ThemeConfigPayload {
  code?: string;
  name?: string;
  date?: string;
  editable_date?: string;
  editable?: boolean;
  config_version?: string;
  in_pool?: boolean;
  manual?: string[];
  exclude?: string[];
  assigned?: string[];
  assigned_weak?: string[];
  assigned_ths?: string[];
  assigned_children?: string[];
  concepts?: Array<{ name: string; heat: number }>;
  themes?: string[];
  enabled?: Record<string, boolean>;
  parent_map?: Record<string, string>;
  [key: string]: unknown;
}

export interface RoleItem {
  code?: string;
  name: string;
  board?: number | string;
  marked?: boolean;
}

export interface RoleLimits {
  leaders: number;
  mids?: number | null; // null/undefined 表示中军不限额
}

export interface ThemeRolesPayload {
  date?: string;
  editable_date?: string;
  editable?: boolean;
  theme?: string;
  overridden?: boolean;
  limits?: RoleLimits;
  leaders?: RoleItem[];
  mids?: RoleItem[];
  followers?: RoleItem[];
  strong?: RoleItem[];
  marked?: string[];
}

async function getJson<T>(apiBase: string, path: string, check: (value: T) => string | null) {
  const payload = await requestJson<T>(apiBase, path);
  const problem = check(payload);
  if (problem) throw new ApiError(problem);
  return payload;
}

export function fetchThemeRanking(apiBase: string, date: string) {
  return getJson<RankingPayload>(apiBase, `/api/theme-ranking?date=${encodeURIComponent(date)}`, (data) =>
    data && Array.isArray(data.ranking) ? null : '接口返回格式异常：缺少 ranking 数组',
  );
}

export function fetchLadder(apiBase: string, date: string) {
  return getJson<LadderPayload>(apiBase, `/api/ladder?date=${encodeURIComponent(date)}`, (data) =>
    data && Array.isArray(data.levels) ? null : '接口返回格式异常：缺少 levels 数组',
  );
}

export function fetchStrength(apiBase: string, date: string) {
  return getJson<StrengthPayload>(apiBase, `/api/theme-strength?date=${encodeURIComponent(date)}`, (data) =>
    data && Array.isArray(data.themes) ? null : '接口返回格式异常：缺少 themes 数组',
  );
}

export function fetchStrengthHistory(apiBase: string, date: string) {
  return getJson<StrengthHistoryPayload>(
    apiBase,
    `/api/theme-strength/history?date=${encodeURIComponent(date)}`,
    (data) =>
      data && Array.isArray(data.times) && Array.isArray(data.series)
        ? null
        : '接口返回格式异常：缺少 times/series',
  );
}

export async function fetchStockMarks(apiBase: string): Promise<StockMark[]> {
  const payload = await requestJson<{ marks?: StockMark[] }>(apiBase, '/api/stock-marks');
  return Array.isArray(payload?.marks) ? payload.marks : [];
}

export async function fetchCollectorState(apiBase: string): Promise<CollectorState> {
  const payload = await requestJson<{
    enabled?: boolean;
    interval?: number;
    collector?: { interval?: number };
  }>(apiBase, '/api/intraday-strength/state');
  const interval = Number(payload?.collector?.interval || payload?.interval || 60);
  return { enabled: Boolean(payload?.enabled), interval: interval >= 10 ? interval : 60 };
}

export async function fetchStockThemes(
  apiBase: string,
  query: { code?: string; name?: string },
): Promise<ThemeConfigPayload> {
  const suffix = query.code
    ? `?code=${encodeURIComponent(query.code)}`
    : `?name=${encodeURIComponent(query.name || '')}`;
  return requestJson<ThemeConfigPayload>(apiBase, `/api/stock-themes${suffix}`);
}

export async function fetchThemeRoles(
  apiBase: string,
  theme: string,
  date?: string,
): Promise<ThemeRolesPayload> {
  let query = `?theme=${encodeURIComponent(theme)}`;
  if (date) query += `&date=${encodeURIComponent(date)}`;
  return requestJson<ThemeRolesPayload>(apiBase, `/api/theme-roles${query}`);
}

export interface StockMarksIndex {
  byCode: Record<string, true>;
  byName: Record<string, true>;
}

export function indexStockMarks(marks: StockMark[]): StockMarksIndex {
  const byCode: Record<string, true> = {};
  const byName: Record<string, true> = {};
  marks.forEach((item) => {
    if (!item) return;
    if (item.code) byCode[String(item.code)] = true;
    if (item.name) byName[String(item.name)] = true;
  });
  return { byCode, byName };
}

export function isStockMarked(
  marks: StockMarksIndex,
  code?: string | null,
  name?: string | null,
): boolean {
  return Boolean(
    (code && marks.byCode[String(code)]) || (name && marks.byName[String(name)]),
  );
}
