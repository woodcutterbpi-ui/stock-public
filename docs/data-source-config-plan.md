# 数据源配置页与套餐驱动的采集节奏 / 功能门禁

> 方案状态：已实现（2026-11-19）。最后更新：2026-11-19。
>
> **实现偏差说明**（与下文设计稿的差异，以代码为准）：
> - 涨速窗口最终为 **10s / 30s**（非 1m / 5m），仅 Expert 2s 采样可算 10s，Pro 6s / Expert 2s 可算 30s，Free 60s 两者恒为 `null`。
> - 能力检测接口为 **`POST /api/data-source/probe`**（非 `/api/data-source/test`）。
> - 本期**不做 403 功能门禁 / `ui_overrides` / `features.ts` / `FeatureGate`**（属后续迭代）；本期只做能力感知降级 + 套餐节奏 + 价格层 + 自选涨速。
> - `theme-refresh.service` 已改为 `Type=simple` + `--loop` 常驻循环，`theme-refresh.timer` 停用（文件保留回退）。
> - 多数据源通过 `theme/data_source_provider.py` 的 Provider 接口接入（`get_active().fetch_*`）。
> - **API Key 只从 DB 加密存储读取，不再回退 `TICKFLOW_API_KEY` 环境变量**（页面录入，`key_origin` 仅 `db` / `none`）。
> - 未显式选择套餐时**默认按 Free 档运行**（`plan_source="default"`，批次 60s / 页面 30s / 现价 10s），不再维持 6s 的 fail-open 节奏。
> - **保存时把所选套餐的能力矩阵（`features`）与节奏（`limits`）快照写入 `app_setting.data_source_config`**；`features()` / `limits()` 优先读这份快照（缺失时回退套餐预设），因此采集节奏、价格层与前端轮询频率全部以数据库中的配置为准。
> - 管理端提供**删除 API Key** 的独立操作（`DELETE /api/data-source/config/key`，保留套餐与能力快照）。

## Context

当前 TickFlow 套餐信息只是 `theme/data_source.py` 里的静态映射，读取环境变量 `TICKFLOW_PLAN`，**不参与任何准入或节奏控制**；采集节奏写死在 15 秒定时器与各模块常量里，缓存 TTL 也是常量。用户希望在管理端新增「数据源配置」页，注册 TickFlow 套餐（**只展示 Free / Pro / Expert 三档**），并让套餐同时决定：

1. 后端采集节奏（批次间隔 + 价格刷新间隔、批量大小、各接口缓存 TTL）——不做硬限流、不阻塞请求；
2. 平台功能是否可用（后端拦截 + 管理端 / H5 隐藏或降级）；
3. 页面功能抽象成统一开关：页面只引用语义化开关（如「个股分时」「自选实时价」），开关由套餐能力派生，并允许管理员按开关单独关闭；
4. 配置可在页面修改、API Key 可填写并即时生效；以后可扩展其它数据源。

硬约束：`stock_app` 数据库账号**没有 DDL 权限**，因此不能新建表或加列，配置必须落在现成的 `app_setting` K-V 表（`theme/db_schema.sql:260`）。`cryptography` 已是依赖（`theme/requirements.txt:12`），Key 可加密落库。

## 1. 配置模型（无 DDL）

新模块 `theme/data_source_config.py`，配置存 `app_setting`：

| key | 用途 |
|---|---|
| `data_source_config` | 主配置 JSON |
| `data_source_last_scheduled_at` | 定时刷新最近一次实际启动的 epoch 秒，用于套餐间隔 |

JSON 结构（多数据源可扩展）：

```json
{
  "version": 1,
  "active": "tickflow",
  "sources": {
    "tickflow": {
      "enabled": true,
      "plan": "pro",
      "api_key_enc": "gAAAAA...",
      "api_key_last4": "cdef",
      "ui_overrides": {},
      "updated_at": "2026-11-18 21:30:00",
      "updated_by": "admin"
    }
  }
}
```

规则：

- `SOURCES` 注册表描述每个数据源（`label`、环境变量名、可选套餐）。v1 只有 TickFlow，新增数据源只需加注册项，JSON 结构不变。
- 读取优先级：**DB 配置 > 环境变量**（仅套餐 `TICKFLOW_PLAN`；API Key 只从 DB 读取）。首次升级没有 DB 记录时从环境变量即时推导、**不强制写库**；两者都没有时默认 Free。
- 套餐值非法或为旧值 `starter` 时视为未知：**功能 fail-open**（不拦截），节奏取保守值，管理端显示「未选择套餐，建议选择」。
- `ui_overrides`：管理员可对单个页面功能开关做人工关闭（`{"stock.minute_chart": false}`）。**生效能力 = 套餐能力 AND 未被人工关闭**，后端门禁与前端 UI 使用同一个结果，不会出现「页面显示可用但接口 403」。
- 有效 API Key：只取 DB 可解密 Key（未配置则无）；响应中只返回 `key_origin`（db/none）和掩码，绝不返回明文/密文。
- 加密：`cryptography.fernet.Fernet`，密钥材料依次取 `DATA_SOURCE_SECRET_KEY` → `SERVICE_TOKEN`，用 `sha256` 派生。无密钥材料时拒绝保存 Key（400）；解密失败（密钥轮换）返回 `key_error="decrypt_failed"`，不自动删除密文。
- 日志中不得出现 Key、密文或请求体。

## 2. 套餐预设（三档）

集中在 `data_source_config.PLANS`，功能名沿用现有 `_PLAN_FEATURES`：

| feature | free | pro | expert |
|---|---|---|---|
| realtime_quote / daily_kline | ✓ | ✓ | ✓ |
| ex_factors / minute_kline / intraday / market_depth | — | ✓ | ✓ |
| intraday_batch / websocket_quote / financial_data / premium_route | — | — | ✓ |

节奏参数（**批次层与价格层分离**）：

| limit | free | pro | expert | 依据 |
|---|---|---|---|---|
| batch_interval_seconds | 60 | 6 | 3 | 全量管线节奏；Expert 3s 为尝试值，实测跑不完则有效节奏退化为实际耗时 |
| price_interval_seconds | 60 | 6 | 2 | API 进程内行情刷新间隔 |
| quote_batch | 20 | 100 | 100 | Pro = 文档核实；Free 保守取值 |
| quote_cache_ttl | 10.0 | 2.0 | 1.0 | 请求级缓存 |
| series_cache_ttl | —（无该能力） | 30.0 | 15.0 | 由分钟K批量限额推导 |
| intraday_cache_ttl | —（无该能力） | 5.0 | 2.0 | 由单标的限额推导 |
| page_refresh_ms | 30000 | 3000 | 2000 | 看板 / H5 页面轮询 |
| quote_poll_ms | 10000 | 3000 | 2000 | 自选 / 走势弹层现价轮询 |

`docs/tickflow-plans.md` 只精确给出 Pro 的限额，Free/Expert 的数值在代码里标注 `estimate`，管理端用标签展示依据。删除 `_PLAN_FEATURES` 中的 `starter`。

「自选涨速/异动」不是独立 API，而是基于 `price_interval_seconds` 的派生指标：只有 free 的 60 秒采样无法计算 1 分钟涨速，因此该开关在 `price_interval_seconds > 10` 时自动关闭（Pro/Expert 可用）。

关键认知：东财涨停/炸板池有 180 秒缓存，**缩短批次间隔不会让「涨停数 / 最高板」更快**，只会让价格层更勤；因此 Expert 的实时性主要由 `price_interval_seconds` 与 `quote_poll_ms` 提供，批次 3s 是上限尝试，不是承诺值。

## 3. 配置读取与热更新

`data_source_config.py` 只依赖 `db_store`，不导入 `tickflow_client` / `quote_source`，避免循环依赖。对外函数：

`plan_catalog() / features() / feature_enabled() / limits(fresh=False) / effective_api_key() / effective_plan() / configured() / public_status() / admin_payload() / save() / test_connection() / require_feature() / invalidate_cache()`

- 模块级缓存（锁保护，TTL 10 秒）；`save()` 后立即 `invalidate_cache()`，当前 API 进程即时生效，其它进程（`strongest_theme.py` 子进程、多 worker）最多 10 秒后生效。
- 定时节奏判断使用 `limits(fresh=True)`，保证保存后下一个 tick 就按新间隔执行。
- DB 异常 / JSON 损坏时回退默认 Free + 保守节奏，接口不 500。

## 4. 后端节奏控制

### 4.1 批次调度：常驻循环（热更新）

- `theme/scheduled_refresh.py` 增加 `--loop` 模式：每轮从 `data_source_config.limits(fresh=True)` 读取 `batch_interval_seconds`，执行现有的「POST `/api/refresh-data?scheduled=1` + 轮询到结束」，然后 `sleep(max(0.2, interval - elapsed))`；非交易时段 sleep 15 秒。
- **有效节奏 = max(配置间隔, 单轮实际耗时)**；本轮超时就不睡、立即下一轮。`maintenance` 仍在跑时返回 409，现有跳过逻辑继续作为兜底。
- systemd：`theme-refresh.service` 改为 `Type=simple` + `Restart=always` + `ExecStart=... scheduled_refresh.py --loop`；`theme-refresh.timer` 停用（文件保留作回退）。这样改套餐无需 root 改 unit，也不用 daemon-reload。
- `maintenance.start_refresh()` 增加第二道防线：`scheduled=True` 时比较 `now - data_source_last_scheduled_at` 与 `batch_interval_seconds`，未到间隔直接 `skipped`；手动刷新不受限。降级整刻钟规则（`quote_source.scheduled_allowed()`）保持优先。
- Expert 3 秒是否可行以实测为准：日志记录每轮耗时与有效节奏；若长期跑不完，自动退化为实际耗时，必要时把批次回落到 6 秒，只保留价格层加速。

### 4.2 价格层：API 进程内后台刷新 + 读时叠加

新建 `theme/live_quotes.py`：

- 在 FastAPI lifespan/startup 启动一个 daemon 线程，仅当 `realtime_quote` 生效且数据源启用时工作；否则休眠。
- 每 `price_interval_seconds` 汇总需要报价的代码：当日 `daily_stock` + 自选 + 强势股，按 `quote_batch` 分批调用 `tickflow_client.fetch_quotes`；结果写入线程安全字典 `{code: {price, prev_close, change_pct, turnover_rate, amount, high, low, session, timestamp, fetched_at}}`。
- **涨速历史**：为每个跟踪代码维护一个有界 deque `[(ts, price)]`（`maxlen = ceil(30 / price_interval_seconds) + 2`，只保留最近 30 秒）。每次写入快照后计算 `speed_10s` / `speed_30s`（百分数）= `(now_price − 窗口前价格) / 窗口前价格 × 100`，用最接近目标时刻的样本；样本跨度不足窗口 80% 时为 `null`（与真实的 0 区分）。涨速只在 `price_interval_seconds ≤ 窗口/3` 时计算（10s 需 ≤ 3.3s，仅 Expert 2s；30s 需 ≤ 10s，Pro 6s / Expert 2s；free 60s 采样两者恒为 `null`）。deque 只存 `(float, float)`，非交易时段不追加样本。
- **不写 MySQL、不启动子进程**；失败保留上一次值，连续失败按指数退避（上限 60 秒），不影响批次链路。
- 提供 `get(code)` / `get_many(codes)` / `status()`；读时叠加：
  - `stock_quote.build_quote_payload` 优先读 live cache，过期才回退请求级拉取；
  - `watchlist_quotes.build_watchlist_quotes` 的行情部分优先读 live cache，分钟序列仍走现有缓存；
  - `api.enrich_strong_changes` 直接读价格层 `live_quotes.get_many`，不再单独缓存；
  - 新增 `GET /api/live-quotes?codes=...`（公开只读，见第 6 节），直接读缓存供页面取价。
- 多 worker：每个 worker 会各跑一份，当前部署默认单 worker；扩容时需把该线程独立成进程或引入共享缓存（本期不做）。
- WebSocket 二期：保留 `get()/get_many()` 接口不变，二期用 TickFlow `client.stream` / `QuoteStream.subscribe(symbols)` 替换轮询线程即可（SDK 已支持，`tickflow/resources/realtime.py:75`、`stream.py:89`）。

### 4.3 其余节奏点

- `theme/tickflow_client.py`：
  - `get_client()`（82-99 行）改为读取有效 Key，用 `TickFlow(api_key=key, timeout=10.0, max_retries=1)` 构造；缓存 `sha256(key)`，Key 变化时重建单例（页面改 Key 无需重启）。
  - `_QUOTE_BATCH`（193 行）改为按 `limits()["quote_batch"]` 动态分批，钳制 1–100。
  - `_translate_error()` 输出做 Key 脱敏。
- 动态缓存 TTL：
  - `theme/stock_quote.py` → `quote_cache_ttl`
  - `theme/intraday_chart.py` → `intraday_cache_ttl`
  - `theme/watchlist_quotes.py` → `quote_cache_ttl` / `series_cache_ttl`（错误 TTL 取 `min(10, series_cache_ttl)`）；仅当 `minute_kline` 可用时才发起分钟 K 批量请求，否则返回空序列。
  - `theme/api.py` 的强势股涨跌改为直接读价格层（移除 `strong_change_ttl`）。
- `theme/intraday_collector.py` 采集东财，与 TickFlow 套餐无关，不改。

## 5. 功能门禁与页面开关抽象

### 页面功能开关抽象（统一语义）

页面不直接散落判断 `features.intraday`，而是维护一张 **UI 功能开关注册表**，每个开关声明它依赖的套餐能力：

```ts
// web/local-app/src/features.ts
export const UI_FEATURES = {
  'stock.minute_chart':   { label: '个股分时',     requires: 'intraday' },
  'stock.daily_chart':    { label: '日K与筹码',    requires: 'daily_kline' },
  'stock.realtime_price': { label: '现价轮询',     requires: 'realtime_quote' },
  'watchlist.realtime':   { label: '自选实时行情', requires: 'realtime_quote' },
  'watchlist.speed':      { label: '自选涨速/异动', requires: 'realtime_quote', maxPriceIntervalSeconds: 10 },
  'watchlist.sparkline':  { label: '自选微缩分时', requires: 'minute_kline' },
  'watchlist.depth':      { label: '五档盘口',     requires: 'market_depth' },
} as const;
```

- `useUIFeatures()` 拉取 `/api/data-source`，按注册表计算 `Record<UIFeatureKey, boolean>`：开关 = 生效能力（套餐能力已叠加 `ui_overrides`）**且满足可选的频率门槛**（`maxPriceIntervalSeconds`：`limits.price_interval_seconds` 超出时自动关闭，并在配置页标注「套餐频率不足」）；请求失败 fail-open。
- React 用 `<FeatureGate feature="stock.minute_chart" fallback={...}>`；原生 `stock-chart.js` 通过 `stock-chart-bridge.ts` 收到 `{ features, uiFeatures }`，只引用语义开关。
- H5 放一份精简的 `features.ts` + `FeatureGate`，语义开关命名保持一致。
- 配置页把 `UI_FEATURES` 渲染成开关列表：选中套餐时先展示「套餐预置状态」，管理员可逐项人工关闭（写 `ui_overrides`），保存后全局生效并标注「已手动关闭」。
- 新增页面功能的固定动作：注册表加一行 → 页面套 `FeatureGate` → 后端路由挂对应 `require_feature`，不改套餐逻辑。

### 后端

- `api.py` 新增 `require_feature(name)` 依赖 + `FeatureLocked` 异常处理器，返回 **403**：
  ```json
  {"detail": "当前数据源套餐（free）不支持该功能：日内分时（intraday），请升级套餐。",
   "code": "feature_locked", "source": "tickflow", "plan": "free",
   "feature": "intraday", "required_plan": "pro"}
  ```
  管理端 `readableDetail()` 优先读 `detail` 字符串（`web/local-app/src/api.ts:62-79`），不会被误显示为「需要管理员权限」。
- 挂门禁的路由：`/api/watchlist/quotes`、`/api/stock-quote` → `realtime_quote`；`/api/intraday-minute` → `intraday`；`/api/stock-daily` → `daily_kline`。
- 服务层兜底（防止绕过路由）：`stock_quote.build_quote_payload`、`intraday_chart.build_minute_payload`、`stock_daily.build_daily_payload`、`watchlist_quotes.build_watchlist_quotes` 开头校验。
- **不在 `tickflow_client` 底层加门禁**，否则 `quote_source` 的东财降级会被错误拦截。
- 不门禁 `/api/refresh-data`、`/api/stock-symbol`、`/api/stock-f10`（核心分析有东财兜底；后两者主要走东财/同花顺）。

### 管理端

- 新增 `web/local-app/src/useDataSource.ts`：拉取公开 `/api/data-source`，模块级缓存 60 秒；失败 fail-open（视功能可用），避免配置接口抖动隐藏全部功能。返回值同时带 `limits`，页面轮询间隔随之调整。
- 刷新间隔改为套餐驱动（常量 → `limits`）：
  - `DashboardPage.tsx` 的 `DAILY_REFRESH_MS`（6s）改读 `page_refresh_ms`（30s/3s/2s）；本地 1s 绘图 tick 不变。
  - `WatchlistPage.tsx` 的 `QUOTE_INTERVAL_MS`（3s）改读 `quote_poll_ms`（10s/3s/2s）。
  - `stock-chart.js` 的 `QUOTE_REFRESH_MS`（3s）→ `quote_poll_ms`；`INTRADAY_REFRESH_MS`（30s）→ `page_refresh_ms`（下限钳制 10s，避免 intradaily 请求过频）；日K/F10 缓存 TTL 不变（非实时数据）。
  - H5 `web/src/pages/insight/insight.tsx` 的 `REFRESH_INTERVAL_MS`（6s）改从 `fetchDataSource()` 的 `page_refresh_ms` 推导；读取失败保持 6s。
  - 间隔只允许在合理区间内（如 `quote_poll_ms ≥ 1000`、`page_refresh_ms ≥ 2000`），后端 `limits` 已钳制，前端再兜底一次。
- `WatchlistPage.tsx`：`realtime_quote` 关闭时停止轮询、价格列显示 `—`；`minute_kline` 关闭时隐藏微缩分时。
- `WatchlistPage.tsx` 涨速/异动：在「涨幅」后插入「涨速」列（宽 ~86，主行 10 秒、次行灰色 30 秒，红涨绿跌，`null` 显示 `—`）；`|涨速| ≥ 1%` 的行加浅色底 + 「异动」小标签（纯展示，不推送，10 秒不可用时按 30 秒判定）。Free 档整列全为 `—`、不发额外请求——涨速直接来自 `/api/watchlist/quotes` 的新字段。
- `web/local-app/src/watchlist.ts`：`WatchQuote` 增加 `speed_10s?/speed_30s?: number | null`。
- `stock-chart.js`：`configure()` 支持传入 `features`；新增 `featureOn()` / tab 过滤：
  - 分时 tab ↔ `intraday`（含双击日 K 的历史分时）
  - 日K与筹码 ↔ `daily_kline`
  - 3 秒现价轮询 ↔ `realtime_quote`
  - F10 不门禁；`features` 为空时视为全部可用。
- `src/stock-chart-bridge.ts` 负责把 flags 传给原生 JS。

### H5

如实说明：H5 两个页面只调用 `/api/display-mode`、`/api/calendar`、`/api/insight`，全部是 MySQL 只读，**当前没有依赖 TickFlow 能力的展示内容**，因此不改任何现有渲染/功能。但机制先建好，并把轮询间隔接入 `limits`：

- `web/src/services/api.ts` 增加 `fetchDataSource()`；
- 新增 `web/src/hooks/useDataSource.ts` 与 `web/src/components/FeatureGate.tsx`（fail-open）；
- `web/src/pages/insight/insight.tsx` 的 6 秒轮询改读 `page_refresh_ms`（失败回退 6 秒）；
- 以后新增依赖 TickFlow 的能力时，用 `<FeatureGate feature="...">` 包裹或在逻辑里判断，保证 H5 与后端同一套套餐语义。

## 6. API

- `GET /api/data-source`（公开，兼容旧字段）：新增 `enabled`、`source`、`plan_source`、`limits`、`key_origin`、`key_error`、`encryption_configured`；不返回 Key/掩码。
- `GET /api/data-source/config`（管理员）：返回 `{source, enabled, plan, plan_source, api_key_masked, key_origin, key_error, encryption_configured, features, limits, last_probe, updated_at, updated_by, database_configured, plans, feature_order, feature_labels, limit_order, limit_labels}`（能力矩阵与标签由后端下发，配置页据此渲染）。
- `PUT /api/data-source/config`（管理员）：`{enabled?, plan?, api_key?, clear_api_key?, force?}`；部分更新、校验非法套餐/Key 字符、无加密材料保存 Key 均 400；plan/key 变化时先探测，存在 `missing` 且未 `force` → **409 `{detail, code:"plan_mismatch", plan, mismatches}`**；Key 只写不读，响应只回掩码 + `warnings`；成功即热更新，**同时把所选套餐的 `features` / `limits` 快照写入数据库**。
- `DELETE /api/data-source/config/key`（管理员）：删除数据库中加密存储的 API Key（保留套餐与能力快照），删除后实时功能降级；响应同 `admin_payload`。
- `POST /api/data-source/probe`（管理员）：body `{plan?, api_key?}`；用临时 `TickFlow(api_key=...)` 并发探测实际能力（不落库、不打印 Key），返回 `{ok, checked_at, capabilities, mismatches, warnings, error}`，错误文本脱敏。
- `GET /api/live-quotes?codes=600000,000001`（公开只读，需 `realtime_quote`）：直接读 `live_quotes` 进程内缓存，**不触发上游请求**；`Cache-Control: no-store`；返回 `{fetched_at, source:"live", quotes[{code, price, prev_close, change_pct, turnover_rate, speed_10s, speed_30s, session, fetched_at}]}`，缓存里没有的代码不出现在结果中（前端保持上一次值或 `—`）。
- `GET /api/watchlist/quotes`：在现有行结构上新增 `speed_10s` / `speed_30s`（来自 live cache，缺失为 `null`）；行情快照优先读 live cache，未命中或过期才回退到原有的请求级拉取。其余字段与降级语义不变。

## 7. 前端页面

新建 `web/local-app/src/DataSourcePage.tsx`（Props `{apiBase, canEdit}`）：

1. 状态提示：默认 Free / 无法加密保存 Key / Key 解密失败 / 行情降级中。
2. 数据源选择（v1 仅 TickFlow）+ 启用开关 + 套餐三选一（Free/Pro/Expert）。
3. 能力矩阵表（功能 × 三档，高亮当前套餐）+ 当前生效能力。
4. **页面功能开关列表**：由 `ui_features` / `UI_FEATURES` 渲染，显示套餐预置状态，允许逐项人工关闭（写 `ui_overrides`）；切换套餐时预览即时更新。带频率门槛的开关（`watchlist.speed`）额外显示「当前套餐频率不足」的禁用说明。
5. 限额表（含「文档核实 / 推导 / 项目现值 / 保守估值」标签）。
6. API Key：只显示掩码；留空不改、填写后加密存库；**独立的「删除 API Key」按钮（二次确认）**；测试连通性按钮。
7. 第 2、6 项合并在同一张「数据源配置」card 内，**保存按钮也放在卡内**。保存前若本次会话尚未检测能力，先弹「尚未检测能力」提醒（去检测 / 直接保存，直接保存不阻塞）；保存后重载配置，开关变更立即在管理端生效。能力矩阵与节奏表各带一列「生效」，展示数据库中保存的快照（与套餐预置列对照）。

`App.tsx` 改动：`type Route` 加 `'datasource'`；`NAV_SECTIONS` 管理分组加「数据源配置」（`adminOnly: true`）；`initialRoute()` 识别 `#datasource`；管理员守卫与渲染分支照 `users` 模式处理，非管理员访问回退 `#dashboard`。

## 8. 涉及文件

后端：`theme/data_source_config.py`（新建）、`theme/live_quotes.py`（新建）、`theme/data_source.py`、`theme/tickflow_client.py`、`theme/scheduled_refresh.py`（`--loop`）、`theme/maintenance.py`、`theme/api.py`（含 lifespan 启动 live_quotes 线程）、`theme/stock_quote.py`、`theme/intraday_chart.py`、`theme/watchlist_quotes.py`、`theme/stock_daily.py`。

systemd：`theme/theme-refresh.service`（改 `Type=simple` + `Restart=always` + `scheduled_refresh.py --loop`）、`theme/theme-refresh.timer`（停用，文件保留作回退）。

前端：`web/local-app/src/DataSourcePage.tsx`（新建）、`useDataSource.ts`（新建）、`features.ts`（新建，UI 开关注册表）、`components/FeatureGate.tsx`（新建）、`App.tsx`、`stock-chart.js`、`stock-chart-bridge.ts`、`WatchlistPage.tsx`、`watchlist.ts`（涨速字段）、`WatchlistPage.css`（涨速列 / 异动行样式）；H5 的 `web/src/services/api.ts`、`hooks/useDataSource.ts`（新建）、`features.ts`（新建）、`components/FeatureGate.tsx`（新建）。

文档/配置：`.env.example`、`docker-compose.yml`、`docs/data-sources.md`、`docs/self-hosting.md`、`docs/tickflow-plans.md`、`SECURITY.md`、`README.md`、两份 `CLAUDE.md`。

新增环境变量 `DATA_SOURCE_SECRET_KEY`（可选，推荐；缺省回退 `SERVICE_TOKEN`）。

## 9. 验证

1. 基线：`curl /api/data-source` 仍返回旧字段。
2. 管理员登录后 `PUT /api/data-source/config` 保存 `plan=free` + 假 Key，响应只有 `api_key_masked`。
3. 查库确认 `app_setting.value` 不含明文 Key。
4. `GET /api/data-source` 显示 free 能力与限额；`/api/intraday-minute` 返回 403 `feature_locked`，`/api/stock-quote` 不返回 403。
5. 切到 `pro` 后分时恢复；`POST /api/data-source/probe` 假 Key 返回 `ok=false`（`auth_failed`）且错误脱敏。
6. 批次节奏：连续两次 `POST /api/refresh-data?scheduled=1`，第二次 `skipped=true` 且 reason 含套餐间隔；把套餐改小后（或等待间隔）可再次启动。
7. 常驻循环：`scheduled_refresh.py --loop` 在交易时段按 `batch_interval_seconds` 发起；把套餐从 6s 改成 3s，观察下一轮日志间隔随之变化（无需重启进程 / daemon-reload）。记录每轮耗时，确认 `有效节奏 = max(间隔, 耗时)`：若 3s 跑不完，日志应显示实际耗时而非空转。
8. 价格层：Expert 下等 `price_interval_seconds`，`GET /api/stock-quote`（或 `/api/live-quotes`）返回的 `fetched_at` 应在 2–4 秒内滚动；`watchlist/quotes` 的行情部分同样来自 live cache；统计 1 分钟上游 `/v1/quotes` 调用次数 ≤ 套餐限额。线程启动失败（无 Key / free 套餐）时仅休眠，不影响 API。
9. 自选涨速：Expert 等待 ≥30 秒，`/api/watchlist/quotes` 的 `speed_10s` / `speed_30s` 非空且与手工计算一致；Pro 下 `speed_30s` 非空、`speed_10s` 为 `null`；Free 下两者恒为 `null`、前端整列显示 `—`。`|涨速| ≥ 1%` 的行出现「异动」标签和浅色底。
10. 降级合并：手动写 `quote_source_degraded_until`，非整刻钟的定时请求仍按降级跳过；live 线程继续按价格层节奏工作（它不走定时降级逻辑）。
11. 热替换 Key 无需重启 API；清除 Key 后视为未配置（实时功能降级）。改套餐后公开 `/api/data-source.limits` 立即变化，前端下一次拉取（≤60s）后轮询间隔随之调整。
12. 前端：`cd web/local-app && npm run build`；管理员可见 `#datasource`，非管理员导航无入口且直接访问回 `#dashboard`；Free 下走势弹层分时 tab 消失、日K/F10 正常；Free 下自选价格列 `—` 且不再每 3 秒请求。
13. 开关覆盖：把 `stock.daily_chart` 加入 `ui_overrides` 关闭后保存，确认页面入口隐藏且 `/api/stock-daily` 返回 403；移除覆盖后恢复。切换套餐时配置页预览即时变化。
14. H5 回归：`cd web && npm run build:h5`，两页行为与改造前一致（仅轮询间隔可能变化）。
15. 日志：`journalctl | grep -E 'api_key_enc|gAAAA|tf_test'` 无输出；`journalctl -u theme-refresh -n 50` 可见每轮耗时与有效间隔。

## 10. 风险与取舍

- Free/Expert 限额为保守估值，可能与官方不一致；集中在 `PLANS` 一处，便于核对调整，且上游权限仍是最终裁决。
- Key 落库扩大泄露面（DB 备份 / 应用密钥）；用 Fernet + 独立 `DATA_SOURCE_SECRET_KEY`、掩码、只写不读、日志脱敏缓解，并更新 `SECURITY.md`。
- `stock-chart.js` 是无类型原生 JS，tab 过滤需手工回归分时/日K/滚动/双击历史分时。
- Expert 3s 批次可能跑不完：东财池子 180s 缓存意味着缩短批次对涨停/最高板几乎没有收益，反而增加 TickFlow 行情与子进程开销。有效节奏自动退化为实际耗时，必要时把批次回落到 6s，只保留价格层加速；管理端限额表标注「尝试值」。
- live 线程在 API 进程内运行：多 worker / 多实例会各自轮询，上游调用量按进程数倍增，且各进程缓存互相独立。当前单 worker 部署可接受；扩容前需拆成独立进程或共享缓存（本期不做）。
- 价格层对代码集合超出 `quote_batch` 时按批拆分，1 分钟调用次数 = `ceil(代码数/批量) × 60/price_interval_seconds`；代码集合很大时（>100）Expert 2s 可能逼近 120 次/分上限，实测后按需把 `price_interval_seconds` 回调。
- **free 套餐下 `series_cache_ttl`/`intraday_cache_ttl` 标记为「无该能力」不是数值**：读取时必须判空，不能用 0 或负数做 TTL，否则缓存永不命中或直接失效。
- 涨速是**基于我们自己的采样窗口**（1 分钟 / 5 分钟的滚动价格差），与行情软件里的「涨速」口径可能有细微差异（软件通常用逐笔/快照）；API 进程重启、开盘后前 1 分钟、标的刚加入自选时都会因样本不足返回 `null`，UI 显示 `—` 而不是 0。
- 涨速 deque 随跟踪代码数增长：当前集合（涨停池 + 自选 + 强势股）通常 < 1000，5 分钟 × 2 秒 ≈ 150 点/只；若未来跟踪全市场，需要改为只对「页面正在看的代码」计算或引入外部时序库。
- 「异动」只是阈值高亮（`|涨速| ≥ 1%`），不是推送；真正的提醒需要另外的评估/推送线程与通道（用户本次选择不做）。
- 未选择套餐时 fail-open，不拦截功能、只放慢节奏；管理端持续提示选择套餐。
- UI 开关注册表与后端能力名可能漂移：新增功能时按固定三步走（注册表、FeatureGate、require_feature），并在代码评审中核对；后端未知开关名直接 400，避免拼写错误静默失效。
- 刷新锁是进程内状态，多 worker 下串行化会失效；当前部署默认单 worker，扩容需另加 DB 锁。
