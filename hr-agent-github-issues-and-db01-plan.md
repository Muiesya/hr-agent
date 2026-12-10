# HR Agent — GitHub Issues 与当前执行计划

> 仓库：<https://github.com/Muiesya/hr-agent>
> 日期：2026-12-07
> 当前执行任务：[#3 DB-01 — 审查并定稿 37 张核心业务表与 ER 模型](https://github.com/Muiesya/hr-agent/issues/3)

## 1. 当前仓库状态

- 默认分支：`main`
- 当前可见文件：`README.md`（内容为 `# hr-agent`）
- 创建任务前：0 个 Issue、0 个 Pull Request
- 本次已创建 10 个 Issues，见下方清单。

## 2. 产品基线

HR Agent 的候选人处理采用三路分流：

1. 证据充分：进入 HR 审核。
2. 关键信息缺失：向候选人补问。
3. 证据冲突，或明确不满足硬性条件：进入人工复核。

评分必须可追溯到候选人的具体回答或原始资料，记录问题编号/回答轮次（如适用）、证据、评分理由和不足。证据不足时必须明确标记，不得编造理由。

## 3. GitHub Issue 清单

| 编号 | Issue | 目的 |
|---|---|---|
| #1 | [MVP-EPIC：HR Agent MVP 交付路线图与任务总览](https://github.com/Muiesya/hr-agent/issues/1) | 总览与依赖顺序 |
| #2 | [SPEC-01：固化 MVP 需求与三路分流规则](https://github.com/Muiesya/hr-agent/issues/2) | 需求基线、角色、状态与边界 |
| #3 | [DB-01：审查并定稿 37 张核心业务表与 ER 模型](https://github.com/Muiesya/hr-agent/issues/3) | 当前执行任务：数据库审查 |
| #4 | [ARCH-01：定义系统模块边界、API 契约与权限模型](https://github.com/Muiesya/hr-agent/issues/4) | 系统架构、API、鉴权和租户隔离 |
| #5 | [INGEST-01：候选人资料与简历接入、解析和去重](https://github.com/Muiesya/hr-agent/issues/5) | 资料导入、解析、来源和去重 |
| #6 | [EVAL-01：实现有证据绑定的岗位匹配与评分](https://github.com/Muiesya/hr-agent/issues/6) | 可解释评估与证据链 |
| #7 | [ROUTE-01：实现候选人三路分流决策](https://github.com/Muiesya/hr-agent/issues/7) | 规则决策、人工覆盖和幂等 |
| #8 | [HR-01：实现 HR 审核、推荐与最终决策闭环](https://github.com/Muiesya/hr-agent/issues/8) | HR 审核、反馈与最终决策 |
| #9 | [AGENT-01：实现 Agent 任务编排、步骤追踪与失败恢复](https://github.com/Muiesya/hr-agent/issues/9) | 任务状态机、重试、恢复和审计 |
| #10 | [QA-01：建立核心流程测试与评估基准](https://github.com/Muiesya/hr-agent/issues/10) | 自动化测试、评估集和 CI |

## 4. 推荐执行顺序

`#2 SPEC-01 → #3 DB-01 → #4 ARCH-01 → #5 INGEST-01 → #6 EVAL-01 → #7 ROUTE-01 → #8 HR-01`

- #9 AGENT-01 可与资料接入/评估的接口设计并行，但应在核心状态与 API 契约明确后实现。
- #10 QA-01 从第一项开发开始持续跟进，不应等到最后才开始测试。

## 5. 当前 Issue：DB-01 执行 Plan

### 前置依赖

先确认 #2 SPEC-01 中的业务定义。数据库审查需要实际 PostgreSQL DDL、ER 图和数据字典作为输入。**目前 GitHub 仓库只有 README.md，尚未看到这些设计文件；因此本计划不会假定已核实字段定义。**

### 阶段 A：建立审查基线

- [ ] 收集现有 PostgreSQL DDL、ER 图、数据字典和 Spec v0.2。
- [ ] 建立 37 张表逐表清单：用途、字段、PK、FK、唯一约束、索引、租户键。
- [ ] 标注每张表对应的业务流程及上游/下游实体。

### 阶段 B：结构与约束审查

- [ ] 检查主键类型、外键完整性、关系基数和关联表。
- [ ] 检查唯一约束、CHECK 约束、NULL 语义、默认值、索引和删除策略。
- [ ] 检查组织租户隔离是否覆盖全部租户级数据及跨表引用。
- [ ] 检查候选人去重、简历版本、重复导入和幂等策略。

### 阶段 C：关键业务一致性审查

- [ ] 验证岗位/岗位版本与评估运行快照的绑定关系。
- [ ] 验证评分 → 评估维度 → 岗位要求 → 证据 → 原始材料/回答轮次的完整追溯链。
- [ ] 验证缺失证据、冲突证据、补问、人工复核和最终决策状态可表达。
- [ ] 验证 Agent 任务/步骤的重试、恢复、取消和审计记录。

### 阶段 D：修订与交付

- [ ] 修订 ER 图和数据字典，逐项记录增删表/字段/约束的理由。
- [ ] 生成 PostgreSQL 初始 DDL/迁移脚本。
- [ ] 在干净数据库执行迁移，验证约束、索引和种子数据（如有）。
- [ ] 编写租户隔离、证据追溯、幂等导入、版本快照和状态约束测试。
- [ ] 输出评审报告、未决决策和迁移注意事项。

### DB-01 验收标准

1. 37 张表逐表完成审查；任何增删改均有理由。
2. ER 图、数据字典和 DDL 三者一致。
3. 租户隔离和关键证据追溯链有自动化测试。
4. 初始迁移可在干净 PostgreSQL 数据库成功执行。
5. 所有未决产品/数据决策显式记录，不以猜测补齐。

**非范围：** DB-01 不实现业务 API、Agent 逻辑或前端界面。

## 6. 37 张表审查清单

以下为当前项目设计基线中记录的表名；需要与实际 DDL 核对，不能仅凭表名认定字段或关系正确。

### 组织与权限
- `organizations`
- `users`
- `org_memberships`

### 岗位与要求
- `jobs`
- `job_versions`
- `job_requirements`
- `job_evaluation_dimensions`

### 候选人与资料
- `candidates`
- `candidate_sources`
- `candidate_identity_keys`
- `resumes`
- `candidate_processing_records`
- `candidate_merge_events`

### 申请与评估
- `applications`
- `evaluation_runs`
- `application_requirement_assessments`
- `evidence_items`
- `requirement_evidence`
- `verification_requests`
- `verification_responses`
- `evaluation_dimension_scores`
- `evaluation_reviews`
- `evaluation_review_scores`

### HR 偏好与反馈
- `hr_preference_profiles`
- `hr_preference_weights`
- `hr_feedback_events`
- `preference_adjustment_proposals`

### 推荐与决策
- `recommendation_batches`
- `recommendation_items`
- `application_decisions`

### 沟通
- `communication_accounts`
- `communication_threads`
- `outbound_actions`
- `communication_messages`

### Agent 任务与审计
- `agent_tasks`
- `agent_task_steps`
- `audit_logs`

## 7. 本地建议目录结构

```text
hr-agent/
├─ README.md
├─ docs/
│  ├─ requirements/
│  │  └─ hr-agent-mvp-spec.md
│  ├─ architecture/
│  │  ├─ system-overview.md
│  │  ├─ api-contracts.md
│  │  ├─ security-and-tenancy.md
│  │  └─ database/
│  │     ├─ data-dictionary.md
│  │     ├─ erd.mmd
│  │     └─ schema-review.md
│  └─ plans/
│     └─ DB-01-plan.md
└─ database/
   └─ migrations/
      └─ 0001_init.sql
```

## 8. 下一步需要的原始输入

请将之前的 37 张表 PostgreSQL DDL、ER 图或包含这些内容的设计文档放入项目目录并提供给我。拿到真实结构后，才能逐表检查字段、关系、约束和索引，避免根据表名臆造数据库设计。
