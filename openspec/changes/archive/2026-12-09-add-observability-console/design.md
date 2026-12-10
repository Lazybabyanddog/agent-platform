# Design

## Context

动机与范围见 `proposal.md`。影响实现方式的既有事实：

- 指标有两条数据通路：`MetricsRepository.run_summary` 直接查 `execution.run`（实时，包含在途运行，`success_rate` 分母为全部运行）；`insight.run_metric_bucket` 是按小时的预聚合桶，只统计终态运行。两者口径不同（`insight/infrastructure/repositories.py`、`insight/application/metrics_service.py`）。
- 趋势接口的桶宽写死 `TREND_BUCKET_MINUTES = 60`，`GET /metrics/runs/trend` 只接受 `start`/`end`/`agent_id`，无粒度参数。
- 预聚合桶由常驻进程 `workers/metrics_aggregation.py` 增量覆盖（`lookback_minutes` 默认 180）；不部署该进程时趋势必然为空。
- `insight` 上下文只读 `execution.run` 与自身的 `llm_call`/`tool_call`/`node_span` 表，**不读取** `agent` 上下文；Agent 总数只能来自既有的 `GET /agents`。
- 原文有 `run.error.code`（`RunErrorCode`）、`llm_call.error_code`、`tool_call.error_code` 三处错误分类来源。
- 前端无任何图表库（`frontend/package.json` 仅 vue/element-plus/pinia/router），原型图表均为内联 SVG。
- `console/navigation` 现规定"两组、运行组只有发布与回滚与调试台"，但代码里"运行"组已有"运行管理"，规格与实现已经不一致。

## Goals / Non-Goals

**Goals:**

- 一组自洽的指标口径（全量与终态分离），让工作台 KPI、状态分布与趋势图能互相对上。
- 一次请求取得窗口级概览，页面无需在前端拼装多次聚合结果。
- 两个纯只读页面（工作台、监控中心），全部使用真实数据，缺数据时如实提示。
- 导航从两组扩为四组，且规格与实现重新对齐。

**Non-Goals:**

- 不做 Worker 管理页与 `/workers` 接口（留给 `add-worker-management`）。
- 不改 Run 列表的列、搜索与筛选（同上）。
- 不引入图表库、不做图表缩放/十字准星等交互。
- 不新增数据库表或列，不做指标回填迁移。
- 不做实时推送（SSE/WebSocket），页面刷新为手动或整页重取。

## Decisions

### D1 指标口径：全量与终态分离

`total` 表示窗口内全部运行；新增 `completed` 表示终态（成功 + 失败 + 已取消）；`success_rate = succeeded / completed`；`p50`/`p95` 只用已结束运行参与计算。

- 备选：保持 `success_rate = succeeded / total`（现状）。否决，因为它与预聚合桶永远对不上，而状态分布上线后矛盾会被立刻看到。
- 影响面：`GET /metrics/runs` 增加 `completed` 字段并改分母；`GET /metrics/runs/trend` 的 `success_rate` 同步为桶内终态口径；前端目前只有本仓消费。

### D2 概览聚合做在服务端，Agent 总数除外

新增 `GET /metrics/overview`，一次返回：运行统计（复用 D1 口径）、状态分布、模型调用次数与 Token 汇总、异常类型 Top N、窗口起止。工作台的 Agent 总数由前端另调既有的 `GET /agents?page_size=1` 取 `total`。

- 备选：前端并发调 3~4 个接口。否决，多个窗口边界会让状态分布与运行统计出现漂移，且首屏请求数翻倍。
- 备选：把 Agent 计数也塞进 overview。否决，那需要 `insight` 跨上下文读 `agent` 表，破坏现有单向依赖。

### D3 模型调用与 Token 按"运行窗口"归属

汇总时以 `execution.run.started_at` 落在窗口内为准，再 join `llm_call.run_id`，而不是按 `llm_call.started_at` 过滤。

- 理由：与运行统计、状态分布、成功率使用同一批 run，页面上的"2580 次运行 / 6821 次调用"才可解释。
- 代价：跨窗口边界的长运行，其调用全部计入起始窗口。

### D4 趋势的"按天"在前端完成

近 7 天 = 168 个小时桶，前端按浏览器本地时区把桶归并到日、累加计数与 Token，成功率按日重算。后端接口不变。

- 备选：给 trend 加 `bucket_minutes` 参数并让预聚合支持多粒度。否决，`run_metric_bucket` 的唯一键与覆盖写入都以小时为语义，为此扩表超出本变更收益。
- 注意：桶时间戳是 UTC，归并到本地日必须先换算时区，不能直接取 `slice(0,10)`。

### D5 图表用三个手写 SVG 组件

`LineChart`（多序列折线 + 面积渐变）、`DonutChart`（conic-gradient 或 SVG 弧）、`BarList`（横条 + 百分比）。组件只接收数据数组，坐标换算内部完成，含 `title`/空态插槽。

- 备选：引入 `echarts`。否决，两页共 5 张图，不需要缩放/图例交互，且当前前端风格是轻量自绘。

### D6 导航扩为四组，与原型五组的差异显式记录

落地分组：工作台 / 能力目录 / 运行（运行管理、发布与回滚、调试台）/ 可观测性（监控中心）。

- 与原型差异：原型的"AGENT 管理"组在本仓对应"能力目录"（含 Prompt、工具、模型、凭据，是超集）；原型的"系统管理"组在本仓没有对应页面，本次不引入。
- Worker 入口留给 `add-worker-management` 追加，届时再改一次导航规格，保证每个时点规格与实现一致。

### D7 时间窗口由前端给出

前端按浏览器本地日界算出 `start`/`end`（带时区的 RFC3339）传给后端；后端只按 `started_at ∈ [start, end)` 过滤，不做"今天"之类的语义推断。工作台默认今日，监控中心默认最近 24 小时、可切最近 7 天。

### D8 数据缺失如实呈现

趋势查询返回空桶集合时，图表区展示"暂无趋势数据，需要指标聚合任务运行"；分位值缺失的桶不画 0 点。概览指标来自实时聚合，不受预聚合影响。

### D9 权限沿用 `run:read`

两个页面与 overview 接口都用现有 `run:read`。不新增权限点：`AuthorizationService` 对 admin 直接放行，新增权限点对管理员没有区分度（这一点在 Worker 那条线上会变成必须显式判角色的理由）。

### D10 节点时间线取"最近一条有节点数据的终态运行"

监控中心先调 `GET /runs?page_size=10`，取第一条 `status ∈ {SUCCESS, FAILED}` 的运行，再调 `/runs/{id}/trace` 取节点。窗口内没有符合条件的运行时展示空态。

- 备选：overview 直接返回 `latest_finished_run_id`。否决，会让概览接口承担导航职责，且窗口内无数据时仍要一次额外查询。

## Risks / Trade-offs

- [成功率口径变化会让历史截图/文档对不上] → 在 proposal 里标 BREAKING，tasks 里要求同期更新受影响说明；字段为新增，回滚只需前端回滚。
- [预聚合进程没起，两个页面的趋势区都是空的] → D8 明确提示文案；tasks 里包含"确认 workers/metrics_aggregation 运行"的部署检查项。
- [168 桶聚合成天，若前端直接用 UTC 日期会整体错位 8 小时] → 组件层统一用本地时区格式化，任务里加一条断言：跨日边界的桶归并正确。
- [7 天窗口的 `percentile_cont` 扫描量] → 依赖 `ix_run_tenant_started` 类索引；观测慢查询后再决定是否走预聚合桶。
- [状态分布与运行统计分属两次查询，极端并发下会不一致] → 同一事务、同一 `start`/`end` 内执行；不一致只可能是查询瞬间的新增运行，可接受。

## Migration Plan

- 无数据库迁移：不新增表、不加列。
- 发布顺序：后端（新增 overview、调整 `success_rate` 分母）→ 重新生成 `openapi.json` 与 `schema.d.ts` → 前端。
- 回滚：前端回滚到旧视图即可；后端新增字段保持，旧调用方忽略即可（`success_rate` 语义无法回滚，需同步回滚前端展示）。
