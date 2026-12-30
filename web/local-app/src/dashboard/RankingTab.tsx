import { useState } from 'react';
import { App as AntdApp, Input, Modal } from 'antd';
import {
  boardLevel,
  changeClass,
  changeText,
  fetchStockThemes,
  formatNumber,
  isNumberRank,
  parseHistoryList,
  parseStockList,
  parseYesterdayList,
  type RankingPayload,
  type RankingRow,
  type StockMarksIndex,
  isStockMarked,
} from '../dashboard';
import { errorText, fetchWatchlist, resolveStockSymbol, type WatchlistData } from '../watchlist';
import { dashboardWrite } from './admin';

export interface StockOpenHandler {
  (code: string | null | undefined, name: string | null | undefined): void;
}

interface Props {
  data: RankingPayload | null;
  loading: boolean;
  error: string;
  apiBase: string;
  childView: string | null;
  onChildView: (theme: string | null) => void;
  onRetry: () => void;
  onOpenStock: StockOpenHandler;
  onAdjustRole?: (theme: string) => void;
  marks: StockMarksIndex;
  canEdit?: boolean;
  onRecentChanged?: () => void;
}

function Star({ marked }: { marked: boolean }) {
  return marked ? (
    <span className="stock-star" title="已标注">
      ★
    </span>
  ) : null;
}

function RankBadge({ rank }: { rank: unknown }) {
  if (!isNumberRank(rank)) return <div className="rank-badge rank--other">—</div>;
  const topClass = rank <= 3 ? ` rank--top${rank}` : '';
  return <div className={`rank-badge${topClass}`}>{rank}</div>;
}

function Metric({ label, value, accent }: { label: string; value: unknown; accent?: boolean }) {
  return (
    <div className={accent ? 'metric metric--score' : 'metric'}>
      <span className="metric-label">{label}</span>
      <span className="metric-value">{formatNumber(value)}</span>
    </div>
  );
}

function StockTags({
  raw,
  variant,
  marks,
  changes,
  weak,
  ths,
  manual,
  onOpenStock,
}: {
  raw: unknown;
  variant: 'leader' | 'normal' | 'other';
  marks: StockMarksIndex;
  changes?: Record<string, number | null>;
  weak?: string[];
  ths?: string[];
  manual?: string[];
  onOpenStock: StockOpenHandler;
}) {
  const items = parseStockList(raw);
  const weakSet = new Set(weak || []);
  const thsSet = new Set(ths || []);
  const manualSet = new Set(manual || []);
  if (items.length === 0) {
    return (
      <span className={variant === 'other' ? 'role-empty role-empty--other' : 'role-empty'}>—</span>
    );
  }
  return (
    <div className={`tag-list tag-list--${variant}`}>
      {items.map((item, index) => {
        const target = item.target || item.name;
        const marked = isStockMarked(marks, null, target);
        const rawChange = changes ? changes[target] ?? changes[item.name] : undefined;
        const changeNum = rawChange === null || rawChange === undefined ? null : Number(rawChange);
        const change = changeNum !== null && Number.isFinite(changeNum) ? changeNum : null;
        return (
          <div
            key={`${target}-${index}`}
            className={`stock-tag stock-tag--${variant}${marked ? ' is-starred' : ''}`}
          >
            <Star marked={marked} />
            <span
              className="stock-name stock-name--chart"
              data-stock-name={target}
              title="点击查看分时"
              onClick={() => onOpenStock(null, target)}
            >
              {item.name}
            </span>
            {variant !== 'other' && manualSet.has(item.name) && (
              <em className="stock-manual" title="手工指定归属">
                手工
              </em>
            )}
            {variant !== 'other' && weakSet.has(item.name) && (
              <em className="stock-weak" title="题材归因较弱（热度区间 1/10–1/5）">
                弱
              </em>
            )}
            {variant !== 'other' && thsSet.has(item.name) && (
              <em className="stock-ths" title="同花顺兜底归属（东财无题材）">
                同花顺
              </em>
            )}
            {item.board !== null && (
              <span className={`stock-board board--${boardLevel(item.board)}`}>
                ({item.board}板)
              </span>
            )}
            <span className={`stock-change change--${changeClass(change)}`}>
              {changeText(change)}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function HistoryTags({
  raw,
  marks,
  onOpenStock,
}: {
  raw: unknown;
  marks: StockMarksIndex;
  onOpenStock: StockOpenHandler;
}) {
  const items = parseHistoryList(raw);
  if (items.length === 0) return <span className="role-empty">—</span>;
  return (
    <div className="tag-list tag-list--history">
      {items.map((item, index) => {
        const marked = isStockMarked(marks, null, item.name);
        return (
          <div
            key={`${item.name}-${index}`}
            className={`stock-tag stock-tag--history${marked ? ' is-starred' : ''}`}
          >
            <Star marked={marked} />
            <span
              className="stock-name stock-name--chart"
              data-stock-name={item.name}
              title="点击查看分时"
              onClick={() => onOpenStock(null, item.name)}
            >
              {item.name}
            </span>
            <span className={`stock-change change--${changeClass(item.change)}`}>
              {changeText(item.change)}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function YesterdayTags({
  raw,
  marks,
  onOpenStock,
}: {
  raw: unknown;
  marks: StockMarksIndex;
  onOpenStock: StockOpenHandler;
}) {
  const items = parseYesterdayList(raw);
  if (items.length === 0) return <span className="role-empty">—</span>;
  return (
    <div className="tag-list tag-list--yesterday">
      {items.map((item, index) => {
        const marked = isStockMarked(marks, null, item.name);
        return (
          <div
            key={`${item.name}-${index}`}
            className={`stock-tag stock-tag--yesterday${marked ? ' is-starred' : ''}`}
          >
            <Star marked={marked} />
            <span
              className="stock-name stock-name--chart"
              data-stock-name={item.name}
              title="点击查看分时"
              onClick={() => onOpenStock(null, item.name)}
            >
              {item.name}
            </span>
            {item.board !== null && (
              <span className={`stock-board board--${boardLevel(item.board)}`}>
                {item.board}板
              </span>
            )}
            <span className={`stock-change change--${changeClass(item.change)}`}>
              {changeText(item.change)}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function BrokenTags({
  row,
  available,
  marks,
  onOpenStock,
}: {
  row: RankingRow;
  available: boolean;
  marks: StockMarksIndex;
  onOpenStock: StockOpenHandler;
}) {
  if (!available) {
    return (
      <span className="role-empty" title="该日期没有炸板数据">
        —
      </span>
    );
  }
  const count = Number(row['炸板数']) || 0;
  if (count === 0) return <div className="broken-summary">0 只</div>;
  const rate = row['炸板率'];
  let summary = `${count} 只`;
  if (rate !== null && rate !== undefined && Number.isFinite(Number(rate))) {
    summary += ` · ${Number(rate).toFixed(1)}%`;
  }
  const items = Array.isArray(row['炸板股']) ? row['炸板股'] : [];
  return (
    <>
      <div className="broken-summary">{summary}</div>
      <div className="tag-list tag-list--broken">
        {items.map((item, index) => {
          if (!item) return null;
          const change = item.change_pct === null || item.change_pct === undefined
            ? null
            : Number(item.change_pct);
          const marked = isStockMarked(marks, item.code, item.name);
          return (
            <div
              key={`${item.code}-${index}`}
              className={`stock-tag stock-tag--broken${marked ? ' is-starred' : ''}`}
            >
              <Star marked={marked} />
              <span
                className="stock-name stock-name--chart"
                data-stock-code={item.code}
                data-stock-name={item.name}
                title="点击查看分时"
                onClick={() => onOpenStock(item.code, item.name)}
              >
                {item.name}
              </span>
              {item.manual && (
                <em className="stock-manual" title="手工指定归属">
                  手工
                </em>
              )}
              {item.ths && (
                <em className="stock-ths" title="同花顺兜底归属（东财无题材）">
                  同花顺
                </em>
              )}
              <span className={`stock-change change--${changeClass(Number.isFinite(change) ? change : null)}`}>
                {changeText(Number.isFinite(change) ? change : null)}
              </span>
              <span className="broken-count">炸{Number(item.break_count) || 0}次</span>
            </div>
          );
        })}
      </div>
    </>
  );
}

function StrongTags({
  items,
  marks,
  onOpenStock,
}: {
  items: RankingRow['强势股'];
  marks: StockMarksIndex;
  onOpenStock: StockOpenHandler;
}) {
  if (!Array.isArray(items) || items.length === 0) return <span className="role-empty">—</span>;
  return (
    <div className="tag-list tag-list--strong">
      {items.map((item, index) => {
        const code = item?.code ? String(item.code) : '';
        const name = item && (item.name || item.code) ? String(item.name || item.code) : '';
        if (!name) return null;
        let added = item?.added_date ? String(item.added_date) : '';
        if (/^\d{8}$/.test(added)) added = `${added.slice(4, 6)}-${added.slice(6, 8)}`;
        const change = item?.change_pct !== null && item?.change_pct !== undefined
          ? Number(item.change_pct)
          : null;
        const marked = isStockMarked(marks, code, name);
        return (
          <div
            key={`${code}-${index}`}
            className={`stock-tag stock-tag--strong${marked ? ' is-starred' : ''}`}
          >
            <Star marked={marked} />
            <span className="strong-flag">强</span>
            <span
              className="stock-name stock-name--chart"
              data-stock-code={code}
              data-stock-name={name}
              title="点击查看走势"
              onClick={() => onOpenStock(code, name)}
            >
              {name}
            </span>
            {added && (
              <span className="stock-date" title="添加日期">
                {added}
              </span>
            )}
            <span className={`stock-change change--${changeClass(Number.isFinite(change) ? change : null)}`}>
              {changeText(Number.isFinite(change) ? change : null)}
            </span>
            {code && <span className="stock-code">{code}</span>}
          </div>
        );
      })}
    </div>
  );
}

function RecentTags({
  items,
  marks,
  onOpenStock,
  canEdit,
  onRemove,
}: {
  items: RankingRow['近期'];
  marks: StockMarksIndex;
  onOpenStock: StockOpenHandler;
  canEdit?: boolean;
  onRemove?: (code: string, name: string) => void;
}) {
  if (!Array.isArray(items) || items.length === 0) return <span className="role-empty">—</span>;
  return (
    <div className="tag-list tag-list--recent">
      {items.map((item, index) => {
        const code = item?.code ? String(item.code) : '';
        const name = item && (item.name || item.code) ? String(item.name || item.code) : '';
        if (!name) return null;
        const change = item?.change_pct !== null && item?.change_pct !== undefined
          ? Number(item.change_pct)
          : null;
        const marked = isStockMarked(marks, code, name);
        return (
          <div
            key={`${code}-${index}`}
            className={`stock-tag stock-tag--recent${marked ? ' is-starred' : ''}`}
          >
            <Star marked={marked} />
            <span
              className="stock-name stock-name--chart"
              data-stock-code={code}
              data-stock-name={name}
              title="点击查看走势"
              onClick={() => onOpenStock(code, name)}
            >
              {name}
            </span>
            <span className={`stock-change change--${changeClass(Number.isFinite(change) ? change : null)}`}>
              {changeText(Number.isFinite(change) ? change : null)}
            </span>
            {code && <span className="stock-code">{code}</span>}
            {canEdit && (
              <button
                className="recent-remove-btn"
                type="button"
                title="从近期移除"
                onClick={(event) => {
                  event.stopPropagation();
                  onRemove?.(code, name);
                }}
              >
                ×
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}

function ChildChips({
  row,
  data,
  childView,
  onChildView,
}: {
  row: RankingRow;
  data: RankingPayload;
  childView: string | null;
  onChildView: (theme: string | null) => void;
}) {
  if (row['子板块'] === true) {
    const parent = row['父题材'] || '';
    return (
      <div className="child-chips">
        <button
          className="child-chip child-chip--back"
          type="button"
          data-child-back={parent}
          title="收起子板块"
          onClick={() => onChildView(null)}
        >
          ‹ {parent}
        </button>
      </div>
    );
  }
  const all = data.children || {};
  const theme = row['题材'] || '';
  const list = all[theme] || [];
  if (!list.length) return null;
  return (
    <div className="child-chips">
      {list.map((name) => (
        <button
          key={name}
          className={name === childView ? 'child-chip is-active' : 'child-chip'}
          type="button"
          data-child-theme={name}
          onClick={() => onChildView(name === childView ? null : name)}
        >
          {name}
        </button>
      ))}
    </div>
  );
}

function ThemeRow({
  row,
  data,
  marks,
  childView,
  onOpenStock,
  onAdjustRole,
  onChildView,
  canEdit,
  onAddRecent,
  onRemoveRecent,
}: {
  row: RankingRow;
  data: RankingPayload;
  marks: StockMarksIndex;
  childView: string | null;
  onOpenStock: StockOpenHandler;
  onAdjustRole?: (theme: string) => void;
  onChildView: (theme: string | null) => void;
  canEdit?: boolean;
  onAddRecent?: (theme: string) => void;
  onRemoveRecent?: (code: string, name: string) => void;
}) {
  const isChild = row['子板块'] === true;
  const isOther = !isChild && !isNumberRank(row['排名']);
  const theme = row['题材'] || '';
  return (
    <div className={`row${isOther ? ' row--other' : ''}${isChild ? ' row--child' : ''}`}>
      <div className="cell theme-cell">
        <div className="theme-head">
          {isChild ? <span className="rank-badge rank-badge--child">子</span> : <RankBadge rank={row['排名']} />}
          <div className="theme-title-wrap">
            <div className="theme-name-line">
              <span className="theme-name">{theme}</span>
              {isOther && <span className="other-tag">未归类</span>}
              {!isOther && onAdjustRole && (
                <button
                  className="role-edit-btn"
                  type="button"
                  data-theme-role-edit={theme}
                  title="拖拽调整龙头 / 中军 / 跟风（仅最新交易日可保存）"
                  onClick={() => onAdjustRole(theme)}
                >
                  调整
                </button>
              )}
            </div>
            {isOther ? (
              <span className="theme-caption">未归入指定题材的涨停股</span>
            ) : (
              <span className="theme-caption">
                {isChild ? '子板块 · ' : ''}
                热度 {formatNumber(row['合计热度'])} · 连板和 {formatNumber(row['连板高度和'])}
              </span>
            )}
            <ChildChips row={row} data={data} childView={childView} onChildView={onChildView} />
          </div>
        </div>
        <div className="metrics">
          <Metric label="涨停" value={row['涨停数']} />
          <Metric label="最高板" value={row['最高板']} />
          <Metric label="评分" value={row['评分']} accent />
        </div>
      </div>
      <div className="cell role-cell role-recent">
        <div className="recent-cell">
          <RecentTags
            items={row['近期']}
            marks={marks}
            onOpenStock={onOpenStock}
            canEdit={canEdit}
            onRemove={(code, name) => onRemoveRecent?.(code, name)}
          />
          {canEdit && (
            <button
              className="recent-add-btn"
              type="button"
              title={theme && theme !== '其它' ? `加入近期并手工归属到「${theme}」` : '加入近期'}
              onClick={() => onAddRecent?.(theme || '其它')}
            >
              ＋
            </button>
          )}
        </div>
      </div>
      <div className="cell role-cell role-leader">
        <StockTags
          raw={row['龙头']}
          variant={isOther ? 'other' : 'leader'}
          marks={marks}
          changes={data.stock_changes}
          weak={row['弱归属']}
          ths={row['同花顺归属']}
          manual={row['手工归属']}
          onOpenStock={onOpenStock}
        />
      </div>
      <div className="cell role-cell role-history">
        <HistoryTags raw={row['历史龙头']} marks={marks} onOpenStock={onOpenStock} />
      </div>
      <div className="cell role-cell role-yesterday">
        <YesterdayTags raw={row['近三日涨停表现']} marks={marks} onOpenStock={onOpenStock} />
      </div>
      <div className="cell role-cell role-mid">
        <StockTags
          raw={row['中军']}
          variant={isOther ? 'other' : 'normal'}
          marks={marks}
          changes={data.stock_changes}
          weak={row['弱归属']}
          ths={row['同花顺归属']}
          manual={row['手工归属']}
          onOpenStock={onOpenStock}
        />
      </div>
      <div className="cell role-cell role-follow">
        <StockTags
          raw={isOther ? row['成分股'] : row['跟风']}
          variant={isOther ? 'other' : 'normal'}
          marks={marks}
          changes={data.stock_changes}
          weak={row['弱归属']}
          ths={row['同花顺归属']}
          manual={row['手工归属']}
          onOpenStock={onOpenStock}
        />
      </div>
      <div className="cell role-cell role-strong">
        <StrongTags items={row['强势股']} marks={marks} onOpenStock={onOpenStock} />
      </div>
      <div className="cell role-cell role-broken">
        <BrokenTags
          row={row}
          available={data.broken_available === true}
          marks={marks}
          onOpenStock={onOpenStock}
        />
      </div>
    </div>
  );
}

const TABLE_HEAD = (
  <div className="table-head">
    <div className="th th--theme">
      <span className="th-title">题材</span>
      <span className="th-sub">排名 / 关键指标</span>
    </div>
    <div className="th th--recent">
      <span className="th-title">近期</span>
      <span className="th-sub">自选·近期 · 手动可调</span>
    </div>
    <div className="th th--leader">
      <div className="th-leader-line">
        <span className="th-title">龙头</span>
        <span className="th-flag">核心</span>
      </div>
      <span className="th-sub">最高连板 · 领涨</span>
    </div>
    <div className="th th--history">
      <span className="th-title">历史龙头</span>
      <span className="th-sub">前3日龙头 · 今日表现</span>
    </div>
    <div className="th th--yesterday">
      <span className="th-title">近三日涨停表现</span>
      <span className="th-sub">近3日涨停 · 今日涨跌</span>
    </div>
    <div className="th">
      <span className="th-title">中军</span>
      <span className="th-sub">大成交 · 大市值</span>
    </div>
    <div className="th">
      <span className="th-title">其他</span>
      <span className="th-sub">跟涨 · 未归类</span>
    </div>
    <div className="th th--strong">
      <span className="th-title">强势股</span>
      <span className="th-sub">近七日添加 · 非涨停也可</span>
    </div>
    <div className="th th--broken">
      <span className="th-title">炸板</span>
      <span className="th-sub">仍开板 · 炸板率</span>
    </div>
  </div>
);

function Skeleton() {
  return (
    <div className="table-scroll">
      <div className="table-inner">
        {TABLE_HEAD}
        {[0, 1, 2, 3].map((row) => (
          <div className="row skeleton-row" key={row}>
            <div className="cell theme-cell">
              <div className="skeleton-theme">
                <div className="sk sk-rank" />
                <div className="skeleton-lines">
                  <div className="sk sk-title" />
                  <div className="sk sk-caption" />
                </div>
              </div>
              <div className="skeleton-metrics">
                <div className="sk sk-metric" />
                <div className="sk sk-metric" />
                <div className="sk sk-metric" />
              </div>
            </div>
            {[0, 1, 2, 3, 4, 5, 6, 7].map((cell) => (
              <div className="cell role-cell" key={cell}>
                <div className="skeleton-tags">
                  <div className="sk sk-tag" />
                  <div className="sk sk-tag sk-tag--short" />
                </div>
              </div>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}

export default function RankingTab({
  data,
  loading,
  error,
  apiBase,
  childView,
  onChildView,
  onRetry,
  onOpenStock,
  onAdjustRole,
  marks,
  canEdit,
  onRecentChanged,
}: Props) {
  const { message, modal } = AntdApp.useApp();
  const [recentTheme, setRecentTheme] = useState<string | null>(null);
  const [recentInput, setRecentInput] = useState('');
  const [recentBusy, setRecentBusy] = useState(false);

  const openRecentAdd = (theme: string) => {
    setRecentTheme(theme);
    setRecentInput('');
  };

  const closeRecentAdd = () => {
    if (recentBusy) return;
    setRecentTheme(null);
  };

  const addRecentStocks = async () => {
    const theme = recentTheme;
    if (!theme || recentBusy) return;
    const tokens = recentInput
      .split(/[,，、\s]+/)
      .map((item) => item.trim())
      .filter(Boolean);
    if (!tokens.length) {
      message.warning('请输入股票代码或名称');
      return;
    }
    setRecentBusy(true);
    try {
      const watch = await fetchWatchlist(apiBase);
      const recentGroup = (watch.groups || []).find((group) => group.name === '近期');
      if (!recentGroup) {
        throw new Error('未找到「近期」分组，请先在「我的自选」中创建「近期」分组');
      }
      const added: string[] = [];
      const failed: string[] = [];
      for (const token of tokens) {
        try {
          const symbol = await resolveStockSymbol(apiBase, token);
          const code = symbol.code;
          const existing = (watch.stocks || []).find((stock) => stock.code === code);
          const name = existing?.name || symbol.name || token;
          const groupIds = existing
            ? Array.from(new Set([...(existing.group_ids || []).map(Number), recentGroup.id]))
            : [recentGroup.id];
          await dashboardWrite(apiBase, '/api/watchlist/stocks', 'POST', {
            code,
            name,
            group_ids: groupIds,
          });
          if (theme !== '其它') {
            const cfg = await fetchStockThemes(apiBase, { code });
            const manual = Array.isArray(cfg.manual) ? cfg.manual : [];
            const exclude = (Array.isArray(cfg.exclude) ? cfg.exclude : []).filter(
              (item) => item !== theme,
            );
            if (!manual.includes(theme)) {
              await dashboardWrite(apiBase, '/api/stock-themes', 'PUT', {
                date: cfg.editable_date || cfg.date,
                code: cfg.code || code,
                name: cfg.name || name,
                manual: [...manual, theme],
                exclude,
              });
            }
          }
          added.push(name);
        } catch (error) {
          failed.push(`${token}（${errorText(error)}）`);
        }
      }
      if (added.length) {
        message.success(
          `已加入近期：${added.join('、')}${theme !== '其它' ? `（归属「${theme}」）` : ''}`,
        );
      }
      if (failed.length) {
        message.error(`以下标的未加入：${failed.join('；')}`);
      }
      if (added.length) {
        setRecentTheme(null);
        onRecentChanged?.();
      }
    } catch (error) {
      message.error(`加入近期失败：${errorText(error)}`);
    } finally {
      setRecentBusy(false);
    }
  };

  const removeRecentStock = async (code: string, name: string) => {
    let watch: WatchlistData;
    try {
      watch = await fetchWatchlist(apiBase);
    } catch (error) {
      message.error(`读取自选失败：${errorText(error)}`);
      return;
    }
    const recentGroup = (watch.groups || []).find((group) => group.name === '近期');
    const observeGroup = (watch.groups || []).find((group) => group.name === '观察');
    const existing = (watch.stocks || []).find((stock) => stock.code === code);
    if (!recentGroup || !existing) {
      message.warning('该标的已不在「近期」中，请刷新后重试');
      return;
    }
    let joinObserve = false;
    if (observeGroup) {
      joinObserve = await new Promise<boolean>((resolve) => {
        modal.confirm({
          title: `将「${name}」从「近期」移出，是否加入「观察」组？`,
          content: '选择“是”将加入「观察」组并保留在自选；选择“否”仅从「近期」移出。',
          okText: '是，加入观察',
          cancelText: '否',
          centered: true,
          closable: false,
          maskClosable: false,
          keyboard: false,
          onOk: () => resolve(true),
          onCancel: () => resolve(false),
        });
      });
    }
    try {
      const groupIds = (existing.group_ids || [])
        .map(Number)
        .filter((id) => id !== recentGroup.id);
      if (joinObserve && observeGroup) groupIds.push(observeGroup.id);
      await dashboardWrite(apiBase, '/api/watchlist/stocks', 'POST', {
        code: existing.code,
        name: existing.name || name,
        group_ids: Array.from(new Set(groupIds)),
      });
      const cfg = await fetchStockThemes(apiBase, { code: existing.code });
      const hasMapping =
        (Array.isArray(cfg.manual) && cfg.manual.length > 0) ||
        (Array.isArray(cfg.exclude) && cfg.exclude.length > 0);
      if (hasMapping) {
        await dashboardWrite(apiBase, '/api/stock-themes', 'PUT', {
          date: cfg.editable_date || cfg.date,
          code: cfg.code || existing.code,
          name: cfg.name || existing.name || name,
          manual: [],
          exclude: [],
        });
      }
      message.success(
        joinObserve
          ? `已从「近期」移至「观察」：${name}`
          : `已从「近期」移出：${name}`,
      );
      onRecentChanged?.();
    } catch (error) {
      message.error(`移除失败：${errorText(error)}`);
    }
  };

  if (error && !data) {
    return (
      <div className="state state--error">
        <span className="state-title">数据加载失败</span>
        <span className="state-detail">{error}</span>
        <span className="state-hint">
          请确认远程 FastAPI 可正常访问（当前 API：{apiBase}），且最新交易日数据已刷新。可在地址栏追加
          ?api=http://&lt;IP&gt;:&lt;端口&gt; 切换后端。
        </span>
        <button className="retry-btn" type="button" onClick={onRetry}>
          重试
        </button>
      </div>
    );
  }
  if (loading && !data) return <Skeleton />;
  if (!data || data.ranking.length === 0) {
    return (
      <div className="state">
        <span className="state-title">暂无题材排名数据</span>
        <span className="state-detail">
          查询日期未返回任何题材记录。请确认该交易日数据已刷新。
        </span>
      </div>
    );
  }

  const childRanking = data.child_ranking || {};
  const childrenMap = data.children || {};
  const rows: RankingRow[] = [];
  let expandedParent = '';
  let expandedChildCount = 0;
  data.ranking.forEach((row) => {
    rows.push(row);
    if (!childView) return;
    const parent = row['题材'] || '';
    const siblings = childrenMap[parent] || [];
    if (!siblings.includes(childView)) return;
    expandedParent = parent;
    const ordered = siblings
      .filter((name) => childRanking[name])
      .sort((a, b) => {
        const diff =
          Number(childRanking[b]['涨停数'] || 0) - Number(childRanking[a]['涨停数'] || 0);
        return diff !== 0
          ? diff
          : Number(childRanking[b]['评分'] || 0) - Number(childRanking[a]['评分'] || 0);
      });
    expandedChildCount = ordered.length;
    ordered.forEach((name) => rows.push(childRanking[name]));
  });
  if (childView && childRanking[childView] && !expandedParent) {
    rows.push(childRanking[childView]);
  }

  const childRow = childView ? childRanking[childView] : null;
  const viewNote =
    childRow && expandedParent
      ? `已展开「${expandedParent}」的全部子板块（子板块不参与排名）；再次点击高亮的子板块或「‹ 父板块」收起。`
      : '';

  return (
    <>
      <div className="table-scroll">
        <div className="table-inner">
          {TABLE_HEAD}
          {rows.map((row, index) => (
            <ThemeRow
              key={`${row['题材'] || 'row'}-${index}`}
              row={row}
              data={data}
              marks={marks}
              childView={childView}
              onOpenStock={onOpenStock}
              onAdjustRole={onAdjustRole}
              onChildView={onChildView}
              canEdit={canEdit}
              onAddRecent={openRecentAdd}
              onRemoveRecent={(code, name) => void removeRecentStock(code, name)}
            />
          ))}
        </div>
      </div>
      <div className="table-foot">
        <span className="foot-note">
          {viewNote ? `${viewNote} ` : ''}
          评分 = 涨停数×3 + min(最高板, 3)×5 + 连板高度和 + 合计热度×0.01（单只成员热度最多计 1000）。
          红色徽标代表 5 板及以上；历史龙头取前 3 个交易日龙头，近三日涨停表现统计前 3
          个交易日涨停股（剔除今日已涨停）的今日涨跌；“其他”栏展示跟涨股，未归入指定题材的涨停股汇总在“其它”行；炸板列统计批次生成时点仍未封住的个股（不是涨停股的炸板次数），不计入评分，无数据时显示“—”。
        </span>
        <span className="foot-count">
          共 {data.ranking.length} 行
          {expandedChildCount ? `（含 ${expandedChildCount} 个子板块）` : ''}
        </span>
      </div>
      {recentTheme && (
        <Modal
          open
          title={`加入近期${recentTheme !== '其它' ? ` · ${recentTheme}` : ''}`}
          okText="加入"
          cancelText="取消"
          confirmLoading={recentBusy}
          onOk={() => void addRecentStocks()}
          onCancel={closeRecentAdd}
          destroyOnClose
        >
          <div className="recent-add-modal">
            <p className="recent-add-hint">
              输入股票代码或名称（逗号 / 空格分隔）；加入自选「近期」分组
              {recentTheme !== '其它' ? `，并手工归属到「${recentTheme}」` : ''}。
            </p>
            <Input
              autoFocus
              disabled={recentBusy}
              value={recentInput}
              onChange={(event) => setRecentInput(event.target.value)}
              onPressEnter={() => void addRecentStocks()}
              placeholder="如 600000 或 浦发银行"
            />
          </div>
        </Modal>
      )}
    </>
  );
}
