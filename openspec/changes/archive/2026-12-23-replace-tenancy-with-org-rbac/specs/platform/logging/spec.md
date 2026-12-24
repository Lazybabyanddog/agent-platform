# Spec Delta

## ADDED Requirements

### Requirement: 请求上下文标识与调用者标识

系统 SHALL 为每个受理的请求生成或沿用 `trace_id` 与 `request_id`，在认证成功后补充 `actor_id`，并在进入一次 Agent 执行后补充 `run_id`；该请求内产生的所有日志都必须携带这些标识，响应头也必须回传 `trace_id` 与 `request_id`。后台异步进程 SHALL 在启动时标明自己的服务名，不继承任何请求级上下文。

#### Scenario: 一次请求内的日志可被串联

- **WHEN** 携带 `X-Trace-Id` 发起一次调用
- **THEN** 该请求产生的全部日志携带同一 `trace_id`，响应头回传同一个值

#### Scenario: 调用者标识出现在认证之后的日志中

- **WHEN** 已认证用户触发一次需要落日志的操作
- **THEN** 该请求后续日志包含该用户的 `actor_id`，且未认证请求的日志中该字段为空

#### Scenario: 执行日志带运行标识

- **WHEN** 一次 Agent 执行开始
- **THEN** 本次执行产生的模型调用、工具调用与节点日志都携带该次运行的 `run_id`

## MODIFIED Requirements

### Requirement: 结构化日志字段契约

系统 SHALL 以结构化形式输出每条日志，并固定包含 `timestamp`、`level`、`event`、`service`、`environment` 五个字段；`trace_id`、`request_id`、`actor_id`、`run_id` 四个字段必须存在，无对应上下文时以空值呈现，不得缺键。`event` 使用点分命名表达事件类型（如 `llm.call`、`mcp.probe`），语义不得只依赖自由文本描述。

#### Scenario: 生产模式输出可被机器解析

- **WHEN** 以 JSON 输出模式启动服务并处理一次请求
- **THEN** 每行日志为单条 JSON 对象，且包含上述九个固定字段

#### Scenario: 开发模式不丢字段

- **WHEN** 以人类可读输出模式启动服务
- **THEN** 输出仍携带相同的字段集合，仅渲染形式不同

#### Scenario: 框架自身日志并入同一结构

- **WHEN** HTTP 服务器输出访问日志或第三方库输出告警
- **THEN** 这些记录与业务日志使用同一字段结构与同一输出通道，不出现第二种格式

## REMOVED Requirements

### Requirement: 上下文标识贯穿日志

**Reason**: 原需求要求在认证成功后补充 `tenant_id` 并以租户标识场景验收，去掉租户后日志上下文标识改为 `actor_id`，由「请求上下文标识与调用者标识」承接。

**Migration**: 请求日志上下文字段 `tenant_id` 替换为 `actor_id`，其余 `trace_id`、`request_id`、`run_id` 的生成与传递规则不变。
