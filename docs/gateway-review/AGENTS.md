# Gateway Review 文档/原型协作指南

本目录是企业 AI 网关的评审材料：PRD 页面、可交互 HTML 原型与验收规格。全部静态文件，无构建步骤。

## 目录结构

- `prototype/` — 后台原型页（每个文件一个菜单页），数据全部为写死的示例。
- `spec/` — 需求规格页（`req0`–`req8`、`accept.html` 验收用例、`skills-research.html` 调研）。
- `docs/` — 设计说明页（design / flows / requirements）。
- `assets/` — 共享样式与脚本（`ui.css`、`ui-v2-*.css`、`js/*.js`）。

## 页面骨架（prototype/）

每个原型页是单文件 HTML，正文在 `<div class="console">` 内；`console.js` 在加载时把页面重建成 `.ry-app` 外壳（侧边栏 + 顶栏），`.console` 之外的 main 子元素会被打包进页面底部可折叠的「评审说明」区。因此：

- 业务界面只写在 `.console` 内；PRD 正文（h2 段落、规则表、aside）写在 `.console` 外、`</main>` 前。
- 页面顶部 `.ry-head` 含面包屑与标题；标题旁的操作区 `.ry-head__actions` 放「页面说明」按钮（`id="ry-page-notes-trigger"`）。
- 示例角色通过 `sessionStorage` 模拟；按角色显隐用 `data-demo-roles="平台管理员,财务"`，角色与菜单清单在 `console.js` 的 `roles`/`entries`/`pageToSpec` 中维护，新增页面必须同步这三处。

## 说明文字四层规范（参照瑞赢 HTML 原型全局交互规范）

同一事实只维护一份；不在界面上散落常驻说明文字。

1. **实际交互**：字段、必填、状态、结果数、错误提示直接显示，不藏进说明。
2. **页面说明**：页级契约/用途/字段要求/角色差异/原型边界，写在页面尾部 `<script>window.PCN_PAGE={id,scope,ref,coverage,sections:[{title,body}]}</script>`，由 `page-notes.js` 渲染为右侧抽屉。入口按钮固定叫「页面说明」。
3. **操作说明**：承载新增/编辑等业务的 `<dialog>` 在 `.dlg-head` 标题旁放黄色 `button.help`（文本固定为「操作说明」），内容写适用场景、字段要求与提交结果。
4. **局部规则标签**：字段/列/卡片旁的局部规则用 `button.pcn-tag`（黄色、「编号+短标题」），编号按页内出现顺序、同一容器内不重复；内容写在 `window.PCN_TAGS` 里，点击在就近浮窗展示。简单字段提示可用 `button.help` 加 `data-help`/`data-help-text`（`?` 样式）。

判定规则：只描述操作过程或重复字段本身的常驻提示直接删除；规则/边界类内容按归属收入以上四层。

## 样式与组件约定

- 卡片 `.ry-card` + `.ry-card__head`/`.ry-card__body`；表格 `.ry-table` 包 `.ry-table__wrap`；表单栅格 `.ry-grid2` + `.ry-field`。
- 弹窗用原生 `<dialog>` + `.dlg-head`/`.dlg-grid`/`.dlg-actions`；行详情统一走 `button.row-info`（`ui.js` 从表头 + `tr[data-note]` 生成）。
- 演示性提交按钮用 `data-demo-save="提示文案"`；页面级脚本放 `assets/js/<page>.js` 并在 HTML 尾部按 `ui.js → console.js → <page>.js → page-notes.js` 顺序引用。

## 验证

无构建/测试脚本。改动后用 Chrome 无头验证：

```bash
# 控制台错误扫描（应为空）
chrome --headless --disable-gpu --enable-logging=stderr --v=0 \
  --dump-dom "file:///<abs-path>/prototype/<page>.html" 2>&1 >/dev/null | grep -i console
# 截图
chrome --headless --disable-gpu --screenshot=<out.png> --window-size=1440,1600 "file:///..."
```

浏览器预览工具不支持 `file://` 时需起静态服务器（如 `npx serve` 或 `node` 起 http-server）再测。新增/改动的页面须覆盖全部原型页的错误扫描，并对改动的交互（弹窗、筛选、角色切换）做实际走查。

## Git 提交规范

- 提交说明（commit message）必须使用中文。
- 第一行为汇总：`<类型>: <中文汇总>`，类型前缀必选，常用类型：
  - `feat`：新增功能或页面
  - `fix`：修复错误、报错或错乱
  - `docs`：仅文档与规格（spec / docs）调整
  - `style`：仅样式、排版调整，不改变交互
  - `refactor`：重构结构，不改变行为
  - `chore`：脚本、配置、杂项
- 第一行之后空一行，逐条列出各项明细，每条以 `- ` 开头，写清改动的页面或文件、改了什么、为什么。
- 明细按页面或模块分组；同一页面的多处改动合并为一条。
- 尾部保留 `Generated with [Devin]` 与 `Co-Authored-By` 两行。

示例：

```
feat: 新增路由策略与价格策略独立页面

- 路由策略：新增 routing-rule / routing-kill 独立页面，规则与关停改为全页展示字段说明
- 价格策略：价格策略改为按元 / 百万 Token 的峰谷时段策略，新增 price-policy 详情页
- 费用明细：监控与审计下新增费用明细，按 API、调用系统、模块、使用人四个维度汇总
- 规格：spec/req6、req3 同步路由与计价口径
```

## 业务口径速记

- 账号、密码、角色、菜单授权来自公司用户中心，登录认证走公司认证中心（OIDC/JWT，参考 CRM 的 auth 模块）；网关不保存口令，只做按钮校验与数据范围。原型角色是演示用，不代表正式授权。
- 价格挂在模型上：模型选择一套计价策略；策略按元 / 百万 Token 计价，输入输出分价，按北京时间分峰/谷/平时段（同口径参照 LiteLLM、new-api 的按百万 Token 与时段分档做法）；失败不计费，流中断按已产出计费；策略在「价格策略」页新增与编辑（财务、平台管理员）。人员、应用、Key 不单独定价。
- 业务系统调用只支持 Python 包与 Java jar，来源字段（系统、模块、使用人、trace_id、附件元数据、扩展字段）按 spec/req9 上传；绑定系统的 Key 缺少系统、模块或使用人时拒绝调用，个人 Key 与未绑定系统的 Key 不强制。
- 系统由「系统对接」页登记；模块与使用人来自调用日志，不预先定义。路由规则的系统从登记中选，模块与使用人从日志中选。
- 费用明细（监控与审计）按 API、调用系统、系统模块、使用人四个维度汇总，四个维度合计必须相等。
- 路由策略（接入管理）按模型、应用、模块、人员四层设置频率、调用量、费用规则；一次请求取各层最严值，下层不能放宽上层；仅模型层可熔断且不切换候选；立即关停秒级生效。
- 内部主体调用对外服务「免费不扣费但记成本」；外部按价目计费；模型费用与对外服务费用分开统计（对外服务按次计价暂不在本页体系内）。
- 调用日志含来源字段（使用系统/模块/使用人/trace_id）与附件清单（名称、类型、大小、引用，正文不入日志）。
- Key 分应用 Key 与个人 Key：个人 Key 绑定员工、不校验来源字段、归属记绑定人。
- 只下载不可计量的技能不做收费与下载管控。
