# 自托管指南

本文覆盖 Docker 快速部署、手工部署、初始化数据、HTTPS 和常见问题。

## 1. 前置条件

- Linux 主机（推荐 Debian / Ubuntu）+ Docker Engine，带 Compose v2
- 2 GB 以上内存（MySQL + Python 镜像）
- 能访问 akshare / 东方财富；如需实时/分时，准备 TickFlow Key
- 生产环境建议 2 核 4 GB 以上，并配置域名和 HTTPS

## 2. Docker 快速部署

```bash
git clone <your-repo-url> stock
cd stock
cp .env.example .env
```

编辑 `.env`，至少修改：

```dotenv
STOCK_DB_PASSWORD=<强密码>
MYSQL_ROOT_PASSWORD=<强密码>
SERVICE_TOKEN=<随机长字符串>
DATA_SOURCE_SECRET_KEY=<可选，加密存储 TickFlow Key 用>
```

启动：

```bash
docker compose up -d --build
docker compose ps          # 等待 mysql/api 变为 healthy
curl http://127.0.0.1:8000/health
```

打开 `http://127.0.0.1:8080`（H5）和 `http://127.0.0.1:8080/local-app/`（管理端）。

### H5 与管理端同域部署

`web` 容器用同一个 nginx 站点同时提供两个 SPA：

| 路径 | 内容 |
|---|---|
| `/` | H5（Taro，hash 路由） |
| `/local-app/` | 管理端 SPA（Vite，hash 路由） |
| `/local-app/login.html` | 管理端登录页 |
| `/api/` | FastAPI |
| `/health`、`/docs`、`/openapi.json` | FastAPI |

- local-app 左侧抽屉的「数据观察」链接 `/#/pages/insight/insight` 指向根路径 H5。
- H5 使用相对 `/api`；local-app 生产环境使用 `window.location.origin`，同源反代，无需 CORS。
- 如果部署到子路径（如 `/stock/`），需要同时调整 Taro `publicPath`、Vite `base` 和 local-app 的 H5 链接；默认根路径不需要改。
- 可选：保留生产环境的 nginx `auth_request` 门禁时，在 `/local-app/` 增加 `auth_request /api/auth/verify;`，但必须豁免 `/local-app/login.html` 和静态资源；Docker 默认只依赖应用自身登录。
- 不需要把 nginx、API、MySQL 合并进同一个容器；同域部署不等于同容器。

### 创建管理员

不要把默认密码写进代码或镜像。第一次启动后手工创建：

```bash
docker compose exec api python users.py create-user --username admin --admin
```

命令会提示输入密码。管理员可以创建普通用户、修改题材配置；普通用户只能看看板（统计分析 / 我的自选），看不到也无法访问配置管理。

### 首次数据刷新

数据库初始为空，题材配置也以 MySQL 为准。先登录管理端配置题材/别名（或设置 `DEMO_MODE=1` 使用示例数据），再触发刷新：

```bash
curl -X POST "http://127.0.0.1:8000/api/refresh-data" \
  -H "X-Service-Token: <SERVICE_TOKEN>"
curl "http://127.0.0.1:8000/api/refresh-data"
```

刷新会调用 akshare/东财，耗时取决于网络和标的数量。非交易日可能没有当日数据；可以指定日期：

```bash
curl -X POST "http://127.0.0.1:8000/api/refresh-data?date=20261114" \
  -H "X-Service-Token: <SERVICE_TOKEN>"
```

### 没有网络 / 想快速看界面

在 `.env` 设置 `DEMO_MODE=1`，再调用刷新接口，会运行 `demo_seed.py` 写入一个虚构的示例交易日：

```dotenv
DEMO_MODE=1
```

```bash
curl -X POST "http://127.0.0.1:8000/api/refresh-data?date=20261118" \
  -H "X-Service-Token: <SERVICE_TOKEN>"
```

也可以手动执行：

```bash
docker compose exec api python demo_seed.py --date 20261118
```

示例数据使用虚构代码（`999001` 等）和名称，不代表任何真实标的；生产环境请设回 `DEMO_MODE=0`。

## 3. 手工部署（不用 Docker）

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r theme/requirements.txt

mysql --default-character-set=utf8mb4 -u root -p < theme/db_schema.sql
cp .env.example .env               # 配置 STOCK_DB_*、SERVICE_TOKEN

cd theme
python3 -m uvicorn api:app --host 0.0.0.0 --port 8000
```

前端：

```bash
cd web
npm install
npm run build:h5                   # dist/h5

cd local-app
npm install
npm run build                      # dist/
```

用 nginx/Caddy 把 `dist/h5` 作为站点根目录，`dist/` 挂到 `/local-app/`，并将 `/api/` 反代到 `127.0.0.1:8000`（可参考 `web/nginx.conf`）。

## 4. HTTPS

小程序/自建客户端需要 HTTPS。推荐用 Caddy 自动证书：

```caddyfile
example.com {
    handle /api/* {
        reverse_proxy 127.0.0.1:8000
    }
    handle /local-app/* {
        root * /srv/stock/local-app
        try_files {path} /index.html
        file_server
    }
    handle {
        root * /srv/stock/h5
        try_files {path} /index.html
        file_server
    }
}
```

FastAPI 自身也可以启用 TLS（`API_SSL=1` + `SSL_CERTFILE`/`SSL_KEYFILE`），但生产更推荐由反向代理终止 TLS，API 保持 `API_SSL=0`。

## 5. 自建客户端

公开仓不包含微信小程序代码。需要小程序或其他客户端时：

- 通过同一套 `/api` 接口开发；
- 小程序要求 HTTPS 域名，并在微信公众平台配置 request 合法域名；
- 证券/金融类小程序可能需要额外类目资质，请先确认平台规则。

## 6. 定时刷新

刷新节奏由「数据源配置」页选择的套餐决定（Free 60s / Pro 6s / Expert 3s），
`batch_interval_seconds` 定义批次间隔；**有效节奏 = max(配置间隔, 单轮实际耗时)**。
推荐用常驻循环模式运行：

```bash
cd theme
/usr/bin/python3 scheduled_refresh.py --loop
```

`theme/theme-refresh.service` 已改为 `Type=simple` + `Restart=always` +
`ExecStart=/usr/bin/python3 scheduled_refresh.py --loop`，每轮从数据库读取最新套餐间隔，
改套餐**无需重启进程或 daemon-reload**。`theme/theme-refresh.timer` 已停用（文件保留作回退）；
从旧版本升级时：

```bash
sudo systemctl daemon-reload
sudo systemctl disable --now theme-refresh.timer
sudo systemctl enable --now theme-refresh.service
```

> 回退到定时器：`systemctl disable --now theme-refresh.service && systemctl enable --now theme-refresh.timer`，
> 并把 service 改回 `Type=oneshot`（文件中已保留注释说明）。

Docker 部署默认已包含 `scheduler` 服务（`scheduled_refresh.py --loop --api-base http://api:8000`），随
`docker compose up -d` 启动，交易时段按套餐间隔自动刷新；也可以改用宿主机 cron 调用
`curl -X POST .../api/refresh-data?scheduled=1`，或手动/外部调度触发。

`maintenance.start_refresh` 还有第二道防线：`scheduled=1` 时若距上一次实际启动未到
`batch_interval_seconds`（记录在 `app_setting.data_source_last_scheduled_at`），直接返回
`skipped`；手动刷新（不带 `scheduled`）不受限。

`theme/theme-intraday.service` 用于常驻盘中采集（`intraday_collector.py --loop`），按需启用。

## 6.1 数据源配置与 API Key 加密

管理端「数据源配置」页（`#datasource`，需管理员）把套餐与 API Key 存入
`app_setting.data_source_config`（无 DDL）。Key 用 Fernet 加密落库，密钥材料依次取
`DATA_SOURCE_SECRET_KEY` → `SERVICE_TOKEN`（SHA-256 派生）。
**强烈建议**单独配置 `DATA_SOURCE_SECRET_KEY`；轮换密钥会导致已存 Key 无法解密
（接口回退环境变量并提示 `decrypt_failed`，不会自动删除密文）。响应只返回掩码与
`key_origin`，日志不含明文/密文。

保存套餐或 Key 前会探测 TickFlow 实际能力；所选套餐声明支持但实测无权限时返回
**409 `plan_mismatch`**，确认后以 `force=true` 保存。详见 [`data-source-config-plan.md`](data-source-config-plan.md)。


## 7. 备份与升级

备份数据库：

```bash
docker compose exec mysql sh -c \
  'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" stock_theme' > backup-$(date +%F).sql
```

升级：

```bash
git pull
docker compose up -d --build
```

## 8. 常见问题

**mysql 一直 unhealthy**
检查 `.env` 中 `STOCK_DB_PASSWORD` / `MYSQL_ROOT_PASSWORD` 是否为空或含特殊字符；首次初始化只在数据卷为空时执行，改 schema 后需要重建卷（会丢数据）。

**/api/refresh-data 返回 401**
`SERVICE_TOKEN` 为空或请求头不匹配。也可以在管理端用管理员会话调用。

**H5 打开是空白**
确认 `web` 容器构建成功；Taro H5 产物在 `web/dist/h5`。检查 nginx 的 `try_files` 和 `/api` 反代。

**分时/日 K 报 503**
未在管理端「数据源配置」录入 TickFlow API Key，或套餐不含分钟 K/分时。见 [`data-sources.md`](data-sources.md)。

**数据日期不对**
服务器时区应为 `Asia/Shanghai`；容器默认使用 UTC，但业务代码按上海时区计算。可在 compose 中加 `TZ=Asia/Shanghai`。
