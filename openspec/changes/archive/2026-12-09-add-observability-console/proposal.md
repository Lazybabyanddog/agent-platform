# Proposal

## Why

控制台目前只能逐条查看运行：要知道"今天跑了多少、成功率多少、慢在哪、错在哪"，只能人肉翻列表。运行指标与趋势的接口已经存在（`GET /metrics/runs`、`GET /metrics/runs/trend`），但有两个问题：一是口径自相矛盾（实时聚合把在途运行算进分母，预聚合桶只算终态，同一天的数字对不上），二是缺少页面，数据无人消费。这个变更把"平台今天怎么样"做成可一眼读懂的首页与监控页，并把指标口径一次性定死。

## What Changes

- 新增**工作台**首页：平台 KPI、近 7 天调用趋势、当日运行状态分布、最近运行任务列表。
- 新增**监控中心**页：耗时与失败概览、耗时分布趋势、异常类型分布、最近一次运行的节点级追踪时间线。
- 新增**概览聚合接口**：一次返回窗口内的运行统计（全量/终态、成功率、分位耗时）、按状态分布、模型调用次数与 Token 总量、异常类型 Top N。
- **BREAKING**（口径）：运行指标的 `total` 明确为"窗口内全部运行"，新增 `completed` 表示终态运行量，`success_rate` 的分母由 `total` 改为 `completed`；两个既有指标接口同步采用该口径，同一窗口内 KPI 与趋势图不再互相矛盾。
- **导航重构**：侧栏由两组扩为四组（工作台 / 能力目录 / 运行 / 可观测性），新增"工作台""监控中心"两个入口，其余入口位置与权限门槛不变；顺带修正 `console/navigation` 与代码现状的偏差（现在的"运行"组实际已有"运行管理"入口，规格里没有）。
- 图表以手写 SVG 组件实现，不引入新的前端依赖。

不在本次范围：Worker 管理页与 `/workers` 接口（下一个变更 `add-worker-management`）、Run 列表的 Worker/Token 列与搜索、人工审批工具、租户与用户管理页。

## Capabilities

### New Capabilities

- `console/dashboard`: 工作台首页的行为契约——展示哪些平台级 KPI、趋势与最近运行，时间窗口如何表达，数据缺失或不可用时如何呈现。
- `console/monitoring`: 监控中心页的行为契约——运行观测的 KPI、耗时分布、异常类型分布与单次运行节点时间线的展示规则。

### Modified Capabilities

- `console/navigation`: 菜单由两组扩为四组，新增"工作台""监控中心"入口；同时修正"运行"组入口集合与代码不一致的现状。
- `insight/execution-trace`: 运行指标口径明确为"全量 vs 终态"，成功率改以终态为分母；新增窗口内状态分布、模型调用次数与 Token 总量、异常类型分布三项聚合要求。

## Impact

- 后端（`insight` 上下文）：新增 `GET /metrics/overview`；`GET /metrics/runs` 响应增加 `completed` 等字段并调整 `success_rate` 分母；`MetricsRepository` 增加状态分布与 LLM/异常聚合查询。
- 前端：新增 `views/DashboardView.vue`、`views/MonitoringView.vue`、若干 SVG 图表组件与格式化工具；`App.vue` 导航分组、`router/index.ts` 路由。
- 契约：`backend/openapi.json` 与 `frontend/src/api/schema.d.ts` 需重新生成。
- 依赖与部署：趋势图依赖常驻的指标预聚合进程（`workers/metrics_aggregation.py`），页面需在数据缺失时给出明确提示，而不是展示空图。
- 权限：两个新页面与概览接口沿用 `run:read`；不引入新的权限点。
