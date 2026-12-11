# HR Agent

HR Agent 将岗位发布、候选人投递、证据评估、三路分流和人工审核连接成一个招聘流程。硬性条件缺失、明确不满足和证据冲突分别处理。HR 审批首次外联并保存招聘决定。

## 本地启动

需要 Python 3.11+、PostgreSQL 17 和私有文件目录。先创建测试数据库及受限登录角色，将 `HR_AGENT_ADMIN_DSN` 指向迁移账号，将 `HR_AGENT_DSN` 指向受限角色。将示例角色名替换为本地创建的登录角色。

参考 [.env.example](.env.example) 设置环境变量。Python 命令从当前进程的环境读取配置。PowerShell 使用 `$env:变量名 = '值'`，Linux shell 使用 `export 变量名='值'`。请替换模板中的占位值。

在仓库根目录执行以下命令。Windows 和 Linux 都能用同一入口，在空库上按顺序应用迁移、授予运行时权限并检查核心数据库不变量。

```sh
python -m pip install -e ".[test]"
python -m hr_agent.migrate --role hr_agent_runtime --check-invariants
```

迁移连接默认读取 `HR_AGENT_ADMIN_DSN`，也可用 `--dsn` 指定。`--role` 指定六个运行时阶段的登录角色。`--admin-role` 和 `--erasure-role` 分别指定管理员与独立擦除操作员的登录角色。三个角色须相互独立并提前创建，省略的角色不授权。以下是 `psql` 的原有用法。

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

要演示邮件流程，在已迁移的本地演示库上运行 `python -m hr_agent.demo --with-mail-account`。命令会同时创建合成邮件渠道账号并打印其账号 ID。账号使用 `example.invalid` 和示例凭据引用。

1. 新建岗位草稿，确认 JD、硬性条件和评分依据后发布。
2. HR 批量上传简历，或生成有效期内的邀请链接供候选人提交。
3. 定时以受限角色执行 `python -m hr_agent.runtime --org <组织ID> --agent`，推进解析、评估、分流和已授权的沟通。
4. 在工作台刷新候选人，查看原始证据、记录复核、生成推荐并由 HR 决策。

## 验收

应用全部迁移后，在独立测试库配置 `HR_AGENT_TEST_DSN` 并运行 `python -m pytest -q`。运行浏览器验收时安装 `.[test,browser]`，执行 `python -m playwright install chromium` 并设置 `HR_AGENT_RUN_BROWSER=1`。CI 使用独立数据库，还会执行并发测试和固定样例基线。

Windows 和 Linux 均可在仓库根目录运行 `python scripts/verify_local.py`，依次检查 Python 编译、pytest、已配置的并发测试及筛选基线。若 `HR_AGENT_TEST_DSN` 指向尚未迁移的独立空库，使用 `python scripts/verify_local.py --migrate`，脚本会在 pytest 前应用迁移并检查数据库不变量。

启用并发测试时，先在另一个临时空库应用迁移，然后将 `HR_AGENT_CONCURRENCY_DSN` 或标准 libpq 环境变量（如 `PGDATABASE`、`PGHOST`、`PGPORT`、`PGUSER`）指向该库。并发测试会写入固定测试数据，每次运行前需准备新的空库。

- [MVP 需求](docs/requirements/hr-agent-mvp-spec.md)
- [系统设计与 API](docs/architecture/system-overview.md)
- [权限与租户隔离](docs/architecture/security-and-tenancy.md)
- [试点验收和上线条件](docs/architecture/qa.md)
