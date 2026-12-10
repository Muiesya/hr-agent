# INGEST-01 资料接入与解析

本切片交付两个 HTTP 入库入口和持久化导入 Worker。接口沿用 [API 契约](api-contracts.md)，当前部署使用私有目录适配器保存原文件和解析文本。API 与 Worker 需要指向同一个受保护的目录。替换为私有对象存储时保留对象键、摘要与权限校验语义。

## 启动

```sh
python -m pip install -e ".[test]"
psql -X -v ON_ERROR_STOP=1 -d "$HR_AGENT_DSN" -f database/migrations/0001_init.sql
psql -X -v ON_ERROR_STOP=1 -d "$HR_AGENT_DSN" -f database/migrations/0002_intake.sql
psql -X -v ON_ERROR_STOP=1 -v intake_role=hr_agent_intake -d "$HR_AGENT_DSN" -f database/roles/intake_runtime.sql
```

迁移使用数据库管理员。先创建独立的运行时登录角色，再应用授权脚本。启动服务时，`HR_AGENT_DSN` 应改为该受限角色的连接串。设置 `HR_AGENT_OBJECT_DIR` 为私有目录，并分别从密钥服务注入 `HR_AGENT_IDENTITY_KEY` 和 `HR_AGENT_INTAKE_SIGNING_KEY`。两者至少 32 字节。对生产环境设置独立密钥。

```sh
uvicorn hr_agent.runtime:application --factory
python -m hr_agent.runtime --org 1
```

Worker 一次处理指定组织的前 25 个已入队导入批次。使用 `--batch` 可处理单个批次。平台授权信任边界沿用 [权限设计](security-and-tenancy.md)。HR bearer 由可信身份网关在验证会话后签发，服务保存岗位授权并在请求时重新核对。投递凭证绑定组织、岗位和不透明申请主体。回执可独立查询公共状态。部署时由身份层接入签发服务，应用不提供公开签发接口。

## 处理口径

- HR 上传的初版媒体格式为 PDF 和 DOCX。服务声明文件，审核上传的 MIME 和实际大小，通过摘要清单完整后入队。上传和命令回放使用相同幂等标识，冲突返回明确错误。
- 原件与解析结果独立存放并带原文件摘要。PDF 证据给页码与页内文本范围，DOCX 给段落或表格位置。解析器只提交能定位的文本。扫描 PDF 没有可提取文字时保留原件并进入人工复核，首版未接 OCR。
- 同一组织、岗位、渠道和文件摘要复用来源与原件。不同渠道的来源和原件独立保留。候选人邮箱与号码以组织相关单向查找值比对。姓名相同或强标识指向不同档案时只能等待人工合并。身份关联合并时保留源档案、申请、简历和人工决定记录，后续读取可按已确认的关联归集历史。
- 确定的解析失败保留原因并结束单个文件处理。数据库或私有存储暂时不可用时，当前文件的事务回滚，后续重跑 Worker 可从队列状态继续。临时上传对象的保留清理、全局任务租约和按时回退由任务编排交付。

## 验收

使用独立的空测试数据库，先应用两份迁移。`HR_AGENT_TEST_DSN` 应指向能创建临时受限测试角色的测试账号。测试使用该受限角色调用 API 和 Worker。

```sh
python -m pytest -q tests/test_ingest.py
```
