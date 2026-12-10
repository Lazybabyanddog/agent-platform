# Tasks

## 1. 指标口径与聚合查询（后端）

- [x] 1.1 `MetricsRepository.run_summary` 增加终态统计：返回 `completed`（成功+失败+已取消），并把 `success_rate`、`p50`、`p95` 改为只用已结束运行计算。验证（仓库查询依赖数据库，以下 1.x 均以集成测试落地）：构造含在途与已取消运行的数据集，断言 `total` 含在途、`completed` 不含、`success_rate == succeeded/completed`。
- [x] 1.2 新增窗口内状态分布查询（按 `Run.status` 分组计数，范围为 `started_at ∈ [start, end)`，可选 `agent_id`）。验证：单测断言各状态计数之和等于同窗口 `total`，且状态枚举全覆盖（无记录的状态补 0）。
- [x] 1.3 新增模型调用与 Token 汇总查询：以窗口内运行（`execution.run.started_at`）为准 join `insight.llm_call`，返回调用次数与输入/输出 Token 总量。验证：单测断言长运行的调用按其 run 的起始窗口归属，窗口外运行不计数。
- [x] 1.4 新增异常类型分布查询：合并 `run.error ->> 'code'` 与 `tool_call.error_code`，按次数降序、同次数按分类名升序取 Top N。验证：单测断言排序稳定、无失败记录时返回空列表、`WAITING` 的运行不进入异常统计。

## 2. 概览接口与契约同步

- [x] 2.1 新增 `MetricsService.overview(...)` 与 `GET /metrics/overview`：参数 `start`/`end`/`agent_id`，权限 `RUN_READ`，`start >= end` 抛字段校验错误；响应一次性包含运行统计、状态分布、模型调用与 Token 汇总、异常分布、窗口起止。验证：集成测试断言 200 与字段齐全、`start >= end` 返回 422、同一响应的窗口对全部指标一致。
- [x] 2.2 既有接口对齐口径：`GET /metrics/runs` 响应增加 `completed`，`GET /metrics/runs/trend` 的桶内 `success_rate` 改为终态分母。验证：集成测试断言在途运行不降低成功率、已取消运行不计入 `failed`。
- [x] 2.3 重新生成契约：更新 `backend/openapi.json` 与 `frontend/src/api/schema.d.ts`。验证：`npm run gen:api` 后 `npx vue-tsc --noEmit` 未引入新的类型错误（`SecretListView.vue` 的既有错误除外）。

## 3. SVG 图表组件

- [x] 3.1 新增 `LineChart` 组件：多序列折线 + 渐变面积、坐标轴刻度、空态插槽，纯 SVG 无新依赖。验证：在两页真实数据下渲染正常，序列为空时展示插槽内容而非空坐标系。
- [x] 3.2 新增 `DonutChart` 与 `BarList` 组件：前者按分片比例绘制并提供图例数值，后者输出横条与百分比。验证：构造 0 值数据时组件显示空态、不抛异常。
- [x] 3.3 新增趋势分桶工具：把小时桶按**浏览器本地时区**归并为天并累加计数与 Token、按日重算成功率。验证：把工具编译后用 node 在 `TZ=Asia/Shanghai` 下跑构造数据，12-08T15:00Z 归入 12/8、16:00Z 归入 12/9，日聚合总量与手算一致。

## 4. 工作台页面

- [x] 4.1 新增 `DashboardView.vue`：调用 `/metrics/overview`（今日窗口）与 `GET /agents?page_size=1` 取 Agent 总数，渲染运行量、成功率三张 KPI 卡。验证：页面数值与两个接口返回一致，无数据时显示 0 而非示例数字。
- [x] 4.2 接入近 7 天趋势、运行状态分布与最近 5 条运行列表；最近运行可跳转 `/runs/:id`。验证：状态分布各状态之和等于 KPI 中的运行量；点击最近运行进入详情页并可看到执行链路。
- [x] 4.3 数据缺失处理：趋势桶为空时展示"暂无趋势数据，需要指标聚合任务运行"。验证：停掉 `workers/metrics_aggregation.py` 并清理窗口内桶数据后刷新页面，趋势区显示提示而概览指标仍正常。

## 5. 监控中心页面

- [x] 5.1 新增 `MonitoringView.vue`：渲染平均耗时、P50/P95、失败数与失败率、模型调用次数、Token 总量，并提供最近 24 小时 / 最近 7 天窗口切换。验证：切换窗口后所有指标与图表同时刷新，与对应 `start`/`end` 的接口返回一致。
- [x] 5.2 接入耗时分布趋势（P50/P95 双线，分位值缺失的桶不画 0 点）与异常类型分布（Top N 横条，无异常时为空态）。验证：构造无失败数据的窗口显示空态；有失败数据时分类排序与接口一致。
- [x] 5.3 接入单次运行节点时间线：取 `GET /runs?page_size=10` 中最近一条终态运行，再取 `/runs/{id}/trace` 的节点按序渲染节点名、耗时、状态、开始时间；失败节点差异化标记并可跳转详情。验证：时间线节点顺序与 trace 返回的 `seq` 一致；窗口内无终态运行时显示空态。

## 6. 导航与路由

- [x] 6.1 `App.vue` 的 `navGroups` 改为四组（工作台 / 能力目录 / 运行 / 可观测性），新增"工作台""监控中心"入口并各自配图标；`activeMenu` 覆盖 `/dashboard`、`/monitoring` 与子路由高亮。验证：全权限账号看到 1/5/3/1 个入口且顺序正确；`member` 角色账号（含 `run:read` 但无 `secret:manage`）看到 1/4/3/1，凭据管理被隐藏且顺序不变。空组隐藏沿用既有过滤逻辑（`visibleNavGroups` 过滤后丢弃空组），本变更未改动该规则。
- [x] 6.2 `router/index.ts` 注册 `/dashboard`、`/monitoring`，并把根路径重定向到工作台。验证：登录后默认落到工作台；直接访问 `/monitoring` 可打开且侧栏高亮正确。

## 7. 集成验收与文档

- [x] 7.1 后端回归：`pytest tests/unit tests/integration` 全绿，`ruff check` 对新增与改动文件无告警。验证：`pytest tests/unit tests/integration` 仅剩既有失败 `test_agent_console_schema::test_execution_session_unique_scope_and_indexes`（断言旧约束名 `uq_execution_session_scope`，属另一未归档变更的工作副本），新增与改动文件 `ruff check` 全部通过。
- [x] 7.2 前后端联调：起 uvicorn + 两个 worker，跑若干条真实运行后核对工作台与监控中心两页数字与接口一致（含成功率口径与状态分布自洽）。验证：逐项比对页面与 `curl` 返回。
- [x] 7.3 文档：在 `backend/README.md` 补充指标口径（全量/终态、成功率分母）与"趋势依赖 `workers/metrics_aggregation.py` 常驻"的部署说明。验证：按文档命令可复现趋势数据。

## Workflow follow-up

- 评审通过后归档本变更，并确认 `console/navigation`、`console/dashboard`、`console/monitoring`、`insight/execution-trace` 四个主规格已同步。
- 后续 `add-worker-management` 追加"Worker 管理"入口与 Run 列表增强；届时再改一次导航规格，保持规格与实现对齐。
