import Taro from '@tarojs/taro'
import type { CalendarResponse, DisplayMode, DisplayModeResponse } from '../types/calendar'
import type { InsightResponse } from '../types/insight'

/**
 * 开发环境走相对路径，由 Taro H5 devServer 代理到 FastAPI。
 * 生产环境可通过构建环境变量 TARO_APP_API_BASE 覆盖，例如：
 *   TARO_APP_API_BASE="https://api.example.com" npm run build:h5
 */
const RAW_API_BASE = process.env.TARO_APP_API_BASE || ''
const API_BASE = (RAW_API_BASE || '').trim().replace(/\/+$/, '')

interface ErrorBody {
  detail?: unknown
}

function requestErrorMessage(error: unknown): string {
  if (error instanceof Error && error.message) return error.message
  if (error && typeof error === 'object') {
    // Taro.request 失败时可能抛出 { errMsg: '...' } 而非 Error
    const errMsg = (error as { errMsg?: unknown }).errMsg
    if (typeof errMsg === 'string' && errMsg.trim()) return errMsg
  }
  return String(error)
}

function readableDetail(data: unknown, statusCode: number): string {
  if (typeof data === 'string' && data.trim()) return data
  if (data && typeof data === 'object') {
    const detail = (data as ErrorBody).detail
    if (typeof detail === 'string' && detail.trim()) return detail
    if (detail !== undefined) return JSON.stringify(detail)
  }
  return `接口返回 HTTP ${statusCode}`
}

async function requestApi(path: string): Promise<unknown> {
  const url = `${API_BASE}${path}`

  let response: Awaited<ReturnType<typeof Taro.request>>
  try {
    response = await Taro.request({
      url,
      method: 'GET',
      header: { Accept: 'application/json' },
      timeout: 15000
    })
  } catch (error) {
    const message = requestErrorMessage(error)
    throw new Error(`无法连接数据接口：${message || '网络异常'}`)
  }

  if (response.statusCode < 200 || response.statusCode >= 300) {
    throw new Error(readableDetail(response.data, response.statusCode))
  }

  return response.data
}

export async function fetchDisplayMode(): Promise<DisplayMode> {
  const data = (await requestApi('/api/display-mode')) as DisplayModeResponse
  if (!data || (data.mode !== 'calendar' && data.mode !== 'insight')) {
    throw new Error('接口返回格式异常：缺少展示模式')
  }
  return data.mode
}

export async function fetchCalendar(date?: string): Promise<CalendarResponse> {
  const path = date ? `/api/calendar?date=${encodeURIComponent(date)}` : '/api/calendar'
  const data = (await requestApi(path)) as CalendarResponse
  if (!data || !data.zhi_shen || !Array.isArray(data.zhi_shen.all)) {
    throw new Error('接口返回格式异常：缺少日历数据')
  }
  return data
}

export async function fetchInsight(date = 'latest'): Promise<InsightResponse> {
  const data = (await requestApi(`/api/insight?date=${encodeURIComponent(date)}`)) as InsightResponse
  if (!data || !Array.isArray(data.themes) || !Array.isArray(data.dates)) {
    throw new Error('接口返回格式异常：缺少洞察数据')
  }
  return data
}

export interface DataSourceLimits {
  page_refresh_ms?: number | null
  quote_poll_ms?: number | null
}

export interface DataSourceStatus {
  plan?: string | null
  plan_source?: string
  limits?: DataSourceLimits
}

export async function fetchDataSource(): Promise<DataSourceStatus> {
  const data = (await requestApi('/api/data-source')) as DataSourceStatus
  if (!data || typeof data !== 'object') {
    throw new Error('接口返回格式异常：缺少数据源配置')
  }
  return data
}
