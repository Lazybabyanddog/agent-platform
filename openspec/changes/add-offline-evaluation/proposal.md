# Proposal

## Why

评估中心的数据集、评分器与不可变版本已经落地，星财富投研 Demo 也已登记了真实数据集与规则评分器版本；但 `/evaluation/runs`、取消与评审接口目前仍是返回 `EVALUATION_RUN_UNAVAILABLE` / `EVALUATION_REVIEW_UNAVAILABLE` 的桩接口，平台内没有任何自动评分、报告聚合或前端评估页面，主规格中「离线评估、评分、报告、评估控制台」与代码严重脱节。现在需要先交付一条能真实跑通、可对照、可下钻的离线评估闭环（切片 1），让既有评测资产不再只是静态登记。

## What Changes

- 实现离线评估运行的完整生命周期：受理（绑定数据集版本、评分器版本、多组被测配置与预算）、待执行、执行中、成功/失败/取消终态、进度与失败分类查询、取消以及基于来源运行的复跑。
- 被测配置（Candidate）统一落为受理时冻结的完整执行快照：支持直接引用 Agent 版本快照，或基于基准快照覆盖模型（模型 A/B）、Prompt 版本、Skill/工具组合；差异维度由冻结快照结构化比对得出，默认要求单差异维度，显式声明多维对照时放行并标注差异项。
- 打通评估专属执行通道：评估单元由评估协调器按租约与预算分批领取，在同一事务创建携带冻结快照的 `PREVIEW` 归属执行 Run（写入 `evaluation_owner_id` / `evaluation_unit_id`）与 `run.dispatch` Outbox，复用现有 Runner Worker 执行与 Trace 记录；默认监控指标与正式运行口径保持隔离。
- 支持评估用例入参与目标 Agent Prompt 变量的合并与映射（Candidate 公共参数覆盖、唯一标识参数注入以避免并发落盘冲突），并在受理阶段校验未声明变量与缺失必填变量。
- 实现声明式规则评分引擎（`RULE` 类型，禁止 `eval` 执行用户表达式）：支持文本章节/关键词/正则/数值/引用一致性检查、来源正文选择（最终回复或指定工具调用入参/产物）、以及基于关联执行轨迹的工具调用次数与 Skill 编码核对；一次评估运行绑定一个评分器版本。补齐 `GET /evaluation/scorers` 列表接口。
- 实现评估报告与对比：验收集（`VALIDATION`）计算对外结论指标、调参集（`TUNING`）单独展示；通过率仅以有效判定为分母，执行失败、限流失败、评分失败与预算未执行单独计数；支持按标签与被测配置下钻、失败样例溯源（输入、输出、轨迹 run_id、评分依据、版本绑定）、Token/模型调用/耗时口径、同报告与跨报告同口径对比以及复跑来源标注。
- 实现控制台「评估中心」（侧栏仅新增 1 个 `/evaluation` 入口，满足 `console/navigation` 分组容量契约），页内以「数据集 / 评分器 / 评估运行 / 报告」4 个 Tab 提供工作区，按 5 个评估权限点控制操作可用性，并补齐发起、取消、复跑等审计事件。
- 星财富投研 Demo 联动：将 `verify_report.py` 中的本地规则核验口径沉淀为平台规则评分能力可执行的规则表达，新增演示脚本/流程通过平台 API 发起真实离线评估并拉取报告核对，而不是只登记资产版本。
- 分期边界说明：主规格中已存在的 LLM-as-a-Judge、独立轨迹评分（`TRAJECTORY`）、人工评审与争议复核、在线抽样入集，本切片不实现其执行逻辑与 UI 入口，对应主规格 Requirement 保持不变，留待后续切片变更交付；本切片对非 `RULE` 类型评分器或越界请求给出明确的 422/未支持错误而不是伪造结果。

## Capabilities

### New Capabilities

无（复用评估中心既有能力边界，不新建平行能力）。

### Modified Capabilities

- `evaluation/offline-run`: 细化被测配置快照冻结与差异维度判定、评估专属 `PREVIEW` 执行通道与归属隔离、入参合并与变量映射、协调器调度与幂等/取消/预算语义、复跑来源绑定，以及非终态/终态行为。
- `evaluation/scoring`: 新增切片 1 规则评分器的声明式规则契约、评分正文来源选择、轨迹特征检查与评分器列表查询接口要求（不删改既有 Judge、轨迹与人工评审 Requirement）。
- `evaluation/reporting`: 新增报告读模型一致性（有效质量项与失败分类、验收集结论口径、Token/耗时去重与跨报告对比版本校验明细）的具体接口与口径要求。
- `console/evaluation-console`: 新增「评分器管理视图」与「被测配置矩阵构造与复跑交互」要求（补充现有控制台视图未覆盖的评分器工作区和候选构造细节）。

## Impact

- **后端**：
  - `backend/src/agent_platform/contexts/evaluation/`：新增离线运行领域枚举/实体、`infrastructure/tables.py` 新增评估运行相关表、`application/` 新增运行受理与协调器（dispatcher）、规则评分引擎、报告聚合与对比服务；`api/routes.py` 将 `/runs`、`/runs/{id}/cancel` 桩接口替换为真实实现，新增运行详情/复跑、报告、对比接口与 `GET /scorers`；`api/schemas.py` 扩展请求响应模型。
  - `backend/src/agent_platform/contexts/execution/`：`Run` ORM 映射迁移 0027 已建的 `evaluation_owner_id`、`evaluation_unit_id` 列；`RunRepository.create` 支持写入归属字段；`invocation_service.execute_pending_run` 支持在无 `agent_version_id` 时读取 `run.preview_snapshot` 执行（评估归属快照跳过执行期引用状态复检）；提供受控的内部快照 Run 提交通道（仅评估服务内部调用，不新增绕过发布校验的公网 HTTP 入口）。
  - `backend/src/agent_platform/contexts/insight/`：核实默认指标仅统计 `INVOKE` 的隔离生效；若提供显式执行总量维度，确保评估归属不被混入普通成功率分母。
  - `backend/src/agent_platform/workers/`（或 `contexts/evaluation` 对应入口）：新增可独立启动的评估协调器进程入口（与 `outbox`、`metrics_aggregation` 同构），支持优雅停止与租约恢复。
  - `backend/alembic/versions/`：新增评估运行/Candidate/单元结果/评分记录/报告等表的迁移（不改动既有 `execution.run` CheckConstraint，不回填历史正式运行）。
  - `platform`：审计动作沿用既有 `evaluation.run.started`、`evaluation.run.cancelled` 等并补齐复跑审计；OpenAPI 与 `frontend/src/api/schema.d.ts` 重新生成。
- **前端**：`frontend/src/router`、`constants`（导航）、`api/endpoints.ts`、`views/` 新增 `EvaluationView.vue`（含数据集、评分器、评估运行、报告 4 个子组件/面板）及结果详情抽屉；侧栏「评估」组与「评估中心」菜单项、单色图标、面包屑与权限过滤按主规格 `console/navigation` 实现；补充前端导航与页面测试并核对既有导航数量断言（主规格要求「评估」组 1 个入口，分组总数 6 组顺序不变）。
- **星财富 Demo**：`demo/xingcaifu-research/scripts/` 调整 `verify_report.py` 规则登记使其与平台声明式规则语法对齐，新增发起离线评估与报告核验脚本及 README 运行说明更新。
- **规格**：归档前确保本变更 `tasks.md` 全部真实完成并验证通过（主规格中未实现的 Judge、独立轨迹评分、人工评审、在线抽样条目继续保持由后续切片交付的状态，不在本次勾选或删除）。
