# 数据源与 TickFlow 套餐

本项目的数据来源分为两类：**免费公开源**（akshare / 东方财富 / 同花顺）和 **TickFlow**（付费 API，自备 Key）。

> 套餐与限额数据来自 2026-11-12 的快照，见 [`tickflow-plans.md`](tickflow-plans.md)。价格和限额可能调整，购买前请以 TickFlow 官方页面为准。

## 1. 数据源分工

| 功能 | 免费源 | TickFlow | 说明 |
|---|---|---|---|
| 涨停池 / 炸板池 / 昨日涨停 | ✅ | — | 核心题材分析，无需 Key |
| 题材排名 / 连板天梯 / 洞察 | ✅ | — | 基于本地 MySQL 的统计 |
| 个股 F10 资料 | ✅（同花顺/东财） | — | TickFlow 仅用于代码归一化 |
| 实时行情快照 | 降级可用 | ✅ 推荐 | Free 起 |
| 日 K 线 | — | Free+ | 日线基础 |
| 除权因子 | — | Pro+ | 复权计算 |
| 分钟 K / 批量分时 | — | Pro+ | 自选微缩分时、盘中走势 |
| 单标的日内分时 | — | Pro+ | 个股走势弹层 |
| 五档盘口 | — | Pro+ | 可选 |
| WebSocket / 财务数据 / 专线 | — | Expert | 本项目暂未使用 |

**结论**：不配置 TickFlow 也能使用核心题材功能；配置后解锁实时/分时/日 K/自选体验。

## 2. 套餐能力矩阵（A 股）

| 套餐 | 月付 | 年付 | 本项目可用功能 |
|---|---|---|---|
| Free | ¥0 | ¥0 | 实时行情（受限）、日线基础 |
| Pro | ¥99 | ¥990 | 除权因子、分钟 K、日内分时、五档盘口（**推荐**） |
| Expert | ¥199 | ¥1990 | 批量分时、WebSocket、财务数据、专线 |

> 完整限额（每分钟调用次数、单批标的数）见 `tickflow-plans.md`。本项目在 Pro 下即可覆盖大部分功能。

## 3. 配置

登录管理端 → 左侧「数据源配置」，选择套餐（Free / Pro / Expert）并填写 TickFlow API Key。保存时会把 Key 经 Fernet 加密后写入 `app_setting.data_source_config`（无 DDL），页面只展示末四位掩码。

```dotenv
# .env（仅用于推荐链接 / 渠道码；API Key 不再从环境变量读取）
# 可选：free/pro/expert；DB 配置优先，其次才是这里的环境变量
TICKFLOW_PLAN=pro
TICKFLOW_REFERRAL_URL=https://tickflow.org/auth/register?ref=JVZJXG4LR7
TICKFLOW_PROMO_CODE=JVZJXG4LR7
```

前端可读取 `GET /api/data-source` 获取 `{configured, plan, features, limits, referral_url, promo_code, degraded}`；该接口不会返回 Key。

- **API Key 只通过管理端「数据源配置」页加密存库**，不读取环境变量，不写入日志和接口响应。
- 加密密钥材料依次取 `DATA_SOURCE_SECRET_KEY` → `SERVICE_TOKEN`（SHA-256 派生）。推荐单独配置 `DATA_SOURCE_SECRET_KEY`，放在 `EnvironmentFile`（权限 0600）。
- 未选择套餐时默认按 Free 档节奏运行；修改套餐 / Key 保存后热生效，无需重启 api 容器/进程。
- 轮换加密密钥会导致已存 Key 无法解密（接口提示 `decrypt_failed`），请在轮换前清除并重新录入 Key。

## 4. 降级行为

| 场景 | 行为 |
|---|---|
| 未配置 Key | 核心页面正常；实时/分时/日 K 返回可读的 503 `not_configured`，前端提示配置 Key |
| 套餐权限不足 | 返回 503 `permission_denied`，提示升级套餐 |
| 触发限流 | 返回 429 `rate_limited`，前端提示稍后重试 |
| TickFlow 超时/上游错误 | 返回 502/504；行情类接口按 `quote_source.py` 的东财降级逻辑处理 |
| 东财降级 | 当日涨跌幅改用东财 `ulist`，定时刷新收敛到 15 分钟一次 |

## 5. 推荐链接与返佣披露

维护者可能与 TickFlow 存在推荐/返佣合作。推荐链接和渠道码通过 `TICKFLOW_REFERRAL_URL` / `TICKFLOW_PROMO_CODE` 配置，出现在 README、本文档和应用内提示中。

- 是否购买由你根据套餐和需求决定；
- 本项目不承诺数据准确性或投资收益；
- 如果你不希望使用推荐链接，可以直接访问 TickFlow 官网，不使用渠道码。

## 6. 数据条款

- TickFlow SDK 与数据受其服务条款约束；不要共享 Key、不要代他人请求、不要转售数据。
- akshare 本身是 MIT，但它抓取的东财/同花顺/新浪数据受各数据提供方条款约束。
- 本项目仅做研究用途的读取，不保证接口的可用性、准确性或持续性。
