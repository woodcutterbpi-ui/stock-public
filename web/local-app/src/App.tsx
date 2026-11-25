import { useCallback, useEffect, useMemo, useState } from 'react';
import type { ComponentType } from 'react';
import { App as AntdApp, Button, Card, Tabs, Tag, Typography } from 'antd';
import {
  requestJson,
  resolveApiBase,
  formatDate,
  SESSION_TOKEN_STORAGE_KEY,
  USER_STORAGE_KEY,
} from './api';
import { SessionUser, useSessionUser } from './hooks';
import LimitTab from './LimitTab';
import ConceptExcludeTab from './ConceptExcludeTab';
import ConfigTab from './ConfigTab';
import OfficialSyncControls from './OfficialSyncControls';
import DashboardPage from './DashboardPage';
import WatchlistPage from './WatchlistPage';
import UserPage from './UserPage';
import DataSourcePage from './DataSourcePage';

// 私有运营页只在私有目录存在时挂载；public 仓库剔除 src/private 后 glob 为空。
const privatePages = import.meta.glob('./private/OpsPage.tsx', { eager: true });
const OpsPage = (
  privatePages['./private/OpsPage.tsx'] as
    | { default?: ComponentType<{ apiBase: string }> }
    | undefined
)?.default;

// 私有部署即官方配置的来源，题材配置页不展示「同步官方配置」；只有 public 构建需要。
const SHOW_OFFICIAL_SYNC = !OpsPage;

const PENDING_STORAGE_KEY = 'local_theme_pending_recompute';

type Route =
  | 'limit'
  | 'config'
  | 'exclude'
  | 'watchlist'
  | 'dashboard'
  | 'users'
  | 'datasource'
  | 'ops';

const NAV_SECTIONS: Array<{
  label: string;
  items: Array<{
    route?: Route;
    href: string;
    label: string;
    external?: boolean;
    adminOnly?: boolean;
  }>;
}> = [
  {
    label: '看板',
    items: [
      { href: '/#/pages/insight/insight', label: '数据观察', external: true },
      { route: 'dashboard', href: '#dashboard', label: '统计分析' },
      { route: 'watchlist', href: '#watchlist', label: '我的自选' },
    ],
  },
  {
    label: '管理',
    items: [
      { route: 'limit', href: '#limit', label: '配置管理', adminOnly: true },
      { route: 'datasource', href: '#datasource', label: '数据源配置', adminOnly: true },
      { route: 'users', href: '#users', label: '用户管理', adminOnly: true },
      ...(OpsPage
        ? [{ route: 'ops' as Route, href: '#ops', label: '运维统计', adminOnly: true }]
        : []),
    ],
  },
];

function NavDrawer({
  open,
  route,
  user,
  isAdmin,
  onClose,
}: {
  open: boolean;
  route: Route;
  user: SessionUser | null;
  isAdmin: boolean;
  onClose: () => void;
}) {
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    const previousOverflow = document.body.style.overflow;
    document.addEventListener('keydown', onKey);
    document.body.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('keydown', onKey);
      document.body.style.overflow = previousOverflow;
    };
  }, [open, onClose]);

  const logout = () => {
    let token = '';
    try {
      token = localStorage.getItem(SESSION_TOKEN_STORAGE_KEY) || '';
    } catch {
      /* ignore */
    }
    fetch(`${resolveApiBase()}/api/auth/logout`, {
      method: 'POST',
      headers: token ? { 'X-Session-Token': token } : {},
    })
      .catch(() => undefined)
      .finally(() => {
        try {
          localStorage.removeItem(SESSION_TOKEN_STORAGE_KEY);
          localStorage.removeItem(USER_STORAGE_KEY);
        } catch {
          /* ignore */
        }
        window.location.href = 'login.html';
      });
  };

  return (
    <>
      <div
        className={open ? 'nav-backdrop is-open' : 'nav-backdrop'}
        onClick={onClose}
        aria-hidden='true'
      />
      <aside
        className={open ? 'nav-drawer is-open' : 'nav-drawer'}
        aria-hidden={!open}
        aria-label='页面导航'
      >
        <div className='nav-drawer-head'>
          <button type='button' className='nav-drawer-close' onClick={onClose} aria-label='收起菜单'>
            ×
          </button>
        </div>
        <nav className='nav-drawer-body'>
          {NAV_SECTIONS.map((section) => {
            const items = section.items.filter((item) => !item.adminOnly || isAdmin);
            if (!items.length) return null;
            return (
              <div className='nav-section' key={section.label}>
                <span className='nav-section-label'>{section.label}</span>
                {items.map((item) => {
                  const active =
                    Boolean(item.route) &&
                    (route === item.route ||
                      (item.route === 'limit' && (route === 'config' || route === 'exclude')));
                  return (
                    <a
                      key={item.href}
                      className={active ? 'nav-item is-active' : 'nav-item'}
                      href={item.href}
                      onClick={onClose}
                      aria-current={active ? 'page' : undefined}
                    >
                      {item.label}
                      {item.external && <span className='nav-item-external'>↗</span>}
                    </a>
                  );
                })}
              </div>
            );
          })}
        </nav>
        {user && (
          <div className='nav-drawer-foot'>
            <span className='nav-user'>
              <i className='nav-user-dot' />
              {user.username || '已登录'}
            </span>
            <button type='button' className='nav-logout' onClick={logout}>
              退出登录
            </button>
          </div>
        )}
      </aside>
    </>
  );
}

function loadPending(): string[] {
  try {
    const dates = JSON.parse(sessionStorage.getItem(PENDING_STORAGE_KEY) || '[]');
    return (Array.isArray(dates) ? dates : []).filter((date) => /^\d{8}$/.test(String(date)));
  } catch {
    return [];
  }
}

function savePending(dates: string[]) {
  try {
    sessionStorage.setItem(PENDING_STORAGE_KEY, JSON.stringify(dates));
  } catch {
    /* ignore */
  }
}

type TabKey = 'limit' | 'config' | 'exclude';

function initialRoute(): Route {
  const parts = (window.location.hash || '').replace('#', '').split('/');
  const head = parts[0];
  if (head === 'watchlist') return 'watchlist';
  if (head === 'dashboard' || head === 'ranking' || head === 'strength' || head === 'ladder') {
    return 'dashboard';
  }
  if (head === 'config') return 'config';
  if (head === 'exclude') return 'exclude';
  if (head === 'limit') return 'limit';
  if (head === 'users') return 'users';
  if (head === 'datasource') return 'datasource';
  if (head === 'ops' && OpsPage) return 'ops';
  return 'dashboard';
}

export default function App() {
  const { message } = AntdApp.useApp();
  const apiBase = useMemo(resolveApiBase, []);
  const { user, isAdmin, loading: userLoading, setUser } = useSessionUser(apiBase);
  const [route, setRoute] = useState<Route>(initialRoute);
  const [navOpen, setNavOpen] = useState(false);
  const [pending, setPending] = useState<string[]>(loadPending);
  const [recomputing, setRecomputing] = useState(false);
  const [configReloadTick, setConfigReloadTick] = useState(0);

  useEffect(() => {
    const onHash = () => {
      setRoute(initialRoute());
      setNavOpen(false);
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  useEffect(() => {
    if (userLoading || route !== 'users' || isAdmin) return;
    try {
      history.replaceState(null, '', '#dashboard');
    } catch {
      /* ignore */
    }
    setRoute('dashboard');
  }, [isAdmin, route, userLoading]);

  useEffect(() => {
    if (userLoading || route !== 'datasource' || isAdmin) return;
    try {
      history.replaceState(null, '', '#dashboard');
    } catch {
      /* ignore */
    }
    setRoute('dashboard');
  }, [isAdmin, route, userLoading]);

  useEffect(() => {
    if (userLoading || route !== 'ops') return;
    if (isAdmin && OpsPage) return;
    try {
      history.replaceState(null, '', '#dashboard');
    } catch {
      /* ignore */
    }
    setRoute('dashboard');
  }, [isAdmin, route, userLoading]);

  useEffect(() => {
    if (userLoading || isAdmin) return;
    if (route !== 'limit' && route !== 'config' && route !== 'exclude') return;
    try {
      history.replaceState(null, '', '#dashboard');
    } catch {
      /* ignore */
    }
    setRoute('dashboard');
  }, [isAdmin, route, userLoading]);

  const changeTab = (key: string) => {
    const next: TabKey =
      key === 'config' ? 'config' : key === 'exclude' ? 'exclude' : 'limit';
    setRoute(next);
    try {
      history.replaceState(null, '', `#${next}`);
    } catch {
      /* ignore */
    }
  };

  const markRecompute = useCallback((dates: string[]) => {
    setPending((previous) => {
      const next = previous.slice();
      dates.forEach((date) => {
        const value = String(date || '');
        if (/^\d{8}$/.test(value) && !next.includes(value)) next.push(value);
      });
      if (next.length !== previous.length) savePending(next);
      return next;
    });
  }, []);

  const runRecompute = async () => {
    if (recomputing || !pending.length) return;
    const dates = pending.slice();
    const succeeded: string[] = [];
    const failed: string[] = [];
    const failures: string[] = [];
    setPending([]);
    savePending([]);
    setRecomputing(true);
    for (const date of dates) {
      try {
        await requestJson(apiBase, `/api/recompute-themes?date=${encodeURIComponent(date)}`, {
          method: 'POST',
        });
        succeeded.push(date);
      } catch (error) {
        failed.push(date);
        failures.push(`${formatDate(date)}（${error instanceof Error ? error.message : String(error)}）`);
      }
    }
    if (failed.length) {
      savePending(failed);
      setPending(failed);
    }
    setRecomputing(false);
    if (failures.length) {
      message.error(`重算失败：${failures.join('；')}。成功部分已保存。`, 8);
    } else if (succeeded.length) {
      message.success(`已重新计算题材归属：${succeeded.map(formatDate).join('、')}。`);
    }
  };

  return (
    <div className="admin-page">
      <button
        type="button"
        className={navOpen ? 'nav-toggle is-open' : 'nav-toggle'}
        onClick={() => setNavOpen((open) => !open)}
        aria-label="打开菜单"
        aria-expanded={navOpen}
      >
        <span />
        <span />
        <span />
      </button>
      <NavDrawer
        open={navOpen}
        route={route}
        user={user}
        isAdmin={isAdmin}
        onClose={() => setNavOpen(false)}
      />
      <div className="admin-page-inner">
        {route === 'users' && isAdmin ? (
          <UserPage
            apiBase={apiBase}
            currentUserId={user?.id}
            onSelfUpdated={setUser}
          />
        ) : route === 'dashboard' || (route === 'users' && !isAdmin) ? (
          <DashboardPage apiBase={apiBase} canEdit={isAdmin} />
        ) : route === 'watchlist' ? (
          <WatchlistPage apiBase={apiBase} canEdit={isAdmin} />
        ) : route === 'datasource' && isAdmin ? (
          <DataSourcePage apiBase={apiBase} canEdit={isAdmin} />
        ) : route === 'ops' && isAdmin && OpsPage ? (
          <OpsPage apiBase={apiBase} />
        ) : !isAdmin ? (
          <DashboardPage apiBase={apiBase} canEdit={false} />
        ) : (
          <>
            <header className="admin-hero">
              <div className="admin-hero-head">
                <div className="admin-brand">
                  <span className="admin-brand-mark">配</span>
                  <div>
                    <span className="admin-hero-title">配置管理</span>
                    <span className="admin-hero-sub">
                      涨停标的映射与题材配置 · Vite + React + antd 试点
                    </span>
                  </div>
                </div>
                <div className="admin-hero-actions">
                  <Tag className="admin-tech-tag" bordered={false}>
                    antd 5
                  </Tag>
                  {isAdmin && (
                    <>
                      {SHOW_OFFICIAL_SYNC && (
                        <OfficialSyncControls
                          apiBase={apiBase}
                          markRecompute={markRecompute}
                          onChanged={() => setConfigReloadTick((value) => value + 1)}
                        />
                      )}
                      <Button
                        className={pending.length ? 'admin-recompute is-pending' : 'admin-recompute'}
                        onClick={runRecompute}
                        disabled={recomputing || !pending.length}
                        loading={recomputing}
                        title={
                          pending.length
                            ? `待重算：${pending.map(formatDate).join('、')}`
                            : '没有待重算的交易日'
                        }
                      >
                        重新计算
                        {pending.length > 0 && (
                          <span className="admin-recompute-count">{pending.length}</span>
                        )}
                      </Button>
                    </>
                  )}
                </div>
              </div>
            </header>

            <Card size="small" className="admin-toolbar">
              <div className="admin-toolbar-row">
                <div className="admin-api">
                  <span className="admin-field-label">当前 API</span>
                  <Typography.Text code>{apiBase}</Typography.Text>
                  <span className="admin-hint">地址栏追加 ?api=http://IP:端口 可更换并记住</span>
                </div>
              </div>
            </Card>

            <Tabs
              className="admin-tabs"
              activeKey={route}
              onChange={changeTab}
              items={[
                {
                  key: 'limit',
                  label: '标的配置',
                  children: (
                    <LimitTab
                      apiBase={apiBase}
                      canEdit={isAdmin}
                      markRecompute={markRecompute}
                    />
                  ),
                },
                {
                  key: 'config',
                  label: '题材配置',
                  children: (
                    <ConfigTab
                      apiBase={apiBase}
                      canEdit={isAdmin}
                      reloadSignal={configReloadTick}
                      markRecompute={markRecompute}
                    />
                  ),
                },
                {
                  key: 'exclude',
                  label: '别名排除',
                  children: (
                    <ConceptExcludeTab
                      apiBase={apiBase}
                      canEdit={isAdmin}
                      markRecompute={markRecompute}
                    />
                  ),
                },
              ]}
            />
          </>
        )}
      </div>
    </div>
  );
}
