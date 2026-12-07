# HR Agent

HR Agent 将岗位发布、候选人投递、证据评估、三路分流和人工审核连接成一个招聘流程。硬性条件缺失、明确不满足和证据冲突分别处理。HR 审批首次外联并保存招聘决定。

## 本地启动

需要 Python 3.11+、PostgreSQL 17 和私有文件目录。先创建测试数据库及受限登录角色，将 `HR_AGENT_ADMIN_DSN` 指向迁移账号，将 `HR_AGENT_DSN` 指向受限角色。将示例角色名替换为本地创建的登录角色。

```sh
python -m pip install -e ".[test]"
for migration in database/migrations/*.sql; do
  psql -X -v ON_ERROR_STOP=1 -d "$HR_AGENT_ADMIN_DSN" -f "$migration" || exit 1
done
for phase in intake evaluation routing hr agent jobs; do
  psql -X -v ON_ERROR_STOP=1 -v intake_role=hr_agent_runtime \
    -d "$HR_AGENT_ADMIN_DSN" -f "database/roles/${phase}_runtime.sql" || exit 1
done
```

配置 `HR_AGENT_OBJECT_DIR`、`HR_AGENT_INTAKE_SIGNING_KEY`、`HR_AGENT_IDENTITY_KEY`。两类密钥需分别生成且至少 32 字节。模型和邮件通过 [模型网关](docs/architecture/evaluation.md) 和 [邮件网关](docs/architecture/agent-runtime.md) 配置。企业启用投递前配置 `HR_AGENT_PRIVACY_VERSION` 及 `HR_AGENT_PRIVACY_NOTICE`。

```sh
uvicorn hr_agent.runtime:application --factory
```

打开根路径进入 HR 工作台。使用身份网关签发的 HR 凭证连接组织。本地空库可设置 `HR_AGENT_DEMO_ADMIN_DSN` 后运行 `python -m hr_agent.demo`，创建合成组织并生成一小时有效的 HR 凭证。使用合成简历验证流程。

1. 新建岗位草稿，确认 JD、硬性条件和评分依据后发布。
2. HR 批量上传简历，或生成有效期内的邀请链接供候选人提交。
3. 定时以受限角色执行 `python -m hr_agent.runtime --org <组织ID> --agent`，推进解析、评估、分流和已授权的沟通。
4. 在工作台刷新候选人，查看原始证据、记录复核、生成推荐并由 HR 决策。

## 验收

应用全部迁移后，在独立测试库配置 `HR_AGENT_TEST_DSN` 并运行 `python -m pytest -q`。运行浏览器验收时安装 `.[test,browser]`，执行 `python -m playwright install chromium` 并设置 `HR_AGENT_RUN_BROWSER=1`。CI 使用独立数据库，还会执行并发测试和固定样例基线。

- [MVP 需求](docs/requirements/hr-agent-mvp-spec.md)
- [系统设计与 API](docs/architecture/system-overview.md)
- [权限与租户隔离](docs/architecture/security-and-tenancy.md)
- [试点验收和上线条件](docs/architecture/qa.md)
