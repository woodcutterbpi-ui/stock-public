# TickFlow A 股套餐与 API 能力

> 数据快照：2026-11-12。来源：`https://backend.tickflow.org/v1/plans-detail`（官方定价页前端使用的接口，价格单位为分）。
> 套餐/限额可能调整，使用前请重新拉取接口核对。

## 套餐对比（A 股）

| 套餐 | 月付 | 年付 | 定位 |
|---|---|---|---|
| Free | ¥0 | ¥0 | 基础体验，实时行情 + 日线 |
| Starter | ¥49 | ¥490 | 个人投资，标的池查询 + 日线批量 + 除权因子 |
| Pro | ¥99 | ¥990 | 量化研究，新增分钟 K 线 + 日内分时 + 五档盘口 |
| Expert | ¥199 | ¥1990 | 全功能，批量/全市场分时、WebSocket、财务数据、专线 |

## Pro 套餐能力

| 能力 | feature_code | 频率限制 | 批量上限 | 说明 |
|---|---|---|---|---|
| 实时行情 | `realtime_quote` | 标准 120 次/分；标的池 60 次/分 | 100 标的/次 | 沪深京 A 股、ETF、指数实时快照 |
| 日线 K 线 | `daily_kline` | 标准 120 次/分；批量 60 次/分 | 200 标的/次 | 1d/1w/1M/1Q/1Y，全量历史 |
| 分钟 K 线 | `minute_kline` | 标准 60 次/分；批量 30 次/分 | 100 标的/次 | 1/5/15/30/60m，最多 5000 根，回溯 365 天 |
| 日内分时 | `intraday` | 30 次/分 | **仅 1 标的** | 最新交易日分钟级分时 |
| 市场深度 | `market_depth` | 标准 60 次/分；批量 30 次/分 | 100 标的/次 | 五档买卖盘口 |
| 除权因子 | `ex_factors` | 60 次/分 | 200 标的/次 | 批量获取 |

### Pro 不含（Expert 独有）

- WebSocket 实时行情推送（`websocket_quote`）
- 财务数据：利润表、资产负债表、现金流量表、核心指标、股本表（`financial_data`）
- 专线加速（`premium_route`）
- 日内分时的批量模式（200 标的/次）与标的池/全市场扫描模式

## 与当前项目的关系

`theme/tickflow_client.py` 的 `fetch_intraday_series_batch()` 优先调用 SDK 的
`klines.batch`（`minute_kline`，Pro 起单批 100 标的），只有套餐缺少分钟 K 线权限时
才回退 `klines.intraday_batch`（HTTP：`GET /v1/klines/intraday/batch`）。

Pro 的 `intraday` 只开放 `standard`（单标的）模式，批量模式在 Expert 才开放。
因此自选页的微缩分时走 `minute_kline` 批量接口即可在 Pro 下使用；
个股走势页 `/api/intraday-minute` 仍使用单标的 `klines.intraday`。

## 三档能力矩阵（项目口径）

管理端「数据源配置」页展示的矩阵与本文一致（同一份数据来源
`theme/data_source_config.py` 的 `PLANS`），高亮当前套餐并叠加能力检测的实测状态。
项目只支持 **Free / Pro / Expert** 三档（上表的 Starter 已移除）。

| 能力 | feature | Free | Pro | Expert | 依据 |
|---|---|:---:|:---:|:---:|---|
| 实时行情 | `realtime_quote` | ✓ | ✓ | ✓ | 三档均含 |
| 日线 K 线 | `daily_kline` | ✓ | ✓ | ✓ | 三档均含 |
| 除权因子 | `ex_factors` | — | ✓ | ✓ | Free 为保守估值 |
| 分钟 K 线 | `minute_kline` | — | ✓ | ✓ | Free 为保守估值 |
| 日内分时 | `intraday` | — | ✓ | ✓ | 单标的 30 次/分，Pro 起 |
| 五档盘口 | `market_depth` | — | ✓ | ✓ | Pro 起 |
| 分时批量 | `intraday_batch` | — | — | ✓ | 200 只/次，Expert 专享 |
| WebSocket 推送 | `websocket_quote` | — | — | ✓ | 仅登记（本期不实现） |
| 财务数据 | `financial_data` | — | — | ✓ | Expert 独有 |
| 专线加速 | `premium_route` | — | — | ✓ | 不可探测，仅登记 |

- **依据**：Pro 列来自上文的文档核实；Free / Expert 为基于官方定价页的保守估值
  （代码里以 `basis="estimate"` 标注，配置页用「保守估值」标签展示）。
- **能力检测是启发式的**：用探针调用近似判断权限，`websocket_quote` /
  `premium_route` 无法可靠探测，标记为「未测 / 未知」，不参与不匹配判定。

## 采集与前台刷新节奏

套餐同时决定后台采集节奏、价格层刷新与前台轮询频率（`limits`）：

| 节奏项 | 配置键 | Free | Pro | Expert | 消费位置 |
|---|---|---:|---:|---:|---|
| 批次间隔 | `batch_interval_seconds` | 60s | 6s | 3s | `scheduled_refresh.py --loop`、`maintenance.start_refresh` 守卫 |
| 价格层间隔 | `price_interval_seconds` | 60s | 6s | 2s | `live_quotes` 线程 |
| 行情批量 | `quote_batch` | 20 | 100 | 100 | `tickflow_client.fetch_quotes` 分批（钳制 1–100） |
| 行情缓存 | `quote_cache_ttl` | 10s | 2s | 1s | `stock_quote` / `watchlist_quotes` |
| 分钟 K 缓存 | `series_cache_ttl` | — | 30s | 15s | `watchlist_quotes`（Free 无该能力，返回空序列） |
| 分时缓存 | `intraday_cache_ttl` | — | 5s | 2s | `intraday_chart` |
| 页面刷新 | `page_refresh_ms` | 30s | 3s | 2s | 统计看板、H5 洞察页、分时弹层整体刷新 |
| 现价轮询 | `quote_poll_ms` | 10s | 3s | 2s | 自选列表、走势弹层现价 |

- **涨速窗口**：`speed_10s` 仅在采样间隔 ≤ 10/3 秒（Expert 2s）时计算，
  `speed_30s` 在采样间隔 ≤ 10 秒（Pro 6s / Expert 2s）时计算；Free 的 60s
  采样两者恒为 `null`。
- 未选择套餐时 **fail-open**：节奏回落到「保持现状」（6s 批次 / 6s 页面 / 3s 现价），
  价格层线程照常运行，仅提示选择套餐。

