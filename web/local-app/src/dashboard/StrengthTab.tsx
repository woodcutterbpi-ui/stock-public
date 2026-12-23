import { useMemo, useRef, useState } from 'react';
import {
  formatAmount,
  isStockMarked,
  pctText,
  type StrengthHistoryPayload,
  type StrengthHistorySeries,
  type StrengthPayload,
  type StrengthStock,
  type StockMarksIndex,
} from '../dashboard';
import type { StockOpenHandler } from './RankingTab';

const STG_HEAD = (
  <div className="stg-head">
    <span>#</span>
    <span>题材</span>
    <span>进攻分</span>
    <span className="stg-cell--num">评分</span>
    <span className="stg-cell--num">涨停</span>
    <span className="stg-cell--num">新增5m</span>
    <span className="stg-cell--num">炸板率</span>
    <span className="stg-cell--num">最高板</span>
    <span className="stg-cell--num">封板率</span>
    <span className="stg-cell--num">成交占比</span>
    <span className="stg-cell--num">昨溢价</span>
    <span>龙头</span>
  </div>
);

const TRADE_STATE_TEXT: Record<string, string> = {
  pre_open: '未开盘',
  trading: '交易中',
  lunch: '午间休市',
  closed: '已收盘',
};

const CHART_COLORS = [
  '#d33a44',
  '#2f6fd0',
  '#e08a1e',
  '#1f8a4c',
  '#8a5bd0',
  '#0f9aa8',
  '#c2477f',
  '#6b7280',
  '#a4761b',
  '#9b5a2e',
  '#4a566e',
];
const CHART_W = 1000;
const CHART_H = 260;
const PAD = { l: 44, r: 16, t: 16, b: 30 };
const SESSION_START = 9 * 60 + 25;
const SESSION_MORNING_END = 11 * 60 + 30;
const SESSION_AFTERNOON_START = 13 * 60;
const SESSION_END = 15 * 60;
const SESSION_TOTAL =
  SESSION_MORNING_END - SESSION_START + (SESSION_END - SESSION_AFTERNOON_START);

function sessionMinute(text: string): number {
  const parts = String(text || '').split(':');
  return (Number(parts[0]) || 0) * 60 + (Number(parts[1]) || 0);
}

function sessionOffset(text: string): number {
  const minute = sessionMinute(text);
  if (minute <= SESSION_MORNING_END) return Math.max(0, minute - SESSION_START);
  const morning = SESSION_MORNING_END - SESSION_START;
  return morning + Math.max(0, minute - SESSION_AFTERNOON_START);
}

function chartX(text: string): number {
  const plotWidth = CHART_W - PAD.l - PAD.r;
  const offset = Math.max(0, Math.min(SESSION_TOTAL, sessionOffset(text)));
  return PAD.l + (offset / SESSION_TOTAL) * plotWidth;
}

function chartY(value: number): number {
  const plotHeight = CHART_H - PAD.t - PAD.b;
  const score = Math.max(0, Math.min(100, Number(value) || 0));
  return PAD.t + (1 - score / 100) * plotHeight;
}

function strengthStatus(data: StrengthPayload | null): { cls: string; text: string } {
  const status = data ? data.status : 'empty';
  if (status === 'ok') return { cls: 'ok', text: '采集中' };
  if (status === 'stale') return { cls: 'warn', text: '快照滞后' };
  if (status === 'error') return { cls: 'error', text: '采集异常' };
  if (status === 'disabled') return { cls: 'idle', text: '采集关闭' };
  return { cls: 'idle', text: '暂无快照' };
}

export function strengthSnapshotText(data: StrengthPayload | null): string {
  if (!data?.snapshot_ts) return '暂无快照';
  const parts = [`快照 ${data.snapshot_time || '—'}`];
  let age = data.age_seconds;
  if (age !== null && age !== undefined && Number.isFinite(Number(age))) {
    age = Number(age);
    if (age < 60) parts.push(`${age} 秒前`);
    else if (age < 3600) parts.push(`${Math.floor(age / 60)} 分钟前`);
    else parts.push(`${Math.floor(age / 3600)} 小时前`);
  }
  const tradeState = TRADE_STATE_TEXT[data.trade_state || ''];
  if (tradeState) parts.push(tradeState);
  return parts.join(' · ');
}

export function strengthViewMeta(data: StrengthPayload | null) {
  const meta = strengthStatus(data);
  return {
    ...meta,
    note: data
      ? `${data.date ? `${data.date} · ` : ''}资金进攻强度 · ${strengthSnapshotText(data)}`
      : '资金进攻强度 · 加载中…',
  };
}

function Notes({ data, error }: { data: StrengthPayload | null; error: string }) {
  const notes: JSX.Element[] = [];
  if (error && data) {
    notes.push(
      <div className="stg-note stg-note--error" key="refresh">
        刷新失败：{error}（下方为上一份快照）
      </div>,
    );
  }
  if (!data) return <>{notes}</>;
  const collector = data.collector || {};
  if (data.status === 'error') {
    notes.push(
      <div className="stg-note stg-note--error" key="error">
        采集异常：{collector.error || '采集进程最近一次抓取失败'}
      </div>,
    );
  } else if (data.status === 'stale') {
    notes.push(
      <div className="stg-note stg-note--warn" key="stale">
        快照已 {Math.max(1, Math.round((Number(data.age_seconds) || 0) / 60))} 分钟未更新，请确认采集进程
        theme-intraday.service 正在运行。
      </div>,
    );
  }
  if (!data.enabled) {
    notes.push(
      data.snapshot_ts ? (
        <div className="stg-note stg-note--warn" key="disabled">
          盘中采集已关闭，当前展示最后一份快照（{data.snapshot_time || '—'}）。
        </div>
      ) : (
        <div className="stg-note stg-note--info" key="disabled">
          盘中采集未开启。勾选「盘中采集」后，采集进程会在 15 秒内开始抓取快照。
        </div>
      ),
    );
  } else if (data.trade_state === 'closed' && data.status === 'ok') {
    notes.push(
      <div className="stg-note stg-note--info" key="closed">
        已收盘，展示 {data.snapshot_time || '—'} 的收盘快照；下一交易日开盘后自动恢复采集。
      </div>,
    );
  }
  return <>{notes}</>;
}

function MarketChips({ market }: { market: StrengthPayload['market'] }) {
  if (!market) return null;
  const premium = Number(market.prev_premium);
  const premiumCls =
    Number.isFinite(premium) && premium !== 0 ? (premium > 0 ? 'stg-up' : 'stg-down') : '';
  const chip = (label: string, value: string, cls?: string) => (
    <span className="stg-mchip" key={label}>
      <span className="stg-mchip-label">{label}</span>
      <span className={cls ? `stg-mchip-value ${cls}` : 'stg-mchip-value'}>{value}</span>
    </span>
  );
  return (
    <div className="stg-market">
      {chip('涨停', String(market.limit_up ?? 0))}
      {chip('炸板', String(market.broken ?? 0))}
      {chip('炸板率', pctText(market.break_rate, 1))}
      {chip('昨涨停溢价', pctText(market.prev_premium, 2, true), premiumCls)}
      {chip('正收益占比', pctText(market.prev_positive, 1))}
      {chip('成交额', formatAmount(market.amount_sum))}
      {chip('其它', String(market.other_count ?? 0))}
    </div>
  );
}

function ScoreCell({ score }: { score: number | null | undefined }) {
  if (score === null || score === undefined) {
    return <span className="stg-flat">—</span>;
  }
  const num = Number(score);
  if (!Number.isFinite(num)) return <span className="stg-flat">—</span>;
  const value = Math.max(0, Math.min(100, num));
  return (
    <span className="stg-score">
      <b>{Math.round(value * 10) / 10}</b>
      <span className="stg-score-bar">
        <i style={{ width: `${value}%` }} />
      </span>
    </span>
  );
}

function RankScore({ score }: { score: number | null | undefined }) {
  if (score === null || score === undefined) {
    return <span className="stg-flat">—</span>;
  }
  const num = Number(score);
  return Number.isFinite(num) ? <>{(Math.round(num * 10) / 10).toFixed(1)}</> : <span className="stg-flat">—</span>;
}

function SignedPct({ value }: { value: number | null | undefined }) {
  if (value === null || value === undefined) {
    return <span className="stg-flat">—</span>;
  }
  const num = Number(value);
  if (!Number.isFinite(num)) return <span className="stg-flat">—</span>;
  if (num > 0) return <span className="stg-up">{pctText(num, 2, true)}</span>;
  if (num < 0) return <span className="stg-down">{pctText(num, 2)}</span>;
  return <span className="stg-flat">0%</span>;
}

function TopStocks({
  stocks,
  marks,
  onOpenStock,
}: {
  stocks?: StrengthStock[];
  marks: StockMarksIndex;
  onOpenStock: StockOpenHandler;
}) {
  if (!stocks || !stocks.length) return <span className="stg-flat">—</span>;
  return (
    <span className="stg-tags">
      {stocks.map((stock, index) => {
        const board = Number(stock.board) || 0;
        const marked = isStockMarked(marks, stock.code, stock.name);
        return (
          <span key={`${stock.code || stock.name}-${index}`}>
            <span
              className={`stg-tag stg-tag--stock${marked ? ' is-starred' : ''}`}
              data-stock-code={stock.code || ''}
              data-stock-name={stock.name || ''}
              title="点击查看分时"
              onClick={() => onOpenStock(stock.code, stock.name)}
            >
              {marked && (
                <span className="stock-star" title="已标注">
                  ★
                </span>
              )}
              {stock.name || ''}
            </span>
            {board > 1 && <span className="stg-tag stg-tag--board">{board}板</span>}
          </span>
        );
      })}
    </span>
  );
}

function ThemeRow({
  row,
  marks,
  onOpenStock,
}: {
  row: NonNullable<StrengthPayload['themes']>[number];
  marks: StockMarksIndex;
  onOpenStock: StockOpenHandler;
}) {
  const rank = Number(row.rank) || 0;
  const top = rank > 0 && rank <= 3;
  return (
    <div className={`stg-row${top ? ' stg-row--top' : ''}`}>
      <span className="stg-cell">
        <span className={`stg-rank${top ? ' stg-rank--top' : ''}`}>{rank}</span>
      </span>
      <span className="stg-cell">
        <span className="stg-theme-name">{row.theme}</span>
      </span>
      <span className="stg-cell">
        <ScoreCell score={row.attack_score} />
      </span>
      <span className="stg-cell stg-cell--num">
        <RankScore score={row.rank_score} />
      </span>
      <span className="stg-cell stg-cell--num">{row.limit_up_count || 0}</span>
      <span className="stg-cell stg-cell--num">
        {Number(row.new_5m) > 0 ? (
          <span className="stg-new">+{row.new_5m}</span>
        ) : (
          <span className="stg-flat">0</span>
        )}
      </span>
      <span className="stg-cell stg-cell--num">{pctText(row.break_rate, 1)}</span>
      <span className="stg-cell stg-cell--num">{row.max_board || 0}板</span>
      <span className="stg-cell stg-cell--num">{pctText(row.seal_ratio, 1)}</span>
      <span className="stg-cell stg-cell--num">{pctText(row.amount_share, 1)}</span>
      <span className="stg-cell stg-cell--num">
        <SignedPct value={row.prev_premium} />
      </span>
      <span className="stg-cell">
        <TopStocks stocks={row.top_stocks} marks={marks} onOpenStock={onOpenStock} />
      </span>
    </div>
  );
}

interface ChartProps {
  history: StrengthHistoryPayload | null;
  historyError: string;
  hidden: Record<string, boolean>;
  onToggle: (theme: string) => void;
}

function StrengthChart({ history, historyError, hidden, onToggle }: ChartProps) {
  const plotRef = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<{ index: number; left: number } | null>(null);

  const items = useMemo(() => {
    if (!history || !Array.isArray(history.series)) return [];
    return history.series.map((series: StrengthHistorySeries, index: number) => {
      const explicit = hidden[series.theme];
      const rankVisible = series.rank !== null && series.rank !== undefined && Number(series.rank) <= 5;
      return {
        theme: series.theme,
        rank: series.rank,
        values: Array.isArray(series.values) ? series.values : [],
        color: CHART_COLORS[index % CHART_COLORS.length],
        off: explicit !== undefined ? Boolean(explicit) : !rankVisible,
      };
    });
  }, [history, hidden]);

  if (!history || !Array.isArray(history.times) || history.times.length < 2) {
    if (historyError) {
      return <div className="stg-chart-note">进攻分曲线加载失败：{historyError}</div>;
    }
    return null;
  }
  if (!items.length) return null;

  let visible = items.filter((item) => !item.off);
  if (!visible.length && !Object.keys(hidden).length) {
    visible = items.filter((_item, index) => index < 5);
  }
  const plotRight = CHART_W - PAD.r;
  const plotBottom = CHART_H - PAD.b;
  const times = history.times;

  const onMove = (event: React.MouseEvent<HTMLDivElement>) => {
    const plot = plotRef.current;
    if (!plot) return;
    const rect = plot.getBoundingClientRect();
    if (!rect.width) return;
    const viewX = ((event.clientX - rect.left) / rect.width) * CHART_W;
    let best = 0;
    let bestDist = Infinity;
    times.forEach((text, index) => {
      const dist = Math.abs(chartX(text) - viewX);
      if (dist < bestDist) {
        bestDist = dist;
        best = index;
      }
    });
    let left = event.clientX - rect.left + 14;
    if (left + 168 > rect.width) left = event.clientX - rect.left - 182;
    setHover({ index: best, left: Math.max(4, left) });
  };

  const hoverX = hover ? chartX(times[hover.index]) : 0;
  const tipItems = hover
    ? items
        .filter((item) => !item.off)
        .map((item) => {
          const value = item.values[hover.index];
          return {
            theme: item.theme,
            color: item.color,
            text:
              value === null || value === undefined
                ? '—'
                : (Math.round(Number(value) * 10) / 10).toFixed(1),
          };
        })
    : [];

  return (
    <div className="stg-chart">
      <div className="stg-chart-head">
        <div className="stg-chart-title">
          进攻分盘中曲线
          <span>
            {history.start_time || ''}–{history.end_time || ''} · {times.length} 个快照 · 点击图例切换
          </span>
        </div>
        <div className="stg-chart-hint">横截面百分位 · 0–100</div>
      </div>
      <div className="stg-chart-legend">
        {items.map((item) => (
          <button
            key={item.theme}
            type="button"
            className={`stg-chart-chip${item.off ? ' is-off' : ''}`}
            data-stg-theme={item.theme}
            onClick={() => onToggle(item.theme)}
          >
            <i style={{ background: item.color }} />
            {item.theme}
            {item.rank ? <b>{item.rank}</b> : null}
          </button>
        ))}
      </div>
      <div
        className="stg-chart-plot"
        ref={plotRef}
        onMouseMove={onMove}
        onMouseLeave={() => setHover(null)}
      >
        {visible.length ? (
          <svg
            className="stg-chart-svg"
            viewBox={`0 0 ${CHART_W} ${CHART_H}`}
            role="img"
            aria-label="进攻分盘中曲线"
          >
            {[0, 25, 50, 75, 100].map((value) => {
              const y = chartY(value);
              return (
                <g key={value}>
                  <line className="stg-chart-grid" x1={PAD.l} y1={y} x2={plotRight} y2={y} />
                  <text className="stg-chart-axis" x={PAD.l - 8} y={y + 4} textAnchor="end">
                    {value}
                  </text>
                </g>
              );
            })}
            {[
              ['09:30', '09:30'],
              ['10:30', '10:30'],
              ['11:30', '11:30/13:00'],
              ['14:00', '14:00'],
              ['15:00', '15:00'],
            ].map(([tick, label]) => {
              const x = chartX(tick);
              return (
                <g key={tick}>
                  <line className="stg-chart-grid" x1={x} y1={PAD.t} x2={x} y2={plotBottom} />
                  <text className="stg-chart-axis" x={x} y={CHART_H - 10} textAnchor="middle">
                    {label}
                  </text>
                </g>
              );
            })}
            {items.map((item) => {
              if (item.off) return null;
              let path = '';
              let pen = false;
              let lastIndex = -1;
              item.values.forEach((value, index) => {
                if (value === null || value === undefined || !times[index]) {
                  pen = false;
                  return;
                }
                const x = chartX(times[index]).toFixed(1);
                const y = chartY(value).toFixed(1);
                path += `${pen ? 'L' : 'M'}${x} ${y}`;
                pen = true;
                lastIndex = index;
              });
              if (!path) return null;
              return (
                <g key={`line-${item.theme}`}>
                  <path className="stg-chart-line" d={path} stroke={item.color} />
                  {lastIndex >= 0 && (
                    <circle
                      className="stg-chart-dot"
                      cx={chartX(times[lastIndex]).toFixed(1)}
                      cy={chartY(item.values[lastIndex] as number).toFixed(1)}
                      r="3.2"
                      fill={item.color}
                    />
                  )}
                </g>
              );
            })}
            {hover && (
              <line
                className="stg-chart-cross"
                x1={hoverX}
                y1={PAD.t}
                x2={hoverX}
                y2={plotBottom}
              />
            )}
          </svg>
        ) : (
          <div className="stg-chart-empty">已隐藏全部题材，点击图例恢复</div>
        )}
        {hover && tipItems.length > 0 && (
          <div className="stg-chart-tip" style={{ left: hover.left, top: 8 }}>
            <div className="stg-chart-tip-time">{times[hover.index]}</div>
            {tipItems.map((item) => (
              <div className="stg-chart-tip-row" key={item.theme}>
                <i style={{ background: item.color }} />
                <span>{item.theme}</span>
                <b>{item.text}</b>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

interface Props {
  data: StrengthPayload | null;
  history: StrengthHistoryPayload | null;
  historyError: string;
  loading: boolean;
  error: string;
  apiBase: string;
  onRetry: () => void;
  onOpenStock: StockOpenHandler;
  marks: StockMarksIndex;
  hidden: Record<string, boolean>;
  onToggleTheme: (theme: string) => void;
}

export default function StrengthTab({
  data,
  history,
  historyError,
  loading,
  error,
  apiBase,
  onRetry,
  onOpenStock,
  marks,
  hidden,
  onToggleTheme,
}: Props) {
  if (error && !data) {
    return (
      <div className="state state--error">
        <span className="state-title">数据加载失败</span>
        <span className="state-detail">{error}</span>
        <span className="state-hint">
          请确认 FastAPI 可正常访问（当前 API：{apiBase}）且采集进程已写入快照；历史日期没有日内数据。可在地址栏追加
          ?api=http://&lt;IP&gt;:&lt;端口&gt; 切换后端。
        </span>
        <button className="retry-btn" type="button" onClick={onRetry}>
          重试
        </button>
      </div>
    );
  }
  if (loading && !data) {
    return (
      <div className="state">
        <span className="state-title">数据加载中…</span>
      </div>
    );
  }
  if (!data) {
    return (
      <div className="state">
        <span className="state-title">暂无题材强度数据</span>
        <span className="state-hint">打开盘中采集后，快照会在交易时段内按周期生成。</span>
      </div>
    );
  }

  return (
    <div className="stg-wrap">
      <Notes data={data} error={error} />
      <MarketChips market={data.market} />
      <StrengthChart
        history={history}
        historyError={historyError}
        hidden={hidden}
        onToggle={onToggleTheme}
      />
      {(data.themes || []).length ? (
        <div className="stg-table-scroll">
          <div className="stg-table">
            {STG_HEAD}
            {(data.themes || []).map((row) => (
              <ThemeRow
                key={row.theme}
                row={row}
                marks={marks}
                onOpenStock={onOpenStock}
              />
            ))}
          </div>
        </div>
      ) : (
        <div className="state">
          <span className="state-title">暂无题材强度</span>
          <span className="state-hint">当前快照没有归属到已启用题材的涨停股。</span>
        </div>
      )}
      <div className="table-foot">
        <span className="foot-note">
          进攻分按涨停数、近 5 分钟新增、最高板、封板率、成交占比、昨涨停溢价、炸板率做横截面百分位加权，0–100。
          评分为题材排名同口径（涨停数×3 + 最高板×5（封顶 3 板）+ 连板高度和 + 合计热度×0.01，单只成员热度最多计 1000），随当前快照更新。
          打开或关闭采集需管理员权限；修改后采集进程 15 秒内生效。快照仅交易时段生成，历史日期无日内数据。
        </span>
        <span className="foot-count">{(data.themes ? data.themes.length : 0)} 个题材</span>
      </div>
    </div>
  );
}
