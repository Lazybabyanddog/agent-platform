# Proposal

## Why

当前追踪只有 `llm_call` 与 `tool_call` 两层平铺记录：`span_id` 随机生成、`parent_span_id` 恒为空，无法还原一次执行的拓扑——哪次模型调用发生在哪个 Graph 节点、节点循环了几次、耗时瓶颈在哪一步。异步执行落地（change A）后，运维还需要能查看任务进度、取消任务、处理人工审批。本变更补齐执行的可观测性与运行管理界面。

## What Changes

- 新增 Graph 节点级 span 采集：在执行引擎的节点事件流上记录每个节点的起止时间、耗时、重试次数与输入输出摘要。
- 补全 span 层级：模型调用与工具调用的父 span 关联到所属 Graph 节点，形成树状结构。
- 链路查询从「平铺按时间排序」改为「按父 span 组装成树」，返回一次执行完整拓扑。
- 新增运行指标趋势：按时间序列聚合 Token 消耗、耗时分布与成功率。
- 前端新增运行管理视图：异步 Run 列表、进度、详情（含执行链路拓扑）、取消入口与人工审批操作。

## Capabilities

### New Capabilities

- `console/run-management`: 异步运行任务的管理界面——列表、进度、详情、执行链路拓扑、取消与人工审批的呈现与操作。

### Modified Capabilities

- `insight/execution-trace`: 新增 Graph 节点 span 的记录与层级关系、按树组装链路、运行指标的时间趋势查询。

## Impact

- **后端**：`contexts/execution/runtime/executor`（`ainvoke` → 节点事件流采集）；`contexts/insight`（`tracing`、`recorder`、`trace_service`、`metrics_service`、`tables`）。
- **数据模型**：新增 `insight.node_span` 表；`insight.llm_call`/`insight.tool_call` 写入 `parent_span_id`。
- **API**：`GET /runs/{id}/trace` 改为返回树状链路；新增运行指标趋势接口。
- **前端**：新增运行管理视图。
- **依赖**：后端 trace 层级补齐可与 change A 并行（同步路径即可生效）；前端运行管理（取消/审批/进度）依赖 change A 的异步接口。
