# Skill 使用说明

Skill 是一段可版本化的操作说明与知识正文，按挂载顺序以 system 消息注入执行上下文；它还可以引用本租户已授权且可用的工具版本，引用工具会自动并入 Agent 的工具集。Skill 正文只写文本，不承载可执行代码、文件或附件。

## 1. 编写正文与创建 Skill

1. 进入控制台「能力目录 → Skill 管理」，点击「新建 Skill」。
2. 填写唯一编码（例如 `smoke_skill`）、名称与触发描述；触发描述会出现在注入消息头信息中，说明何时使用该 Skill。
3. 进入详情页，在「正文」中编写操作步骤或知识。正文为纯文本，不能为空，最长 16000 字符。
4. 加载模式目前只支持 `always`（常驻注入，每轮对话都会带上该 Skill）。
5. 在「工具引用」中按需选择已授权且可用的工具版本：
   - 同一工具只能选一个版本；改选另一个版本会替换原版本；
   - 最多引用 32 个工具版本；
   - 未授权、停用或不存在的工具不会被接受，保存时会返回字段级错误。
6. 点击「保存为新版本」。首次保存生成 `v1` 并把 Skill 置为启用状态；历史版本不可变。
   若正文、加载模式和工具引用与最新版本完全一致，保存会被拒绝（`SKILL_VERSION_UNCHANGED`），不会产生空版本。
7. 详情页的「注入预览」只展开注入文本、字符数与带入工具，不发起模型调用、不产生运行记录；「版本对比」可查看正文差异、工具新增/移除及版本变更。

Skill 版本的风险等级取引用工具中的最高风险（`READ_ONLY < WRITE < DESTRUCTIVE`）；没有工具引用时按 `READ_ONLY` 处理。

## 2. 授权 Skill

新建的 Skill 默认未授权给租户，Agent 无法挂载它。在详情页「引用方与授权」中点击「授权给本租户」后：

- Agent 版本才能挂载该 Skill 并带入其工具；
- 页面会列出引用该 Skill 的 Agent 版本与受影响的已发布环境（如 `DEV`）；
- 撤销授权前会展示受影响环境；撤销后再次发布或试调引用它的 Agent 会返回 `409 RESOURCE_UNAVAILABLE`，错误详情包含 `skill_code` 与 `skill is not granted`。重新授权后可恢复，无需修改 Agent 版本。

## 3. 挂载到 Agent

1. 打开目标 Agent 的详情页（例如 `weather_code`），进入配置编辑区。
2. 在「Skill」下拉中按版本选择一个或多个 Skill（例如 `smoke_skill v2`），用「上移 / 下移」调整注入顺序。
3. 挂载后页面会显示该 Skill 的加载模式与带入工具：
   - 不勾选任何工具时，仅靠 Skill 带入的工具也能保存出包含工具的版本快照；
   - 若显式勾选的工具与 Skill 带入的工具是同一工具的不同版本，页面会提示「工具版本冲突」并阻止保存，需移除其中一个版本。
4. 点击「保存为新版本」，装配快照（`snapshot_schema_version: 2`）中的 `skills` 段记录 Skill 版本，`tools` 记录来源（`explicit` 或 `skill:<code>`）。
5. 在「发布面板」选择环境（如 `DEV`）执行体检并发布。发布与试调前都会复检 Skill 版本存在、启用且本租户已授权，以及 Skill 内部工具仍已授权可用。

## 4. 升级语义

- **Skill 版本不可变**：修改正文或工具引用并保存只会生成新的 Skill 版本，不会改动旧版本。
- **Agent 版本固定绑定 `skill_version_id`**：Agent 的快照和发布记录绑定明确版本，升级 Skill 不会自动影响已发布 Agent。要让 Agent 使用新版本，需要在 Agent 详情页把 Skill 切换为新版本后保存新版本并重新发布；也可在版本对比页确认变更详情。
- **升级前可先预演**：保存 Agent 新版本前可用「试调/预览调试」验证；Skill 详情页可先看注入预览与版本对比。
- **执行记录只留标识**：每次运行在 `applied_skills` 中记录 `skill_code` 与版本号（不落正文）；运行详情与 trace 会展示 `Skill <code> v<no>` 以及实际工具调用。

## 5. 本地复现端到端链路

前置：按 `docs/dev-setup.md` 启动依赖、后端（`:8010`）、前端（`:5172`）并准备默认管理员账号与已授权工具 `weather_assitant`（`http://127.0.0.1:8002/mcp`，工具名 `query_weather`，入参 `city`、`start_date`、`end_date`）。如本地没有该 MCP 服务，可用任意 streamable HTTP MCP 服务在 8002 端口提供同名工具，例如：

```python
# mock_weather_mcp.py：运行 python mock_weather_mcp.py
from mcp.server.fastmcp import FastMCP
import uvicorn

m = FastMCP("mock-weather", host="127.0.0.1", port=8002)
m.tool(name="query_weather", description="查询天气")(
    lambda city, start_date, end_date: f"{city} {start_date}~{end_date} 晴 24C"
)
uvicorn.run(m.streamable_http_app(), host="127.0.0.1", port=8002, log_level="warning")
```

步骤：

1. 登录控制台后进入「Skill 管理」，新建 `smoke_skill`，正文填写天气查询步骤，工具引用选择 `weather_assitant` 的一个版本，保存为 `v1`。
2. 切到「引用方与授权」点击「授权给本租户」。
3. 打开 `weather_code` 详情，在 Skill 中选择 `smoke_skill` 对应版本；如原有显式工具 `weather_assitant` 版本冲突则移除显式工具，保存新版本并发布到 `DEV`。
4. 用试调或接口调用（输入变量按 Prompt 声明，例如 `current_date` 传入用户问题）：

   ```bash
   TOKEN=$(curl -s -X POST http://localhost:8010/api/v1/auth/login \
     -H "Content-Type: application/json" \
     -d '{"tenant_code":"default","email":"admin@example.com","password":"ChangeMe123!"}' \
     | python -c "import sys,json;print(json.load(sys.stdin)['access_token'])")
   curl -s -X POST http://localhost:8010/api/v1/agents/<agent_id>/invoke \
     -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"env":"DEV","input":{"current_date":"请帮我查询武汉 2026-12-23 的天气"}}'
   ```

5. 打开该次运行的详情页，应能看到「应用 Skill：smoke_skill v2」、执行链路中的 Skill 标识，以及 `weather_assitant` 的工具调用节点；接口 `GET /api/v1/runs/{run_id}` 的 `applied_skills` 包含 `skill_code` 与 `version_no`。
