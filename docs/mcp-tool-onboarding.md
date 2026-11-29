# MCP 工具接入规范（Spring Cloud / Spring AI）

面向把业务域接口接入中台的业务方：把一组 Spring 服务的方法暴露成 MCP 工具，登记进中台，被 Agent 调用。
本文只讲**怎么设计、怎么登记、怎么验收**；字段的取值规则与失败映射不在本文重复。

## 事实源

本文的每条约束都能指回一处实现。发现两边不一致时，以代码或下列文档为准，并把本文当缺陷修掉。

| 事实 | 位置 |
| --- | --- |
| `spec` 字段语义、`curl` 示例、失败映射 | 仓库根目录 `README.md` 的「工具接入（HTTP / MCP）」章节 |
| `input_schema` 与 `model_schema` 的校验语义、`warnings` | `docs/tool-contract.md` |
| 传输白名单、`stdio` 拒绝理由 | `backend/src/agent_platform/contexts/catalog/domain/tool.py` 的 `MCP_TRANSPORTS` |
| 单次超时上限、默认超时 | 同文件 `MAX_TIMEOUT_S`、`_validate_timeout()` |
| 探测结论取值 | `.../catalog/domain/enums.py` 的 `McpProbeVerdict` |
| 每次调用新建会话、不复用连接 | `.../catalog/infrastructure/mcp_client.py` 的 `SdkMcpSession` |
| 鉴权头如何拼 | `.../catalog/application/tool_service.py` 的 `build_auth_headers()` |

## 1. 支持范围与硬约束

平台接的是**远程 MCP server 的单个工具**：一个工具 = 一个远端地址 + 一个远端工具名 + 一份契约。业务方需要自己把 Spring 服务暴露成 MCP server（`streamable_http` 端点），中台不代管进程、不代建端点。

| 约束 | 实际情况 | 违反时 |
| --- | --- | --- |
| 传输方式 | 只有 `streamable_http`（缺省）与 `sse` | `422 VALIDATION_FAILED`，字段 `spec.transport` |
| `stdio` | 不支持，明确拒绝 | 同上 |
| 地址 | 必须是绝对 `http(s)` 地址 | `422`，字段 `spec.url` |
| 单次调用超时 | 上限 60 秒，默认 15 秒 | `422`，字段 `spec.timeout_s` |
| 鉴权 | 只支持平台凭据引用（`bearer` / `header` / `none`） | `422`，字段 `spec.auth.secret_code` |
| 两套契约 | `model_schema` 与 `input_schema` 必须结构等价，只有注解可不同 | 保存被拒 |
| 连接复用 | 每次调用新建会话 | 无报错，表现为状态丢失 |
| 身份透传 | 没有：平台只注入一个凭据，不传"谁在调用" | 需自行设计（见 §5） |
| 自动重试 | 没有：失败就是失败 | 无重试，靠 Agent 决策 |

为什么拒绝 `stdio`：平台是集中式调用方，不能也不该在调用时启动业务进程。想把本地命令行工具包成 MCP，先在业务侧起一个 `streamable_http` 端点。

代码位置：`catalog/domain/tool.py:20`（`MAX_TIMEOUT_S = 60`）、`:23`（`MCP_TRANSPORTS`）、`:85`（`validate_mcp_endpoint()`，探测与保存共用）、`:117`（`_validate_timeout()`，超时区间校验）。

### 字段速查

本文不列字段默认值与取值规则，只给入口：

| 想查什么 | 去哪 |
| --- | --- |
| `transport` / `url` / `tool_name` / `timeout_s` / `auth` | `README.md` →「工具接入（HTTP / MCP）」 |
| `input_schema` / `output_schema` / `model_schema` | `docs/tool-contract.md` |
| 探测与试调用的请求体 | `backend/src/agent_platform/contexts/catalog/api/schemas.py` |

## 2. 工具粒度：一个工具是一个业务动作

**结论**：按"业务动作"切，不按 REST 资源切。一个工具应当对应"Agent 会一口气决定去做的一件事"。

| 反面（REST 1:1） | 正面（业务动作） |
| --- | --- |
| `create_order` / `get_order` / `update_order` / `delete_order` / `list_orders` 五个工具 | `create_order` + `query_order_status` 两个工具 |
| `get_customer` / `get_customer_address` / `get_customer_credit` 三个工具 | `get_customer_profile`：一次返回地址与额度 |
| `search_by_id` / `search_by_name` / `search_by_phone` 三个工具 | `search_customer`：一个参数区分检索维度 |

代价是可观察的：Agent 运行时会把**每个绑定工具**的契约装进每一次模型请求（`execution/runtime/nodes.py` 构造 `ToolBinding`，`execution/infrastructure/llm/langchain_adapter.py:144` 用 `bind_tools` 全量下发）。工具越多，每轮 token 越贵、模型选错工具的概率越大。REST 的读接口天然细，MCP 工具要替模型做一次聚合。

经验上单个业务域 5~15 个工具比较合适。**这是经验区间，不是平台的校验规则**——平台不会因为你提交了 16 个工具而拒绝，也不会检查两个工具是否应该合并。

## 3. 超时与长任务

单次调用超时上限 60 秒（`MAX_TIMEOUT_S`），实际耗时按**建连 + initialize + 调用**整体计算；超时返回 `504 TOOL_TIMEOUT`，平台不重试。

所以耗时动作必须在契约层拆开，而不是把超时调大（也调不大）：

| 工具 | 职责 | 返回 |
| --- | --- | --- |
| `submit_report_job` | 收下任务、立刻返回 | `{"task_id": "..."}` |
| `query_job_status` | 按 `task_id` 查进度 | `{"status": "RUNNING\|DONE\|FAILED", "result": ...}` |

提交侧的工具契约大致长这样，`timeout_s` 留在上限之内即可（示例 20 秒，够建连与收单）：

```json
{
  "transport": "streamable_http",
  "url": "https://order.example.com/mcp",
  "tool_name": "submit_report_job",
  "timeout_s": 20,
  "input_schema": {
    "type": "object",
    "properties": {
      "month": {"type": "string", "format": "date", "examples": ["2026-11"]}
    },
    "required": ["month"]
  }
}
```

Agent 的调用序列因此变成：提交 → 拿到 `task_id` → 若干轮后查询 → 拿到结果。这段序列由 Agent 的多步推理完成，**平台不会轮询**：一个"提交后永远 `RUNNING`"的任务会让 Agent 一直查下去，所以 `query_job_status` 必须返回明确的终态，并把"查不到任务"也表达成一个明确的返回值而不是异常。

把状态标成业务终态（`returns.terminal_statuses`）可以避免 Agent 把"没有数据"当成失败反复重试，写法见 `docs/tool-contract.md` 的「返回语义」。

## 4. 鉴权与身份：只有一个凭据，没有调用者身份

平台按契约里的 `auth` 声明拼请求头：`bearer` 拼 `Authorization`，`header` 拼自定义头名，凭据来自平台密钥库的引用（可以填编码，也可以填引用 id，两种写法都会被归一化）。探测与执行走同一条路径，所以"探测能通、调用 401"这类错位不会发生。

需要注意的两点：

1. **凭据是工具级的，不是用户级的**。同一租户共用一份凭据，远端看到的永远是同一个调用者。
2. **平台不传"谁在调用"**。没有用户 header、没有租户 header，也没有调用链透传（排查只能靠中台轨迹与远端日志按时间对齐）。

因此凡是"操作我自己的数据"语义的工具，必须把用户标识设计成**入参**，由业务侧自己校验：

```json
"spec": {
  "tool_name": "query_my_orders",
  "input_schema": {
    "type": "object",
    "properties": {
      "user_id": {"type": "string", "description": "调用者工号，由 Agent 从会话上下文取值后传入"}
    },
    "required": ["user_id"]
  }
}
```

这是当前限制而非推荐做法。风险也很直接：`user_id` 是模型填的，远端若不做二次校验就能被越权读取。**远端必须自己校验 `user_id` 与凭据所代表的调用权限**，不要把 `user_id` 当成身份认证结果。

## 5. Schema 来源：让注解生成，不要手抄

MCP 的价值之一是 Schema 由代码生成：Spring AI 从方法签名与注解导出 `inputSchema`，中台探测时拿到它并直接写进契约。

```java
@Component
public class OrderTools {

    @Tool(description = "把订单草稿提交为正式订单，返回订单号")
    public String createOrder(
            @ToolParam(description = "客户编号，如 C-10293") String customerId,
            @ToolParam(description = "商品行，JSON 数组字符串") String lines) {
        return orderService.submit(customerId, lines);
    }
}
```

注解就等于业务方对模型的说明书：`description` 写"什么时候用它、返回什么"，参数写清格式与示例。中台会把 `description` 作为工具描述下发给模型，工具卡就长这样。注解的包名与注册方式随 Spring AI 版本变化，以所用版本的官方文档为准。

平台侧有两套契约（详见 `docs/tool-contract.md`）：

- `input_schema`：平台执行前校验入参用的**真实协议**。
- `model_schema`：模型看到的契约，可以与 `input_schema` 的注解（`description` / `format` / `examples` / `title`）不同，但结构必须一致。

因此：**不要在平台上手写第二份 Schema**。把探测拿到的 `input_schema` 原样提交，需要给模型补充说明时再通过契约编辑器只加注解；结构类字段改不了，改了结构就会被保存校验拒绝（`422`）。

`output_schema` 可选。填了就在返回后校验，不符返回 `502 TOOL_OUTPUT_INVALID`。建议至少声明顶层结构与必填字段，把"远端返回了非预期结构"变成可识别错误，而不是让脏数据流到模型。

## 6. 无状态：每次调用都是新会话

`SdkMcpSession` 每次调用新建连接、新建 `ClientSession`、重新 `initialize`，调用结束即销毁，**不复用连接、不保留会话**。

这意味着：

- 不能依赖 MCP 会话内的状态（`initialize` 里存的东西、session 级变量、资源订阅）；
- 不能依赖服务端的"上一次调用"（上次传的参数、游标、临时文件句柄）；
- 任何上下文都必须由入参携带，或由业务侧持久化（DB / Redis），用 id 串起来。

最常见的踩坑：本地联调时客户端复用了长连接，一切正常；上线后中台每次都新建会话，行为立刻不同。验收时请按"每次调用都是独立的第一次调用"来测。

## 7. 手工登记流程

一个工具一个工具地登记时按这五步走；同一服务端上有多个工具时，改用 §8 的接入点批量导入。以下路径都在 `http://<host>:8010/api/v1` 下，`Authorization: Bearer $TOKEN`；写操作需要 `TOOL_MANAGE`，读操作需要 `TOOL_READ`。

**第 1 步：探测，拿远端清单**

`POST /tools/probe-mcp`，请求体只要"连到哪里、怎么连"（`transport` / `url` / `auth` / `headers` / `timeout_s`），不含工具名——那正是产出。

成功标志：`verdict` 为 `OK`，`tools[]` 里能找到目标工具，`input_schema` 有内容。
探测不落库，不产生工具或版本，可以随便试。

`verdict` 的其他取值直接对应故障类型：`MCP_PROBE_AUTH_FAILED`（凭据错或分类不符）、`MCP_PROBE_TIMEOUT`（超过 `timeout_s`）、`MCP_PROBE_UNREACHABLE`（连不上：地址错、服务没起、被网络策略挡）、`MCP_PROBE_PROTOCOL_ERROR`（能连但不是合法的 MCP 端点）。`error_summary` 是截断摘要，不含远端原始响应体。

**第 2 步：创建工具（同时产生 v1）**

`POST /tools`，请求体 `{code, name, description, type: "MCP", spec, risk_level}`。

- `code`：租户内唯一，`[A-Za-z0-9_.-]`，≤64，建议 `域_动作`（如 `order_create`）。
- `spec`：把第 1 步拿到的 `tool_name` 与 `input_schema` 原样填进去，加上 `url` / `transport` / `auth` / `timeout_s`。
- `risk_level`：`READ_ONLY` / `WRITE` / `HIGH`。`HIGH` 在执行时必须显式带 `allow_high_risk: true`，否则 `403 TOOL_RISK_BLOCKED`。

成功标志：`201`，响应里 `latest_version_no` 为 `1`。**创建工具即产生首个版本**，不需要再单独调一次版本接口。

`code` 重复返回 `409 CONFLICT`；契约不合法返回 `422 VALIDATION_FAILED`，`details[].field` 会指到具体字段（如 `spec.timeout_s`）。

**第 3 步：需要改契约时才建新版本**

`POST /tools/{tool_id}/versions`，请求体 `{spec, risk_level}`。

版本不可变：已发布的版本永远指向它自己的契约。改地址、改 Schema、改超时都是"新建一个版本"，旧版本留给还引用它的 Agent 版本。响应里的 `warnings` 是不阻塞保存的提示（例如日期参数缺 `format`），不处理也能用，但模型只能靠参数名猜格式。

**第 4 步：授权给租户**

`POST /tools/{tool_id}/grant`（无请求体），`GET /tools/{tool_id}/grant` 可查当前状态。

**没有这一步，后面一定失败**：未授权的工具不能被 Agent 引用，也不能试调用，`POST /tool-versions/{version_id}/execute` 返回 `409 RESOURCE_UNAVAILABLE`。工具停用（`DISABLED`）或已删除同理。

**第 5 步：试调用**

`POST /tool-versions/{version_id}/execute`，请求体 `{arguments, allow_high_risk}`。`version_id` 从 `GET /tools/{tool_id}/versions` 取。

成功标志：`status` 为 `SUCCESS`，`output` 符合你声明的 `output_schema`，`latency_ms` 是真实远端耗时。

失败时看 `error_code`：

| `error_code` | HTTP | 含义 |
| --- | --- | --- |
| `VALIDATION_FAILED` | 422 | 入参不符 `input_schema`（或契约本身不合法） |
| `TOOL_MCP_ERROR` | 502 | 远端报错（`isError`）或连接/协议异常，`details` 里有远端工具名与截断摘要 |
| `TOOL_TIMEOUT` | 504 | 超过 `timeout_s` |
| `TOOL_OUTPUT_INVALID` | 502 | 返回结构不符 `output_schema` |
| `RESOURCE_UNAVAILABLE` | 409 | 未授权 / 已停用 / 已删除 |
| `TOOL_RISK_BLOCKED` | 403 | `HIGH` 风险未显式确认 |

**第 6 步：绑定 Agent 版本并发布**

把 `version_id` 写进 Agent 版本的 `tool_version_ids`，发布后 Agent 才会带上这个工具。只做到第 5 步的现象是"工具在列表里、试调用正常，但 Agent 永远不调用它"——因为发布快照里没有它。

## 8. 接入点批量导入

一个业务域通常 5~15 个工具。逐个走 §7 等于把同一份地址与凭据抄 5~15 遍：同一个服务端的地址与凭据被复制进 N 个不可变版本，接入点是否还活着也只能靠逐个工具试调用。

把服务端登记成**接入点**（`code` + 一套连接配置），再以它为锚点一次导入一批工具。接入点只是登记锚点，不是执行依赖：导入产生的每个工具版本仍把连接配置与远端契约完整固化在自己的 `spec` 里（详见 §8.5）。

### 8.1 登记接入点

`POST /mcp-servers`，请求体：

| 字段 | 说明 |
| --- | --- |
| `code` | 租户内未删除接入点之间唯一，`[A-Za-z0-9_.-]`，≤64；删除后立即释放 |
| `name` / `description` | 名称必填（≤160），用途说明可选（≤2000） |
| `transport` | `streamable_http`（缺省）或 `sse`；`stdio` 明确拒绝 |
| `url` | 绝对 `http(s)` 地址 |
| `auth` / `headers` / `timeout_s` | 与工具契约的端点部分同名同义；鉴权填凭据编码（`secret_code`）或引用 id |

成功标志：`201`，`status` 为 `ACTIVE`，`latest_probe` 为空（还没探活过）。`code` 冲突返回 `409`，`details[].field` 为 `code`；端点不合法返回 `422`，字段指到 `transport` / `url` / `timeout_s` / `auth.type`。

### 8.2 探活

`POST /mcp-servers/{server_id}/probe`，无请求体。返回：

```json
{"verdict": "OK", "latency_ms": 42, "tool_count": 5, "error_summary": null, "created_at": "..."}
```

- `verdict` 与工具探测同一套取值（`OK` / `MCP_PROBE_AUTH_FAILED` / `MCP_PROBE_TIMEOUT` / `MCP_PROBE_UNREACHABLE` / `MCP_PROBE_PROTOCOL_ERROR`）。
- 远端清单为空时是 `OK` + `tool_count: 0`，不是失败。
- 探活**不建工具、不出版本、不写调用记录**，失败也不改接入点状态；每次结论留一条只追加的记录，列表展示最近一条。

### 8.3 批量导入

`POST /mcp-servers/{server_id}/import-tools`，请求体：

```json
{
  "tools": [
    {"remote_name": "list_orders", "code": "order_list"},
    {"remote_name": "create_order", "code": "order_create"}
  ],
  "risk_level": "WRITE"
}
```

| 字段 | 说明 |
| --- | --- |
| `tools[].remote_name` | 远端声明的工具名，必须存在于当前远端清单 |
| `tools[].code` | 落库编码，`[A-Za-z0-9_.-]`，≤64，租户内未删除工具之间唯一 |
| `risk_level` | `READ_ONLY` / `WRITE` / `HIGH`，整批共用 |

三条硬约束：

1. **Schema 由服务端现取**：请求体不带 `input_schema`。导入时服务端向远端重新取一次清单，用远端的 `name` / `description` / `input_schema` 构造契约。改客户端手里的副本没有用——那只是把时间窗内的漂移固化进不可变版本。
2. **单批上限 50**：超过整批拒绝（`422`，`details[].field` 为 `tools`），一条都不导入；不会静默只导前 50 个。
3. **逐条回报**：响应是数组，每条 `{remote_name, code, status, reason, tool_id}`，`status` 只有三种取值：

| `status` | 含义 | `reason` |
| --- | --- | --- |
| `created` | 已创建工具与 v1 版本 | `null`，`tool_id` 有值 |
| `skipped` | `code` 已存在，**不覆盖**既有工具与其版本 | 冲突说明 |
| `failed` | 远端未声明该工具 / 同批 `code` 重复 / 远端 Schema 不合法 | 可读原因 |

导入产生的工具是 `ACTIVE` 且带 `mcp_server_id` 来源标记，但**没有授权**。

### 8.4 导入后必须授权

批量导入不自动授权：授权是治理动作，不该由导入顺手完成。

`POST /tools/{tool_id}/grant`（无请求体）。授权前：

- Agent 版本无法绑定该工具；
- `POST /tool-versions/{version_id}/execute` 返回 `409 RESOURCE_UNAVAILABLE`。

逐条授权即可，路径与手工登记完全一致（§7 第 4 步）。控制台在导入结果区与工具列表对未授权工具标注「未授权」，可从该处直接进入授权。

### 8.5 接入点只是登记锚点

- **改接入点地址不会改已导入工具的版本**。`GET /mcp-servers/{server_id}/tools` 中某工具的 `url_drift` 为 `true`，表示其最新版本 `spec.url` 已与接入点 `url` 不一致——这是提示，不是错误，平台不会替你重写版本。
- **停用接入点不影响已导入工具的执行**。接入点只管登记与探活，工具是否可用由工具自身的状态与授权决定。
- **删除接入点不影响已导入工具**：工具、版本与历史调用都保留，只是来源关联置空，界面回退展示「接入点已删除」。

要让某工具指向新地址，只能给它建新版本（§7 第 3 步），旧版本留给还引用它的 Agent 版本。

## 9. 接入验收清单

每条都能自己观察到，逐条打勾即视为接入完成。

- [ ] **探测通过**：`POST /tools/probe-mcp` 的 `verdict == "OK"`，且 `tools[]` 中包含目标 `tool_name`。
- [ ] **契约来自远端**：创建工具时提交的 `input_schema` 与探测返回的一致（没有手改结构）。
- [ ] **入参被校验**：故意漏掉一个 `required` 参数试调用，返回 `422 VALIDATION_FAILED`，`details[].field` 指到缺失参数。
- [ ] **出参被校验**：`output` 符合声明的 `output_schema`；故意让远端返回缺字段时，错误码是 `502 TOOL_OUTPUT_INVALID` 而不是把脏数据交给模型。
- [ ] **失败不透传**：远端报错时返回 `502 TOOL_MCP_ERROR`，`details` 里只有远端工具名与截断摘要，没有远端原始响应体。
- [ ] **超时可控**：让远端故意慢于 `timeout_s`，返回 `504 TOOL_TIMEOUT`，总耗时大约等于 `timeout_s`。
- [ ] **无状态**：连续两次调用之间不共享任何状态（第二次调用不依赖第一次的会话）。
- [ ] **授权生效**：未授权时试调用返回 `409 RESOURCE_UNAVAILABLE`，授权后返回 `SUCCESS`。
- [ ] **轨迹可查**：控制台轨迹里能看到这次工具调用的远端工具名、耗时与状态，且与 `execute` 的 `latency_ms` 量级一致。
- [ ] **Agent 侧生效**：把版本绑定进 Agent 版本并发布后，一次真实 invoke 的轨迹里出现该工具调用。

清单里最难做到的是"契约来自远端"与"无状态"——它们不报错，只在运行一段时间后以"模型看不到参数说明"或"偶发上下文丢失"的形式出现。
