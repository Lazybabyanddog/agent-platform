# Tasks

## 1. 数据模型与权限种子

- [ ] 1.1 在 `backend/src/agent_platform/contexts/catalog/infrastructure/tables.py` 新增 `Skill`、`SkillVersion`、`SkillGrant` 三张表（含 `code` 租户内唯一部分索引、`tool_refs` JSONB + `jsonb_path_ops` GIN 索引、`config_hash` 唯一约束按 `skill_id` 作用域），并通过 alembic 生成迁移；验证：`alembic upgrade head` 成功，`alembic downgrade -1` 可回退
- [ ] 1.2 在 `platform/domain/enums.py` 增加 `SKILL_READ = "skill:read"`、`SKILL_MANAGE = "skill:manage"`，并在角色种子中挂到 `tenant_admin`；验证：权限枚举单测断言两个新值，种子脚本重复执行不报唯一冲突
- [ ] 1.3 在 `agent/domain/enums.py` 增加 `BindingRole.SKILL` 与 `BindingResourceType.SKILL_VERSION`，并补 `catalog/domain/skill.py` 领域模型（正文长度、工具引用上限、加载模式枚举、风险聚合函数）；验证：领域单测覆盖空正文、超长正文、非法加载模式、风险取最大值

## 2. Skill 注册表服务与 API

- [ ] 2.1 在 `catalog/domain/skill.py` 实现版本配置摘要与工具引用解析规则（同工具多版本拒绝、引用去重、风险聚合），并在保存路径校验工具存在性、状态与 `ToolGrant`；验证：单测覆盖「同工具 v1+v2 拒绝」「未授权工具拒绝」「停用工具拒绝」「引用数超限拒绝」
- [ ] 2.2 在 `catalog/application/skill_service.py` 实现创建、更新（生成新版本）、无差异保存拒绝、停用、授权与撤销、引用方查询（含环境发布指针）；验证：服务层测试断言「无差异不产生新版本」「停用后引用报错」「引用方返回环境列表」
- [ ] 2.3 在 `catalog/api/schemas.py` 与 `catalog/api/routes.py` 暴露 `/skills`、`/skills/{id}`、`/skills/{id}/versions`、`/skills/{id}/grant`、`/skills/{id}/references`、`/skills/{id}/status`，并用 `SKILL_READ` / `SKILL_MANAGE` 守门；验证：API 测试覆盖无权限 403、编码冲突 409、正常 CRUD 200
- [ ] 2.4 在 `backend/tests/` 补 Skill 注册表契约测试，覆盖「版本不可变」「授权撤销后引用失败」「引用数量上限」；验证：`pytest backend/tests -k skill` 全绿

## 3. Agent 装配：快照 schema 2、绑定与复检

- [ ] 3.1 在 `agent/api/schemas.py` 的 `AgentConfigRequest` 增加 `skills: list[SkillBinding]`（`skill_version_id` + 可选 `mode`），保持顺序；验证：schema 测试断言缺字段时为空列表、未知字段仍然 422
- [ ] 3.2 在 `agent_service.py` 新增 `_resolve_skills` 与工具合并逻辑：收集显式工具与 Skill 带入工具、为每个工具写 `sources`、同工具不同版本冲突时抛 `ValidationFailedError`，并把失败并入现有 `problems`；验证：装配测试断言「挂载 Skill 后工具自动进入 snapshot」「冲突时 available 为 false 且 details 指明工具」
- [ ] 3.3 在 `agent/domain/snapshot.py` 让 `build_snapshot` 写 `snapshot_schema_version: 2` 与 `skills` 段，`snapshot_reference_ids` 覆盖 `skill`，`bindings_for_snapshot` 输出 `SKILL` 绑定行且工具行带 `source` 覆盖信息；验证：快照单测断言两份相同配置摘要一致、含 Skill 与不含 Skill 的摘要不同、绑定行数量等于 1+1+工具数+Skill 数
- [ ] 3.4 在 `agent/application/release_service.py` 扩展 `reference_problems`：检查 Skill 版本存在、`status == ACTIVE`、本租户 `SkillGrant`，details 携带带入 Skill 编码；验证：发布测试覆盖「Skill 停用」「Skill 未授权」「Skill 内部工具被撤销授权」三种拒绝，且错误里能读到具体 Skill
- [ ] 3.5 在 `agent/domain/diff.py` 增加 `skills` 差异段与工具归因字段，并在 `AgentVersionDiffResponse` 暴露；验证：diff 单测断言新增/移除/版本变更三类条目与「工具由某 Skill 带入」标注
- [ ] 3.6 在 `execution/application/preview_service.py` 与 `execution/api/schemas.py` 的预览请求体加入 `skills`，使未保存的 Skill 组合可预览；验证：预览接口测试断言挂载 Skill 时返回展开后的工具与绑定的 `available` 结果

## 4. 执行期注入与应用记录

- [ ] 4.1 在 `execution/runtime/context.py` 新增 `build_skill_message`，按挂载顺序拼接头信息、触发描述与正文，`skills` 为空返回 `None`；验证：单测断言顺序、空列表返回 None、正文逐字保留
- [ ] 4.2 在 `execution/runtime/nodes.py` 的消息装配里把 Skill 消息插在首条 system 之后、`runtime_context` 之前，并确认多轮执行不累积；验证：图级测试断言三轮执行中 system 类消息数量恒定、第二轮不出现重复 Skill 文本
- [ ] 4.3 在 `invocation_service.py` 执行记录中保存 `applied_skills`（编码 + 版本号），不落正文；验证：执行上下文与运行解剖接口测试断言字段存在、无 Skill 时为 null
- [ ] 4.4 补 `backend/tests` 的运行时回归：schema 1 旧快照执行结果与变更前一致；验证：`pytest backend/tests -k "skill or snapshot"` 全绿

## 5. 控制台：Skill 管理

- [ ] 5.1 新增 `frontend/src/views/SkillListView.vue` 与 `SkillDetailView.vue`、对应路由与 API 客户端模块，列表展示编码/名称/状态/最新版本/风险/引用数，支持本地过滤与空状态；验证：`npm run build` 通过，页面在无数据与有数据两种状态下均无控制台报错
- [ ] 5.2 在详情页实现正文编辑器、工具选择器（仅列已授权可用工具、标注版本与风险、同工具单选、超限阻止）与保存新版本；无 `skill:manage` 时整页只读；验证：手动验证「同工具选 v2 会替换 v1」「无变更时保存禁用」
- [ ] 5.3 在详情页实现注入预览（注入文本、字符数、展开工具清单、不可用工具提示）与版本历史/对比（正文差异、工具新增移除与版本变更、无差异标注）；验证：手动验证预览不产生运行记录，对比结果与后端 diff 字段一致
- [ ] 5.4 在详情页实现引用方与授权管理（撤销前展示受影响环境）；验证：手动验证撤销后受影响 Agent 的发布与试调返回 Skill 未授权

## 6. 控制台：导航与 Agent 配置

- [ ] 6.1 在侧栏「能力目录」组内、工具管理之后插入「Skill 管理」入口（`skill:read` 守门、独立图标、面包屑一致）；验证：导航单测/手测断言 6+2 个入口顺序，无权限用户不可见
- [ ] 6.2 在 `AgentDetailView.vue` 配置区新增 Skill 挂载段：按版本多选、上下移动顺序、展示加载模式与带入工具、来源标记、同工具版本冲突阻止保存、未授权/停用 Skill 阻止保存；验证：手动验证挂载后不勾选工具也能保存出含工具的快照，冲突时保存按钮禁用
- [ ] 6.3 在版本对比视图与运行解剖视图展示 `skills` 段与 `applied_skills`；验证：手动比对同一 Agent 两个版本，能看到 Skill 变更条目与本次执行应用的 Skill 标识

## 7. 集成验证

- [ ] 7.1 端到端跑通「创建 Skill → 挂载到 Agent → 发布 → 试调」链路，确认注入内容与工具来源在 trace 中可见；验证：一次试调记录里同时出现 Skill 标识与该 Skill 带入工具的调用
- [ ] 7.2 跑全量检查 `ruff check backend/src backend/tests`、`mypy backend/src`、`pytest backend/tests`、`npm run build`；验证：四条命令均无错误
- [ ] 7.3 在 `docs/` 补一页 Skill 使用说明（如何编写正文、如何挂载、升级语义）；验证：按文档步骤可在本地复现 7.1 的链路

## Workflow follow-up

- 评审通过后执行 `openspec archive add-skill-registry`，将 delta 合入主规范。
