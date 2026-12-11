# QA-01 验收与发布检查

## 自动化

GitHub Actions 工作流对 PR 和 main 的提交运行，创建两个独立的 PostgreSQL 17 数据库。第一个执行按顺序发现的迁移、约束 SQL、业务测试和实际 HTTP 入口的端到端验收。第二个数据库只执行会提交合成记录的多连接争用测试。真实生产凭据、邮件和候选人资料不进入 CI。

| 业务规则 | 证据 |
| --- | --- |
| 岗位版本、跨组织关联、RLS、证据来源和推荐硬条件 | `database/tests/core_invariants.sql` |
| 多连接接管、派发、岗位发布和并发防重 | `database/tests/concurrent_transactions.py` |
| PDF/DOCX、重复投递、来源保留、归并、格式失败 | `tests/test_ingest.py` |
| 满足、不满足、缺失、争议、错误引用与快照 | `tests/test_evaluation.py`、`tests/test_routing.py` |
| 人工改分、审核、推荐、幂等、撤回与跨岗位权限 | `tests/test_hr_review.py` |
| 审批、中断、回执、回调重放、有限重试和任务状态 | `tests/test_agent_tasks.py` |
| 从候选人投递到来源文档、HR 审核及推进决定 | `tests/test_mvp_flow.py` |
| 使用工作台发布岗位和手机视口的投递流程 | `tests/test_browser_workbench.py` |

## 固定合成基线

```sh
python -m hr_agent.benchmark tests/fixtures/screening-baseline.json
```

运行输出记录样例、模型替身、提示词、规则和量表版本。成功基线需通过全部样例，硬性条件判断一致率和分流一致率均为 100%，不得把缺失判为明确不满足，也不得接受错误引用或无证据的分数。结果报告包含样例 ID、期望值、实测值、失败 ID 和规则执行耗时，用于回归定位。

固定数据只覆盖规则和证据验证。实用性试点需使用有授权的 HR 标注样本，对同一批材料分别测人工流程和 Agent 辅助流程的单份简历处理耗时、硬条件判断一致率和缺失误判次数。先建立基线，再由试点团队确认指标和样本规模。

## 本机邮件与模型联调

使用一次性数据库和私有对象目录，完成迁移和角色授权后，运行 `python -m hr_agent.demo --with-mail-account` 创建合成组织和发件账号。沙箱、主服务和 Worker 分别设置以下本机环境变量。Windows PowerShell 用 `$env:名称='值'`，Linux shell 用 `export 名称='值'`。

| 环境变量 | 本机联调用途 |
| --- | --- |
| `HR_AGENT_ALLOW_INSECURE_LOCAL_GATEWAY` | 显式设为 `1`，本机 HTTP 仅允许 `127.0.0.1` 或 `localhost` |
| `HR_AGENT_DEV_GATEWAY_TOKEN` | 沙箱端的随机测试凭证 |
| `HR_AGENT_MODEL_GATEWAY_TOKEN`、`HR_AGENT_MAIL_GATEWAY_TOKEN` | 本机联调时填同一测试凭证 |
| `HR_AGENT_MODEL_GATEWAY_URL` | `http://127.0.0.1:8765/model`，保留 `HR_AGENT_MODEL_PROVIDER=gateway` |
| `HR_AGENT_MODEL_VERSION` | `sandbox-v1` |
| `HR_AGENT_MAIL_GATEWAY_URL` | `http://127.0.0.1:8765`，保留 `HR_AGENT_MAIL_PROVIDER=gateway` |
| `HR_AGENT_MAIL_WEBHOOK_SECRET` | 主服务和回复命令共享的随机测试密钥，至少 32 字节 |

```sh
python -m hr_agent.dev_gateways serve --port 8765 --send-outcome unknown --reconcile-outcome sent
uvicorn hr_agent.runtime:application --factory --host 127.0.0.1 --port 8000
python -m hr_agent.runtime --org <组织ID> --agent
```

用工作台发布岗位并投递合成简历。运行 Worker 后，打开邮件会话并审核固定草稿版本。首次派发模拟供应商接受后断开连接，状态进入「待核对」。等任务的重试时点到达后再次运行 Worker，用同一幂等键查到回执。把该任务 reconcile 步骤的 `outputRef` 填入下方 `inReplyTo`，`accountKey` 填会话发件账号的 `externalKey`。

```json
{"orgId":"<组织ID>","accountKey":"<发件账号外部键>","messageId":"synthetic-reply-1","inReplyTo":"<outputRef>","body":"这是合成候选人回复。"}
```

```sh
python -m hr_agent.dev_gateways reply --app http://127.0.0.1:8000 --provider demo --payload reply.json
```

回调返回 202 后，重复执行并确认只有一条入站消息。批准新追问后、下一次运行 Worker 前选择人工接管，确认追问任务暂停且没有新派发。用 `--send-outcome sent` 或 `--send-outcome failed` 可演练直接成功或明确失败。使用 `--reconcile-outcome unknown` 可演练查账结果始终不明。

## 试点对比

```sh
python -m hr_agent.benchmark --pilot-compare tests/fixtures/pilot-comparison-sample.json
```

每条样本用唯一 `id`，记录同一份材料的 `manualElapsedMs`、`agentElapsedMs`、`manualHard`、`agentHard`、`manualRoute` 和 `agentRoute`。报告给出两组中位耗时、硬条件与分流一致率、把人工标注缺失判成不满足的次数，以及差异样本 ID。按人工硬条件标签分层给出分母与一致率，空层一致率为 null。`--strict` 遇到任何标签分歧返回 1。合成样例刻意包含一条分歧，仅用于验证报表。真实试点结果及上线门槛由所有者确认。

## 保留期和受控擦除

`HR_AGENT_RETENTION_DAYS` 默认 30，同时用于删除请求截止时间和无申请或全部申请均终止的候选人资料。管理员查看 `GET /api/v1/organizations/{org_id}/admin/privacy/erasure-requests`，`processingStatus=overdue_pending` 表示「逾期待处理」。截止状态按请求时间计算，原状态和审计记录继续保留。

同一管理员 API 下的 `GET /retention-candidates` 列出超过保留期的候选人。无申请时从最近建档或采集时间算起，有申请时覆盖整个归并范围，各申请均须撤回或最新决定为 `close`，从最近一次终止时间算起。待评估、未决策和在途外联等记录不入列。管理员通过 `POST /retention-candidates/{candidate_id}/erasure-requests` 提交清理审批，带 `Idempotency-Key`。独立操作员执行 `python -m hr_agent.erasure --org <组织ID> --request <请求ID>`，任务执行前复核待清理资格。运行时不会按保留期自动擦除。

回执区分已脱敏和仍有其他候选人关联的共享表单。能归属候选人执行租约的旧模型文件随请求清理，无归属的超期模型文件由独立操作员盘点，供核实后处理。可用 `python -m hr_agent.erasure --inventory-unlinked-models` 单独盘点。实际通知供应商后，由操作员在执行时传入 `--provider-notified` 记录通知事实，回执只显示已通知或未通知。

## 人工验收与阻断

1. 运行当前提交的 CI，确认迁移、事务竞争、证据测试和固定基线全部成功。
2. 使用授权测试岗位演练正常推荐、缺失补问、冲突人工复核及候选人撤回。
3. 在真实授权邮件通道以测试收件人演练首次审批、邮件超时核对、回复和接管。任何审批逃逸、发送重复或无法核对的通道行为均阻断启用自动发信。
4. 抽查管理员、岗位 HR、候选人和 Worker 权限。从报告跳转原始证据，并演练数据删除及审计保留。越权和个人数据无法按制定流程处理均阻断上线。
5. 生产模型须通过试点样本与人工复核。端到端耗时、模型质量和误判阈值由试点基线确认后才能开启正式流程。
