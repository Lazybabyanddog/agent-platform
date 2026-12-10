# Tasks

## 1. 节点 span 数据模型

- [x] 1.1 新增 `insight.node_span` 表（`run_id`/`trace_id`/`span_id`/`parent_span_id`/`node_name`/`seq`/`started_at`/`ended_at`/`latency_ms`/`status`/`retry_no`/`io_summary`），套用租户 RLS。验证：alembic 升级后表存在且受 RLS 约束。
- [x] 1.2 确认 `insight.llm_call`/`insight.tool_call` 的 `parent_span_id` 列可写入（复用现有列）。验证：recorder 写测试值后可读回该列。

## 2. 节点 span 采集

- [x] 2.1 在节点进入/离开时创建与收尾 `node_span`（`render`/`llm`/`tools`）。实现偏离 design D1：LangGraph 节点运行在独立 task，事件消费侧设置的 contextvars 传不进节点（已用探针验证），故改用 `build_graph` 中通用包装节点函数（`functools.wraps` 保留签名），执行流程仍为 `ainvoke`，interrupt 语义不变。验证：单测断言一次执行落出各节点记录，循环节点每次进入各一条。
- [x] 2.2 用 contextvars 维护「当前节点 span」栈，节点进入压栈、离开弹栈。验证：单测断言栈在节点生命周期内正确配对。
- [x] 2.3 `TracingModelPort`/`TracingToolPort` 记录时读栈顶写入 `parent_span_id`。验证：单测断言模型/工具调用记录的父 span 指向所属节点。

## 3. 树状链路组装

- [x] 3.1 `trace_service.get` 改为按 `parent_span_id` 组装成树，节点下挂模型/工具调用并标记最慢节点。验证：单测断言返回树结构层级正确。
- [x] 3.2 历史数据兼容：`parent_span_id` 为空的旧记录归入「未归属」分组。验证：单测断言无层级的旧运行仍可读且不报错。
- [x] 3.3 `GET /runs/{id}/trace` 返回树状结构。验证：集成测试断言接口返回按节点层级的链路。

## 4. 指标趋势

- [x] 4.1 新增预聚合表（租户/Agent/时间桶聚合 Token、耗时分位、成功率）与定时聚合任务。验证：单测断言聚合任务增量落库正确。
- [x] 4.2 新增趋势接口，读预聚合表返回时间序列。验证：单测断言返回按时间分桶的 Token 与成功率序列。

## 5. 前端运行管理视图

- [x] 5.1 运行任务列表：按时间倒序、分页、按状态与 Agent 筛选（状态筛选补到服务端 `GET /runs?status=`，避免前端只过滤当前页导致总数错位）。验证：本地起服务后在 `/runs` 选中「已取消」仅剩 3 条且分页总数随之变化，行内展示 Agent 名称与耗时。
- [x] 5.2 运行详情与执行链路拓扑：展示详情与按节点层级的拓扑，节点展开看调用。验证：真实运行（render→llm）详情页展示 2 个节点、最慢节点标记与节点下 1 次模型调用，展开可见请求/响应与 `io_summary` 摘要（敏感字段已脱敏为 `***`）。
- [x] 5.3 取消入口：可取消状态提供取消，终态隐藏入口。验证：待执行运行在列表与详情页均出现取消入口，确认后状态变为「已取消」且入口消失；成功/失败/已取消运行不显示入口。
- [ ] 5.4 人工审批：展示等待任务及其原因/所需输入，提供通过/拒绝/补充输入。**已实现未验证，随本变更归档延期**：`RunDetailView` 已从 `run.error.interrupt` 取暂停点请求内容，提供通过/拒绝/补充输入三种决策并组装 `resume_value`，调 `POST /runs/{id}/resume`。验证缺口：执行侧仍没有会产生 `WAITING` 的 interrupt 工具，造不出真实等待任务，无法端到端联调。**承接方**：后续独立的"人工审批（interrupt 工具）"变更，工具落地后补齐该场景的集成测试与手工验证。

## 6. 集成验证

- [x] 6.1 端到端：执行 → 节点采集 → 树查询 → 前端拓扑展示。验证：起 outbox/runner 后提交真实运行，`GET /runs/{id}/trace` 返回 render/llm 两节点（llm 标记最慢），前端拓扑与展开调用一致。
- [x] 6.2 回归：现有 trace 平铺查询、正文权限与脱敏行为不变。验证：`tests/integration/test_trace.py`、`test_metrics.py`、`test_insight_run_scope.py`、`test_insight_retention.py`、`test_agent_invoke.py`、`test_session_delete.py` 与 `tests/unit` 全通过（305 passed）；新增 `test_list_runs_filters_by_status_and_agent` 覆盖列表筛选。

## Workflow follow-up

- 实现完成并评审通过后运行归档流程。
- 异步执行（change A）落地后，取消/审批/进度前端视图才可端到端联调。
