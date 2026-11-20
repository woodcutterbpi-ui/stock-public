import { useEffect, useState } from 'react';
import { requestJson } from './api';

export interface DataSourceLimits {
  batch_interval_seconds?: number | null;
  price_interval_seconds?: number | null;
  quote_batch?: number | null;
  quote_cache_ttl?: number | null;
  series_cache_ttl?: number | null;
  intraday_cache_ttl?: number | null;
  page_refresh_ms?: number | null;
  quote_poll_ms?: number | null;
}

export interface DataSourceStatus {
  configured: boolean;
  plan: string | null;
  features: Record<string, boolean>;
  referral_url: string;
  promo_code: string;
  degraded: boolean | null;
  enabled: boolean;
  source: string;
  plan_source: string;
  key_origin: string;
  key_error: string | null;
  encryption_configured: boolean;
  limits: DataSourceLimits;
}

export type ResolvedLimits = Record<keyof DataSourceLimits, number>;

/** 前台节奏兜底：接口不可用时保持现状（页面 6s / 现价 3s）。 */
export const FALLBACK_LIMITS: ResolvedLimits = {
  batch_interval_seconds: 6,
  price_interval_seconds: 6,
  quote_batch: 100,
  quote_cache_ttl: 2,
  series_cache_ttl: 30,
  intraday_cache_ttl: 5,
  page_refresh_ms: 6000,
  quote_poll_ms: 3000,
};

const CACHE_TTL_MS = 60_000;
let cachedLimits: ResolvedLimits | null = null;
let cachedAt = 0;
let inflight: Promise<ResolvedLimits> | null = null;

function clampLimits(raw: DataSourceLimits | null | undefined): ResolvedLimits {
  const pick = (key: keyof DataSourceLimits, min: number): number => {
    const value = Number(raw?.[key]);
    return Number.isFinite(value) && value > 0 ? Math.max(min, value) : FALLBACK_LIMITS[key];
  };
  return {
    batch_interval_seconds: pick('batch_interval_seconds', 1),
    price_interval_seconds: pick('price_interval_seconds', 1),
    quote_batch: pick('quote_batch', 1),
    quote_cache_ttl: pick('quote_cache_ttl', 0),
    series_cache_ttl: pick('series_cache_ttl', 0),
    intraday_cache_ttl: pick('intraday_cache_ttl', 0),
    page_refresh_ms: pick('page_refresh_ms', 2000),
    quote_poll_ms: pick('quote_poll_ms', 1000),
  };
}

async function loadLimits(apiBase: string, force: boolean): Promise<ResolvedLimits> {
  const now = Date.now();
  if (!force && cachedLimits && now - cachedAt < CACHE_TTL_MS) return cachedLimits;
  if (inflight) return inflight;
  inflight = requestJson<{ limits?: DataSourceLimits }>(apiBase, '/api/data-source')
    .then((payload) => {
      cachedLimits = clampLimits(payload?.limits);
      cachedAt = Date.now();
      return cachedLimits;
    })
    .catch(() => {
      // fail-open：保持现有常量，不抛出，避免打断页面轮询。
      cachedLimits = cachedLimits || { ...FALLBACK_LIMITS };
      cachedAt = Date.now();
      return cachedLimits;
    })
    .finally(() => {
      inflight = null;
    });
  return inflight;
}

/** 读取前台节奏（页面刷新 / 现价轮询，毫秒），模块级缓存 60 秒。 */
export function useDataSourceLimits(apiBase: string): ResolvedLimits {
  const [limits, setLimits] = useState<ResolvedLimits>(() => clampLimits(cachedLimits));
  useEffect(() => {
    let cancelled = false;
    loadLimits(apiBase, false).then((next) => {
      if (!cancelled) setLimits(next);
    });
    return () => {
      cancelled = true;
    };
  }, [apiBase]);
  return limits;
}

/** 供非 React 模块（stock-chart.js）读取节奏；命中模块缓存时同步返回。 */
export async function fetchDataSourceLimits(apiBase: string): Promise<ResolvedLimits> {
  return loadLimits(apiBase, false);
}
