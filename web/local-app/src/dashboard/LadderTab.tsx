import { useState } from 'react';
import {
  boardLevel,
  formatAmount,
  formatNumber,
  formatRate,
  formatSealTime,
  isStockMarked,
  levelLabel,
  type LadderPayload,
  type LadderStock,
  type PromotionLevel,
  type PromotionStock,
  type StockMarksIndex,
} from '../dashboard';
import type { StockOpenHandler } from './RankingTab';

const PROMO_PREVIEW = 10;

function Star({ marked }: { marked: boolean }) {
  return marked ? (
    <span className="stock-star" title="已标注">
      ★
    </span>
  ) : null;
}

function StatChip({ label, value }: { label: string; value: unknown }) {
  return (
    <span className="ladder-stat">
      <span className="ladder-stat-label">{label}</span>
      <span className="ladder-stat-value">{String(value)}</span>
    </span>
  );
}

function ThemeTags({ themes }: { themes?: string[] }) {
  if (!themes || !themes.length) return null;
  const shown = themes.slice(0, 3);
  let text = shown.join(' / ');
  if (themes.length > shown.length) text += ` +${themes.length - shown.length}`;
  return (
    <span className="ladder-tags" title={themes.join('、')}>
      {text}
    </span>
  );
}

function LadderStockCard({
  stock,
  multi,
  marks,
  onOpenStock,
}: {
  stock: LadderStock;
  multi?: boolean;
  marks: StockMarksIndex;
  onOpenStock: StockOpenHandler;
}) {
  const turnover =
    stock.turnover === null || stock.turnover === undefined
      ? '—'
      : `${formatNumber(stock.turnover)}%`;
  let seal = formatSealTime(stock.first_seal);
  if (seal !== '—') seal = seal.slice(0, 5);
  const marked = isStockMarked(marks, stock.code, stock.name);
  return (
    <article
      className={`ladder-stock${marked ? ' is-starred' : ''}`}
      title={`${stock.code} · 点击查看分时`}
      data-code={stock.code}
      data-name={stock.name}
      onClick={() => onOpenStock(stock.code, stock.name)}
    >
      <Star marked={marked} />
      <span className="ladder-name">{stock.name}</span>
      {multi && (
        <span className="stock-board board--warm">
          {stock.stat_days}天{stock.stat_boards}板
        </span>
      )}
      <span className="ladder-meta">
        封{seal} · 炸{stock.break_count || 0} · 换{turnover} · {formatAmount(stock.amount)}
      </span>
      <ThemeTags themes={stock.themes} />
    </article>
  );
}

function LevelSection({
  board,
  count,
  stocks,
  marks,
  onOpenStock,
}: {
  board: number;
  count: number;
  stocks: LadderStock[];
  marks: StockMarksIndex;
  onOpenStock: StockOpenHandler;
}) {
  return (
    <section className="ladder-level">
      <header className="ladder-level-head">
        <span className={`ladder-level-title board--${boardLevel(board)}`}>
          {levelLabel(board)}
        </span>
        <span className="ladder-level-count">{count} 只</span>
      </header>
      <div className="ladder-grid">
        {stocks.map((stock) => (
          <LadderStockCard
            key={stock.code}
            stock={stock}
            marks={marks}
            onOpenStock={onOpenStock}
          />
        ))}
      </div>
    </section>
  );
}

function ChangePct({ value }: { value: number | null | undefined }) {
  if (value === null || value === undefined) {
    return <span className="promo-pct--flat">—</span>;
  }
  const num = Number(value);
  if (!Number.isFinite(num)) return <span className="promo-pct--flat">—</span>;
  const cls = num > 0 ? 'change--up' : num < 0 ? 'change--down' : 'promo-pct--flat';
  return (
    <span className={cls}>
      {num > 0 ? '+' : ''}
      {Math.round(num * 100) / 100}%
    </span>
  );
}

function PromoColumn({
  kind,
  stocks,
  marks,
  onOpenStock,
}: {
  kind: 'win' | 'lose';
  stocks: PromotionStock[];
  marks: StockMarksIndex;
  onOpenStock: StockOpenHandler;
}) {
  const [more, setMore] = useState(false);
  return (
    <div className={`promo-col promo-col--${kind}${more ? ' is-more' : ''}`}>
      <div className="promo-col-head">
        {kind === 'win' ? '晋级 ' : '断板 '}
        {stocks.length}
      </div>
      {!stocks.length ? (
        <span className="promo-none">无</span>
      ) : (
        <div className="promo-chips">
          {stocks.map((stock, index) => {
            const marked = isStockMarked(marks, stock.code, stock.name);
            return (
              <span
                key={`${stock.code || stock.name}-${index}`}
                className={[
                  'promo-chip',
                  kind === 'win' ? 'promo-chip--win' : '',
                  index >= PROMO_PREVIEW ? 'promo-chip--extra' : '',
                  marked ? 'is-starred' : '',
                ]
                  .filter(Boolean)
                  .join(' ')}
              >
                <Star marked={marked} />
                <span
                  data-stock-code={stock.code || ''}
                  data-stock-name={stock.name}
                  title="点击查看分时"
                  onClick={() => onOpenStock(stock.code, stock.name)}
                >
                  {stock.name}
                </span>
                {kind === 'win' ? (
                  <b>{levelLabel(stock.today_board || (stock.prev_board || 0) + 1)}</b>
                ) : (
                  <ChangePct value={stock.change_pct} />
                )}
              </span>
            );
          })}
        </div>
      )}
      {stocks.length > PROMO_PREVIEW && (
        <button className="promo-more" type="button" onClick={() => setMore((value) => !value)}>
          {more ? '收起' : `展开全部 ${stocks.length} 只`}
        </button>
      )}
    </div>
  );
}

function PromoLevelRow({
  level,
  marks,
  onOpenStock,
}: {
  level: PromotionLevel;
  marks: StockMarksIndex;
  onOpenStock: StockOpenHandler;
}) {
  const [open, setOpen] = useState(false);
  const rate = level.rate;
  const width = rate === null || rate === undefined ? 0 : Math.max(0, Math.min(100, Number(rate)));
  return (
    <div className={`promo-item${open ? ' is-open' : ''}`}>
      <button
        className="promo-row promo-row--level"
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="promo-caret">▸</span>
        <span className="promo-label">
          {levelLabel(level.from_board)} → {levelLabel(level.to_board)}
        </span>
        <span className="promo-count">
          {level.promoted} / {level.prev_count}
        </span>
        <span className="promo-bar">
          <span style={{ width: `${width}%` }} />
        </span>
        <span className="promo-rate">{formatRate(rate)}</span>
      </button>
      {open && (
        <div className="promo-detail">
          <div className="promo-cols">
            <PromoColumn
              kind="win"
              stocks={level.promoted_stocks || []}
              marks={marks}
              onOpenStock={onOpenStock}
            />
            <PromoColumn
              kind="lose"
              stocks={level.failed_stocks || []}
              marks={marks}
              onOpenStock={onOpenStock}
            />
          </div>
        </div>
      )}
    </div>
  );
}

function PromotionCard({
  data,
  marks,
  onOpenStock,
}: {
  data: LadderPayload;
  marks: StockMarksIndex;
  onOpenStock: StockOpenHandler;
}) {
  const promotion = data.promotion || {};
  const prevDate = data.prev_date;
  if (!prevDate) {
    return (
      <section className="promo-card">
        <div className="promo-head">
          <span className="promo-title">连板晋级率</span>
          <span className="promo-sub" />
        </div>
        <div className="promo-empty">无上一交易日数据，无法计算晋级率。</div>
      </section>
    );
  }
  const overall = promotion.overall || {};
  const overallRate = overall.rate;
  const overallWidth =
    overallRate === null || overallRate === undefined
      ? 0
      : Math.max(0, Math.min(100, Number(overallRate)));
  return (
    <section className="promo-card">
      <div className="promo-head">
        <span className="promo-title">连板晋级率</span>
        <span className="promo-sub">
          {prevDate} → {data.date}
        </span>
      </div>
      {(promotion.levels || []).map((level) => (
        <PromoLevelRow
          key={`${level.from_board}-${level.to_board}`}
          level={level}
          marks={marks}
          onOpenStock={onOpenStock}
        />
      ))}
      <div className="promo-row promo-row--overall">
        <span className="promo-label">总晋级率</span>
        <span className="promo-count">
          {overall.promoted || 0} / {overall.prev_total || 0}
        </span>
        <span className="promo-bar">
          <span style={{ width: `${overallWidth}%` }} />
        </span>
        <span className="promo-rate">{formatRate(overallRate)}</span>
      </div>
    </section>
  );
}

interface Props {
  data: LadderPayload | null;
  loading: boolean;
  error: string;
  apiBase: string;
  onRetry: () => void;
  onOpenStock: StockOpenHandler;
  marks: StockMarksIndex;
}

export default function LadderTab({
  data,
  loading,
  error,
  apiBase,
  onRetry,
  onOpenStock,
  marks,
}: Props) {
  if (error && !data) {
    return (
      <div className="state state--error">
        <span className="state-title">数据加载失败</span>
        <span className="state-detail">{error}</span>
        <span className="state-hint">
          请确认远程 FastAPI 可正常访问（当前 API：{apiBase}），且该交易日已生成涨停数据。可在地址栏追加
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
  if (!data || !data.total) {
    return (
      <div className="state">
        <span className="state-title">暂无涨停数据</span>
        <span className="state-detail">查询日期未返回任何涨停记录。</span>
      </div>
    );
  }

  let firstBoard = null as LadderPayload['levels'][number] | null;
  const levels: JSX.Element[] = [];
  (data.levels || []).forEach((level) => {
    if (level.board === 1) firstBoard = level;
    else {
      levels.push(
        <LevelSection
          key={`level-${level.board}`}
          board={level.board}
          count={level.count}
          stocks={level.stocks}
          marks={marks}
          onOpenStock={onOpenStock}
        />,
      );
    }
  });
  if (data.multi_group && data.multi_group.length) {
    levels.push(
      <section className="ladder-level" key="multi">
        <header className="ladder-level-head">
          <span className="ladder-level-title board--warm">断板多板</span>
          <span className="ladder-level-count">N天M板 · {data.multi_group.length} 只</span>
        </header>
        <div className="ladder-grid">
          {data.multi_group.map((stock) => (
            <LadderStockCard
              key={stock.code}
              stock={stock}
              multi
              marks={marks}
              onOpenStock={onOpenStock}
            />
          ))}
        </div>
      </section>,
    );
  }
  if (firstBoard) {
    levels.push(
      <LevelSection
        key="level-1"
        board={firstBoard.board}
        count={firstBoard.count}
        stocks={firstBoard.stocks}
        marks={marks}
        onOpenStock={onOpenStock}
      />,
    );
  }

  return (
    <div className="ladder-wrap">
      <div className="ladder-summary">
        <div className="ladder-summary-main">
          <span className="ladder-date">{data.date}</span>
          <span className="ladder-headline">
            涨停 {data.total} 只 · 最高 {data.max_board || '—'} 板
            {data.max_count ? `（${data.max_count} 只）` : ''}
          </span>
        </div>
        <div className="ladder-stats">
          <StatChip label="连板股" value={data.consecutive_count} />
          <StatChip label="首板" value={data.first_board_count} />
          <StatChip label="断板多板" value={data.multi_count} />
          <StatChip label="上一交易日" value={data.prev_date || '—'} />
        </div>
      </div>
      <PromotionCard data={data} marks={marks} onOpenStock={onOpenStock} />
      {levels}
      <div className="table-foot">
        <span className="foot-note">
          按连板高度分层，组内按首次封板时间升序（早者在前）；「N天M板」为断板后再涨停的非连续多板，单独成组；晋级率按前一交易日涨停股与当日连板数精确配对，点击晋级行可查看晋级
          / 断板名单。
        </span>
        <span className="foot-count">共 {data.total} 只</span>
      </div>
    </div>
  );
}
