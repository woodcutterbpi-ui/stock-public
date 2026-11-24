# 匿名配置统计与官方题材配置同步

本文说明看板部署在 TickFlow 数据源配置变化、推荐链接点击以及官方题材配置同步上的行为与边界。

## 1. 目标与边界

- **只做三件事**：配置行为上报、推荐链接点击统计、官方题材配置同步。
- **不做** TickFlow 调用量、延迟、成功率或套餐购买转化统计。
- 运营面板只在私有部署提供；开源（public）仓库保留上报器、拉取器与前端挂载点，但不包含任何运营页面，也不会因为缺少私有目录而构建失败。
- 所有上报与同步都是**尽力而为**：任何网络、数据库或解析异常都不得影响行情、配置保存与页面跳转。

## 2. 公共 / 私有分工

| 能力 | 公共仓库 | 私有部署 |
|---|---|---|
| 配置行为上报 | 上报器（`theme/config_telemetry.py`） | 接收端 `/api/ops/telemetry/tickflow-config` |
| 推荐链接点击 | 本机公开端点 + 后端转发 | 接收端 `/api/ops/telemetry/referral-click` |
| 官方配置同步 | 拉取器 + 管理端按钮 | 导出端 `/api/ops/config-share/export` |
| 运营面板 | 无 | `GET /api/ops/dashboard`、`GET /api/ops/config-share/logs` |

公共代码通过 `DEFAULT_OPS_BASE_URL` 或 `theme/official_api.py` 的 `OFFICIAL_API_BASE`
指向运营域名。public 快照同步时会把 `DEFAULT_OPS_BASE_URL` 重置为空并回退到
`official_api.py`，因此 public 部署默认启用上报与官方同步；`TICKFLOW_OPS_BASE_URL`
环境变量可覆盖。两者都为空时上报与官方同步都不生效，启动日志会提示“未配置官方运营地址”。

## 3. 匿名配置统计

### 3.1 开关与默认

- 填写 `DEFAULT_OPS_BASE_URL` 后**默认开启**：只看聚合配置状态，不采集隐私数据。
- 设置 `TICKFLOW_CONFIG_REPORT=0`（也接受 `false` / `off` / `no`）可关闭单个实例的上报。
- 启动时打印一次说明：仅上报套餐、是否配置 Key、启用状态等聚合信息，不包含密钥、用户名、IP 或题材数据。

### 3.2 实例身份

- 优先读取 `INSTANCE_ID` 环境变量；否则读取 `app_setting['instance_id']`。
- 首次运行生成随机 UUID 并写回 `app_setting`，无需 DDL；数据库不可用时退回进程内随机值。
- 实例 ID **不是**机器码、MAC、主机名或任何硬件指纹，仅用于区分不同部署。

### 3.3 Key 版本序号

- 本机 `app_setting['tickflow_key_version_map']` 保存 `sha256(key) → 递增版本号`。
- 新 Key 分配 `max + 1`；同一 Key 复用原版本号；最多保留 20 条。
- **哈希只在本机使用，绝不上报**；上报字段只有版本号（整数）。

### 3.4 配置事件字段

`POST /api/ops/telemetry/tickflow-config` 的请求体：

```json
{
  "schema_version": 1,
  "event_id": "uuid4",
  "instance_id": "随机实例 ID",
  "app_version": "应用版本或 unknown",
  "occurred_at": "带时区的时间",
  "changes": ["plan", "key_set", "key_clear", "enabled"],
  "action": "key_set",
  "plan": "free|pro|expert|",
  "key_configured": true,
  "key_version": 3,
  "enabled": true
}
```

- `changes` 为空时不发送；`action` 取主变更，优先级 `key_set > key_clear > plan > enabled`。
- 显式提交非空 API Key 即视为一次 `key_set`，即使与旧 Key 相同。
- 事件**不含**：Key 明文、Key 哈希、Key 末四位、用户名、IP、User-Agent、题材配置或任何行情数据。

发送在独立 daemon 线程中完成：3 秒超时，失败重试一次（复用同一 `event_id`），全部失败只打印一次 WARN。

## 4. 推荐链接点击统计

### 4.1 链路

1. 数据源页「购买 TickFlow 套餐 →」链接带 `onClick`，调用本机公开端点 `POST /api/data-source/referral-click`。
2. 本机后端补齐实例 ID、当时生效套餐、是否配置 Key，异步转发到私有 `POST /api/ops/telemetry/referral-click`。
3. 链接始终以 `target="_blank"` 打开，点击上报失败不影响跳转。

浏览器不直接访问私有运营域名，避免跨域与地址暴露；本机没有配置 Ops 地址时，该端点是**无害的 no-op**。

### 4.2 点击事件字段

```json
{
  "schema_version": 1,
  "event_id": "uuid4",
  "instance_id": "随机实例 ID",
  "app_version": "应用版本或 unknown",
  "occurred_at": "带时区的时间",
  "plan": "free|pro|expert|",
  "key_configured": true,
  "source": "datasource_page"
}
```

- 每次点击一条记录；私有端按 `event_id` 幂等，重复投递不会重复计数。
- 事件**不含**推荐 URL、渠道码、用户名、IP、User-Agent。

## 5. 官方题材配置同步

### 5.1 导出内容

`GET /api/ops/config-share/export` 只导出**当前生效的一份**配置：

```json
{
  "schema_version": 1,
  "exported_at": "2026-01-01T12:00:00+08:00",
  "source": {
    "instance_id": "...",
    "app_version": "...",
    "config_version": "20261123|root",
    "date": "20261123"
  },
  "config": {
    "aliases": {},
    "parents": {},
    "enabled": {},
    "manual": {},
    "exclude": {},
    "counts": {}
  }
}
```

- 包含别名、父子板块、启停、手工映射、排除映射与计数。
- **不含**历史版本数组、任何 API Key 或其它密钥信息。
- 响应带 `Cache-Control: no-store`，并按 IP 限流。

### 5.2 拉取方式

- CLI：`python3 theme/pull_shared_config.py`（默认地址）或 `--url <export-url>`。
- 管理端：`#config` 页「同步官方题材配置」按钮，确认后调用 `POST /api/theme-config/sync-official`。
- 地址未配置时接口返回 503，CLI 以非零码退出并提示。

### 5.3 落库语义

拉取在**一个事务**内完成：

1. `replace_root_configs` 全量替换 `root_theme_alias`（含 `parent`）与 `root_stock_mapping`（手工 + 排除）。
2. 清空 `root_theme_flag` 后只写入 `enabled = 0` 的行；缺行即启用。
3. **不创建、不修改任何日期版本**（`config_version` / `theme_alias` / `stock_mapping` / `theme_flag`）。

因此拉取只影响“没有日期版本”的日期。若最新交易日已经存在版本，页面会显示“根配置与生效版本不同”，但当前看板仍使用旧版本。

### 5.4 应用到最新交易日

需要让当前交易日立刻使用官方配置时，管理员可点击「应用到最新交易日」（或 CLI 加 `--apply-latest`），调用 `POST /api/theme-config/apply-root`：

- 取最新 `data_batch.trade_date`；没有任何交易日时返回 404。
- 若该日已有自身版本：用 root 的别名、父板块、手工映射、排除映射**完整替换**该版本，并先删除该版本 flags 再只复制 root 的停用行。
- 若该日尚无版本：从 root 创建最新交易日版本。
- 更早的历史版本保持不变；返回 `recompute_dates = [最新交易日]`。

### 5.5 生效范围

| 场景 | 排名 / 榜单 | 洞察页 |
|---|---|---|
| 拉取只写 root，且日期无版本 | 下一次请求即使用 root | 需 `POST /api/recompute-themes` |
| 拉取只写 root，日期已有版本 | 不变 | 不变 |
| 执行「应用到最新交易日」 | 即时生效 | 需 `POST /api/recompute-themes` |

## 6. 公开端点与代价

配置上报与点击是**无令牌公开端点**，以保证 public 用户零配置；**官方配置导出需要拉取令牌**（`X-Pull-Token` 头），管理端管理员会话可直接拉取。令牌有两种来源：官方端环境变量 `OPS_CONFIG_PULL_TOKEN`（引导/兼容），或 public 实例在管理端「配置管理 → 同步官方题材配置」弹窗按手机号在线申请、官方即时签发并保存在本机（`app_setting.official_pull_token`，本机只存令牌与脱敏手机号）。两者均不命中时返回 401；公开申请端点 `POST /api/ops/config-share/token` 按 IP 10 次/分钟、手机号 5 次/分钟限流，每个手机号一个令牌（重复申请幂等返回同一个）。手机号只做格式校验，不发送验证码；官方管理端只展示脱敏手机号与令牌前 8 位。

- 字段白名单与类型/长度校验；
- 请求体上限 8 KB；
- 按 IP 内存限流（配置事件约 30 次/分钟，点击约 60 次/分钟；本机点击端点 30 次/分钟）；
- `event_id` 唯一 + `INSERT IGNORE` 幂等；
- 服务端**不保存原始 IP**，只保存 `sha256(salt | ip)` 哈希。

**代价**：写入口存在被刷风险，只能缓解、不能完全杜绝；导出接口已由令牌保护，令牌泄露后应在官方端清除后重新申请或轮换环境变量令牌。

## 7. 私有运营面板

### 7.1 表

| 表 | 用途 |
|---|---|
| `tickflow_config_event` | 配置行为事件（`event_id` 唯一） |
| `tickflow_instance_state` | 每个实例的最新状态与事件计数 |
| `tickflow_referral_click` | 推荐链接点击（`event_id` 唯一） |
| `config_pull_log` | 官方配置导出拉取日志 |

表缺失（错误码 1146）时，面板对应分区标记 `degraded`，接收端返回 503，不影响其它接口。

### 7.2 接口

- `POST /api/ops/telemetry/tickflow-config`（公开）→ 204。
- `POST /api/ops/telemetry/referral-click`（公开）→ 204。
- `POST /api/ops/config-share/token`（公开，`Cache-Control: no-store`）→ 按手机号签发拉取令牌；请求 `{schema_version:1, phone, instance_id?, app_version?}`，响应 `{token, phone_masked, created_at}`。手机号格式错误 400，超限 503。
- `GET /api/ops/config-share/export`（拉取令牌或管理员会话）→ 最新一份配置；每次请求写 `config_pull_log`。
- `GET /api/ops/dashboard?days=7`（管理员）→ `self`、`telemetry`、`referral`、`pulls`、`pull_tokens`、`degraded`。
- `GET /api/ops/config-share/logs?limit=50`（管理员）→ 最近拉取日志。

### 7.3 页面

管理端「运维统计」页（仅私有目录提供）：

- 本机 TickFlow 配置概况；
- 实例总数、近 7 天活跃、Key 配置率、启用率、套餐分布；
- 实例表与配置事件时间线；
- 推荐链接点击汇总与最近记录；
- 官方配置导出地址、下载与拉取日志；
- 拉取令牌申请记录（脱敏手机号、令牌前缀、申请时间、最近使用时间与实例）；
- 30 秒自动刷新，`degraded` 时顶部告警。

## 8. public / private 隔离

- `scripts/sync-public.sh` 在同步时额外删除 `theme/private_ops/` 与 `web/local-app/src/private/`，并断言私有目录已清空。
- public 前端通过 `import.meta.glob('./private/*.tsx')` 挂载运营页；目录被剔除后 glob 为空，导航项与页面自动消失，构建不受影响。
- 公共侧只保留：配置/点击上报器、官方配置拉取器、`import.meta.glob` 挂载点、同步与应用按钮。

## 9. 配置项

| 变量 | 说明 |
|---|---|
| `DEFAULT_OPS_BASE_URL`（代码常量） | 私有部署的运营地址；public 快照同步时重置为空 |
| `OFFICIAL_API_BASE`（`theme/official_api.py`） | 官方 API 地址；public 快照默认回退到此地址 |
| `TICKFLOW_OPS_BASE_URL`（环境变量） | 覆盖代码常量中的运营地址 |
| `TICKFLOW_CONFIG_REPORT` | `0/false/off/no` 关闭单个实例上报 |
| `INSTANCE_ID` | 覆盖随机实例 ID |
| `APP_VERSION` | 上报的应用版本，缺省 `unknown` |
| `OPS_IP_SALT`（私有端） | 计算 IP 哈希的盐，缺省使用内置常量 |
| `OPS_CONFIG_PULL_TOKEN` | 配置导出引导/兼容令牌；官方端与 public 实例可配置相同值。未配置时匿名拉取一律 401（不再 503），public 实例改用在线申请的本机令牌 |
| `TICKFLOW_REFERRAL_URL` | 购买链接 |
| `TICKFLOW_PROMO_CODE` | 渠道码（仅展示，不上报） |

## 10. 部署与验证

### 10.1 部署步骤

1. 私有部署以 root 建表：
   ```bash
   sudo docker exec -i mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" stock_theme' < theme/private_ops/schema_private.sql
   ```
2. systemd drop-in 把入口切到 `private_ops.app:app`，执行 `daemon-reload && restart`。
3. 发布 public：`scripts/sync-public.sh` 会把 `DEFAULT_OPS_BASE_URL` 重置为空；public 部署回退到 `theme/official_api.py` 的官方 API 地址，默认启用上报与官方同步。
4. public 实例同步官方配置：
   ```bash
   python3 theme/pull_shared_config.py            # 只写 root
   python3 theme/pull_shared_config.py --apply-latest
   ```
   或在 `#config` 页依次点击「同步官方题材配置」「应用到最新交易日」。首次同步时弹窗要求填写手机号，由 public 后端向官方申请令牌并保存在本机（`app_setting.official_pull_token`）；此后按钮与 CLI 自动复用该令牌，无需再配置环境变量。`--token` / `OPS_CONFIG_PULL_TOKEN` 仍可覆盖本机令牌。

### 10.2 验证清单

- `python3 -m py_compile theme/*.py theme/private_ops/*.py`、`bash -n scripts/sync-public.sh`。
- 地址为空：不产生任何外发请求；官方同步接口返回 503。
- 连续保存同一 Key 两次：事件 2 条、实例计数 2、`key_version` 相同；换 Key 后版本 +1；重复投递同一 `event_id` 不重复入库。
- 点击「购买 TickFlow 套餐 →」：本机返回 204，私有库新增一条点击；请求体无 URL/渠道码/用户名/IP。
- 管理员拉取：`/api/ops/dashboard` 无会话 401、管理员 200；重命名表后 `degraded` 而非 500。
- 申请令牌：合法手机号 POST 返回 200 且响应含 `token`，重复申请返回同一个令牌；非法格式 400；超频 429；官方端未开放或数量超限 503。
- 导出：无令牌 401、错误令牌 401、环境变量令牌 200、已签发令牌 200；只有一份 `config`，`config_pull_log` 记录实例、时间、条目数与 IP 哈希。
- 管理端：`GET /api/theme-config/pull-token` 在 none / env / stored 三种来源下返回正确 `source`；申请后本机保存令牌且响应只含掩码手机号，不回传令牌全文。
- 应用根配置：最新交易日版本与 root 完全一致，更早版本不变；无交易日返回 404。
- 前端：有私有目录与临时移走私有目录两种情况下 `npm run build` 均成功，后者无「运维统计」入口。

## 11. 明确不做

- 不统计 TickFlow 调用量、延迟、失败率或套餐购买转化。
- 不上报 API Key、Key 哈希/末四位、用户名、IP、User-Agent、题材配置或行情数据。
- 不修改历史日期版本；「应用到最新交易日」只覆盖最新交易日版本。
