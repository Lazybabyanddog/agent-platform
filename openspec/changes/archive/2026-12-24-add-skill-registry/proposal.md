# Proposal

## Why

平台已有模型、Prompt、工具三张注册表，Agent 版本也按不可变快照固化配置，但缺少「一组工具 + 使用说明 + 触发条件」的复用单元。多个 Agent 需要同一套业务能力时，只能各自重复勾选工具、把使用说明复制进各自的 Prompt，既无法表达「什么时候该用这套能力」，也无法回答「这套能力被谁使用、里面有哪些高危工具」。

Skill 补齐这一层：把可复用的能力打包成带版本、带授权、带风险聚合的单元，Agent 通过引用 skill 版本一次性获得其说明与工具集。

## What Changes

- 新增 Skill 注册表：逻辑身份（编码、名称、面向模型的触发描述、标签、状态）+ 不可变版本（正文、引用工具版本、加载模式、配置哈希）。
- 新增 Skill 租户授权：未授权租户的 Agent 不得引用该 skill，授权撤销后新调用被拒绝。
- Skill 风险等级按所引用工具的最高风险聚合，供 Agent 配置与发布前提示。
- Agent 配置新增 `skills` 字段：按版本引用并保持顺序，每个 skill 可覆盖加载模式。
- **BREAKING**（快照结构）：Agent 版本快照 schema 从 1 升级到 2，新增 `skills` 段；缺失该段的旧快照按「无 skill」读取，历史版本仍可回放。
- Skill 引用的工具版本自动并入 Agent 工具集，快照为每个工具记录来源（显式选择或某个 skill 带入）。
- 绑定关系新增 SKILL 角色，发布前复检递归到 skill 版本及其内部工具版本；skill 停用或授权撤销时发布与调用失败关闭。
- 版本对比新增 skill 段（新增/移除/版本变更），并标注工具变化中哪些由 skill 变更引起。
- 运行时在渲染后的系统消息之后、会话历史之前注入 skill 内容；本期采用全量注入，`mode` 字段为按需加载预留。
- 控制台新增「Skill 管理」入口与详情页，Agent 配置区新增 skill 挂载与展开后工具预览。
- 明确不做：skill 目录式资源（scripts / references）与代码执行沙箱；按需加载（on_demand）的运行时实现。

## Capabilities

### New Capabilities

- `catalog/skill-registry`: Skill 逻辑身份、不可变版本、工具引用、租户授权、风险聚合、引用方查询与失败关闭规则。
- `console/skill-management`: Skill 管理入口与详情页（正文编辑、工具选择、版本与对比、注入预览、引用方），以及 Agent 配置中的 skill 挂载与展开预览。

### Modified Capabilities

- `agent/agent-release`: 版本快照固化 skill 及其工具、绑定关系新增 SKILL 角色、发布前复检递归到 skill 内部资源、版本对比包含 skill。
- `execution/agent-invocation`: 执行按快照注入 skill 内容与展开后的工具集，并在执行记录中体现本次应用的 skill。
- `console/navigation`: 侧栏「能力目录」组新增「Skill 管理」入口及其图标、权限与面包屑规则。

## Impact

- 后端 `catalog` 上下文：新增 Skill / SkillVersion / SkillGrant 表、领域校验、应用服务与 API；alembic 迁移。
- 后端 `agent` 上下文：`AgentConfigRequest` 增加 skills、快照构建与绑定推导、发布前复检、版本 diff。
- 后端 `execution` 上下文：运行时消息装配新增 skill 注入，工具索引来自展开后的工具集；trace 记录应用的 skill。
- 前端：新增 Skill 列表/详情视图与路由、导航入口、Agent 配置区 skill 选择与预览、版本对比展示。
- 兼容性：旧快照 schema 1 继续可执行；不带 skills 的配置行为不变。
