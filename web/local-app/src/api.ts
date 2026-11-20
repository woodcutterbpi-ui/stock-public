export const DEFAULT_API_BASE = 'http://127.0.0.1:8000';
export const API_BASE_STORAGE_KEY = 'local_theme_api_base';
export const SESSION_TOKEN_STORAGE_KEY = 'local_theme_session_token';
export const USER_STORAGE_KEY = 'local_theme_user';

try {
  localStorage.removeItem('local_theme_admin_token');
} catch {
  /* ignore */
}

const DEV_PORTS = ['10095', '10096'];

function isDevServer(): boolean {
  return window.location.protocol === 'file:' || DEV_PORTS.includes(window.location.port);
}

function readSessionToken(): string {
  try {
    return localStorage.getItem(SESSION_TOKEN_STORAGE_KEY) || '';
  } catch {
    return '';
  }
}

export class ApiError extends Error {
  status: number;

  constructor(message: string, status = 0) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

export function resolveApiBase(): string {
  const fromQuery = new URLSearchParams(window.location.search).get('api');
  if (fromQuery && fromQuery.trim()) {
    const value = fromQuery.trim().replace(/\/+$/, '');
    try {
      localStorage.setItem(API_BASE_STORAGE_KEY, value);
    } catch {
      /* ignore */
    }
    return value;
  }
  let stored = '';
  try {
    stored = localStorage.getItem(API_BASE_STORAGE_KEY) || '';
  } catch {
    /* ignore */
  }
  // 生产部署（/local-app/）默认同源；vite dev/preview 默认远程后端。
  const fallback = isDevServer() ? DEFAULT_API_BASE : window.location.origin;
  let resolved = (stored || fallback).replace(/\/+$/, '');
  if (!isDevServer() && window.location.protocol === 'https:' && /^http:\/\//i.test(resolved)) {
    resolved = window.location.origin;
  }
  return resolved;
}

function readableDetail(body: unknown, status: number): string {
  const data = body as { detail?: unknown } | null;
  if (data && typeof data.detail === 'string') return data.detail;
  if (data && Array.isArray(data.detail)) {
    return data.detail
      .map((item) =>
        item && typeof item === 'object' && 'msg' in item
          ? String((item as { msg?: unknown }).msg ?? '')
          : JSON.stringify(item),
      )
      .join('；');
  }
  if (data && data.detail) return JSON.stringify(data.detail);
  if (status === 401) return '登录已过期，请重新登录。';
  if (status === 403) return '需要管理员权限。';
  if (status === 404) return '未找到对应日期或股票数据。';
  if (status === 409) return '数据已存在或存在冲突，请刷新后重试。';
  return `请求失败（HTTP ${status}）`;
}

function redirectToLogin(): void {
  try {
    localStorage.removeItem(SESSION_TOKEN_STORAGE_KEY);
    localStorage.removeItem(USER_STORAGE_KEY);
  } catch {
    /* ignore */
  }
  if (window.location.pathname.endsWith('/login.html')) return;
  const next = `index.html${window.location.hash || '#dashboard'}`;
  window.location.replace(`login.html?next=${encodeURIComponent(next)}`);
}

interface RequestOptions {
  method?: string;
  headers?: Record<string, string>;
  body?: string;
}

export async function requestJson<T>(
  apiBase: string,
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 20000);
  try {
    const sessionToken = readSessionToken();
    const response = await fetch(apiBase + path, {
      ...options,
      signal: controller.signal,
      headers: {
        Accept: 'application/json',
        ...(options.body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...(sessionToken ? { 'X-Session-Token': sessionToken } : {}),
        ...(options.headers || {}),
      },
    });
    const text = await response.text();
    let body: unknown = null;
    try {
      body = text ? JSON.parse(text) : null;
    } catch {
      /* ignore */
    }
    if (!response.ok) {
      if (response.status === 401) redirectToLogin();
      throw new ApiError(readableDetail(body, response.status), response.status);
    }
    return body as T;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new ApiError('请求超时（20 秒），请检查网络');
    }
    if (error instanceof TypeError) {
      throw new ApiError('无法连接数据接口（网络异常或跨域被拦截）');
    }
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

export function formatDate(value: string | null | undefined): string {
  const text = String(value || '');
  if (!/^\d{8}$/.test(text)) return text || '—';
  return `${text.slice(0, 4)}-${text.slice(4, 6)}-${text.slice(6, 8)}`;
}

export function parseAliases(text: string): string[] {
  const seen = new Set<string>();
  const result: string[] = [];
  text
    .split(/[,，、]/)
    .map((item) => item.trim())
    .forEach((item) => {
      if (!item) return;
      const key = item.toLowerCase();
      if (seen.has(key)) return;
      seen.add(key);
      result.push(item);
    });
  return result;
}

export function writeSummary(result: WriteResultLike): string {
  const parts: string[] = [];
  if (result.created_snapshot) parts.push(`新建版本 ${formatDate(result.created_snapshot)}`);
  if (result.updated_snapshots && result.updated_snapshots.length) {
    parts.push(`更新版本 ${result.updated_snapshots.map(formatDate).join('、')}`);
  }
  if (result.root_updated) parts.push('已同步根配置');
  return parts.length ? `${parts.join('；')}。` : '配置未变化。';
}

interface WriteResultLike {
  created_snapshot?: string | null;
  updated_snapshots?: string[];
  root_updated?: boolean;
}
