# HR Agent P4 工作台 UX 修复实施计划（22 项）

> 基线核对：基于 `main` 分支 `d4d1234`（`HEAD == origin/main`，工作树干净）逐文件核对源码，与只读走查报告 `ux-walkthrough.md`（A5 + B10 + C7 = 22 项）完全一致，无代码漂移。  
> 决策范围：所有者已拍板 **22 项全部修复**。本计划仅覆盖实施设计、契约增量、测试断言与验收标准，不包含业务代码改动。

---

## 一、硬性红线（所有批次不可违背）

1. **零构建链**：保持纯原生 HTML / CSS / ES Module（`hr_agent/web/`），不引入 npm、Vite、Tailwind、Sass 或任何前端编译/打包工具。
2. **严格 CSP**：完整遵守 `hr_agent/web_views.py:11` 响应头（`default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'`），严禁内联 `<script>`、内联事件属性（`onclick=` 等）、内联 `<style>` 属性或外部 CDN 资源。
3. **禁用 `innerHTML`**：严禁使用 `innerHTML` / `insertAdjacentHTML` / `outerHTML` 渲染任何后端字段、简历文本或用户输入；所有 DOM 一律经 `document.createElement` / `node()` / `<template>` 克隆 + `textContent` 构建。
4. **不新增任何依赖**：`pyproject.toml` 零变更，不引入额外 Python 或 JS 库。
5. **不破坏既有后端契约与数据库结构**：
   - 22 项中**仅 B4** 允许极小增量的后端只读字段扩展（**Batch 0 独立提交**，向 `GET /jobs/{jobId}/applications/{applicationId}` 增量追加可选字段 `resumeEmail: str | None`，**既有 `contactEmail` 契约 100% 不动**）；
   - 其余 **21 项全部纯前端实现**，不动任何 Python 后端代码；
   - 全流程 **0 新增数据库迁移**、**0 角色权限变更**、**0 放宽 PostgreSQL 强制 RLS 与岗位实时授权**。
6. **不放松任何安全/可访问性/布局断言**：保留并继续执行 `monitor_browser`（0 `pageerror` / 0 CSP 报错）、`assert_triple_encoded_pills`、`assert_explicit_label_associations`、`assert_design_tokens_and_a11y_landmarks`、`assert_no_horizontal_overflow`、XSS 字面量渲染、Cookie+CSRF 与跨租户/跨岗位 `404` 隔离断言；因默认值/文案/菜单收口而需同步调整的既有测试选择器，须保持等价或更强断言，**严禁删弱**。
7. **全量门禁只增不减**：每批合入前本地通过 `≥ 178 passed / 0 failed / 0 skipped`（在既有 178 条基线上持续净增新回归测试）。

---

## 二、关键设计取舍（区分「直接照做」与「需拍板取舍」）

下表将 22 项中存在架构/测试/契约耦合的 **7 处关键取舍**先行定案，其余无歧义项（A3、A5 样式、B5 复制与关菜单、B6、B8 徽章、B9、C2、C3、C4、C5、C6、C7）按报告建议直接实施。

| 编号 | 取舍议题 | 最终决定 | 依据与规避的风险 |
| --- | --- | --- | --- |
| **A1** | 硬性条件默认改为 `token` 还是 `context`？后端默认是否同步改？旧岗位编辑如何兼容？ | **仅改前端新建行默认值为 `token`**；后端 `HardRule`/`Requirement` 默认保持 `exact` 不动；前端加载既有岗位/模板行时保持 `existing ? (existing.matchMode \|\| "exact") : "token"`。 | ① 后端 `jobs_api.py:74-76` 依赖默认 `exact` 保持幂等指纹兼容（`test_jobs_and_web.py:51-54`）；② `token` 对 `skills` 与 `response` 均直接按词边界匹配，避免 `context` 模式在 `response` 简答（如「PostgreSQL，3年」）因缺少正向动词误判 `unknown`；③ 已有行（`existing != null`）保持原 `matchMode \|\| "exact"`，防止编辑老岗位或无 `accept` 模板时触发 `workbench.js:1252` 误把非确定性规则改写为确定性规则。 |
| **A2** | 全局横幅用顶部 sticky 还是右下角浮动 Toast？决策就地报错是否加 `role="alert"`？ | **采用 `#main > #status, #main > #workflow-error` 顶部 `sticky` 吸附 + 实底防透传**；决策就地报错 `#decision-reason-error` 使用 `.field-error` + `aria-describedby` + `aria-invalid="true"`，**不重复挂 `role="alert"`**（同时仍写 `#workflow-error`）。 | ① 现有 `.notice` 背景令牌为 `rgba(..., 0.12)` 透明色，sticky 时必须叠加 `background-color: var(--bg-surface); background-image: linear-gradient(var(--notice-bg), var(--notice-bg));` 否则下方正文透字；② `z-index` 取 `25`（低于顶栏 `--z-sticky: 30` 与抽屉遮罩 `--z-modal: 40`，高于正文与下拉 `--z-dropdown: 20`）；③ 避免页面同时存在两个 `role="alert"` 导致 Playwright `get_by_role("alert")` strict mode 冲突（如 `test_browser_workbench.py:744`）。 |
| **B1** | 空组织主区 CTA 按钮文案叫「新建岗位」还是「创建首个岗位」？ | **命名为「创建首个岗位」**（`id="intro-new-job"`）。 | `tests/test_browser_workbench.py:65` 使用无 `exact=True` 的 `get_by_role("button", name="新建").click()`（子串匹配）；若主区按钮叫「新建岗位」，空组织态会同时匹配 `#new-job` 与 `#intro-new-job` 触发 strict mode 报错。改名「创建首个岗位」既更贴合引导语境，又零冲突。 |
| **B2** | 权重百分比换算精度、0 权重与重名校验、薪资标签写法 | UI 输入改为 **`0–100`（`维度权重（%）`）**，提交时转 `Number((pct / 100).toFixed(6))`（后端 `0..1` 契约零改动）；首行默认 `项目能力 / 100`，**新增行**名称与依据留空给 placeholder；禁止 `weight <= 0` 或重名维度；薪资标签写 `最低薪资（月薪/元）` / `最高薪资（月薪/元）`。 | ① `0.01` 容差（`Math.abs(totalPct - 100) <= 0.01`）配合「平均分配权重」按钮（末项补差确保恒等于 `100`）；② 标签保留 `最低薪资`/`最高薪资` 前缀，既标明单位又兼容 `test_browser_workbench.py:731,732,767` 的 `get_by_label("最低薪资")` 定位。 |
| **B3 + B10** | 脏改套用模板何时弹确认？原生 `window.confirm` 如何替换？ | 在 Batch 1 即引入共享 `<dialog id="confirm-dialog">`（B3 与 B10 共用，彻底消灭 `window.confirm`）；拆分 `editor.dirty`（整表脏改）与 `editor.rulesDirty`（规则区手动脏改），**在 `fillRules(template)` 与「另存为规则模板」成功后重置 `editor.rulesDirty = false`**。 | 避免用户刚把当前规则「另存为模板」或刚切换模板未做手工修改时再选另一模板被误弹确认框（同时保持 `test_browser_workbench.py:181,296` 流程顺滑），仅在存在未保存的手工规则改动时拦截确认。 |
| **B4** | 批量上传邮箱预填：能否纯前端？后端是改 `contactEmail` 还是新增字段？总分/列表是否扩后端？ | **必须小改后端（Batch 0）**；**不动 `contactEmail`**（严守 `form` 来源契约），在 `GET /jobs/{jobId}/applications/{applicationId}` **增量新增 `resumeEmail: str \| None`**；加权总分与推荐跳转**纯前端实现**，**不改** `applications.list` 与 `evaluations.get`。 | ① 证据快照仅采 `education/work/projects/skills`（`evaluation.py:17`），前端无法拿到上传简历的邮箱，纯前端不可行；② `api-contracts.md:94` 与 `test_p1_2.py:97-98` 明确断言 `contactEmail` 不从 `upload`/简历补全，新增 `resumeEmail` 可做到既有后端测试 0 破坏；③ `renderEvaluation` 在 `evaluation.jobVersion === work.details?.version` 时可直接用 `work.details.dimensions` 权重按 `hr_review.py:rank_scores` 公式算总分，推荐接口 `report.items` 已含 `applicationId` 可直接跳转。 |
| **C1** | `评估器版本` 弱化到折叠还是底部静默注脚？ | **移出顶部 `.assessment-summary` 摘要行，改为评估区底部静默小字注脚 `.eval-footnote`**（12px muted）。 | 既把工程标识从首屏核心摘要视觉降噪，又保留信息可查且直接兼容 `test_browser_workbench.py:846` 的可见性断言，无需为查版本号多点一次展开。 |

---

## 三、Batch 0 专项：B4 后端最小增量契约设计（由 Codex 独立提交）

### 3.1 为何不能纯前端实现
- `hr_agent/hr_review.py:356-386`：`GET /jobs/{jobId}/applications/{applicationId}` 的 `contactEmail` 仅查询 `recruitment.intake_batches.contact->>'email' WHERE b.channel = 'form'`；批量上传批次（`channel = 'upload'`）的 `contact` 为 `NULL`。
- `hr_agent/evaluation.py:17,94`：`MODEL_FIELDS = ("education", "work", "projects", "skills")`，简历解析出的 `email`/`phone` 从不写入 `evidence_items`。
- `hr_agent/ingest.py:270-287`：`candidate_card` 仅返回 `candidateId / displayName / authorizedResumeIds`。
- 唯一保存解析明文邮箱的位置是对象存储中的 `{object_key}.parsed.json`（`hr_agent/ingest.py:376-380`），浏览器无法直接访问。因此需要 1 个最小只读后端增量字段。

### 3.2 接口与字段契约（纯增量，不改旧字段）
- **目标接口**：`GET /api/v1/organizations/{org_id}/jobs/{job_id}/applications/{application_id}`（`hr_agent/hr_api.py:89-91` → `hr_agent/hr_review.py:356-386`）。
- **新增响应字段**：`"resumeEmail": str | None`（与现有 `"contactEmail": str | None` 并列；**`"contactEmail"` 逻辑与取值 100% 保持原样**）。
- **取值来源与算法**（在 `HRReviewService.application_details` 同一租户事务内执行）：
  1. 在既有查询的 `SELECT` 中顺带取 `a.erasure_started_at AS app_erasure, c.erasure_started_at AS cand_erasure`；若任一非 `NULL`，`resumeEmail` 强制返回 `None`（不触盘）。
  2. 否则查询当前申请授权的解析结果对象键（沿 `application_resumes` 严格绑定本申请，最多取最新 10 份简历，与 `evaluation.py:73-83` 同构）：
     ```sql
     SELECT p.parsed_object_key
     FROM recruitment.application_resumes ar
     JOIN LATERAL (
       SELECT parsed_object_key
       FROM recruitment.candidate_processing_records pr
       WHERE (pr.org_id, pr.resume_id) = (ar.org_id, ar.resume_id)
         AND pr.status = 'complete'
       ORDER BY pr.attempt DESC LIMIT 1
     ) p ON true
     WHERE ar.org_id = %s AND ar.application_id = %s
     ORDER BY ar.resume_id DESC LIMIT 10
     ```
  3. 对每个 `parsed_object_key` 严格校验正则 `PARSED_KEY = re.compile(r"[0-9a-f-]{36}\.parsed\.json")`（拒绝 `'erased'` 与任何路径穿越字符），读取 `self.intake.root / object_key` JSON；若文件缺失、不可读或 JSON 结构异常，捕获 `(OSError, ValueError, KeyError, TypeError)` 静默跳过（绝不抛 500）。
  4. 提取 `parsed.get("fields", {}).get("email", [])` 中每项 `value`（去首尾空白），仅保留满足 `isinstance(v, str) and len(v) <= 254 and EMAIL.fullmatch(v)` 的有效邮箱并放入集合 `emails`（与 `contactEmail` 保持一致，区分大小写去重；也可按 `v.casefold()` 去重——**明确约定：与 `api-contracts.md:94` 一致采用区分大小写 `set` 去重，两值不同即判歧义返 `None`**）。
  5. **仅当 `len(emails) == 1` 时返回唯一邮箱**，否则（0 个或 ≥2 个不同邮箱）返回 `None`。
- **权限、租户隔离与擦除安全**：
  - 事务首行已执行 `set_config('hr_agent.org_id', str(actor.org_id), true)`，全部涉及表强制开启 PostgreSQL `FORCE ROW LEVEL SECURITY`；
  - `self.intake.authorize(conn, actor, job_id=job_id)` 已校验有效 HR 成员关系与未撤销的 `job_hr_grants`（越权/跨租户/跨岗位统一 `404 resource_not_found`）；
  - SQL 仅沿 `(a.org_id, a.job_id, a.id)` → `application_resumes(org_id, application_id)` 读取，**绝不跨岗位、绝不沿 `canonical_candidate_id` 合并链读取他岗简历**；
  - 擦除安全：候选人或申请任一开始擦除（`erasure_started_at IS NOT NULL`）即返回 `None`；即便磁盘 `.parsed.json` 已被清理器删除或 `parsed_object_key = 'erased'` 均安全返回 `None`；
  - 数据库权限零新增：`intake_runtime.sql:7` 已授 `SELECT` on `application_resumes`，`evaluation_runtime.sql:4` 已授 `SELECT` on `candidate_processing_records`，无需新增迁移或角色授权脚本。
- **前端消费策略（Batch 1）**：
  - 优先级：`previous?.recipient ?? state.item.contactEmail ?? state.item.resumeEmail ?? ""`；
  - 当收件人来自 `resumeEmail`（且无 `contactEmail` / `previous`）时，在输入框下方展示 `.field-hint`：「已从解析简历预填，发信前请核对。」；邮件仍须 HR 人工「批准此版本」才派发，审批硬门禁不变。
- **Batch 0 触碰文件**：
  - `hr_agent/hr_review.py`（`HRReviewService.application_details` + 模块级 `PARSED_KEY` 常量）
  - `docs/architecture/api-contracts.md`（补充 `resumeEmail` 契约说明，保留 `contactEmail` 原文不变）
  - `tests/test_p1_2.py`（新增 `test_resume_email_extraction_isolation_ambiguity_and_erasure`，覆盖：① `upload` 渠道单邮箱简历返回 `resumeEmail` 且 `contactEmail` 仍为 `None`；② 同候选人他岗上传的简历不泄漏到本岗；③ 简历含 2 个不同邮箱返回 `None`；④ 简历无邮箱或 `.parsed.json` 缺失返回 `None`；⑤ 候选人或申请置 `erasure_started_at` 后返回 `None`；⑥ 既有 `test_contact_email_scope_ambiguity_and_erasure` 零改动通过）

---

## 四、22 项逐条实施规格

### A 级：直接用不下去 / 容易做错（5 条）

#### A1. 硬性条件默认匹配模式改为 `token` 并补模式说明
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.js:1015` 写死 `existing?.matchMode || "exact"`；`hr_agent/web/workbench.html:447-467` 折叠区选项无业务解释；`hr_agent/evaluation_rules.py:37-42` `exact` 走整段相等。
- **目标行为**：新建岗位或新增硬性条件行（`existing == null`）时默认选中 `token`（按关键词）；打开编辑既有岗位/模板（`existing != null`）时忠实回显 `existing.matchMode || "exact"`；选项文案与下方辅助提示用大白话区分三种模式。
- **改动文件与函数/选择器**：
  - `hr_agent/web/workbench.js`：`addEditorRow()`（约第 1015 行）改为 `control("matchMode").value = existing ? (existing.matchMode || "exact") : "token";`。
  - `hr_agent/web/workbench.html`：`#hard-rule-template` 内 `select[data-field="matchMode"]`（第 460-467 行）调整选项顺序与文案（`token`「按关键词（推荐：简历出现该词即命中）」、`context`「按语境（排除否定句，如不熟悉）」、`exact`「完全一致（整段逐字相同）」），并追加 `<p class="field-hint">默认按关键词匹配；需排除否定表述时选「按语境」。</p>`。
- **后端契约影响**：无（后端默认 `exact` 及 `jobs_api.py:74-76` 指纹逻辑不动）。
- **测试断言要点**：
  - 既有测试：`test_jobs_and_web.py` 与 `test_browser_workbench.py:141-162,736,771-773` 无需删改均兼容。
  - 新增断言（`tests/test_browser_workbench.py`）：打开 `#new-job` 不展开「高级匹配规则」，验证新行 `[data-field="matchMode"]` 默认值为 `"token"`；直接填 `PostgreSQL` 保存，断言 `POST /jobs` 请求体 `requirements[0].matchMode == "token"`；对含 `Python, PostgreSQL` 技能栏的简历执行评估命中 `met`；编辑只含旧 `exact`（省略 `matchMode`）的岗位/模板行仍回显 `"exact"`。
- **风险点**：若对 `existing != null` 也默认改 `token`，会导致无 `accept` 的历史模板规则在 `workbench.js:1252` 被意外转成确定性规则；严格以 `existing ? ... : "token"` 隔离。
- **验收点**：
  - [ ] 新建岗位不展开高级规则直接保存，发往后端的 `matchMode` 为 `"token"`，技能列表含 `Python, PostgreSQL` 简历评估命中「满足」。
  - [ ] 编辑既有 `exact` 规则或无匹配词模板时，回显仍为 `"exact"`，不被静默改写。
  - [ ] 「高级匹配规则」内三种模式均有清晰中文说明。

#### A2. 全局状态/报错横幅视口吸附 + 决策区就地字段校验
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.html:54-55` `#status` / `#workflow-error` 处于 `<main>` 静态流顶部；`hr_agent/web/styles.css:810-836` 无 `sticky`；`hr_agent/web/workbench.js:1612-1616` 决策留空仅写顶部 `#workflow-error`。
- **目标行为**：主工作区 `#main > #status` 与 `#main > #workflow-error` 在视口顶部（紧贴 `.masthead` 下方）`position: sticky` 吸附且带不透明底衬不透字；页面滚到中下部任何位置出错均立即可见；决策表单「暂缓考虑 / 不合适」留空理由时在 `#decision-reason` 下方就地显示 `.field-error` 并标 `aria-invalid="true"`，输入时即时清除，同时继续更新 `#workflow-error`。
- **改动文件与函数/选择器**：
  - `hr_agent/web/styles.css`：在 `.notice` 区块（第 810-836 行）新增 `--notice-bg` 局部变量叠加 `background-color: var(--bg-surface); background-image: linear-gradient(var(--notice-bg), var(--notice-bg));`；新增 `#main > #status, #main > #workflow-error` 规则：`position: sticky; top: calc(var(--density-row) + var(--space-2)); z-index: var(--z-notice); box-shadow: var(--shadow-sm);`（`:root` 新增 `--z-notice: 25;`）。
  - `hr_agent/web/workbench.html`：`#decision-form` 内 `#decision-reason`（第 185-188 行）补 `aria-describedby="decision-reason-error"` 与 `<p id="decision-reason-error" class="field-error" hidden></p>`。
  - `hr_agent/web/workbench.js`：`decisionForm` 提交校验（第 1612-1616 行）设置 `#decision-reason` `aria-invalid="true"` 与 `#decision-reason-error` 文本；监听 `#decision-reason` `input` 及切候选人/重置时清除错误态。
- **后端契约影响**：无。
- **测试断言要点**：
  - 既有测试：`test_browser_workbench.py:434-445`（`#status` / `#workflow-error` ARIA 角色）与 `928-929`（`#workflow-error` 文本与 `#decision-reason` 聚焦）完全保留。
  - 新增断言：向下滚动页面（`scrollY >= 600`）后点「暂缓考虑」，断言 `#workflow-error` 的 `boundingBox()` 处于视口内（`y >= 0 && y + height <= viewport.height`），同时断言 `#decision-reason-error` 可见且 `#decision-reason` `aria-invalid="true"`；输入任意字符后 `#decision-reason-error` 隐藏且 `aria-invalid="false"`。
- **风险点**：弹窗内 `.notice` 绝不可受 sticky 影响（必须用 `#main > #status, #main > #workflow-error` 精准限定）；`#decision-reason-error` 不重复加 `role="alert"` 以防干扰 `get_by_role("alert")`。
- **验收点**：
  - [ ] 桌面与 390px 滚动到底部触发报错时，`#workflow-error` 始终吸附在顶栏下方清晰可见且不透底层文字。
  - [ ] 决策留空点「暂缓考虑 / 不合适」时，文本框下方就地展示红字报错并高亮边框，输入后立即消退。
  - [ ] 证据抽屉与弹窗打开时遮罩层完整覆盖 sticky 提示条（层级正确）。

#### A3. 队列筛选芯片条窄容器自动折行，杜绝裁切隐藏
- **现状核对（`d4d1234`）**：`hr_agent/web/styles.css:1059-1061` 左侧固定 `minmax(260px, 308px)`；`hr_agent/web/styles.css:1102-1122` `.filter-options` 为 `overflow-x: auto` + 按钮 `flex: none` 导致第 3/4 枚芯片裁切出视野。
- **目标行为**：`.filter-options` 在所有宽度下均 `flex-wrap: wrap` 自然折行展示全部 4 枚队列芯片（含计数）与 4 枚状态芯片，桌面窄栏（~308px）与 390px 手机均无需横向滚动即可一眼看到「待补材料」和「硬条件/冲突待核实」。
- **改动文件与函数/选择器**：
  - `hr_agent/web/styles.css`：修改 `.filter-options`（第 1102-1109 行）去掉 `overflow-x: auto` 改为 `flex-wrap: wrap;`；修改 `.filter-options button`（第 1111-1122 行）为 `padding: 2px var(--space-2); max-width: 100%; white-space: normal; text-align: left;`；可选将 `.queue-layout:has(#candidate-panel:not([hidden]))` 微调为 `minmax(280px, 320px) minmax(0, 1fr)`。
- **后端契约影响**：无。
- **测试断言要点**：
  - 既有测试：`test_browser_workbench.py:790,858` 精确匹配 `待补材料` / `资料齐备·待决定` 保持不变。
  - 新增断言：桌面 1440×900（候选人详情打开态）与 390×844 下遍历 `#route-filter button` 与 `#status-filter button`，断言每枚按钮均可见且 `box.x >= container.x - 1`、`box.x + box.width <= container.x + container.width + 1`、`container.scrollWidth <= container.clientWidth`。
- **风险点**：芯片折行后高度增加约 32px，需核查 390×844 下候选人列表与 `assert_no_horizontal_overflow` 无溢出。
- **验收点**：
  - [ ] 桌面 1440×900 选中候选人后的左栏内，4 枚队列芯片（含「硬条件/冲突待核实」及计数）100% 完整可见无截断。
  - [ ] 手机 390×844 下 4 枚队列芯片与 4 枚状态芯片均完整可见且无横向溢出。

#### A4. 切换候选人不重拉列表/计数、不闪骨架屏、保分页 + 窄屏自动滚到详情并移焦
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.js:427` `selectCandidate` 无条件调用 `loadCandidates(work)`；`workbench.js:328` `loadCandidates` 无条件把列表替换成 `skeletonStack(3)`，导致每次切人发 12 个请求并丢分页；390px 下点选后不滚动。
- **目标行为**：
  1. 普通点击切换候选人时，仅本地更新 `#candidate-list` 行的 `aria-current="true"`（以及用详情响应就地同步该行状态 pill），**不再调用 `loadCandidates(work)` 与 4 路 `loadRouteCounts`**；
  2. 仅在数据实际变更（决策、复核、改队列、撤回、录入证据、结束验证、评估完成、合并复核、上传完成、点「刷新」）时通过 `refreshCandidate`（传 `{ refreshList: true }`）刷新列表与计数；
  3. 刷新已有列表时保留原 DOM 行并用轻微透明态（`.is-refreshing`）过渡，仅在列表尚无候选人行（首次进入岗位/切换筛选无行）时才展示 `skeletonStack(3)`；
  4. 窄屏（`window.matchMedia("(max-width: 1024px)").matches`）点击候选人打开详情后，平滑滚动至 `#candidate-panel`（遵循 `prefers-reduced-motion`）并将焦点移至 `#candidate-name`（`tabindex="-1"`）。
- **改动文件与函数/选择器**：
  - `hr_agent/web/workbench.html`：`<h2 id="candidate-name" tabindex="-1"></h2>`（第 150 行）。
  - `hr_agent/web/workbench.js`：
    - 新增 `syncCandidateSelection(activeId, updatedItem = null)`；
    - `loadCandidates()`（第 324-362 行）：为每行按钮写 `button.dataset.applicationId = item.id`；仅当 `!cursor && !list.querySelector("button[data-application-id]")` 时渲染 `skeletonStack(3)`，否则加 `.is-refreshing` class 并在 `finally` 移除；行点击传 `selectCandidate(work, item.id, null, { refreshList: false, scrollToDetail: true })`；
    - `selectCandidate(work, id, preferredRun = null, { refreshList = false, scrollToDetail = false } = {})`（第 378-431 行）：入口即调 `syncCandidateSelection(id)`；第 427 行改为 `refreshList ? await Promise.all([loadCandidates(work), loadMail(state)]) : await loadMail(state);` 并在详情返回后调 `syncCandidateSelection(item.id, item)`；窄屏且 `scrollToDetail` 时调用 `panel.scrollIntoView(...)` + `byId("candidate-name").focus({ preventScroll: true })`；
    - `refreshCandidate(state, runId)`（第 433-436 行）显式传 `{ refreshList: true, scrollToDetail: false }`。
  - `hr_agent/web/styles.css`：新增 `.candidate-list.is-refreshing { opacity: 0.65; transition: opacity var(--transition-fast); }` 与 `#candidate-name:focus:not(:focus-visible) { outline: none; }`。
- **后端契约影响**：无。
- **测试断言要点**：
  - 既有测试：全部兼容（`refreshCandidate` 在决策/改分/刷新时仍会更新列表与计数）。
  - 新增断言：
    - 桌面端在 ≥2 位候选人之间切换，监听 `request` 断言不触发任何 `GET .../jobs/{id}/applications?...`（列表/计数请求数为 0），断言切换期间 `#candidate-list .skeleton-stack` 始终为 0，`aria-current="true"` 正确迁移；
    - 390×844 下点击列表第一位候选人，断言 `#candidate-panel` 进入视口可见范围且 `document.activeElement.id === "candidate-name"`。
- **风险点**：若某候选人在外部状态变化，点选时左栏 pill 可能略滞后；通过 `syncCandidateSelection(item.id, item)` 使用刚返回的 `item` 就地同步该行状态标签即可消除滞后。
- **验收点**：
  - [ ] 点击切换候选人不再触发列表与 4 路队列计数请求，左侧列表不闪烁骨架屏，已加载的分页项保留不丢失。
  - [ ] 数据变更后（推进/改分/改队列/撤回/点刷新）列表与队列计数仍正确刷新。
  - [ ] 390×844 点击候选人自动滚动至详情区并将焦点移至候选人标题。

#### A5. 补全 `.notice[data-tone="warning"]` 样式 + 拆清解析与筛选提示文案
- **现状核对（`d4d1234`）**：`hr_agent/web/styles.css:810-836` 缺失 `.notice[data-tone="warning"]`；`hr_agent/web/workbench.js:1431-1444` 硬拼「失败 0 份。筛选失败 1 份，暂停 1 份，取消 0 份。」导致语义自相矛盾且缺操作引导。
- **目标行为**：在 `styles.css` 补全 `.notice[data-tone="warning"]` 复用 `--warning-bg/border/text` 琥珀色系；导入完成提示拆清「解析阶段」与「自动筛选阶段」，省略 0 值异常项，存在筛选失败/暂停时给出「请点进对应候选人重新发起评估」明确引导。
- **改动文件与函数/选择器**：
  - `hr_agent/web/styles.css`：第 836 行后新增 `.notice[data-tone="warning"]`（配合 A2 使用 `--notice-bg: var(--warning-bg); border-color: var(--warning-border); color: var(--warning-text);`）。
  - `hr_agent/web/workbench.js`：抽离 `formatImportSummary(result, usedFallback)` 用于 `upload-form` 轮询完成回调（第 1431-1444 行）：
    - 全正常：`简历处理完成（共 N 份，全部解析成功）。`（`tone="success"`）；
    - 有解析疑重/失败：仅列出非零项（如 `疑重 1 份`、`解析失败 1 份`）；
    - 有自动筛选异常：仅列出非零项（如 `自动筛选：失败 1 份、暂停 1 份，请点进对应候选人重新发起评估。`），`tone="warning"`；
    - 404 降级（联动 B6）：追加 `自动筛选状态暂不可用，请稍后手动刷新。`。
- **后端契约影响**：无。
- **测试断言要点**：
  - **既有测试需同步更新（不得删弱）**：
    - `tests/test_browser_workbench.py:547`（原 `"疑重文件 0 份"`）→ 同步断言新成功文案（如 `"简历处理完成"` 且 `data-tone="success"`，不含 `"疑重"` / `"失败"`）；
    - `tests/test_browser_workbench.py:632`（原 `"筛选失败 1 份，暂停 1 份，取消 1 份"`）→ 同步断言新文案包含 `"失败 1 份"`、`"暂停 1 份"`、`"取消 1 份"` 及 `"重新发起评估"`，**并新增**断言 `expect(desktop.locator("#status")).to_have_attribute("data-tone", "warning")` 且计算样式边框/文字为琥珀告警色（非蓝灰 info 色）；
    - `tests/test_browser_workbench.py:647`（原 `"疑重文件"`，404 降级分支）→ 同步断言包含 `"简历处理完成"` 与 `"自动筛选状态暂不可用"`。
  - 新增断言：仅 `failed=1, paused=1, cancelled=0` 时，提示文案中**不出现** `"取消 0 份"` 或 `"失败 0 份"`。
- **风险点**：需确认 `.notice[data-tone="warning"]` 文字（`--warning-text: #754916`）在浅琥珀叠加纯白底上的对比度 ≥ 4.5:1（实测 `#754916` on `#f3ece4` 对比度约 6.4:1，达标）。
- **验收点**：
  - [ ] 自动筛选失败/暂停时，顶部横幅呈现明显琥珀告警色（`data-tone="warning"`），非灰蓝 info 色。
  - [ ] 提示文案清晰区分「解析」与「自动筛选」，不拼出 `0 份` 噪音，并提示前往对应候选人重评。

---

### B 级：明显摩擦 / 看不懂（10 条）

#### B1. 空组织首屏主区空态 CTA + 修正侧栏方位文案
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.html:56-59` `#intro` 为静态欢迎卡无按钮；`hr_agent/web/workbench.js:268` 写「点击右上角『新建』」。
- **目标行为**：已连接且岗位数为 0 时，`#intro` 切换为「创建你的第一个招聘岗位」+ 实心主按钮「创建首个岗位」（`#intro-new-job`，点击打开 `#job-dialog`）；未连接或已有岗位未选中时隐藏该按钮并显示对应引导语；侧栏空态改为「点击上方『新建』创建首个招聘岗位。」。
- **改动文件与函数/选择器**：
  - `hr_agent/web/workbench.html`：`#intro`（第 56-59 行）添加 `#intro-title`、`#intro-copy`、`<button id="intro-new-job" type="button" hidden>创建首个岗位</button>`。
  - `hr_agent/web/workbench.js`：新增 `updateIntro(connected, hasJobs)`，在 `resetWorkbench()` 与 `loadJobs()` 中调用；绑定 `byId("intro-new-job").addEventListener("click", () => openJobDialog())`；第 268 行改为「点击上方「新建」创建首个招聘岗位。」。
  - `hr_agent/web/styles.css`：`.intro` 内补 `display: grid; gap: var(--space-3); justify-items: start;`。
- **后端契约影响**：无。
- **测试断言要点**：
  - 既有测试：`test_browser_workbench.py:65`（`get_by_role("button", name="新建")`）因按钮命名为「创建首个岗位」而零冲突。
  - 新增断言：连接空组织后 `#intro-new-job` 可见且点击可打开 `#job-dialog`；`#jobs` 含「点击上方「新建」」而非「右上角」；建岗后或登出后 `#intro-new-job` 隐藏。
- **风险点**：跨组织切换到空组织（如 `test_browser_cookie_tenant_switch_and_expiry`）时须确保 `loadJobs` 正确切回空态 CTA，登出/401 时 `resetWorkbench` 立即隐藏按钮。
- **验收点**：
  - [ ] 空组织登录后右侧主区展示「创建你的第一个招聘岗位」与「创建首个岗位」主按钮，点击直达建岗弹窗。
  - [ ] 侧栏空态不再出现「右上角」方位误导。

#### B2. 建岗权重改 0–100% 百分比输入 + 新增维度留空 + 均分权重 + 薪资单位
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.html:356-366,471-489` 权重 `min="0" max="1"`、薪资无单位；`hr_agent/web/workbench.js:1021-1025,1035-1046,1268-1273,1294` 新增维度填同名「项目能力」且 `weight = 0`。
- **目标行为**：
  1. 权重输入统一改为百分比 `0–100`（标签「维度权重（%）」），回显后端小数时 `Number((existing.weight * 100).toFixed(2))`，提交给后端时换算为 `Number((pct / 100).toFixed(6))`；
  2. 首条默认维度保留「项目能力 / 100% / 默认依据」；点击「添加评分维度」插入的新维度名称、依据留空并配 placeholder，权重留空；
  3. 校验拦截：每项权重须 `> 0` 且 `<= 100`、维度名称去重（忽略大小写和首尾空白）、权重合计须等于 `100%`（容差 `±0.01`）；
  4. 新增「平均分配权重」按钮（`#equalize-weights`，同时克隆至模板弹窗 `#template-equalize-weights`），一键均分至合计精确 100%；
  5. 薪资标签明确写「最低薪资（月薪/元）」与「最高薪资（月薪/元）」。
- **改动文件与函数/选择器**：
  - `hr_agent/web/workbench.html`：第 356-366 行补月薪/元单位；第 400 行新增 `<button id="equalize-weights" type="button" class="outline btn-sm">平均分配权重</button>` 并用 `<div class="actions">` 包裹；第 471-489 行 `#dimension-template` 改 `维度权重（%）`、`min="0" max="100" step="any"`、为 `name`/`rubric` 补 `placeholder`。
  - `hr_agent/web/workbench.js`：`addEditorRow()` 区分首行新建（`existing === null`）与点击追加（`existing === "blank"`）；重写 `weightTotal()`、`updateWeight()`、`readRules()`（含 `weight <= 0` 与重名校验及 `/ 100` 提交换算）；新增 `equalizeWeights(prefix)` 并为 `""` / `"template-"` 绑定事件。
- **后端契约影响**：无（提交 JSON 仍为 `0..1` 浮点数，完全符合 `jobs_api.py:47`）。
- **测试断言要点**：
  - **既有测试需同步更新（不得删弱）**：
    - `tests/test_browser_workbench.py:270-279`（`test_browser_template_management`）：点击 `#template-add-dimension` 后补充填写维度名称与评分依据，权重从 `"0.5"` / `"1"` 同步改为 `"50"` / `"100"`；
    - `tests/test_browser_workbench.py:739,745`（`test_browser_governed_workbench_flow`）：权重从 `"0.5"` 同步改为 `"50"`。
  - 新增断言：验证提交给后端的 `dimensions[].weight` 仍为小数（`0.5` / `1`），编辑该岗位时界面正确回显 `50`；验证权重 `0` 或重名维度被前端拦截无法提交；验证「平均分配权重」对 3 个维度输出 `33.33 / 33.33 / 33.34` 且 `#weight-total` 显示 `100%`。
- **风险点**：浮点精度（如 `33.33 + 33.33 + 33.34`）在 `Number((pct / 100).toFixed(6))` 下之和为 `1.0`，满足 `jobs.py:268` 与前端 `±0.01` 容差；注意 `templateRules` 克隆逻辑（`workbench.js:1103-1109`）会自动给 `#equalize-weights` 加 `template-` 前缀，需在事件循环中一并绑定。
- **验收点**：
  - [ ] 建岗与模板弹窗均以 `0–100%` 输入并实时显示合计百分比，提交后端自动转为 `0–1` 小数。
  - [ ] 新增评分维度不再复制重名「项目能力」，`0` 权重和重名维度均被清晰报错拦截。
  - [ ] 「平均分配权重」一键把所有维度均分至 100%，薪资字段清晰标注「月薪/元」。

#### B3. 模板流体验收拢（空名定位、另存前置校验与摘要预览、脏改套用确认、409/403 自动刷新）
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.html:368-381,410-424`；`hr_agent/web/workbench.js:1080-1096,1117-1165,1199-1203`。
- **目标行为**：
  1. `#template-dialog` 提交校验失败（空名称/规则不合法）时聚焦并滚到对应出错字段（空名时标 `aria-invalid="true"` 并聚焦 `#template-name`），错误条位于弹窗底栏上方始终可见；
  2. 点击「另存为规则模板」前，先校验当前建岗表单规则（`readRules`）；若权重未满 100% 或字段缺漏，直接在 `#job-error` 提示并停留在主弹窗，不打开子弹窗；合法时打开 `#template-dialog` 并在 `#template-preview` 展示只读规则摘要（硬性条件数/名称预览、软性/加分条数、评分维度与权重%）；
  3. 仅当 `editor.rulesDirty === true`（存在未保存的手工规则修改）时切换 `#job-template` 弹出共享 `<dialog id="confirm-dialog">` 确认覆写；取消则恢复原选项 `editor.previousTemplateId`；
  4. 停用模板遇 `409` / `403` / `404` 时在后台静默触发一次 `loadTemplates(state)` 自动同步最新列表，并更新错误文案告知已自动刷新。
- **改动文件与函数/选择器**：
  - `hr_agent/web/workbench.html`：新增共享 `<dialog id="confirm-dialog" aria-labelledby="confirm-title">`；在 `#template-dialog` 内新增 `<div id="template-preview" class="template-preview" hidden></div>`。
  - `hr_agent/web/workbench.js`：
    - 新增 `openConfirm(title, message, confirmLabel)`；
    - `editor` 状态增加 `rulesDirty` 与 `previousTemplateId`（`#hard-rules`、`#job-dimensions`、`preferred`、`bonus` 输入及增删行/均分置 `rulesDirty = true`；`fillRules` 与「另存为规则模板」成功后置 `rulesDirty = false`）；
    - 重写 `openTemplate(copy)`、`templateSelect` `change` 监听、模板停用 `catch` 分支（保留「刷新模板」关键词兼容 `test_browser_workbench.py:309`）。
  - `hr_agent/web/styles.css`：新增 `.template-preview` 与 `#confirm-dialog` 样式。
- **后端契约影响**：无。
- **测试断言要点**：
  - 既有测试：`test_browser_workbench.py:167,181,296,305-318` 全部兼容（`rulesDirty` 准确区分手工脏改与刚保存/刚套用态，409 文案保留「刷新模板」且后台 `GET` 返回 200 不产生 `problems`）。
  - 新增断言：① 权重未满 100% 时点「另存为规则模板」，`#template-dialog` 不打开且 `#job-error` 报错；② 权重满 100% 点「另存为规则模板」，`#template-preview` 可见并列出条件与维度摘要；③ `#template-name` 留空提交时 `#template-name` 获得焦点且 `aria-invalid="true"`；④ 手工改硬性条件后切换 `#job-template` 弹出 `#confirm-dialog`，点取消恢复原值、点确认才覆写；⑤ 停用遇 409 后自动发出 `GET /job-rule-templates` 刷新。
- **风险点**：`#reason-dialog` 在 409 时仍保持打开，后台 `loadTemplates(state)` 重建 `#template-list` DOM 时，不可破坏打开中的 `#reason-dialog` 重试闭包（确认 `workbench.js:1081` 依赖的 `button.disabled` 已在 `catch` 复位为 `false`，且 `editor === state` 不变）。
- **验收点**：
  - [ ] 「另存为规则模板」有前置规则校验与弹窗内只读规则预览摘要。
  - [ ] 手工修改规则后套用模板会弹自定义确认框防误覆盖，取消则原样保留。
  - [ ] 模板空名提交自动聚焦输入框；停用遇 409/403 自动刷新模板列表。

#### B4. 候选人详情加权总分、推荐项直达、联系邮箱展示与批量上传邮箱预填
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.js:337-344,410-413,467-473,782,1392-1395`；`hr_agent/hr_review.py:356-386`。
- **目标行为**：
  1. **后端（Batch 0 独立提交）**：详见第三节，`GET /jobs/{jobId}/applications/{applicationId}` 增量返回 `resumeEmail: str | None`；
  2. **详情头联系邮箱与发信预填**：详情头展示候选人联系邮箱（`item.contactEmail || item.resumeEmail`，若有）；`draftForm` 收件人按 `previous?.recipient ?? item.contactEmail ?? item.resumeEmail ?? ""` 预填，来源为 `resumeEmail` 时附 `.field-hint`「已从简历解析结果预填，发信前请核对。」；
  3. **详情摘要栏加权总分**：在 `renderEvaluation` 顶部 `.assessment-summary` 依据 `work.details.dimensions`（当 `evaluation.jobVersion === work.details?.version` 时，计入最新非 `reject` 复核的 `scoreRevisions`）按 `rank_scores` 公式计算并展示 `综合得分 XX.X`（`tabular-nums`，`class="total-score-metric"`）；
  4. **推荐列表可点击直达**：`#recommendations` 中每条推荐渲染为可点击按钮（`button.recommendation-item`），点击直接调用 `selectCandidate(work, item.applicationId, null, { refreshList: false, scrollToDetail: true })`；
  5. **候选人列表行信息增强**：已访问过或已出现在推荐结果中的候选人在 `work.candidateMetrics` 内存缓存总分/硬条件标记，就地渲染紧凑数字徽章；同时对 `status === "active" && decision === "hold"` 行补充「暂缓」次级标签（不改 `decided` 行「已决策」文案）。
- **改动文件与函数/选择器**：
  - Batch 0（后端）：`hr_agent/hr_review.py`、`docs/architecture/api-contracts.md`、`tests/test_p1_2.py`。
  - Batch 1（前端）：`hr_agent/web/workbench.html`（详情头增 `#candidate-contact`）、`hr_agent/web/workbench.js`（新增 `candidateEmail()`、`computeWeightedScore()`、`updateCandidateRowMetrics()`；更新 `selectCandidate`、`renderEvaluation`、`draftForm`、`loadCandidates`、`recommend` 回调）、`hr_agent/web/styles.css`（`.total-score-metric`、`.recommendation-item`、`.candidate-row-meta`）。
- **后端契约影响**：**Batch 0 最小只读增量**（`GET /jobs/{jobId}/applications/{applicationId}` 增 `resumeEmail: str | None`），见第三节；`applications.list`、`evaluations.get` 与 `contactEmail` 均不改。
- **测试断言要点**：
  - Batch 0 后端测试（`tests/test_p1_2.py`）：`test_resume_email_extraction_isolation_ambiguity_and_erasure`（6 组隔离/歧义/擦除场景）+ 既有 `test_contact_email_scope_ambiguity_and_erasure` 零改动通过。
  - **既有浏览器测试需同步更新（不得删弱）**：
    - `tests/test_browser_workbench.py:551`：`("Sam", "")` 同步更新为 `("Sam", "sam@example.invalid")`（因为 Sam 的 DOCX 含 `Email: sam@example.invalid`），**同时新增**上传无邮箱简历（如 `Missing`）仍预填 `""` 的断言！
  - 新增浏览器断言：批量上传带邮箱简历后，详情头展示该邮箱、邮件草稿收件框自动预填且展示核对提示、仍可手工编辑；评估详情摘要栏展示与加权公式一致的 `综合得分`；点击「生成推荐」结果项可直接切换到对应候选人详情。
- **风险点**：若岗位新建了未发布草稿版本导致 `work.details.version !== evaluation.jobVersion`，前端不得用新草稿权重误算旧评估总分，此时优雅省略总分显示；候选人原始简历下载入口仍保留在 1 步可达的证据抽屉内（不额外发请求或新加下载接口）。
- **验收点**：
  - [ ] Batch 0 单测验证 `resumeEmail` 在批量上传单邮箱/多邮箱歧义/无邮箱/跨岗位隔离/擦除后均表现正确，且 `contactEmail` 原契约零退化。
  - [ ] 批量上传带邮箱 DOCX 后，详情头可见邮箱且邮件草稿自动预填（附核对提示），无邮箱简历仍留空。
  - [ ] 评估摘要栏展示 `tabular-nums` 加权总分；推荐列表项可一键点击切换至对应候选人。

#### B5. 投递链接「复制链接」按钮 + `.action-menu` 点选自动收起与 `Esc`/外部点击关闭
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.html:68-86,154-174`；`hr_agent/web/workbench.js:1341-1349,1369-1379`；`hr_agent/web/styles.css:965-978`。
- **目标行为**：
  1. `#invite-row` 增加「复制链接」按钮（`#copy-invite`），支持 `navigator.clipboard.writeText`（不可用时降级 `select()` + `execCommand("copy")`），成功切换文案为「已复制」（2s 还原）并弹出成功提示；
  2. 点击任意 `.action-menu` 面板内按钮或链接后，立即将所属 `<details class="action-menu">` 置 `open = false`；
  3. 点击页面任意外部区域或按 `Escape`（无打开弹窗且证据抽屉关闭时）自动收起所有已展开的 `.action-menu`，按 `Escape` 时将焦点归还对应 `<summary>`。
- **改动文件与函数/选择器**：
  - `hr_agent/web/workbench.html`：`#invite-row`（第 83-86 行）用 `<div class="invite-input-row">` 包裹 `#invite-url` 与 `<button id="copy-invite" type="button" class="outline btn-sm">复制链接</button>`。
  - `hr_agent/web/workbench.js`：为 `.action-menu` 委托点击自动关闭、添加全局 `click` 外部关闭与扩展 `keydown`（`Escape`）关闭逻辑；绑定 `#copy-invite` 点击事件。
  - `hr_agent/web/styles.css`：新增 `.invite-input-row { display: flex; gap: var(--space-2); align-items: center; }`（保证 `#invite-url` `flex: 1 1 auto; min-width: 0;`）。
- **后端契约影响**：无。
- **测试断言要点**：
  - **既有测试需同步更新（不得删弱）**：
    - `tests/test_browser_workbench.py:765-766`：旧测试因 B5 bug 菜单未关闭而直接点「新增草稿」；修复后须在第 766 行前先点 `岗位更多操作` 再点 `新增草稿`。
  - 新增断言：点 `岗位更多操作` → `生成投递链接` 后，菜单自动关闭（`open === false`）不遮挡 `#invite-row`；展开菜单按 `Escape` 自动关闭并还焦 `<summary>`；展开菜单点页面空白处自动关闭；点 `#copy-invite` 反馈「已复制」与状态提示。
- **风险点**：`bindButton` 异步执行前即关闭菜单可消除视觉遮挡；注意复制按钮在非 HTTPS 本地测试（`http://127.0.0.1`）下 `navigator.clipboard` 通常可用，但也须提供 `execCommand` 兜底防止无头环境抛未捕获异常。
- **验收点**：
  - [ ] 点击「生成投递链接」后「岗位更多操作」菜单自动收起，不再遮挡链接框。
  - [ ] 所有 `.action-menu` 支持按 `Esc` 和点击外部自动关闭。
  - [ ] `#invite-row` 提供一键「复制链接」按钮，桌面与 390px 均可用且有明确反馈。

#### B6. 批量上传与流水线阶段播报 + 404 降级说明 + 草稿态入口防误导
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.js:146,166-168,1388,1397-1445` 上传期零反馈、轮询期文案静态不变、404 降级静默、草稿态仍可点击「生成推荐」报错。
- **目标行为**：
  1. 点击上传立即提示「正在上传 N 份简历…」并置按钮文案为「上传中…」（`finally` 还原「上传」）；
  2. `beginPoll` 支持 `onProgress` 回调，按 `pipeline-status` 实时播报阶段（「正在解析简历（已解析 X/N 份）…」→「解析完成，自动筛选中（排队 X / 运行 Y）…」→ 宽限期「简历已解析，正在检查自动筛选任务…」）；
  3. `/pipeline-status` 返回 404 降级至旧批次接口时，记录 `usedFallback = true`，过程中及完成时明确提示「自动筛选状态暂不可用，请稍后手动刷新」；
  4. 草稿岗位（`!work.currentVersion`）禁用 `#recommend` 按钮（附 `title` 说明），并在 `#upload-form` 下方显示 `#upload-draft-hint`「当前为草稿岗位，上传的简历仅解析入库；发布岗位后才会自动触发筛选评估。」；已关闭岗位隐藏或禁用上传与推荐入口。
- **改动文件与函数/选择器**：
  - `hr_agent/web/workbench.html`：`#upload-form` 下方新增 `<p id="upload-draft-hint" class="field-hint" hidden>...</p>`。
  - `hr_agent/web/workbench.js`：`selectJob()`（第 304-310 行）控制 `#recommend.disabled`、`#upload-draft-hint.hidden` 与关闭态 `#upload-form`；`beginPoll()`（第 139-190 行）新增 `onProgress` 与 `poll.usedFallback` 透传给 `finish(result, current, usedFallback)`；`upload-form` 提交回调（第 1417-1445 行）补上传中提示与阶段播报。
- **后端契约影响**：无。
- **测试断言要点**：
  - 既有测试：`test_browser_workbench.py:531,624,647,820` 兼容（`评估` 轮询仍首报「评估已提交…」；上传按钮 `finally` 还原「上传」）。
  - 新增断言：草稿岗位下 `#recommend` 为 disabled 且 `#upload-draft-hint` 可见，发布后 `#recommend` 恢复 enabled 且提示隐藏；`/pipeline-status` 运行中 `#status` 展示动态阶段；404 降级后完成提示明确包含「自动筛选状态暂不可用」。
- **风险点**：`onSubmit` 在 `client.js:160-168` 自动禁用/恢复提交按钮，上传按钮改文案须在 `try/finally` 中成对恢复，防止报错后卡在「上传中…」。
- **验收点**：
  - [ ] 点击上传即有「正在上传 N 份简历…」与「上传中…」反馈；轮询过程随解析/筛选阶段动态更新文案。
  - [ ] `/pipeline-status` 404 降级时明确告知自动筛选状态暂不可用。
  - [ ] 草稿岗位禁用「生成推荐」并提示发布后才自动筛选。

#### B7. 顶栏与连接区展示当前组织 ID + 统一运行中 401 提示（消除覆盖竞态）
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.html:12-27,30-44` 连接后全页无当前组织可见标识；`hr_agent/web/workbench.js:101-108` `authenticated()` 先写「会话已失效，请重新连接。」再 `throw error`，被外层 `client.js:165` / `workbench.js:206,215,1635` 覆写成「凭证已失效，请重新连接。」。
- **目标行为**：
  1. 连接成功后，在顶栏右侧 `#org-indicator`（配合 C3 的 `.masthead-right`）展示「组织 #ID」，同时将 `#connection summary` 文案更新为「当前组织 #ID（切换）」；断开/重置后隐藏 `#org-indicator` 并恢复「连接工作台」；
  2. `authenticated()` 处理 401 重置工作台并调用 `notice("会话已失效，请重新连接。", true)` 后标记 `error.handled = true`，所有外层 `catch` 检查 `if (!error?.handled)` 才写 `notice`，彻底统一所有入口触发 401 的文案。
- **改动文件与函数/选择器**：
  - `hr_agent/web/workbench.html`：`.masthead` 增加 `.masthead-right` 与 `<span id="org-indicator" class="badge" hidden></span>`；`#connection > summary` 加 `id="connection-summary"`。
  - `hr_agent/web/workbench.js`：`enterWorkbench()` 记录 `orgId` 并更新 `#org-indicator` 与 `#connection-summary`；`resetWorkbench()` 还原；`authenticated()` 标 `error.handled = true`；`action`、`runAction`、`beginPoll`、`decisionForm` 的 `catch` 增加 `if (!error?.handled)` 保护。
  - `hr_agent/web/client.js`：`onSubmit()`（第 165 行）改为 `if (!error?.handled) notice(error.message, true);`。
- **后端契约影响**：无。
- **测试断言要点**：
  - 既有测试：`test_browser_workbench.py:363` 通过 `#connection summary` 定位，不受文案变化影响。
  - 新增断言：登录后 `#org-indicator` 可见且含 `#<org>`，`#connection summary` 含 `#<org>`；切换组织后更新为新组织 ID；分别从主按钮与表单/弹窗触发运行中 401，`#workflow-error` 一律为「会话已失效，请重新连接。」。
- **风险点**：登录表单自身提交填错 token 返回 401 时不走 `authenticated()`，仍保留「凭证无效、已过期或与组织不匹配，请检查后重试。」（`workbench.js:933`），不受影响。
- **验收点**：
  - [ ] 登录后顶栏与侧栏连接摘要均清晰显示当前组织 ID，切换组织或登出后同步更新/隐藏。
  - [ ] 任意操作触发运行中 401 时，报错文案统一为「会话已失效，请重新连接。」无竞态覆写。

#### B8. 邮件已审批状态徽章 + 「派发进度」展开即自动加载 + 已有会话弱化新建入口
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.js:882-886` 未区分 `approved` 草稿仍显示蓝色「草稿」；`workbench.js:817-860,908-912` 展开「派发进度」须再点「查询任务状态」；`workbench.js:754-769` 已有会话后上方仍展开 `#thread-form`。
- **目标行为**：
  1. 当 `draft.status === "draft" && (Boolean(draft.approvalId) || draft.approvalDecision === "approved")` 时，徽章渲染为绿色 `pill("已审批·待派发", "success")`（区别于未审批蓝「草稿」和红「草稿 · 已驳回」）；
  2. `taskPanel()` 返回 `{ element, load }`，给 `<details>`（「派发进度」）绑 `toggle` 监听，首次展开即自动执行 `load()` 加载任务诊断，同时保留「刷新任务状态」手动按钮；
  3. 已有至少 1 条邮件会话（`cards.length > 0`）时，将 `#thread-form` 收进位于 `#threads` 下方的折叠 `<details id="new-thread-panel" class="workbench-detail"><summary>新建其他邮件沟通</summary></details>`；尚无会话（`cards.length === 0`）时保持在 `#threads` 上方直接露出，维持一步起草体验。
- **改动文件与函数/选择器**：
  - `hr_agent/web/workbench.html`：`.mail-area`（第 275-297 行）在 `#threads` 下方增 `<details id="new-thread-panel" class="workbench-detail" hidden><summary>新建其他邮件沟通</summary></details>`。
  - `hr_agent/web/workbench.js`：`loadMail()` 根据 `cards.length` 决定 `#thread-form` 放于 `#threads` 之前（无会话）还是收折于 `#new-thread-panel` 内（已有会话）；`renderThread()` 增加 `approved` 状态判断；`taskPanel()` 暴露 `load` 并由「派发进度」`<details>` `toggle` 事件自动触发（避免重复并发，保留手动按钮「查询任务状态」/「刷新任务状态」）。
- **后端契约影响**：无（`communication.py:131-135` 已返回 `approvalId` 与 `approvalDecision`）。
- **测试断言要点**：
  - **既有测试需同步更新（不得删弱）**：
    - `tests/test_browser_workbench.py:898-905`：因展开「派发进度」会自动发起首次 `GET **/tasks/*` 消耗 `times=1` 路由拦截，原第 901 行须改为**点击「派发进度」即断言 `任务 \d+ · 排队中` 与 `fixture_task_error` 自动显现**，再额外验证手动刷新按钮可点击重拉。
  - 新增断言：点击「批准此版本」后草稿卡徽章变为「已审批·待派发」（`data-tone="success"`）；已有会话时 `#new-thread-panel` 处于收起状态且位于 `#threads` 下方。
- **风险点**：`loadMail()` 多次重绘时须把 `#thread-form` 正确归位回 `.mail-area`（切换到尚无会话的新候选人时避免 `#thread-form` 被留在隐藏的 `#new-thread-panel` 里）。
- **验收点**：
  - [ ] 批准草稿后徽章立即显示绿色「已审批·待派发」，不再停留在蓝色「草稿」。
  - [ ] 展开「派发进度」自动加载任务状态与控制按钮，无需二次点击，仍支持手动刷新。
  - [ ] 已有邮件会话时新建会话表单自动收折到底部，无会话时保持一步起草。

#### B9. 消除 `fieldset` 通栏巨型次级按钮 + 全屏单主按钮层级收口
- **现状核对（`d4d1234`）**：`hr_agent/web/styles.css:587-596` `fieldset { display: grid; }` 拉伸子按钮至 650px+；`hr_agent/web/workbench.html:378` `#new-template`、`workbench.js:796`「保存首次联系草稿」与 `898`「批准此版本」均未加 `.outline`，违反 `docs/frontend-reference.md` 第 4 条「一屏仅 1 个主按钮」。
- **目标行为**：所有 `fieldset`、`.editor-row`、`.assessment`、`.workbench-detail` 内直接子按钮默认 `justify-self: start`，关联工具按钮（如「刷新模板 / 另存为规则模板」、「添加评分维度 / 平均分配权重」）用 `.actions` 行内并排；「新建规则模板」、「保存首次联系草稿 / 保存修订草稿」、「批准此版本」统一降为 `.outline` 二级按钮，使建岗弹窗仅保留「保存草稿」、候选人详情页仅保留「推进到面试」为唯一实黑主按钮。
- **改动文件与函数/选择器**：
  - `hr_agent/web/styles.css`：在 `fieldset` 规则后新增 `fieldset > button, .editor-row > button, .assessment > button, .workbench-detail > button { justify-self: start; }`。
  - `hr_agent/web/workbench.html`：第 372-373 行用 `<div class="actions">` 包裹 `#refresh-templates` 与 `#save-as-template`；第 378 行 `#new-template` 加 `class="outline btn-sm"`。
  - `hr_agent/web/workbench.js`：第 796 行 `draftForm` 提交按钮加 `"outline"` class；第 898 行「批准此版本」改为 `"outline btn-sm"`。
- **后端契约影响**：无。
- **测试断言要点**：
  - 既有测试：完全兼容（不改按钮文案与 ID）。
  - 新增断言：1440×900 下打开 `#job-dialog` 展开模板管理，校验 `#refresh-templates`、`#save-as-template`、`#new-template`、`#add-hard-rule`、`#add-dimension`、`[data-remove]` 及模板卡「停用」按钮宽度均 `< 220px`；校验 `#candidate-panel` 内可见实黑主按钮（无 `.outline`/`.ghost`/`.danger`）数量 `<= 1`（仅为「推进到面试」）。
- **风险点**：390px 窄屏下 `.actions` 已有 `flex-wrap: wrap`，两按钮并排空间不足时自动折行，不会横向溢出。
- **验收点**：
  - [ ] 桌面端建岗与模板弹窗内不再出现 650px+ 通栏拉长次级按钮。
  - [ ] 建岗弹窗仅「保存草稿」、候选人详情仅「推进到面试」为实黑主按钮。

#### B10. 长表单弹窗固定顶/底栏 + 自定义 `<dialog>` 替代 `window.confirm` + 零候选人空态文案区分
- **现状核对（`d4d1234`）**：`hr_agent/web/styles.css:1909-1920,1973-1979` 弹窗整容器滚动；`hr_agent/web/workbench.js:1278-1280` 使用 `window.confirm`；`workbench.js:345-355` 0 候选人无筛选时仍显示「没有符合筛选条件的候选人。」。
- **目标行为**：
  1. `#job-dialog` 与 `#template-dialog` 采用 `flex-direction: column` 三段式布局：顶栏（标题+关闭）与底栏（错误条+保存/取消）固定不动，仅中间 `.dialog-body` 纵向滚动；
  2. `closeEditor()` 脏改关闭改用共享 `<dialog id="confirm-dialog">`（B3 已建，彻底消除原生 `window.confirm`）；
  3. `loadCandidates()` 零候选人空态按 `filtered` 区分标题：无筛选时显示「还没有候选人。」，有筛选时保留「没有符合筛选条件的候选人。」及「清除筛选」按钮。
- **改动文件与函数/选择器**：
  - `hr_agent/web/workbench.html`：将 `#job-form` 与 `#template-form` 拆分为 `.dialog-header` / `.dialog-body` / `.dialog-footer-wrap`（含 `#job-error` 或 `#template-error` + `.dialog-footer`）。
  - `hr_agent/web/styles.css`：新增 `dialog[open]#job-dialog, dialog[open]#template-dialog { display: flex; flex-direction: column; overflow: hidden; padding: 0; }` 及 `#job-form, #template-form`、`.dialog-header`、`.dialog-body`、`.dialog-footer-wrap` 样式（注意仅作用于 `[open]` 态，不影响关闭隐藏）。
  - `hr_agent/web/workbench.js`：`closeEditor()` 改为异步调用 `openConfirm("放弃未保存的岗位修改？", "关闭后当前未保存的岗位信息与规则将丢失。", "放弃修改")`；第 347-348 行改为 `filtered ? "没有符合筛选条件的候选人。" : "还没有候选人。"`。
- **后端契约影响**：无。
- **测试断言要点**：
  - **既有测试需同步更新（不得删弱）**：
    - `tests/test_browser_workbench.py:774-776`：移除 `desktop.once("dialog", ...)` 原生 confirm 监听，改为点击「关闭」后断言 `#confirm-dialog` 可见并点击 `#confirm-ok` 确认关闭 `#job-dialog`。
    - `tests/test_browser_workbench.py:793`（已有 `route=needs_info` 筛选）：`filtered === true`，原断言「没有符合筛选条件的候选人。」继续通过。
  - 新增断言：在 `#job-dialog` 内滚动 `.dialog-body` 到底部，断言 `#dialog-title` 与 `#save-job` 的 `boundingBox()` 均仍在视口内；脏改点关闭后点 `#confirm-cancel` 保留弹窗、点 `#confirm-ok` 关闭；无筛选空岗位显示「还没有候选人。」。
- **风险点**：`#job-dialog` 监听 `cancel`（按 `Esc`）调用异步 `closeEditor()` 时，须先 `event.preventDefault()` 阻止浏览器立即关闭，且在 `#confirm-dialog` 已打开时禁止重入。
- **验收点**：
  - [ ] `#job-dialog` 与 `#template-dialog` 滚动内容时标题栏与底部保存栏始终固定可见。
  - [ ] 全工作台不再调用原生 `window.confirm`，脏改关闭采用统一 `<dialog>` 风格。
  - [ ] 无筛选零候选人岗位显示「还没有候选人。」，有筛选空结果仍显示「没有符合筛选条件的候选人。」。

---

### C 级：打磨项（7 条）

#### C1. 审计表对象类型中文化、操作者可读化与工程标识弱化
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.js:411`（`候选人 ID 4`）、`470`（顶部摘要栏 `评估器版本 · ...`）、`715-717`（纯数字 `actorId`、英文 `objectType`）。
- **目标行为**：审计表「动作」列将 `objectType` 映射为中文（`job`→「岗位」、`application`→「投递」、`candidate`→「候选人」、`job_rule_template`→「规则模板」、`data_erasure_request`→「数据清理申请」、`communication_thread`→「邮件会话」、`outbound_action`→「外联邮件」、`agent_task`→「后台任务」、`auth_session`→「登录会话」），补全 `auditNames` 中模板/会话动作词；操作者列渲染「HR #ID」或「系统」；详情头将「候选人 ID X」弱化为次级编号「编号 #X」（与联系邮箱并列）；`评估器版本` 移出顶部摘要行放至评估区底部静默小字 `.eval-footnote`。
- **改动文件与函数/选择器**：
  - `hr_agent/web/workbench.js`：新增 `auditObjectTypes` 并补全 `auditNames`；更新 `loadAudit()`（第 715-718 行）、`selectCandidate()`（第 411 行）、`renderEvaluation()`（第 470 行移至评估区底部 `.eval-footnote`）。
  - `hr_agent/web/styles.css`：新增 `.eval-footnote { margin: 0; font-size: var(--text-xs); color: var(--text-muted); font-variant-numeric: tabular-nums; }`。
- **后端契约影响**：无。
- **测试断言要点**：
  - **既有测试需同步更新（不得删弱）**：
    - `tests/test_browser_workbench.py:1034`：原 `re.compile(r"· job #\d+$")` 同步更新为 `re.compile(r"· 岗位 #\d+$")`，并新增断言 `#audit-panel` 不含原始英文 `· job #` / `· application #`。
    - `tests/test_browser_workbench.py:846`：`评估器版本 · ` 仍可见（底部静默注脚），无需删改。
  - 新增断言：审计表操作者列显示 `HR #\d+`（或 `系统`），非裸纯数字；详情头不再出现「候选人 ID 」。
- **风险点**：若后端未来新增未映射的 `objectType`，须保留 `auditObjectTypes[entry.objectType] || entry.objectType` 兜底，不出现 `undefined`。
- **验收点**：
  - [ ] 审计表动作列展示中文对象类型（「岗位 #1」「投递 #4」），操作者列展示「HR #1 / 系统」。
  - [ ] `评估器版本` 移出评估顶部摘要行至底部静默注脚，详情头不再裸露「候选人 ID」。

#### C2. 对齐 `docs/frontend-reference.md` 两处规范漂移
- **现状核对（`d4d1234`）**：`hr_agent/web/styles.css:249-250,266-267` 残留 `overflow-x: hidden; overflow-x: clip;`；`styles.css:1314` `.status-pill` 为 `border: 1px solid transparent;`。
- **目标行为**：移除 `html` 与 `body` 的 `overflow-x: hidden/clip` 靠真实网格/弹性布局兜底防溢出；为 `.status-pill` 补回 `--tone-border` 实色 1px 细边框（info/success/warning/danger 四元组）。
- **改动文件与函数/选择器**：
  - `hr_agent/web/styles.css`：删除第 249-250 与 266-267 行 `overflow-x` 声明；修改第 1304-1340 行 `.status-pill` 增加 `--tone-border: var(--info-border); border: 1px solid var(--tone-border);` 并在 `success`/`warning`/`danger` 变体分别赋 `--success-border`/`--warning-border`/`--danger-border`。
- **后端契约影响**：无。
- **测试断言要点**：
  - 既有测试：`assert_no_horizontal_overflow` 与 `assert_triple_encoded_pills` 变得更真实严格。
  - 新增断言：校验 `getComputedStyle(document.documentElement).overflowX === "visible"`、`getComputedStyle(document.body).overflowX === "visible"`；校验可见 `.status-pill` 的 `borderTopColor !== "rgba(0, 0, 0, 0)"`。
- **风险点**：移除 `overflow-x: clip` 后若存在隐藏的超宽元素会立刻暴露为横向溢出；须在 390×844 下全屏复验每块面板与弹窗。
- **验收点**：
  - [ ] `html` 与 `body` 不再声明 `overflow-x: hidden/clip`，390×844 全状态实测 `scrollWidth <= clientWidth`。
  - [ ] 所有 `.status-pill` 呈现 1px 语义细边框（含 `forced-colors` 辨识度）。

#### C3. 移动端（390px）消除未连接态垂直留白 + 「退出登录」移入 `.masthead` 右侧
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.html:12-27,44` `#logout` 在侧栏；`hr_agent/web/styles.css:681-687,2105-2114` 移动端未重置 `.workspace` `min-height` 与 `align-content`。
- **目标行为**：`@media (max-width: 768px)` 下设 `.workspace { align-content: start; min-height: auto; }` 彻底消除未连接态 160px 死白；将 `#logout` 移入 `.masthead` 右侧 `.masthead-right`（与 B7 `#org-indicator` 并排，采用小号 `.ghost.btn-sm`），把手机首屏还给业务内容。
- **改动文件与函数/选择器**：
  - `hr_agent/web/workbench.html`：将 `<button type="button" id="logout" class="ghost btn-sm" hidden>退出登录</button>` 从 `<aside class="sidebar">` 移入 `<header class="masthead"><div class="masthead-right">`。
  - `hr_agent/web/styles.css`：新增 `.masthead-right` 样式；`@media (max-width: 768px)` 下 `.workspace` 增 `align-content: start; min-height: auto;` 并适度收紧 `.masthead` 间距（在 `<= 420px` 隐藏或紧凑显示 `.masthead-label` 以防 390px 顶栏拥挤溢出）。
- **后端契约影响**：无。
- **测试断言要点**：
  - 既有测试：`test_browser_workbench.py:207,225,381` 均通过 `#logout` ID 定位，完全兼容。
  - 新增断言：390×844 未连接态下 `#main` 顶部与 `.sidebar` 底部间距 `<= 32px`；已连接态 `#logout` 位于 `<header class="masthead">` 内且 390px 顶栏无横向溢出。
- **风险点**：390px 下顶栏同时放 `HR Agent`、`组织 #N`、`退出登录` 时须确保 `white-space: nowrap` 与总宽 `<= 390px`（超窄屏 `<= 480px` 隐藏次要 `.masthead-label`「招聘工作台」释放约 76px 空间）。
- **验收点**：
  - [ ] 390×844 未连接态「岗位」与「请连接工作台」之间不再出现大段垂直留白。
  - [ ] 登录后「退出登录」位于顶栏右侧轻量展示，不再占据手机首屏全宽。

#### C4. 删除 `#review-panel` 重复 `<h3>` + 将「关闭岗位」收进「岗位更多操作」底部危险区
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.html:196-199` `<summary>` 与内部 `<h3>` 同名「改分与复核」；`workbench.html:304-307` `#close-job-zone` 与 `#withdraw-zone` 在底部背靠背堆叠。
- **目标行为**：删去 `#review-panel` 内重复 `<h3>` 并用 `aria-label="改分与复核"` 保持表单可访问名称；移除页面底部独立 `#close-job-zone`，将 `#close-job` 移入 `.job-heading .action-menu` 底部带红色分隔线的危险项 `#close-job-action`（对齐 `docs/frontend-reference.md` 第 4 条）。
- **改动文件与函数/选择器**：
  - `hr_agent/web/workbench.html`：删除第 199 行 `<h3 id="review-title">改分与复核</h3>`，第 198 行改为 `<form id="review-form" aria-label="改分与复核">`；删除第 304-307 行 `#close-job-zone`；在第 79 行前（岗位 `.action-menu-panel` 底部）新增 `#close-job-action.action-menu-item.action-menu-danger` 含 `#close-job` 按钮与影响说明。
  - `hr_agent/web/workbench.js`：第 308 行改为 `byId("close-job-action").hidden = work.status === "closed";`。
  - `hr_agent/web/styles.css`：新增 `.action-menu-danger` 顶部分隔线（`border-top: 1px solid var(--danger-border);`）并确保 `.action-menu-item > button.danger` 保持危险红文字与 hover 淡红底。
- **后端契约影响**：无。
- **测试断言要点**：
  - **既有测试需同步更新（不得删弱）**：
    - `tests/test_browser_workbench.py:1025`：点击「关闭岗位」前须先点击 `岗位更多操作` 展开菜单（仍校验 `#reason-dialog` 影响说明、必填理由与关闭后状态）。
    - `tests/test_browser_workbench.py:935,980`：`get_by_role("form", name="改分与复核")` 因保留 `aria-label="改分与复核"` 而继续通过。
  - 新增断言：`#review-panel h3` 数量为 0；页面不再存在 `#close-job-zone`；已关闭岗位下 `#close-job-action` 隐藏。
- **风险点**：岗位关闭后，「岗位更多操作」里「新增草稿」（禁用）、「生成投递链接」（隐藏）、「关闭岗位」（隐藏）可能仅剩禁用项；可同步在 `work.status === "closed"` 时给出明确状态提示或保持禁用「新增草稿」可见。
- **验收点**：
  - [ ] 展开「改分与复核」不再出现重复标题。
  - [ ] 「关闭岗位」收进「岗位更多操作」菜单底部危险分组，底部不再出现双红色危险条背靠背堆叠。

#### C5. 侧栏岗位列表区分状态（草稿 / 招聘中 / 已关闭）
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.js:262-266` 仅渲染 `item.title`；后端 `hr_agent/jobs.py:310-318` 已返回 `item.status`。
- **目标行为**：在侧栏岗位项右侧为 `draft` 显示「草稿」、为 `closed` 显示「已关闭」紧凑状态标（`open` 保持留白清爽），一眼区分多岗位状态。
- **改动文件与函数/选择器**：
  - `hr_agent/web/workbench.js`：`loadJobs()`（第 262-266 行）构建按钮内容：`<span class="job-nav-title">` + 当 `item.status === "draft" || item.status === "closed"` 时附加 `<span class="job-nav-status" data-status="...">`。
  - `hr_agent/web/styles.css`：`.job-list button` 改为 `justify-content: space-between; align-items: center; gap: var(--space-2);`；新增 `.job-nav-title` 与 `.job-nav-status`（草稿中性浅灰底，已关闭浅红底红字）。
- **后端契约影响**：无。
- **测试断言要点**：
  - **既有测试需同步更新（不得删弱）**：
    - `tests/test_browser_workbench.py:702`：`切岗验收` 为草稿岗位，原 `get_by_role("button", name="切岗验收", exact=True)` 因按钮内包含可访问文本「草稿」须同步更新为 `name=re.compile(r"^切岗验收.*草稿$")`（同时强化了草稿状态断言！）；第 1018 行 `工作台验收岗位` 为 `open` 态不受影响。
  - 新增断言：草稿岗显示「草稿」、发布后「草稿」消失、关闭后显示「已关闭」。
- **风险点**：长岗位标题需靠 `.job-nav-title { min-width: 0; overflow-wrap: anywhere; }` 与 `.job-nav-status { flex: none; }` 防止状态词被挤换行。
- **验收点**：
  - [ ] 侧栏一眼可区分「草稿」「招聘中（清爽留白）」「已关闭」三态岗位。

#### C6. 公开投递页监听 `hashchange` + 回执页 `processing` 自动短时轮询
- **现状核对（`d4d1234`）**：`hr_agent/web/apply.js:3-4` `const token` 仅首载读一次；`apply.js:102-115,143` 回执 `processing` 不会自动刷新。
- **目标行为**：
  1. 将 `token` 改为 `let`，监听 `window` `hashchange`：当未提交回执且新 hash 带有效 `invite` 时更新 `token`、清理 hash、重置加载态并重跑 `initialize()`；
  2. 提交后若 `check()` 返回 `status === "processing"`，自动发起有界指数退避轮询（最多 5 次：1s / 2s / 3s / 5s / 5s），变为 `received` 或 `unable_to_process` 时自动停止，标签页隐藏或 `pagehide` 暂停/清理，手动点击「查询状态」立即重置计时器避免并发请求。
- **改动文件与函数/选择器**：
  - `hr_agent/web/apply.js`：抽离 `readInviteFromHash()`，添加 `hashchange`、`visibilitychange`、`pagehide` 监听与 `scheduleReceiptPoll()` / `stopReceiptPoll()`；更新 `initialize()` 与 `check()`。
- **后端契约影响**：无。
- **测试断言要点**：
  - 既有测试：`test_browser_workbench.py:510-513,1090-1103` 完全兼容。
  - 新增断言：① 打开无 `#invite=` 的 `/apply/<key>` 看到报错，再在同页设置 `location.hash = "#invite=..."` 后自动加载岗位信息与表单；② 投递后在后台执行 `intake.process_batch` 且**不点**「查询状态」，等待自动轮询将回执状态更新为「申请已接收。」。
- **风险点**：防止 `initialize()` 并发重入（加递增序号 `initStamp`），以及 `check()` 手动点击与定时器竞态（点击时先 `clearTimeout`）。
- **验收点**：
  - [ ] 误点无 hash 链接报错后，在同标签页粘贴带 `#invite=` 完整链接可自动恢复加载。
  - [ ] 投递回执处于「简历处理中。」时会自动短时轮询刷新为「申请已接收。」。

#### C7. 统一 `#template-manager` 折叠区样式间距 + `#template-dialog` 补 `.field-group`
- **现状核对（`d4d1234`）**：`hr_agent/web/workbench.html:376-380` `#template-manager` 缺 `.workbench-detail` 且按钮紧贴空态文字；`workbench.html:413-416` `#template-name`/`#template-description` 缺 `.field-group`。
- **目标行为**：给 `#template-manager` 补 `class="workbench-detail"` 与内部工具栏间距；给 `#template-dialog` 内名称、说明输入项包 `.field-group` 与页面其余表单视觉统一。
- **改动文件与函数/选择器**：
  - `hr_agent/web/workbench.html`：第 376 行 `<details id="template-manager" class="workbench-detail">`，将 `#new-template` 包入 `<div class="actions template-manager-actions">`；第 413-416 行用 `.field-group` 分别包裹 `#template-name` 与 `#template-description`。
  - `hr_agent/web/styles.css`：新增 `.template-manager-actions { margin-bottom: var(--space-3); }`。
- **后端契约影响**：无。
- **测试断言要点**：
  - 既有测试：完全兼容（含 `assert_explicit_label_associations`）。
  - 新增断言：`#template-manager` 具备 `workbench-detail` class；`#template-name` 与 `#template-description` 位于 `.field-group` 内；390×844 无溢出。
- **风险点**：无。
- **验收点**：
  - [ ] 「规则模板管理」折叠区样式与其他 `.workbench-detail` 完全统一，按钮与列表间距清晰。
  - [ ] 模板弹窗内所有字段统一使用 `.field-group` 排布。

---

## 五、既有测试同步更新清单（防止回归误杀，严禁删弱）

以下为 `d4d1234` 既有测试中，因默认值/文案/菜单收口/交互改进需同步更新断言的**完整精确清单**（未列出的其余 160+ 条后端与浏览器测试均零改动）：

| 批次 | 测试文件与行号 | 原断言/步骤 | 同步更新方式（等价或更强） | 原因 |
| --- | --- | --- | --- | --- |
| Batch 1 | `tests/test_browser_workbench.py:270-279` | 点击 `#template-add-dimension` 后只填 `weight`（`"0.5"` / `"1"`） | 补填新增维度名称与评分依据，权重改为 `"50"` / `"100"`，并断言后端收到 `weight == 1` | B2 百分比输入 + 新增维度留空 |
| Batch 1 | `tests/test_browser_workbench.py:547` | 断言 `#status` 含 `"疑重文件 0 份"` | 断言 `#status` 含 `"简历处理完成"`、`data-tone="success"` 且不含 `"失败"`/`"疑重"` | A5 省略 0 值噪声文案 |
| Batch 1 | `tests/test_browser_workbench.py:551` | 断言 `("Sam", "")`（批量上传不回填邮箱） | 更新为 `("Sam", "sam@example.invalid")`，并额外断言无邮箱上传候选人仍为 `""` | B4 批量上传邮箱预填 |
| Batch 1 | `tests/test_browser_workbench.py:632` | 断言 `"筛选失败 1 份，暂停 1 份，取消 1 份"` | 断言新分阶段文案含 3 项计数与重评引导，且 `data-tone="warning"` + 告警色样式 | A5 告警色与文案拆清 |
| Batch 1 | `tests/test_browser_workbench.py:647` | 404 降级断言 `"疑重文件"` | 断言包含 `"简历处理完成"` 且（Batch 2 补上）`"自动筛选状态暂不可用"` | A5 + B6 |
| Batch 1 | `tests/test_browser_workbench.py:739,745` | `维度权重` 填 `"0.5"` | 改为 `"50"`，并断言后端 POST 权重为 `0.5` | B2 百分比输入 |
| Batch 1 | `tests/test_browser_workbench.py:766` | 生成投递链接后直接点「新增草稿」 | 先点「岗位更多操作」展开菜单，再点「新增草稿」 | B5 菜单点击后自动收起 |
| Batch 2 | `tests/test_browser_workbench.py:702` | `get_by_role("button", name="切岗验收", exact=True)` | 改为 `name=re.compile(r"^切岗验收.*草稿$")` | C5 侧栏草稿状态标签 |
| Batch 2 | `tests/test_browser_workbench.py:774-776` | `desktop.once("dialog", ...)` 接原生 `window.confirm` | 点击「关闭」后在 `#confirm-dialog` 内点 `#confirm-ok` 关闭 | B10 自定义确认弹窗 |
| Batch 2 | `tests/test_browser_workbench.py:898-905` | 展开「派发进度」后再点「查询任务状态」触发 `times=1` 拦截 | 展开「派发进度」即断言 `fixture_task_error` 自动展示，再测手动刷新按钮 | B8 展开自动加载 |
| Batch 2 | `tests/test_browser_workbench.py:1025` | 直接点底部「关闭岗位」 | 先点「岗位更多操作」展开菜单，再点底部危险区「关闭岗位」 | C4 关闭岗位收进菜单 |
| Batch 2 | `tests/test_browser_workbench.py:1034` | 断言 `· job #\d+$` | 改为 `· 岗位 #\d+$`，并断言不含原始英文 `job #` / `application #` | C1 审计对象中文化 |

---

## 六、分批实施建议与触碰文件

| 批次 | 负责方 / 顺序 | 覆盖条目 | 预计触碰文件 | 独立提交与依赖 |
| --- | --- | --- | --- | --- |
| **Batch 0** | Codex（先合入） | **B4（后端）** | `hr_agent/hr_review.py`、`docs/architecture/api-contracts.md`、`tests/test_p1_2.py` | **独立提交**，纯增量只读字段 `resumeEmail`，不改前端与迁移；完成后解锁 Batch 1 的 B4 前端联调 |
| **Batch 1** | 前端实施（主干高优） | **A1–A5 + B1–B5**（共 10 条，含共享 `#confirm-dialog` 骨架） | `hr_agent/web/workbench.html`、`hr_agent/web/workbench.js`、`hr_agent/web/styles.css`、`tests/test_browser_workbench.py` | 依赖 Batch 0（B4 邮箱预填）；先解决全部 5 条 A 级硬伤与最高频建岗/详情/分享摩擦 |
| **Batch 2** | 前端实施（收口打磨） | **B6–B10 + C1–C7**（共 12 条） | `hr_agent/web/workbench.html`、`hr_agent/web/workbench.js`、`hr_agent/web/client.js`、`hr_agent/web/styles.css`、`hr_agent/web/apply.js`、`tests/test_browser_workbench.py` | 基于 Batch 1（复用 `#confirm-dialog` 落地 B10；B7 与 C3 同步改 `.masthead-right` 零冲突） |

---

## 七、验收方式（命令门禁 + 双视口截图复验）

### 7.1 本地全量自动化门禁（每批合入前必跑）
1. 语法编译检查：
   ```powershell
   python -m compileall -q hr_agent tests
   ```
2. 全量测试门禁（含真实 Chromium 浏览器测试）：
   ```powershell
   $env:HR_AGENT_TEST_DSN = "<postgres-test-dsn>"
   $env:HR_AGENT_RUN_BROWSER = "1"
   python -m pytest -q -rs --strict-markers
   ```
   - **通过标准**：`≥ 178 passed / 0 failed / 0 skipped`（Batch 0、1、2 依次递增）。
   - Batch 0 专项快速验证：`python -m pytest -q -rs --strict-markers tests/test_p1_2.py tests/test_hr_review.py tests/test_erasure.py`。
3. 基准脚本复核（具备并发库环境时）：`python scripts/verify_local.py`。

### 7.2 桌面 1440×900 与移动端 390×844 双视口截图复验
按与基线审查同等的本地全栈环境启动服务，采集修复后双视口截图，与基线目录 `C:\Users\mueisya\AppData\Local\Temp\miaomiao-hr-agent\ux-walkthrough\` 逐屏核对：

| 对比项 | 基线参照截图（修复前） | 修复后必核对要点（1440×900 & 390×844） |
| --- | --- | --- |
| **A1** | `03-create-job-dialog-desktop.png`、`15-candidate-list-detail-desktop.png` | 新建岗不改高级设置直接命中技能列表简历进入「资料齐备·待决定」；展开高级匹配规则可见默认「按关键词（推荐）」及三种模式说明 |
| **A2** | `15-candidate-list-detail-desktop.png`、`18-mail-audit-merge-panels-desktop.png` | 页面滚至「面试决定」留空点「暂缓考虑」，顶部 sticky 红色报错条完整停留在视口顶部且不透底字，同时文本框下方显示红字就地报错 |
| **A3** | `15-candidate-list-detail-desktop.png`、`14-pipeline-complete-390.png`、`15-candidate-list-detail-390.png` | 桌面双栏左列与 390px 手机队列筛选区折行完整展示全部 4 枚芯片（「硬条件/冲突待核实」及计数完全可见、无截断） |
| **A4** | `14-pipeline-failed-paused-desktop.png`、`15-candidate-list-detail-390.png` | 桌面切换候选人列表零骨架屏闪烁、网络请求不含列表/计数重拉；390px 点击候选人自动滚动至详情页首部 |
| **A5** | `14-pipeline-failed-paused-desktop.png` | 自动筛选失败/暂停横幅呈现醒目琥珀告警色（非灰蓝 info），文案分清解析与筛选、无 `0 份` 噪音且含重评引导 |
| **B1–B10 + C1–C7** | `01`/`02`/`03`/`04`/`05`/`06`/`07`/`08`/`09`/`12`/`18`/`19` 系列 | 空组织主区 CTA（B1）、百分比权重与均分按钮（B2）、另存预览与自定义确认框（B3/B10）、详情总分/推荐跳转/上传邮箱预填（B4）、复制链接与菜单自动关闭（B5）、草稿禁推荐与阶段播报（B6）、顶栏组织 ID 与退出按钮（B7/C3）、已审批徽章与自动加载派发进度（B8）、无通栏次级按钮（B9）、审计中文与实色 pill 边框（C1/C2）、关闭岗位进菜单与侧栏状态标（C4/C5）、投递回执自动轮询与模板折叠统一样式（C6/C7），且 390×844 全屏 `scrollWidth <= clientWidth` |

---

## 八、主要风险提示汇总

1. **B4 邮箱预填的跨岗位与擦除合规风险**：`resumeEmail` 必须严格沿 `(org_id, job_id, application_id)` → `application_resumes` → 最新 `complete` 解析记录读取，绝不可跨岗位或经 `canonical_candidate_id` 合并档案拼凑；`erasure_started_at IS NOT NULL` 时必须无条件返 `None` 且不读盘。
2. **A1 旧数据静默漂移风险**：仅对新建硬性条件行默认 `token`，加载既有岗位/模板行必须沿用 `existing.matchMode || "exact"`，以免编辑历史岗位时无意改变既定匹配语义。
3. **B2 百分比换算与测试耦合风险**：必须确保 `0..100` 到 `0..1` 双向转换与浮点容差一致，并同步更新 `test_browser_workbench.py` 中的权重输入值，同时断言后端收到的仍是小数。
4. **C2 移除 `html/body` `overflow-x: clip` 暴露隐性溢出风险**：此前被裁切掩盖的超宽元素会在 390×844 立刻暴露，Batch 2 必须对全状态跑 `assert_no_horizontal_overflow` 并修净真正溢出的子容器（尤其是顶栏 `.masthead`、`.invite-input-row`、长 URL/长邮箱与弹窗）。
5. **B5/B8/B10/C4/C5 对既有浏览器测试交互路径的联动影响**：菜单自动收起、关闭岗位迁入菜单、派发进度展开即发请求、`window.confirm` 改自定义 `<dialog>`、草稿岗显「草稿」标均会改变既有测试的点击顺序或选择器（已全部列在第五节），实施时务必同步更新对应测试步骤并保持断言强度只增不减。
