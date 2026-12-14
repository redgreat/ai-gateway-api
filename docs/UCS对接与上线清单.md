# UCS 对接与上线清单

> 2026-12-15 整理。登录链已验证：**UCS fat 可达、密码模式转发正常**（错误密码返回"无效的账号或密码"，说明 client 凭据已被 UCS 接受）。但要正式用，还有几项必须办。

## 1. 必须在 UCS 办理的事项（阻塞登录/菜单）

| # | 事项 | 现状 | 谁办 |
| --- | --- | --- | --- |
| 1 | 在 UCS（fat/prod）**注册 ai-gateway 应用**，拿到独立 `client_id` / `client_secret` | 本地联调暂时借用 `sales-crm-client` 的凭据——这只为验证链路，**不能上生产** | 运维/用户中心管理员 |
| 2 | 拿到本应用的 **menus 接口地址**（CRM 用的是 `https://uc-fat.lunz.cn/api/...` 形式） | `menus_url` 当前为空，登录后没有菜单和按钮权限数据 | 同上 |
| 3 | 在 UCS 为本应用**配置菜单树与按钮权限码**（widget） | 权限码清单见 §2 | 同上 |
| 4 | 给使用人**分配角色** | 首次登录网关会自动建本地 staff 并绑定 UCS 工号，但菜单/按钮按 UCS 角色下发 | 同上 |
| 5 | 确认 `scopes`：本应用需要哪些 scope（参照 CRM 的 `sales-crm app-xxx uc-users-outside-api` 格式，换成网关应用自己的） | 暂用 CRM 的 | 同上 |

## 2. 需要 UCS 配置的按钮权限码（widget）

后端 `require_widget` 逐接口校验，与前端 `v-permission` 同名：

| 菜单 | 查看 | 写操作 |
| --- | --- | --- |
| 渠道 | `channel:view` | `channel:edit` |
| 模型别名 | `model:view` | `model:edit`、`model:publish`（发布/停用/回滚单独收权） |
| 路由策略 | `routing:view` | `routing:edit`、`routing:kill`（立即关停单独收权） |
| 系统对接 | `system:view` | `system:edit` |
| API Key | `apikey:view` | `apikey:edit` |
| 调用日志 | `log:view` | — |
| 账号/角色 | `staff:view` | `staff:edit` |
| 系统设置（含字典） | `setting:view` | `setting:edit` |

**降级行为**（已内置，便于联调）：UCS 菜单为空时前端不隐藏按钮，但后端无 widget 快照时会拒绝写操作。所以正式使用前必须完成 §1-3，否则管理面写操作全部 403。

## 3. 前端联调操作步骤（本地）

```bash
# 1. 后端（ai-gateway-api）
uv run python scripts/start.py        # api on 127.0.0.1:8080
AIGW_ROLE=worker uv run python scripts/start.py   # worker（可选）

# 2. 前端（ai-gateway-ui）
pnpm install && pnpm dev              # http://localhost:5173
```

登录用工号（`ZR`+8 位数字）+ UCS 密码。认证链路实测：
- 错误密码 → `UNAUTHENTICATED / 无效的账号或密码！`（说明 UCS 密码模式转发工作正常）
- 工号格式错 → `VALIDATION_FAILED` 字段级提示

## 4. 测试环境发布清单（W4-3 预备）

| # | 事项 |
| --- | --- |
| 1 | 建 `ai-gateway-api` 的 GitLab 仓，推代码，配 Jenkins（Dockerfile 已就绪：`uv run python scripts/build_dist.py` 后 `docker build`） |
| 2 | K8s secret：数据库 DSN、Redis DSN、UCS client_secret、`security.master_key`、`security.channel_secret_key`（生成方式见 README） |
| 3 | conf 换成 prod 的 UCS 端点（identity.lunz.cn 系） |
| 4 | worker 单独部署一个副本（procrastinate 周期任务多副本天然去重，可放心扩） |
| 5 | Nginx 反代：`/api` → api 服务，`/v1` → api 服务（业务调用面），静态文件指向前端镜像 |
