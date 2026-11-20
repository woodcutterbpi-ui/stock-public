import type { WatchQuote } from './watchlist';

const WIDTH = 120;
const HEIGHT = 36;
const PAD_X = 2;
const PAD_Y = 3;

function valid(value: unknown): value is number {
  return value !== null && value !== undefined && Number.isFinite(Number(value));
}

function segments(series: (number | null | undefined)[], xAt: (index: number) => number, yAt: (value: number) => number) {
  const result: string[] = [];
  let current: string[] = [];
  series.forEach((value, index) => {
    if (!valid(value)) {
      if (current.length) result.push(current.join(' '));
      current = [];
      return;
    }
    current.push(`${xAt(index).toFixed(2)},${yAt(value).toFixed(2)}`);
  });
  if (current.length) result.push(current.join(' '));
  return result.filter((points) => points.includes(' '));
}

export default function WatchlistSparkline({ quote }: { quote?: WatchQuote | null }) {
  const prices = Array.isArray(quote?.price_series) ? quote.price_series : [];
  const avgs = Array.isArray(quote?.avg_series) ? quote.avg_series : [];
  const times = Array.isArray(quote?.times) ? quote.times : [];
  if (!quote || !prices.length) {
    return (
      <span className="watch-spark-empty" title={quote?.error || '暂无分时'}>
        —
      </span>
    );
  }

  const values: number[] = [];
  let validCount = 0;
  prices.forEach((value) => {
    if (valid(value)) {
      values.push(Number(value));
      validCount += 1;
    }
  });
  avgs.forEach((value) => {
    if (valid(value)) values.push(Number(value));
  });
  const hasPrev = valid(quote.prev_close);
  if (hasPrev) values.push(Number(quote.prev_close));
  if (!values.length) {
    return (
      <span className="watch-spark-empty" title="暂无分时">
        —
      </span>
    );
  }

  let min = Math.min(...values);
  let max = Math.max(...values);
  if (max - min < 1e-6) max = min + 0.01;
  const padding = (max - min) * 0.08;
  min -= padding;
  max += padding;

  const span = Math.max(1, prices.length - 1);
  const xAt = (index: number) => PAD_X + (WIDTH - PAD_X * 2) * (index / span);
  const yAt = (value: number) => PAD_Y + (HEIGHT - PAD_Y * 2) * ((max - value) / (max - min));

  const direction = (() => {
    if (valid(quote.change_pct)) {
      const num = Number(quote.change_pct);
      return num > 0 ? 'is-up' : num < 0 ? 'is-down' : 'is-flat';
    }
    if (hasPrev) {
      let last: number | null = null;
      for (let cursor = prices.length - 1; cursor >= 0; cursor -= 1) {
        if (valid(prices[cursor])) {
          last = Number(prices[cursor]);
          break;
        }
      }
      if (last !== null) {
        return last > Number(quote.prev_close) ? 'is-up' : last < Number(quote.prev_close) ? 'is-down' : 'is-flat';
      }
    }
    return 'is-flat';
  })();

  const baseY = hasPrev ? yAt(Number(quote.prev_close)) : null;
  const firstTime = times.length ? String(times[0] || '') : '';
  const lastTime = times.length ? String(times[times.length - 1] || '') : '';
  const spanText = firstTime ? ` ${firstTime}${lastTime && lastTime !== firstTime ? `–${lastTime}` : ''}` : '';
  const titleText = `当日分时${spanText} · ${validCount} 点`;

  return (
    <svg
      className={`watch-spark ${direction}`}
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      preserveAspectRatio="none"
      role="img"
      aria-label={titleText}
    >
      <title>{titleText}</title>
      {baseY !== null && (
        <line
          className="watch-spark-base"
          x1={PAD_X}
          y1={baseY}
          x2={WIDTH - PAD_X}
          y2={baseY}
        />
      )}
      {segments(avgs, xAt, yAt).map((points, index) => (
        <polyline key={`avg-${index}`} className="watch-spark-avg" points={points} />
      ))}
      {segments(prices, xAt, yAt).map((points, index) => (
        <polyline key={`price-${index}`} className="watch-spark-price" points={points} />
      ))}
    </svg>
  );
}
