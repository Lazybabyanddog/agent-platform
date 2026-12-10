# Design

## Context

现有追踪只覆盖两层调用：`insight.llm_call` 与 `insight.tool_call`。两张表都已有 `parent_span_id` 列但 recorder 从未写入（恒为 `NULL`），`span_id` 是随机 16 位十六进制，`trace_service.get` 按 `started_at` 平铺排序，无法还原执行拓扑。

执行引擎 `executor.py` 用 `graph.ainvoke` 一次跑完，Graph 结构固定为 `render → llm → tools → llm`（`runtime/builder.py`）。`metrics_service` 用 PostgreSQL `percentile_cont` 做即时聚合，无时间序列。

动机见 proposal.md - Why。

## Goals / Non-Goals

**Goals:**

- 采集 Graph 节点级 span，并让模型/工具调用通过父 span 挂到所属节点，形成树。
- 链路查询返回树状拓扑，可定位最慢节点。
- 提供 Token 消耗、耗时、成功率的时序趋势。
- 前端落地运行管理视图（列表、详情、拓扑、取消、审批）。

**Non-Goals:**

- 引入 OpenTelemetry 采集/导出——本变更沿用自建 span 体系。
- 配置式 Agent 的通用审批节点编排。
- 调试台（预览会话）的拓扑改造，本变更只覆盖正式运行。

## Decisions

### D1: 用 `astream_events` 采集节点 span，不侵入节点函数

`graph.ainvoke` 改为 `graph.astream_events`，在 `on_chain_start`/`on_chain_end` 事件上按节点名（`render`/`llm`/`tools`）创建与收尾 `node_span`。节点名天然作 span 标识，循环进入的节点每次事件对生成一条独立记录。

- **备选 1**：在 `build_nodes` 每个节点函数内手动埋点——耦合 Graph 结构，新增节点需同步埋点，不选。
- **备选 2**：LangGraph callback handler——与现有端口装饰器体系割裂，`astream_events` 更直接。

与 change A 的协调：`executor.py` 在本变更与 change A（`interrupt`/resume）都被改动，两处改动正交（采集 vs 中断恢复），落地时需在同一文件合并，`astream_events` 模式下 `interrupt` 以中断事件返回、resume 仍用 `Command`。

### D2: 用 contextvars 的 span 栈传递父子关系

执行期间维护一个 contextvars 的「当前节点 span」栈：进入节点时压入其 `span_id`，`TracingModelPort`/`TracingToolPort` 记录时读栈顶作为 `parent_span_id`。这样模型/工具调用无需改动签名即可归属到正确节点。

- **备选 1**：事后从 `astream_events` 时间线反推归属——并发/重试下易错位，不选。
- **备选 2**：显式把 parent 传入 `TracingModelPort`/`TracingToolPort`——侵入调用链构造，不选。

### D3: 新增 `node_span` 表承载节点记录

新增 `insight.node_span`（`run_id`/`trace_id`/`span_id`/`parent_span_id`/`node_name`/`seq`/`started_at`/`ended_at`/`latency_ms`/`status`/`retry_no`/`io_summary`）。节点间平级（`parent_span_id` 指向 run 根），`llm_call`/`tool_call` 的 `parent_span_id` 指向所属节点。`io_summary` 按既有脱敏规则生成。

### D4: `trace_service` 从平铺改为按树组装

`get` 读取 `node_span` + `llm_call` + `tool_call`，按 `parent_span_id` 组装成树；节点下挂模型/工具调用，标记最慢节点。历史数据（`parent_span_id` 为 `NULL`）归入「未归属」分组，保证旧运行仍可读。

### D5: 指标趋势用预聚合表

新增预聚合表（按租户/Agent/时间桶聚合 Token、耗时分位、成功率），由定时任务增量落库；趋势接口读预聚合表而非实时扫描 `execution.run`。

- **备选 1**：实时 SQL 聚合——运行量上升后查询变慢，不选。
- **备选 2**：引入时序数据库——新增运维依赖，量级未到时过度设计，不选。

### D6: 前端运行管理复用 change A 接口

运行管理视图复用 change A 的 `GET /runs`、`GET /runs/{id}`、`POST /runs/{id}/cancel`、`POST /runs/{id}/resume`，并消费本变更的树状 `GET /runs/{id}/trace`。前端不重复实现后端逻辑，仅呈现与操作。

## Risks / Trade-offs

- **`astream_events` 引入事件流开销** → 只采集节点级事件与必要字段，正文摘要脱敏截断；必要时对高频节点降采样。
- **并发/重试下 span 归属错位** → contextvars 栈在每轮节点进入/退出严格配对，`span_id` 全局唯一，归属写入失败只告警不阻断执行。
- **树组装在调用密集时体积大** → 列表返回摘要层级，节点内调用按需展开，分页。
- **预聚合有延迟** → 趋势为准实时（分钟级聚合），即时指标仍走现有 `percentile_cont` 兜底。
- **旧数据无层级** → 归入「未归属」分组，不迁移历史（避免重算）。

## Migration Plan

- 数据模型：新增 `insight.node_span` 表（alembic）；`llm_call`/`tool_call` 复用已有 `parent_span_id` 列，仅开始写入。
- 接口：`GET /runs/{id}/trace` 返回结构从平铺改为树，需与前端同步切换；保留旧字段兼容一个过渡期。
- 前端：新增运行管理视图，与后端树接口同步上线。
- 回滚：停用 `astream_events` 采集、恢复 `ainvoke`，树接口退回平铺；`node_span` 表保留不影响旧链路。
