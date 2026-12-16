# HR Agent P2 能力扩展详细设计方案

> 依据：`docs/interaction-simplification-plan.md` 第五节 P2 与第七节风险 4，基于 `main` (`ad0ef62`) 真实代码核对。本方案**只扩展自动化流水线、短时会话认证与静态规则模板**，不引入新第三方依赖，不改评估不可变快照、证据逐字校验、邮件人工审批门禁与 PostgreSQL 强制 RLS。

## 一、目标与可量化验收

- **P2-1 上传/投递自动触发筛选流水线**：在显式开关开启时，HR 批量导入（`POST /api/v1/organizations/{org_id}/jobs/{job_id}/imports`）或候选人公开投递（`POST /api/v1/public/jobs/{public_job_key}/applications`）入队后，由内嵌后台调度器自动顺序衔接 `IntakeService.process_batch` → `ScreeningRunner.schedule` → `ScreeningRunner.sweep`（`evaluate` + `route`），无需人工运行 `python -m hr_agent.runtime --org <id> --agent`；并提供只读流水线状态汇总接口供工作台自动刷新。
  - **验收断言**：开关关闭（默认）时 `tests/test_mvp_flow.py`、`tests/test_agent_tasks.py`、`tests/test_ingest.py`、`tests/test_browser_workbench.py` 零改动全绿；开关开启时，新集成测试提交投递/导入后无需手动调用 `process_batch`/`ScreeningRunner`，轮询 `GET /jobs/{jobId}/imports/{batchId}/pipeline-status` 返回 `summary.tasksSucceeded == 1` 且 `items[0].activeRoute in ("hr_review","needs_info","manual_review")`，`agent_tasks.task_key` 仍为 `screen:{version}:{resumeId}:{responseId}`。
- **P2-2 标准会话登录与岗位规则模板库**：
  1. 以短时 `HttpOnly` 服务端会话 Cookie 替代在工作台长期手贴并驻留内存的 Bearer Token，支持页面刷新保持会话与主动登出，同时与既有 Bearer Token（API/测试/候选人邀请/回执）并存且不改岗位级实时授权校验；
  2. 支持组织内复用**静态**岗位筛选规则与评分维度模板（`requirements` + `dimensions`，不含任何 LLM 拆解 JD），应用模板时深拷贝生成新岗位草稿或新版本草稿。
  - **验收断言**：后端测试覆盖会话登录/刷新读取/登出失效、缺失或错配 `X-CSRF-Token` 返回 `403`、撤销 `job_hr_grants` 后同会话立即返回 `404 resource_not_found`、普通运行时角色执行 `DELETE` 仍被拒、`core_invariants.sql` 校验所有新表均已 `FORCE ROW LEVEL SECURITY`；模板测试覆盖创建/分页/停用/应用至草稿、跨组织 `404`、停用或修改模板不影响已发布 `job_versions`；浏览器验收保留 `assert_triple_encoded_pills`、`assert_no_horizontal_overflow`、`monitor_browser` 零报错与严格 CSP。

## 二、P2-1 详细设计：上传/投递自动触发筛选流水线

### 2.1 触发点、异步机制与显式开关
- **复用机制**：仓库仅依赖 `fastapi`/`uvicorn`/`psycopg`（见 `pyproject.toml`），不引入 Celery/Redis。新建 `hr_agent/pipeline.py` 提供 `AutoPipeline`，采用 **FastAPI `lifespan` + 单后台守护线程（`threading.Thread` + `threading.Event` + 去重队列 `collections.deque`）**，避免裸 `BackgroundTasks` 在并发导入时产生多连接争抢 `pg_advisory_xact_lock(org_id)` 或关机丢任务。
- **显式配置开关**：
  - `HR_AGENT_AUTO_PIPELINE`：`0` / `1`，**默认 `0`（关闭）**；仅当 `runtime.py:application()` 读取到 `"1"` 且 `evaluation`、`routing` 均已构建时实例化并传入 `create_app(..., auto_pipeline=...)`（`create_app` 默认 `auto_pipeline=None`）。
  - `HR_AGENT_AUTO_PIPELINE_POLL_SECONDS`：默认 `5`（合法范围 `1..60`），用于推进因临时故障进入 `retry_after` 的筛选任务；`HR_AGENT_AUTO_PIPELINE_ORGS`（可选，逗号分隔正整数 `org_id`），用于服务重启后恢复历史未完结组织队列（因运行时角色受强制 RLS 约束且无 `BYPASSRLS`，严禁无 `org_id` 扫全库）。
- **触发点**：
  1. `hr_agent/api.py:submit_hr` 成功调用 `service.submit(...)` 写入 `intake_batches(status='queued')` 后调用 `auto_pipeline.enqueue(identity.org_id, batch_id)`；
  2. `hr_agent/api.py:submit_public` 成功调用 `service.submit(...)` 后调用 `auto_pipeline.enqueue(identity.org_id, batch_id)`；
  3. 仅推进 `IntakeService.process_batch` → `ScreeningRunner.schedule` → `ScreeningRunner.sweep`（单次循环先 `evaluate` 再 `route`），**绝不自动调用** `CommunicationService.prepare_first_drafts` / `tick`，确保邮件审批与外发隔离不变。

### 2.2 启停/恢复/取消、幂等、重试与底层锁保持
- **启停与恢复**：`lifespan` 进入时启动线程并对 `HR_AGENT_AUTO_PIPELINE_ORGS` 逐租户执行一次 `queued_batches` + `ScreeningRunner.schedule/sweep`；运行期维护进程内 `active_orgs: set[int]`，每轮唤醒或定时 tick 仅处理已登记组织；`lifespan` 退出时置位 `stop_event` 并 `join(timeout=5)`，不强杀进行中事务，未释放租约到期（`agent_tasks.leased_until` 120s / `evaluation_runs.leased_until` 90s）后由重启或 `python -m hr_agent.runtime --org <id> --agent` 接管。
- **取消与人工控制**：HR 调用既有 `POST /api/v1/organizations/{org_id}/tasks/{task_id}/transitions`（`pause`/`cancel`）后，`ScreeningRunner.finish` 保留 `paused`/`cancelled` 不被覆盖，调度器不再领取。
- **幂等与重试**：`ScreeningRunner.schedule` 的 `task_key = screen:{version}:{resumeId}:{responseId}` 与 `ON CONFLICT (org_id,application_id,task_key) DO NOTHING` 原封不动；失败重试完全沿用 `ScreeningRunner`（`MAX_ATTEMPTS = 3`，退避 `30 * attempt` 秒写 `retry_after`）与 `EvaluationService.claim`（`attempts < 3`），调度器不额外追加无限重试。
- **底线不变**：不改动 `IntakeService.upload`/`submit` 的 `upload_manifest_mismatch` 核对、`process_batch` 的 `sha256` 对象摘要核对（`object_digest_mismatch`）与 `pg_advisory_xact_lock(org_id)` + `FOR UPDATE` 行锁，不改动 `evaluation_rules.determine_hard` / `validate_model`。

### 2.3 状态可见性：只读汇总接口契约草案（P2-1b）
- **路由**：`GET /api/v1/organizations/{org_id}/jobs/{job_id}/imports/{batch_id}/pipeline-status`（依赖 `hr_actor`，内部调用 `IntakeService.authorize(conn, actor, job_id=job_id)`，越权或批次不属于该岗位返回 `404 resource_not_found`，不写审计）。
- **响应样例（200）**：
  ```json
  {"batchId":"12","batchStatus":"processed","summary":{"totalFiles":2,"parsed":1,"needsReview":1,"failed":0,"tasksQueued":0,"tasksRunning":0,"tasksSucceeded":1,"tasksFailed":0,"tasksPaused":0},"items":[{"fileId":"31","status":"parsed","errorCode":null,"applicationId":"42","taskId":"9","taskStatus":"succeeded","taskErrorCode":null,"activeRoute":"hr_review","currentRunId":"15"}]}
  ```
- **前端联动**：`hr_agent/web/workbench.js` 在 `upload-form` 沿用 `beginPoll`，当检测到 `pipeline-status` 可用（非 `404`）时继续轮询至所有可筛选文件任务进入终态（`succeeded`/`failed`/`paused`/`cancelled`）或无待执行任务后自动调用 `loadCandidates(work)`；老后端缺失该接口时降级回现有 `GET /imports/{batchId}` 轮询。

### 2.4 与既有测试兼容策略、改动文件与 Codex 提示词
- **测试兼容**：默认 `HR_AGENT_AUTO_PIPELINE=0` 且 `create_app(..., auto_pipeline=None)`，因此 `tests/test_mvp_flow.py:test_public_submission_to_evidence_review_and_hr_decision`、`tests/test_agent_tasks.py:test_screening_runs_two_durable_steps_and_reuses_checkpoints`、`tests/test_ingest.py:test_two_intake_channels_replay_and_provenance` 及 `tests/test_browser_workbench.py:test_browser_job_publication_and_mobile_application`（第 237 行断言提交后尚非 `processed`）均保持零干扰；开启开关测试单独在新建 `tests/test_auto_pipeline.py` 中构造 `auto_pipeline` 并验证与并发手工调用 `ScreeningRunner` 的幂等安全。
- **改动文件**：新建 `hr_agent/pipeline.py`、`tests/test_auto_pipeline.py`；修改 `hr_agent/api.py`、`hr_agent/ingest.py`（增 `pipeline_status` 只读查询）、`hr_agent/runtime.py`、`.env.example`、`docs/architecture/agent-runtime.md`、`docs/architecture/api-contracts.md`；P2-1b 前端联动另改 `hr_agent/web/workbench.js`、`tests/test_browser_workbench.py`。

```markdown
你正在 `E:\实习简历\hr-agent` 仓库工作。请实现 **P2-1（后端）：内嵌异步筛选流水线、显式开关与批次流水线状态汇总**。
### 目标
1. 新增受 `HR_AGENT_AUTO_PIPELINE`（默认 `0`）控制的内嵌单线程调度器 `hr_agent/pipeline.py:AutoPipeline`，在 `submit_hr` / `submit_public` 入队后自动串联 `IntakeService.process_batch` -> `ScreeningRunner.schedule` -> `ScreeningRunner.sweep`（仅筛选评估与分流，不触发邮件外发）。
2. 新增只读汇总接口 `GET /api/v1/organizations/{org_id}/jobs/{job_id}/imports/{batch_id}/pipeline-status`，返回逐文件与筛选任务聚合状态。
### 要改文件
1. 新建 `hr_agent/pipeline.py`：实现 `AutoPipeline(intake, evaluation, routing, *, poll_seconds=5, bootstrap_orgs=())`，用 `threading.Thread` + `threading.Event` + 有界去重队列提供 `start()`/`stop(timeout=5)`/`enqueue(org_id, batch_id=None)`；按组织调用 `process_batch`、`ScreeningRunner.schedule` 及至多两轮 `sweep`（`evaluate`+`route`），严禁无 `org_id` 跨租户查询。
2. 修改 `hr_agent/ingest.py`、`hr_agent/api.py` 与 `hr_agent/runtime.py`：`IntakeService` 新增 `pipeline_status(actor, job_id, batch_id)`（调用 `self.authorize` 校权并左联 `intake_files`/`applications`/`agent_tasks(kind='screen')`/`routing_decisions`，越权返 `404`）；`create_app` 新增 `auto_pipeline=None` 并挂 FastAPI `lifespan`，在 `submit_hr`/`submit_public` 成功后按需 `enqueue`，挂载 `pipeline-status` 路由；`runtime.py:application()` 读取 `HR_AGENT_AUTO_PIPELINE`（默认 `0`）、`HR_AGENT_AUTO_PIPELINE_POLL_SECONDS`、`HR_AGENT_AUTO_PIPELINE_ORGS` 按需注入。
3. 修改 `.env.example`、`docs/architecture/{agent-runtime,api-contracts}.md`；新建 `tests/test_auto_pipeline.py` 覆盖开关关闭保持现状、开启后 HR 上传与公开表单投递自动完成评估分流、`screen:{version}:{resumeId}:{responseId}` 与并发手工 `ScreeningRunner` 幂等、对象摘要不匹配仍失败、`pipeline-status` 聚合与跨岗位/跨组织 `404`、优雅停机不泄漏线程。
### 约束与回滚
不引入新依赖、不改数据库表/迁移、不改 `evaluation_rules.py` 与锁逻辑、不触发邮件外发、不改前端文件、不提交 commit。回滚：设 `HR_AGENT_AUTO_PIPELINE=0` 即刻停用或回退上述文件。
### 验收命令
1. `python -m compileall -q hr_agent tests`
2. `python -m pytest -q -rs --strict-markers tests/test_auto_pipeline.py tests/test_mvp_flow.py tests/test_agent_tasks.py tests/test_ingest.py`
3. 条件允许时运行 `HR_AGENT_RUN_BROWSER=1 python -m pytest -q -rs --strict-markers`（0 failed / 0 skipped）
```

## 三、P2-2 详细设计：标准会话登录与岗位规则模板库

### 3.1 P2-2a 标准会话登录（短时服务端会话 Cookie）
- **方案选型与并存策略**：
  - 显式开关 `HR_AGENT_SESSION_AUTH`（`0`/`1`，默认 `0`）+ `HR_AGENT_SESSION_TTL_SECONDS`（默认 `28800`，上限 `86400`）+ `HR_AGENT_SESSION_COOKIE_SECURE`（默认 `1`，仅本地 HTTP 测试允许设 `0`）。
  - Cookie 名 `hr_agent_session`，值格式 `{org_id}.{opaque_secret}`（32 字节随机串，库内仅存 `sha256(opaque_secret)`），属性固定 `HttpOnly; SameSite=Lax; Path=/; Max-Age=<ttl>`（生产含 `Secure`）。每次登录创建全新会话行并自动吊销请求携带的旧会话（防会话固定与显式轮换）；登出仅写 `revoked_at = now()`，不需 `DELETE`。
  - **Bearer 并存**：`hr_agent/api.py:actor()` 优先检查 `Authorization: Bearer`（100% 兼容既有接口、测试、候选人邀请与回执）；仅当无 `Authorization` 头且启用会话服务时，校验 `hr_agent_session` Cookie 并返回等价 `Actor(kind, subject, org_id, None, None, expires_at)`。公开投递（`candidate`/`receipt`）与邮件 Webhook（`/api/v1/webhooks/mail/{provider}`）**绝不接受 Cookie**。
  - **CSRF 防护**：仅对**经由 Cookie 鉴权**的写方法（`POST`/`PUT`/`PATCH`/`DELETE`）强制核验：`X-CSRF-Token` 与 `auth_sessions.csrf_token` 经 `hmac.compare_digest` 匹配，且请求若带 `Origin`/`Referer` 须与当前服务同源；失败返 `403 operation_forbidden`（沿用现有错误码表）。
  - **多租户与岗位授权不变**：用 Cookie 前缀 `org_id` 设 `set_config('hr_agent.org_id', ...)` 查表，RLS 全程生效；业务路由仍走 `hr_actor`/`admin_actor` 及数据库 `intake_job_hr`/`job_creator`/`org_admin`，撤销 `job_hr_grants` 或停用 `org_memberships` 即刻返回 `404`。
  - **登录入口与 SSO 扩展点**：
    - `POST /api/v1/auth/session`（201）：接收 `{ orgId, token }`（校验 `TokenCodec.verify()` 且 `kind in ('hr','admin')` 及 `active_org_member`），设 `HttpOnly` Cookie，写 `audit_logs(action='session_created', job_id=NULL)`，返回 `{ orgId, role, expiresAt, csrfToken }`；预留可选 `SSOProvider` 回调接口挂点（如后续接入 OIDC/受信反代换取同款会话，本阶段不建本地密码表）。
    - `GET /api/v1/auth/session`（200/401）：基于有效 Cookie 返回 `{ orgId, role, expiresAt, csrfToken }`（不回显 secret）。
    - `POST /api/v1/auth/logout`（204）：需有效 Cookie + `X-CSRF-Token`，置 `revoked_at=now()`、写 `audit_logs(action='session_revoked')` 并清 Cookie。
- **迁移草案（只增不删：`database/migrations/0013_auth_sessions.sql`）**：
  - 建表 `recruitment.auth_sessions(org_id bigint NOT NULL REFERENCES organizations, id bigint GENERATED BY DEFAULT AS IDENTITY, user_id bigint NOT NULL, actor_kind text NOT NULL CHECK (actor_kind IN ('hr','admin')), subject_id text NOT NULL CHECK (btrim(subject_id)<>''), token_hash text NOT NULL CHECK (token_hash ~ '^[0-9a-f]{64}$'), csrf_token text NOT NULL CHECK (length(csrf_token)>=32), expires_at timestamptz NOT NULL, revoked_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (org_id,id), UNIQUE (org_id,token_hash), CHECK (expires_at > created_at), FOREIGN KEY (org_id,user_id) REFERENCES org_memberships)`；按 `core_invariants.sql` 要求开启 `ENABLE/FORCE ROW LEVEL SECURITY` 与 `tenant_scope` 策略。
  - 新增 `SECURITY DEFINER` 函数 `recruitment.active_org_member(subject text, wanted_org bigint, wanted_role text) RETURNS bigint`（强制 `wanted_org = recruitment.request_org_id()` 且 `m.active AND m.role = wanted_role`）。
  - 新增 `database/roles/session_runtime.sql`（注册到 `hr_agent/migrate.py:ROLE_PHASES`，并在 `admin_runtime.sql` 按需补充）：仅授 `SELECT, INSERT, UPDATE(revoked_at)` on `auth_sessions` 与 `EXECUTE` on `active_org_member`，严禁 `DELETE`。

### 3.2 P2-2b 岗位规则模板库（纯静态模板，不含 LLM）
- **数据结构与迁移草案（只增不删：`database/migrations/0014_job_rule_templates.sql`）**：
  - 建表 `recruitment.job_rule_templates(org_id bigint NOT NULL REFERENCES organizations, id bigint GENERATED BY DEFAULT AS IDENTITY, name text NOT NULL CHECK (btrim(name)<>'' AND length(name)<=160), description text NOT NULL DEFAULT '' CHECK (length(description)<=2000), requirements jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(requirements)='array'), dimensions jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(dimensions)='array'), version integer NOT NULL DEFAULT 1 CHECK (version>0), active boolean NOT NULL DEFAULT true, author_id bigint NOT NULL, request_key text NOT NULL, request_fingerprint text NOT NULL, deactivation_key text, deactivation_fingerprint text, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (org_id,id), UNIQUE (org_id,author_id,request_key), UNIQUE (org_id,id,deactivation_key), FOREIGN KEY (org_id,author_id) REFERENCES org_memberships)`；开启 `ENABLE/FORCE ROW LEVEL SECURITY` 与 `tenant_scope` 策略（注：不用 `hr_command_receipts` 存组织级模板回执，因其主键 `job_id NOT NULL` 绑定具体岗位）。
  - 更新 `database/roles/jobs_runtime.sql`：授 `SELECT, INSERT, UPDATE(name,description,requirements,dimensions,version,active,deactivation_key,deactivation_fingerprint,updated_at)` on `job_rule_templates`（无 `DELETE`）。
- **接口契约草案（相对 `/api/v1/organizations/{org_id}`，均需 `hr_actor` + `JobService.creator()` 有效 HR，不含 LLM）**：
  1. `POST /job-rule-templates`（201，需 `Idempotency-Key`）：入参 `{ name, description?, requirements: Requirement[], dimensions: Dimension[] }`（直接复用 `hr_agent/jobs_api.py` 的 `Requirement` 与 `Dimension` 校验，至少含 1 项维度或允许草稿态由配置决定；按 `job_payload` 规则规范化默认 `matchMode`），写 `audit_logs(object_type='job_rule_template', action='job_rule_template_created', job_id=NULL)`。
  2. `GET /job-rule-templates`（200）：`active?: bool, cursor?, limit?`（默认 25，上限 100），仅返回本组织模板分页 `{ items, nextCursor }`，不含任何岗位/候选人信息（跨岗位天然隔离）。
  3. `GET /job-rule-templates/{templateId}`（200）：单条模板详情，跨组织或不存在返回 `404`。
  4. `POST /job-rule-templates/{templateId}/deactivations`（200，需 `Idempotency-Key` + `expectedVersion` + `reason`）：置 `active=false`、`version=version+1`、写 `audit_logs(action='job_rule_template_deactivated')`，幂等冲突返回 `409 idempotency_conflict`，版本过期返回 `409 stale_version`。
  5. **应用模板**：`JobDraft`（`POST /jobs`）与 `NewVersion`（`POST /jobs/{job_id}/versions`）新增可选字段 `templateId: RESOURCE_ID | None = None`；未传时通过剥离 `None` 保持既有请求指纹 100% 不变；传入时在事务内校验模板属于本组织且 `active=true`，当请求未显式覆盖 `requirements`/`dimensions` 时将模板内容静态拷贝写入 `job_requirements` / `job_evaluation_dimensions` 并在 `audit_logs.after_values` 记录 `templateId`。已创建/发布的 `job_versions` 与 `evaluation_runs` 与模板完全解耦。
- **改动文件**：新建 `database/migrations/0013_auth_sessions.sql`、`database/migrations/0014_job_rule_templates.sql`、`database/roles/session_runtime.sql`、`hr_agent/sessions.py`、`tests/test_sessions_and_templates.py`；修改 `hr_agent/migrate.py`、`database/roles/jobs_runtime.sql`、`hr_agent/api.py`、`hr_agent/jobs.py`、`hr_agent/jobs_api.py`、`hr_agent/runtime.py`、`.env.example`、`docs/architecture/api-contracts.md`、`docs/architecture/security-and-tenancy.md`；P2-2c 前端接入改 `hr_agent/web/{client.js,workbench.html,workbench.js}`、`tests/test_browser_workbench.py`（改 `client.js:api` 支持 `credentials: "same-origin"` 与 `X-CSRF-Token`，`workbench.js:594` 原件下载同步适配 Cookie 模式，保持零构建与 `web_views.py` 严格 CSP）。

```markdown
你正在 `E:\实习简历\hr-agent` 仓库工作。请实现 **P2-2a & P2-2b：短时服务端会话 Cookie 与静态岗位规则模板库（后端+迁移）**。
### 目标
1. 新增只增不删迁移 `0013_auth_sessions.sql` 与 `hr_agent/sessions.py`，提供 `/api/v1/auth/{session,logout}` 短时 HttpOnly Cookie 会话，与既有 Bearer 鉴权并存、强制 Cookie 写请求 CSRF 校验，不改 RLS 与岗位实时授权。
2. 新增只增不删迁移 `0014_job_rule_templates.sql` 及 `JobService`/`jobs_api.py` 静态规则模板 CRUD（创建/列表/详情/停用）与 `POST /jobs`、`POST /jobs/{jobId}/versions` 可选 `templateId` 静态拷贝，不含任何 LLM 调用。
### 要改文件
1. 新建 `database/migrations/0013_auth_sessions.sql`、`0014_job_rule_templates.sql`、`database/roles/session_runtime.sql`；更新 `database/roles/jobs_runtime.sql`、`hr_agent/migrate.py`（`ROLE_PHASES` 加入 `"session"`），两张新表均须 `ENABLE/FORCE ROW LEVEL SECURITY` + `tenant_scope` 策略，严禁授予运行时角色 `DELETE`。
2. 新建 `hr_agent/sessions.py`；修改 `hr_agent/api.py`（`actor()` 支持 Bearer 优先 + `hr_agent_session` Cookie 降级及写方法 CSRF/同源检查；公开投递与 Webhook 禁 Cookie）、`hr_agent/runtime.py`（按 `HR_AGENT_SESSION_AUTH` 挂载）。
3. 修改 `hr_agent/jobs.py`、`hr_agent/jobs_api.py`：实现 `/job-rule-templates` 接口及 `JobDraft`/`NewVersion` 可选 `templateId`（未传时 `job_payload` 剥离 `templateId` 保持旧指纹不变）；更新 `.env.example`、`docs/architecture/{api-contracts,security-and-tenancy}.md`。
4. 新建 `tests/test_sessions_and_templates.py`：覆盖登录/刷新/轮换/登出、CSRF 缺失/错配 403、撤销岗位授权后 Cookie 立即 404、跨组织模板 404、应用模板后修改/停用模板不影响既有岗位版本、无 `DELETE` 权限。
### 约束与回滚
不改既有迁移 `0001..0012`、不改前端文件、不引入新依赖、不引入 LLM、不提交 commit。回滚：设 `HR_AGENT_SESSION_AUTH=0` 并回退应用代码，保留只增不删迁移表。
### 验收命令
1. `python -m compileall -q hr_agent tests`
2. 在空测试库运行 `python -m hr_agent.migrate --dsn "$HR_AGENT_ADMIN_DSN" --role <runtime_role> --check-invariants`
3. `python -m pytest -q -rs --strict-markers tests/test_sessions_and_templates.py tests/test_admin_and_security.py tests/test_jobs_and_web.py`
```

## 四、分阶段任务清单

| 任务 | 目标与改动文件 | 验收命令 | 开关 / 回滚 | 主要风险 |
| --- | --- | --- | --- | --- |
| **P2-1a** | 内嵌异步调度器（建 `hr_agent/pipeline.py`、`tests/test_auto_pipeline.py`；改 `api.py`、`runtime.py`、`.env.example`、`agent-runtime.md`） | `pytest tests/test_auto_pipeline.py tests/test_mvp_flow.py tests/test_agent_tasks.py tests/test_ingest.py` | `HR_AGENT_AUTO_PIPELINE=0`（默认关）；直接回退代码 | 与手工测试竞态；多线程争锁 |
| **P2-1b** | 批次流水线只读状态接口与前端自动刷新联动（改 `ingest.py`、`api.py`、`api-contracts.md`、`web/workbench.js`、`test_browser_workbench.py`） | `HR_AGENT_RUN_BROWSER=1 pytest tests/test_auto_pipeline.py tests/test_browser_workbench.py` | 纯增量只读接口，前端探测降级；直接回退 | 轮询超时/切岗泄漏 |
| **P2-2a** | 短时服务端会话 Cookie（建 `0013_auth_sessions.sql`、`session_runtime.sql`、`sessions.py`、`test_sessions_and_templates.py`；改 `api.py`、`runtime.py`、`migrate.py`） | `migrate --check-invariants` + `pytest tests/test_sessions_and_templates.py tests/test_admin_and_security.py` | `HR_AGENT_SESSION_AUTH=0` 关闭 Cookie 鉴权；迁移只增不删 | 会话固定、CSRF、RLS 漏设 |
| **P2-2b** | 静态岗位规则模板库（建 `0014_job_rule_templates.sql`；改 `jobs_runtime.sql`、`jobs.py`、`jobs_api.py`、`api-contracts.md`、`test_sessions_and_templates.py`） | `migrate --check-invariants` + `pytest tests/test_sessions_and_templates.py tests/test_jobs_and_web.py` | 可选 `templateId` 向后兼容；迁移只增不删 | 旧建岗指纹回归、跨租户泄漏 |
| **P2-2c** | 工作台前端接入 Cookie 登录/登出与建岗套用模板（改 `web/{client.js,workbench.html,workbench.js,styles.css}`、`test_browser_workbench.py`） | `HR_AGENT_RUN_BROWSER=1 pytest tests/test_browser_workbench.py`（全量门禁 0 failed/0 skipped） | 前端探测会话接口，失败回退 Bearer；回退 `hr_agent/web/` | 原件下载漏传凭证、CSP/a11y 回归 |

## 五、风险与应对

1. **自动调度与手工测试冲突（风险 4）**：默认 `HR_AGENT_AUTO_PIPELINE=0` 且 `create_app(..., auto_pipeline=None)`，保障 `test_mvp_flow.py`/`test_browser_workbench.py` 零影响；开启时复用 `pg_advisory_xact_lock`、`lease_id` 与 `screen:{version}:{resumeId}:{responseId}` 幂等键防重跑。
2. **新增迁移破坏 RLS 或 `core_invariants.sql`**：`0013`/`0014` 只增不删，所有新表必带 `org_id` + `ENABLE/FORCE ROW LEVEL SECURITY` + `tenant_scope` 策略，运行时角色只授 `UPDATE` 软撤销/停用，不授 `DELETE`；每个迁移任务强制跑 `migrate --check-invariants`。
3. **会话固定与 CSRF**：登录强制新建会话并吊销旧会话；`HttpOnly` + `SameSite=Lax` + 生产 `Secure`；所有 Cookie 写请求强校 `X-CSRF-Token` 与 `Origin/Referer`；公开投递与 Webhook 严禁走 Cookie。
4. **模板越权与快照污染**：模板仅存静态规则/维度，不含任何候选人或具体岗位数据；按组织 RLS + `JobService.creator()` 隔离；应用模板仅拷贝生成草稿，绝不反向影响已发布 `job_versions` 与 `evaluation_runs`；`JobDraft`/`NewVersion` 未传 `templateId` 时不改变既有幂等指纹。
5. **多进程部署重复调度**：若未来 `uvicorn --workers > 1`，每进程会各自起一个 `AutoPipeline` 线程；虽有 DB 锁与租约兜底正确性，但会增加无效争锁——生产多进程部署应保持 `HR_AGENT_AUTO_PIPELINE=0` 并改由独立 cron/worker 运行 `python -m hr_agent.runtime --org <id> --agent`。

## 六、待所有者拍板的问题清单

1. **P2-1 自动流水线是否同步涵盖「HR 手动点击重新评估（`POST /applications/{id}/evaluations`）」？**
   - **推荐**：是（同一 `AutoPipeline` 顺带消费手动创建的 `pending` 评估并衔接 `RoutingService.route_run`），彻底消除工作台手动重评等待外部 worker 的断点；若只想最小范围则仅触发 `submit_hr`/`submit_public`。
2. **P2-2a 会话登录首期是否先采用「受信任令牌换取短时 Cookie（`POST /api/v1/auth/session`）+ 预留 SSO 回调接口」，还是本轮直接对接具体企业 IdP（如 OIDC/OIDC-PKCE）？**
   - **推荐**：先落地令牌换取短时 Cookie + `SSOProvider` 抽象挂点（零新依赖、本地与测试立即可验），待确定企业真实 IdP 后再接 OIDC 适配器。
3. **P2-2b 岗位规则模板的创建与停用权限归属：允许本组织所有有效 HR 创建/停用，还是仅允许创建者本人或组织管理员停用？**
   - **推荐**：本组织有效 HR 均可查看与创建，停用限模板创建者（`author_id`）或后续管理员治理，防止他人误停团队共用模板。
4. **`HR_AGENT_SESSION_AUTH` 默认值：`0`（显式开启，与 `HR_AGENT_AUTO_PIPELINE` 保持一致）还是 `1`（默认开启并与 Bearer 并存）？**
   - **推荐**：默认 `0`（显式开启），部署环境按需设为 `1` 并配合 HTTPS（`HR_AGENT_SESSION_COOKIE_SECURE=1`），测试环境按需开启验证，零意外变更既有行为。
