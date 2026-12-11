# EVAL-01 证据驱动岗位评估

HR 请求评估时固定申请、岗位版本、岗位要求、评分量表、证据集合及模型、提示词、规则版本。重复使用同一个请求键返回同一个运行。资料补全或岗位发布新版本后可以发起新评估，旧运行保留原版本和证据。

## 规则和证据

- 已发布硬性条件使用可选的 `rule_config`。`accept`、`reject` 分别列出支持与否的原文。可选字段为 `education`、`work`、`projects`、`skills`、`response` 和 `verified`。省略 `matchMode` 时为 `exact`，忽略大小写和首尾空格后匹配整段。`token` 按词项匹配，保留 C++、C#、Node.js 的符号边界并支持中文紧邻词项。`context` 可显式启用，使用 NFKC、大小写及空白正规化、候选人正反语境和不确定表达判断。既有岗位及默认请求仍使用原序列化和指纹。包含 `context` 的新评估快照记录 `evidence-aware-hard-condition-v2`，其他快照沿用 `literal-hard-condition-v1`。规则缺失、证据缺失和条件不满足有不同的判断。正反证据都命中时进入争议。
- 模型评估软性和加分要求、评分维度，依据限定证据和固定量表返回结构化结果。分数必须有可定位原文，引用只能使用本次快照允许的 ID，逐字片段必须存在。未知及争议状态不记分。
- 证据 API 标记原始材料、候选人陈述或 HR 验证。简历定位映射页码、段落及偏移，候选人陈述保留问题编号、轮次和原文。原件下载再次校验岗位授权。
- 模型结果无效不得发表评分。通过网关解码和大小检查的输出保存在私有对象目录，支持经授权审查。评估返回安全错误码，常规日志不写原文。

新增运行和记录通过 [迁移](../../database/migrations/0003_evaluation.sql) 创建，使用 [授权脚本](../../database/roles/evaluation_runtime.sql) 为受限运行时角色增加评估所需权限。

## 模型适配

设定 `HR_AGENT_MODEL_GATEWAY_URL`、`HR_AGENT_MODEL_GATEWAY_TOKEN`、`HR_AGENT_MODEL_VERSION`。两个适配模式均要求 HTTPS，拒绝 URL 内嵌凭据和重定向。

- `HR_AGENT_MODEL_PROVIDER=gateway` 为默认模式。自定义网关接收岗位、允许的证据、规则、JSON Schema 及指定版本信息，直接返回评估 JSON。
- `HR_AGENT_MODEL_PROVIDER=openai_compatible` 使用 Chat Completions，`HR_AGENT_MODEL_VERSION` 填写供应商的模型 ID。URL 可填写 `https://model.example`、`https://model.example/v1` 或完整的 `https://model.example/v1/chat/completions`。默认发送 `json_schema` 和 `strict: true`。若供应商不支持严格 Schema，设 `HR_AGENT_MODEL_RESPONSE_FORMAT=json_object`。两种格式都执行本地校验。[OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=chat)

当本地结构或引用校验首次失败时，Worker 保留首次输出，可在单次尝试的剩余 45 秒预算内请求一次修正。修正提示只包含校验规则，不回传首次响应。修正前在当前租约内记录首次对象引用，Worker 重启或供应商故障重试后也不会获得新的修正额度。修正输出另存为 `.repair.evaluation.json`，首次输出保留为同名前缀的 `.evaluation.json`。修正后仍不合格会标记 `invalid_model_output`，不会发布评分。供应商拒绝、暂时不可用、版本变更以及无法解码或超限的响应沿用对应的错误处理。

```sh
python -m hr_agent.runtime --org 1 --evaluate
python -m pytest -q tests/test_ingest.py tests/test_evaluation.py
```

Worker 仅处理指定组织，限制单次扫描数量，用租约避免过时执行提交评分。短期供应商故障按退避限次重试。公开投递入口、岗位无权成员和其他组织不能访问评估或证据。测试前应用 0001 至 0003 迁移并设置测试数据库的 `HR_AGENT_TEST_DSN`。
