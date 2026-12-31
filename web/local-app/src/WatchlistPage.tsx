import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { PointerEvent as ReactPointerEvent } from 'react';
import { App as AntdApp, Button, Card, Input, Space, Table, Tabs, Tag } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { formatDate, requestJson } from './api';
import WatchlistSparkline from './WatchlistSparkline';
import WatchlistContextMenu, { type ContextMenuState } from './WatchlistContextMenu';
import { BatchGroupModal, GroupManageModal, GroupPickerModal } from './WatchlistModals';
import { configureStockChart, stockChart } from './stock-chart-bridge';
import {
  CODE_RE,
  applyGroupOrder,
  changeTone,
  errorText,
  fetchWatchQuotes,
  fetchWatchlist,
  findStock,
  formatQuoteCap,
  formatQuotePercent,
  formatQuotePrice,
  formatSpeed,
  groupCounts,
  inTradingSession,
  isAnomaly,
  moveCodeTo,
  normalizeCode,
  orderedGroups,
  readStoredGroupOrder,
  readStoredTab,
  resolveStockSymbol,
  saveStoredGroupOrder,
  saveStoredTab,
  timeFromIso,
  type MoveAction,
  type QuotesPayload,
  type WatchGroup,
  type WatchQuote,
  type WatchStock,
  type WatchlistData,
} from './watchlist';
import { useDataSourceLimits } from './useDataSource';

interface QuoteState {
  map: Record<string, WatchQuote>;
  date: string | null;
  fetchedAt: string;
  error: string;
  degraded: boolean;
  loaded: boolean;
  loading: boolean;
  trading: boolean;
}

interface GroupDialogState {
  code: string;
  name: string;
  selected: number[];
  busy: boolean;
  error: string;
}

interface BatchState {
  action: 'add' | 'remove';
  busy: boolean;
  error: string;
}

interface StockDrag {
  code: string;
  from: number;
  gap: number;
  pointerId: number;
}

type QuoteSortKey = 'change' | 'speed';

interface QuoteSortState {
  key: QuoteSortKey;
  dir: 'asc' | 'desc';
}

function finiteQuote(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null;
  const num = Number(value);
  return Number.isFinite(num) ? num : null;
}

/** 从来源分组移出时提示是否转入目标分组（按分组名称匹配；默认分组不提示）。 */
const GROUP_MOVE_RULES: Array<{ sourceName: string; targetName: string }> = [
  { sourceName: '近期', targetName: '观察' },
  { sourceName: '观察', targetName: '近期' },
  { sourceName: '我的', targetName: '近期' },
  { sourceName: '我的分组', targetName: '近期' },
];

export default function WatchlistPage({
  apiBase,
  canEdit,
}: {
  apiBase: string;
  canEdit: boolean;
}) {
  const { message, modal } = AntdApp.useApp();
  const { quote_poll_ms, series_cache_ttl } = useDataSourceLimits(apiBase);
  const quotePollSeconds = Math.max(1, Math.round(quote_poll_ms / 1000));
  const seriesSeconds = Math.max(1, Math.round(series_cache_ttl));
  const [data, setData] = useState<WatchlistData | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [groupOrder, setGroupOrder] = useState<number[]>(readStoredGroupOrder);
  const [tab, setTab] = useState<string>(readStoredTab);
  const [selected, setSelected] = useState<string[]>([]);
  const [quickValue, setQuickValue] = useState('');
  const [quickBusy, setQuickBusy] = useState(false);
  const [refreshBusy, setRefreshBusy] = useState(false);
  const [orderBusy, setOrderBusy] = useState(false);
  const [quoteSort, setQuoteSort] = useState<QuoteSortState | null>(null);
  const [drag, setDrag] = useState<StockDrag | null>(null);
  const [ctx, setCtx] = useState<ContextMenuState | null>(null);
  const [groupDialog, setGroupDialog] = useState<GroupDialogState | null>(null);
  const [batchOpen, setBatchOpen] = useState<BatchState | null>(null);
  const [batchBusy, setBatchBusy] = useState(false);
  const [manageOpen, setManageOpen] = useState(false);
  const [manageFocusNew, setManageFocusNew] = useState(false);
  const [manageBusy, setManageBusy] = useState(false);
  const [manageError, setManageError] = useState('');
  const [quoteState, setQuoteState] = useState<QuoteState>(() => ({
    map: {},
    date: null,
    fetchedAt: '',
    error: '',
    degraded: false,
    loaded: false,
    loading: false,
    trading: inTradingSession(),
  }));

  const dataRef = useRef<WatchlistData | null>(null);
  const dragTableRef = useRef<HTMLDivElement | null>(null);
  const loadSeqRef = useRef(0);
  const quoteSeqRef = useRef(0);
  const quoteLoadingRef = useRef(false);
  const unknownSyncRef = useRef(false);
  const dialogOpenRef = useRef(false);
  const nameCodeCacheRef = useRef<Record<string, string>>({});

  useEffect(() => {
    configureStockChart(apiBase);
  }, [apiBase]);

  const dialogsOpen = Boolean(groupDialog) || manageOpen || Boolean(batchOpen);
  useEffect(() => {
    dialogOpenRef.current = dialogsOpen;
  }, [dialogsOpen]);

  const dragging = Boolean(drag);
  useEffect(() => {
    if (!dragging) return undefined;
    document.body.classList.add('watch-is-dragging');
    return () => document.body.classList.remove('watch-is-dragging');
  }, [dragging]);

  const loadWatchlist = useCallback(async (): Promise<WatchlistData> => {
    const seq = loadSeqRef.current + 1;
    loadSeqRef.current = seq;
    setLoading(true);
    try {
      const payload = await fetchWatchlist(apiBase);
      if (seq === loadSeqRef.current) {
        dataRef.current = payload;
        setData(payload);
        setLoadError('');
      }
      return payload;
    } catch (error) {
      if (seq === loadSeqRef.current) setLoadError(errorText(error));
      throw error;
    } finally {
      if (seq === loadSeqRef.current) setLoading(false);
    }
  }, [apiBase]);

  const fetchQuotes = useCallback(
    async (options: { force?: boolean; allowClosed?: boolean } = {}) => {
      const trading = inTradingSession();
      if (!options.force) {
        if (document.visibilityState === 'hidden') return;
        if (quoteLoadingRef.current) return;
        if (dialogOpenRef.current) return;
        if (stockChart()?.isOpen()) return;
        if (!options.allowClosed && !trading) return;
      }

      const seq = quoteSeqRef.current + 1;
      quoteSeqRef.current = seq;
      quoteLoadingRef.current = true;
      setQuoteState((previous) => ({ ...previous, loading: true, trading }));

      try {
        const payload: QuotesPayload = await fetchWatchQuotes(apiBase);
        if (seq !== quoteSeqRef.current) return;
        const map: Record<string, WatchQuote> = {};
        (payload.quotes || []).forEach((row) => {
          if (row && row.code) map[String(row.code)] = row;
        });
        setQuoteState((previous) => ({
          ...previous,
          map,
          date: payload.date || null,
          fetchedAt: payload.fetched_at || '',
          error: payload.error || '',
          degraded: Boolean(payload.degraded),
          loading: false,
          loaded: true,
          trading,
        }));

        if (!unknownSyncRef.current) {
          const known = new Set((dataRef.current?.stocks || []).map((stock) => stock.code));
          if (Object.keys(map).some((code) => !known.has(code))) {
            unknownSyncRef.current = true;
            loadWatchlist()
              .catch(() => {
                /* retry on the next quote tick */
              })
              .finally(() => {
                unknownSyncRef.current = false;
              });
          }
        }
      } catch (error) {
        if (seq !== quoteSeqRef.current) return;
        setQuoteState((previous) => ({
          ...previous,
          loading: false,
          error: errorText(error),
          degraded: true,
          trading,
        }));
      } finally {
        if (seq === quoteSeqRef.current) quoteLoadingRef.current = false;
      }
    },
    [apiBase, loadWatchlist],
  );

  useEffect(() => {
    let cancelled = false;
    loadWatchlist()
      .then(() => {
        if (!cancelled) return fetchQuotes({ force: true });
        return undefined;
      })
      .catch(() => {
        /* status line explains the failure */
      });
    return () => {
      cancelled = true;
    };
  }, [loadWatchlist, fetchQuotes]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      const trading = inTradingSession();
      setQuoteState((previous) =>
        previous.trading === trading ? previous : { ...previous, trading },
      );
      if (trading) void fetchQuotes();
    }, quote_poll_ms);
    return () => window.clearInterval(timer);
  }, [fetchQuotes, quote_poll_ms]);

  useEffect(() => {
    const onVisibility = () => {
      if (document.visibilityState === 'visible') void fetchQuotes({ allowClosed: true });
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => document.removeEventListener('visibilitychange', onVisibility);
  }, [fetchQuotes]);

  const stocks = data?.stocks || [];
  const groups = useMemo(() => orderedGroups(data?.groups || [], groupOrder), [data, groupOrder]);
  const counts = useMemo(() => groupCounts(data), [data]);
  const baseStocks = useMemo(() => {
    if (tab === 'all') return stocks;
    const groupId = Number(tab);
    if (!Number.isFinite(groupId)) return [];
    const members = stocks.filter((stock) => (stock.group_ids || []).includes(groupId));
    return applyGroupOrder(members, data?.group_orders?.[String(groupId)]);
  }, [stocks, tab, data]);
  const visibleStocks = useMemo(() => {
    if (!quoteSort) return baseStocks;
    const { key, dir } = quoteSort;
    const valueOf = (stock: WatchStock): number | null => {
      const quote = quoteState.map[stock.code];
      if (!quote) return null;
      if (key === 'change') return finiteQuote(quote.change_pct);
      const speed10 = finiteQuote(quote.speed_10s);
      return speed10 !== null ? speed10 : finiteQuote(quote.speed_30s);
    };
    return [...baseStocks].sort((a, b) => {
      const va = valueOf(a);
      const vb = valueOf(b);
      if (va === null && vb === null) return 0;
      if (va === null) return 1;
      if (vb === null) return -1;
      return dir === 'asc' ? va - vb : vb - va;
    });
  }, [baseStocks, quoteSort, quoteState.map]);
  const selectedStocks = useMemo(
    () => stocks.filter((stock) => selected.includes(stock.code)),
    [stocks, selected],
  );

  useEffect(() => {
    if (!data) return;
    if (tab !== 'all' && !data.groups.some((group) => String(group.id) === tab)) {
      setTab('all');
      saveStoredTab('all');
      setSelected([]);
    }
  }, [data, tab]);

  useEffect(() => {
    setSelected((previous) => {
      const codes = new Set((data?.stocks || []).map((stock) => stock.code));
      const next = previous.filter((code) => codes.has(code));
      return next.length === previous.length ? previous : next;
    });
  }, [data]);

  const adminWrite = useCallback(
    async <T,>(path: string, method: string, body?: unknown): Promise<T> =>
      requestJson<T>(apiBase, path, {
        method,
        headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
        body: body === undefined ? undefined : JSON.stringify(body),
      }),
    [apiBase],
  );

  const findMoveRule = useCallback(
    (group: WatchGroup | undefined): { source: WatchGroup; target: WatchGroup } | null => {
      if (!group) return null;
      const list = dataRef.current?.groups || [];
      const rule = GROUP_MOVE_RULES.find((item) => group.name === item.sourceName);
      if (!rule) return null;
      const target = list.find((item) => item.name === rule.targetName);
      if (!target || target.id === group.id) return null;
      return { source: group, target };
    },
    [],
  );

  const confirmJoinPrompt = useCallback(
    (options: {
      source: WatchGroup;
      target: WatchGroup;
      label?: string;
      count?: number;
      cancelHint: string;
    }) =>
      new Promise<boolean>((resolve) => {
        const { source, target, label, count, cancelHint } = options;
        const subject = count
          ? `${count} 只标的`
          : `「${label || ''}」`;
        modal.confirm({
          title: `将${subject}从「${source.name}」移出，是否加入「${target.name}」组？`,
          content: `选择“是”将加入「${target.name}」组并保留在自选；选择“否”${cancelHint}。`,
          okText: `是，加入${target.name}`,
          cancelText: '否',
          centered: true,
          closable: false,
          maskClosable: false,
          keyboard: false,
          onOk: () => resolve(true),
          onCancel: () => resolve(false),
        });
      }),
    [modal],
  );

  const openChart = useCallback(
    (stock: WatchStock) => {
      const chart = stockChart();
      if (!chart) {
        message.warning('走势组件尚未加载');
        return;
      }
      chart.open(stock.code, stock.name || '');
    },
    [message],
  );

  const changeTab = (key: string) => {
    if (key === tab) return;
    setTab(key);
    saveStoredTab(key);
    setSelected([]);
    setCtx(null);
  };

  const refreshAll = async () => {
    if (refreshBusy) return;
    setRefreshBusy(true);
    try {
      await loadWatchlist();
      await fetchQuotes({ force: true });
    } catch {
      /* status line explains the failure */
    } finally {
      setRefreshBusy(false);
    }
  };

  const resolveQuickInput = async (value: string) => {
    const upper = value.toUpperCase();
    if (CODE_RE.test(upper)) {
      return { code: normalizeCode(upper), name: '', typed: 'code' as const };
    }
    const local = (dataRef.current?.stocks || []).find((stock) => stock.name === value);
    if (local) return { code: local.code, name: local.name || value, typed: 'name' as const };
    const cached = nameCodeCacheRef.current[value];
    if (cached) return { code: cached, name: value, typed: 'name' as const };
    try {
      const payload = await resolveStockSymbol(apiBase, value);
      nameCodeCacheRef.current[value] = payload.code;
      return { code: payload.code, name: payload.name || value, typed: 'name' as const };
    } catch (error) {
      throw new Error(`未能解析「${value}」：${errorText(error)}`);
    }
  };

  const quickAdd = async () => {
    if (quickBusy) return;
    const value = quickValue.trim();
    if (!value) {
      message.warning('请输入名称或代码');
      return;
    }
    const groupId = tab === 'all' ? null : Number(tab);
    setQuickBusy(true);
    try {
      const resolved = await resolveQuickInput(value);
      const existing = findStock(dataRef.current, resolved.code);
      if (existing) {
        const label = existing.name || resolved.code;
        if (groupId === null) throw new Error(`「${label}」已在自选中`);
        if ((existing.group_ids || []).includes(groupId)) {
          throw new Error(`「${label}」已在当前分组`);
        }
        await adminWrite('/api/watchlist/stocks', 'POST', {
          code: existing.code,
          name: existing.name,
          group_ids: [...(existing.group_ids || []), groupId],
        });
        await loadWatchlist();
        message.success(`已将「${label}」加入当前分组`);
      } else {
        const body: { code: string; group_ids: number[]; name?: string } = {
          code: resolved.code,
          group_ids: groupId === null ? [] : [groupId],
        };
        if (resolved.typed === 'name' && resolved.name) body.name = resolved.name;
        await adminWrite('/api/watchlist/stocks', 'POST', body);
        await loadWatchlist();
        message.success(`已加入自选：${resolved.name || resolved.code}`);
      }
      setQuickValue('');
      void fetchQuotes({ force: true });
    } catch (error) {
      message.error(errorText(error));
    } finally {
      setQuickBusy(false);
    }
  };

  const commitOrder = useCallback(
    async (next: string[], successText: string) => {
      if (orderBusy) return;
      if (quoteSort) return;
      if (tab !== 'all' && !Number.isFinite(Number(tab))) return;
      setOrderBusy(true);
      try {
        const path =
          tab === 'all'
            ? '/api/watchlist/order'
            : `/api/watchlist/groups/${Number(tab)}/order`;
        await adminWrite(path, 'PUT', { codes: next });
        await loadWatchlist();
        message.success(successText);
      } catch (error) {
        message.error(`排序失败：${errorText(error)}`);
      } finally {
        setOrderBusy(false);
      }
    },
    [adminWrite, loadWatchlist, message, orderBusy, quoteSort, tab],
  );

  const moveStock = async (code: string, action: MoveAction) => {
    if (orderBusy) return;
    if (quoteSort) {
      message.info('当前按行情排序查看，请先清除涨幅/涨速排序再调整手动顺序');
      return;
    }
    if (tab !== 'all' && !Number.isFinite(Number(tab))) return;
    const visible = visibleStocks.map((stock) => stock.code);
    const index = visible.indexOf(code);
    if (index === -1) return;
    const last = visible.length - 1;
    if ((action === 'top' || action === 'up') && index === 0) return;
    if ((action === 'bottom' || action === 'down') && index === last) return;

    let neighbor: string;
    let after = false;
    if (action === 'top') {
      neighbor = visible[0];
    } else if (action === 'up') {
      neighbor = visible[index - 1];
    } else if (action === 'down') {
      neighbor = visible[index + 1];
      after = true;
    } else {
      neighbor = visible[last];
      after = true;
    }

    const next = visible.filter((item) => item !== code);
    const at = next.indexOf(neighbor);
    if (at === -1) return;
    next.splice(after ? at + 1 : at, 0, code);
    if (next.join(',') === visible.join(',')) return;

    const stock = findStock(dataRef.current, code);
    const label = stock?.name || code;
    const text =
      action === 'top'
        ? '已置顶'
        : action === 'bottom'
          ? '已置底'
          : action === 'up'
            ? '已上移'
            : '已下移';
    await commitOrder(next, `${text}：${label}`);
  };

  const startStockDrag = (
    event: ReactPointerEvent<HTMLElement>,
    code: string,
    index: number,
  ) => {
    if (!canEdit || orderBusy || drag || quoteSort) return;
    if (event.pointerType === 'mouse' && event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      /* 无指针捕获时仍可依赖元素上的 pointermove/up */
    }
    setDrag({ code, from: index, gap: index, pointerId: event.pointerId });
  };

  const moveStockDrag = (event: ReactPointerEvent<HTMLElement>) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    event.preventDefault();
    const root = dragTableRef.current;
    if (!root) return;
    const rows = Array.from(
      root.querySelectorAll<HTMLElement>('tbody tr[data-row-key]'),
    );
    if (!rows.length) return;
    const y = event.clientY;
    let gap = rows.length;
    for (let index = 0; index < rows.length; index += 1) {
      const rect = rows[index].getBoundingClientRect();
      if (y < rect.top + rect.height / 2) {
        gap = index;
        break;
      }
    }
    if (gap !== drag.gap) setDrag({ ...drag, gap });
    if (y < 60) window.scrollBy(0, -8);
    else if (y > window.innerHeight - 60) window.scrollBy(0, 8);
  };

  const endStockDrag = (event: ReactPointerEvent<HTMLElement>) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    try {
      event.currentTarget.releasePointerCapture(event.pointerId);
    } catch {
      /* ignore */
    }
    const current = drag;
    setDrag(null);
    if (event.type === 'pointercancel') return;
    const codes = visibleStocks.map((stock) => stock.code);
    const next = moveCodeTo(codes, current.code, current.gap);
    if (next === codes) return;
    const stock = findStock(dataRef.current, current.code);
    void commitOrder(next, `已调整顺序：${stock?.name || current.code}`);
  };

  const removeStock = async (code: string) => {
    const stock = findStock(dataRef.current, code);
    if (!stock) {
      message.warning('该标的已不在自选中');
      return;
    }
    const label = stock.name || stock.code;
    const current = (stock.group_ids || []).map(Number);
    const list = dataRef.current?.groups || [];
    const tabGroup = tab !== 'all' ? list.find((group) => String(group.id) === tab) : undefined;
    const rule = findMoveRule(tabGroup);
    if (rule && current.includes(rule.source.id)) {
      const join = await confirmJoinPrompt({
        source: rule.source,
        target: rule.target,
        label,
        cancelHint: '将从自选移除该标的',
      });
      if (join) {
        const next = current.filter((id) => id !== rule.source.id);
        if (!next.includes(rule.target.id)) next.push(rule.target.id);
        try {
          await adminWrite('/api/watchlist/stocks', 'POST', {
            code: stock.code,
            name: stock.name,
            group_ids: next,
          });
          await loadWatchlist();
          message.success(
            `已从「${rule.source.name}」移出并加入「${rule.target.name}」：${label}`,
          );
        } catch (error) {
          message.error(`分组更新失败：${errorText(error)}`);
        }
        return;
      }
    }
    try {
      await adminWrite(`/api/watchlist/stocks/${encodeURIComponent(stock.code)}`, 'DELETE');
      await loadWatchlist();
      message.success(`已移除「${label}」`);
    } catch (error) {
      message.error(`移除失败：${errorText(error)}`);
    }
  };

  const removeFromView = async (code: string) => {
    if (tab === 'all') {
      await removeStock(code);
      return;
    }
    const stock = findStock(dataRef.current, code);
    if (!stock) {
      message.warning('该标的已不在自选中');
      return;
    }
    const label = stock.name || stock.code;
    const current = (stock.group_ids || []).map(Number);
    const list = dataRef.current?.groups || [];
    const group = list.find((item) => String(item.id) === tab);
    if (!group) {
      message.warning('分组不存在，请刷新后重试');
      return;
    }
    if (!current.includes(group.id)) {
      message.info(`「${label}」不在「${group.name}」分组`);
      return;
    }
    const rule = findMoveRule(group);
    let next = current.filter((id) => id !== group.id);
    let joinedTarget: WatchGroup | null = null;
    if (rule) {
      const join = await confirmJoinPrompt({
        source: rule.source,
        target: rule.target,
        label,
        cancelHint: `仅从「${rule.source.name}」移出并保留在自选`,
      });
      if (join && !next.includes(rule.target.id)) {
        next = [...next, rule.target.id];
        joinedTarget = rule.target;
      }
    }
    try {
      await adminWrite('/api/watchlist/stocks', 'POST', {
        code: stock.code,
        name: stock.name,
        group_ids: next,
      });
      await loadWatchlist();
      message.success(
        joinedTarget
          ? `已从「${group.name}」移出并加入「${joinedTarget.name}」：${label}`
          : `已从「${group.name}」移出：${label}`,
      );
    } catch (error) {
      message.error(`分组更新失败：${errorText(error)}`);
    }
  };

  const applyGroupMembership = async (
    code: string,
    groupId: number,
    mode: 'add' | 'move',
  ) => {
    const stock = findStock(dataRef.current, code);
    const group = groups.find((item) => item.id === groupId);
    if (!stock) {
      message.warning('该标的已不在自选中');
      return;
    }
    if (!group) {
      message.warning('分组不存在，请刷新后重试');
      return;
    }
    const current = (stock.group_ids || []).map(Number);
    const label = stock.name || stock.code;
    const already = current.includes(groupId);
    if (already && (mode !== 'move' || current.length === 1)) {
      message.info(`「${label}」已在「${group.name}」分组`);
      return;
    }
    const next = mode === 'move' ? [groupId] : [...current, groupId];
    try {
      await adminWrite('/api/watchlist/stocks', 'POST', {
        code: stock.code,
        name: stock.name,
        group_ids: next,
      });
      await loadWatchlist();
      message.success(
        mode === 'move'
          ? `已移动到「${group.name}」：${label}`
          : `已加入「${group.name}」：${label}`,
      );
    } catch (error) {
      message.error(`分组更新失败：${errorText(error)}`);
    }
  };

  const openGroupDialog = async (code: string) => {
    const stock = findStock(dataRef.current, code);
    if (!stock) {
      message.warning('该标的已不在自选中');
      return;
    }
    setGroupDialog({
      code: stock.code,
      name: stock.name || stock.code,
      selected: [],
      busy: true,
      error: '',
    });
    try {
      const payload = await loadWatchlist();
      const fresh = payload.stocks.find((item) => item.code === code);
      if (!fresh) {
        setGroupDialog(null);
        message.warning('该标的已不在自选中');
        return;
      }
      setGroupDialog({
        code: fresh.code,
        name: fresh.name || fresh.code,
        selected: (fresh.group_ids || []).map(Number),
        busy: false,
        error: '',
      });
    } catch (error) {
      setGroupDialog((previous) =>
        previous ? { ...previous, busy: false, error: errorText(error) } : previous,
      );
    }
  };

  const toggleDialogGroup = (groupId: number) => {
    setGroupDialog((previous) => {
      if (!previous) return previous;
      const selectedNext = previous.selected.includes(groupId)
        ? previous.selected.filter((id) => id !== groupId)
        : [...previous.selected, groupId];
      return { ...previous, selected: selectedNext };
    });
  };

  const saveGroupDialog = async () => {
    if (!groupDialog || groupDialog.busy) return;
    const current = groupDialog;
    const label = current.name || current.code;
    const stored = findStock(dataRef.current, current.code);
    const previousIds = (stored?.group_ids || []).map(Number);
    const list = dataRef.current?.groups || [];
    let nextIds = current.selected.map(Number);
    const removedIds = new Set(previousIds.filter((id) => !nextIds.includes(id)));
    for (const groupId of previousIds) {
      if (!removedIds.has(groupId)) continue;
      const rule = findMoveRule(list.find((group) => group.id === groupId));
      if (!rule || nextIds.includes(rule.target.id) || removedIds.has(rule.target.id)) continue;
      const join = await confirmJoinPrompt({
        source: rule.source,
        target: rule.target,
        label,
        cancelHint: '仅移出该分组',
      });
      if (join && !nextIds.includes(rule.target.id)) {
        nextIds = [...nextIds, rule.target.id];
      }
      break;
    }
    setGroupDialog({ ...current, busy: true, error: '' });
    try {
      await adminWrite('/api/watchlist/stocks', 'POST', {
        code: current.code,
        name: current.name,
        group_ids: nextIds,
      });
      setGroupDialog(null);
      await loadWatchlist();
      message.success(`已更新「${label}」的分组`);
    } catch (error) {
      setGroupDialog((previous) =>
        previous ? { ...previous, busy: false, error: errorText(error) } : previous,
      );
    }
  };

  const createGroupInline = async (name: string): Promise<boolean> => {
    if (!groupDialog || groupDialog.busy) return false;
    if (!name) {
      setGroupDialog((previous) =>
        previous ? { ...previous, error: '请输入分组名称' } : previous,
      );
      return false;
    }
    setGroupDialog((previous) =>
      previous ? { ...previous, busy: true, error: '' } : previous,
    );
    try {
      const payload = await adminWrite<{ group?: WatchGroup }>(
        '/api/watchlist/groups',
        'POST',
        { name },
      );
      const group = payload?.group;
      await loadWatchlist();
      setGroupDialog((previous) => {
        if (!previous) return previous;
        const nextSelected =
          group?.id && !previous.selected.includes(group.id)
            ? [...previous.selected, group.id]
            : previous.selected;
        return { ...previous, selected: nextSelected, busy: false, error: '' };
      });
      message.success(`已新建分组：${name}`);
      return true;
    } catch (error) {
      setGroupDialog((previous) =>
        previous ? { ...previous, busy: false, error: errorText(error) } : previous,
      );
      return false;
    }
  };

  const openManage = async (focusNew: boolean) => {
    setManageOpen(true);
    setManageFocusNew(focusNew);
    setManageError('');
    try {
      await loadWatchlist();
    } catch (error) {
      setManageError(errorText(error));
    }
  };

  const moveGroupLocal = (groupId: number, delta: number) => {
    const ids = groups.map((group) => group.id);
    const index = ids.indexOf(groupId);
    const target = index + delta;
    if (index === -1 || target < 0 || target >= ids.length) return;
    ids.splice(target, 0, ids.splice(index, 1)[0]);
    setGroupOrder(ids);
    saveStoredGroupOrder(ids);
  };

  const reorderGroupLocal = (dragId: number, targetId: number, after: boolean) => {
    const ids = groups.map((group) => group.id);
    const from = ids.indexOf(dragId);
    let to = ids.indexOf(targetId);
    if (from === -1 || to === -1 || from === to) return;
    const moved = ids.splice(from, 1)[0];
    to = ids.indexOf(targetId);
    ids.splice(after ? to + 1 : to, 0, moved);
    setGroupOrder(ids);
    saveStoredGroupOrder(ids);
  };

  const renameGroup = async (groupId: number, name: string): Promise<boolean> => {
    if (manageBusy) return false;
    const group = groups.find((item) => item.id === groupId);
    if (!group) return false;
    if (!name) {
      setManageError('分组名称不能为空');
      return false;
    }
    if (name === group.name) {
      message.info('分组名称未变化');
      return true;
    }
    setManageBusy(true);
    setManageError('');
    try {
      await adminWrite(`/api/watchlist/groups/${groupId}`, 'PUT', { name });
      await loadWatchlist();
      message.success(`已重命名分组：${name}`);
      return true;
    } catch (error) {
      setManageError(errorText(error));
      return false;
    } finally {
      setManageBusy(false);
    }
  };

  const deleteGroup = async (groupId: number) => {
    if (manageBusy) return;
    const group = groups.find((item) => item.id === groupId);
    if (!group) return;
    if (group.is_default) {
      message.warning('默认分组不可删除');
      return;
    }
    setManageBusy(true);
    setManageError('');
    try {
      await adminWrite(`/api/watchlist/groups/${groupId}`, 'DELETE');
      await loadWatchlist();
      message.success(`已删除分组：${group.name}`);
    } catch (error) {
      setManageError(errorText(error));
    } finally {
      setManageBusy(false);
    }
  };

  const createGroupFromManage = async (name: string): Promise<boolean> => {
    if (manageBusy) return false;
    if (!name) {
      setManageError('请输入分组名称');
      return false;
    }
    setManageBusy(true);
    setManageError('');
    try {
      await adminWrite('/api/watchlist/groups', 'POST', { name });
      await loadWatchlist();
      message.success(`已新建分组：${name}`);
      return true;
    } catch (error) {
      setManageError(errorText(error));
      return false;
    } finally {
      setManageBusy(false);
    }
  };

  const openBatch = (action: 'add' | 'remove') => {
    if (!selected.length) {
      message.warning('请先勾选标的');
      return;
    }
    setBatchOpen({ action, busy: false, error: '' });
  };

  const applyBatchGroup = async (groupId: number, action: 'add' | 'remove') => {
    if (batchBusy) return;
    const group = groups.find((item) => item.id === groupId);
    if (!group) {
      message.warning('分组不存在，请刷新后重试');
      return;
    }
    const codes = (dataRef.current?.stocks || [])
      .map((stock) => stock.code)
      .filter((code) => selected.includes(code));
    if (!codes.length) {
      message.warning('请先勾选标的');
      return;
    }

    let joinTarget: WatchGroup | null = null;
    if (action === 'remove') {
      const rule = findMoveRule(group);
      const affected = codes.filter((code) => {
        const stock = findStock(dataRef.current, code);
        return Boolean(
          stock && (stock.group_ids || []).map(Number).includes(groupId),
        );
      });
      if (rule && affected.length) {
        const join = await confirmJoinPrompt({
          source: rule.source,
          target: rule.target,
          count: affected.length,
          cancelHint: '仅从该分组移除',
        });
        if (join) joinTarget = rule.target;
      }
    }

    setBatchBusy(true);
    setBatchOpen((previous) =>
      previous ? { ...previous, busy: true, error: '' } : previous,
    );
    let changed = 0;
    let skipped = 0;
    try {
      for (const code of codes) {
        const stock = findStock(dataRef.current, code);
        if (!stock) continue;
        const current = (stock.group_ids || []).map(Number);
        const has = current.includes(groupId);
        if (action === 'add' ? has : !has) {
          skipped += 1;
          continue;
        }
        const next =
          action === 'add'
            ? [...current, groupId]
            : current.filter((id) => id !== groupId);
        if (action === 'remove' && joinTarget && !next.includes(joinTarget.id)) {
          next.push(joinTarget.id);
        }
        await adminWrite('/api/watchlist/stocks', 'POST', {
          code: stock.code,
          name: stock.name,
          group_ids: next,
        });
        changed += 1;
      }
      await loadWatchlist();
      setSelected([]);
      setBatchBusy(false);
      setBatchOpen(null);
      const suffix = skipped ? `（${skipped} 只无变化）` : '';
      message.success(
        action === 'add'
          ? `已将 ${changed} 只加入「${group.name}」${suffix}`
          : joinTarget
            ? `已将 ${changed} 只从「${group.name}」移出并加入「${joinTarget.name}」${suffix}`
            : `已将 ${changed} 只从「${group.name}」移除${suffix}`,
      );
      void fetchQuotes({ force: true });
    } catch (error) {
      setBatchBusy(false);
      setBatchOpen((previous) =>
        previous ? { ...previous, busy: false, error: errorText(error) } : previous,
      );
      message.error(`批量分组失败：${errorText(error)}`);
      try {
        await loadWatchlist();
      } catch {
        /* keep the previous list */
      }
    }
  };

  const batchRemove = () => {
    if (tab !== 'all') void applyBatchGroup(Number(tab), 'remove');
    else openBatch('remove');
  };

  const columns: ColumnsType<WatchStock> = [
    ...(canEdit
      ? [
          {
            title: '',
            key: 'drag',
            width: 32,
            render: (_value: unknown, record: WatchStock, index: number) => (
              <span
                className={`watch-drag-grip${orderBusy || quoteSort ? ' is-busy' : ''}`}
                title={quoteSort ? '清除涨幅/涨速排序后可拖动' : '拖动排序'}
                onPointerDown={(event) => startStockDrag(event, record.code, index)}
                onPointerMove={moveStockDrag}
                onPointerUp={endStockDrag}
                onPointerCancel={endStockDrag}
                onClick={(event) => event.stopPropagation()}
              >
                ⋮⋮
              </span>
            ),
          } as ColumnsType<WatchStock>[number],
        ]
      : []),
    {
      title: '名称 / 代码',
      key: 'name',
      width: 156,
      render: (_value, record) => {
        const quote = quoteState.map[record.code];
        return (
          <div className="watch-name-cell">
            <span className="watch-name">{record.name || quote?.name || record.code}</span>
            <span className="watch-code">{record.code}</span>
          </div>
        );
      },
    },
    {
      title: '分组',
      key: 'groups',
      width: 176,
      render: (_value, record) => {
        const tags = (record.group_ids || [])
          .map((groupId) => groups.find((group) => group.id === groupId))
          .filter((group): group is WatchGroup => Boolean(group));
        return (
          <div className="watch-tags">
            {tags.length === 0 && <span className="watch-tag watch-tag--none">未分组</span>}
            {tags.map((group) => (
              <span className="watch-tag" key={group.id}>
                {group.name}
              </span>
            ))}
          </div>
        );
      },
    },
    {
      title: '现价',
      key: 'price',
      width: 82,
      align: 'right',
      render: (_value, record) => {
        const quote = quoteState.map[record.code];
        return (
          <span className={`watch-num ${changeTone(quote?.change_pct)}`}>
            {formatQuotePrice(quote?.price)}
          </span>
        );
      },
    },
    {
      title: '涨幅',
      key: 'change',
      width: 84,
      align: 'right',
      sorter: true,
      sortDirections: ['descend', 'ascend'],
      sortOrder: quoteSort?.key === 'change'
        ? (quoteSort.dir === 'desc' ? 'descend' : 'ascend')
        : null,
      render: (_value, record) => {
        const quote = quoteState.map[record.code];
        return (
          <span className={`watch-num ${changeTone(quote?.change_pct)}`}>
            {formatQuotePercent(quote?.change_pct, true)}
          </span>
        );
      },
    },
    {
      title: '涨速',
      key: 'speed',
      width: 86,
      align: 'right',
      sorter: true,
      sortDirections: ['descend', 'ascend'],
      sortOrder: quoteSort?.key === 'speed'
        ? (quoteSort.dir === 'desc' ? 'descend' : 'ascend')
        : null,
      render: (_value, record) => {
        const quote = quoteState.map[record.code];
        const speed10 = quote?.speed_10s;
        const speed30 = quote?.speed_30s;
        const anomaly = isAnomaly(speed10, speed30);
        return (
          <div className={`watch-speed-cell${anomaly ? ' is-anomaly' : ''}`}>
            <span className={`watch-num ${changeTone(speed10)}`}>
              {formatSpeed(speed10)}
              {anomaly && <span className="watch-anomaly-tag">异动</span>}
            </span>
            <span className={`watch-speed-sub ${changeTone(speed30)}`}>
              {formatSpeed(speed30)}
            </span>
          </div>
        );
      },
    },
    {
      title: '换手',
      key: 'turnover',
      width: 78,
      align: 'right',
      render: (_value, record) => (
        <span className="watch-num">
          {formatQuotePercent(quoteState.map[record.code]?.turnover_rate, false)}
        </span>
      ),
    },
    {
      title: '流通市值',
      key: 'cap',
      width: 100,
      align: 'right',
      render: (_value, record) => (
        <span className="watch-num">
          {formatQuoteCap(quoteState.map[record.code]?.float_market_cap)}
        </span>
      ),
    },
    {
      title: '当日分时',
      key: 'spark',
      width: 136,
      render: (_value, record) => (
        <div className="watch-spark-cell">
          <WatchlistSparkline quote={quoteState.map[record.code]} />
        </div>
      ),
    },
    {
      title: '操作',
      key: 'ops',
      width: 262,
      render: (_value, record, index) => {
        if (!canEdit) return <span className="tag-empty">—</span>;
        const atTop = index === 0;
        const atBottom = index === visibleStocks.length - 1;
        const manualLocked = Boolean(quoteSort);
        return (
          <div className="watch-row-ops">
            <Button size="small" type="text" disabled={atTop || manualLocked} title="置顶" onClick={() => void moveStock(record.code, 'top')}>
              顶
            </Button>
            <Button size="small" type="text" disabled={atTop || manualLocked} title="上移" onClick={() => void moveStock(record.code, 'up')}>
              ↑
            </Button>
            <Button size="small" type="text" disabled={atBottom || manualLocked} title="下移" onClick={() => void moveStock(record.code, 'down')}>
              ↓
            </Button>
            <Button size="small" type="text" disabled={atBottom || manualLocked} title="置底" onClick={() => void moveStock(record.code, 'bottom')}>
              底
            </Button>
            <Button size="small" onClick={() => void openGroupDialog(record.code)}>
              分组
            </Button>
            <Button
              size="small"
              danger
              type="text"
              title={tab === 'all' ? '从自选移除' : '移出当前分组'}
              onClick={() => void removeFromView(record.code)}
            >
              {tab === 'all' ? '移除' : '移出'}
            </Button>
          </div>
        );
      },
    },
  ];

  const tabItems = [
    {
      key: 'all',
      label: (
        <span className="watch-tab-label">
          全部<span className="watch-tab-count">{stocks.length}</span>
        </span>
      ),
    },
    ...groups.map((group) => ({
      key: String(group.id),
      label: (
        <span className="watch-tab-label">
          {group.name}
          <span className="watch-tab-count">{counts[group.id] || 0}</span>
        </span>
      ),
    })),
  ];

  const status = (() => {
    if (loadError) return { text: `读取自选失败：${loadError}`, error: true };
    if (quoteState.error) {
      return {
        text: `行情${quoteState.loaded ? '更新失败（保留上次数据）' : '暂不可用'}：${quoteState.error}`,
        error: true,
      };
    }
    if (quoteState.loading && !quoteState.loaded) {
      return { text: '正在加载实时行情…', error: false };
    }
    if (quoteState.loaded) {
      let text = '行情';
      if (quoteState.date) text += ` ${formatDate(quoteState.date)}`;
      const stamp = timeFromIso(quoteState.fetchedAt);
      if (stamp) text += ` · ${stamp} 更新`;
      text += quoteState.trading ? ` · 行情每 ${quotePollSeconds} 秒自动刷新` : ' · 非交易时段，自动刷新已暂停';
      if (quoteState.degraded) text += '（部分数据降级）';
      if (quoteSort) {
        text += ` · 按${quoteSort.key === 'change' ? '涨幅' : '涨速'}${
          quoteSort.dir === 'desc' ? '降序' : '升序'
        }查看（仅展示，不改变手动顺序）`;
      }
      return { text, error: quoteState.degraded };
    }
    return { text: '自选加载后开始拉取实时行情。', error: false };
  })();

  const chipText = (() => {
    if (loadError) return '自选读取失败';
    if (data && data.stocks.length === 0) return '尚无自选';
    if (quoteState.error && !quoteState.loaded) return '行情不可用';
    const stamp = timeFromIso(quoteState.fetchedAt);
    return stamp ? `行情 ${stamp}` : '行情加载中';
  })();

  const emptyText = (() => {
    if (!data && loading) return '正在读取自选…';
    if (!data && loadError) return `读取自选失败：${loadError}`;
    if (data && data.stocks.length === 0) {
      return canEdit
        ? '还没有自选标的，可在上方输入名称 / 代码快捷加入。'
        : '还没有自选标的。';
    }
    return canEdit
      ? '该分组暂无标的，可切换到「全部」，或在上方把标的加入当前分组。'
      : '该分组暂无标的，可切换到「全部」。';
  })();

  return (
    <>
      <header className="admin-hero">
        <div className="admin-hero-head">
          <div className="admin-brand">
            <span className="admin-brand-mark">选</span>
            <div>
              <span className="admin-hero-title">我的自选</span>
              <span className="admin-hero-sub">
                全站共享 · 行情每 {quotePollSeconds} 秒刷新 · 分时 {seriesSeconds} 秒 · 点击查看走势
              </span>
            </div>
          </div>
          <div className="admin-hero-actions">
            <Tag className="watch-chip" bordered={false}>
              {chipText}
            </Tag>
            <Button
              className="admin-recompute"
              onClick={() => void refreshAll()}
              loading={refreshBusy}
            >
              刷新
            </Button>
          </div>
        </div>
      </header>

      {canEdit && (
        <Card size="small" className="admin-toolbar watch-toolbar">
          <div className="watch-toolbar-row">
            <div className="watch-quick">
              <Input
                value={quickValue}
                onChange={(event) => setQuickValue(event.target.value)}
                onPressEnter={() => void quickAdd()}
                placeholder="输入名称或 6 位代码，加入当前分组"
                disabled={quickBusy}
                allowClear
              />
              <Button type="primary" onClick={() => void quickAdd()} loading={quickBusy}>
                加入当前分组
              </Button>
            </div>
            <Space wrap>
              <Button onClick={() => void openManage(true)}>新建分组</Button>
              <Button onClick={() => void openManage(false)}>管理分组</Button>
            </Space>
          </div>
        </Card>
      )}

      <Tabs
        className="watch-tabs"
        activeKey={tab}
        onChange={changeTab}
        items={tabItems}
      />

      <div className={status.error ? 'watch-status is-error' : 'watch-status'} role="status">
        {status.text}
      </div>

      <Card size="small" className="watch-card">
        {canEdit && selected.length > 0 && (
          <div className="watch-batch">
            <span className="watch-batch-count">已选 {selected.length} 只</span>
            <div className="watch-batch-actions">
              <Button size="small" onClick={() => openBatch('add')} disabled={batchBusy}>
                加入分组
              </Button>
              <Button size="small" onClick={batchRemove} loading={batchBusy}>
                移除分组
              </Button>
              <Button size="small" type="link" onClick={() => setSelected([])}>
                取消选择
              </Button>
            </div>
          </div>
        )}
        <div ref={dragTableRef}>
        <Table<WatchStock>
          className="watch-table"
          rowKey="code"
          dataSource={visibleStocks}
          columns={columns}
          pagination={false}
          loading={loading && !data}
          size="middle"
          scroll={{ x: canEdit ? 1140 : 1100 }}
          locale={{ emptyText }}
          onChange={(_pagination, _filters, sorter) => {
            const single = Array.isArray(sorter) ? sorter[0] : sorter;
            const columnKey = single?.columnKey;
            const order = single?.order;
            if ((columnKey === 'change' || columnKey === 'speed') && order) {
              setQuoteSort({
                key: columnKey,
                dir: order === 'ascend' ? 'asc' : 'desc',
              });
            } else {
              setQuoteSort(null);
            }
          }}
          rowClassName={(record, index) => {
            const quote = quoteState.map[record.code];
            const classes: string[] = [];
            if (isAnomaly(quote?.speed_10s, quote?.speed_30s)) {
              classes.push('watch-row-anomaly');
            }
            if (drag) {
              if (record.code === drag.code) classes.push('is-dragging');
              const moved = drag.gap !== drag.from && drag.gap !== drag.from + 1;
              if (moved && drag.gap < visibleStocks.length && index === drag.gap) {
                classes.push('drop-before');
              }
              if (
                moved &&
                drag.gap >= visibleStocks.length &&
                index === visibleStocks.length - 1
              ) {
                classes.push('drop-after');
              }
            }
            return classes.join(' ');
          }}
          rowSelection={
            canEdit
              ? {
                  selectedRowKeys: selected,
                  onChange: (keys) => setSelected(keys.map((key) => String(key))),
                }
              : undefined
          }
          onRow={(record) => ({
            onClick: (event) => {
              const target = event.target as HTMLElement;
              if (
                target.closest(
                  'button, a, input, textarea, select, .ant-checkbox-wrapper, .ant-table-selection-column, .watch-drag-grip',
                )
              ) {
                return;
              }
              openChart(record);
            },
            onContextMenu: (event) => {
              event.preventDefault();
              setCtx({ x: event.clientX, y: event.clientY, stock: record });
            },
          })}
        />
        </div>
      </Card>

      <footer className="watch-foot">
        <div>数据接口：/api/watchlist · /api/watchlist/quotes · TickFlow 实时行情 · 本地入口</div>
        <div className="watch-api">API 地址：{apiBase} · 自选全站共享，后写覆盖</div>
      </footer>

      <WatchlistContextMenu
        state={ctx}
        groups={groups}
        visibleCodes={visibleStocks.map((stock) => stock.code)}
        canEdit={canEdit}
        onClose={() => setCtx(null)}
        onOpenChart={openChart}
        onMove={(code, action) => void moveStock(code, action)}
        onGroup={(code, groupId, mode) => void applyGroupMembership(code, groupId, mode)}
        onRemove={(code) => void removeStock(code)}
      />

      <GroupPickerModal
        open={Boolean(groupDialog)}
        stock={groupDialog ? findStock(data, groupDialog.code) : null}
        groups={groups}
        counts={counts}
        selected={groupDialog?.selected || []}
        busy={Boolean(groupDialog?.busy)}
        error={groupDialog?.error || ''}
        onToggle={toggleDialogGroup}
        onCreate={createGroupInline}
        onSave={() => void saveGroupDialog()}
        onClose={() => setGroupDialog(null)}
      />

      <GroupManageModal
        open={manageOpen}
        groups={groups}
        counts={counts}
        busy={manageBusy}
        error={manageError}
        focusNew={manageFocusNew}
        onMove={moveGroupLocal}
        onReorder={reorderGroupLocal}
        onRename={renameGroup}
        onDelete={deleteGroup}
        onCreate={createGroupFromManage}
        onClose={() => setManageOpen(false)}
      />

      <BatchGroupModal
        open={Boolean(batchOpen)}
        action={batchOpen?.action || 'add'}
        groups={groups}
        selectedStocks={selectedStocks}
        busy={Boolean(batchOpen?.busy)}
        error={batchOpen?.error || ''}
        onPick={(groupId) => void applyBatchGroup(groupId, batchOpen?.action || 'add')}
        onClose={() => setBatchOpen(null)}
      />
    </>
  );
}
