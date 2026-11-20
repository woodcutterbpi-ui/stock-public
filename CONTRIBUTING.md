# 贡献指南

感谢参与。提交代码前请先阅读以下约定。

## 1. 贡献许可协议（CLA）

本项目采用 **AGPL-3.0 + 商业双许可**。为了保证维护者能够持续双许可和调整许可证，外部贡献需要签署贡献者许可协议（CLA），或明确同意将贡献版权授予维护者。

- 提交 PR 即表示你确认有权提交该代码，并同意按项目许可证发布；
- 首次较大贡献前，请通过 Issue 联系维护者签署 CLA；
- 不要提交你无权授权的代码、数据或素材。

## 2. 可以贡献什么

- Bug 修复、测试、文档改进；
- 数据源适配（在保留现有降级逻辑的前提下）；
- 前端/管理端体验改进；
- 性能与可观测性改进。

**不要提交**：

- 真实 API Key、密码、证书、个人信息；
- 未授权的行情数据、付费数据或抓取结果；
- 具体个股推荐、买卖建议、收益承诺类内容；
- 微信小程序代码（不在本仓库公开范围）。

## 3. 开发流程

```bash
# 后端
python3 -m venv .venv && source .venv/bin/activate
pip install -r theme/requirements.txt

# 前端
cd web && npm install
cd local-app && npm install
```

提交前尽量执行：

```bash
python3 -m compileall theme
cd web && npx tsc --noEmit
cd web && npm run build:h5
cd web/local-app && npm run build
```

## 4. 代码风格

- Python：沿用现有模块结构和小写蛇形命名；错误信息用中文，接口字段保持现有约定。
- TypeScript/React：沿用 Taro/React 现有写法；不要引入不必要的大型依赖。
- 提交信息：`add(...)` / `modify(...)` / `fix(...)` / `docs(...)`，与现有历史一致。
- 不要格式化无关文件，保持 diff 聚焦。

## 5. 数据源改动

- 保留 akshare/东财/TickFlow 的降级路径；
- 新增数据源时，不要直接替换现有实现，先加适配层和配置开关；
- 不要在日志、异常或接口响应中输出 Key；
- 涉及 TickFlow 套餐/限额的改动，同步更新 `docs/data-sources.md` 和 `docs/tickflow-plans.md`。

## 6. 安全与隐私

- 漏洞请按 [`SECURITY.md`](SECURITY.md) 私下报告，不要公开 Issue；
- 不要在 Issue/PR 中粘贴真实 Key、服务器 IP、用户数据；
- 提交前检查 `git diff`，确认没有把 `.env`、证书、调试文件带进来。

## 7. PR 检查清单

- [ ] 变更范围聚焦，说明动机和影响；
- [ ] 没有密钥、个人信息、未授权数据；
- [ ] 后端可编译，前端类型检查/构建通过；
- [ ] 涉及接口/配置的变更已更新文档；
- [ ] 同意 CLA 和项目许可证。
