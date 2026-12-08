# 量子易盘 · A 股题材研究看板

> **免责声明**：本项目及其数据仅供技术研究与学习使用，不构成任何投资建议、荐股或收益承诺。投资有风险，决策需自行判断。数据可能延迟、缺失或错误，请以交易所和券商行情为准。

一个面向 A 股短线题材研究的开源自托管看板：题材排名、涨停梯队、题材洞察、市场活跃度、自选行情、个股分时/日 K/F10。后端 FastAPI + MySQL，前端 Taro H5 + React 管理端。

> **开源范围**：本仓库包含后端、H5 和管理端；微信小程序客户端为私有实现，不在本仓库公开。你可以基于 API 自行开发小程序或其他客户端。

## 小程序

微信小程序客户端（今日历 / 数据观察）为私有实现，不包含在本仓库中；可直接扫描下方小程序码体验。

<img src="web/src/assets/miniapp-qr.jpg" alt="小程序码" width="180" />

## 功能

- **今日历 / 题材洞察**：农历、干支、节气、神煞；市场活跃度、涨停分布、题材强弱对比。
- **题材排名**：一级/子题材、龙头/中军/跟风、炸板率、历史龙头、近七日强势股。
- **连板天梯**：首板到最高板、晋级率、断板名单、连板统计。
- **我的自选**：分组、排序、实时行情、微缩分时、流通市值、10s/30s 涨速与异动高亮。
- **个股弹层**：分时、日 K、换手率、筹码分布（近似）、F10 资料。
- **配置管理**：题材别名、个股归属、角色调整、版本管理（管理端）。
- **数据源配置**：TickFlow 套餐（Free/Pro/Expert）与 API Key 加密存储；保存前探测实际能力，
  套餐同时驱动采集节奏、价格层刷新与前台轮询频率（管理端）。
- **多用户**：管理员/普通用户、会话登录；普通用户仅可看看板，配置管理仅管理员可见。

## 技术栈

| 层 | 技术 |
|---|---|
| 后端 | Python 3.10+、FastAPI、pymysql、MySQL 8 |
| 数据 | akshare、东方财富/同花顺公开接口、TickFlow（可选） |
| H5 | Taro 4、React 18、TypeScript |
| 管理端 | React 18、Ant Design、Vite |
| 部署 | Docker Compose、nginx、systemd（可选） |

## 架构

```
浏览器 / 自建客户端
  ├── Taro H5        ── /api ──┐
  └── local-app SPA  ──────────┤
                               ▼
                        FastAPI (theme/api.py)
                         ├── MySQL 8（stock_theme）
                         ├── akshare / 东财（免费源）
                         └── TickFlow SDK（自备 Key）
```

## 快速开始（Docker）

前置：Linux 主机（推荐 Debian / Ubuntu）+ Docker Engine + Compose v2。本项目以 Linux 为唯一部署环境（容器镜像均为 Linux），不为 Windows 原生环境做适配。

```bash
git clone <your-repo-url> stock
cd stock
cp .env.example .env
# 编辑 .env：至少修改 STOCK_DB_PASSWORD、SERVICE_TOKEN
docker compose up -d --build
```

初始化管理员（不要使用默认密码）：

```bash
docker compose exec api python users.py create-user --username admin --admin
```

打开 `http://127.0.0.1:8080`（H5）和 `http://127.0.0.1:8080/local-app/`（管理端）。首次启动数据库是空的；题材配置以 MySQL 为准，请先在管理端「配置管理」添加题材/别名，或设置 `DEMO_MODE=1` 使用示例配置，然后再触发一次数据刷新。空库首次刷新必须显式传 `date`：

```bash
curl -X POST "http://127.0.0.1:8000/api/refresh-data?date=YYYYMMDD" \
  -H "X-Service-Token: <你的 SERVICE_TOKEN>"
curl -H "X-Service-Token: <你的 SERVICE_TOKEN>" \
  "http://127.0.0.1:8000/api/refresh-data"   # 查看进度
```

> `docker-compose.yml` 默认包含 `scheduler` 容器，交易时段会按套餐间隔自动刷新，无需手动触发。
> 首次刷新会访问 akshare/东财，耗时取决于网络；非交易日可能没有当日数据。
> 需要实时行情 / 分时 / 自选微缩图时，在管理端「数据源配置」页选择 TickFlow 套餐并填写 API Key，保存后采集节奏与前台轮询会自动按套餐调整。
> 没有网络或只想看界面：在 `.env` 设置 `DEMO_MODE=1`，刷新接口会写入虚构的示例数据（不代表任何真实标的）。
> H5 与管理端同域部署：管理端左侧抽屉的「数据观察」会跳转到 `/#/pages/insight/insight`；API 统一走 `/api`。
> 公开面（匿名可访问）仅聚合接口：`/api/calendar`、`/api/display-mode`、`/api/insight`、`/api/data-source` 与 `/health`；`/api/insight` 不返回个股明细。个股名单、题材映射、实时/历史行情、自选与刷新状态等接口均需登录会话（`X-Session-Token`）。

## 本地开发

后端：

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r theme/requirements.txt
mysql --default-character-set=utf8mb4 -u root -p < theme/db_schema.sql
cp .env.example .env                 # 配置 STOCK_DB_*
cd theme
python3 -m uvicorn api:app --host 0.0.0.0 --port 8000
```

H5：

```bash
cd web
npm install
npm run dev:h5        # http://127.0.0.1:10086，/api 代理到 8000
npm run build:h5      # 产物 dist/h5
```

管理端：

```bash
cd web/local-app
npm install
npm run dev           # http://127.0.0.1:10095
npm run build
```

> 微信小程序客户端不在本仓库公开。需要小程序时，可基于同一套 `/api` 自行实现；正式发布需要自己的 AppID、HTTPS 域名和相应类目资质。

## 数据源与 TickFlow

- **核心题材/涨停分析**：akshare + 东财公开接口，**不需要 TickFlow Key**。
- **实时行情、分钟 K、日内分时、自选微缩图**：推荐配置 TickFlow；未配置时相关功能会降级或提示。
- **套餐驱动节奏**：管理端「数据源配置」页可选择 Free / Pro / Expert 三档，套餐同时决定后端采集批次间隔、价格层刷新间隔、各接口缓存 TTL 与前台轮询频率；保存前会探测 Key 的实际能力，能力与套餐不匹配时提示确认（可强制保存）。
- 套餐能力矩阵、限额、推荐购买入口见 [`docs/data-sources.md`](docs/data-sources.md)；三档能力与节奏对照见 [`docs/tickflow-plans.md`](docs/tickflow-plans.md)。

配置方式：登录管理端 → 左侧「数据源配置」，选择套餐并填写 TickFlow API Key。Key 经 Fernet 加密存入 `app_setting`（无 DDL），页面只展示末四位掩码；**API Key 不再从环境变量读取**。

> 加密密钥材料依次取 `DATA_SOURCE_SECRET_KEY` → `SERVICE_TOKEN`（SHA-256 派生），**推荐单独配置 `DATA_SOURCE_SECRET_KEY`**。轮换该密钥会导致已存 Key 无法解密，需在轮换前清除并重新录入。
>
> 是否购买由其套餐与你的需求决定，本项目不承诺收益。

## 配置

完整环境变量见 [`.env.example`](.env.example)。加载优先级：

1. 进程环境变量
2. 仓库根目录 `.env`
3. `theme/.env`
4. `/etc/stock-theme-db.env`（旧部署兼容）


## 匿名配置统计

官方 API 地址见 `theme/official_api.py`（私有部署也可由 `theme/config_telemetry.py` 的 `DEFAULT_OPS_BASE_URL` 或环境变量 `TICKFLOW_OPS_BASE_URL` 覆盖）。public 快照默认指向该官方地址，默认开启两项**匿名**统计；可用环境变量覆盖或关闭：

- **配置行为事件**：保存数据源配置时上报「是否配置 Key、套餐、启用状态」等变化。字段仅含事件 ID、随机实例 ID、应用版本、时间、变更项、套餐、是否配置 Key、本机 Key 版本序号、启用状态。
- **推荐链接点击**：数据源页「购买 TickFlow 套餐 →」被点击时，由本机后端补齐实例 ID、当时套餐与 Key 状态后转发，每次点击一条。字段仅含事件 ID、随机实例 ID、应用版本、时间、套餐、是否配置 Key、来源页面。

**不包含**：API Key 明文/哈希/末四位、用户名、IP、User-Agent、推荐 URL、渠道码或题材数据。实例 ID 是随机 UUID，不是机器码；Key 版本序号只在本机把 `sha256(key)` 映射为递增整数，哈希不出本机。

设置 `TICKFLOW_CONFIG_REPORT=0`（也接受 `false` / `off` / `no`）可关闭单个实例上报；地址为空时不产生任何外发请求，启动日志会提示「未配置官方运营地址」。

> 私有部署另提供题材配置导出接口（请求头 `X-Pull-Token`）：public 实例可在管理端「配置管理 → 同步官方配置」弹窗获取令牌——**默认粘贴 TOKEN**（用微信扫描弹窗内的官方小程序码，进入小程序点击「我的TOKEN」复制），也可切换到「手机号申请」在线申请；令牌由官方即时签发并保存在本机，此后按钮与 `python3 theme/pull_shared_config.py`（只写根配置）自动复用；也可继续用 `OPS_CONFIG_PULL_TOKEN` 环境变量或 `--token` 覆盖。令牌缺失或错误返回 401。完整说明、字段清单与代价见 [`docs/ops-telemetry.md`](docs/ops-telemetry.md)。

## 目录结构

```
theme/                 FastAPI 后端、数据管道、MySQL 访问层
web/                   Taro H5
web/local-app/         管理端 SPA（题材配置、用户管理、统计分析、数据源配置）
docs/                  数据源、部署、套餐快照、改造方案
scripts/               发布与维护脚本
```

## 开源协议与商业许可

- 开源版本采用 **GNU AGPL-3.0**，见 [`LICENSE`](LICENSE)。
- 闭源集成、托管服务、白标分发等需要 **商业许可**，请通过仓库 Issue 联系维护者。
- 贡献前请阅读 [`CONTRIBUTING.md`](CONTRIBUTING.md)；由于项目采用双许可，贡献需要签署 CLA。
- 安全问题请按 [`SECURITY.md`](SECURITY.md) 私下报告，不要公开 Issue。

## 常见问题

**Q：没有 TickFlow Key 能跑吗？**
能。题材排名、涨停梯队、洞察等核心功能走免费源；实时/分时/日 K 会提示配置 Key 或降级。

**Q：怎么切换 Free / Pro / Expert 套餐？**
登录管理端 → 左侧「数据源配置」，选择套餐、填写 TickFlow API Key 并保存；保存前会探测 Key 的实际能力（能力缺失时提示确认，可强制保存）。套餐决定采集批次间隔、价格层刷新与页面轮询频率，保存后无需重启，其它进程最多 10 秒后生效。

**Q：自选页的「涨速」为什么是 —？**
涨速由价格层按套餐节奏采样计算：Free 的 60 秒采样无法构成 10s/30s 窗口，恒为 `—`；Pro 仅 30s 窗口；Expert 同时提供 10s/30s。刚重启、开盘前 30 秒或标的刚加入自选时样本不足，也会显示 `—`。

**Q：为什么首次启动没有数据？**
数据库是空的，且题材配置以 MySQL 为准。先在管理端配置题材（或设置 `DEMO_MODE=1` 使用示例配置），再触发 `/api/refresh-data`。

**Q：可以商用吗？**
可以，但 AGPL-3.0 要求分发修改版或作为网络服务提供时公开源代码；不想遵守就购买商业许可。

**Q：数据准确吗？**
不保证。项目主要读取公开接口和第三方 API，可能存在延迟、缺失、口径差异；仅供研究。

## 赞助

如果觉得这个软件有帮助，请作者喝杯咖啡吧。

<img src="docs/images/sponsor.jpg" alt="赞赏码" width="260" />

赞助完全自愿，不影响软件使用。
