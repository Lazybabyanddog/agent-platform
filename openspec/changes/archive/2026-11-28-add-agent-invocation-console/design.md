# Design

## Context

见 `proposal.md` - Why。实现前需要知道的三件事：

- 调试台（`PlaygroundView` + `AgentPreviewPanel`）已经承担 preview：提交模型/Prompt/工具引用即时装配，支持多轮会话与回放。它是「未发布配置」的工作区。
- 正式调用 `POST /agents/{agent_id}/invoke` 只接收 `env`、`input`、可选 `session_id` 与 `timeout_s`，入参校验实际走 `render_messages(snapshot.prompt.messages, snapshot.prompt.variables, values)`——输入契约等价于 Prompt 变量声明，不存在独立的 Agent 级 input schema。
- 轨迹接口 `GET /runs/{run_id}/trace` 已经返回：`entries[]`（`type` 为 `LLM_CALL` / `TOOL_CALL`）、`summary`、`tokens`、`error_code`、`latency_ms`、可选 `content.request/response`，以及 `slowest_span_id` / `slowest_latency_ms`。`LLM_CALL.summary.tool_count` 已区分「确实没带工具（0）」与「未采集（null）」。

前端 `endpoints.ts` 已封装 `invokeAgent`、`getPointer`、`getAgentVersion`、`getRunTrace`、`listRuns`，但没有任何视图调用它们。本设计只做消费端。

## Goals / Non-Goals

**Goals:**

- 一个视图内完成：选环境 → 确认生效版本 → 按变量声明填输入 → 发起真实调用 → 查看本次解剖。
- 让「模型拿到了哪些工具卡」「模型构造了什么参数」「工具返回了什么」「哪一步最慢」在同一个时间线上可见。
- 零后端改动。

**Non-Goals:**

- 聚合指标（成功率、P95）、告警、成本报表。
- API Key 管理、对外接入文档或 curl 生成。
- 多轮对话；试调每次独立。
- 替换或改造调试台的 preview 与会话回放。

## Decisions

### D1. 独立路由 `/agents/:agentId/invoke`，不塞进调试台

备选与取舍：

```
 方案                              判断
 ---------------------------------+--------------------------------------------
 Playground 加 preview/invoke 切换  否决：输入模型不同（对话正文 vs 变量表单），
                                   且 Playground 已挂会话列表与回放，语义会混
 AgentDetailView 内加 Tab           否决：详情页已承载配置/版本/发布/体检，
                                   继续加会膨胀；也拿不到可分享的深链接
 独立视图 + 独立路由                采用：职责单一，可从列表与详情页直达
```

`meta.permission` 用 `agent:invoke`，与后端权限一致，不新增权限点。

### D2. 输入表单由发布版本的 Prompt 变量声明驱动

```
 agent + env
    |
    +-- getPointer(agent, env) --> 404? --> 阻断并给出发布入口
    |                                  |
    |                                  v
    |                             agent_version_id / release_id / version_no
    |                                  |
    +-- getAgentVersion(version_id) --> snapshot.prompt.variables
                                       |
                                       v
                              VariableForm（名称/类型/必填/默认/描述）
```

- `AgentVersion.snapshot` 在 TS 契约里是 `{ [key: string]: unknown }`，需要窄类型守卫读取 `prompt.variables`；形状不符时渲染空表单并提示「该版本未声明输入」，不抛错。
- 类型转换沿用 `AgentPreviewPanel` 的 `coerce` 规则（`number` 转数字、`boolean` 转布尔、其余按字符串），避免两处口径不一致。
- 新建 `VariableForm.vue` 只承担「表单态」，不复用 `AgentPreviewPanel` 的对话态逻辑——后者把必填变量当作对话正文，与试调语义相反。
- 切换环境只重解析版本与表单初值；已填值按变量名保留（对应 spec 场景「切换环境后重解析」）。

### D3. 解剖视图直接消费现有轨迹接口，不改后端

| 条目 | 字段来源 | 展示 |
|---|---|---|
| 模型调用 | `label`（模型名）、`tokens`、`latency_ms`、`summary.tool_count` | 模型、耗时、输入/输出 Token、「本次携带 N 个工具卡」 |
| 工具调用 | `label`（工具编码）、`summary`（参数摘要 + 响应摘要）、`error_code`、`latency_ms` | 工具、参数摘要、响应摘要、状态、错误码、耗时 |
| 最慢步骤 | `slowest_span_id` / `slowest_latency_ms` | 条目高亮并标注耗时 |
| 正文 | `content.request` / `content.response` | 可展开；为 `null` 时隐藏正文并只显示摘要 |

不新增后端字段的理由：`trace_service` 已把「模型卡数量」`tool_count`、工具参数脱敏摘要 `summarize_arguments`、响应摘要都算好了；若前端自行解析模型请求体来还原工具卡，就会与供应商请求格式耦合，换模型即失效。

### D4. 工具卡详情做防御式读取

`content.request` 是模型供应商请求体的原样留存，形状不稳定。展示工具卡时按「有 `tools` 就用、没有就退回 `tool_count`」处理：

```
 content.request.tools 存在? --是--> 列出工具名与描述（可展开原文）
          |
          否
          v
 只显示 summary.tool_count + 「展开原始请求」
```

原始请求始终保留「查看原文」入口，保证信息不丢。

### D5. 运行列表用 `listRuns({ agent_id, kind: 'INVOKE' })`

- `kind: 'INVOKE'` 天然排除预览运行，满足 spec 的隔离要求。
- `RunSummaryItemResponse` 没有 `version_no` 与耗时字段：版本号用一次 `listAgentVersions` 建立 `id -> version_no` 映射，耗时用 `finished_at - started_at` 计算；两者都不需要新增接口。
- 选中的运行写入路由 query（`?run=<id>`），刷新后直接恢复该次解剖。

### D6. 试调不携带 `session_id`

每次试调都是独立运行，避免在调试台的会话列表里凭空多出会话。UI 不暴露会话输入；将来需要多轮试调时再单独设计，不复用 preview 的会话语义。

### D7. 未发布时阻断而非降级

`getPointer` 返回 404（该环境无指针）时显示「该环境未发布」，禁用调用并给出跳转发布页的入口。不做「自动回退到 DEV」这类隐式降级——那会让用户以为自己在验证 PROD。

## Risks / Trade-offs

- **试调写入 `RunKind.INVOKE` 且 `caller_type` 为 `USER`** → 与外部系统调用同口径。本变更没有指标，暂不处理；做指标时必须区分人工试调，否则线上调用量会被自己的测试污染。已在 proposal 中记为已知取舍。
- **`content.request` 形状随供应商变化** → D4 的防御式读取 + 「查看原文」兜底，避免展示层因换模型而崩。
- **`snapshot.prompt.variables` 结构变更** → 窄类型守卫 + 空表单提示；表单失效不应阻断调用（允许退回原始 JSON 输入）。
- **同步调用超时可能超过前端等待** → 不自行中断请求，按后端返回的错误码提示；长耗时引导改用异步（该能力尚未实现，本变更只提示）。
- **无正文权限时信息量下降** → 只显示 `summary` 与长度，符合 `insight/execution-trace` 的既有约束，不越权补数据。

## Migration Plan

纯前端新增，无数据迁移与后端部署顺序要求。回滚方式：移除路由与两个入口即可，已产生的运行记录保持可查。
