import { requestJson } from '../api';

export async function dashboardWrite<T>(
  apiBase: string,
  path: string,
  method: string,
  body?: unknown,
): Promise<T> {
  return requestJson<T>(apiBase, path, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}
