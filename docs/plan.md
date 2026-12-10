# HR Agent 项目交付计划与 Codex 实现提示词

> 盘点基准：工作区 `E:\实习简历\hr-agent`（2026-12-10 只读盘点）
> 角色定位：调度与提示词规划文档（本文件不修改业务代码，用于指导后续按序派发给 Codex 实现与验收）

---

## 一、现状结论

**一句话判断**：HR Agent 已完成 MVP 后端核心模块（岗位、入库解析、证据评估、三路分流、HR 审核决策、邮件编排与任务恢复）、PostgreSQL 17 迁移脚本与约束测试、基础同源 Web 界面及固定合成基线；但距离「可一键本地启动复现、对接真实模型/邮件服务、闭环 MVP-06/MVP-11/MVP-12 需求、完善 HR 工作台交互及达到试点上线条件」仍有明确缺口与环境阻塞。

### 1.1 已完成（附文件/命令证据）

| 领域 | 现状说明 | 证据（路径 / 命令） |
| --- | --- | --- |
| 需求与架构基线 | MVP-01～MVP-15 需求、AT-01～AT-15 验收矩阵、API 契约、权限与租户隔离、数据库审查报告、ERD、数据字典与试点检查清单均已定稿 | `docs/requirements/hr-agent-mvp-spec.md`、`docs/architecture/system-overview.md`、`docs/architecture/api-contracts.md`、`docs/architecture/security-and-tenancy.md`、`docs/architecture/database/schema-review.md`、`docs/architecture/qa.md`、`docs/architecture/adr/0001-mvp-runtime-and-boundaries.md` |
| PostgreSQL 17 数据库基线 | 7 份顺序迁移脚本（`0001_init.sql` 含 41 张表、复合外键、强制 RLS；`0002`～`0007` 补齐上传会话、评估快照、分流、工作台幂等、Agent 任务与岗位入口）、6 份受限运行时角色授权脚本、不变量 SQL 与多连接锁竞争脚本 | `database/migrations/0001_init.sql`～`0007_job_entry_points.sql`、`database/roles/{intake,evaluation,routing,hr,agent,jobs}_runtime.sql`、`database/tests/core_invariants.sql`、`database/tests/concurrent_transactions.py` |
| 模块化 Python 后端 | FastAPI + psycopg 3 + Pydantic v2 + pypdf + python-docx + uvicorn 模块化实现，覆盖岗位管理、双通道入库与去重、证据快照与硬性条件/模型校验、三路分流与覆盖、HR 复核/改分/推荐/决定/撤回/审计、会话审批/接管/Webhook HMAC 验签与 Agent 任务状态机 | `pyproject.toml`、`hr_agent/{api,auth,jobs,jobs_api,ingest,resume,evaluation,evaluation_api,evaluation_rules,model_gateway,routing,routing_api,hr_review,hr_api,communication,communication_api,mail_gateway,screening,runtime,demo,benchmark,web_views}.py`；命令 `python -m compileall -q hr_agent tests` 退出码 `0` |
| 基础同源 Web 界面 | 原生 HTML/CSS/ES Module 工作台与候选人投递表单（含 CSP 头），支持连接组织、建岗/发布/生成邀请链接、候选人表单投递与回执查询、批量上传、查看证据并下载原件、复核/改分、招聘决定、基础邮件首联草稿审批与接管 | `hr_agent/web_views.py`、`hr_agent/web/{workbench.html,workbench.js,apply.html,apply.js,client.js,styles.css}` |
| 测试套件、基线与 CI | 9 个 pytest 文件共 27 条用例（其中 11 条无数据库单测当前可直接通过）；固定合成基线 7 条样例 100% 通过；GitHub Actions 质量工作流已编排迁移、不变量、单测/集成、并发测试、Playwright 浏览器测试与基线汇报 | `tests/test_*.py`、`tests/fixtures/screening-baseline.json`、`.github/workflows/quality.yml`；实测设置 `PYTHONPATH=.local-db01-runtime/py` 后：`python -m pytest -q -rs --strict-markers` 输出 `11 passed, 16 skipped`；`python -m hr_agent.benchmark tests/fixtures/screening-baseline.json` 退出码 `0`（`routingAccuracy=1.0`, `hardConditionAccuracy=1.0`, `missingMisclassifiedAsUnmet=0`, `acceptedInvalidModelOutputs=0`） |

### 1.2 未完成 / 能力缺口（附文件证据）

1. **本地开发与一键验收脚本/配置模板缺失**：
   - 仓库缺少 `.env.example`（所有必要环境变量仅散见于 `README.md` 与 `hr_agent/runtime.py`、`hr_agent/demo.py`）。
   - 缺少不依赖系统 `psql` 的跨平台数据库迁移、角色授权与一键本地验收脚本（本机 Windows PATH 无 `psql`，且 `hr_agent/demo.py` 未初始化演示用 `communication_accounts`，演练邮件闭环仍需手工 SQL）。
2. **真实模型网关适配与“结构不合格单次修正”缺失**：
   - `hr_agent/model_gateway.py` 仅支持自定义协议 HTTPS 端点（`HR_AGENT_MODEL_GATEWAY_URL`），无真实 LLM（如 OpenAI 兼容 API）适配器。
   - `docs/architecture/system-overview.md:49` 与 `docs/architecture/api-contracts.md:117` 要求模型响应结构不合格时允许预算内“最多修正一次”，但 `hr_agent/evaluation.py:216-228` 当前校验失败直接进入 `fail`，未实现单次修正。
3. **真实简历解析与硬性条件规则匹配过于严苛（影响真实样本可用性）**：
   - `hr_agent/resume.py:19-28,107-125` 仅识别独立小节标题行及严格 `标签: 值` 行；`hr_agent/evaluation_rules.py:50-56` 对硬性条件仅支持整行完全相等匹配（`value in accepts`），真实简历常见的一行多技能（例如 `熟悉 Python、PostgreSQL、Docker`）会全部落入 `unknown`。
4. **MVP-06 HR 人工验证证据录入与“拒绝测试/超时”接口缺失**：
   - 数据库表 `verification_requests` 已定义 `status IN ('pending','answered','declined','expired','cancelled')`（`database/migrations/0001_init.sql:198`），`hr_agent/evaluation.py:64-69` 也已读取 `evidence_items.reviewer_id IS NOT NULL` 的人工验证记录，但整个 `hr_agent/` 中没有 API 或服务方法供 HR 录入人工验证证据或记录候选人拒绝测试/超时。
5. **MVP-12 个人数据删除流程零实现**：
   - `database/migrations/0001_init.sql:574-585` 已建 `data_erasure_requests` 表，`hr_agent/evaluation.py:404-412` 已能在原件缺失时返回 `410 evidence_unavailable`，但 `hr_agent/*.py` 中完全没有提交删除请求、受控清理执行器（盘点清理原件/解析文本/评估原始输出/派生记录并保留审计与回执）及独立数据处理角色脚本（全库检索 `erasure|purge` 命中 0 条）。
6. **MVP-11 管理员权限治理与渠道账号配置缺失**：
   - `docs/architecture/security-and-tenancy.md:13-22,33` 要求管理员管理组织成员、岗位 HR 授权/撤销与邮件渠道账号，并验证“被撤销岗位权限立即失效”和“无岗位授权管理员不可读候选人资料”，但目前 `hr_agent/` 中没有管理 API 或受控 CLI（只能直接操作数据库）。
7. **HR 工作台前端仅接入了部分后端能力**：
   - `hr_agent/web/workbench.html` 与 `workbench.js` 尚未接入以下已有后端 API：岗位关闭（`/closures`）、按分流/状态筛选候选人队列（`/applications?route=&status=`）、覆盖分流（`/routing-decisions`）、代录撤回（`/withdrawals`）、候选人合并复核（`/candidate-merge-reviews`）、手动触发重评（`/evaluations`）、Agent 任务状态查看与暂停/恢复/取消（`/tasks/{id}/transitions`）、审计日志查看（`/audit-events`）、草稿驳回（`decision="denied"`）及开启会话时勾选标准追问主题（`standardTopics`）。
   - 岗位编辑弹窗（`workbench.html:93-103`）仅支持单一评分维度和硬性技能名称列表，不支持软性/加分要求、`reject` 规则、薪资范围与多维度权重；评估详情接口 `hr_agent/evaluation.py:352-377` 未返回要求描述 `description` 与维度名称 `name`，导致工作台只能显示 `条件 <id> · 满足` 和英文 `draft.status`。
8. **邮件真实渠道适配与试点对比基准未落地**：
   - `hr_agent/mail_gateway.py` 仅实现自定义 HTTPS `/send` 与 `/reconcile` 客户端，缺少真实邮件供应商适配及本地开发/测试用的受控沙箱网关。
   - `hr_agent/benchmark.py` 目前只跑 7 条合成规则样例，尚未支持 `docs/architecture/qa.md:26` 与 MVP-15 要求的 HR 标注试点样本对比报表（人工耗时 vs Agent 耗时、一致率、缺失误判统计）。
9. **过时规划文档与根目录遗留包**：
   - `hr-agent-github-issues-and-db01-plan.md` 仍停留在 2026-12-07“仓库只有 README.md”的旧状态；根目录存在未写入 `.gitignore` 的 `electric-sql-pglite-0.6.2.tgz`。

### 1.3 当前阻塞点（附证据）

1. **当前工作区不是 Git 仓库（高优先级工程阻塞）**：
   - 命令 `git status` 与 `git log --oneline -20` 均报错 `fatal: not a git repository (or any of the parent directories): .git`，且 `Test-Path E:\实习简历\hr-agent\.git` 返回 `False`。无法追踪变更历史、无法创建 PR 触发 `.github/workflows/quality.yml`（需项目所有者确认是否重新关联 `https://github.com/Muiesya/hr-agent`）。
2. **本机默认 Python 与 PostgreSQL 测试环境未就绪**：
   - 默认 Python 3.13.5 未安装 `pyproject.toml` 中的 `psycopg`、`pypdf`、`playwright`（直接跑 `python -m hr_agent.benchmark tests/fixtures/screening-baseline.json` 报 `ModuleNotFoundError: No module named 'psycopg'`，依赖目前散落在 `.local-db01-runtime/py`）。
   - 本机未启动可直接连接的 PostgreSQL 17 测试库且未设置 `HR_AGENT_TEST_DSN`，导致 16 条集成/数据库/浏览器测试全部 `SKIPPED`（`11 passed, 16 skipped`）。
3. **产品级未决决策阻塞真实生产上线**：
   - 真实邮件服务商、生产 LLM 供应商、个人数据保留期与删除边界、岗位证据门槛与硬性条件例外规则、首版是否启用偏好提案、以及试点样本规模与质量阈值均待项目所有者确认（详见 `docs/requirements/hr-agent-mvp-spec.md:112-121`、`docs/architecture/database/schema-review.md:45-51`、`docs/architecture/qa.md:28-34`）。

---

## 二、「完成」的验收标准

全部任务落地后，在干净的虚拟环境（已按 `pyproject.toml` 安装 `.[test,browser]`）及可用的 PostgreSQL 17 实例上，必须**全部通过**以下可执行命令并达到期望输出：

| 验收项 | 执行命令（PowerShell / Shell 通用说明） | 期望输出 / 通过判定 |
| --- | --- | --- |
| 1. 静态语法与打包完整性 | `python -m compileall -q hr_agent tests` | 退出码 `0`，无任何 SyntaxError / 报错输出 |
| 2. 数据库迁移与受限角色授权 | 使用新建空测试库 `hr_agent_test` 与 `hr_agent_concurrency` 运行 `python -m hr_agent.migrate --dsn "$HR_AGENT_ADMIN_DSN" --role hr_agent_runtime`（T1 交付） | 退出码 `0`；顺序应用全部 `database/migrations/*.sql` 与 `database/roles/*.sql` 无错误 |
| 3. 数据库核心不变量与 RLS | 在 `hr_agent_test` 上执行 `database/tests/core_invariants.sql`（通过 `psql` 或 T1 验收脚本） | 退出码 `0`，所有 `ASSERT` / 约束检查通过且事务干净回滚 |
| 4. 全量自动化测试（0 Skipped） | 设置 `HR_AGENT_TEST_DSN` 指向 `hr_agent_test`，运行 `python -m pytest -q -rs --strict-markers`（不含浏览器测试时可单独跑，含浏览器测试时加 `HR_AGENT_RUN_BROWSER=1`） | 退出码 `0`；全部单元、入库、评估、分流、HR 复核、人工验证、数据删除、管理员权限隔离、Agent 任务恢复与端到端测试 **全部 PASSED，数据库测试 0 SKIPPED** |
| 5. 多连接并发锁竞争测试 | 在空迁移库 `hr_agent_concurrency` 上运行 `python database/tests/concurrent_transactions.py`（配置标准 `PGHOST`/`PGPORT`/`PGUSER`/`PGPASSWORD`/`PGDATABASE`） | 退出码 `0`；输出包含 `PASS db01_takeover_first`、`PASS db01_dispatch_first`、`PASS db01_duplicate_first_contact`、`PASS db01_publication_beats_criteria_edit` |
| 6. 浏览器端到端验收（桌面 + 移动） | 设置 `HR_AGENT_RUN_BROWSER=1` 与 `HR_AGENT_TEST_DSN`，运行 `python -m pytest -q tests/test_browser_workbench.py` | 退出码 `0`；覆盖桌面 HR 工作台主路径（含筛选/复核/分流/决策/邮件/审计）及 390×844 移动端投递表单，无横向滚动溢出 |
| 7. 固定合成基线与零误判门禁 | `python -m hr_agent.benchmark tests/fixtures/screening-baseline.json` | 退出码 `0`；JSON 输出满足 `failures == []`、`metrics.routingAccuracy == 1.0`、`metrics.hardConditionAccuracy == 1.0`、`metrics.missingMisclassifiedAsUnmet == 0`、`metrics.acceptedInvalidModelOutputs == 0` |
| 8. 本地 Demo 与 HTTP/Worker 烟雾测试 | 按 `.env.example` 启动本地服务 `uvicorn hr_agent.runtime:application --factory` 与 `python -m hr_agent.demo`、`python -m hr_agent.runtime --org <id> --agent` | 退出码 `0`；`/` 返回 HTTP 200，受限角色可完成一次端到端评估与分流且无 `DELETE`/RLS 绕过权限 |

---

## 三、任务拆分（按依赖顺序）

| 编号 | 任务标题 | 前置依赖 | 涉及文件（改 / 建） | 验收方式 |
| --- | --- | --- | --- | --- |
| **T1** | 环境配置模板与跨平台迁移/本地自检入口 | 无 | 建 `.env.example`、`hr_agent/migrate.py`、`scripts/verify_local.py`；改 `hr_agent/demo.py`、`README.md` | `compileall` + `python -m hr_agent.migrate --help` + 用 `verify_local.py` 在 PostgreSQL 17 上全量跑通迁移、不变量、`pytest`、并发测试与 `benchmark` |
| **T2** | 模型网关 OpenAI 兼容适配与结构不合格单次修正 | T1 | 改 `hr_agent/model_gateway.py`、`hr_agent/evaluation.py`、`hr_agent/runtime.py`、`docs/architecture/evaluation.md`、`tests/test_evaluation.py` | 新增适配器单测与单次修正成功/二次失败拒发分测试；全量 `test_evaluation.py` 通过 |
| **T3** | 真实简历解析增强与硬性条件可选词项匹配 | T1 | 改 `hr_agent/resume.py`、`hr_agent/evaluation_rules.py`、`hr_agent/jobs_api.py`、`hr_agent/benchmark.py`、`tests/fixtures/screening-baseline.json`、`tests/test_ingest.py`、`tests/test_evaluation.py`、`tests/test_benchmark.py` | 既有 7 条基线保持 100% 兼容，新增真实多技能行/中英文格式样本与 `matchMode="token"` 测试，`missingMisclassifiedAsUnmet == 0` |
| **T4** | HR 人工验证证据录入与拒绝测试/超时流转（MVP-06） | T1 | 建 `database/migrations/0008_manual_verification.sql`；改 `database/roles/hr_runtime.sql`、`hr_agent/hr_review.py`、`hr_agent/hr_api.py`、`docs/architecture/api-contracts.md`、`tests/test_hr_review.py` | 新增接口测试：录入人工验证证据触发新评估引用、标记 `declined`/`expired` 不扣固定能力分、幂等与越权拒绝 |
| **T5** | 个人数据删除请求与独立受控清理闭环（MVP-12） | T1 | 建 `database/migrations/0009_erasure_workflow.sql`、`database/roles/erasure_operator.sql`、`hr_agent/erasure.py`、`tests/test_erasure.py`；改 `database/roles/hr_runtime.sql`、`hr_agent/hr_api.py`、`hr_agent/runtime.py`、`docs/architecture/api-contracts.md` | 运行 `tests/test_erasure.py` 验证 AT-12：提交申请 → 独立清理器删文件并写回执 → 普通角色仍无 `DELETE` 权限 → 原件接口返回 `410 evidence_unavailable` |
| **T6** | 管理员成员、岗位授权撤销与渠道账号管理（MVP-11） | T1 | 建 `database/migrations/0010_admin_governance.sql`、`database/roles/admin_runtime.sql`、`hr_agent/admin.py`、`hr_agent/admin_api.py`、`tests/test_admin_and_security.py`；改 `hr_agent/auth.py`、`hr_agent/api.py`、`hr_agent/runtime.py`、`docs/architecture/security-and-tenancy.md` | 运行 `tests/test_admin_and_security.py`：双组织双岗位隔离、无岗位授权管理员拒读、撤销岗位授权后立即可见性归零、渠道账号创建不落明文凭据 |
| **T7** | HR 工作台前端功能补全与展示优化 | T4（与 T5/T6 解耦） | 改 `hr_agent/evaluation.py`、`hr_agent/web/workbench.html`、`hr_agent/web/workbench.js`、`hr_agent/web/styles.css`、`tests/test_browser_workbench.py` | `HR_AGENT_RUN_BROWSER=1 python -m pytest -q tests/test_browser_workbench.py` 及 `tests/test_jobs_and_web.py` 全过，且遵循现有严格 CSP |
| **T8** | 邮件渠道可插拔适配、本地联调沙箱与试点对比基准（MVP-07/08/15） | T2, T3, T5, T6, T7 | 建 `hr_agent/dev_gateways.py`、`tests/fixtures/pilot-comparison-sample.json`；改 `hr_agent/mail_gateway.py`、`hr_agent/benchmark.py`、`hr_agent/runtime.py`、`tests/test_agent_tasks.py`、`tests/test_benchmark.py`、`docs/architecture/qa.md` | 本地全量门禁（迁移 + 不变量 + 全量 pytest + 浏览器 + 并发 + 合成/试点对比基准）0 失败 0 跳过 |

> **并行建议**：完成 **T1** 后，**T2、T3、T4、T5、T6** 彼此文件冲突极小（注意 `database/migrations/` 编号严格按 `0008`/`0009`/`0010` 顺序分配，不要撞号；`hr_agent/hr_api.py` 和 `hr_agent/runtime.py` 若并行改动需按顺序合入）。**T7** 在 **T4** 后执行；**T8** 作为最终收口。

---

## 四、给 Codex 的自包含实现提示词

> 使用说明：按顺序将单个任务的提示词整段复制给 Codex 执行。每个提示词均已限定边界与验收命令，要求 Codex 自己跑完验收并贴出真实输出。

---

### T1 提示词：环境配置模板与跨平台迁移/本地自检入口

```markdown
你正在 `E:\实习简历\hr-agent` 仓库工作。请实现任务 **T1：环境配置模板与跨平台迁移/本地自检入口**。

### 目标
让项目在 Windows 和 Linux 下无需依赖系统安装 `psql`，就能通过统一的 Python 入口完成数据库迁移、受限角色授权和全量本地质量验收，并提供完整的 `.env.example` 与增强版演示引导。

### 需要新建/修改的文件
1. 新建 `.env.example`：
   - 逐项核对 `hr_agent/runtime.py`、`hr_agent/demo.py`、`hr_agent/model_gateway.py`、`hr_agent/mail_gateway.py` 和 `README.md` 读取的全部环境变量（如 `HR_AGENT_DSN`、`HR_AGENT_ADMIN_DSN`、`HR_AGENT_DEMO_ADMIN_DSN`、`HR_AGENT_TEST_DSN`、`HR_AGENT_OBJECT_DIR`、`HR_AGENT_IDENTITY_KEY`、`HR_AGENT_INTAKE_SIGNING_KEY`、`HR_AGENT_PRIVACY_VERSION`、`HR_AGENT_PRIVACY_NOTICE`、`HR_AGENT_MODEL_GATEWAY_URL`、`HR_AGENT_MODEL_GATEWAY_TOKEN`、`HR_AGENT_MODEL_VERSION`、`HR_AGENT_MAIL_GATEWAY_URL`、`HR_AGENT_MAIL_GATEWAY_TOKEN`、`HR_AGENT_MAIL_WEBHOOK_SECRET`、`HR_AGENT_RUN_BROWSER`）。
   - 使用安全占位值（严禁填写真实密钥），注明密钥至少 32 字节以及必填/选填说明。
2. 新建 `hr_agent/migrate.py`：
   - 提供 CLI `python -m hr_agent.migrate`，参数支持 `--dsn`（默认读 `HR_AGENT_ADMIN_DSN`）、`--role`（可选，指定后按顺序应用 `database/roles/{intake,evaluation,routing,hr,agent,jobs}_runtime.sql`，使用 `psycopg.sql.Identifier` 安全替换 `:"intake_role"`，禁止字符串裸拼）、`--check-invariants`（可选，在迁移后执行 `database/tests/core_invariants.sql`）。
   - 按文件名排序发现并顺序执行 `database/migrations/*.sql`。
3. 新建 `scripts/verify_local.py`：
   - 提供一键本地质量检查脚本，按顺序执行：
     1) `python -m compileall -q hr_agent tests`
     2) 若设置 `HR_AGENT_TEST_DSN`，可选支持 `--migrate` 先跑迁移与 `core_invariants.sql`
     3) `python -m pytest -q -rs --strict-markers`
     4) 若设置 `HR_AGENT_CONCURRENCY_DSN`（或标准 `PGDATABASE`），运行 `database/tests/concurrent_transactions.py`
     5) `python -m hr_agent.benchmark tests/fixtures/screening-baseline.json`
   - 任一步失败即返回非零退出码并清晰打印失败步骤。
4. 修改 `hr_agent/demo.py`：
   - 保持现有行为完全兼容，增加可选参数 `--with-mail-account`（默认不改变旧用法或开启时创建一条测试用 `communication_accounts` 记录并打印其 `account_id`），方便本地验证邮件闭环。
5. 修改 `README.md`：
   - 补充 `.env.example` 说明以及 `python -m hr_agent.migrate`、`python scripts/verify_local.py` 的 Windows/Linux 通用命令；不要删除原有 `psql` 命令说明。

### 约束
- 技术栈：仅使用 Python 3.11+ 标准库与 `pyproject.toml` 既有依赖（`psycopg` 等），**禁止引入新第三方依赖**。
- 安全约束：`hr_agent/migrate.py` 不得向受限角色授予 `DELETE`、表所有者或 RLS 绕过权限；所有角色名替换必须使用 `psycopg.sql.Identifier`。
- 不修改任何已有 `database/migrations/0001..0007.sql` 和 `database/roles/*.sql` 文件。
- 不提交 git commit，不新建分支，不改动业务逻辑代码。

### 验收命令
请依次运行以下命令（如本机 `psycopg` 位于 `.local-db01-runtime/py`，请先说明并在命令中显式配置 `PYTHONPATH` 或虚拟环境）：
1. `python -m compileall -q hr_agent tests scripts`
2. `python -m hr_agent.migrate --help`
3. `python -m hr_agent.benchmark tests/fixtures/screening-baseline.json`
4. `python -m pytest -q -rs --strict-markers`
5. 若本机可启动 PostgreSQL 17（例如使用 `.local-db01-runtime/package/native/bin` 或本地服务），请在临时空库上执行 `python -m hr_agent.migrate --dsn <临时测试库DSN> --check-invariants` 并运行 `scripts/verify_local.py`，确认数据库集成测试全部 PASSED（0 skipped）。

改完后自己跑上述全部验收命令，并把每条命令的完整真实输出（不要省略）贴进你的最终报告。
```

---

### T2 提示词：模型网关 OpenAI 兼容适配与结构不合格单次修正

```markdown
你正在 `E:\实习简历\hr-agent` 仓库工作。请实现任务 **T2：模型网关 OpenAI 兼容适配与结构不合格单次修正**。

### 目标
1. 在 `hr_agent/model_gateway.py` 中，保留现有自定义 HTTPS 协议网关完全向后兼容的前提下，新增对 OpenAI-Compatible `/v1/chat/completions`（JSON Schema / JSON Object 结构化输出）的原生适配，使系统能对接真实 LLM 服务商，同时严守证据最小化与非可信输入边界。
2. 在 `hr_agent/evaluation.py` 中，落地 `docs/architecture/system-overview.md` 与 `docs/architecture/api-contracts.md` 规定的「模型响应结构或引用校验不合格时，预算内最多允许一次修正调用；仍不合格则拒绝发布分数并保留原始输出供授权审查」。

### 需要修改的文件
1. `hr_agent/model_gateway.py`：
   - 保留 `EvaluationGateway` 原构造函数签名与自定义网关行为（默认 `provider="gateway"`）。
   - 新增可选模式（如 `provider="openai_compatible"`，由 `HR_AGENT_MODEL_PROVIDER` 控制，默认 `"gateway"`）：
     - 仍强制要求 HTTPS 端点且禁止内嵌凭据、禁止重定向（复用 `NoRedirect`），仅用 Python 标准库 `urllib.request`。
     - 将 `payload`（含 `instructions`、`requirements`、`dimensions`、`evidence`、`schema`）封装为 `system` + `user` 消息发送到 `{endpoint}`（支持用户直接传入完整 `/chat/completions` URL 或 base URL），请求 `response_format` 为 `json_schema`（带 `strict: true` 或兼容降级为 `json_object`），解析 `choices[0].message.content` 为 JSON dict 返回。
     - 保留 `MAX_RESPONSE_BYTES` 大小上限与安全错误码映射（`provider_unavailable`、`provider_rejected`、`invalid_model_output`、`model_unconfigured`），日志和异常消息不得泄露证据原文或密钥。
   - 新增可选 `repair(payload, previous_error)` 或在 `evaluate(payload, *, repair_hint=None)` 中支持单次修正提示（不增加任何工具调用权限，仅告知上次输出校验未通过的结构/引用约束）。
2. `hr_agent/evaluation.py`：
   - 在 `EvaluationService.process()` 中：首次 `validate_model()` 抛出 `EvaluationError("invalid_model_output")` 时，保留首次原始输出或记录修正计数，最多执行 **1 次** 修正调用；修正后重新保存受保护的 `.evaluation.json` 对象并再次执行 `validate_model()`；若仍失败，绝不发布评分，走既有 `self.fail(run, lease, error.code, raw_key)`。
   - 对 `provider_unavailable` / `provider_rejected` / `evaluator_version_changed` 不走结构修正，保持原有重试/失败策略。
3. `hr_agent/runtime.py`：
   - 在 `build_evaluation()` 中透传 `os.environ.get("HR_AGENT_MODEL_PROVIDER", "gateway")`。
4. `docs/architecture/evaluation.md` & `.env.example`：
   - 补充 `HR_AGENT_MODEL_PROVIDER` 配置说明与单次结构修正行为。
5. `tests/test_evaluation.py`：
   - 新增纯单测覆盖：
     - OpenAI-Compatible 请求体构造与响应解析（使用本地 stub/mock transport，不访问外网）、HTTPS 校验、超长响应/非法 JSON 拒绝；
     - 首次模型输出引用伪造/缺失分数 → 单次修正后返回合法结构 → 成功完成评估；
     - 首次及修正后均非法 → 恰好调用模型 2 次、拒绝发布分数、错误码为 `invalid_model_output` 且保留原始输出文件。

### 约束
- 技术栈：仅使用 Python 标准库与现有依赖，**禁止引入 `openai`/`httpx` 到生产依赖中**。
- 严格遵循 `hr_agent/evaluation_rules.py` 现有规则：未知证据绝不打分、引用必须命中本次快照允许的 `evidence_id` 且逐字存在于原文中。
- 不修改数据库 schema，不改分流或前端代码，不提交 commit。

### 验收命令
1. `python -m compileall -q hr_agent tests`
2. `python -m pytest -q -rs tests/test_evaluation.py`
3. `python -m hr_agent.benchmark tests/fixtures/screening-baseline.json`
4. 若本机配置了 `HR_AGENT_TEST_DSN`，运行全量 `python -m pytest -q -rs --strict-markers`

改完后自己跑上述全部验收命令，并把完整真实输出贴进你的最终报告。
```

---

### T3 提示词：真实简历解析增强与硬性条件可选词项匹配

```markdown
你正在 `E:\实习简历\hr-agent` 仓库工作。请实现任务 **T3：真实简历解析增强与硬性条件可选词项匹配**。

### 目标
提升系统对真实中英文 PDF/DOCX 简历的解析覆盖率与硬性条件规则匹配实用性，同时**100% 保持证据逐字定位、保守判定（缺失绝不误判为不满足）以及既有接口/规则向后兼容**。

### 需要修改的文件
1. `hr_agent/resume.py`：
   - 扩展 `HEADINGS` 覆盖常见中英文简历小节标题变体（如 `个人技能`、`技术栈`、`核心技能`、`实习经历`、`项目经验`、`教育背景`、`Professional Experience`、`Education Background`、`Core Skills` 等，以及带编号/符号前缀如 `一、工作经历`、`2. 项目经历`）。
   - 支持行内带冒号的技能/教育/联系方式提取（如 `邮箱：a@b.com | 手机：13800138000` 或正文中无标签前缀的独立邮箱/手机号），同时严格计算并保留精确的 `start`/`end` 字符偏移和页码/段落/表格定位；不编造文本。
   - 更新 `PARSER_VERSION` 为新版本号（如 `"literal-sections-v2"`），保留 `MAX_BYTES`、`MAX_TEXT` 与加密/超页保护。
2. `hr_agent/evaluation_rules.py` 与 `hr_agent/jobs_api.py`：
   - 在 `HardRule` 和 `Requirement` 中新增可选字段 `matchMode`（`Literal["exact", "token"] = "exact"`，数据库 `rule_config` JSON 中可选保存 `"matchMode"`）。
   - `matchMode == "exact"` 时行为与现网 100% 一致（向后兼容）。
   - `matchMode == "token"` 时：在忽略大小写的基础上，支持在常见分隔符/空白/标点（如 `,` `、` `/` `|` `;` 括号、空白）边界上精确词项匹配（避免子串误匹配，例如 `accept: ["Go"]` 不得误匹配 `"Google"` 或 `"Django"`；`accept: ["Java"]` 不得误匹配 `"JavaScript"`；`C++`、`C#`、`Node.js` 等含符号技能也能准确匹配）。
   - 仍严格区分 `met` / `unmet` / `unknown` / `conflict`：同时命中 `accept` 与 `reject` 判 `conflict`，未命中任何词项判 `unknown`（绝不判 `unmet`）。
3. `hr_agent/benchmark.py` 与 `tests/fixtures/screening-baseline.json`：
   - 保留原有 7 条样例不动（确保回归对比连续），新增针对 `token` 匹配边界（如多技能行命中 `Python`、子串防误伤 `JavaScript` 不匹配 `Java`、同段冲突与缺失）的基线样例，使 `benchmark.py` 支持读取样例级可选规则配置。
4. `tests/test_ingest.py`、`tests/test_evaluation.py`、`tests/test_benchmark.py`：
   - 补充中英文真实形态简历解析测试（含多技能同行、带编号小节、内联邮箱/电话、扫描无文本 PDF 告警）和 `token` 匹配防误伤测试（`Go`/`Google`、`Java`/`JavaScript`、`C++`、`Python/PostgreSQL`）。

### 约束
- 禁止引入 OCR 或 LLM 参与简历解析；所有提取结果必须是原文逐字子串且带准确定位。
- 禁止破坏既有 `tests/test_ingest.py`、`tests/test_evaluation.py`、`tests/test_routing.py`、`tests/test_mvp_flow.py` 中对 `exact` 模式的断言。
- 不修改数据库迁移文件，不提交 commit。

### 验收命令
1. `python -m compileall -q hr_agent tests`
2. `python -m pytest -q -rs tests/test_ingest.py tests/test_evaluation.py tests/test_benchmark.py`
3. `python -m hr_agent.benchmark tests/fixtures/screening-baseline.json`（确认 `failures == []` 且 `missingMisclassifiedAsUnmet == 0`）
4. 若本机配置了 `HR_AGENT_TEST_DSN`，运行全量 `python -m pytest -q -rs --strict-markers`

改完后自己跑上述全部验收命令，并把完整真实输出贴进你的最终报告。
```

---

### T4 提示词：HR 人工验证证据录入与拒绝测试/超时流转（MVP-06）

```markdown
你正在 `E:\实习简历\hr-agent` 仓库工作。请实现任务 **T4：HR 人工验证证据录入与拒绝测试/超时流转（MVP-06 闭环）**。

### 目标
补齐 MVP-06 缺失的 HR 侧业务闭环：
1. 允许有岗位授权的 HR 为指定申请录入**带来源说明的人工验证证据**（写入 `recruitment.evidence_items` 且 `reviewer_id` 非空），供后续评估快照（`hr_agent/evaluation.py:64-69`）直接引用。
2. 允许有岗位授权的 HR 查询申请的待验证问题列表（`recruitment.verification_requests`），并将待验证项标记为 `declined`（候选人拒绝测试/拒绝验证，作为独立事实记录，不产生固定能力扣分）或 `expired`（联系超时），同时写入审计日志。

### 需要新建/修改的文件
1. 新建 `database/migrations/0008_manual_verification.sql`：
   - 为 `evidence_items` 增加可选幂等支持（或复用现有 `hr_command_receipts` 表记录 HR 写命令幂等，优先评估复用 `hr_command_receipts` 以减少表变更；若新增列/约束需满足强制 RLS 与现有 `CHECK (num_nonnulls(resume_id, response_id, reviewer_id) = 1)`）。
   - 如需要记录拒绝/超时的原因备注，可在 `verification_requests` 增加可选列（如 `resolution_note text`、`resolved_at timestamptz`、`resolved_by bigint` 外键到 `org_memberships`）并加合适 CHECK 约束。
2. 修改 `database/roles/hr_runtime.sql`：
   - 为受限运行时角色授予执行上述操作所需的最小权限（例如 `SELECT, INSERT` on `evidence_items`、`SELECT, UPDATE(status, ...)` on `verification_requests`、`SELECT, INSERT` on `hr_command_receipts`——先核对现有 `database/roles/*.sql`，绝不授予 `DELETE`）。
3. 修改 `hr_agent/hr_review.py` 与 `hr_agent/hr_api.py`：
   - 新增以下岗位授权保护路由（位于 `/api/v1/organizations/{org_id}/applications/{application_id}` 下，所有 POST 必须校验 `Idempotency-Key` 并处理 `409 idempotency_conflict`）：
     - `GET /applications/{application_id}/verification-requests`：返回该申请的验证问题列表（含 `id`, `questionKey`, `question`, `status`, `responses` 轮次摘要）。
     - `POST /applications/{application_id}/verification-requests/{request_id}/status`：将 `pending` 状态标记为 `declined` 或 `expired`，必填 `reason`，校验申请未撤回，记录 `audit_logs`；拒绝测试不修改任何评分，保留待验证事实。
     - `POST /applications/{application_id}/evidence`：录入 HR 人工验证证据，输入 `excerpt`（1～8000 字符）、`source`（如 `"phone_screen"` / `"reference_check"` / `"manual_verification"`）、`note`（必填理由）；写入 `evidence_items(reviewer_id=reviewer, locator={"source": ..., "verifiedBy": str(reviewer)}, excerpt=...)` 并记录 `audit_logs`。
4. 修改 `docs/architecture/api-contracts.md`：
   - 在 HR 路径表补充上述 3 个接口的契约定义。
5. 修改 `tests/test_hr_review.py`（及如需要补充 `tests/test_mvp_flow.py`）：
   - 覆盖：HR 录入人工验证证据 → 触发新评估 → 评估快照自动纳入 `field="verified"` 的证据并可被硬性条件/模型引用；
   - 覆盖：将 `verification_request` 标记为 `declined` → 状态落库、写审计、重复提交幂等、同键异参返回 `409 idempotency_conflict`、不生成虚假能力扣分；
   - 覆盖：无岗位授权 HR / 跨组织 / 已撤回申请的权限与状态拒绝。

### 约束
- 遵循现有代码风格（`hr_agent/hr_review.py`、`hr_agent/hr_api.py` 的 Pydantic `Input`、事务封装 `self.intake.transaction(org_id)` 和 `self.authorized_application`）。
- 禁止修改既有迁移 `0001`～`0007`。
- 不修改前端文件（前端接入在 T7 完成），不提交 commit。

### 验收命令
1. `python -m compileall -q hr_agent tests`
2. 在空测试库应用全部迁移（含 `0008`）与角色脚本，运行 `database/tests/core_invariants.sql`
3. 设置 `HR_AGENT_TEST_DSN`，运行 `python -m pytest -q -rs tests/test_hr_review.py tests/test_evaluation.py tests/test_mvp_flow.py`

改完后自己跑上述全部验收命令，并把完整真实输出贴进你的最终报告。
```

---

### T5 提示词：个人数据删除请求与独立受控清理闭环（MVP-12）

```markdown
你正在 `E:\实习简历\hr-agent` 仓库工作。请实现任务 **T5：个人数据删除请求与独立受控清理闭环（MVP-12 / AT-12）**。

### 目标
基于 `database/migrations/0001_init.sql` 已定义的 `recruitment.data_erasure_requests` 表，实现合规的个人数据删除申请、独立受控清理执行器和清理回执查询：
- 严格遵循 `docs/architecture/security-and-tenancy.md` 与 `schema-review.md`：**普通运行时角色严禁获得 `DELETE` 权限**；删除申请可由授权 HR/管理员提交，但实际清理动作只能由独立受控的 `erasure_operator` 数据库角色与 CLI 执行器完成。
- 清理必须盘点并处理：私有对象目录中的原文件（`.original`）、解析文本（`.parsed.json`）、模型原始输出（`.evaluation.json`）以及数据库中的个人明文/派生引用，最终输出可追溯的 `result_summary` 回执，且删除后历史证据下载接口返回 `410 evidence_unavailable`，历史评估摘要与审计记录保留。

### 需要新建/修改的文件
1. 新建 `database/migrations/0009_erasure_workflow.sql`：
   - 核对 `data_erasure_requests` 现有列（`org_id, id, candidate_id, status, requested_at, completed_at, result_summary`），补充需要的列：如 `requested_by bigint`（外键 `org_memberships`）、`reason text NOT NULL`、`request_key text`、`request_fingerprint text`、`UNIQUE(org_id, candidate_id, request_key)`。
   - 如需要把已删除的原件对象键置空或记录擦除标记（核对 `resumes.object_key`、`candidate_processing_records.parsed_object_key`、`evaluation_runs.output_object_key` 是否允许置空或增加 `erased_at timestamptz` 列，避免违反 `0001_init.sql` 的 NOT NULL / 不可变触发器！**务必先通读 `0001_init.sql` 中的触发器与 CHECK 约束**）。
2. 新建 `database/roles/erasure_operator.sql`：
   - 定义独立的数据处理/清理角色授权脚本（使用 `:"erasure_role"` 参数），只授予完成脱敏/擦除和更新 `data_erasure_requests`、`audit_logs` 所需的最小权限。
3. 修改 `database/roles/hr_runtime.sql`：
   - 仅授予 `SELECT, INSERT` on `data_erasure_requests`（严禁授予 `DELETE` 权限）。
4. 新建 `hr_agent/erasure.py`：
   - `ErasureService`：
     - `create_request(actor, job_id, candidate_id, key, reason)`：校验岗位 HR 授权、候选人归属该岗位，幂等创建 `pending` 删除请求并记审计。
     - `get_request(actor, job_id, request_id)`：按权限查询删除状态及 `result_summary`。
   - `ErasureExecutor`（独立 CLI `python -m hr_agent.erasure --org <id> --request <id>`，连接串读 `HR_AGENT_ERASURE_DSN`）：
     - 将请求置为 `running`；
     - 盘点该候选人在本组织内的全部关联资源：原件对象（`resumes`）、解析文本（`candidate_processing_records`）、评估原始输出（`evaluation_runs.output_object_key`）、申请记录（未撤回的先置撤回并取消未派发外联与排队任务）、`candidate_identity_keys` 与联系方式明文；
     - 安全删除私有对象目录中对应文件（记录每个类别已删数量与不存在数量，不泄露明文）；
     - 在事务内完成数据库脱敏/清理（保留审计日志和评估摘要骨架）、写入结构化 `result_summary`、将请求置为 `completed` 并写 `completed_at` 与 `audit_logs`。
5. 修改 `hr_agent/hr_api.py`、`hr_agent/runtime.py`、`docs/architecture/api-contracts.md`：
   - 挂载：
     - `POST /api/v1/organizations/{org_id}/jobs/{job_id}/candidates/{candidate_id}/erasure-requests`（201，需 `Idempotency-Key`）
     - `GET /api/v1/organizations/{org_id}/jobs/{job_id}/erasure-requests/{request_id}`（200）
6. 新建 `tests/test_erasure.py`：
   - 验证 AT-12 完整链路：投递简历 → 解析评估 → HR 提交删除请求 → 校验普通运行时角色执行 `DELETE` 仍被 PostgreSQL 拒绝 → 运行 `ErasureExecutor` 清理 → 校验原件/解析文件/模型原始文件已从对象目录物理删除、`result_summary` 列出盘点项与结果、原件下载 API 返回 `410 evidence_unavailable`、历史评估摘要与审计仍可查、候选人不会再被新评估或外联。

### 约束
- 绝对不能放宽普通运行时角色（`hr_agent_runtime`）的权限；不得破坏 `0001_init.sql` 中的历史不可变性和 RLS 强制策略。
- 不修改既有迁移 `0001`～`0008`，不提交 commit。

### 验收命令
1. `python -m compileall -q hr_agent tests`
2. 在空测试库应用全部迁移（含 `0009`）与角色脚本，运行 `database/tests/core_invariants.sql`
3. 设置 `HR_AGENT_TEST_DSN`，运行 `python -m pytest -q -rs tests/test_erasure.py tests/test_hr_review.py tests/test_evaluation.py`

改完后自己跑上述全部验收命令，并把完整真实输出贴进你的最终报告。
```

---

### T6 提示词：管理员成员、岗位授权撤销与渠道账号管理（MVP-11）

```markdown
你正在 `E:\实习简历\hr-agent` 仓库工作。请实现任务 **T6：管理员成员、岗位授权撤销与渠道账号管理（MVP-11 闭环）**。

### 目标
落地 `docs/architecture/security-and-tenancy.md` 权限矩阵中缺失的管理员能力与岗位权限撤销闭环，满足安全验收要求：
- 管理员仅可管理本组织的成员关系、岗位 HR 授权/撤销以及邮件渠道账号配置；
- **无岗位授权的管理员不能读取岗位候选人资料、证据或执行招聘决策**；
- **被撤销岗位授权的 HR 立即丧失对该岗位资源的访问权限**。

### 需要新建/修改的文件
1. 新建 `database/migrations/0010_admin_governance.sql`：
   - 为 `job_hr_grants` 增加 `revoked_at timestamptz`（或支持受控撤销标记，避免破坏“运行时角色无 DELETE”原则），并更新 `recruitment.intake_job_hr(text, bigint, bigint)` 函数增加 `AND g.revoked_at IS NULL` 校验；同时更新相关查询确保已撤销授权立即失效（请检查 `hr_agent/jobs.py` 中直接查询 `job_hr_grants` 的 SQL 同步加 `revoked_at IS NULL`）。
   - 新增 `SECURITY DEFINER` 函数 `recruitment.org_admin(subject text, wanted_org bigint) RETURNS bigint`，校验 `wanted_org = recruitment.request_org_id()` 且 `org_memberships.role = 'admin'` 且 `active = true`。
2. 新建 `database/roles/admin_runtime.sql`：
   - 授予受限角色或独立管理角色对 `org_admin(...)`、`org_memberships`、`job_hr_grants`、`communication_accounts`、`audit_logs` 的最小读写权限（无 `DELETE`、无表所有者、无绕过 RLS）。注意核对 `users` 表的受控写入策略（管理员按 `subject_id` 关联已有或新用户时通过窄范围 `SECURITY DEFINER` 函数封装，不直接开放整表 `users` 读取）。
3. 修改 `hr_agent/auth.py`：
   - 在 `TokenCodec.verify()` 的 `actor.kind` 白名单中增加 `"admin"`（保持 `"hr"`, `"candidate"`, `"receipt"` 完全兼容）。
4. 新建 `hr_agent/admin.py` 与 `hr_agent/admin_api.py`：
   - 在 `/api/v1/organizations/{org_id}/admin` 下提供管理员接口（仅 `actor.kind == "admin"` 且通过 `org_admin()` 校验；所有写接口需 `Idempotency-Key` 并写 `audit_logs` 含 `actor_kind='admin'`）：
     - `GET /admin/members`、`POST /admin/members`（添加或更新成员角色/启停 `active`）
     - `GET /admin/jobs/{job_id}/grants`、`POST /admin/jobs/{job_id}/grants`（授予或恢复岗位 HR 权限）、`POST /admin/jobs/{job_id}/grants/{user_id}/revocations`（撤销岗位 HR 权限，写 `revoked_at = now()`）
     - `GET /admin/communication-accounts`、`POST /admin/communication-accounts`（注册授权发件账号，仅存 `provider`, `externalKey`, `credentialRef`，严禁接收或存储明文密码/API Token）、`POST /admin/communication-accounts/{account_id}/deactivations`
5. 修改 `hr_agent/api.py`、`hr_agent/jobs.py`、`hr_agent/runtime.py`、`docs/architecture/security-and-tenancy.md`：
   - 在 `create_app` 挂载管理员路由；确保 `hr_agent/jobs.py` 列出岗位时过滤 `g.revoked_at IS NULL`；更新文档。
6. 新建 `tests/test_admin_and_security.py`：
   - 按 `docs/architecture/security-and-tenancy.md:33` 构造**双组织、同组织双岗位、无岗位授权管理员、被撤销岗位权限的 HR、候选人凭证**：
     - 验证管理员可配置成员、授予/撤销岗位权限、配置邮件渠道账号；
     - 验证无岗位授权的管理员访问岗位候选人、证据、审核、决策 API 全部被拒（404/403）；
     - 验证 HR 被撤销岗位授权后，使用未过期的原 Bearer Token 再次请求岗位/申请/证据/原件下载全部立即被拒；
     - 验证跨组织管理请求被 RLS 与 `org_admin()` 彻底隔离；
     - 验证 `communication_accounts` 不落明文凭据且所有管理操作均有 `audit_logs`。

### 约束
- 不允许管理员接口暴露其他组织的 `users` 列表；不授予任何运行时角色 `DELETE` 权限。
- 不修改既有迁移 `0001`～`0009`，不提交 commit。

### 验收命令
1. `python -m compileall -q hr_agent tests`
2. 在空测试库应用全部迁移（含 `0010`）与角色脚本（含 `admin_runtime.sql`），运行 `database/tests/core_invariants.sql`
3. 设置 `HR_AGENT_TEST_DSN`，运行 `python -m pytest -q -rs tests/test_admin_and_security.py tests/test_jobs_and_web.py tests/test_ingest.py`

改完后自己跑上述全部验收命令，并把完整真实输出贴进你的最终报告。
```

---

### T7 提示词：HR 工作台前端功能补全与展示优化

```markdown
你正在 `E:\实习简历\hr-agent` 仓库工作。请实现任务 **T7：HR 工作台前端功能补全与展示优化**。

### 目标
在不引入任何前端打包构建工具的前提下，将后端已有且已验收的核心 HR 能力完整接入同源 Web 工作台（`hr_agent/web/workbench.html`、`workbench.js`、`styles.css`），消除英文原始状态码与缺失描述等体验缺陷，并用 Playwright 浏览器测试验证。

### 需要修改的文件
1. `hr_agent/evaluation.py`：
   - 在 `EvaluationService.get()` 返回中，以**向后兼容的增量字段**补充：
     - `requirements` 每项增加 `description`、`kind`（通过 JOIN `job_requirements` 获取）；
     - `dimensions` 每项增加 `name`（`job_evaluation_dimensions.name` 已有 JOIN）。
   - 不得删除或改名任何既有返回字段。
2. `hr_agent/web/workbench.html`、`hr_agent/web/workbench.js`、`hr_agent/web/styles.css`：
   - **岗位管理补全**：
     - 岗位操作栏增加「关闭岗位」按钮（输入理由，调用 `POST /jobs/{jobId}/closures`）。
     - 岗位新建/编辑弹窗支持：薪资范围（选填最低/最高）、硬性条件（含描述、可选反面排除词 `reject`、可选 `matchMode`）、软性/加分条件（每行一项）、以及可增减的多评分维度（名称、评分标准、权重）。
   - **候选人队列筛选与状态展示**：
     - 增加按分流队列（全部 / HR 审核 / 待补充信息 / 人工复核）和按状态（全部 / 处理中 / 已决策 / 已撤回）筛选，调用 `GET /jobs/{jobId}/applications?route=...&status=...`。
     - 评估区域完整展示每条要求的中文 `kind` 标签、`description`、中文结论、理由及可点击证据；维度卡片展示维度 `name`、分数、优势、不足与证据原文。
   - **候选人操作闭环**：
     - 接入「手动发起评估」（`POST /applications/{id}/evaluations`）。
     - 接入「覆盖分流」（展示 `GET /applications/{id}/routing-decisions` 历史，支持提交 `POST /applications/{id}/routing-decisions`）。
     - 接入「人工验证证据与待验证问题」（消费 T4 接口：查看 `verification-requests`、标记拒绝测试/超时、录入 HR 人工验证证据）。
     - 接入「代录候选人撤回」（`POST /jobs/{jobId}/applications/{id}/withdrawals`）。
     - 接入「候选人合并复核」面板（支持输入源/目标候选人 ID、选择合并或拒绝与理由，调用 `POST /jobs/{jobId}/candidate-merge-reviews`）。
   - **邮件与任务控制补全**：
     - 开启邮件会话表单增加标准追问主题多选框（`interest` 意向、`salary_expectation` 薪资期望、`start_date` 到岗时间）。
     - 邮件草稿状态翻译为中文（草稿 / 派发中 / 待核对 / 已发送 / 发送失败 / 已取消），除「批准此版本」外增加「驳回此版本」（`decision: "denied"`，必填理由）。
     - 展示关联 `taskId`（如有）并提供「查询任务状态」及「暂停 / 恢复 / 取消」操作（调用 `GET /tasks/{taskId}` 与 `POST /tasks/{taskId}/transitions`）。
   - **审计日志面板**：
     - 岗位工作区底部增加可展开的「操作审计记录」区域，调用 `GET /jobs/{jobId}/audit-events` 展示操作者、动作、理由与时间。
3. `tests/test_browser_workbench.py`：
   - 保留现有 `test_browser_job_publication_and_mobile_application` 全部断言。
   - 新增或扩展浏览器端到端验收：覆盖队列筛选、查看要求描述与证据原文、复核与推进决定、关闭岗位或审计日志查看，确保无控制台报错（`pageerror`）、无未捕获请求错误，且移动端与桌面端均满足无横向溢出。

### 约束
- 保持零前端构建链（纯 HTML / CSS / 原生 ES Module），严格兼容 `hr_agent/web_views.py` 的 CSP（`default-src 'self'; object-src 'none'; frame-ancestors 'none'`），禁止使用内联 `<script>`、内联 `onclick` 或外部 CDN 资源。
- 严禁使用 `innerHTML` 拼接用户输入、简历文本或邮件正文（防 XSS，继续使用 `textContent` / `document.createElement` 风格的 `node()` 辅助函数）。
- 不提交 commit。

### 验收命令
1. `python -m compileall -q hr_agent tests`
2. 设置 `HR_AGENT_TEST_DSN`，运行 `python -m pytest -q -rs tests/test_jobs_and_web.py tests/test_evaluation.py`
3. 设置 `HR_AGENT_TEST_DSN` 与 `HR_AGENT_RUN_BROWSER=1`，运行 `python -m pytest -q -rs tests/test_browser_workbench.py`

改完后自己跑上述全部验收命令，并把完整真实输出贴进你的最终报告。
```

---

### T8 提示词：邮件渠道可插拔适配、本地联调沙箱与试点对比基准（MVP-07/08/15）

```markdown
你正在 `E:\实习简历\hr-agent` 仓库工作。请实现任务 **T8：邮件渠道可插拔适配、本地联调沙箱与试点对比基准（MVP-07/08/15 收口）**。

### 目标
1. 为 `hr_agent/mail_gateway.py` 提供清晰的可插拔渠道适配接口与本地开发/联调专用沙箱服务（仅限本地测试显式启动，绝不削弱生产 HTTPS 强制校验），使团队无需等待生产邮件供应商即可在本地完整演练「审批 → 派发 → 超时核对 → 签名入站回调 → 接管中断」。
2. 扩展 `hr_agent/benchmark.py` 支持 MVP-15 要求的「人工标注 vs Agent 辅助」试点对比报表（单份处理耗时、硬性条件一致率、缺失误判为不满足次数、分流一致率），提供合成试点对比样例文件并跑通全仓库全部质量门禁。

### 需要新建/修改的文件
1. `hr_agent/mail_gateway.py`：
   - 保持 `MailGateway` 对 `HR_AGENT_MAIL_GATEWAY_URL` 的生产 HTTPS 强制校验不变；
   - 抽取清晰的协议/抽象基类 `MailProvider`（`send(payload) -> MailOutcome`、`reconcile(payload) -> MailOutcome`），新增可选工厂 `build_mail_gateway(...)`（支持 `HR_AGENT_MAIL_PROVIDER=gateway` 默认值，及显式扩展点便于项目所有者拍板供应商后快速接入 Resend / SES / SMTP-API，不臆造未确认供应商的私有 SDK 依赖）。
2. 新建 `hr_agent/dev_gateways.py`：
   - 提供**仅用于本地开发与联调演示**的轻量模拟服务端（使用 Python 标准库 `http.server` 或 FastAPI 独立进程，不挂载在生产主应用上）：
     - 模拟模型网关（返回符合 `ModelResult` Schema、基于输入 `evidence` 逐字引用的确定性评估 JSON）；
     - 模拟邮件网关（支持 `/send`、`/reconcile`，支持通过查询参数或配置模拟 `sent` / `unknown` 超时 / `failed`，以及辅助命令向主服务发送带合法 `X-HR-Timestamp` + `X-HR-Signature` HMAC-SHA256 签名的入站回复）。
   - 仅当开发者显式设置本地测试开关（例如 `HR_AGENT_ALLOW_INSECURE_LOCAL_GATEWAY=1` 且目标主机必须是 `127.0.0.1` 或 `localhost`）时，`EvaluationGateway` 与 `MailGateway` 才允许回环 HTTP 连接；任何非回环地址或未设置该开关时仍严格强制 HTTPS。
3. 修改 `hr_agent/benchmark.py` 与新建 `tests/fixtures/pilot-comparison-sample.json`：
   - 保持 `python -m hr_agent.benchmark tests/fixtures/screening-baseline.json` 输出格式与行为 100% 兼容。
   - 新增可选子命令或参数 `--pilot-compare <file>`：读取带有人工耗时（`manualElapsedMs`）、人工标注硬条件/分流结论及系统实测结果的标注样例集，输出符合 MVP-15 / `docs/architecture/qa.md:26` 的对比指标：人工中位耗时 vs Agent 辅助耗时、硬性条件一致率、分流一致率、缺失误判为不满足次数、以及按样本 ID 的差异明细。
4. 修改 `tests/test_agent_tasks.py`、`tests/test_benchmark.py`、`docs/architecture/qa.md`、`.env.example`：
   - 补充测试：非回环 HTTP 网关仍被拒绝、显式开关下仅允许回环地址、本地沙箱签名入站回调与超时核对闭环、试点对比基准输出校验。
   - 在 `docs/architecture/qa.md` 补充本地端到端联调命令与试点样本对比运行说明。

### 约束
- 禁止引入新第三方依赖；严禁放宽生产环境下对非回环地址的 HTTPS 与禁用重定向安全策略。
- 严禁在 `hr_agent/dev_gateways.py` 或测试中硬编码任何真实生产凭据或真实候选人个人数据。
- 不提交 commit。

### 验收命令
1. `python -m compileall -q hr_agent tests scripts`
2. 在新建空测试库上跑通完整门禁（可通过 T1 的 `scripts/verify_local.py` 或逐条执行）：
   - 全部迁移 `database/migrations/*.sql` + 全部角色脚本 `database/roles/*.sql` + `database/tests/core_invariants.sql`
   - `HR_AGENT_TEST_DSN=<test_dsn> python -m pytest -q -rs --strict-markers`（0 failed，数据库集成测试 0 skipped）
   - `HR_AGENT_TEST_DSN=<test_dsn> HR_AGENT_RUN_BROWSER=1 python -m pytest -q -rs tests/test_browser_workbench.py`
   - 在独立并发库执行 `python database/tests/concurrent_transactions.py`（4/4 PASS）
   - `python -m hr_agent.benchmark tests/fixtures/screening-baseline.json`
   - `python -m hr_agent.benchmark --pilot-compare tests/fixtures/pilot-comparison-sample.json`

改完后自己跑上述全部验收命令，并把完整真实输出贴进你的最终报告。
```

---

## 五、风险与需要项目所有者决定的问题

### 5.1 需要项目所有者尽快拍板的问题

| 编号 | 问题 | 当前状态 / 影响范围 | 建议选项 |
| --- | --- | --- | --- |
| **D1** | **Git 仓库归属与版本管理恢复** | 当前目录 `E:\实习简历\hr-agent` 没有 `.git` 目录，无法追踪提交和跑 GitHub Actions | 确认是从 `https://github.com/Muiesya/hr-agent` 重新 clone/同步，还是在本地初始化并关联远端；顺便确认是否清理根目录的 `electric-sql-pglite-0.6.2.tgz` 和更新/归档旧规划文件 `hr-agent-github-issues-and-db01-plan.md` |
| **D2** | **生产模型供应商选型** | `hr_agent/model_gateway.py` 目前只认自定义 HTTPS 协议；T2 计划增加 OpenAI-Compatible 适配 | 拍板首版试点使用的真实 LLM 供应商（如 OpenAI 兼容网关 / DeepSeek / 通义 / Anthropic 等）及模型版本、数据不出境/隐私合规要求 |
| **D3** | **生产邮件服务商选型与回执能力** | `hr_agent/mail_gateway.py` 依赖 `/send`、`/reconcile` 和入站签名 Webhook；MVP-08 要求超时后可核对发信状态 | 拍板具体邮件服务商（如企业微信邮箱 / 阿里企业邮 / Resend / AWS SES / SendGrid 等）；若所选服务商不支持服务端状态查询（reconcile），则按 `system-overview.md:51` 明确超时未知结果一律转 HR 人工核对 |
| **D4** | **个人数据保留期与删除边界（影响 T5）** | `schema-review.md:48` 与 `hr-agent-mvp-spec.md:117` 待确认 | 确认：简历原件/解析文本/邮件的默认保留天数、候选人申请删除后历史推荐报告与 `audit_logs` 是否保留脱敏摘要、谁有权限触发和执行删除（HR 提交 + 独立运维执行器，还是仅管理员提交） |
| **D5** | **硬性条件例外与多 HR 协作规则（影响 T6/T7）** | `hr-agent-mvp-spec.md:118-119` 与 `schema-review.md:47,49` 待确认 | 确认：硬性条件明确不满足时是否允许高级别角色“例外放行”进入推荐（目前数据库和后端一律禁止进入默认推荐）；同组织多个 HR 是否默认只看各自被授权的岗位，以及是否允许跨岗位共享候选人联系方式 |
| **D6** | **首版是否启用 HR 偏好自动建议** | 表 `preference_adjustment_proposals` 已建但未启用（`schema-review.md:50` 明确要求“产品决策前不得应用于排序”） | 建议首版**不启用**自动权重调整，仅保留反馈事件记录，等试点数据积累后再在 v2 开启；请项目所有者最终确认 |
| **D7** | **试点标注样本规模与上线质量阈值（影响 T8 / MVP-15）** | `qa.md:26,34` 要求真实授权 HR 标注样本对比后再定上线阈值 | 确认首轮试点使用多少份授权标注简历（如 30～50 份）、可接受的单份端到端耗时上限、硬条件一致率目标与缺失误判容忍度（建议仍坚持缺失误判为不满足 = 0） |

### 5.2 主要技术与交付风险

1. **数据库迁移编号串行冲突风险**：T4、T5、T6 分别新增 `0008`、`0009`、`0010` 迁移脚本；若并行交给多个 Codex 实例执行，必须严格锁定各自编号且在合入前重新在干净空库顺序跑通 `0001`～`0010` 及 `core_invariants.sql`。
2. **PostgreSQL 触发器与历史不可变约束碰撞风险（重点关注 T5）**：`0001_init.sql` 对已发布岗位版本、已完成评估与历史记录设置了严格的不可变保护和外键 `RESTRICT`；实现 T5 数据删除时务必先通读 `0001_init.sql` 触发器，优先通过清理外部对象文件 + 受控脱敏/独立擦除标记完成，严禁直接破坏历史推荐和审计完整性。
3. **真实简历格式多样性风险（重点关注 T3）**：多栏 PDF、图片扫描件、非标准排版简历仅靠 `pypdf` 文本提取仍可能出现字段缺失或乱序；必须坚持“提取不到就标 `unknown` 交人工或补问，绝不脑补、绝不把缺失判为不满足”的底线。
4. **本地嵌入式依赖与标准虚拟环境分裂风险**：目前本机依赖放在 `.local-db01-runtime/py` 中，容易造成“本地某目录能跑、换环境或 CI 报错”。建议在执行 T1 前先在标准 `.venv` 执行一次 `python -m pip install -e ".[test,browser]"`（由人工或允许安装依赖的环节完成）以对齐 `pyproject.toml`。
