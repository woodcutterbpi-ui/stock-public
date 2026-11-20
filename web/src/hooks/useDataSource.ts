import { useEffect, useState } from 'react'
import { fetchDataSource } from '../services/api'

export interface ResolvedLimits {
  page_refresh_ms: number
  quote_poll_ms: number
  batch_interval_seconds: number
}

const FALLBACK: ResolvedLimits = {
  page_refresh_ms: 6000,
  quote_poll_ms: 3000,
  batch_interval_seconds: 6
}
const CACHE_TTL_MS = 60_000

let cached: ResolvedLimits | null = null
let cachedAt = 0
let inflight: Promise<ResolvedLimits> | null = null

function clamp(
  raw:
    | {
        page_refresh_ms?: number | null
        quote_poll_ms?: number | null
        batch_interval_seconds?: number | null
      }
    | undefined
): ResolvedLimits {
  const normalize = (value: number | null | undefined, min: number, fallback: number): number => {
    const num = Number(value)
    return Number.isFinite(num) && num > 0 ? Math.max(min, num) : fallback
  }
  return {
    page_refresh_ms: normalize(raw?.page_refresh_ms, 2000, FALLBACK.page_refresh_ms),
    quote_poll_ms: normalize(raw?.quote_poll_ms, 1000, FALLBACK.quote_poll_ms),
    batch_interval_seconds: normalize(
      raw?.batch_interval_seconds,
      1,
      FALLBACK.batch_interval_seconds
    )
  }
}

async function load(force: boolean): Promise<ResolvedLimits> {
  const now = Date.now()
  if (!force && cached && now - cachedAt < CACHE_TTL_MS) return cached
  if (inflight) return inflight
  inflight = fetchDataSource()
    .then((status) => {
      cached = clamp(status?.limits)
      cachedAt = Date.now()
      return cached
    })
    .catch(() => {
      // fail-open：接口抖动时保持现有节奏，不阻断页面。
      cached = cached || { ...FALLBACK }
      cachedAt = Date.now()
      return cached
    })
    .finally(() => {
      inflight = null
    })
  return inflight
}

/** 读取前台刷新节奏（毫秒），模块级缓存 60 秒，失败回退常量。 */
export function useDataSourceLimits(): ResolvedLimits {
  const [limits, setLimits] = useState<ResolvedLimits>(() => cached || { ...FALLBACK })
  useEffect(() => {
    let cancelled = false
    load(false).then((next) => {
      if (!cancelled) setLimits(next)
    })
    return () => {
      cancelled = true
    }
  }, [])
  return limits
}
