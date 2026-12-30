import { useCallback, useEffect, useRef, useState } from 'react';
import { App as AntdApp } from 'antd';
import { requestJson } from './api';
import {
  fetchLadder,
  fetchStockMarks,
  fetchStrength,
  fetchStrengthHistory,
  fetchThemeRanking,
  indexStockMarks,
  isStockMarked,
  validateDate,
  type CollectorState,
  type LadderPayload,
  type RankingPayload,
  type StockMarksIndex,
  type StrengthHistoryPayload,
  type StrengthPayload,
} from './dashboard';
import LadderTab from './dashboard/LadderTab';
import RankingTab, { type StockOpenHandler } from './dashboard/RankingTab';
import StrengthTab, { strengthViewMeta } from './dashboard/StrengthTab';
import DashboardContextMenu, { type ContextTarget } from './dashboard/ContextMenu';
import RoleEditorModal from './dashboard/RoleEditorModal';
import ThemeEditorModal from './dashboard/ThemeEditorModal';
import { dashboardWrite } from './dashboard/admin';
import { GroupPickerModal } from './WatchlistModals';
import { configureStockChart, stockChart } from './stock-chart-bridge';
import { useDataSourceLimits } from './useDataSource';
import {
  errorText,
  fetchWatchlist,
  groupCounts,
  inTradingSession,
  resolveStockSymbol,
  type WatchGroup,
  type WatchStock,
  type WatchlistData,
} from './watchlist';
import './dashboard.css';

const LATEST = 'latest';
const AUTO_TICK_MS = 1000;
const STG_INTERVALS = [30, 60, 90, 120, 150, 180, 210, 240, 270, 300];
const EMPTY_MARKS: StockMarksIndex = { byCode: {}, byName: {} };

type TabKey = 'ranking' | 'strength' | 'ladder';

interface DailyState<T> {
  data: T | null;
  loading: boolean;
  refreshing: boolean;
  error: string;
  requested: string | null;
  lastQuery: string;
  lastLoadedAt: number;
}

interface StrengthState {
  data: StrengthPayload | null;
  history: StrengthHistoryPayload | null;
  historyError: string;
  loading: boolean;
  refreshing: boolean;
  error: string;
  requested: string | null;
  lastQuery: string;
  lastLoadedAt: number;
}

function dailyState<T>(): DailyState<T> {
  return {
    data: null,
    loading: true,
    refreshing: false,
    error: '',
    requested: null,
    lastQuery: '最新',
    lastLoadedAt: 0,
  };
}

function strengthState(): StrengthState {
  return {
    ...dailyState<StrengthPayload>(),
    history: null,
    historyError: '',
  };
}

function sameQuery<T extends { date?: string }>(tab: DailyState<T>, query: string): boolean {
  if (!tab.data) return false;
  if (tab.requested === query) return true;
  return tab.requested === LATEST && tab.data.date === query;
}

function subtabFromHash(): TabKey {
  const parts = (window.location.hash || '').replace('#', '').split('/');
  const name = parts[0] === 'dashboard' ? parts[1] || '' : parts[0];
  return name === 'strength' || name === 'ladder' ? name : 'ranking';
}

interface FetchStatus {
  text: string;
  error: boolean;
}

interface WatchModalState {
  open: boolean;
  code: string;
  name: string;
  existing: WatchStock | null;
  groups: WatchGroup[];
  counts: Record<number, number>;
  selected: number[];
  busy: boolean;
  error: string;
}

export default function DashboardPage({
  apiBase,
  canEdit,
}: {
  apiBase: string;
  canEdit: boolean;
}) {
  const { message } = AntdApp.useApp();
  const { page_refresh_ms, batch_interval_seconds } = useDataSourceLimits(apiBase);
  const [activeTab, setActiveTab] = useState<TabKey>(subtabFromHash);
  const [dateInput, setDateInput] = useState('');
  const [inputError, setInputError] = useState('');
  const [ranking, setRanking] = useState<DailyState<RankingPayload>>(dailyState);
  const [ladder, setLadder] = useState<DailyState<LadderPayload>>(dailyState);
  const [strength, setStrength] = useState<StrengthState>(strengthState);
  const [childView, setChildView] = useState<string | null>(null);
  const [marks, setMarks] = useState<StockMarksIndex>(EMPTY_MARKS);
  const [collector, setCollector] = useState<CollectorState & { loading: boolean; busy: boolean }>({
    enabled: false,
    interval: 60,
    loading: true,
    busy: false,
  });
  const [chartHidden, setChartHidden] = useState<Record<string, boolean>>({});
  const [fetchStatus, setFetchStatus] = useState<FetchStatus | null>(null);
  const [fetching, setFetching] = useState(false);
  const [collecting, setCollecting] = useState(false);
  const [watchData, setWatchData] = useState<WatchlistData | null>(null);
  const [ctx, setCtx] = useState<ContextTarget | null>(null);
  const [watchModal, setWatchModal] = useState<WatchModalState | null>(null);
  const [themeTarget, setThemeTarget] = useState<{ code?: string; name?: string } | null>(null);
  const [themeOpen, setThemeOpen] = useState(false);
  const [roleTheme, setRoleTheme] = useState('');
  const [roleOpen, setRoleOpen] = useState(false);

  const rankingRef = useRef(ranking);
  rankingRef.current = ranking;
  const ladderRef = useRef(ladder);
  ladderRef.current = ladder;
  const strengthRef = useRef(strength);
  strengthRef.current = strength;
  const collectorRef = useRef(collector);
  collectorRef.current = collector;
  const dateInputRef = useRef(dateInput);
  dateInputRef.current = dateInput;
  const fetchingRef = useRef(fetching);
  fetchingRef.current = fetching;
  const collectingRef = useRef(collecting);
  collectingRef.current = collecting;
  const activeTabRef = useRef(activeTab);
  activeTabRef.current = activeTab;

  const latestResolved = useRef<string | null>(null);
  const rankingSeq = useRef(0);
  const ladderSeq = useRef(0);
  const strengthSeq = useRef(0);

  const currentQuery = useCallback((): string => {
    const text = dateInputRef.current.trim();
    if (!text) return LATEST;
    if (latestResolved.current && text === latestResolved.current) return LATEST;
    return text;
  }, []);

  const syncCollectorFromPayload = useCallback((payload: unknown) => {
    if (!payload) return;
    const record = payload as {
      enabled?: boolean;
      collector?: { interval?: number };
      collector_interval?: number;
    };
    setCollector((prev) => {
      const next = { ...prev };
      if (typeof record.enabled === 'boolean') {
        next.enabled = record.enabled;
        next.loading = false;
      }
      const interval = record.collector?.interval || record.collector_interval;
      if (interval) next.interval = Number(interval) || 60;
      return next;
    });
  }, []);

  const loadRanking = useCallback(
    async (date: string) => {
      if (date !== LATEST) {
        const invalid = validateDate(date);
        if (invalid) {
          setInputError(invalid);
          return;
        }
      }
      const query = date === LATEST ? LATEST : date;
      const seq = rankingSeq.current + 1;
      rankingSeq.current = seq;
      setInputError('');
      const previous = rankingRef.current;
      const hadData = Boolean(previous.data) && previous.requested === query;
      setRanking({
        ...previous,
        data: hadData ? previous.data : null,
        loading: !hadData,
        refreshing: hadData,
        error: '',
        requested: query,
        lastQuery: date === LATEST ? '最新' : date,
        lastLoadedAt: Date.now(),
      });
      if (previous.requested !== query) setChildView(null);
      try {
        const result = await fetchThemeRanking(apiBase, date);
        if (seq !== rankingSeq.current) return;
        setChildView((current) =>
          current && !(result.child_ranking && result.child_ranking[current]) ? null : current,
        );
        syncCollectorFromPayload(result);
        setRanking((current) => ({
          ...current,
          data: result,
          loading: false,
          refreshing: false,
          lastQuery: result.date || current.lastQuery,
          lastLoadedAt: Date.now(),
        }));
        if (result.date && date === LATEST) {
          latestResolved.current = result.date;
          setDateInput(result.date);
        }
      } catch (error) {
        if (seq !== rankingSeq.current) return;
        setRanking((current) => ({
          ...current,
          error: errorText(error),
          loading: false,
          refreshing: false,
          lastLoadedAt: Date.now(),
        }));
      }
    },
    [apiBase, syncCollectorFromPayload],
  );

  const loadLadder = useCallback(
    async (date: string) => {
      if (date !== LATEST) {
        const invalid = validateDate(date);
        if (invalid) {
          setInputError(invalid);
          return;
        }
      }
      const query = date === LATEST ? LATEST : date;
      const seq = ladderSeq.current + 1;
      ladderSeq.current = seq;
      setInputError('');
      const previous = ladderRef.current;
      const hadData = Boolean(previous.data) && previous.requested === query;
      setLadder({
        ...previous,
        data: hadData ? previous.data : null,
        loading: !hadData,
        refreshing: hadData,
        error: '',
        requested: query,
        lastQuery: date === LATEST ? '最新' : date,
        lastLoadedAt: Date.now(),
      });
      try {
        const result = await fetchLadder(apiBase, date);
        if (seq !== ladderSeq.current) return;
        syncCollectorFromPayload(result);
        setLadder((current) => ({
          ...current,
          data: result,
          loading: false,
          refreshing: false,
          lastQuery: result.date || current.lastQuery,
          lastLoadedAt: Date.now(),
        }));
        if (result.date && date === LATEST) {
          latestResolved.current = result.date;
          setDateInput(result.date);
        }
      } catch (error) {
        if (seq !== ladderSeq.current) return;
        setLadder((current) => ({
          ...current,
          error: errorText(error),
          loading: false,
          refreshing: false,
          lastLoadedAt: Date.now(),
        }));
      }
    },
    [apiBase, syncCollectorFromPayload],
  );

  const loadStrength = useCallback(
    async (date: string) => {
      if (date !== LATEST) {
        const invalid = validateDate(date);
        if (invalid) {
          setInputError(invalid);
          return;
        }
      }
      if (strengthRef.current.refreshing) return;
      const seq = strengthSeq.current + 1;
      strengthSeq.current = seq;
      const previous = strengthRef.current;
      const hadData = Boolean(previous.data);
      setStrength({
        ...previous,
        error: '',
        historyError: '',
        requested: date === LATEST ? LATEST : date,
        lastQuery: date === LATEST ? '最新' : date,
        loading: !hadData,
        refreshing: hadData,
        lastLoadedAt: Date.now(),
      });

      const historyRequest = fetchStrengthHistory(apiBase, date).catch((error) => {
        if (seq === strengthSeq.current) {
          setStrength((current) => ({ ...current, historyError: errorText(error) }));
        }
        return null;
      });

      try {
        const [result, history] = await Promise.all([
          fetchStrength(apiBase, date),
          historyRequest,
        ]);
        if (seq !== strengthSeq.current) return;
        syncCollectorFromPayload(result);
        setStrength((current) => ({
          ...current,
          data: result,
          history: history || current.history,
          loading: false,
          refreshing: false,
          lastQuery: date === LATEST && result.date ? result.date : current.lastQuery,
          lastLoadedAt: Date.now(),
        }));
        if (result.date && date === LATEST) latestResolved.current = result.date;
      } catch (error) {
        if (seq !== strengthSeq.current) return;
        setStrength((current) => ({
          ...current,
          error: errorText(error),
          loading: false,
          refreshing: false,
          lastLoadedAt: Date.now(),
        }));
      }
    },
    [apiBase, syncCollectorFromPayload],
  );

  const loadActive = useCallback(
    (date: string) => {
      if (activeTabRef.current === 'ladder') void loadLadder(date);
      else if (activeTabRef.current === 'strength') void loadStrength(LATEST);
      else void loadRanking(date);
    },
    [loadLadder, loadRanking, loadStrength],
  );

  const activateTab = useCallback((name: TabKey, updateHash: boolean) => {
    setCtx(null);
    setActiveTab(name);
    if (updateHash) {
      try {
        history.replaceState(null, '', `#dashboard/${name}`);
      } catch {
        /* ignore */
      }
    }
  }, []);

  const invalidateTabs = useCallback(() => {
    rankingSeq.current += 1;
    ladderSeq.current += 1;
    setRanking((current) => ({
      ...current,
      data: null,
      loading: true,
      refreshing: false,
      error: '',
      requested: null,
      lastQuery: '最新',
      lastLoadedAt: 0,
    }));
    setLadder((current) => ({
      ...current,
      data: null,
      loading: true,
      refreshing: false,
      error: '',
      requested: null,
      lastQuery: '最新',
      lastLoadedAt: 0,
    }));
    setChildView(null);
  }, []);

  const reloadMarks = useCallback(async () => {
    try {
      const list = await fetchStockMarks(apiBase);
      setMarks(indexStockMarks(list));
    } catch {
      /* stars degrade gracefully */
    }
  }, [apiBase]);

  const reloadWatchlist = useCallback(async (): Promise<WatchlistData | null> => {
    try {
      const payload = await fetchWatchlist(apiBase);
      setWatchData(payload);
      return payload;
    } catch {
      return null;
    }
  }, [apiBase]);

  const findWatchStock = useCallback(
    (code?: string | null, name?: string | null): WatchStock | null => {
      const stocks = watchData?.stocks || [];
      return (
        (code ? stocks.find((stock) => stock.code === code) : undefined) ||
        (name ? stocks.find((stock) => stock.name === name) : undefined) ||
        null
      );
    },
    [watchData],
  );

  const applyCollectorState = useCallback((next: { enabled?: boolean; interval?: number } | null) => {
    if (!next) return;
    const enabled = typeof next.enabled === 'boolean' ? next.enabled : collectorRef.current.enabled;
    const interval = next.interval !== undefined ? Number(next.interval) || 60 : collectorRef.current.interval;
    setCollector((prev) => ({ ...prev, enabled, interval, loading: false }));
    setStrength((current) => {
      if (!current.data) return current;
      let status = current.data.status;
      if (!enabled) status = 'disabled';
      else if (status === 'disabled') status = current.data.snapshot_ts ? 'stale' : 'empty';
      const collectorInfo = { ...current.data.collector, enabled, interval };
      return {
        ...current,
        data: { ...current.data, enabled, status, collector: collectorInfo },
      };
    });
  }, []);

  const loadCollectorState = useCallback(async () => {
    try {
      const payload = await requestJson<{ enabled?: boolean; interval?: number; collector?: { interval?: number } }>(
        apiBase,
        '/api/intraday-strength/state',
      );
      const interval = Number(payload?.collector?.interval || payload?.interval || 60);
      applyCollectorState({
        enabled: Boolean(payload?.enabled),
        interval: interval >= 10 ? interval : 60,
      });
    } catch {
      setCollector((prev) => ({ ...prev, loading: false }));
    }
  }, [apiBase, applyCollectorState]);

  const putStrengthState = useCallback(
    async (body: Record<string, unknown>) =>
      requestJson<{ enabled?: boolean; interval?: number }>(
        apiBase,
        '/api/intraday-strength/state',
        {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        },
      ),
    [apiBase],
  );

  const handleCollectorControl = useCallback(
    async (kind: 'enabled' | 'interval', value: boolean | number) => {
      if (collectorRef.current.busy) return;
      const optimisticEnabled =
        kind === 'enabled' ? Boolean(value) : collectorRef.current.enabled;
      const optimisticInterval =
        kind === 'interval' ? Number(value) || 60 : collectorRef.current.interval;
      setCollector((prev) => ({
        ...prev,
        busy: true,
        enabled: optimisticEnabled,
        interval: optimisticInterval,
      }));
      setStrength((current) => {
        if (!current.data) return current;
        const data = { ...current.data, enabled: optimisticEnabled };
        if (!optimisticEnabled) data.status = 'disabled';
        data.collector = { ...data.collector, interval: optimisticInterval };
        return { ...current, data };
      });
      const body = kind === 'enabled' ? { enabled: value } : { interval: value };
      try {
        const next = await putStrengthState(body);
        const enabled =
          typeof next?.enabled === 'boolean' ? next.enabled : optimisticEnabled;
        const interval = next?.interval !== undefined ? Number(next.interval) || 60 : optimisticInterval;
        applyCollectorState({ enabled, interval });
        setFetchStatus({
          text:
            kind === 'enabled'
              ? enabled
                ? '已开启盘中采集，快照将在 15 秒内开始写入。'
                : '已关闭盘中采集。'
              : `采集周期已设为 ${interval} 秒。`,
          error: false,
        });
      } catch (error) {
        setFetchStatus({ text: `设置失败：${errorText(error)}`, error: true });
        void loadCollectorState();
      } finally {
        setCollector((prev) => ({ ...prev, busy: false }));
      }
    },
    [applyCollectorState, loadCollectorState, putStrengthState],
  );

  const toggleTheme = useCallback((theme: string) => {
    setChartHidden((prev) => {
      const series = (strengthRef.current.history?.series || []).find((item) => item.theme === theme);
      const rankVisible =
        series?.rank !== null && series?.rank !== undefined && Number(series.rank) <= 5;
      const explicit = prev[theme];
      const effective = explicit !== undefined ? Boolean(explicit) : !rankVisible;
      return { ...prev, [theme]: !effective };
    });
  }, []);

  const openStock = useCallback<StockOpenHandler>((code, name) => {
    const api = stockChart();
    if (!api) return;
    if (code) api.open(String(code), name || undefined);
    else if (name) api.openByName(String(name));
  }, []);

  const refreshActiveView = useCallback(() => {
    loadActive(activeTabRef.current === 'strength' ? LATEST : currentQuery());
  }, [currentQuery, loadActive]);

  const handleStockContextMenu = (event: React.MouseEvent<HTMLDivElement>) => {
    const node = event.target as HTMLElement;
    if (!node || !node.closest) return;
    if (node.closest('.dash-ctx, .ant-modal, input, textarea, select, [contenteditable="true"]')) {
      return;
    }
    let code = '';
    let name = '';
    const tag = node.closest('[data-stock-name]') as HTMLElement | null;
    if (tag) {
      code = tag.getAttribute('data-stock-code') || '';
      name = tag.getAttribute('data-stock-name') || '';
    } else {
      const card = node.closest('.ladder-stock') as HTMLElement | null;
      if (card) {
        code = card.getAttribute('data-code') || '';
        name = card.getAttribute('data-name') || '';
      }
    }
    if (!code && !name) {
      setCtx(null);
      return;
    }
    event.preventDefault();
    const existing = findWatchStock(code, name);
    setCtx({
      x: event.clientX,
      y: event.clientY,
      code: existing?.code || code,
      name: existing?.name || name,
    });
  };

  const ctxExisting = ctx ? findWatchStock(ctx.code, ctx.name) : null;

  const resolveTargetCode = async (target: { code?: string; name?: string }): Promise<string> => {
    if (target.code) return target.code;
    if (!target.name) throw new Error('缺少标的名称');
    const symbol = await resolveStockSymbol(apiBase, target.name);
    return symbol.code;
  };

  const handleCtxChart = () => {
    if (!ctx) return;
    if (ctx.code) stockChart()?.open(ctx.code, ctx.name || undefined);
    else if (ctx.name) stockChart()?.openByName(ctx.name);
  };

  const handleCtxThemes = () => {
    if (!ctx) return;
    setThemeTarget({ code: ctx.code, name: ctx.name });
    setThemeOpen(true);
  };

  const handleCtxMark = async () => {
    if (!ctx) return;
    try {
      const code = await resolveTargetCode(ctx);
      const marked = !isStockMarked(marks, code, ctx.name);
      await dashboardWrite(apiBase, '/api/stock-marks', 'PUT', {
        code,
        name: ctx.name || '',
        marked,
      });
      await reloadMarks();
      message.success(
        marked ? `已标注：${ctx.name || code}` : `已取消标注：${ctx.name || code}`,
      );
    } catch (error) {
      message.error(errorText(error));
    }
  };

  const handleCtxQuickAdd = async (groupId: number) => {
    if (!ctx || !watchData) return;
    const group = watchData.groups.find((item) => Number(item.id) === groupId);
    if (!group) {
      message.error('分组不存在，请刷新后重试');
      return;
    }
    const existing = findWatchStock(ctx.code, ctx.name);
    const label = existing?.name || ctx.name || ctx.code;
    if (existing && (existing.group_ids || []).map(Number).includes(groupId)) {
      message.info(`「${label}」已在「${group.name}」分组`);
      return;
    }
    const body: Record<string, unknown> = {
      group_ids: existing
        ? [...(existing.group_ids || []).map(Number), groupId]
        : [groupId],
    };
    if (existing) {
      body.code = existing.code;
      body.name = existing.name;
    } else if (ctx.code) {
      body.code = ctx.code;
    } else {
      body.name = ctx.name;
    }
    try {
      await dashboardWrite(apiBase, '/api/watchlist/stocks', 'POST', body);
      await reloadWatchlist();
      message.success(`已加入「${group.name}」：${label}`);
    } catch (error) {
      message.error(`加入分组失败：${errorText(error)}`);
    }
  };

  const handleCtxEdit = async () => {
    if (!ctx) return;
    const fallback = { code: ctx.code, name: ctx.name };
    try {
      const data = await fetchWatchlist(apiBase);
      setWatchData(data);
      const existing =
        (fallback.code
          ? data.stocks.find((stock) => stock.code === fallback.code)
          : undefined) ||
        (fallback.name
          ? data.stocks.find((stock) => stock.name === fallback.name)
          : undefined) ||
        null;
      const selected = existing
        ? (existing.group_ids || []).map(Number)
        : data.default_group_id
          ? [data.default_group_id]
          : [];
      setWatchModal({
        open: true,
        code: existing?.code || fallback.code || '',
        name: existing?.name || fallback.name || '',
        existing,
        groups: data.groups,
        counts: groupCounts(data),
        selected,
        busy: false,
        error: '',
      });
    } catch (error) {
      message.error(`读取自选失败：${errorText(error)}`);
    }
  };

  const handleCtxRemove = async () => {
    if (!ctx) return;
    const existing = findWatchStock(ctx.code, ctx.name);
    if (!existing) {
      message.warning('该标的已不在自选中');
      return;
    }
    try {
      await dashboardWrite(
        apiBase,
        `/api/watchlist/stocks/${encodeURIComponent(existing.code)}`,
        'DELETE',
      );
      await reloadWatchlist();
      message.success(`已移出自选：${existing.name || existing.code}`);
    } catch (error) {
      message.error(`移除失败：${errorText(error)}`);
    }
  };

  const retryActive = useCallback(() => {
    loadActive(activeTabRef.current === 'strength' ? LATEST : currentQuery());
  }, [currentQuery, loadActive]);

  const handleRefresh = useCallback(() => {
    if (fetchingRef.current) return;
    const tab = activeTabRef.current;
    const current = tab === 'ladder' ? ladderRef.current : tab === 'strength' ? strengthRef.current : rankingRef.current;
    if (current.loading) return;
    loadActive(tab === 'strength' ? LATEST : currentQuery());
  }, [currentQuery, loadActive]);

  const waitForRefresh = useCallback(
    async (jobId: number | string) => {
      const poll = (attempts: number): Promise<{ date?: string }> =>
        requestJson<{ job?: { id?: number | string; status?: string; error?: string; date?: string } }>(
          apiBase,
          '/api/refresh-data',
        ).then((payload) => {
          const job = payload && payload.job;
          if (!job || !job.id) throw new Error('接口返回格式异常：缺少任务信息');
          if (String(job.id) !== String(jobId)) throw new Error('任务状态已丢失（服务可能已重启）');
          if (job.status === 'done') return job;
          if (job.status === 'error') throw new Error(job.error || '数据获取失败');
          if (job.status === 'idle') throw new Error('任务状态异常：服务端已重置');
          if (attempts >= 300) throw new Error('获取超时（约 10 分钟），后台任务可能仍在运行');
          return new Promise((resolve) => setTimeout(resolve, 2000)).then(() => poll(attempts + 1));
        });
      return poll(1);
    },
    [apiBase],
  );

  const handleFetchData = useCallback(async () => {
    if (fetchingRef.current) return;
    const requested = currentQuery();
    if (requested !== LATEST) {
      const invalid = validateDate(requested);
      if (invalid) {
        setInputError(invalid);
        return;
      }
    }
    setFetching(true);
    setFetchStatus({ text: '正在提交获取任务…', error: false });
    try {
      const payload = await requestJson<{
        job?: { id?: number | string; status?: string; error?: string; date?: string };
      }>(apiBase, `/api/refresh-data?date=${encodeURIComponent(requested)}`, { method: 'POST' });
      const job = payload && payload.job;
      if (!job || !job.id) throw new Error('接口返回格式异常：缺少任务信息');
      setFetchStatus({ text: `后台获取中（任务 ${job.id}）…`, error: false });
      const done = await waitForRefresh(job.id);
      const target = done.date || requested;
      setFetchStatus({ text: `获取完成：${target}，正在刷新当前视图…`, error: false });
      setFetching(false);
      invalidateTabs();
      setDateInput(target);
      if (requested === LATEST) latestResolved.current = target;
      loadActive(requested === LATEST ? LATEST : target);
    } catch (error) {
      setFetchStatus({ text: `获取失败：${errorText(error)}`, error: true });
    } finally {
      setFetching(false);
    }
  }, [apiBase, currentQuery, invalidateTabs, loadActive, waitForRefresh]);

  const collectIntraday = useCallback(async () => {
    if (collectingRef.current || fetchingRef.current) return;
    const current = strengthRef.current;
    const previousTs = current.data?.snapshot_ts || null;
    const previousAge = current.data?.age_seconds ?? null;
    setCollecting(true);
    setFetchStatus({ text: '已提交采集请求，等待快照写入…', error: false });
    const waitForSnapshot = async (tries: number): Promise<StrengthPayload | null> => {
      if (tries <= 0) return null;
      try {
        const payload = await fetchStrength(apiBase, LATEST);
        if (payload && payload.snapshot_ts) {
          const age = payload.age_seconds;
          if (
            !previousTs ||
            payload.snapshot_ts !== previousTs ||
            (age !== null &&
              age !== undefined &&
              Number.isFinite(Number(age)) &&
              (previousAge === null || Number(age) + 1 < previousAge))
          ) {
            return payload;
          }
        }
      } catch {
        /* retry */
      }
      await new Promise((resolve) => setTimeout(resolve, 3000));
      return waitForSnapshot(tries - 1);
    };
    try {
      await requestJson<unknown>(apiBase, '/api/intraday-strength/collect', { method: 'POST' });
      const payload = await waitForSnapshot(10);
      setFetchStatus({
        text: payload
          ? `采集完成：快照 ${payload.snapshot_time || '—'}`
          : '采集请求已提交，快照可能稍后写入',
        error: false,
      });
      loadActive(activeTabRef.current === 'strength' ? LATEST : currentQuery());
    } catch (error) {
      setFetchStatus({ text: `采集失败：${errorText(error)}`, error: true });
    } finally {
      setCollecting(false);
    }
  }, [apiBase, currentQuery, loadActive]);

  const toggleWatchGroup = (groupId: number) => {
    setWatchModal((prev) =>
      prev
        ? {
            ...prev,
            selected: prev.selected.includes(groupId)
              ? prev.selected.filter((value) => value !== groupId)
              : [...prev.selected, groupId],
          }
        : prev,
    );
  };

  const createWatchGroup = async (name: string): Promise<boolean> => {
    if (!watchModal) return false;
    setWatchModal((prev) => (prev ? { ...prev, busy: true, error: '' } : prev));
    try {
      const payload = await dashboardWrite<{ group?: { id?: number } }>(
        apiBase,
        '/api/watchlist/groups',
        'POST',
        { name },
      );
      const data = await fetchWatchlist(apiBase);
      setWatchData(data);
      const createdId = payload?.group?.id ? Number(payload.group.id) : 0;
      setWatchModal((prev) =>
        prev
          ? {
              ...prev,
              groups: data.groups,
              counts: groupCounts(data),
              selected:
                createdId > 0 && !prev.selected.includes(createdId)
                  ? [...prev.selected, createdId]
                  : prev.selected,
              busy: false,
            }
          : prev,
      );
      message.success(`已新建分组：${name}`);
      return true;
    } catch (error) {
      setWatchModal((prev) =>
        prev ? { ...prev, busy: false, error: errorText(error) } : prev,
      );
      return false;
    }
  };

  const saveWatchModal = async () => {
    if (!watchModal || watchModal.busy) return;
    if (!watchModal.code && !watchModal.name) return;
    const body: Record<string, unknown> = {
      group_ids: watchModal.selected.filter((value) => value > 0),
    };
    if (watchModal.code) body.code = watchModal.code;
    else body.name = watchModal.name;
    setWatchModal((prev) => (prev ? { ...prev, busy: true, error: '' } : prev));
    try {
      await dashboardWrite(apiBase, '/api/watchlist/stocks', 'POST', body);
      await reloadWatchlist();
      message.success(`已保存自选：${watchModal.name || watchModal.code}`);
      setWatchModal(null);
    } catch (error) {
      setWatchModal((prev) =>
        prev ? { ...prev, busy: false, error: errorText(error) } : prev,
      );
    }
  };

  const tickRef = useRef<() => void>(() => {});
  tickRef.current = () => {
    if (document.hidden || fetchingRef.current || collectingRef.current) return;
    if (!inTradingSession()) return;
    const tab = activeTabRef.current;
    let wait = page_refresh_ms;
    if (tab === 'strength') {
      if (!collectorRef.current.enabled || collectorRef.current.loading) return;
      wait = Math.max(10, Number(collectorRef.current.interval) || 60) * 1000 + 2500;
    }
    if (!wait) return;
    const current = tab === 'ladder' ? ladderRef.current : tab === 'strength' ? strengthRef.current : rankingRef.current;
    if (current.requested !== LATEST) return;
    if (current.loading || current.refreshing || collectorRef.current.busy) return;
    if (Date.now() - (current.lastLoadedAt || 0) < wait) return;
    if (tab === 'strength') void loadStrength(LATEST);
    else loadActive(LATEST);
  };

  useEffect(() => {
    configureStockChart(apiBase);
    void loadCollectorState();
    void reloadMarks();
    void reloadWatchlist();
  }, [apiBase, loadCollectorState, reloadMarks, reloadWatchlist]);

  useEffect(() => {
    const timer = setInterval(() => tickRef.current(), AUTO_TICK_MS);
    const onVisible = () => {
      if (!document.hidden) tickRef.current();
    };
    const onHash = () => setActiveTab(subtabFromHash());
    document.addEventListener('visibilitychange', onVisible);
    window.addEventListener('hashchange', onHash);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisible);
      window.removeEventListener('hashchange', onHash);
    };
  }, []);

  useEffect(() => {
    const query = activeTab === 'strength' ? LATEST : currentQuery();
    const tab =
      activeTab === 'ladder' ? ladderRef.current : activeTab === 'strength' ? strengthRef.current : rankingRef.current;
    if (sameQuery(tab, query)) return;
    if (activeTab === 'ladder') void loadLadder(query);
    else if (activeTab === 'strength') void loadStrength(LATEST);
    else void loadRanking(query);
  }, [activeTab, currentQuery, loadLadder, loadRanking, loadStrength]);

  const activeDaily = activeTab === 'ladder' ? ladder : activeTab === 'strength' ? strength : ranking;
  const heroSubtitle =
    activeTab === 'ladder'
      ? '按连板高度分层 · 断板多板单列 · 晋级率统计'
      : activeTab === 'strength'
        ? '盘中快照 · 资金进攻强度排序 · 按采集周期自动刷新'
        : '以题材为行 · 拆解龙头、中军与其他';

  let heroChip = 'A股';
  if (activeDaily.loading) heroChip = '数据加载中';
  else if (activeDaily.error) heroChip = '加载失败';
  else if (activeTab === 'ladder') {
    heroChip = ladder.data
      ? `A股 · ${ladder.data.total} 股 · 最高 ${ladder.data.max_board} 板`
      : 'A股';
  } else if (activeTab === 'strength') {
    heroChip =
      strength.data && strength.data.market
        ? `A股 · 涨停 ${strength.data.market.limit_up} · ${strength.data.snapshot_time || '—'}`
        : 'A股 · 暂无快照';
  } else {
    heroChip = `A股 · ${ranking.data ? ranking.data.ranking.length : 0} 行`;
  }

  const metaCount =
    activeTab === 'ladder'
      ? `${ladder.data?.total || 0} 股`
      : activeTab === 'strength'
        ? `${strength.data?.themes?.length || 0} 题材`
        : `${ranking.data?.ranking.length || 0} 行`;

  const pageSeconds = Math.max(1, Math.round(page_refresh_ms / 1000));
  const batchSeconds = Math.max(1, Math.round(batch_interval_seconds));

  let sourceContent: JSX.Element;
  if (activeTab === 'ladder') {
    let note = `数据来源 收盘批次${ladder.data ? ` ${ladder.data.config_version || '—'}` : ''} · 后台每 ${batchSeconds} 秒更新批次 · 页面每 ${pageSeconds} 秒刷新（交易时段）`;
    if (ladder.data && ladder.error) note += ` · 刷新失败：${ladder.error}`;
    sourceContent = (
      <>
        <span className="source-badge">收盘数据</span>
        <span className="source-note">{note}</span>
      </>
    );
  } else if (activeTab === 'ranking') {
    let note = `数据来源 ${ranking.data?.source || 'MySQL'} · 后台每 ${batchSeconds} 秒更新批次 · 页面每 ${pageSeconds} 秒刷新（交易时段）`;
    if (ranking.data && ranking.error) note += ` · 刷新失败：${ranking.error}`;
    sourceContent = (
      <>
        <span className="source-badge">收盘数据</span>
        <span className="source-note">{note}</span>
      </>
    );
  } else {
    const meta = strengthViewMeta(strength.data);
    let note = meta.note;
    if (strength.error) note += ` · 刷新失败：${strength.error}`;
    sourceContent = (
      <>
        <span className={`stg-status stg-status--${meta.cls}`}>{meta.text}</span>
        <span className="source-note">{note}</span>
      </>
    );
  }

  const collectorBusy = collector.busy;
  const showCollect = activeTab === 'strength' && !collector.enabled;

  return (
    <div className="dash-page" onContextMenu={canEdit ? handleStockContextMenu : undefined}>
      <div className="page-inner">
        <div className="hero">
          <div className="hero-head">
            <div className="brand">
              <div className="brand-mark">榜</div>
              <div className="brand-text">
                <span className="hero-title">统计分析</span>
                <span className="hero-subtitle">{heroSubtitle}</span>
              </div>
            </div>
            <div className="hero-actions">
              <span className="hero-chip">{heroChip}</span>
            </div>
          </div>

          <div className="toolbar" hidden={activeTab === 'strength'}>
            <div className="date-field">
              <input
                className={`date-input${inputError ? ' is-invalid' : ''}`}
                type="text"
                maxLength={8}
                placeholder="自动加载最新交易日"
                autoComplete="off"
                value={dateInput}
                onChange={(event) => {
                  const next = event.target.value.replace(/\D/g, '').slice(0, 8);
                  setDateInput(next);
                  if (inputError) setInputError(validateDate(next) || '');
                }}
                onBlur={() => {
                  const invalid = validateDate(dateInputRef.current.trim());
                  if (invalid && invalid !== inputError) setInputError(invalid);
                }}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') handleRefresh();
                }}
              />
            </div>
            <button className="refresh-btn" type="button" onClick={handleRefresh} disabled={fetching}>
              刷新数据
            </button>
            {canEdit && (
              <button
                className="refresh-btn refresh-btn--ghost"
                type="button"
                onClick={() => void handleFetchData()}
                disabled={fetching}
              >
                获取数据
              </button>
            )}
          </div>

          {fetchStatus && (
            <div className={fetchStatus.error ? 'fetch-status is-error' : 'fetch-status'} role="status">
              {fetchStatus.text}
            </div>
          )}

          {inputError && <span className="field-error">{inputError}</span>}

          <div className="meta-row">
            <div className="meta-item">
              <span className="meta-label">查询日期</span>
              <span className="meta-value">{activeDaily.lastQuery || '—'}</span>
            </div>
            <div className="meta-item">
              <span className="meta-label">数据日期</span>
              <span className="meta-value">{activeDaily.data?.date || '—'}</span>
            </div>
            <div className="meta-item">
              <span className="meta-label">记录</span>
              <span className="meta-value">{activeDaily.loading ? '加载中' : activeDaily.data ? metaCount : '—'}</span>
            </div>
            <div className="meta-item meta-hint">
              <span className="meta-label">提示</span>
              <span className="meta-value">角色列可左右滑动</span>
            </div>
          </div>
        </div>

        <div className="view-header">
          <div className="view-tabs" role="tablist" aria-label="视图切换">
            {(
              [
                ['ranking', '题材排名'],
                ['strength', '题材强度'],
                ['ladder', '连板天梯'],
              ] as Array<[TabKey, string]>
            ).map(([key, label]) => (
              <button
                key={key}
                className={activeTab === key ? 'view-tab is-active' : 'view-tab'}
                type="button"
                role="tab"
                aria-selected={activeTab === key}
                onClick={() => activateTab(key, true)}
              >
                {label}
              </button>
            ))}
          </div>
          <div className="view-tools">
            <div className="view-source">{sourceContent}</div>
            {canEdit && (
              <div className="view-collect" hidden={activeTab !== 'strength'}>
                {activeTab === 'strength' && (
                  <>
                    <label className="stg-switch">
                      <input
                        type="checkbox"
                        checked={collector.enabled}
                        disabled={collectorBusy}
                        onChange={(event) => void handleCollectorControl('enabled', event.target.checked)}
                      />{' '}
                      盘中采集
                    </label>
                    <select
                      className="stg-select"
                      aria-label="采集周期"
                      value={collector.interval}
                      disabled={collectorBusy}
                      onChange={(event) => void handleCollectorControl('interval', Number(event.target.value))}
                    >
                      {STG_INTERVALS.map((value) => (
                        <option key={value} value={value}>
                          {value} 秒
                        </option>
                      ))}
                    </select>
                    {showCollect && (
                      <button
                        className="refresh-btn refresh-btn--ghost"
                        type="button"
                        disabled={collecting}
                        onClick={() => void collectIntraday()}
                      >
                        立即采集
                      </button>
                    )}
                  </>
                )}
              </div>
            )}
          </div>
        </div>

        <div role="tabpanel" hidden={activeTab !== 'ranking'}>
          <div className="board-card">
            <RankingTab
              data={ranking.data}
              loading={ranking.loading}
              error={ranking.error}
              apiBase={apiBase}
              childView={childView}
              onChildView={setChildView}
              onRetry={retryActive}
              onOpenStock={openStock}
              onAdjustRole={
                canEdit
                  ? (theme) => {
                      setRoleTheme(theme);
                      setRoleOpen(true);
                    }
                  : undefined
              }
              marks={marks}
              canEdit={canEdit}
              onRecentChanged={() => {
                void reloadWatchlist();
                refreshActiveView();
              }}
            />
          </div>
        </div>
        <div role="tabpanel" hidden={activeTab !== 'ladder'}>
          <div className="board-card">
            <LadderTab
              data={ladder.data}
              loading={ladder.loading}
              error={ladder.error}
              apiBase={apiBase}
              onRetry={retryActive}
              onOpenStock={openStock}
              marks={marks}
            />
          </div>
        </div>
        <div role="tabpanel" hidden={activeTab !== 'strength'}>
          <div className="board-card">
            <StrengthTab
              data={strength.data}
              history={strength.history}
              historyError={strength.historyError}
              loading={strength.loading}
              error={strength.error}
              apiBase={apiBase}
              onRetry={retryActive}
              onOpenStock={openStock}
              marks={marks}
              hidden={chartHidden}
              onToggleTheme={toggleTheme}
            />
          </div>
        </div>

        <div className="page-foot">
          <div>
            数据接口：/api/ladder · /api/theme-ranking · /api/theme-strength · /api/watchlist · 题材强度来自盘中快照 ·
            本地入口
          </div>
          <div className="api-note">
            当前 API：{apiBase} · 更换后端：地址栏追加 <b>?api=http://&lt;IP&gt;:&lt;端口&gt;</b>（会记住）
          </div>
        </div>
      </div>

      {canEdit && (
        <DashboardContextMenu
          target={ctx}
          existing={ctxExisting}
          groups={watchData?.groups || []}
          marked={ctx ? isStockMarked(marks, ctx.code, ctx.name) : false}
          onClose={() => setCtx(null)}
          onChart={handleCtxChart}
          onThemes={handleCtxThemes}
          onMark={() => void handleCtxMark()}
          onQuickAdd={(groupId) => void handleCtxQuickAdd(groupId)}
          onEdit={() => void handleCtxEdit()}
          onRemove={() => void handleCtxRemove()}
        />
      )}

      {watchModal && (
        <GroupPickerModal
          open={watchModal.open}
          title={watchModal.existing ? '编辑自选分组' : '加入自选'}
          stock={{
            code: watchModal.code,
            name: watchModal.name,
            group_ids: watchModal.selected,
          }}
          groups={watchModal.groups}
          counts={watchModal.counts}
          selected={watchModal.selected}
          busy={watchModal.busy}
          error={watchModal.error}
          onToggle={toggleWatchGroup}
          onCreate={createWatchGroup}
          onSave={() => void saveWatchModal()}
          onClose={() => setWatchModal(null)}
        />
      )}

      <ThemeEditorModal
        open={themeOpen}
        apiBase={apiBase}
        target={themeTarget}
        onClose={() => setThemeOpen(false)}
        onSaved={refreshActiveView}
      />

      <RoleEditorModal
        open={roleOpen}
        apiBase={apiBase}
        theme={roleTheme}
        date={ranking.data?.date || null}
        marks={marks}
        onClose={() => setRoleOpen(false)}
        onSaved={() => {
          void reloadMarks();
          refreshActiveView();
        }}
      />
    </div>
  );
}
