# Design

## Context

现状（见 proposal.md 的动机）：`catalog` 已有 model / prompt / tool 三张注册表与版本表，`agent` 用单一 JSONB 快照固化配置并派生绑定行，`execution` 从快照构建 LangGraph 图（`render → llm ⇄ tools`）。

几个决定实现方式的既有约束：

- 快照必须自解释：`render_messages` 只读 `snapshot["prompt"]`，工具契约从 `snapshot["tools"]` 取（`model_tool_bindings`），执行期不查注册表。
- 绑定行由快照推导（`bindings_for_snapshot`），发布与调用前的可用性复检共用 `agent_release_service.reference_problems`，它遍历 `snapshot["tools"]` 逐个校验存在性、状态与 `ToolGrant`。
- 装配管线只有一条：`agent_service.assemble_snapshot()`，保存版本与调试预览共用。
- 运行时消息装配先例是 `runtime_context`：独立 system 消息，插在首条 system 之后、history 之前，不含模板占位符，不写入历史。
- 没有 tokenizer，`ExecutionBudget` 只在模型响应后累计 token，因此无法在装配期精确预算注入体量。

## Goals / Non-Goals

**Goals:**

- Skill 作为「说明 + 工具集」的可复用单元，按版本被 Agent 引用，工具随 Skill 带入。
- 快照继续自解释：一个含 Skill 的版本，其正文与工具集完全由快照还原。
- 旧快照（无 Skill）执行行为零变化。
- 复检、对比、调试三个出口都能看到 Skill 及工具来源。

**Non-Goals:**

- Skill 目录式资源（scripts / references）与代码执行。
- 按需加载（on_demand）的运行时实现；本期只固化 `mode` 字段。
- Skill 嵌套 Skill。
- Skill 的独立环境发布指针；发布仍只发生在 Agent 层。

## Decisions

### D1 数据模型：版本内工具引用用 JSONB，不建关联表

新增 `catalog` schema 三张表：`skill`（逻辑身份 + 状态 + 软删除）、`skill_version`（`body`、`tool_refs` JSONB、`load_mode`、`risk_level`、`config_hash`、`note`）、`skill_grant`（对齐 `tool_grant`）。

`tool_refs` 存 `[{tool_id, tool_code, tool_version_id, version_no, risk_level}]`，保存时解析并固化。

- 选择理由：版本不可变，引用集合只在新版本里重写，没有更新一致性问题；读取路径一次查询即可拿到装配所需信息，避免 `snapshot` 组装时多次联表。
- 备选（关联表 `skill_version_tool`）：外键更严格、可按 `tool_id` 直接反查引用方；但每次装配要额外 join，且与现有 `ToolVersion.spec` 的 JSONB 风格不一致。反查需求用 GIN 索引（`jsonb_path_ops`）覆盖。
- 影响面查询：`skill_version.tool_refs @> '[{"tool_id": "<id>"}]'`。

### D2 工具带入与冲突：带入、标来源、冲突即拒绝

Agent 配置新增 `skills: [{skill_version_id, mode?}]`（保持顺序）。装配时：

1. 解析 `skills` → `skills_snapshot`（含 `skill_code`、`version_no`、`description`、`body`、`tool_refs`）。
2. 把 `tool_refs[].tool_version_id` 与显式 `tool_version_ids` 合并成待解析集合，走同一个 `_resolve_tools`。
3. 为每个解析后的工具写入 `sources`：`["explicit"]`、`["skill:<code>"]`，两者都有则为两项。
4. 同一 `tool_id` 出现不同 `tool_version_id`（无论来自哪两个来源）→ 装配期 `ValidationFailedError`，不静默取其一。

- 选择理由：工具必须在 `snapshot["tools"]` 里，模型才拿得到工具卡，`reference_problems` 才自动覆盖 Skill 内部工具。`sources` 让 diff、调试与审计能回答「这个工具为什么在」。
- 备选（Agent 只引用 Skill、不展开工具）：模型无法调用，除非运行时新增内置工具去动态派发，等于把工具授权挪到执行期，与「服务端二次授权基于版本快照」冲突。

### D3 快照结构版本 2

```
snapshot_schema_version: 2
skills: [{
  skill_id, skill_code, skill_version_id, version_no, load_mode,
  description, body,
  tools: [{tool_id, tool_code, tool_version_id, version_no}]
}]
tools: [{... , sources: ["explicit" | "skill:<code>"]}]
```

读取侧统一 `snapshot.get("skills") or []`，schema 1 的快照自然退化为空列表；`build_snapshot` 始终写 2。不写迁移脚本回填历史快照，原因：历史版本必须保持原样，改写快照会破坏 `config_hash` 与回放。

### D4 绑定与复检：加 SKILL 角色，工具复检自动递归

- `BindingRole.SKILL` + `BindingResourceType.SKILL_VERSION`；Skill 引入的工具仍各产出一行 `TOOL` 绑定，`overrides` 记录 `{"source": "skill:<code>"}`。
- `snapshot_reference_ids` 增加 `skill` 分支，仅用于影响面统计。
- `reference_problems` 增加 Skill 分支：版本存在、`skill.status == ACTIVE`、本租户有 `SkillGrant`。Skill 内部工具无需新增代码：它们已在 `snapshot["tools"]` 中，现有工具复检会逐个校验「已删除 / 已停用 / 未授权」，错误字段保持 `tool_version_ids`，details 里补 `skill_code` 便于定位。
- `readiness` 视图增加 SKILL 绑定行，前端复用现有绑定列表渲染。

- 选择理由：复用单点复检函数，发布与调用两个入口自动一致，避免出现「发布检查通过、调用才失败」的分叉。
- 备选（新增独立的 skill 复检服务并在两个入口各调一次）：多一处调用点就多一处遗漏机会。

### D5 版本对比：新增 skills 段，工具变化带归因

`diff_snapshots` 增加：

```
skills: {added: [...], removed: [...], changed: [{skill_code, base, target}]}
tools.added[].sources / tools.removed[].sources
```

`identical` 判断沿用 `config_hash(baseline) == config_hash(candidate)`，baseline/candidate 里加入 skills 摘要即可，不改哈希算法。

### D6 运行时注入：一条 system 消息，放在同类位置

新增 `build_skill_message(snapshot["skills"])`，与 `build_context_message` 并列，产出：

```
## Skill: <name> (<code> v<version_no>)
<description>

<body>
---
```

按挂载顺序拼接；`skills` 为空返回 `None`。消息插入顺序：**首条 system → skill → runtime_context → history → 其余模板消息**。

- 选择理由：Skill 是「本轮全局能力说明」，不是对话内容，与 runtime_context 同类，因此复用「system 之后、history 之前」的位置语义；不拼进 `prompt.messages` 第一条，避免污染 Prompt 前缀缓存，也让 Prompt 版本 diff 不出现不属于 Prompt 的内容。
- 不累积：`render_node` 每轮重建消息，且 history 里 `role == "system"` 的项已被过滤，Skill 内容不会按轮次叠加。
- 备选（作为 `prompt.messages` 的追加项）：实现最省事，但会让「同一 Prompt 版本在不同 Agent 下渲染出不同模板」，破坏 Prompt 版本的可比性。

### D7 本期全量注入，`mode` 字段先占位

`skill_version.load_mode` 只允许 `"always"`；其他值拒绝保存，避免作者误以为按需加载已生效。

- 选择理由：on_demand 需要平台内置工具（`load_skill`）进入 `tool_node` 的工具索引，还要处理它与 `max_steps`、`terminal_statuses`、trace 条目的关系，改动面远大于本期收益；且全量注入让同一版本每轮行为一致，回放更稳定。
- 后续演进：快照已固化 `description` 与 `body`，实现 on_demand 不改数据模型，只改运行时装配与 `load_mode` 的允许值。

### D8 体量控制与估算口径

- 正文长度上限（建议 16000 字符）、单版本工具引用上限（建议 32）、单个 Agent 可挂载 Skill 上限（建议 8）在后端校验，前端同步提示。
- 预览只展示**字符数**、展开工具清单与冲突提示，不展示自造的 token 数（平台无 tokenizer，伪精确数字会误导）。
- 发布前不硬性拦截体量；只在 `readiness` 返回的提示里给出注入字符数，交由作者判断。硬性阈值留作后续可配置项。

### D9 权限与授权

新增 `skill:read` / `skill:manage` 两个权限码，风格与 `tool:read` / `tool:manage` 一致。Skill 的租户授权由 `SKILL_MANAGE` 管理（对齐 `ToolGrant` 由 `TOOL_MANAGE` 管理），不引入独立授权权限。`tenant_admin` 角色种子补入两个新权限。

### D10 接口与前端落点

后端：

- `catalog/api/routes.py` 新增 `/skills`、`/skills/{id}`、`/skills/{id}/versions`、`/skills/{id}/grant`、`/skills/{id}/references`、`/skills/{id}/status`。
- `agent/api/schemas.py`：`AgentConfigRequest.skills`；`AgentVersionDiffResponse` 增加 `skills`。
- `execution/api/schemas.py`：`PreviewRequest.skills`（预览走同一条 `assemble_snapshot`，必须能预览未保存的 Skill 组合）。

前端：

- `SkillListView.vue` / `SkillDetailView.vue`，路由与 `console/navigation` 的「能力目录」第 4 位；图标与工具管理区分形状。
- `AgentDetailView.vue` 的配置区新增 Skill 挂载段：多选版本、上下移动顺序、展开工具预览（来源标记 + 冲突提示 + 风险聚合）。
- `TraceTimeline.vue` 与运行解剖复用 `applied_skills`。

## Risks / Trade-offs

- [工具被 Skill 隐式带入，权限面无声扩大] → 装配时校验每个带入工具的 `ToolGrant`；配置区与版本详情显式展示「带入了哪些工具、哪些高风险」；冲突即拒绝而非取其一。
- [注入体量击穿 `token_budget`（预算事后扣，装配期无法预判）] → 正文与工具数量上限 + 预览字符数 + readiness 提示；不引入伪 token 估算。
- [快照膨胀] → 每版本最多 8 个 Skill × 16KB 正文，加工具 spec；可接受，但需在 `AgentVersion.snapshot` 的 JSONB 上关注行大小。
- [旧代码读到含 Skill 的版本] → 旧版执行会加载展开后的工具但不注入 Skill 正文，表现为「有工具没说明」。缓解：部署顺序要求后端先行，且创建含 Skill 的版本前完成 migration。
- [Skill 更新不会传播到已发布 Agent] → 版本不可变是刻意设计；需在 Skill 详情页的引用方区域明确提示「升级需在 Agent 中重新挂载新版本」。
- [同一 Skill 被多租户复用时的授权撤销] → 撤销后新调用失败关闭（复用 `reference_problems`），已在进行中的执行按快照继续，与现有回滚语义一致。

## Migration Plan

1. alembic 迁移：新增 `catalog.skill`、`catalog.skill_version`、`catalog.skill_grant`，`tool_refs` 建 GIN 索引；无数据回填。
2. 权限种子：插入 `skill:read` / `skill:manage`，绑定到 `tenant_admin`。
3. 部署顺序：catalog 表与 API → agent 装配（快照 schema 2 + 绑定 + 复检 + diff）→ execution 注入 → 前端。
4. 回滚：新表可保留；已产生的 schema 2 快照在回滚后的旧代码里会按「有工具、无 Skill 正文」执行，属于降级而非崩溃。若要完全回滚，需先清理引用 Skill 的 Agent 版本。

## Open Questions

- 正文长度、工具引用数、单 Agent 挂载数的具体阈值是否走配置项而非硬编码（当前按建议值硬编码，后续可按租户配额化）。
- Skill 是否需要自己的输入变量（本期正文为静态文本；若需要，会改变注入渲染与预览语义）。
