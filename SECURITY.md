# 安全政策

## 报告漏洞

请不要在公开 Issue 中披露安全问题。请通过以下方式私下联系维护者：

- 在仓库的 Security 页面使用 “Report a vulnerability”（推荐）；
- 或通过仓库 Issue 请求一个私下沟通渠道，不要在 Issue 中写利用细节。

请尽量提供：

- 受影响的版本/提交；
- 复现步骤或最小 PoC；
- 影响范围（数据泄露、权限绕过、RCE、DoS 等）；
- 你希望的处理方式和披露时间。

## 支持范围

- 默认只维护 `main` 分支的最新版本；
- 旧版本不保证安全更新；
- 第三方数据源（TickFlow、akshare、东财等）的问题请同时反馈给对应提供方。

## 已知边界

- 本项目是自托管工具，默认不提供公网多租户服务；部署者需自行配置 TLS、防火墙、反向代理和访问控制。
- 管理端写接口需要管理员会话；请勿把管理员账号共享给不受信任的人。
- 数据库密码、`SERVICE_TOKEN` 只应放在环境变量或权限 0600 的 env 文件中；TickFlow API Key 只通过管理端加密存库。
- 不要把 `.env`、`certs/`、`theme/data/`、数据库备份提交到仓库或公开分享。

## 数据源 API Key 的存储

- 管理端「数据源配置」页可把 TickFlow API Key 加密存入 `app_setting.data_source_config`（无 DDL）。
  明文只出现在请求体与内存中；落库为 Fernet 密文（`api_key_enc`），并单独保存末四位
  `api_key_last4` 供掩码展示。
- 加密密钥材料依次取 `DATA_SOURCE_SECRET_KEY` → `SERVICE_TOKEN`（SHA-256 派生）。
  **推荐单独配置 `DATA_SOURCE_SECRET_KEY`**，避免与其它令牌共用。
  轮换该密钥会导致已存 Key 无法解密，接口返回 `key_error="decrypt_failed"`，
  不会自动删除密文——请在轮换前清除并重新录入 Key。API Key **不再从环境变量读取**。
- 所有读取接口只返回 `key_origin`（db/none）与掩码，**绝不返回明文或密文**；错误文本与日志
  中的 Key 形态已脱敏（`_redact`）。生产日志应确认无 `api_key_enc` / `gAAAA` 输出。
- 保存套餐/Key 前会探测 TickFlow 实际能力；探测使用临时客户端、不落库、不打印 Key。
- Key 落库扩大了数据库备份与配置泄露的影响面：备份文件与 `app_setting` 表需按敏感数据保管，
  数据库账号权限应保持最小化。


## 安全建议

- 生产环境使用 HTTPS；
- 定期更新依赖（`pip list --outdated`、`npm outdated`）；
- 限制 MySQL 端口暴露；
- 定期备份数据库；
- 发现异常登录/请求时，吊销会话并轮换 `SERVICE_TOKEN` 和相关 Key。
