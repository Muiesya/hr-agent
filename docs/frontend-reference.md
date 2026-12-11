# 前端参考：工作台模式实证调研（供 T7 使用）

> 用途：T7「HR 工作台功能补全」的交互与样式设计依据。硬前提：**零构建链（纯 HTML/CSS/ES Module）、严格 CSP（`default-src 'self'`，禁内联脚本与外部 CDN）、禁用 `innerHTML` 渲染后端/用户输入文本**。
> 调研方式：在草稿基础上对公开仓库源码（`package.json`、令牌文件、组件目录与实现）逐项实证，日期 2026-12-10。

## 参考项目清单

| 项目 | 公开仓库 | 实测技术栈 | 可迁移模式 | 不采用部分 | 核实 |
| --- | --- | --- | --- | --- | --- |
| Twenty | https://github.com/twentyhq/twenty | React 19 + Vite 8 + Jotai + Linaria（构建期提取 CSS），独立 `packages/twenty-ui` | 右侧非跳页抽屉（`SidePanelForDesktop.tsx` 含 `min-width:0` 与 Esc 关闭）；`@layer` + 4px 间距令牌（`theme-light.css`） | `@wyw-in-js/vite` 构建链、整套组件库 | 已核实（纠偏草稿） |
| n8n | https://github.com/n8n-io/n8n | Vue 3 + Vite + `@n8n/design-system`（`reka-ui` + `sass`） | 两层 CSS 令牌与状态四元组（`_tokens.scss`）；日志详情面板（`LogDetailsPanel.vue`）；人工审批卡（`ApprovalCard.vue`） | Vue/Sass 编译链、组件库 | 已核实 |
| Supabase Studio | https://github.com/supabase/supabase | React + Vite (`@tanstack/react-start`) + Tailwind 4 + Radix + `nuqs` | URL query 状态同步（`nuqs`）；输入核对式危险二次确认（`TextConfirmModal.tsx`）；空状态与骨架屏 | Tailwind 4 / Vite 构建链、`@tanstack/react-virtual` | 已核实 |
| Directus | https://github.com/directus/directus | Vue 3 + Vite + Pinia（`app/`） | 字段级校验与菜单封装（`v-form/components/form-field.vue`）；`v-chip` / `v-drawer` / `v-tooltip` 组件拆分 | Vue 运行时、`vue-virtual-scroller` | 已核实 |
| Grafana | https://github.com/grafana/grafana | React 19 + TS + `@emotion/css` + `@react-aria/focus` + Storybook | `forced-colors` 保底焦点环（`mixins.ts` `getFocusStyles`）；语义色板（`createColors.ts`）；`Alert` 已弃用改 `Banner` | `@emotion/css` 运行时 CSS-in-JS、整套组件库 | 已核实（纠偏草稿） |
| OpenATS（招聘域） | https://github.com/chamals3n4/OpenATS | Next.js 16 + React 19 + Tailwind 4 + `@base-ui/react` + `shadcn` | 分数+覆盖率+硬性淘汰独立标牌（`score-badge.tsx`）；删除前量化影响面（`job-delete-impact.tsx`）；分区岗位表单与脏表单拦截（`job-form.tsx`） | Next.js/Tailwind 构建链、富文本与拖拽依赖 | 已核实（补全草稿） |
| Cal.com | https://github.com/calcom/cal.com | Next.js 16 + React 18 + tRPC + Tailwind 4 + `react-hook-form` + `zod` | 表单分区卡片、字段就地报错、列表+抽屉响应式切换（草稿） | SSR/RSC、Tailwind 构建链 | 仅核实栈，交互未核实 |
| Refine | https://github.com/refinedev/refine | `@refinedev/core` v5 + React 18/19 + `@tanstack/react-query` | 列表/详情/表单数据契约分离、筛选进 URL query（草稿） | Hook 运行时与元框架抽象 | 仅核实栈，交互未核实 |

## 按 T7 区域迁移的具体做法

1. **岗位新建/编辑弹窗（含 `reject` 反面词、`matchMode`、多维度权重）**
   - React/Vue 做法：OpenATS（`job-form/job-form.tsx`）按基础信息/描述/薪资/技能拆子组件并挂 `UnsavedChangesGuard` 拦截未保存离开；Directus（`form-field.vue`）按字段就地渲染 `validationError`。
   - 我们原生做法：沿用 `<dialog id="job-dialog">`，内分 4 个 `<fieldset>`（基本 / 薪资范围 / 硬性条件 / 软性与评分维度）；硬性条件由 `<template id="hard-rule-template">` 克隆节点，每行包含描述、正面词 `accept`、反面排除词 `reject` 与 `<select data-field="matchMode">`；维度区底部用 `<output id="weight-total" aria-live="polite">` 实时汇总权重百分比，合计 `!== 100%`（或容差外）时禁用提交并在对应字段下挂载错误 `<p role="alert">`，表单有脏改时关闭弹窗前二次确认。

2. **队列分流×状态双维筛选**
   - React/Vue 做法：OpenATS（`candidate-filters.tsx`）用状态分段选项 + 激活条件 `activeFilterChips` + 一键清空；Supabase Studio 借 `nuqs` 将筛选同步到 URL query。
   - 我们原生做法：分流维度改为可横向滚动的按钮芯片组（`<div role="group">` 内放 `<button type="button" aria-pressed>` + 计数 `<span class="badge">`），状态维度用 4 段原生分段按钮（全部/处理中/已决策/已撤回，`aria-pressed`）；每次切换调用 `history.replaceState` 写入 `?route=&status=`，初始化按 `URLSearchParams` 回填；结果为 0 时用 `document.createElement` 渲染空态卡片与「清空筛选」按钮。

3. **评估详情（`kind` 中文标签 + 描述 + 结论 + 理由 + 可点证据、维度卡）**
   - React/Vue 做法：OpenATS（`score-badge.tsx`）把总分（`tabular-nums`）、覆盖率 `scoredParts/weightedParts`、硬性淘汰 `knockedOut` 分开呈现，避免淘汰被均分掩盖；Twenty（`SidePanelForDesktop.tsx`）用右侧非跳页抽屉承接详情。
   - 我们原生做法：评估区采用 CSS Grid 两列布局。左列硬性/软性要求清单每行依次用 `textContent` 拼装：`kind` 中文 pill + `description` + 结论 pill（满足/不满足/未知/冲突，颜色+文字+前缀图标）+ 理由 + 「查看证据」`<button>`；右列维度卡头部同时显示得分条、`tabular-nums` 数字分与覆盖率（如 `3/4 维度有据`），淘汰态单独置顶警示 pill，优势/不足分列，逐字证据用 `<blockquote>` 渲染；点击「查看证据」打开右侧 `<aside>` 抽屉定位并高亮对应原文（`Esc` 关闭），不跳页。

4. **密集操作入口收纳（发起评估 / 覆盖分流 / 人工验证 / 代录撤回 / 合并复核）**
   - React/Vue 做法：OpenATS（`job-delete-impact.tsx`）与 Supabase（`TextConfirmModal.tsx`）在危险操作前明确展示影响范围并要求强确认。
   - 我们原生做法：头部仅保留 1 个主按钮（推进/保存决定），其余低频操作收进原生 `<details class="action-menu"><summary>更多操作</summary>...</details>`，每项附一行 12–13px 用途说明；危险操作（代录撤回、关闭岗位）沉底并用 `--border-color--danger` 分隔，点击后打开 `<dialog id="reason-dialog">`，先展示本次影响摘要（如当前状态/在途外联数）并要求填写必填理由后方可提交。

5. **邮件草稿状态与任务控制**
   - React/Vue 做法：n8n（`N8nApprovalCard/ApprovalCard.vue`）用可折叠参数摘要 + 明确允许/拒绝行（拒绝标 `destructive`）做人工审批。
   - 我们原生做法：草稿卡片头部渲染中文状态 pill + 版本号（`vN`）+ 等宽 `taskId`，正文用 `<details>` 展示收件人与主题/内容预览；底部提供「批准此版本」与警示态「驳回此版本（打开理由必填弹窗）」；任务控制三按钮（暂停/恢复/取消）按后端状态机映射设置 `disabled` 与 `aria-disabled`，并排显示最近一次状态迁移时间（`Intl.DateTimeFormat` 格式化）。

6. **审计日志面板**
   - React/Vue 做法：n8n（`LogsOverviewPanel.vue` + `LogDetailsPanel.vue`）与 Supabase（`apps/studio/components/ui/Logs/`）将列表概览与详情解耦，时间戳与载荷采用等宽字体。
   - 我们原生做法：沿用 `<details id="audit-panel">` 按需加载，内部用语义化 `<table>` 固定 4 列：时间（`font-variant-numeric: tabular-nums` 等宽）/ 操作者 / 动作 / 理由，默认每页 20 条配「加载更多」分页按钮；所有单元格一律 `textContent` 写入，不引入虚拟滚动。

7. **移动端 390×844 无横向溢出**
   - React/Vue 做法：Twenty（`SidePanelForDesktop.tsx`）在 flex 面板显式声明 `min-width: 0; overflow: hidden`。
   - 我们原生做法：`@media (max-width: 768px)` 下侧栏与详情区改为单列堆叠，候选人列表与审计表改卡片流；筛选芯片条仅在自身容器 `overflow-x: auto`，严禁撑破 `body`；所有 flex/grid 子项加 `min-width: 0`，长文本加 `overflow-wrap: anywhere`；在浏览器测试断言 `document.documentElement.scrollWidth <= document.documentElement.clientWidth`。

8. **可访问性与视觉底线**
   - React/Vue 做法：n8n（`_tokens.scss`）为每种语义状态定义背景/边框/文字/图标四元组令牌；Grafana（`mixins.ts` `getFocusStyles`）用 `outline: 2px dotted transparent` 兼顾 Windows `forced-colors` 高对比度模式与双层焦点环；Grafana `InlineToast.tsx` 用 `role="alert"`。
   - 我们原生做法：在 `styles.css` `:root` 落地两层令牌（基础色板 + `success/warning/danger/info` 四元组 + 4/8/12/16/24px 间距 + 14–15px 正文 / 13px 辅助字号），对比度 ≥ 4.5:1；状态坚持「颜色 + 中文文字 + 图形前缀」三重编码；全局 `:focus-visible` 采用 `outline: 2px dotted transparent; box-shadow: 0 0 0 2px var(--bg-surface), 0 0 0 4px var(--accent)`；按语义区分播报：非阻塞状态 toast 用 `role="status" aria-live="polite"`，校验与提交报错用 `role="alert"`。

## 明确不采用的做法

- 任何需 npm/打包器的前端栈：React/Vue/Next.js、Tailwind CSS、`@linaria`/`@wyw-in-js/vite`、`@emotion/css`、Sass 预处理。
- 任何外部 CDN 字体、图标或脚本（违反 CSP `default-src 'self'`）；图标仅用同源内联静态 `<svg>` 或同源 SVG sprite。
- 使用 `innerHTML` / `insertAdjacentHTML` / `outerHTML` 渲染任何后端字段、简历证据或用户输入；DOM 一律 `document.createElement` + `textContent`（或 `<template>` 克隆后写 `textContent`）。
- 内联 `<script>`、内联事件属性（`onclick=` 等）、`eval` / `new Function`。
- 虚拟滚动库（`@tanstack/react-virtual`、`vue-virtual-scroller`）与第三方表单/日期库（`zod`、`date-fns`）：统一用分页按钮 + `Intl.DateTimeFormat` + 原生约束校验。

## 给 T7 的 5 条最高优先级建议

1. **先立令牌再改组件**：先在 `hr_agent/web/styles.css` 定义两层 CSS 变量（4px 间距阶梯 + 状态四元组 + 字号/圆角）和 `forced-colors` 兼容焦点环，避免后续补功能样式失控。
2. **双维筛选进 URL + 右侧非跳页证据抽屉**：把 `?route=&status=` 写入 URL，点击证据在右侧 `<aside>` 展开高亮，保证 HR 刷新或核查证据不丢上下文。
3. **把覆盖率与硬性淘汰显式独立渲染**：照 OpenATS `score-badge.tsx` 思路，把得分、维度覆盖率、硬性淘汰标识并列展示，配合 `<blockquote>` 逐字证据守住评估可信度。
4. **收拢高频之外的操作并量化危险确认**：1 个主按钮 + `<details>` 收纳次级动作 + 危险操作沉底并在 `<dialog>` 显示影响摘要与必填理由。
5. **先过 390×844 与零 `pageerror` 门禁再打磨细节**：验收命令 `HR_AGENT_TEST_DSN=... HR_AGENT_RUN_BROWSER=1 python -m pytest -q tests/test_browser_workbench.py`。

## 核实状态

- **已读码核实（6 个仓库）**：
  - **Twenty**：`packages/twenty-front/package.json`、`packages/twenty-ui/src/theme/theme-light.css`、`packages/twenty-front/src/modules/side-panel/components/SidePanelForDesktop.tsx`、`command-menu/`。**纠偏草稿 2 处**：React 版本实为 `^19.2.0`（非 18）；Linaria 为构建期提取 CSS（非运行时注入样式）。
  - **n8n**：`packages/frontend/@n8n/design-system/package.json`、`src/css/_tokens.scss`、`src/components/N8nApprovalCard/ApprovalCard.vue`、`packages/frontend/editor-ui/src/features/execution/logs/components/LogDetailsPanel.vue`。
  - **Supabase Studio**：`apps/studio/package.json`、`apps/studio/components/ui/TextConfirmModalWrapper.tsx`、`packages/ui-patterns/src/Dialogs/TextConfirmModal.tsx`、`apps/studio/components/ui/Logs/`、`EmptyListState.tsx`、`Shimmers.tsx`。
  - **Directus**：`app/package.json`、`app/src/components/v-form/components/form-field.vue`、`form-field-label.vue`、`v-chip.vue`、`v-drawer.vue`、`v-tooltip.vue`。
  - **Grafana**：`packages/grafana-ui/package.json`、`src/themes/mixins.ts`、`src/components/InlineToast/InlineToast.tsx`、`src/components/Alert/Alert.tsx`、`packages/grafana-data/src/themes/createColors.ts`。**纠偏草稿 1 处**：`InlineToast.tsx` 实为 `role="alert"` 而非 `aria-live="polite"`，且 `Alert` 已弃用改为 `Banner`。
  - **OpenATS**：`README.md`、`frontend/package.json`、`frontend/components/score-badge.tsx`、`frontend/app/(dashboard)/jobs/_components/job-form/job-form.tsx`、`job-delete-impact.tsx`、`candidates/_components/candidate-filters.tsx`。
- **未核实（保留草稿）**：
  - **Cal.com**（仅核实 `apps/web/package.json` 技术栈，表单分区与响应式抽屉源码实现**未核实**）。
  - **Refine**（仅核实 `packages/core/package.json` 版本与依赖，三类契约与 URL query 源码实现**未核实**）。
  - **Twenty**「列表行 hover 露出操作」具体 CSS 显隐逻辑**未核实**（仅确认 `RecordTableActionRow.tsx` 存在）；**Directus** 列表多条件 chips 视图组合逻辑**未核实**。

## 本地 CRM 参考（`AiNativeCrm-main`）

> 只读调研本地 Next.js 16 + React 19 + Tailwind 4 + Radix UI/shadcn 仓库 `E:\实习简历\AiNativeCrm-main`（`pi-native-crm`），核实了 `app/globals.css`、`docs/design-system/04-density-aerada.md`、`docs/design-system/10-neutral-refresh.md`、`app/app/_components/AppShell.tsx`、`components/shell/Sidebar.tsx`、`components/empty/EmptyState.tsx`、`components/ui/badge.tsx`、`components/ui/table.tsx`、`components/ui/sheet.tsx` 与 `app/app/audit/_client.tsx`。遵循零构建链与严格 CSP 红线，只迁移设计思路，不引入任何框架、样式库或依赖。

### 已落地到原生前端的做法

1. **中性冷灰层级与浅色侧栏（`app/globals.css`、`10-neutral-refresh.md`）**：采用低饱和冷灰底色（`#f7f8fa` 画布、`#f9fafb` 侧栏、`#ffffff` 卡片、`#f1f2f4` 辅助底、`#e5e7eb` 细边框、`#1d1d1f` 主文字），降低 HR 长时间筛选的视觉疲劳；抽屉与弹窗遮罩采用轻盈半透明（`rgba(29, 29, 31, 0.28)`），避免大面积死黑压迫感。
2. **Aerada 呼吸感密度分级（`04-density-aerada.md`）**：按交互意图区分行高令牌——候选人队列可点击行采用舒展命中区（`--density-row: 52px`），侧栏岗位导航保持紧凑（`--density-nav-row: 38px`），审计表维持中等数据密度（`--density-table-row: 44px`），表单控件保持 `36px` 固定高度。
3. **结构化空状态卡片（`components/empty/EmptyState.tsx`）**：空态统一为「圆形浅底图标徽章 + 粗体标题 + 辅助说明文案 + 恢复动作按钮（如清除筛选）」，替代单行干瘪文字。
4. **审计表骨架行与动效/层级令牌（`app/app/audit/_client.tsx`、`app/globals.css`）**：审计面板首次加载时在 `<tbody>` 渲染 4 行 4 列 `.skeleton-line` 骨架行，配合 `aria-busy="true"` 与 `prefers-reduced-motion` 静态保底；统一 `--z-*` 层级令牌、`--ease-out` 缓动曲线与细窄滚动条样式。
5. **移动端溢出诚实校验（`app/globals.css` 注释实证）**：不依赖 `html/body` 的 `overflow-x: hidden/clip` 掩盖超宽元素，同时在浏览器门禁断言 `documentElement.scrollWidth <= clientWidth` 与 `body.scrollWidth <= clientWidth`。

### 后续可选（暂不改后端/范围外）

- 深浅双主题切换（`[data-theme="dark"]` 与子目录亮色镜像）——当前工作台固定亮色（`color-scheme: light`），后续如需夜间模式可按相同语义令牌扩展。
- 侧栏折叠与快捷命令面板（`Sidebar.tsx` / `CommandPalette.tsx`）——当前岗位数较少，待多岗位高频切换时再考虑原生 `<dialog>` 检索。
- 审计面板多条件筛选与 CSV 导出（`app/app/audit/_client.tsx`）——需后端接口支持筛选参数与导出端点，不在本次纯前端范围。

### 明确放弃的做法及原因

- **Next.js / React / Tailwind 4 / Radix / shadcn / Phosphor / Lucide / TanStack Query & Virtual / Sonner / Zod**：违反零构建链与零依赖红线。
- **无边框半透明状态徽章（`Badge` `border-transparent` + `rgba(..., 0.12)`）**：在 HR 治理场景与 Windows `forced-colors` 高对比度模式下辨识度弱于我们的实色 1px 边框 + 深色文字（≥ 4.5:1）+ 内联 SVG 前缀三重编码。
- **运行时注入租户 `<style id="marca-instalacao">` 与全屏 `100dvh` 内联 `style` 锁定**：与严格 CSP（`default-src 'self'`、禁内联样式）冲突，且评估工作台更适合自然文档流滚动。

