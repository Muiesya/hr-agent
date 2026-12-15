# HR Agent 工作台交互精简方案

> 范围：**仅做交互精简**（减步骤、去手输/手选 ID、术语业务化、工程规则收进高级设置）。不做 LLM 能力、网关改造、数据库不可变策略变更或视觉主题重做。基线：`141 passed / 0 skipped`。

## 一、目标与可量化验收

**一句话目标**：把 HR 在工作台的高频动作从“理解内部状态机并跨多表单填 ID/填两遍理由”压缩为“看证据即 1 步决策”，在不放松任何审计、幂等与权限底线的前提下显著降低心智负担。

- **主决策步数**：推进/暂缓/不合适由 **6 步（2 套表单 + 填 2 次理由 + 手选 `reviewId`）→ 1 步点击**，主界面默认不出现 `reviewId` 选择框。
- **去数字 ID**：90%+ 主路径无数字 ID 输入框——连接工作台、推进决策、合并疑重、发首联邮件、查看证据 5 大主路径 **0 个手输数字 ID 框**（`#connect-org` 退居折叠兜底，`#merge-source/#merge-target` 改下拉选候选人）。
- **免盲点刷新**：上传简历（`POST /jobs/{jobId}/imports`）与发起评估（`POST /applications/{id}/evaluations`）后自动轮询并刷新队列/详情，无需手动盲点「刷新」。
- **可执行验收**：
  1. 浏览器断言（`tests/test_browser_workbench.py`）：`expect(page.locator("#decision-review-id")).to_be_hidden()`、`expect(page.locator("#merge-form input[inputmode='numeric']")).to_have_count(0)`、主路径无英文原始值（`resume`/`source_text`/`hr_review`）；继续保留 `assert_triple_encoded_pills`、`assert_explicit_label_associations`、`assert_design_tokens_and_a11y_landmarks`、`assert_no_horizontal_overflow`、XSS 字面量与 `monitor_browser` 零报错检查。
  2. 全量门禁：`HR_AGENT_RUN_BROWSER=1 python -m pytest -q -rs --strict-markers` 结果 **≥ 141 passed / 0 failed / 0 skipped**。

## 二、主路径前后对比

| 场景 | 现在 HR 要做什么（现状） | 精简后做什么（目标） | 谁改 |
| --- | --- | --- | --- |
| 连接工作台 | 手填「组织 ID」+「HR 访问凭证」→ 连接（2 项） | 仅粘贴凭证，前端解码 `org_id` 自动连接（折叠区保留手动切换） | P0 前端 |
| 上传简历 | 选文件 → 点上传 → 看提示 → 反复盲点「刷新」等列表出现 | 选文件 → 点上传 → 自动轮询 `GET /imports/{batchId}` 完成后自动刷新队列 | P0 前端；P2 后端自动触发评估 |
| 看候选人 | 区分「HR 审核 / 人工复核」筛选 → 点候选人看评估 | 按业务队列「待决定 / 待补材料 / 硬条件待核实」筛选 → 看结论与依据 | P0 前端 |
| 决策（推进/暂缓/不合适） | 先填「评估复核」表单写理由保存 → 再到「招聘决定」下拉选刚生成的 `reviewId` → 选下一步 → 再写一遍理由 → 点「保存决定」（6 步） | 直接点「推进到面试 / 暂缓考虑 / 不合适」主按钮（1 步）；改分/退回重核收进二级折叠区 | P0 前端串联；P1 后端原子化 |
| 查看证据 | 点「查看证据 {id}」→ 抽屉显示 `resume`/`source_text`/原始 JSON `locator` | 点「查看依据」→ 高亮原文 + 人话来源/位置 + 一键下载原件（JSON 折叠） | P0 前端 |
| 补信息 / 邮件 | 手选发件账号 → 点「打开会话」→ 写邮箱和正文保存草稿 → 点「批准此版本」→ 点「查询任务状态」刷新（5 步） | 单账号自动选中；点「发补问邮件」自动代开会话，填正文后「确认并发送」；P1 自动预填收件邮箱 | P0 前端；P1 后端补 `contactEmail` |
| 合并疑重 | 展开合并面板 → 抄写并手输「源候选人 ID」「目标候选人 ID」→ 选结论写理由 | 从本岗位候选人下拉选择「重复档案 / 保留主档案」提交；P1 后端直出疑重配对清单 | P0 前端；P1 后端疑重接口 |
| 关闭岗位 | 底部危险区点「关闭岗位」→ 弹窗填理由确认（保留安全确认） | 保留弹窗与必填理由，收口至岗位操作菜单危险区，文案明确影响范围 | P0 前端 |
| 新建岗位 | 同屏填标题/JD/人数/薪资 + 显露「正面匹配词/反面排除词/整段·词项·上下文匹配」+ 手算多维度小数权重和=1 | 默认只填标题/JD/人数/必备要求；匹配词/排除词/匹配方式收进「高级筛选规则」折叠区，新增维度自动等权均分 | P0 前端 |

## 三、术语映射表（展示层替换，后端契约枚举不变）

> **契约原则**：API 与数据库枚举值（`route`：`hr_review`/`needs_info`/`manual_review`；`decision`：`advance`/`hold`/`close`；`review.decision`：`confirm`/`revise`/`reject`；`matchMode`：`exact`/`token`/`context`；`status` 等）**全部保持不变**，仅改前端展示文案。

| 现在界面词 | 改成什么 | 理由（≤1 行） |
| --- | --- | --- |
| `HR 审核`（`hr_review`） | `资料齐备·待决定` | 与「人工复核」区分，明确可直接推进或淘汰 |
| `人工复核`（`manual_review`） | `硬条件/冲突待核实` | 点明需要 HR 核实硬条件不满足或材料冲突 |
| `待补充信息`（`needs_info`） | `待补材料` | 与前两类队列平行，简洁直白 |
| `评估复核`（主表单） | `改分与复核`（折叠区） | 日常不必先复核再决定，异常时才展开 |
| `确认 / 修订 / 驳回` | `认可评估（隐式）/ 改分 / 退回重核` | 避免与招聘决定「推进/结束」混淆 |
| `招聘决定：推进 / 暂缓 / 结束` | `面试决定：推进到面试 / 暂缓考虑 / 不合适` | 贴合 HR 真实招聘动作，替代抽象「结束」 |
| `正面匹配词` | `命中关键词`（高级设置） | 消除算法腔，默认由必备要求自动带入 |
| `反面排除词` | `排除关键词`（高级设置） | 直观表达排除条件 |
| `整段匹配 / 词项匹配 / 上下文匹配` | `完全一致 / 按关键词 / 按语境`（高级设置） | 业务化表达，隐藏底层匹配算法名 |
| `源候选人 ID / 目标候选人 ID` | `重复档案（待归并）/ 保留主档案` | 消除数据库主键术语，改用候选人选择器 |
| `代录撤回` | `标记候选人已撤回` | 直白说明 HR 替候选人登记退出 |
| `覆盖当前分流` | `手动调整队列` | 去掉内部「分流」状态机词 |
| `此条件未配置确定性规则。` | `未配置自动匹配词，请结合简历人工判断。` | 去掉「确定性规则」工程术语 |
| `来源 · resume / response / review` | `来源 · 简历原文 / 候选人回复 / HR 核实` | 消灭英文枚举裸露（`workbench.js:498`） |
| `可信度 · source_text / candidate_statement / hr_verified` | `依据类型 · 简历摘录 / 候选人自述 / HR 已核实` | 消灭英文枚举裸露（`workbench.js:499`） |
| `定位 · {"paragraph":...}` | `位置 · 第 X 段 / 第 X 页`（JSON 折叠） | 消灭原始 JSON 展示（`workbench.js:500`） |
| `打开会话` / `关联任务 ID` | `开始邮件沟通` / `派发进度`（详情折叠） | 去掉线程与后台任务内部概念 |

## 四、默认行为变化清单与不可放松底线

| 能力 | 默认行为变化 | 仍强制填理由的时机 | 写入审计（`audit_logs.action`） | 违反时错误码 |
| --- | --- | --- | --- | --- |
| 主决策隐式复核 | 评估 `complete` 后视为认可当前评估；点击推进/暂缓/不合适时，无有效复核则自动提交 `confirm` 复核再提交决定（P0 前端串联，P1 后端单事务） | 「暂缓考虑（`hold`）」「不合适（`close`）」「改分（`revise`）」「退回重核（`reject`）」**强制**填理由；仅推进提供选填备注，留空填默认规范句满足 DB `CHECK (btrim(reason) <> '')`（**已确认 1**） | `evaluation_review` + `application_decision` | `409 manual_review_required`、`409 invalid_transition`、`409 stale_version`、`409 idempotency_conflict`、`404 resource_not_found` |
| 上传/重评自动轮询 | 提交 `POST /imports` 或 `POST /evaluations` 后按退避间隔轮询 `GET /imports/{batchId}` / `GET /evaluations/{runId}` 至终态并自动刷新 | 无（只读轮询） | 无新增审计 | 遇 `401 authentication_required` / `404 resource_not_found` 立即停轮询 |
| 手填组织 ID 连接 | 保留手填组织 ID，不解析凭证中的 `org_id`（**已确认 2**） | 无 | 无 | 服务端照常验签，非法返回 `401 authentication_required`，跨组织返回 `404 resource_not_found` |
| 邮件单账号与自动开会话 | 仅 1 个活跃发件账号时自动选中隐藏下拉；首次发补问自动先调 `POST /threads` 再写草稿；保留显式「批准并发送」审批步 | 驳回草稿（`denied`）、人工接管（`takeovers`）、任务暂停/恢复/取消（`transitions`）仍强制填理由 | `outbound_approval`、`thread_takeover`、`agent_task_transition` | `409 approval_already_recorded`、`409 invalid_transition`、`409 stale_version`、`409 idempotency_conflict` |
| 建岗高级规则与自动均权 | 匹配词/排除词/匹配方式默认折叠；增减评分维度自动按等权均分（合计 100%），高级区仍可手工微调 | 关闭岗位（`closures`）仍强制填理由 | `job_created`、`job_draft_created`、`job_published`、`job_closed` | `422 evaluation_config_required`、`409 stale_version`、`400 invalid_request` |

- **不可放松底线**：证据逐字引用与防伪造（`evaluation_rules.validate_model`）、所有 POST 强制 `Idempotency-Key` 与 `409 idempotency_conflict`、可变资源 `expectedVersion` 与 `409 stale_version`、岗位级 HR 授权隔离（越权 `404`）、`audit_logs` 全覆盖不可变、邮件人工审批硬门禁。
- **已确认项**：① **已确认 1**：仅推进（`advance`）可用默认规范理由，暂缓（`hold`）和不合适（`close`）必须手填；② **已确认 2**：不解析凭证中的 `org_id`，连接工作台继续手填组织 ID。

## 五、分阶段任务（按「HR 感知收益 ÷ 改动风险」排序）

### P0：纯前端精简（零后端契约改动、零数据库改动）
- **P0-1 主决策 1 步化（最高 ROI）**：改 `hr_agent/web/{workbench.html,workbench.js,styles.css}`、`tests/test_browser_workbench.py`。合并复核/决定双表单为主操作条（推进到面试/暂缓考虑/不合适），隐藏 `#decision-review-id`；当前 `runId` 尚无复核时自动串联 `POST /reviews(confirm)`（取新 `review.id` 与 `version + 1`）→ `POST /decisions`，已有非 `reject` 复核则自动绑定最新一条，若最新复核为 `reject` 则禁止静默覆盖并提示去复核区处理；「改分/退回重核」收入 `<details>` 折叠区。验收：主路径 1 步完成推进且 `#decision-review-id` 不可见。
- **P0-2 术语业务化 + 消灭数字 ID 输入 + 建岗高级设置折叠**：改 `hr_agent/web/{workbench.html,workbench.js,client.js,styles.css}`、`tests/test_browser_workbench.py`。落地第三节全部 17 项文案替换（含证据来源/依据类型/定位人话化）；登录自动解析 Token `org_id`（保留折叠手动兜底）；合并复核改为当前岗位候选人 `<select>` 下拉（消灭 `#merge-source/#merge-target` 数字输入框）；建岗弹窗将匹配词/排除词/匹配方式收进 `<details>` 高级规则，新增维度自动等权均分。验收：合并区 `input[inputmode="numeric"]` 数量为 0，证据抽屉无英文枚举。
- **P0-3 上传/评估自动轮询 + 邮件补问一步化**：改 `hr_agent/web/{workbench.html,workbench.js,styles.css}`、`tests/test_browser_workbench.py`。上传后轮询 `GET /jobs/{jobId}/imports/{batchId}` 至 `processed` 自动刷新候选人列表并提示疑重文件；点「重新评估」后轮询 `GET /applications/{id}/evaluations/{runId}` 至终态自动刷新；单发件账号自动选中，首次写补问草稿自动代调 `POST /threads`，任务诊断折叠入「派发进度」。验收：上传/重评无需手点「刷新」即展示结果，单账号无下拉框。
- **P0 不改什么**：不改任何 Python 代码、CSP 头（`hr_agent/web_views.py`）、API 契约与数据库。**回滚**：直接回退 `hr_agent/web/` 与 `tests/test_browser_workbench.py`，零数据兼容风险。

### P1：小后端增量改动（不改数据库表结构）
- **P1-1 决策接口支持省略 `reviewId`（单事务原子确认）**：改 `hr_agent/hr_api.py`、`hr_agent/hr_review.py`、`docs/architecture/api-contracts.md`、`tests/test_hr_review.py`。
  - **契约草案**：`POST /api/v1/organizations/{orgId}/applications/{applicationId}/decisions`；入参 `reviewId` 改为可选（`RESOURCE_ID | None = None`），新增可选 `confirmReviewReason: str | None`（1–2000 字）；省略 `reviewId` 时在同一事务内查当前 `runId` 最新复核——若最新为 `reject` 则不得自动覆盖（`advance` 仍返 `409 manual_review_required`），若存在非 `reject` 复核则直接复用，若尚无任何复核则自动插入 `evaluation_reviews(decision='confirm')` 并写 `evaluation_review` 审计，再插入 `application_decisions` 与 `application_decision` 审计，仅递增 1 次 `applications.revision`（避免 P0 双请求部分成功与版本跳号）。出参不变；错误码保持 `409 stale_version / manual_review_required / invalid_transition / idempotency_conflict`、`404 resource_not_found`。
  - **兼容策略**：显式传 `reviewId` 时请求指纹与逻辑 100% 保持原样（参考 `jobs_api.py:66-68`）。
- **P1-2 疑重候选人提示接口 + 申请详情补充 `contactEmail`**：改 `hr_agent/api.py`、`hr_agent/ingest.py`、`hr_agent/hr_review.py`、`docs/architecture/api-contracts.md`、`tests/test_ingest.py`、`tests/test_hr_review.py`。
  - **契约草案**：① 新增 `GET /api/v1/organizations/{orgId}/jobs/{jobId}/duplicate-candidates`（查询参数 `cursor?, limit?`），基于本岗位 `intake_files.error_code IN ('possible_duplicate','identity_conflict')` 且未归并记录返回 `{ items: [{ applicationId, sourceCandidateId, sourceName, reasonCode, suggestedTargets: [{ candidateId, displayName }] }], nextCursor }`，越权返回 `404 resource_not_found`；② `GET /jobs/{jobId}/applications/{applicationId}` 增量返回可选 `contactEmail: str | None`（仅取本岗位未擦除的表单联系邮箱，严守 `security-and-tenancy.md` 跨岗位隔离），供前端发邮件预填收件人。
  - **兼容策略**：纯新增只读接口与可选字段，不改旧字段、不改表结构。
- **P1 不改什么**：不新增 `database/migrations/`，不改 RLS 与运行时角色权限，不删改旧 API 字段。**回滚**：回退 P1 后端提交即可，前端对缺失新接口/字段做能力探测降级回 P0 行为。

### P2：后端能力扩展（可含新表/新状态，仅定目标与边界）
- **P2-1 上传/投递自动触发筛选流水线**：目标：上传或表单投递完成后由内嵌异步调度器自动衔接 `IntakeService.process_batch` → `ScreeningRunner.schedule/sweep`（无需手工跑 `python -m hr_agent.runtime --agent`），可选提供轻量轮询状态汇总。边界：严禁放宽对象摘要核对、并发锁与评估确定性规则。
- **P2-2 标准会话登录与岗位规则模板库**：目标：以短时会话 Cookie/SSO 替代手动粘贴 Bearer Token，并支持复用静态岗位条件模板（可含新表）。边界：仅做认证与静态模板，不做 LLM 拆解 JD。
- **P2 不改什么**：不改评估不可变快照、邮件审批门禁与 RLS。**回滚**：独立特性开关关闭，新增迁移只增不删。

## 六、自包含实现提示词（按 `docs/plan.md` 第四节格式）

### P0-1 提示词（前端 · Gemini）：主决策路径 1 步化与隐式复核串联
```markdown
你正在 `E:\实习简历\hr-agent` 仓库工作。请实现 **P0-1：主决策路径 1 步化**。
### 目标
将 `hr_agent/web/workbench.html` 与 `workbench.js` 中的「评估复核 + 招聘决定」双表单合并为 1 步主决策区，默认不暴露 `reviewId` 选择框，消除推进前必须先手填复核理由再手选复核 ID 的冗余步骤。
### 要改文件
1. `hr_agent/web/workbench.html`、`workbench.js`、`styles.css`：主决策区提供「推进到面试」「暂缓考虑」「不合适」操作；点击「推进到面试」「暂缓考虑」支持选填备注（留空填默认规范理由），点击「不合适」强制填写理由；提交时若当前 `runId` 最新复核为 `reject` 则不得静默覆盖（提示先重新确认或重评），若尚无复核则先调用 `POST /applications/{id}/reviews`（`decision: "confirm"`），再以 `expectedVersion: state.item.version + 1` 与新 `review.id` 调用 `POST /applications/{id}/decisions`（第二步失败先 `refreshCandidate()` 防止重试重复建复核）；将「改分 / 退回重核」移入 `<details>` 折叠面板，保留原改分与证据选择逻辑。
2. `tests/test_browser_workbench.py`：更新 `test_browser_governed_workbench_flow` 决策步骤以覆盖 1 步推进及折叠区改分，并断言 `#decision-review-id` 不可见/不存在。
### 约束
零构建链（纯 HTML/CSS/ES Module）、严格遵守 `hr_agent/web_views.py` CSP（禁内联脚本/事件与外部资源）、严禁 `innerHTML`（统一用 `node()`/`textContent`）、不改任何后端接口或契约、不放松既有安全/a11y/溢出断言、不提交 commit。
### 验收命令
1. `python -m compileall -q hr_agent tests`
2. `HR_AGENT_RUN_BROWSER=1 python -m pytest -q -rs --strict-markers`（须 **0 failed / 0 skipped**，通过数 **≥ 141**）
### 报告要求
贴出每条验收命令的完整真实输出、修改文件清单与新增/更新的浏览器断言摘要。
```

### P0-2 提示词（前端 · Gemini）：术语业务化、消灭数字 ID 输入与建岗高级设置折叠
```markdown
你正在 `E:\实习简历\hr-agent` 仓库工作。请实现 **P0-2：术语业务化、消灭数字 ID 输入与建岗高级设置折叠**。
### 目标
用招聘业务语言替换工作台全部工程/英文术语（保持后端枚举值不变），消除连接工作台与合并疑重的数字 ID 手输框，并将建岗弹窗的匹配词/排除词/匹配方式收进高级设置折叠区。
### 要改文件
1. `hr_agent/web/workbench.html`、`workbench.js`、`client.js`、`styles.css`：按 `docs/interaction-simplification-plan.md` 第三节替换队列、决策、分流、撤回、证据抽屉（`sourceType`/`confidence`/JSON `locator` 人话化）文案；登录粘贴 Token 后从第一段 Base64URL JSON 解码 `org_id` 自动填充（保留折叠手动修改区）；合并复核将 `#merge-source`/`#merge-target` 改为当前岗位候选人 `<select>` 下拉；新建/编辑岗位弹窗把「命中关键词/排除关键词/匹配方式」收入 `<details>` 高级规则，新增评分维度时自动等权均分且保持总权重 100% 校验。
2. `tests/test_browser_workbench.py`：同步更新文案选择器，新增断言：合并面板无 `input[inputmode="numeric"]`、证据抽屉无英文 `resume`/`source_text`、展开高级规则仍可回显 `reject`/`matchMode`。
### 约束
零构建链、严格 CSP、严禁 `innerHTML`、不改任何后端契约与 API 枚举、不放松既有断言（保留 `assert_triple_encoded_pills`/`assert_explicit_label_associations`/`assert_no_horizontal_overflow` 与 XSS 断言）、不提交 commit。
### 验收命令
1. `python -m compileall -q hr_agent tests`
2. `HR_AGENT_RUN_BROWSER=1 python -m pytest -q -rs --strict-markers`（须 **0 failed / 0 skipped**，通过数 **≥ 141**）
### 报告要求
贴出完整验收输出、替换词对照核对结果与修改文件清单。
```

### P0-3 提示词（前端 · Gemini）：上传/评估自动轮询与邮件补问一步化
```markdown
你正在 `E:\实习简历\hr-agent` 仓库工作。请实现 **P0-3：上传/评估自动轮询与邮件补问一步化**。
### 目标
消除上传简历与发起评估后的“盲点刷新”，并压缩邮件补问的前置操作（单发件账号自动选中、首次发信自动代开会话、任务诊断折叠）。
### 要改文件
1. `hr_agent/web/workbench.html`、`workbench.js`、`styles.css`：提交 `POST /jobs/{jobId}/imports` 后轮询 `GET /jobs/{jobId}/imports/{batchId}`（设上限与切换岗位取消令牌，遇 401/404 即停），`processed` 时自动刷新候选人列表并汇总疑重告警；点「发起评估」后轮询 `GET /applications/{id}/evaluations/{runId}` 至 `complete`/`failed` 自动刷新详情；发件账号仅 1 个时隐藏下拉自动选中，无会话时在补问区直接填正文提交由前端先 `POST /threads` 再 `POST /outbound-actions`（保留显式「批准此版本」/「驳回此版本」审批闸门）；将 `taskPanel` 折叠进「派发进度」。
2. `tests/test_browser_workbench.py`：保留审批/驳回/任务暂停恢复取消全覆盖，新增轮询自动刷新与单账号自动选中验证。
### 约束
零构建链、严格 CSP、严禁 `innerHTML`、不改任何后端契约、不得绕过邮件人工审批、不放松既有断言、不提交 commit。
### 验收命令
1. `python -m compileall -q hr_agent tests`
2. `HR_AGENT_RUN_BROWSER=1 python -m pytest -q -rs --strict-markers`（须 **0 failed / 0 skipped**，通过数 **≥ 141**）
### 报告要求
贴出完整验收输出、轮询取消与异常处理说明及修改文件清单。
```

### P1-1 提示词（后端 · Codex）：决策接口支持原子隐式确认复核
```markdown
你正在 `E:\实习简历\hr-agent` 仓库工作。请实现 **P1-1：决策接口支持可选 `reviewId`（原子隐式确认复核）**。
### 目标
让 `POST /api/v1/organizations/{orgId}/applications/{applicationId}/decisions` 在省略 `reviewId` 时于单事务内自动复用或创建 `confirm` 复核并完成招聘决定，消除前端双 POST 部分成功风险，同时 100% 兼容显式传 `reviewId` 的调用方。
### 要改文件
1. `hr_agent/hr_api.py`：`DecisionRequest.review_id` 改为 `RESOURCE_ID | None = None`，新增可选 `confirm_review_reason: str | None = Field(alias="confirmReviewReason", default=None, min_length=1, max_length=2000)`。
2. `hr_agent/hr_review.py`：`create_decision()` 在 `reviewId is None` 时，先查当前 `runId` 最新复核：若为 `reject` 则不得自动覆盖（`advance` 仍返 `409 manual_review_required`），若为非 `reject` 则直接复用，若尚无复核则在同事务插入 `evaluation_reviews(decision='confirm')` 并写 `evaluation_review` 审计，再插入 `application_decisions` 并写 `application_decision` 审计，仅递增 1 次 `applications.revision`；显式传 `reviewId` 时指纹（参照 `jobs_api.py:66-68` 剥离默认可选键）与既有逻辑完全不变。
3. `docs/architecture/api-contracts.md`、`tests/test_hr_review.py`：更新契约；新增省略 `reviewId` 一次推进、已有 `reject` 仍返 `409 manual_review_required`、同键重放与 `409 idempotency_conflict` 测试。
### 约束
不修改数据库表结构与迁移文件，不放松岗位授权、`expectedVersion`、幂等与不可变审计；不改前端文件，不提交 commit。
### 验收命令
1. `python -m compileall -q hr_agent tests`
2. `python -m pytest -q -rs --strict-markers tests/test_hr_review.py tests/test_mvp_flow.py`（全量测试条件允许时一并运行，0 failed / 0 skipped）
### 报告要求
贴出完整验收输出、变更接口契约与兼容性验证结果。
```

### P1-2 提示词（后端 · Codex）：疑重候选人提示接口与详情补充 `contactEmail`
```markdown
你正在 `E:\实习简历\hr-agent` 仓库工作。请实现 **P1-2：疑重候选人提示接口与申请详情补充 `contactEmail`**。
### 目标
为前端合并疑重提供本岗位疑似重复候选人清单，并在申请详情增量返回本岗位授权的候选人联系邮箱，消除 HR 手输邮箱与手动比对 ID。
### 要改文件
1. `hr_agent/ingest.py`、`hr_agent/api.py`：新增 `GET /api/v1/organizations/{orgId}/jobs/{jobId}/duplicate-candidates`（校验岗位 HR 授权），查询本岗位 `intake_files.error_code IN ('possible_duplicate','identity_conflict')` 且未完成归并的候选人及建议目标，返回 `{ items, nextCursor }`（越权返 `404 resource_not_found`）。
2. `hr_agent/hr_review.py`：`application_details()` 增量返回 `contactEmail`（仅从本岗位 `intake_batches.channel='form'` 唯一邮箱提取且当 `erasure_started_at IS NOT NULL` 时强制为 `None`，绝不跨岗位读取）。
3. `docs/architecture/api-contracts.md`、`tests/test_ingest.py`、`tests/test_hr_review.py`：更新契约；新增疑重清单、跨岗位/无权 404 隔离及擦除后 `contactEmail` 为 `None` 测试。
### 约束
不新增数据库迁移、不授予运行时 `DELETE` 权限、严守 `docs/architecture/security-and-tenancy.md` 跨岗位材料隔离；不改前端文件，不提交 commit。
### 验收命令
1. `python -m compileall -q hr_agent tests`
2. `python -m pytest -q -rs --strict-markers tests/test_ingest.py tests/test_hr_review.py tests/test_mvp_flow.py`（0 failed / 0 skipped）
### 报告要求
贴出完整验收输出、新增接口样例响应与权限隔离验证结果。
```

## 七、刻意不做与风险应对

- **刻意不做**：LLM 语义硬条件判定、LLM 自动拆解 JD、上下文补问草稿生成、更换模型/邮件网关、放宽数据库不可变触发器与 `DELETE` 禁用策略、重做视觉设计主题。
- **阶段风险与应对**：
  1. **P0 浏览器测试文案耦合风险**：`tests/test_browser_workbench.py` 强依赖旧文案（如「反面排除词」「HR 审核」「覆盖当前分流」「保存复核」「保存决定」「打开会话」「来源 · resume」）。**应对**：P0 每个任务同步更新选择器，绝不删除 a11y/XSS/无溢出/权限断言。
  2. **P0 双请求部分成功风险**：P0-1 串联 `POST /reviews` + `POST /decisions` 若第二步触发 `409 manual_review_required` 或 `409 stale_version`，复核已落库且 `version` 已 +1。**应对**：前端捕获错误后自动 `refreshCandidate()` 并在重试时复用最新有效 `reviewId`；P1-1 升级为后端单事务原子完成。
  3. **P1 幂等指纹与版本回归风险**：修改 `DecisionRequest` 可能影响旧版显式传 `reviewId` 的 `fingerprint(payload)` 或破坏 `test_hr_review.py`/`test_mvp_flow.py`。**应对**：显式传 `reviewId` 且未传新字段时保持原 dict 键集合与 `version` 递增值不变。
  4. **P2 自动调度与手工分步测试冲突风险**：`test_mvp_flow.py` 等测试手工调用 `ScreeningRunner`。**应对**：通过显式配置开关控制自动调度，保持任务幂等键 `screen:{version}:{resumeId}:{responseId}` 不变。
