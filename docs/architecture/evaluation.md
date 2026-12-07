# EVAL-01 证据驱动岗位评估

HR 请求评估时固定申请、岗位版本、岗位要求、评分量表、证据集合及模型、提示词、规则版本。重复使用同一个请求键返回同一个运行。资料补全或岗位发布新版本后可以发起新评估，旧运行保留原版本和证据。

## 规则和证据

- 已发布硬性条件使用可选的 `rule_config`。`accept`、`reject` 分别列出支持与否的关键词或短语。可选字段为 `education`、`work`、`projects`、`skills`、`response` 和 `verified`。匹配先执行 Unicode NFKC、大小写和空白规范化，再按 ASCII 标识符边界查找关键词，因此 `Python / Pandas / Docker` 等技能列表可以命中 `Python`，但 `Pythonista` 不会误命中。\n- `skills` 和 `verified` 字段中的直接技能项可作为正向证据；工作、项目和候选人回答等自然语言字段，必须有明确的使用、开发、掌握或经验语境，或是对定向问题的直接短答案，才作为支持证据。仅在描述中提及技术名称、转述岗位要求或表达不确定，不会被升级为满足，仍保持 `unknown`。\n- 明确的中英文否定表达（例如“没有用过”“不熟悉”“从未使用”“no experience with”“never used”）会形成反向证据；“不要求 / not required”不会被当作候选人能力否定。正向和反向证据同时存在时返回 `conflict`，交由人工复核。规则缺失、证据缺失和条件不满足保持不同状态。
- 模型评估软性和加分要求、评分维度，依据限定证据和固定量表返回结构化结果。分数必须有可定位原文，引用只能使用本次快照允许的 ID，逐字片段必须存在。未知及争议状态不记分。
- 证据 API 标记原始材料、候选人陈述或 HR 验证。简历定位映射页码、段落及偏移，候选人陈述保留问题编号、轮次和原文。原件下载再次校验岗位授权。
- 模型结果无效不得发表评分。结构合法且引用错误的响应仍保存在私有对象目录，支持经授权审查。评估返回安全错误码，常规日志不写原文。

新增运行和记录通过 [迁移](../../database/migrations/0003_evaluation.sql) 创建，使用 [授权脚本](../../database/roles/evaluation_runtime.sql) 为受限运行时角色增加评估所需权限。

## 模型适配

设定 `HR_AGENT_MODEL_GATEWAY_URL`、`HR_AGENT_MODEL_GATEWAY_TOKEN`、`HR_AGENT_MODEL_VERSION`。可信 HTTPS 网关接受 JSON，包含岗位、允许的证据、规则、JSON Schema 及指定版本信息。响应体为 Schema 定义的评估结果。具体模型渠道由企业部署配置，当前验证使用确定性测试替身执行真实 HTTP API、数据库和 Worker 路径。

```sh
python -m hr_agent.runtime --org 1 --evaluate
python -m pytest -q tests/test_ingest.py tests/test_evaluation.py tests/test_hard_rule_matching.py tests/test_routing.py
```

Worker 仅处理指定组织，限制单次扫描数量，用租约避免过时执行提交评分。短期供应商故障按退避限次重试。公开投递入口、岗位无权成员和其他组织不能访问评估或证据。测试前应用 0001 至 0003 迁移并设置测试数据库的 `HR_AGENT_TEST_DSN`。
