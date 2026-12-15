# UCS 对接与上线清单

> 2026-12-15 整理。登录链已验证：**UCS fat 可达、密码模式转发正常**（错误密码返回"无效的账号或密码"，说明 client 凭据已被 UCS 接受）。但要正式用，还有几项必须办。
> 角色与菜单设计对齐产品原型 `docs/gateway-review/prototype/roles.html`：**角色只管后台菜单/按钮/数据范围，不参与模型调用授权**（调用授权在 API Key）。

## 1. 必须在 UCS 办理的事项（阻塞登录/菜单）

| # | 事项 | 现状 | 谁办 |
| --- | --- | --- | --- |
| 1 | 在 UCS（fat/prod）**注册 ai-gateway 应用**，拿到独立 `client_id` / `client_secret` | 本地联调暂时借用 `sales-crm-client` 的凭据——这只为验证链路，**不能上生产** | 运维/用户中心管理员 |
| 2 | 拿到本应用的 **menus 接口地址**（CRM 用的是 `https://uc-fat.lunz.cn/api/...` 形式） | `menus_url` 当前为空，登录后没有菜单和按钮权限数据 | 同上 |
| 3 | 在 UCS 为本应用**配置菜单树与按钮权限码**（widget）——菜单 URL 后缀与角色矩阵见 §2、§3 | 权限码清单见 §4 | 同上 |
| 4 | 在 UCS **建角色并把网关角色标识映射到 UCS 角色**（§3 矩阵） | 角色在 UCS 侧维护，网关只按标识映射 | 同上 |
| 5 | 给使用人**分配角色** | 首次登录网关会自动建本地 staff 并绑定 UCS 工号，但菜单/按钮按 UCS 角色下发 | 同上 |
| 6 | 确认 `scopes`：本应用需要哪些 scope（参照 CRM 的 `sales-crm app-xxx uc-users-outside-api` 格式，换成网关应用自己的） | 暂用 CRM 的 | 同上 |

## 2. UCS 菜单树配置（URL 后缀）

管理台前端路由为根路径（`createWebHistory`），UCS 菜单的 **URL 后缀直接填下表路径**。分组节点（目录）URL 可留空或填 `#`，仅菜单节点需要 URL。

| 分组 | 菜单名 | URL 后缀 | 前端路由 | 所需查看权限码 |
| --- | --- | --- | --- | --- |
| — | 概览 | `/dashboard` | `dashboard` | 无（登录即可） |
| 接入管理 | 渠道 | `/channels` | `channels` | `channel:view` |
| 接入管理 | 模型 | `/models` | `models`（详情 `/models/:id` 随列表进入，无独立菜单） | `model:view` |
| 接入管理 | 路由策略 | `/routing` | `routing` | `routing:view` |
| 应用与权限 | 系统对接 | `/systems` | `systems` | `system:view` |
| 应用与权限 | API Key | `/keys` | `keys` | `apikey:view` |
| 监控与审计 | 调用日志 | `/logs` | `logs` | `log:view` |
| 系统管理 | 账号 | `/staff` | `staff` | `staff:view` |
| 系统管理 | 角色与菜单 | `/roles` | `roles` | `staff:view` |
| 系统管理 | 字典管理 | `/dicts` | `dicts` | `setting:view` |
| 系统管理 | 系统设置 | `/settings` | `settings` | `setting:view` |

> 说明：前端侧栏目前为静态分组（`src/layouts/index.vue`），UCS 菜单树的作用是**下发 widget 权限码集合**（前端 `collectWidgets` 提取）与角色可见性约定；菜单 URL 与前端路由保持一致，便于将来切换为 UCS 驱动渲染时无缝迁移。

## 3. 角色划分与菜单权限矩阵

对齐原型角色（平台管理员 / 应用负责人 / 审计员 / 财务）并补一期实用的**模型运营**角色。UCS 角色标识建议用英文 slug，网关按标识映射。

| 网关角色 | UCS 角色标识（建议） | 可见菜单（URL 后缀） | 按钮权限（widget） | 数据范围 |
| --- | --- | --- | --- | --- |
| **平台管理员** | `gw-platform-admin` | 全部 11 个菜单 | 全部 16 个权限码（见 §4） | 全平台 |
| **模型运营** | `gw-model-ops` | `/dashboard`、`/channels`、`/models`、`/routing`、`/logs` | `channel:view/edit`、`model:view/edit/publish`、`routing:view/edit`、`log:view` | 全平台接入面 |
| **应用负责人** | `gw-app-owner` | `/dashboard`、`/systems`、`/keys`、`/logs` | `system:view`（对接系统只读）、`apikey:view/edit`、`log:view` | 已授权的对接系统；仅本应用 Key |
| **审计员** | `gw-auditor` | `/dashboard`、`/channels`、`/models`、`/routing`、`/keys`、`/logs` | `channel:view`、`model:view`、`routing:view`、`apikey:view`、`log:view` | 全平台只读，无编辑按钮 |
| **财务**（二期） | `gw-finance` | 二期费用相关菜单（一期暂无，先不映射菜单） | 二期：价格策略编辑、对账确认、退款审批 | 全平台费用与账单 |
| （无角色） | — | 仅 `/dashboard` 概览 | 无 | — |

**关键边界**（原型口径）：

- **角色不管调用**：能否调模型由 API Key 的授权决定；角色只控制后台页面与操作。
- `routing:kill`（立即关停）单独收权：模型运营**不给**，应急关停保留给平台管理员。
- `staff:*`（账号/角色页）与 `setting:*`（字典/系统设置）一期只给平台管理员；应用负责人对接系统只读（`system:view` 无 edit）。
- 菜单与按钮的判定：无菜单权限的页面不显示入口，直达 URL 后端也会 403（双重拦截）。

## 4. 按钮权限码（widget）全量清单

后端 `require_widget` 逐接口校验，与前端 `v-permission` 同名。UCS 侧需把这些码注册为按钮权限点：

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

## 5. 前端联调操作步骤（本地）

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

## 6. 测试环境发布清单（W4-3 预备）

| # | 事项 |
| --- | --- |
| 1 | 建 `ai-gateway-api` 的 GitLab 仓，推代码，配 Jenkins（Dockerfile 已就绪：`uv run python scripts/build_dist.py` 后 `docker build`） |
| 2 | K8s secret：数据库 DSN、Redis DSN、UCS client_secret、`security.master_key`、`security.channel_secret_key`（生成方式见 README） |
| 3 | conf 换成 prod 的 UCS 端点（identity.lunz.cn 系） |
| 4 | worker 单独部署一个副本（procrastinate 周期任务多副本天然去重，可放心扩） |
| 5 | Nginx 反代：`/api` → api 服务，`/v1` → api 服务（业务调用面），静态文件指向前端镜像 |
