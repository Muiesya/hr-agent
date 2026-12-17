# ARCH-01 API 契约

## 公共规则

- 基础路径为 `/api/v1`。下表 HR 路径相对 `/api/v1/organizations/{orgId}`。ID 是字符串，数据库整数按十进制字符串传输，客户端按不透明值处理。日期时间采用 UTC RFC 3339。
- HR API 使用经验证的会话。组织参数只选择目标，服务校验成员身份与岗位权限。公开投递使用岗位范围凭证。Webhooks 使用供应商签名和接收账号映射。Worker 使用内部命令契约，HTTP 不暴露内部命令。
- 读成功返回 `200`，同步新增返回 `201` 和 `Location`，异步接受返回 `202`、任务 ID 及状态查询链接。错误使用统一结构，响应和日志都不返回原始个人信息或供应商错误正文。
- 集合响应为 `items` 和 `nextCursor`。默认 `limit=25`，上限 100。游标绑定组织、权限和筛选参数。默认按创建时间和稳定 ID 倒序，同一游标沿固定排序继续读取。
- HR 和候选人的 POST 命令要求 `Idempotency-Key`，以组织、调用者、操作及键去重。重复相同请求返回首次结果，同键不同请求返回 `409 idempotency_conflict`。邮件回调以验真的渠道账号及供应商请求标识去重。独立的领域约束保护入库、决策和出站行为。持久化幂等记录与受理的业务事务提交。涉及可变资源的写入另外校验 `expectedVersion`，版本过时返回 `409 stale_version`。
- 下表输入和输出列给出需要的字段，带 `?` 为选填字段。非法、意外或无权访问的字段均在业务执行前拒绝。

## HR 路径

| 操作 ID | 方法与路径 | 请求主体或查询 | 成功结果 | 权限 |
| --- | --- | --- | --- | --- |
| jobs.list | GET /jobs | status?, cursor?, limit? | 200 Job[] 分页 | 成员与可读岗位 |
| jobs.create | POST /jobs | title, jd, openings, salaryRange? | 201 Job，包含草稿版本 | 授权创建岗位的 HR |
| jobs.get | GET /jobs/{jobId} | 无 | 200 Job，包含当前版本 | 岗位 HR |
| jobs.draft | POST /jobs/{jobId}/versions | expectedVersion, title, jd, openings, salaryRange?, requirements, dimensions | 201 JobVersion | 岗位 HR |
| jobs.publish | POST /jobs/{jobId}/versions/{version}/publish | expectedVersion | 200 JobVersion | 岗位 HR |
| jobs.invitation | POST /jobs/{jobId}/invitations | days? | 201 带限时凭证的投递链接 | 岗位 HR |
| jobs.close | POST /jobs/{jobId}/closures | expectedVersion, reason | 200 Job | 岗位 HR |
| jobs.mailAccounts | GET /jobs/{jobId}/communication-accounts | 无 | 200 已授权账号清单 | 岗位 HR |
| intake.create | POST /jobs/{jobId}/upload-sessions | files，见 FileDeclaration | 201 UploadSession | 岗位 HR |
| intake.submit | POST /jobs/{jobId}/imports | uploadSessionId, files，见 UploadedFile | 202 IntakeReceipt | 岗位 HR |
| intake.get | GET /jobs/{jobId}/imports/{importId} | 无 | 200 IntakeReceipt，含逐文件状态 | 岗位 HR |
| candidates.get | GET /jobs/{jobId}/candidates/{candidateId} | 无 | 200 CandidateCard，仅显示授权岗位资料 | 岗位 HR |
| candidates.duplicates | GET /jobs/{jobId}/duplicate-candidates | cursor?, limit? | 200 疑重申请分页 | 岗位 HR |
| candidates.reviewMerge | POST /jobs/{jobId}/candidate-merge-reviews | sourceCandidateId, targetCandidateId, decision, reason | 201 MergeReview | 对两边资料有复核权限的 HR |
| applications.list | GET /jobs/{jobId}/applications | route?, status?, cursor?, limit? | 200 Application[] 分页 | 岗位 HR |
| applications.get | GET /jobs/{jobId}/applications/{applicationId} | 无 | 200 Application | 岗位 HR |
| applications.withdraw | POST /jobs/{jobId}/applications/{applicationId}/withdrawals | expectedVersion, reason | 201 Withdrawal | 可代录撤回的岗位 HR |
| evaluations.list | GET /applications/{applicationId}/evaluations | cursor?, limit? | 200 Evaluation[] 分页 | 对应岗位 HR |
| evaluations.create | POST /applications/{applicationId}/evaluations | jobVersion, expectedVersion | 202 EvaluationAccepted，含 runId 与 statusUrl | 对应岗位 HR |
| evaluations.get | GET /applications/{applicationId}/evaluations/{runId} | 无 | 200 Evaluation，包含条件和维度结果 | 对应岗位 HR |
| verification.list | GET /applications/{applicationId}/verification-requests | cursor?, limit? | 200 分页对象，含 items、nextCursor | 对应岗位 HR |
| verification.resolve | POST /applications/{applicationId}/verification-requests/{requestId}/status | status（declined 或 expired）, reason（1 至 2000 字符） | 200 含 id、status、resolution | 对应岗位 HR，申请未撤回 |
| evidence.record | POST /applications/{applicationId}/evidence | excerpt（1 至 8000 字符）, source（phone_screen、reference_check 或 manual_verification）, note（1 至 2000 字符） | 201 含 id、applicationId、field、locator、version 和 Location 响应头 | 对应岗位 HR，申请未撤回 |
| evidence.get | GET /applications/{applicationId}/evidence/{evidenceId} | 无 | 200 Evidence，含授权片段和位置 | 对应岗位 HR |
| evidence.download | GET /applications/{applicationId}/evidence/{evidenceId}/source | 无 | 200 DownloadGrant，或 410 evidence_unavailable | 对应岗位 HR 且原件可读 |
| erasure.create | POST /jobs/{jobId}/candidates/{candidateId}/erasure-requests | reason（1 至 2000 字符） | 201 ErasureReceipt 和 Location 响应头 | 拥有该岗位授权的 HR 或管理员 |
| erasure.get | GET /jobs/{jobId}/erasure-requests/{requestId} | 无 | 200 ErasureReceipt | 请求对应岗位的授权 HR 或管理员 |
| routing.history | GET /applications/{applicationId}/routing-decisions | cursor?, limit? | 200 当前决定、申请版本、历史分页 | 对应岗位 HR |
| routing.override | POST /applications/{applicationId}/routing-decisions | runId, previousDecisionId, route, expectedVersion, reason | 201 RoutingDecision | 对应岗位 HR |
| reviews.create | POST /applications/{applicationId}/reviews | runId, decision, reason, scoreRevisions? | 201 EvaluationReview | 对应岗位 HR |
| recommendations.create | POST /jobs/{jobId}/recommendations | jobVersion, profileVersion? | 201 批次 ID 与 statusUrl | 岗位 HR |
| recommendations.get | GET /jobs/{jobId}/recommendations/{batchId} | cursor?, limit? | 200 RecommendationBatch，含推荐项分页 | 岗位 HR |
| decisions.create | POST /applications/{applicationId}/decisions | runId, reviewId?, confirmReviewReason?, decision, expectedVersion, reason | 201 ApplicationDecision | 对应岗位 HR |
| threads.list | GET /applications/{applicationId}/threads | cursor?, limit? | 200 Thread[] 分页 | 对应岗位 HR |
| threads.create | POST /applications/{applicationId}/threads | accountId, standardTopics? | 201 Thread | 对应岗位 HR |
| threads.messages | GET /threads/{threadId}/messages | cursor?, limit? | 200 Message[] 分页 | 对应岗位 HR |
| threads.takeover | POST /threads/{threadId}/takeovers | expectedVersion, reason | 201 Takeover，含已派发动作列表 | 对应岗位 HR |
| outbound.list | GET /threads/{threadId}/outbound-actions | 无 | 200 OutboundAction[]，最近 100 条 | 对应岗位 HR |
| outbound.draft | POST /threads/{threadId}/outbound-actions | recipient, body, mode, previousActionId?, verificationRequestId? | 201 OutboundAction，不发送 | 对应岗位 HR |
| outbound.approve | POST /outbound-actions/{actionId}/approvals | version, decision, reason? | 201 Approval | 可审批的对应岗位 HR |
| tasks.get | GET /tasks/{taskId} | 无 | 200 Task，含状态及检查点 | 对应岗位 HR |
| tasks.transition | POST /tasks/{taskId}/transitions | expectedVersion, command, reason | 200 Task，或待恢复条件 | 对应岗位 HR |
| audit.list | GET /jobs/{jobId}/audit-events | objectId?, cursor?, limit? | 200 AuditEvent[] 分页 | 对应岗位的授权审计角色 |

验证问题按 ID 倒序分页，`limit` 默认 25，最大 100。每项含 `id`、`questionKey`、`question`、`status`、`responses` 和 `resolution`。回复摘要只含 `round` 与 `receivedAt`。人工结束的请求在 `resolution` 中返回 `reason`、`resolvedAt` 和字符串 `resolvedBy`，历史请求的 `resolution` 可为 `null`。

验证状态只能从 `pending` 转为 `declined` 或 `expired`。这两种状态只记录验证事实并写审计，现有评分与回复保持原状。录入人工证据时，服务端记录核验人和来源，审计保存 `note`。返回的 `version` 为新的申请版本，可用于创建下一次评估。人工证据以 `field="verified"` 进入新快照，既有快照保持原状。

上述两个 POST 都要求 `Idempotency-Key`。回执按租户、岗位、操作者、申请和操作隔离。同键同参回放原回执，同键异参返回 `409 idempotency_conflict`。岗位无权或跨租户返回 `404 resource_not_found`。申请撤回后写入返回 `409 invalid_transition`，授权 HR 仍可查看历史问题。新键请求已结束的问题也返回 `409 invalid_transition`。

### 个人数据删除

删除申请要求 `Idempotency-Key`。同一操作者对同一候选人使用同键同参时，返回同一请求的当前状态。参数改变返回 `409 idempotency_conflict`。`ErasureReceipt` 返回 `id`、`candidateId`、`status`、`requestedAt`、`completedAt` 和 `resultSummary`。`resultSummary` 仅在完成后返回，包含 `objects`、`stoppedWork`、`database` 三组计数。`objects` 按原件、解析文本、模型输出和邮件分别记录本次执行盘点、删除及已不存在的数量。

为独立登录角色应用 `database/roles/erasure_operator.sql`，将 `:"erasure_role"` 绑定到该角色。执行器使用 `HR_AGENT_ERASURE_DSN` 与 `HR_AGENT_OBJECT_DIR`，以 `python -m hr_agent.erasure --org <id> --request <id>` 执行。通过 `--min-age-seconds` 或 `HR_AGENT_ERASURE_MIN_AGE_SECONDS` 明确设置审批后的最短等待时间。等待期届满后才开始新清理，暂时失败的 `running` 请求可用相同参数重跑。普通运行时只能申请和读回执。

清理作用于组织内该候选人及其归并档案的关联资料。开始清理后停止新评估及未派发的外联，证据详情和下载返回 `410 evidence_unavailable`。已经交付供应商的请求无法由清理器撤回，回执记录这类动作数量。历史分数、审批和审计事件主体保留，涉及申请的审计文本、模型说明与证据摘录会脱敏。同批表单关联其他候选人时保留共享表单数据，并在回执中单列计数。旧版未登记且已失去关联的模型文件，以及供应商侧副本，需要按企业保留政策单独处理。

已授权管理员可用 `GET /organizations/{orgId}/admin/privacy/retention-candidates` 读取分页清单。每项返回 `candidateId`、`eligibleAt` 和 `source`（`no_application` 或 `terminal_application`）；终态包括最新决定为 `close` 的未通过申请或已撤回申请。必须由管理员明确提交清理请求，再由独立操作员执行。

### 疑重清单与申请联系邮箱

以下两个 GET 接口均要求有效 HR 成员关系和当前岗位授权。凭证缺失或无效返回 `401 authentication_required`，跨组织、无岗位权限或资源不存在返回 `404 resource_not_found`，参数格式无效返回 `400 invalid_request`。

`GET /api/v1/organizations/{orgId}/jobs/{jobId}/duplicate-candidates` 按申请 ID 升序读取。可选 `limit` 默认 25，范围 1–100。下一页将 `nextCursor` 作为 `cursor` 传入，仅返回该 ID 之后的申请，末页游标为 null。

```json
{"items":[{"applicationId":"42","sourceCandidateId":"17","sourceName":"李明","reasonCode":"possible_duplicate","suggestedTargets":[{"candidateId":"12","displayName":"李明"}]}],"nextCursor":"42"}
```

同一申请只出现一次，多个文件同时命中时优先显示 `identity_conflict`，其次为 `possible_duplicate`。本岗位已有归并或拒绝复核事件的双方不再列为来源。来源和目标均限本岗位未归并且候选人和申请均未开始擦除的记录。`suggestedTargets` 是排除本人的同岗位候选集，同名优先，不足时按候选人 ID 升序补足，最多 10 人，可为空数组。前端不得将建议目标标为「确认为重复」。查询不写审计。

`GET /api/v1/organizations/{orgId}/jobs/{jobId}/applications/{applicationId}` 无查询参数。原详情字段保持不变，响应示例节选如下。

```json
{"id":"42","jobId":"8","candidateId":"17","displayName":"李明","contactEmail":"li@example.org"}
```

可选字段 `contactEmail` 仅取同组织、同岗位、同申请文件关联的 `form` 批次中唯一的 `contact.email`。邮箱去重区分大小写，两份表单的邮箱仅大小写不同也返回 null。邮箱缺失、格式无效、存在不同值、候选人或申请已开始擦除时返回 null。不会从简历、其他岗位或归并关系补全邮箱。

详情可选字段 `resumeEmail`（字符串或 null）仅从当前组织、岗位下本申请关联的最近 10 份有完整解析结果的简历中读取，每份取最新一次 `complete` 记录的 `.parsed.json`。邮箱去首尾空白后按大小写区分去重，仅返回唯一有效值（最长 254 字符）。缺失或不可读的解析结果跳过，无有效邮箱或有多个不同值时返回 null。申请或候选人开始擦除后直接返回 null，不读取文件。不会读取其他岗位或归并档案的简历，也不会改变 `contactEmail`。

## 投递及入站

| 操作 ID | 方法与路径（相对 /api/v1） | 输入 | 成功结果 |
| --- | --- | --- | --- |
| publicIntake.create | POST /public/jobs/{publicJobKey}/upload-sessions | 岗位投递凭证和 FileDeclaration | 201 UploadSession，限本人及该岗位 |
| publicIntake.job | GET /public/jobs/{publicJobKey} | 岗位投递凭证 | 200 已发布的岗位说明和资料处理说明 |
| publicIntake.submit | POST /public/jobs/{publicJobKey}/applications | uploadSessionId, files, contact, privacyNoticeVersion | 202 公共 IntakeReceipt，仅返回回执和状态查询凭证 |
| publicIntake.status | GET /public/submissions/{receiptId} | 回执查询凭证 | 200 已接收、处理中或无法处理，无内部评估数据 |
| mail.receive | POST /webhooks/mail/{provider} | 签名、发送时间、供应商请求标识及正文 | 202 持久化已验证回调。重放同一事件返回同样结果 |

上传会话仅包含短时签名地址、方法、期望大小及文件键，具体对象存储的参数对业务客户端透明。确认入库时服务核对文件归属、大小、摘要与 MIME。单次上传失败不抹除同批其他文件的处理状态。禁止由客户端指定任意对象存储位置。

## DTO 与状态

| DTO | 字段和约束 |
| --- | --- |
| Job / JobVersion | Job 给出 id、status、currentVersion、draftVersion。版本给出 version、publicationStatus、title、jd、openings、salaryRange、requirements、dimensions。要求含 id、kind（required/preferred/bonus）、description、keyEvidence，确定性硬条件还含 accept、reject、fields 和可选 matchMode（exact、token、context，缺省 exact）。维度含 id、name、rubric、weight |
| FileDeclaration / UploadedFile | FileDeclaration 逐项给 filename、mediaType、sizeBytes。UploadedFile 给 fileId、contentDigest。文件 ID 由上传会话发放。初版接收 PDF 与 DOCX，其他 Word 格式需经解析器验证后开放 |
| UploadSession / IntakeReceipt | UploadSession 给 id、expiresAt、uploads，每项含 fileId、uploadUrl、requiredHeaders。IntakeReceipt 给 id、status，HR 可见文件级 fileId、status、applicationId?、errorCode? |
| CandidateCard / Application | 档案给 candidateId、displayName、authorizedResumeIds。申请给 id、jobId、candidateId、version、status、activeRoute、currentRunId?、contactEmail?、resumeEmail? |
| Evaluation / Evidence | Evaluation 给 runId、jobVersion、status、evaluatorVersion、errorCode?、requirements（id、result、reason、evidenceIds）、dimensions（id、status、score、rationale、limitations、evidenceIds）。Evidence 给 id、sourceType、sourceVersion、confidence、locator、excerpt、questionId?、responseRound?。分数为 0 到 100 或未知时为 null |
| RoutingDecision / EvaluationReview | 分流给 decisionId、runId、ruleVersion、route、reason、supersedesId?。复核给 reviewId、runId、reviewerId、decision、reason。scoreRevisions 每项含 scoreId、revisedScore、evidenceId、reason |
| RecommendationBatch / ApplicationDecision | 批次给 batchId、jobVersion、items、nextCursor，推荐项含 applicationId、runId、rank、evidenceIds、risks、unknowns。推进决定给 decisionId、runId、reviewId、decision（advance/hold/close）、decidedAt |
| Thread / Message / OutboundAction | Thread 含 id、mode、version。Message 含 id、direction、recordedAt、bodyPreview、verificationRequestId?。OutboundAction 含 id、threadId、version、mode（first_contact/standard_follow_up）、status、recipient、body、approvalId?、approvalDecision?、taskId? |
| Approval / Takeover / Task | Approval 含 id、actionId、version、decision（approved/denied）、decidedAt。Takeover 含 threadId、version、alreadyDispatchedActionIds。Task 含 id、status、version、lastTransitionAt、kind、errorCode?、steps（key、attempt、operation?、status、errorCode?、outputRef?、durationMs?） |
| 其余输出 | MergeReview 含 id、decision、reviewerId。Withdrawal 含 id、applicationId、withdrawnAt。DownloadGrant 含 url、expiresAt。TaskAccepted 含 taskId、statusUrl。AuditEvent 含 id、actorId?、objectType、objectId、action、reason、occurredAt |

招聘决定须提供非空 reason（含 hold、close）。省略 reviewId 时复用当前 runId 最新复核。最新为 reject 时不覆盖，advance 返回 409 manual_review_required，hold、close 仍可引用该复核。没有复核时以 confirmReviewReason（1–2000 字，默认「HR 评审后确认评估」）创建 confirm。已有复核或显式指定 reviewId 时，confirmReviewReason 不改变复核记录，但仍计入请求指纹。复核与决定分别审计，在同一事务提交或回滚，申请版本仅加一。响应仍含实际 reviewId。显式指定 reviewId 且未提供新字段时沿用原指纹与行为。同键同请求重放返回原结果，变更请求返回 409 idempotency_conflict。版本过期、非法状态转换分别返回 409 stale_version、invalid_transition，越权返回 404 resource_not_found。

分流路由为 `hr_review`、`needs_info`、`manual_review`。条件为 `met`、`unmet`、`unknown`、`conflict`。任务为 `queued`、`running`、`paused`、`succeeded`、`failed`、`cancelled`。出站为 `draft`、`dispatching`、`unknown`、`sent`、`failed`、`cancelled`。任务转换命令为 `pause`、`resume`、`cancel`。

## 错误、幂等与重试

```json
{
  "error": {
    "code": "stale_version",
    "message": "请刷新后重试",
    "requestId": "req_001",
    "retryable": false
  }
}
```

| HTTP | 代码 | 客户端行为 |
| --- | --- | --- |
| 400 | invalid_request | 纠正字段或游标 |
| 401 | authentication_required | 重新验证身份 |
| 403 | operation_forbidden | 停止操作，当前可见对象仍受权限约束 |
| 404 | resource_not_found | 对象不存在或不可见 |
| 409 | stale_version / idempotency_conflict / invalid_transition / manual_review_required / approval_required / dispatch_unknown | 刷新或转人工核对。重复原请求应继续使用原键 |
| 410 | evidence_unavailable | 显示原证据已失效，保留可访问的评估摘要 |
| 413 | file_too_large | 更换符合大小限制的文件 |
| 415 | unsupported_format | 更换支持的文件格式 |
| 422 | unprocessable_evidence | 录入可复核资料，保留待验证状态 |
| 429 | rate_limited | 读取 Retry-After |
| 503 | provider_unavailable | 按 Retry-After 或产品重试策略处理。未知派发走核对 |

## 内部调用

Worker 命令信封包含 `taskId, stepId, generation, operation, idempotencyKey, inputRef`。服务从可信任务和资源记录得到组织、岗位、候选人和授权。工具注册按步骤限制，分别定义结构化输入及结果，拒绝未知操作和额外字段。

| 操作 | 输入 Schema | 输出 Schema | 初始超时与重试 |
| --- | --- | --- | --- |
| ParseResume | resumeId, parserVersion | parserVersion, parsedObjectRef, missingFields[], warnings[] | 60 秒，临时故障按预算重试 |
| EvaluateApplication | runId, jobVersion, evidenceIds[], modelVersion, promptVersion | requirements[] 与 dimensions[]，每项按上述评估 DTO，外加 modelVersion、promptVersion、usage | 45 秒，结构错误最多修正一次，临时故障按预算重试 |
| DraftQuestion | verificationRequestId, allowedTopic, missingRequirementIds[] | body, questionId, missingRequirementIds[] | 30 秒，输出经业务规则检查后保存为草稿 |
| DispatchEmail | actionId, claimedGeneration | providerMessageId?，outcome（sent/definite_failure/unknown），providerCode? | 15 秒，超时为 unknown，不直接重发 |
| ReconcileEmail | actionId, providerMessageId? | outcome（sent/definite_failure/unknown），checkedAt | 15 秒，可安全重试查询，超过预算移交 HR |

工具结果错误使用 `code, requestId, retryable, safeMessage`。回执以服务端保存的动作标识关联，工具不接受来自模型的收件人、租户 ID、发送权限或认证凭据。预算、阈值和供应商能力按运行记录保存版本。

## 批次流水线状态

`GET /api/v1/organizations/{org_id}/jobs/{job_id}/imports/{batch_id}/pipeline-status` 在自动筛选开关关闭时也可用。仅限该组织有岗位授权的 HR。跨组织、无岗位权限、批次不存在或不属于该岗位均返回 `404 resource_not_found`。只读，不写审计。

成功响应包含字符串 `batchId`、批次原始状态 `batchStatus`、计数对象 `summary` 和按文件 ID 升序排列的 `items`。批次 `processed` 只表示解析结束。

- `summary` 按文件统计 `totalFiles`、`parsed`、`needsReview`、`failed`，按去重后的最新筛选任务统计 `tasksQueued`、`tasksRunning`、`tasksSucceeded`、`tasksFailed`、`tasksPaused`。
- 每项包含 `fileId`、`status`、`errorCode`、`applicationId`、该申请最新筛选任务的 `taskId`、`taskStatus`、`taskErrorCode`，以及当前有效分流的 `activeRoute` 和 `currentRunId`。ID 使用字符串，缺失值为 null。取消任务在明细中显示 `cancelled`。手动重评分流后更新当前分流和评估 ID，不新增筛选任务计数。

## 可选员工会话

启用 `HR_AGENT_SESSION_AUTH=1` 后提供以下三个端点，均无需 `Idempotency-Key`。组织 ID 使用十进制字符串。

| 方法和路径 | 输入 | 成功响应 |
| --- | --- | --- |
| POST /api/v1/auth/session | JSON `{orgId, token}`，token 为有效 HR 或管理员签名令牌 | 201，设置新 Cookie、吊销携带的旧会话，返回 `{orgId, role, expiresAt, csrfToken}` |
| GET /api/v1/auth/session | 有效 Cookie | 200，返回同一结构，读取不续期 |
| POST /api/v1/auth/logout | 有效 Cookie 和 `X-CSRF-Token` | 204，吊销并清除 Cookie |

无效会话或换取凭证返回 `401 authentication_required`。业务接口出现 Authorization 头时仅检查 Bearer。使用 Cookie 的写操作要求 `X-CSRF-Token` 等于当前会话返回值，提供的 Origin 与 Referer 均须同源，失败返回 `403 operation_forbidden`。登录同样检查来源。公开投递和回执只接受 Bearer，邮件回调独立验签。

## 岗位规则模板

以下路径相对 `/api/v1/organizations/{orgId}`。本组织每位有效 HR 均可查看、创建和停用。两个 POST 均需 `Idempotency-Key`。单条响应包括 `id, name, description, requirements, dimensions, active, version, createdAt, updatedAt`。

| 方法和路径 | 输入与结果 |
| --- | --- |
| POST /job-rule-templates | `{name, description?, requirements, dimensions}`，名称 1–160 字、描述最多 2000 字。沿用岗位规则和维度校验，分别 0–100 项和 1–100 项。201，初始版本 1 |
| GET /job-rule-templates | 可选 active、cursor、limit，默认 25，上限 100。按 ID 升序，cursor 为上一页末条 ID，返回 `{items, nextCursor}` |
| GET /job-rule-templates/{templateId} | 200，含停用模板 |
| POST /job-rule-templates/{templateId}/deactivations | `{expectedVersion, reason}`，200，active 变为 false，版本加一 |

同键内容冲突返回 `409 idempotency_conflict`，过期版本返回 `409 stale_version`，再次停用已停用的当前版本返回 `409 invalid_transition`。跨组织、无权限、不存在或套用已停用模板返回 `404 resource_not_found`。

`POST /jobs` 和 `POST /jobs/{jobId}/versions` 可选传入 `templateId`。省略的 requirements 和 dimensions 分别从模板复制，显式数组（含空数组）覆盖对应字段。未指定模板时保留原有 JD 建议逻辑和请求指纹。套用仅在创建版本时发生，后续模板变更不影响已建版本和评估快照。
