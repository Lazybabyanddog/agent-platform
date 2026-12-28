# Design

## Context

动机与范围见 [proposal.md](proposal.md)，可观察行为契约见 `specs/`。以下代码现状约束了技术方案（均已核实）：

- `contexts/evaluation` 已有 `Dataset`、`Case`、`DatasetVersion`、`CaseVersion`、`Scorer`、`ScorerVersion` 六张表（schema `evaluation`，迁移 0026），以及数据集/评分器版本生成与审计。`POST /runs`、`/runs/{id}/cancel`、`/runs/{id}/reviews` 为仅做权限与拒绝审计后抛 `UnavailableError` 的桩接口；缺 `GET /scorers` 列表接口。
- 迁移 `0027_run_evaluation_owner.py` 已在 `execution.run` 物理加列 `evaluation_owner_id` 与 `evaluation_unit_id`（可空），但 `Run` ORM 未映射、仓储未写入、代码未使用。
- `execution.run` 存在 CheckConstraint `run_binding_matches_kind`：`INVOKE` 要求 `agent_release_id` 与 `agent_version_id` 非空且 `preview_snapshot` 为空；`PREVIEW` 要求 `agent_release_id` 与 `agent_version_id` 为空且 `preview_snapshot` 非空。
- `invocation_service.execute_pending_run` 目前在 `run.agent_version_id is None` 时直接返回，只从 `AgentVersion` 读取快照；`runner.py` 的 `RunRepository.claim` 只按 `PENDING/QUEUED` 状态与未取消条件抢占，不限定 `kind`，自带心跳、租约、fencing（`worker_id` + `attempt_no`）与取消检查。
- `insight` 默认运行指标在 `insight/infrastructure/repositories.py` 已默认过滤 `Run.kind == RunKind.INVOKE`，预览运行默认被排除。
- 异步运行最终回复文本不在 `Run` 表列上，而写在 `execution.execution_event`（`type='run.completed'`，`payload['output']` 与 `payload['usage']`），已有 `ExecutionEventRepository.completed_output` 读取方法。模型调用与 Token 明细在 `insight.llm_call`（`run_id`、`input_tokens`、`output_tokens` 等），工具调用在 `insight.tool_call`（`run_id`、`tool_code`、`status`、`request_body`、`response_body`，写入时已做敏感字段掩码）。`trace_service` 按 `actor_can_read_content` 控制正文输出，内部评分服务走仓储层直接读取而非走用户权限投影接口。
- Prompt 变量渲染 `_resolve_values` 对任何未声明变量直接抛 `ValidationFailedError`；`agent_service.assemble_snapshot(...)` 已能从 `model_id`、`prompt_version_id`、`tool_version_ids`、`skills`、`params`、`policy`、`runtime_context` 组装规范化快照与 `config_hash`（不落 `AgentVersion` 表）。
- `default_model_factory` 执行期只按 `model_id` 查模型行与供应商凭据，不检查模型启用状态，模型停用不影响已冻结快照的后续执行。
- 前端侧栏分组集中定义在 `frontend/src/App.vue`（当前 5 组：工作台、能力目录、运行、可观测性、系统管理），主规格 `console/navigation` 已规定第 5 组为「评估」（1 个入口「评估中心」，路由 `/evaluation`，权限 `evaluation:read`），位置在「可观测性」与「系统管理」之间。

## Goals / Non-Goals

**Goals:**

- 一条可复跑、可归因、口径一致的离线评估主干：冻结候选快照 → 复用现有 Runner 批量执行 → 声明式规则评分 → 版本一致的报告与对比。
- 同时支持模型 A/B 与 Prompt/Skill/Agent 版本快照对照，差异维度由冻结快照比对得出。
- 最小侵入 `execution` 与 `insight`，不改 `Run` CheckConstraint，不污染正式运行监控，不另建 Agent/模型执行栈。
- 交付精简但完整的 `/evaluation` 控制台（数据集、评分器、评估运行、报告 4 个页内 Tab），消除导航与评估控制台的主规格漂移。

**Non-Goals:**

- LLM-as-a-Judge 模型调用与结构化解析、独立 `TRAJECTORY` 评分器类型、人工评审与争议复核、在线抽样任务与对应 UI 入口（后续切片实现，不删除其主规格条目）。
- 不创建 RabbitMQ 专用评估拓扑或第二套 Agent 执行 Worker；不引入知识库/RAG 评估、统计显著性检验、计价金额换算。
- 不修改 `evaluation/dataset` 主规格需求；若数据集版本管理 UI 已满足主规格，不重复扩建。

## Decisions

### 1. 数据模型：Run / Candidate / Unit / Attempt / ScoringResult 五表分离调度状态与质量结论

在 `evaluation` schema 新增迁移（接在 0027 之后，如 `0028_evaluation_offline_runs.py`），全部外键/唯一约束在数据库层落地：

| 表 | 关键列与约束 | 职责 |
| --- | --- | --- |
| `evaluation.run` | `id`, `dataset_version_id` FK, `scorer_version_id` FK, `status`(`PENDING`/`RUNNING`/`SUCCESS`/`FAILED`/`CANCELLED`), `allow_multi_diff` bool, `diff_dimensions` JSONB, `input_overrides` JSONB, `unique_input_keys` JSONB, `env` str, `max_units` int nullable, `max_tokens` bigint nullable, `source_run_id` uuid 自引用 nullable, `cancel_requested_at`, `started_at`, `finished_at`, `summary` JSONB nullable, `revision` int default 0, `error` JSONB, `created_by`, 时间戳 | 一次离线评估批次。固定绑定 1 个 `dataset_version_id` 与 1 个 `scorer_version_id`（简化口径；多评分器留后续扩展列或关联表） |
| `evaluation.candidate` | `id`, `run_id` FK, `key` str, `label` str, `base_agent_version_id` uuid nullable, `snapshot` JSONB, `config_hash` str(64), `overrides` JSONB, `created_at`；`Unique(run_id, key)`、`Unique(run_id, config_hash)` | 受理时冻结的完整快照与来源引用。`config_hash` 唯一防止同一运行内出现完全相同的重复对照组 |
| `evaluation.unit` | `id`, `run_id` FK, `candidate_id` FK, `case_version_id` FK, `case_key` str, `partitions` JSONB, `status`(`PENDING`/`EXECUTING`/`SCORING`/`COMPLETED`/`FAILED`/`CANCELLED`/`SKIPPED_BUDGET`), `execution_outcome` str nullable, `failure_category` str nullable, `input_values` JSONB, `lease_owner` str nullable, `lease_expires_at` timestamptz nullable, `available_at` timestamptz, `started_at`, `finished_at`, 时间戳；`Unique(run_id, candidate_id, case_version_id)` | 矩阵单元（用例版本 × 候选）。`status` 表达调度生命周期，`execution_outcome`（`SUCCESS`/`RATE_LIMITED`/`EXEC_FAILED`/`CANCELLED`）表达执行结果分类，二者与质量判定解耦 |
| `evaluation.attempt` | `id`, `unit_id` FK, `attempt_no` int, `execution_run_id` uuid 唯一约束, `status` str, `token_usage` JSONB nullable, `created_at`, `finished_at`；`Unique(unit_id, attempt_no)` | 每次执行派发对应一个真实 `execution.run.id`，唯一约束杜绝重复投递产生两条执行或评分 |
| `evaluation.scoring_result` | `id`, `unit_id` FK, `attempt_id` FK, `scorer_version_id` uuid, `verdict_status`(`VALID`/`SCORING_ERROR`/`TRACE_MISSING`), `score` numeric nullable, `passed` bool nullable, `actual_output` TEXT nullable（被评正文快照）, `output_source` JSONB, `evidence` JSONB（逐项规则命中证据）, `error` JSONB nullable, `created_at`；`Unique(attempt_id)` | 一次尝试的自动评分事实。保存被评正文快照，报告下钻时即使外部正文回收仍可展示评分依据 |

为什么把 `status`（调度）与 `execution_outcome`/`verdict_status`（质量）分开：主规格要求通过率分母只含「通过 + 未通过」有效判定，而限流失败、执行失败、判定/评分失败、预算未执行必须各自单列。单一枚举混装这两类状态极易把执行失败算进未通过；拆开后报告 SQL 聚合条件直白且无歧义。

**报告不落第二份明细表**：终态报告通过查询当前有效 `unit` + 最新有效 `attempt` 的 `scoring_result` 实时聚合生成（结果规模在百级以内，聚合开销可控），`run.summary` 仅缓存终态汇总快照与 `revision` 供快速列表展示；任何新评分写入与 `run.revision` 自增在同一事务提交，重复读取不重复累计。

### 2. 候选快照解析与差异维度判定

候选请求支持两种互斥输入形式（schema 层校验二选一）：

1. `agent_version_id`：直接读取不可变 `AgentVersion.snapshot` 深拷贝作为冻结快照。
2. 基准覆盖：提供 `base_agent_version_id` 与可选覆盖 `{model_id, prompt_version_id, skill_ids, tool_version_ids, params, policy, runtime_context}`，从基准快照提取各组件当前引用（未覆盖部分沿用基准快照内的版本 ID），调用 `agent_service.assemble_snapshot(...)` 重新组装并校验可用性。这样覆盖模型时工具/Skill 授权与参数归一化走同一管线，输出快照结构与正式版本完全一致。

**差异维度算法**（受理时对全部候选冻结快照两两相对第一个基准候选做结构化比对，再取并集）：

- 若候选显式以不同 `base_agent_version_id` 直接引用发起、且未在子组件上单独覆盖，主差异维度记为 `agent_version`（对应主规格“两个不同 Agent 版本快照 → 版本快照”场景），同时在 `diff_detail` 中列出实际变化的子块（`model`、`prompt`、`skills`、`tools`、`policy`）。
- 若各组共享同一基准 `agent_version_id`（包括只覆盖模型的情形），按快照可比块分别比对并映射为细粒度维度名：`model`（比对 `model.model_id` 与 `model.params`）、`prompt`（比对 `prompt.version_id` 与消息/变量摘要）、`skills`（排序后编码+版本标识集合）、`tools`（排序后 `tool_version_id` 集合）、`policy`、`runtime_context`。
- `len(diff_dimensions) == 0` 或 `config_hash` 重复 → 422 拒绝（无有效对照差异或重复候选）。
- `len(diff_dimensions) > 1` 且请求 `allow_multi_diff=false` → 422 拒绝并在 `details.diff_dimensions` 返回差异维度清单；`allow_multi_diff=true` → 受理并把维度列表写入 `run.diff_dimensions`。

替代方案（只信任用户声明的 `diff_dimension` 字符串）被否决：用户声明与真实快照内容不一致会让对比报告产生错误归因。

### 3. 执行通道：内部服务方法 + `PREVIEW` 冻结快照 Run，不改表约束

在 `invocation_service` 增加仅供内部服务调用的方法（如 `submit_evaluation_snapshot`），不注册任何 HTTP 路由：

- 在单个数据库事务内创建 `execution.run`：`kind=RunKind.PREVIEW`、`agent_release_id=None`、`agent_version_id=None`、`preview_snapshot=candidate.snapshot`、`config_hash=candidate.config_hash`、`env=run.env`、`status=PENDING`、`input=unit.input_values`、`caller_type=USER`、`caller_id=run.created_by`、`applied_skills` 按快照 skills 计算、`evaluation_owner_id=eval_run.id`、`evaluation_unit_id=unit.id`，并写 Outbox `run.dispatch`（payload 与现有 `submit_async` 一致：`run_id`、`trace_id`）。
- `execution` 侧最小配套改动：
  - `Run` ORM 补 `evaluation_owner_id`、`evaluation_unit_id` 两个 `Mapped[uuid.UUID | None]` 列（与迁移 0027 物理列对齐）；`RunRepository.create` 增加对应可选参数透传。
  - `execute_pending_run` 调整快照获取分支：若 `run.preview_snapshot is not None` 且 `run.agent_version_id is None`，直接使用 `dict(run.preview_snapshot)` 并跳过 `AgentVersionRepository` 查询与 `_reference_problems` 运行期复检（受理时已完成引用校验；运行期模型停用不应阻断）；不写入 `_snapshot_cache`（该缓存键为 `agent_version_id`）。`execution_session_id` 为 None 时现有 `thread_id = str(run_id)` 与 `_release_session` 已天然兼容。
- 为什么选 `PREVIEW` 而非扩展 `INVOKE`：不改 `run_binding_matches_kind` CheckConstraint，不为每个候选伪造 `AgentVersion` 行，`insight` 默认指标（只算 `INVOKE`）天然排除评估流量。`evaluation_owner_id` 同时作为显式归属标识供审计与排查使用。
- 对「运行管理」列表的影响：评估执行 Run 的 `kind` 为 `PREVIEW`，现有运行管理接口支持按 `kind` 过滤；`RunListView` 增加一个「包含预览运行」或默认排除 `PREVIEW` 的查询参数传递（保持原默认列表以正式/异步任务为主的行为，并提供筛选），具体以不破坏 `console/run-management` 现有场景断言为准。
- 评估详情对无 `run:read` 权限的用户：`GET /evaluation/runs/{run_id}/units/{unit_id}` 在评估域内部聚合返回 `execution_run_id`、`trace_id`、输入、被评正文、期望行为与评分证据摘要，不强制跳转 `RunDetail`；具备 `run:read` 的用户前端才显示「查看完整执行轨迹」链接（防止越权读取未脱敏内容）。

### 4. 协调器：DB 租约轮询驱动四步状态机，复用 Outbox 与 Runner

新增 `backend/src/agent_platform/workers/evaluation_coordinator.py`，启动方式 `python -m agent_platform.workers.evaluation_coordinator [--once]`（与 `metrics_aggregation.py` 同构，支持 `--once` 便于集成测试同步推进直到无状态变化），并登记到 `scripts/_common.ps1` 的 `Get-WorkerModule`（角色名 `evaluation-coordinator`）及 `start-worker.ps1` 可选角色。不引入新 Python 依赖（轮询间隔读取 settings 并给默认值，如 2 秒）。

协调器每轮依次执行四步，所有领取均使用 `SELECT ... FOR UPDATE SKIP LOCKED` 或带条件更新，写 `lease_owner` 与 `lease_expires_at`：

1. **派发（dispatch）**：找出 `PENDING`/`RUNNING` 且未取消的评估 Run（推进 `PENDING → RUNNING` 并写 `started_at`）。按批次领取 `PENDING` 且 `available_at <= now` 的 unit：
   - 预算检查：先查已派发 attempt 关联 `llm_call` 的实际累计 Token；若 `max_units` 已达派发数或 `max_tokens` 已被累计（含在途预留）达到，停止领取并把剩余 `PENDING` unit 批量更新为 `SKIPPED_BUDGET`（记录上限类型 `MAX_UNITS` 或 `MAX_TOKENS`）。在途 unit 按已完成平均 Token 做保守预留（冷启动时按固定保守默认值）。
   - 入参合成：`values = merge(case_version.input, run.input_overrides, candidate.overrides.get("input", {}))`；随后检查目标快照 `prompt.variables` 中的 `unique_input_keys`（默认 `["report_key"]`，仅对快照中实际声明该变量的情况生效）：若该变量不在用户显式输入中，注入 `eval-{unit.id.hex[-12:]}`（注意平台 `new_id()` 为 UUIDv7，前 12 位 hex 是毫秒时间戳，必须取尾部随机位才能避免同毫秒批量创建撞车）。
   - 同事务调用内部提交方法创建 `execution.run` + Outbox，创建 `evaluation.attempt`（`execution_run_id` 唯一约束冲突则回滚并标记已领取），unit 状态改为 `EXECUTING`。
2. **回收与取消联动（collect）**：查询 `EXECUTING` 单元的 `execution.run`：
   - 若所属评估 Run 已请求取消：对仍在 `PENDING/RUNNING/QUEUED` 的执行 Run 写 `cancel_requested_at`（复用现有 `invocation_service.cancel_run` 内部逻辑），执行 Run 到达 `CANCELLED` 后把 unit 置 `CANCELLED`（`execution_outcome=CANCELLED`）。
   - 执行 `SUCCESS`：读 `completed_output` 写 unit `execution_outcome=SUCCESS`、状态改 `SCORING`。
   - 执行 `FAILED`：检查 `run.error.code`（限流类错误码归为 `RATE_LIMITED`，其余归 `EXEC_FAILED`），unit 置 `FAILED`（`failure_category=RATE_LIMIT` 或 `EXECUTION_ERROR`），不写分数。
   - 执行 `CANCELLED`（非本评估主动取消）：unit 置 `CANCELLED`。
3. **评分（score）**：领取 `SCORING` 状态的 unit（租约保护），按其 `scorer_version_id` 执行规则引擎（见决策 5），同事务插入 `scoring_result`（`attempt_id` 冲突则忽略重复写）并把 unit 置 `COMPLETED`（若 `verdict_status != VALID`，unit 仍记 `COMPLETED` 但 `failure_category=SCORING_ERROR` 或 `TRACE_MISSING`，报告按 `verdict_status` 单独统计而不计通过率）。更新 `run.revision += 1`。
4. **收尾（finalize）**：对 `RUNNING` 且无租约外残留（所有 unit 均不在 `PENDING`/`EXECUTING`/`SCORING`）的评估 Run 加锁复核后落终态：`cancel_requested_at` 非空 → `CANCELLED`；否则 → `SUCCESS`（样例级失败不影响整批成功终态）。仅当评估域自身出现不可恢复异常（如引用的不可变版本记录缺失）才落 `FAILED` 并写 `run.error`。写 `finished_at` 与 `summary` 快照。

**崩溃恢复**：`EXECUTING`/`SCORING` 的 unit 若 `lease_expires_at` 过期，协调器重新扫描时根据关联 `execution_run_id` 的实际状态恢复（已有终态则直接回收/评分，绝不重复创建第二个执行 Run）；`attempt.execution_run_id` 唯一约束兜底。

**复跑**：`POST /evaluation/runs/{run_id}/rerun`（要求来源运行已终态、权限 `evaluation:run:manage`）复制来源运行的 `dataset_version_id`、`scorer_version_id`、候选 `snapshot`/`overrides`、`allow_multi_diff`、`input_overrides`、`max_units`、`max_tokens` 等绑定创建新评估 Run，`source_run_id` 指向来源运行；为报告产物键重新生成按新 unit 唯一化的值（若用户未显式固定）。

### 5. 声明式规则引擎与评分正文提取

`application/rule_engine.py` 纯函数实现（输入：规则版本配置、被评正文字符串、轨迹特征字典；输出：`verdict_status`、`score`、`passed`、`evidence[]`），无任何 LLM 或 `eval` 调用。

**评分正文来源**（`rules.output_source`，缺省 `{"type": "final_output"}`）：

- `{"type": "final_output"}`：使用 `execution_event` 中 `run.completed` 的最终回复文本。
- `{"type": "tool_input", "tool_code": "...", "field": "...", "occurrence": "last_success"}`（`occurrence` 支持 `first_success`/`last_success`/正整数索引）：按时间序从关联 `execution_run_id` 的 `tool_call` 表中筛选 `tool_code` 且 `status=SUCCESS` 的记录，取 `request_body` 中点路径 `field`（如 `report` 或 `content.text`）的字符串值；若找不到工具调用、字段不存在或 `request_body` 为空，返回 `TRACE_MISSING`（数据缺失），不回落到聊天摘要伪造评分（若配置显式 `fallback_to_final_output: true` 才回落并在证据中标注）。
- `{"type": "tool_output", ...}`：同理取 `response_body` 字段。

**校验时机**：与数据集分区冲突门禁一致，`rules` 允许作为草稿先行保存（保留未保存完的编辑），在 `create_version` 生成不可变版本时强制调用 `validate_rules` 拒绝非法算子/未知字段/越界 `pass_score`。

**声明式检查项**（两套兼容入口，最终都编译成统一的内部检查列表）：

1. 通用 `rules.checks` 数组：`[{ "id": "sec_1", "type": "contains"|"not_contains"|"regex"|"non_empty"|"section_present"|"numeric_compare", "value": ..., "weight": 1, "required": true }]`。`numeric_compare` 支持 `{operator: "gte"|"lte"|"eq"|"between", value, max}` 对正文正则抽取数值或直接对指定字段判定。版本生成校验算子白名单与参数类型（含 `pass_score` 范围）。
2. 星财富兼容命名规则（直接支持已登记的 `xingcaifu.report.rules` 版本 JSON 原样执行）：
   - `required_sections: [...]` → 每个章节一项 `section_present`（正文含 `### <name>`）。
   - `risk_categories: [...]` → 风险覆盖检查（各分类关键词在风险章节内出现）。
   - `key_metrics: {...}` → 关键指标核对（指标名称与期望值文本/数值在正文对应字段出现；若提供 fixture 期望值结构则按数值比较）。
   - `require_ref_id: true` / `require_source_appendix: true` → 正文含 `[XX-X-000]` 格式引用且引用均在「来源附录」表格 `ref_id` 列中可解析、附录表格非空。
   - `require_mock_fixture: true` / `disclaimer: "..."` → 正文含对应模拟数据声明文本。
   - `min_tool_calls: N` → 轨迹特征 `success_tool_call_count >= N`（只计 `SUCCESS` 的 `tool_call` 记录）。
   - `required_skill_codes: [...]` → 对比关联 `execution.run.applied_skills` 与快照 skills 中的编码集合（取并集核对）。
   - `rules` 顶层出现任何本契约未识别的键且非 `checks`/`output_source`/`pass_score` → 版本生成拒绝并列出未知字段名（防静默忽略拼写错误的规则）。

**得分与通过判定**：

- `score` 在 `[min_score, max_score]` 区间按检查项权重命中率线性折算并取整（默认权重相等）。
- `passed` 判定：若 `rules.pass_score` 显式存在 → 所有 `required: true` 检查项通过且 `score >= pass_score`；未声明 `pass_score` → 全部检查项命中才算通过（星财富兼容规则默认即全部通过才 `passed=true`，此时 `score=max_score`，部分命中按权重折算 `score` 但 `passed=false`）。
- 每条 `evidence` 记录 `{check_id, label, expected, actual_summary, passed}`，存于 `scoring_result.evidence`；Judge 类模型调用完全不在本切片执行。

**轨迹数据可用性**：`execution.run` 存在且工具调用记录查询成功即认为轨迹特征可用（0 次工具调用是合法事实而非缺失）；若评分所需 `tool_input`/`tool_output` 因正文未落库或记录被清理而不可读 → `verdict_status=TRACE_MISSING`、不产分数、不进通过率分母。所需内部核对不经过 `trace_service` 的用户正文权限投影（协调器为系统内部执行），但对外返回证据摘要时不泄漏凭据字段（recorder 已掩码，此外证据摘要只保留命中布尔与计数/数值摘要，正文单独放在受 `evaluation:read` 保护的 `actual_output` 字段）。

### 6. API 设计与权限/审计映射

路由挂在既有 `evaluation_router`（前缀 `/evaluation`）下，全部通过现有 `_authorize` 权限检查与拒绝审计：

| 方法与路径 | 权限点 | 说明 |
| --- | --- | --- |
| `GET /evaluation/scorers` | `evaluation:read` | 新增：评分器分页/列表（返回 id、code、name、type、版本数、最新版本号等） |
| `POST /evaluation/runs` | `evaluation:run:manage` | 替换桩接口：受理运行；校验非 RULE 评分器类型拒绝、候选数量 ≥2、单/多维差异、变量严格校验；同事务写 `evaluation.run/candidate/unit` 并记录 `evaluation.run.started` 成功审计 |
| `GET /evaluation/runs` | `evaluation:read` | 运行列表（状态、进度 completed/total、失败分类汇总、数据集/评分器版本、起止时间） |
| `GET /evaluation/runs/{run_id}` | `evaluation:read` | 运行详情（候选冻结信息摘要、差异维度、状态、预算、取消/复跑能力标识、进度与失败分类汇总） |
| `POST /evaluation/runs/{run_id}/cancel` | `evaluation:run:manage` | 替换桩接口：仅非终态可取消（终态重复取消幂等返回当前状态或 409，保持幂等友好：非取消终态返回 409 `EVALUATION_RUN_TERMINAL`），写 `cancel_requested_at` 与 `evaluation.run.cancelled` 审计 |
| `POST /evaluation/runs/{run_id}/rerun` | `evaluation:run:manage` | 复跑（终态可复跑，非终态拒绝）并记审计 |
| `GET /evaluation/runs/{run_id}/units` | `evaluation:read` | 单元/结果明细（按 candidate_id、case_key、结果分类筛选）与单条证据下钻字段（内嵌 `scored_text`、期望行为、评分证据） |
| `GET /evaluation/runs/{run_id}/report` | `evaluation:read` | 报告读取（非终态返回 `status` 与 `ready=false` 实时计数，或按 `?snapshot=1` 取实时快照；默认仅终态返回正式报告口径） |
| `POST /evaluation/reports/compare` | `evaluation:read` | 跨报告对比：入参 `{run_ids: [...], candidate_keys?: ...}`；版本不一致返回 200 + `{compatible: false, mismatches: [...]}` 且无差异数字，一致返回 `{compatible: true, groups: [...], unique_failures: [...]}` |

`POST /evaluation/runs` 因权限不足或参数/版本不一致被拒：沿用现有 `_audit_denied` 与 service 层 `audit_service.record_detached` 写失败审计（`evaluation.run.started`），不留下半条 `evaluation.run` 记录。

### 7. 前端工作区组织与状态保护

- **导航与路由**：在 `frontend/src/App.vue` 的「可观测性」组后插入第 5 组 `{ title: '评估', items: [{ path: '/evaluation', label: '评估中心', icon: DataAnalysis, permission: 'evaluation:read' }] }`（`DataAnalysis` 为 Element Plus 单色图标，核对全站菜单图标不重复；现有各组图标均无 `DataAnalysis`）。同时检查 `App.vue` 面包屑生成逻辑，确保 `/evaluation` 显示「评估」组/「评估中心」及与侧栏一致的图标。`frontend/src/router/index.ts` 注册 `/evaluation`（`meta: { title: '评估中心', permission: 'evaluation:read' }`），沿用现有路由守卫做权限拦截并跳 `ForbiddenView`。同步更新任何硬编码断言 5 个分组或菜单数量的前端测试/快照（后端导航测试若有同步核对）。
- **视图分层**：新建 `frontend/src/views/EvaluationView.vue` 作为容器，顶部用 `el-tabs`（状态同步到路由 query `?tab=datasets|scorers|runs|reports`），4 个面板拆为 `frontend/src/components/evaluation/` 下的 `DatasetPanel.vue`、`ScorerPanel.vue`、`RunPanel.vue`、`ReportPanel.vue`（以及抽屉/对话框子组件）。所有 API 调用封装在 `frontend/src/api/endpoints.ts`，类型从重新生成的 `schema.d.ts` 引入（`npm run gen:api`，需本地后端在 `8010` 或设置 `OPENAPI_URL` 后导出最新 `openapi.json`）。
- **各 Tab 要点**：
  - 数据集：复用 `datasets`、`cases` CRUD、`versions` 接口；左侧数据集列表 + 右侧当前用例编辑表（支持标签、场景、`partitions` 多选 `TUNING`/`VALIDATION`、JSON 输入/期望行为）与已生成版本列表/版本快照查看；生成版本返回冲突用例或 `DATASET_UNCHANGED` 时展示后端 message/details，编辑区 reactive 对象不重置。在线抽样配置本切片隐藏入口。
  - 评分器：列表（`GET /scorers`）+ 新建/编辑抽屉（`RULE` 类型表单 + 常用模板一键填充星财富规则示例 + JSON 编辑）+ 版本列表与版本详情查看；`SCORER_UNCHANGED` 与规则校验错误原样展示。
  - 评估运行：发起对话框（选数据集版本、`RULE` 评分器版本、2+ 候选构造器[选 Agent 版本快照 或 基准版本+覆盖模型/Prompt/Skill]、`allow_multi_diff` 开关、公共参数覆盖 JSON、预算上限）；列表按状态与数据集筛选并每 3 秒轮询（组件卸载停止轮询）；详情抽屉展示候选差异维度、进度条、四类失败计数、单元结果表（点击展开评分依据与输入输出对比，有 `run:read` 时提供跳转 `/runs/{execution_run_id}` 链接）；非终态显示「取消」，终态显示「复跑」「查看报告」（点击后跳报告 Tab 并选中该运行）。
  - 报告：报告选择器（按数据集/运行选择，或接收运行详情跳转参数）+ 跨运行对比选择器；展示结论卡片（验收集通过率/均分/有效判定数，调参集折叠单列）、失败分类计数卡、按标签与候选分组表、成本耗时表（模型调用次数、输入/输出 Token、耗时均值/分位、限流次数）、失败与未通过样例清单；跨报告对比若 `compatible=false` 只渲染不一致版本项说明卡，绝不渲染差异数字。
- **轮询与表单隔离**：运行列表/详情的轮询数据写入独立 `ref`，候选构造表单使用独立的 `reactive` 草稿对象，轮询回调从不写草稿；提交失败保留草稿。

### 8. 星财富投研 Demo 接入与本地进程编排

- `demo/xingcaifu-research/scripts/verify_report.py` 当前创建的 `rules` 字典（`required_sections` 等 9 个键）在决策 5 的兼容规则下可原样被平台评分器执行；保持登记逻辑不变，仅更新 `prompt_template` 文案（去掉“当前由本地脚本执行，此评分器仅用于评测资产版本登记”的过时说明，该文案变更会生成新 `scorer_version` 并在脚本中以最新版本发起评估）。注意 `prompt_template` 属于 `scorer` 工作稿字段，修改它会让下次 `verify_report.py` 生成新版本（幂等逻辑已处理 `SCORER_UNCHANGED`）。
- 新增 `demo/xingcaifu-research/scripts/run_evaluation.py`（纯编排脚本，不改平台执行图）：
  1. 登录并调用 `verify_report.register_evaluation` 确保数据集/版本与评分器/版本就绪。
  2. 读取本地 Agent/Prompt 资产与可用模型列表（如 `deepseek-chat-mock`），构造 2 组候选（例如同一 Agent 版本快照下两个可用模型，若无第二个可用模型则退化为同一基准的两套不同参数覆盖或显式多维对照参数——脚本以显式传入 `--model-ids` 或默认单基准双配置方式保证可演示）。
  3. 调 `POST /evaluation/runs`（开启或按 diff 传参）→ 轮询 `GET /evaluation/runs/{id}` 直到终态（超时上限如 10 分钟）→ 拉取 `GET /evaluation/runs/{id}/report` 核对报告结构与 `dataset_version_id`、`scorer_version_id` 绑定，打印各候选通过率、验收集/调参集计数与报告链接。超时超过 10 分钟主动停止等待并提示用户检查协调器进程，遵循用户关于长耗时任务的约定。
- 更新 `demo/xingcaifu-research/README.md`：补充启动 `evaluation-coordinator` 与评估演示脚本运行的说明。本地评测所需真实依赖（PostgreSQL/Redis/RabbitMQ、API、outbox、runner、协调器、mock LLM、MCP servers）在 tasks 中给出核对命令。

## Risks / Trade-offs

- **[双写与重复投递窗口]**：评估协调器创建 `execution.run` 后若在写 `attempt` 前崩溃（同事务可避免）或 Outbox 重复投递。→ `attempt.execution_run_id` 唯一约束 + 派发全在同一事务提交；`runner.py` 自带 `claim` 原子状态推进与 `attempt_no` fencing；`scoring_result.attempt_id` 唯一约束兜底重复评分。
- **[评估协调器未启动导致运行一直 PENDING]** → 运行详情返回 `coordinator_hint`（或在文档与 UI 空态提示确认 `evaluation-coordinator` 进程在线），提供 `--once` 模式便于测试与排障；测试覆盖进程重启后租约恢复。
- **[Token 预算并发超用]**：并发在途 Run 的实际 Token 未落库前无法精确预知。→ 采用“已完成实际用量 + 在途保守均值预留”近似控制，达到阈值即停止领取新单元；规格允许预算截断时明确标注未完成数量，不宣称 Token 绝不超额一个字（报告中按真实 `llm_call` 汇总实际消耗）。
- **[模型 A/B 候选被组件引用授权或参数约束拒绝]**：换模型后参数（如 `temperature`）或工具授权组合可能被 `assemble_snapshot` 判不可用。→ 受理时同步报错并把 `problems` 明细（字段/资源编码）原样返回前端表单，保留用户输入，不静默替换模型默认参数掩盖差异。
- **[被评工具正文受掩码或缺失影响]**：`request_body` 写入时做敏感掩码（若报告正文恰好包含被误判为敏感的字段可能被替换）。→ 证据中记录实际命中的字段摘要；若字段缺失或正文为空明确返回 `TRACE_MISSING`，不伪造通过。
- **[主规格超前条目继续存在]**：归档后 `console/evaluation-console` 的人工评审工作区、`scoring` 的 Judge/轨迹/评审 Requirement 仍未实现，属于既定分期欠账。→ 在 `proposal.md` 与本设计的 Non-Goals 中明确写出后续切片路线；本变更 `tasks.md` 只列切片 1 范围并全部真实完成后再归档，不在本次归档说明中宣称全部评估能力已完成。
- **[前端无单元测试框架]**：`frontend/package.json` 只有 `typecheck` 与 `build`，无 vitest。→ 不新增测试框架依赖，以前端 `npm run typecheck`、`npm run build` + 后端集成测试（权限、导航数量断言、报告口径）+ 真实浏览器/Playwright 冒烟核对覆盖本切片 UI 行为。

## Migration Plan

1. 数据库迁移：新增 Alembic 迁移建 `evaluation.run`、`evaluation.candidate`、`evaluation.unit`、`evaluation.attempt`、`evaluation.scoring_result` 五张表与索引/唯一约束；不改动 `execution.run` 表结构（0027 两列已在）与 `run_binding_matches_kind` 约束，不回填历史数据。验证 `alembic upgrade head` 与 `downgrade` 往返（新表均为增量，downgrade 只删本迁移五表）。
2. 后端上线顺序：先发布执行侧兼容改动（`Run` ORM 映射两列、`create` 透传、`execute_pending_run` 支持 `preview_snapshot`），此时行为对无 `preview_snapshot` 的普通 `PREVIEW` 和 `INVOKE` 运行完全不变；再发布评估域模型/服务/API 与协调器进程入口；启动 `evaluation-coordinator` 常驻进程并更新 `start-worker.ps1` 脚本。
3. OpenAPI 与前端：重启后端后导出最新 OpenAPI 并执行 `npm run gen:api`，实现前端视图、导航与路由，运行 `npm run typecheck` 与 `npm run build`。
4. 回滚：先停 `evaluation-coordinator` 并取消非终态评估运行（其 `PREVIEW` 子执行 Run 继续由现有 runner 收尾或被取消，不影响正式 `INVOKE` 流量）；回滚应用代码后执行 `alembic downgrade` 删除五张评估新表。评估执行产生的历史 `execution.run`（`kind='PREVIEW'`）不删除，仍可通过原运行详情/Trace 追溯，且默认监控指标不受影响。
