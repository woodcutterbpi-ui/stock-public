import { useCallback, useEffect, useState } from 'react';
import { requestJson, USER_STORAGE_KEY } from './api';

export interface SessionUser {
  id: number;
  username: string;
  is_admin: boolean;
  role?: 'admin' | 'member';
  is_active?: boolean;
}

export function readStoredUser(): SessionUser | null {
  try {
    const parsed = JSON.parse(localStorage.getItem(USER_STORAGE_KEY) || 'null');
    return parsed && typeof parsed === 'object' ? (parsed as SessionUser) : null;
  } catch {
    return null;
  }
}

export function useSessionUser(apiBase: string) {
  const [user, setUserState] = useState<SessionUser | null>(readStoredUser);
  const [loading, setLoading] = useState(true);

  const setUser = useCallback((next: SessionUser) => {
    setUserState(next);
    try {
      localStorage.setItem(USER_STORAGE_KEY, JSON.stringify(next));
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    requestJson<{ ok: boolean; user: SessionUser }>(apiBase, '/api/auth/me')
      .then((payload) => {
        if (cancelled || !payload?.user) return;
        setUser(payload.user);
      })
      .catch(() => {
        /* 401 已由 requestJson 跳转登录页 */
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [apiBase]);

  return { user, isAdmin: Boolean(user?.is_admin), loading, setUser };
}
