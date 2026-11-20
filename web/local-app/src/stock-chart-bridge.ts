/* Reuse the existing shared stock-chart module instead of porting its SVG charts. */
import './stock-chart.css';
import './stock-chart.js';
import { fetchDataSourceLimits } from './useDataSource';

export interface StockChartApi {
  configure(options: {
    apiBase: string;
    pageRefreshMs?: number;
    quotePollMs?: number;
  }): void;
  open(code: string, name?: string): void;
  openByName(name: string): void;
  close(): void;
  load(...args: unknown[]): void;
  isOpen(): boolean;
}

declare global {
  interface Window {
    StockChart?: StockChartApi;
  }
}

export function stockChart(): StockChartApi | undefined {
  return window.StockChart;
}

export function configureStockChart(apiBase: string) {
  window.StockChart?.configure({ apiBase });
  // 节奏来自公开数据源配置；失败时保持默认常量，不阻塞页面。
  void fetchDataSourceLimits(apiBase).then((limits) => {
    window.StockChart?.configure({
      apiBase,
      pageRefreshMs: limits.page_refresh_ms,
      quotePollMs: limits.quote_poll_ms,
    });
  });
}
