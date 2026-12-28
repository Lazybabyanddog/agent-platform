# Tasks

范围对应本变更提案的「切片 1」：离线评估闭环（规则评分 + 矩阵对照 + 复跑 + 报告对比）与评估中心控制台。LLM-as-a-Judge、独立 `TRAJECTORY` 评分、人工评审与在线抽样不在本清单内（主规格对应条目保留给后续切片）。归档前所有勾选必须附真实执行通过的验证证据。

## 1. 数据模型与执行侧冻结快照通道

- [x] 1.1 在 `contexts/evaluation/infrastructure/tables.py` 定义 `evaluation.run`、`evaluation.candidate`、`evaluation.unit`、`evaluation.attempt`、`evaluation.scoring_result` 五表（列、JSONB、状态枚举、索引与唯一约束见 design 决策 1），新增 Alembic 迁移（接 0027 之后）；在 `backend/` 执行迁移往返验证 `upgrade head` / `downgrade -1` / `upgrade head` 成功，且 `execution.run` 的 `run_binding_matches_kind` 约束未被改动。
- [x] 1.2 在 `execution` 的 `Run` ORM 映射迁移 0027 已建的 `evaluation_owner_id`、`evaluation_unit_id` 两列，并让 `RunRepository.create` 支持透传；在 `backend/tests` 增加仓储测试验证普通 Run 两列为 NULL、带归属创建的 Run 可持久化并读回，且既有普通异步运行集成测试全部通过。
- [x] 1.3 修改 `invocation_service.execute_pending_run`：当 `agent_version_id` 为空且 `preview_snapshot` 非空时直接采用 `preview_snapshot` 执行（跳过 `AgentVersionRepository` 查询、不写 `_snapshot_cache`、不做运行期 `_reference_problems` 阻断）；在 `invocation_service` 新增内部方法 `submit_evaluation_snapshot`（不发 HTTP 路由），在同一事务写入 `kind=PREVIEW`、`preview_snapshot`、评估归属两列的 Run 与 `run.dispatch` Outbox；补充执行服务集成测试覆盖：带冻结快照的评估 Run 被 `runner` 领取执行成功、运行期模型停用标志置位不影响该执行完成、默认监控指标查询（只统计 `INVOKE`）不混入该执行 Run。
- [x] 1.4 核对 `RunListView` 与运行列表 API 的 `kind` 筛选行为，使评估产生的大量 `PREVIEW` 执行 Run 不破坏 `console/run-management` 主规格现有场景（如提供默认排除 `PREVIEW` 并支持显式筛选预览的查询参数，需同步核对运行列表权限与 OpenAPI 契约）；验证相关运行列表后端测试通过。

## 2. 规则评分引擎与评分器接口

- [x] 2.1 实现 `contexts/evaluation/application/rule_engine.py` 纯函数求值器：支持通用 `checks` 数组（`contains`、`not_contains`、`regex`、`non_empty`、`section_present`、`numeric_compare`，含 `weight`、`required`）以及星财富兼容命名键（`required_sections`、`risk_categories`、`key_metrics`、`require_ref_id`、`require_source_appendix`、`require_mock_fixture`、`min_tool_calls`、`required_skill_codes`、`disclaimer`），按 design 决策 5 计算 `[min_score, max_score]` 分数与 `passed`（含 `pass_score` 可选语义）并输出逐项 `evidence`；编写规则引擎单元测试覆盖每个算子的命中/未命中、权重折算、`pass_score` 分支、类代码字符串绝不执行（如字符串中含 `__import__` 按普通文本处理）及边界分数范围。
- [x] 2.2 在评分器创建/编辑与生成版本入口接入 `rules` schema 校验：未知算子、未知顶层命名键、非法参数或 `pass_score` 越界均拒绝并返回具体规则序号与字段名；对配置无差异仍保持 `SCORER_UNCHANGED` 拒绝；补充 `backend/tests/integration/test_evaluation_catalog.py`（或新测试模块）测试覆盖未知算子定位报错且不产生新版本、合法通用 checks 与星财富命名规则均可生成不可变版本。
- [x] 2.3 实现评分正文来源解析器（`output_source`：`final_output` 读 `ExecutionEventRepository.completed_output`；`tool_input`/`tool_output` 从 `insight.tool_call` 按 `tool_code` 与 `status` 及 `occurrence` 提取点路径字段）与轨迹特征装配器（成功工具调用次数、`applied_skills` 与快照 Skill 编码集合核对）；内部读取走仓储层但输出证据不含未掩码凭据；单元/集成测试覆盖：从工具入参提取完整报告而非聊天摘要、工具入参缺失返回 `TRACE_MISSING` 而非零分或回落误报（未开启显式回落时）、工具调用次数按真实成功记录核对。
- [x] 2.4 新增 `GET /evaluation/scorers` 列表接口（`evaluation:read` 权限，返回 id/code/name/type、工作稿摘要与最新版本号），并扩展 `POST /evaluation/runs` 前置校验所需的评分器类型检查辅助（非 `RULE` 类型返回明确不支持错误）；补充权限集成测试：具备 `evaluation:read` 返回列表、无 `evaluation:read` 拒绝且不返回数据，绑定 `LLM_JUDGE`/`TRAJECTORY` 评分器版本被明确拒绝。同步更新接口文档/注释。

## 3. 离线运行受理、协调器、取消与复跑

- [x] 3.1 实现候选快照解析与差异维度算法（直接选 `agent_version_id` 或基准 `base_agent_version_id` + 组件覆盖经 `assemble_snapshot` 组装冻结；按 design 决策 2 输出 `agent_version` 或细粒度 `model`/`prompt`/`skills`/`tools` 等 `diff_dimensions`）与入参合并/变量严格校验（未声明变量、缺失必填变量定位到候选与用例；`unique_input_keys` 仅对快照已声明且用户未显式传入的变量注入单元唯一值）；编写单元/集成测试覆盖：模型 A/B 差异仅为 `model`、不同版本快照对照差异为 `agent_version`、多维未声明拒绝（422 带差异清单）与 `allow_multi_diff=true` 放行、未知变量拒绝定位、未传 `report_key` 时各单元注入值互不相同且候选覆盖优先级正确。
- [x] 3.2 实现 `run_service` 与 `POST /evaluation/runs`、`GET /evaluation/runs`、`GET /evaluation/runs/{run_id}`、`GET /evaluation/runs/{run_id}/units`（含单条评分证据、`actual_output` 快照与 `execution_run_id`/`trace_id`）接口，替换原 `/runs` 桩接口；同事务落 `run`/`candidate`/`unit` 并记录 `evaluation.run.started` 成功审计，权限不足或参数/差异维度拒绝写 `evaluation.run.started` 失败审计且不残留评估 Run；重复 `config_hash` 候选拒绝；补充权限与状态集成测试（无 `evaluation:read` 无法读详情与单元结果）。
- [x] 3.3 实现协调器调度逻辑（`dispatcher`/`coordinator_service`，拆分 dispatch、collect、score、finalize 四个可独立调用的步骤 + 数据库租约 `lease_owner`/`lease_expires_at` 与 `FOR UPDATE SKIP LOCKED`）及 `backend/src/agent_platform/workers/evaluation_coordinator.py` 进程入口（`python -m agent_platform.workers.evaluation_coordinator [--once]`，支持 settings 默认轮询间隔）；编写集成测试使用 `--once` 或直调步骤验证：派发与回收完整跑通、重复消息/`attempt.execution_run_id` 唯一约束不产生重复执行或评分、模拟崩溃租约过期后恢复且不重复创建执行 Run、单样例限流/执行失败分类记录且不阻断其余单元、整批达到 `SUCCESS` 终态。
- [x] 3.4 实现取消（替换 `POST /runs/{run_id}/cancel` 桩接口）与预算截断：非终态写入 `cancel_requested_at` 并记 `evaluation.run.cancelled` 审计，协调器对未开始 unit 标记取消/跳过并对在途 `execution.run` 请求取消、最终落 `CANCELLED` 终态；终态再取消返回 `409 EVALUATION_RUN_TERMINAL`；`max_units`/`max_tokens`（实际用量 + 在途保守预留）到限停止领取并将剩余单元置 `SKIPPED_BUDGET`（标明上限类型与未完成数）；补充并发与边界集成测试（取消后迟到完成不改写取消终态、预算截断单元不计未通过）。
- [x] 3.5 实现 `POST /evaluation/runs/{run_id}/rerun`：仅终态可复跑（非终态 409），复制原运行 `dataset_version_id`、`scorer_version_id`、候选冻结快照、`allow_multi_diff`、预算与公共参数创建新待执行 Run 并记录 `source_run_id` 与审计；在详情/列表响应中返回来源标识；补充测试验证期间生成新数据集/评分器版本后复跑仍沿用原绑定，报告注明复跑来源。
- [x] 3.6 将 `evaluation-coordinator` 角色加入 `scripts/_common.ps1` 的 `Get-WorkerModule` 与 `scripts/start-worker.ps1` 支持的角色集合，并在运行手册/README 相应章节补充协调器启动命令；在 PowerShell 解析/脚本帮助或静态检查中验证角色映射可解析。

## 4. 报告聚合与对比

- [x] 4.1 实现报告聚合服务与 `GET /evaluation/runs/{run_id}/report`：结论指标仅由 `VALIDATION` 用例的 `verdict_status=VALID` 记录计算（通过率为通过/(通过+未通过)，均分只对有效分数求均值），`TUNING` 单独区块展示；单独给出通过、未通过、限流失败、执行失败、评分/轨迹数据缺失、取消与预算未执行计数；按标签（分组分母可重叠，注明有效项数）与候选分组；非终态默认返回 `ready=false` 与当前进度（或显式 `snapshot=1` 实时快照）；补充集成测试逐数字核对口径（含分母排除限流/执行失败/轨迹缺失、分组与总数说明一致）。
- [x] 4.2 在报告中实现成本与耗时口径（按候选关联的全部有效执行 Run 聚合 `llm_call` 调用次数、`input_tokens`、`output_tokens` 与耗时分布，单列限流拒绝次数，不混入 Judge 用量——本切片无 Judge）以及完整依赖版本与追溯字段（`dataset_version_id`、`scorer_version_id`、各候选 `config_hash`/模型/Prompt/Skill 引用、`source_run_id`、复用来源与 `revision`）；补充测试验证重复读取报告数值完全一致且等于执行记录去重汇总、缺少轨迹正文时保留 `execution_run_id` 与评分依据并给出说明。
- [x] 4.3 实现 `POST /evaluation/reports/compare`（`evaluation:read`）：支持同运行内候选对比与跨运行对比，校验相同 `dataset_version_id` 与 `scorer_version_id`；不一致返回 `{compatible: false, mismatches: [...]}` 且响应中不含任何通过率差异或优劣结论字段，一致返回并列指标、成本耗时及仅在单组未通过的用例清单；补充集成测试覆盖同口径对比、跨数据集版本拒绝、跨评分器版本拒绝三种路径，并确认 `evaluation:read` 守门生效。

## 5. 前端控制台、导航与类型同步

- [x] 5.1 启动本地后端后运行 `cd frontend && npm run gen:api`（或设置 `OPENAPI_URL`）重新生成 `frontend/src/api/schema.d.ts`，并在 `frontend/src/api/endpoints.ts` 按项目现有封装风格新增评分器列表、运行 CRUD/取消/复跑/单元查询、报告与对比接口方法；若仓库跟踪 `backend/openapi.json` 同步导出更新；运行 `npm run typecheck` 验证无类型错误。
- [x] 5.2 在 `frontend/src/App.vue` 的「可观测性」与「系统管理」之间新增「评估」组（仅 1 个入口「评估中心」，路径 `/evaluation`，权限 `evaluation:read`，单色图标 `DataAnalysis` 且不与其它菜单重复），核对侧栏高亮与顶栏面包屑图标规则符合 `console/navigation` 主规格；在 `frontend/src/router/index.ts` 注册 `/evaluation` 路由与权限 meta（无权限跳转 `ForbiddenView`）；运行后端导航/路由相关测试与 `npm run typecheck`，若有硬编码分组数（5 组改为 6 组，各组数量 2、6、4、1、1、3）的旧测试断言按主规格同步修正。
- [x] 5.3 实现 `EvaluationView.vue` 容器（页内 `el-tabs` 同步路由 query `tab`）与 `DatasetPanel.vue`：数据集列表、当前用例查看/编辑（输入 JSON、期望行为、标签、场景、`TUNING`/`VALIDATION` 划分）、已生成版本列表与版本详情、生成版本按钮；版本生成失败（含 `VALIDATION`/`TUNING` 冲突定位、无差异）保留全部未保存编辑并展示具体原因；在线抽样入口本切片不展示；验证 `npm run typecheck` 通过并对照 `console/evaluation-console` 数据集场景人工/浏览器核对。
- [x] 5.4 实现 `ScorerPanel.vue`：评分器列表、详情与版本列表查看，新建/编辑抽屉（`RULE` 类型、通用 `checks` 或星财富兼容规则编辑、分数区间、`pass_score`、评分正文来源 `output_source` 配置与示例模板填充）、生成版本；`SCORER_UNCHANGED` 与规则字段错误定位展示且编辑保留；按 `evaluation:scorer:manage` 控制新建/编辑/生成版本可用性，只读用户仅可查看；验证 `npm run typecheck` 通过。
- [x] 5.5 实现 `RunPanel.vue`：发起表单（选数据集版本、`RULE` 评分器版本、2+ 候选构造[Agent 版本快照或基准+模型/Prompt/Skill 覆盖]、公共参数覆盖、`allow_multi_diff`、预算上限），后端返回差异维度或变量冲突错误时展示具体清单且保留表单草稿；运行列表与详情轮询（3 秒间隔，组件卸载清理 timer，轮询数据与表单草稿隔离），进度与失败分类汇总展示；非终态显示取消（二次确认），终态隐藏取消并显示「复跑」「查看报告」；单元结果可展开评分依据、输入/被评正文对比，并在用户具备 `run:read` 时提供跳转执行详情链接；验证 `npm run typecheck` 与 `npm run build` 通过。
- [x] 5.6 实现 `ReportPanel.vue`：报告运行选择与跨运行多选对比；终态报告展示验收集结论卡与调参集独立统计、失败分类计数、按标签/候选分组表、成本耗时表、失败与未通过样例下钻（关联评分依据与期望行为）；复跑报告标注来源运行；跨报告对比 `compatible=false` 时仅渲染版本不一致原因清单，绝不渲染差异数字；无 `evaluation:read` 时整页不请求数据并展示无权提示；验证 `npm run build` 通过并用真实后端 + Playwright/浏览器按权限矩阵（全权限、`evaluation:read` 只读、无读权限）做页面冒烟核对，保存核对结果说明。

## 6. 星财富 Demo 联动与端到端验收

- [x] 6.1 更新 `demo/xingcaifu-research/scripts/verify_report.py` 中评分器 `prompt_template` 的过时文案（去掉“当前由本地脚本执行”说明，确认 `rules` 结构与平台规则引擎契约完全对齐）及本地规则验收与平台规则引擎结果一致性核对（对同一真实运行产物，本地 `verify_local` 结论与平台 `rule_engine` 通过结论一致）；通过脚本本地核对或离线比对验证一致性。
- [x] 6.2 新增 `demo/xingcaifu-research/scripts/run_evaluation.py`：复用 `register_evaluation` 获取数据集版本与 `RULE` 评分器最新版本，按命令行参数（`--model-ids`、`--agent-version-id`、`--base-url` 等）构造 2 组以上候选发起 `POST /evaluation/runs`，轮询至终态（支持 `--timeout-s` 参数，默认上限 600 秒，超时主动退出并打印运行 ID 与排查提示，绝不无限静默等待），最后拉取报告核对版本绑定并打印验收集/调参集指标与各候选对比摘要；在 `--help` 与参数校验层面验证脚本可运行，并在 README 补充启动 `evaluation-coordinator` 与运行该脚本的步骤。
- [x] 6.3 在真实本地环境（PostgreSQL/Redis/RabbitMQ、API、outbox、runner、`evaluation-coordinator`、星财富 mock LLM 与 MCP servers 就绪）执行端到端验收：跑通一次模型或配置对照的星财富离线评估直至终态出报告，核对前端「评估中心」4 个 Tab 可查看对应数据集版本、评分器版本、运行进度与报告对比，并核对监控中心普通调用成功率未因评估执行改变。任何单次长耗时等待接近 10 分钟仍未完成时立即停止执行并通知用户说明卡点，不继续静默等待；记录验收命令与关键输出到变更实施记录（或 PR 描述草稿）。
- [x] 6.4 运行整体质量门禁回归：在 `backend/` 执行相关及全量测试（至少 `tests/integration` 中 evaluation、execution、insight、navigation/permission 相关模块与 `pytest` 全量可行集）、`ruff check src tests`、`mypy src`；在 `frontend/` 执行 `npm run typecheck` 与 `npm run build`；全部通过后核对 `tasks.md` 勾选与实际证据一致。

## Workflow follow-up

- 评审通过且确认本清单全部真实完成后，运行 `/opsx:archive`（或 `openspec archive`）归档变更并将 delta specs 同步到主规格；归档时确认主规格中 LLM-as-a-Judge、独立轨迹评分、人工评审与在线抽样 Requirement 未被删除或误标为已实现，后续切片变更继续承接。
