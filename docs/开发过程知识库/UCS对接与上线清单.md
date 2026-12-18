# UCS 对接与上线清单

> 2026-12-16 全面重写：FAT 环境已端到端打通（登录、菜单代拉、widget 权限、OSS STS 上传），
> 本文是实操验证过的对接手册。涉及两个不同的管理平面，别混淆：
>
> - **认证中心**（identity，`identity-fat.lunz.cn` / 正式 `identity.lunz.cn`）：OAuth 客户端、授权类型、scope 授权
> - **用户中心**（uc-users，`uc-users-api.fat.lunz.cn`）：应用注册、菜单树、控件（widget）、角色、人员分配

## 1. 对接顺序总览

```
① 认证中心注册客户端 → ② 用户中心注册应用拿 UUID → ③ 用户中心建菜单树+控件
→ ④ 用户中心建角色授菜单/控件 → ⑤ 网关 conf/config.yml 接线 → ⑥ 验证登录
→ ⑦（OSS 需要时）SRE 平台申请 app_code + 认证中心加 scope
```

## 2. 认证中心配置（identity）

| # | 事项 | 说明 |
| --- | --- | --- |
| 1 | 注册客户端 `ai-gw-client` + secret | 一个客户端同时服务登录与 OSS，不用分开建 |
| 2 | 开通授权类型 `password` | **不开通则所有登录报 `unauthorized_client`**，在密码校验之前就被拦 |
| 3 | 开通授权类型 `refresh_token` | 令牌续期 |
| 4 | 开通授权类型 `client_credentials` | OSS STS 链路用（网关服务端自己换 token） |
| 5 | allowed scopes 加 `ai-gw` | 网关自身 API 资源 scope |
| 6 | allowed scopes 加 `uc-users-outside-api` | 用户中心 API（菜单代拉的用户令牌受众） |
| 7 | allowed scopes 加 `sre-service-api` | OSS STS 链路用，配在**同一客户端**上 |

### scopes 里的 `app-{uuid}` 到底要不要

CRM 的 scopes 含 `app-4754bb86-...`（其应用 UUID），曾经以为菜单代拉必须。
**FAT 实测结论：不需要**——网关 scopes 只用 `ai-gw uc-users-outside-api`，
菜单 API 200 正常返回。`app-{uuid}` 如果以后要调用户中心的应用级接口再加，
加了就必须在认证中心授权，否则 `invalid_scope` 直接卡死登录（踩过坑）。

## 3. 用户中心配置（uc-users）

| # | 事项 | 说明 |
| --- | --- | --- |
| 1 | 注册应用，记录**应用 UUID** | 网关 fat 注册为 `c9319326-5474-4913-b813-2b41e33e8cb4`；菜单 URL 末尾是它 |
| 2 | 建菜单树 | 目录分组 + 菜单节点，结构见 §4；菜单 URL 填前端路由路径（如 `/channels`） |
| 3 | 菜单节点下建控件 | 「功能权限 → 控件列表 → 新建根控件」，**目标控件ID 必须与代码一致**（区分大小写，含冒号），清单见 §5 |
| 4 | 建角色 | 角色设计见 §6 |
| 5 | 给角色授权 | **菜单勾选与控件勾选是两个独立动作**——菜单决定左侧导航可见，控件决定按钮显隐+接口放行。只授菜单不授控件 = 页面能进但全 403（踩过坑） |
| 6 | 给人员分配角色 | 首次登录网关自动建档本地 staff，权限按 UCS 角色下发 |

## 4. 菜单树结构（URL / 图标）

| 分组 | 菜单 | URL | FontAwesome 4 图标 |
| --- | --- | --- | --- |
| — | 概览 | `/dashboard` | `fa fa-dashboard` |
| 接入管理 | （目录） | — | `fa fa-plug` |
| | 渠道 | `/channels` | `fa fa-exchange` |
| | 模型 | `/models` | `fa fa-cubes` |
| | 价格策略 | `/pricing` | `fa fa-cny` |
| | 路由策略 | `/routing` | `fa fa-random` |
| 应用与权限 | （目录） | — | `fa fa-users` |
| | 系统对接 | `/systems` | `fa fa-link` |
| | API Key | `/keys` | `fa fa-key` |
| 监控与审计 | （目录） | — | `fa fa-line-chart` |
| | 调用日志 | `/logs` | `fa fa-file-text-o` |
| | 预警日志 | `/alert-logs` | `fa fa-bell-o` |
| 系统管理 | （目录） | — | `fa fa-cogs` |
| | 用户管理 | `/staff` | `fa fa-user` |
| | 角色管理 | `/roles` | `fa fa-id-card` |
| | 字典管理 | `/dicts` | `fa fa-book` |
| | 系统设置 | `/settings` | `fa fa-cog` |
| | 系统监控 | `/monitor` | `fa fa-tachometer` |
| | 预警对象 | `/alert-senders` | `fa fa-bell` |
| | 预警规则 | `/alert-rules` | `fa fa-sliders` |

## 5. 控件清单（25 个，目标控件ID 原样录入）

| 菜单 | 控件名称 | 目标控件ID |
| --- | --- | --- |
| 概览 | 查看概览 | `dashboard:view` |
| 渠道 | 查看渠道 / 编辑渠道 | `channel:view` / `channel:edit` |
| 模型 | 查看模型 / 编辑模型 / 发布模型 | `model:view` / `model:edit` / `model:publish` |
| 价格策略 | 查看价格策略 / 编辑价格策略 | `price:view` / `price:edit` |
| 路由策略 | 查看路由策略 / 编辑路由规则 / 熔断与关停 | `routing:view` / `routing:edit` / `routing:kill` |
| 系统对接 | 查看系统 / 编辑系统 | `system:view` / `system:edit` |
| API Key | 查看Key / 编辑Key | `apikey:view` / `apikey:edit` |
| 调用日志 | 查看调用日志 | `log:view` |
| 预警日志 | 查看预警日志 | `alert-log:view` |
| 预警对象 | 查看预警对象 / 编辑预警对象 | `alert-sender:view` / `alert-sender:edit` |
| 预警规则 | 查看预警规则 / 编辑预警规则 | `alert-rule:view` / `alert-rule:edit` |
| 用户管理 | 查看账号 / 编辑账号 | `staff:view` / `staff:edit` |
| 角色管理 | （共用账号的） | `staff:view` / `staff:edit` |
| 字典管理 | 查看设置 / 编辑设置 | `setting:view` / `setting:edit` |
| 系统设置 | （共用字典的） | `setting:view` / `setting:edit` |
| 系统监控 | （共用字典的） | `setting:view` |

语义：`view` 控制菜单可见性与只读接口；`edit` 涵盖新建/修改/删除/停用全部写操作；
`model:publish` 管发布状态机；`routing:kill` 管一键熔断/关停这类高危操作。
预警体系三件套：`alert-sender:*` 管接收对象、`alert-rule:*` 管阈值规则、`alert-log:view` 只读发送记录。

## 6. 角色设计参考

| 角色 | 菜单 + 控件授权 |
| --- | --- |
| 网关管理员 | 全部菜单 + 全部 25 控件 |
| 接入运维 | 渠道/模型/价格策略/路由策略全控件 + 调用日志 `log:view` + `dashboard:view` |
| 应用方管理员 | 系统对接/API Key 全控件 + `log:view` + `dashboard:view` |
| 费用审计 | 渠道/模型/价格/路由的 view + `log:view` + `dashboard:view`（纯只读） |
| 系统管理员 | 用户管理/角色管理/字典/系统设置全控件 + `dashboard:view` |

## 7. 网关侧接线（conf/config.yml）

```yaml
ucs:
  token_url: "https://identity-fat.lunz.cn/connect/token"      # 正式换 identity.lunz.cn
  jwks_url: "http://identity-fat.lunz.cn/.well-known/openid-configuration/jwks"
  issuer: "https://identity-fat.lunz.cn"
  client_id: "ai-gw-client"
  client_secret: "<认证中心签发>"
  scopes: "ai-gw uc-users-outside-api"                          # 不要加未授权的 scope，会卡死登录
  menus_url: "http://uc-users-api.fat.lunz.cn/api/v1/user/users/menus/applications/c9319326-5474-4913-b813-2b41e33e8cb4"
  #                                                                                      ^^ 应用 UUID，正式环境换正式注册值
```

链路事实（FAT 验证）：

- 登录转发热路径：`POST /api/v1/user/login` → 转发 identity `/connect/token`（password grant）
- **姓名在 JWT 的 `name` claim 里**，不在令牌响应体——建档/显示都从这里取（对齐 CRM `/userinfo` 口径）
- 菜单在登录时由后端代拉（用户令牌直连 uc-users-api），widget 提取后写 Redis 缓存 `aigw:ucs:widgets:{工号}`，TTL 1 小时
- **UCS 权限变更必须重新登录才生效**（缓存在登录时刷新）
- widget 提取契约：菜单 JSON 的 `widgets` 数组项 `{id, authorised}`，只收 `authorised=true` 的 `id`；递归 `children`/`data` 包裹层（与 CRM `WidgetAuthorisation` 语义一致）

## 8. 用户中心角色/用户 API 契约（2026-12 全部实证）

系统内「角色管理」页通过网关代理 `/api/v1/admin/ucs/{path}` 转发到 uc-users-api（**转发用户令牌**，上游状态码/响应体原样透传，对齐 CRM `UcsProxyController`）。以下契约全部在 fat 实测（含建删探测角色验证），base 为 `http://uc-users-api.fat.lunz.cn/api`：

| 操作 | 方法与路径 | 请求体 | 响应 |
| --- | --- | --- | --- |
| 应用下全部角色 | GET `/v1/user/roles/applications/{appId}` | — | `[{id,name,sortOrder,applicationId,remark}]` 裸数组 |
| 新建角色 | POST `/v1/user/roles` | `{name, applicationId, remark}` | 角色对象（sortOrder 服务端分配，传了也被覆盖） |
| 编辑角色 | PUT `/v1/user/roles` | `{id, name, applicationId, remark}` | **204 无响应体** |
| 删除角色 | DELETE `/v1/user/roles/ids` | **`["uuid",...]` 裸数组**（不是 `{list}`！传错返 400 参数无效） | 204 |
| 角色已选用户 | POST `/v1/user/roles/users/extension/paging` | `{filter:{op:'and',rules:[{field:'roleId',op:'eq',data:角色id}]}, pageIndex, pageSize}` | 用户数组 |
| 已选用户总数 | POST `…/paging/count` | 同上 | **裸数字**（不是对象） |
| 全用户检索 | POST `/v1/user/users/extension/paging`（+/count） | 同结构，rules 自由组合 | 用户数组/裸数字 |
| 加成员 | POST `/v1/user/roles/{roleId}/users/ids` | `{list:[用户id]}` | 200 |
| 移成员 | DELETE `/v1/user/roles/{roleId}/users/ids` | `{list:[用户id]}` | 200 |

用户对象关键字段：`{id, name（姓名）, loginName（工号）, departmentName, enterpriseMail, enabled(0/1), latestLoginAt, roles[…全部角色跨应用], organizations[]}`。

**filter 方言**（jqGrid 风格）：

- 支持 `eq/ne/cn/nc/bw/ew`；`cn`=包含。`like`/`in` 不支持（400/500）
- 顶层 `filter.op` 支持 `and`/`or`——工号+姓名双路搜索用 `or` 组合两条 `cn` 规则（已实证）
- **不能**用 `roleId` 过滤全用户接口（500 SQL 错误——只有角色用户接口认识这个字段）
- 全用户库是公司全员（fat 57 万+），必须关键词检索，不要裸分页

**代理路由设计要点**（`app/api/routes/ucs_proxy.py`）：

- 白名单前缀：`v1/user/roles`、`v1/user/users`、`v1/organization/`；拒绝 `..`/反斜杠
- 只读（GET 与 `*/paging`/`*/paging/count` 分页 POST）要 `staff:view`，写操作要 `staff:edit`
- API base 从 `menus_url` 截 `/api` 前缀派生，应用 ID 取 URL 末段（`/api/v1/admin/ucs-meta` 透给前端）
- 实测 client_credentials 令牌也能调这些接口（fat），但线上按 CRM 口径转发用户令牌

## 9. OSS 对象存储对接（SRE 平台 + 认证中心联动）

链路：identity 换 token（client_credentials + `sre-service-api` scope）→ `sre-open-api` 的 `buckets/sts` 换 STS 临时凭证 → oss2 上传。

| # | 事项 | 说明 |
| --- | --- | --- |
| 1 | 向 SRE 平台为网关申请独立 `app_code` | fat 为 `a30361b8-bd6e-4257-8ba3-06583774612a`；**勿复用其他应用的** |
| 2 | SRE 侧绑定桶与前缀授权 | fat 为桶 `vpshz-new` + 前缀 **`AIGW/`（大写）**——OSS key 大小写敏感，前缀不匹配一律 403（踩过坑） |
| 3 | 认证中心给 `ai-gw-client` 加 `sre-service-api` scope | 见 §2；SRE 原话"用你们自己项目的 client 信息就可以" |
| 4 | config.yml 的 `oss.key_prefix` 必须在授权前缀内 | 现用 `AIGW/fat/`——fat/pro 同桶时用中段做环境隔离 |

## 10. 排障手册（全部实测踩坑）

| 现象 | 根因 | 处置 |
| --- | --- | --- |
| 登录报 `unauthorized_client` | 认证中心未开通 password 授权类型 | §2-2 |
| 登录报 `invalid_scope` | scopes 里有未授权给客户端的 scope | 逐个 scope 用错误密码法定位（见下），补授权或剔除 |
| 登录报"账号或密码错误"（`invalid_grant`） | **这是链路正常的证明**——密码校验真在执行了 | 用真密码登录 |
| 登录成功但接口全 403 | 角色只授了菜单没授控件 / 授权后未重新登录 | §3-5；退出重登 |
| 服务端日志 `UCS 菜单代拉成功 widgets=0` | 同上——菜单拉到了但无一控件 authorised | 查角色控件勾选 |
| OSS 403 `AccessDenied bucket acl` | 桶授权未绑定 app_code / key 前缀大小写不匹配 | §8-2；拿 `AIGW/` 大写前缀实测 |
| OSS identity token 失败 | `sre-service-api` scope 未授权 | §2-7 |

**错误密码判别法**（不需要真密码即可定位配置问题）：用错误密码打 `/connect/token`——
`invalid_grant` = 该 scope 有效且密码校验在执行；`invalid_scope` = 该 scope 未授权；
`unauthorized_client` = 授权类型没开通。逐个 scope 单独试可精确定位。

## 11. 上线（fat → pro）差异清单

| 项 | fat | pro 要换 |
| --- | --- | --- |
| identity 地址 | `identity-fat.lunz.cn` | `identity.lunz.cn` |
| uc-users-api 地址 | `uc-users-api.fat.lunz.cn` | `uc-users-api.lunz.cn` |
| 应用注册 UUID | `c9319326-...` | 正式环境重新注册的新 UUID（ menus_url 与 scope 同步换） |
| 客户端 secret | fat 值 | 正式环境独立签发 |
| OSS bucket/prefix | `vpshz-new` + `AIGW/fat/` | 按 SRE 正式授权（建议 `AIGW/pro/` 隔离） |
| OSS app_code | fat 申请值 | 正式环境独立申请 |
