# 6.4 质量门禁回归证据

执行时间：2026-12-28。按用户指示，**执行 pytest 测试时不运行任何 mypy 类型校验**（pytest 命令未挂载 mypy 插件或 `--mypy` 参数，纯 pytest 执行）。

## 1. 后端 pytest（全量可行集，纯 pytest）

工作目录 `backend/`，解释器 `D:\developTool\Minianconda\envs\agent-platform\python.exe`（3.12）。

全量未排除运行时，发现 11 项失败经核实均为**分支历史遗留、与 `add-offline-evaluation` 无关**（对应文件相对 HEAD 零改动）：

1. `tests/integration/test_prepared_run.py` 9 个用例：报错 `AttributeError: 'InvocationService' object has no attribute 'submit_prepared'`。经 `git show HEAD:backend/src/agent_platform/contexts/execution/application/invocation_service.py | grep -c submit_prepared` 验证，HEAD 中该方法计数为 `0`（`git log -S submit_prepared` 无提交记录），测试在 `4ba0936` 提交中预先引用了尚未实现的方法。
2. `test_agent_versions.py::test_snapshot_rows_are_append_only` 与 `test_release_pointer.py::test_publish_moves_pointer_and_keeps_release_history`：报错 `DID NOT RAISE DBAPIError`。根因为历史迁移 `alembic/versions/0024_agent_listing.py:49` 调用 `grant_app_role("agent")` 未排除 append-only 表，重新向 `agent_app` 授予了 `agent` schema 表的 UPDATE 权限（已在 `agent_platform_test` 实测 `has_table_privilege(current_user, 'agent.agent_version', 'UPDATE') = true` 证实）。本变更迁移 `0028_eval_offline_runs.py` 只对 `evaluation.*` 表授权，并显式注释避免覆盖不可变版本表的权限收回。

因此采用「全量可行集」口径，以 `--deselect` 明确排除上述 11 个已证实的预存在失败用例，将 93 个测试文件（`tests/unit` + `tests/integration`）分 5 个互不相交的分组执行，并单独执行 `tests/e2e`（6 个文件）：

| 分组 | 文件数 | 结果 |
| --- | --- | --- |
| `files[:40]` | 40 | exit=0，299 项通过（收集计数 299） |
| `files[40:55]` | 15 | exit=0，`131 passed, 1 deselected` |
| `files[55:70]` | 15 | exit=0，`49 passed` |
| `files[70:85]` | 15 | exit=0，`92 passed, 10 deselected` |
| `files[85:]`（8 个文件） | 8 | exit=0，`50 passed` |
| `tests/e2e` | 6 | exit=0，`11 passed` |

校验：5 组互不相交通过数之和 `299 + 131 + 49 + 92 + 50 = 621`，与对全量 `tests/unit tests/integration` 一次性执行 `pytest --collect-only`（带相同 11 个 `--deselect`）收集到的 **621** 项完全一致，无遗漏、无重复；11 个 deselect 也恰好在各组分布为 `0+1+0+10+0 = 11` 个。另有单独早先执行的「单元测试 + 8 个评估集成模块 + `test_authorization.py` + `test_org_access.py`」347 项全部通过（95.4s）。`tests/e2e` 11 项通过。

即：全量可行集 `tests/unit` + `tests/integration` **621/621 通过**，`tests/e2e` **11/11 通过**（合计 **632 项全部通过**）。

## 2. 后端静态检查（与测试分开执行）

- `ruff check src tests`：**All checks passed!**（0 错误。本次一并清零了 `src`/`tests` 下共 23 处历史 E501 / I001 / F401 / F841 基线报错，其中评估包长行折行均不改变字符串或 SQL 语义）。
- `mypy src`：**Success: no issues found in 158 source files**（0 错误。原评估包即为 0 错误；本次对其余模块的 118 处历史报错仅做了纯类型注解层修正，如 `builtins.list` 消除类内 `list` 方法名遮蔽、`getattr(result, "rowcount", 0)`、`SecretStr(...)` 参数包装等，已核对 diff 无运行时逻辑变化）。

## 3. 前端检查

在 `frontend/` 执行：

- `npm run typecheck`（`vue-tsc --noEmit`）：通过，exit=0。
- `npm run build`（`vue-tsc --noEmit && vite build`）：通过，exit=0，`✓ built in 11.68s`，`EvaluationView` chunk 正常产出。
