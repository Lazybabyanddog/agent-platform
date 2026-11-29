# Proposal

## Why

控制台已经能创建、配置、生成版本、发布到 DEV/TEST/PROD，但发布之后没有地方能真正调用它一次。调试台走的是 preview——提交模型/Prompt/工具引用即时装配，不经过发布指针；而正式 `POST /agents/{id}/invoke` 虽已实现，前端只封装了 `invokeAgent()`，没有任何页面调用。

这留下一个空洞：**"发布出去的这个版本到底能不能跑"只能靠手敲 curl 验证**。对带工具的 Agent 尤其致命——模型是否按契约构造参数、工具失败后能否改参重试、参数校验失败是否留下可定位的字段路径，这些都只有在真实调用里才看得见。而当前 trace 抽屉只能从预览会话进入，且把工具调用压成一行工具名，看不到模型拿到什么工具卡、构造了什么参数。

在开始构建第一个带工具的 Agent 之前补上这个入口，比在其上继续堆功能更划算：它同时是后续所有会话与指标功能的验证手段。

## What Changes

- 新增控制台「试调」视图：选择 Agent 与环境，解析该环境的发布指针，按版本绑定的 Prompt 变量声明生成输入表单，发起一次真实 `invoke`。
- 展示本次结果与预算消耗：状态、输出、步骤数与 Token 用量、发布版本与 `config_hash`、`trace_id`。
- 新增单次执行解剖：按时间线合并模型调用与工具调用，模型调用标出本次携带的工具卡数量、Token 与耗时，工具调用标出工具编码、参数摘要、响应摘要、错误码与耗时，并标记最慢步骤。
- 支持展开查看脱敏后的请求与响应正文；无正文查看权限时降级为摘要与长度。
- 目标环境未发布时阻断调用并给出前往发布的入口，不发起请求。
- 输入校验失败时就地提示缺失或类型不符的字段，且不产生运行记录。
- 提供该 Agent 最近正式运行列表，可回看任一次运行的解剖，刷新页面后仍可复看。
- 不改后端接口、不改数据库、不改权限模型。

明确不做：聚合指标（成功率、P95）、告警、成本报表、API Key 管理与外部接入指引、评测与版本对比。

## Capabilities

### New Capabilities

- `console/agent-invocation`: 控制台对已发布 Agent 发起真实调用、并对单次执行做模型与工具链路解剖的界面行为。

### Modified Capabilities

无。后端 `execution/agent-invocation` 的调用契约与 `insight/execution-trace` 的轨迹契约均不变，本变更只消费它们。

## Impact

- 前端新增视图 `frontend/src/views/InvocationConsoleView.vue` 与路由 `/agents/:agentId/invoke`；新增变量输入与轨迹时间线组件。
- 复用已封装接口：`invokeAgent`、`getPointer`、`getAgentVersion`、`getRunTrace`、`listRuns`。
- `AgentListView` 与 `AgentDetailView` 增加进入入口；`PlaygroundView` 保持不变（仍只做 preview）。
- 无后端、数据库、依赖变更。
- 已知取舍：试调写入 `RunKind.INVOKE` 且 `caller_type` 为 `USER`，与外部调用同口径。当前没有指标，暂不处理；将来做指标时需要区分人工试调，否则会混入线上调用量。
