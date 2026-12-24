# Spec Delta

## MODIFIED Requirements

### Requirement: 版本生成即固化快照

生成 Agent 版本时，系统 SHALL 把模型、Prompt、工具、Skill 的具体版本引用与参数覆盖固化进不可变快照，并计算配置摘要。Skill 的正文与其引用的工具集 MUST 一并固化进快照，使执行不依赖后续会变化的 Skill 内容。快照生成后不随被引用资源的变化而变化。

#### Scenario: 生成版本快照

- **WHEN** 开发者为绑定了一个模型、一个 Prompt 与一个工具的 Agent 生成版本
- **THEN** 系统保存包含三者确切版本信息的快照与配置摘要

#### Scenario: 挂载 Skill 生成版本

- **WHEN** 开发者为 Agent 挂载一个引用两个工具的 Skill 版本并生成版本
- **THEN** 快照包含该 Skill 的版本标识、正文与两个工具的确切版本，配置摘要涵盖这些内容

#### Scenario: 被引用资源变更不影响旧版本

- **WHEN** 关联的 Prompt 在之后生成新版本
- **THEN** 已生成的 Agent 版本快照内容与其配置摘要保持不变

#### Scenario: Skill 变更不影响旧版本

- **WHEN** 某 Skill 在 Agent 版本生成之后产生新版本
- **THEN** 该 Agent 版本的快照内容、注入文本与配置摘要均保持不变

#### Scenario: 同配置重复生成得到相同摘要

- **WHEN** 以完全相同的资源配置连续生成两个版本
- **THEN** 两个版本的配置摘要一致，版本号不同

### Requirement: 版本与资源绑定的可追溯关系

系统 SHALL 记录每个 Agent 版本对具体资源版本的绑定关系，包含资源类型与资源版本标识，以供授权校验与影响面分析查询。被 Skill 带入的工具 MUST 同样产生绑定关系，并能追溯到带入它的 Skill。

#### Scenario: 查询版本依赖

- **WHEN** 审计人员查询某 Agent 版本的绑定关系
- **THEN** 系统返回其引用的模型、Prompt 与工具的确切版本标识

#### Scenario: 查询 Skill 及其带入的工具

- **WHEN** 审计人员查询某引用了 Skill 的 Agent 版本的绑定关系
- **THEN** 系统返回该 Agent 版本对 Skill 版本的绑定，以及每个由该 Skill 带入的工具版本及其来源 Skill

### Requirement: 版本对比

系统 SHALL 支持对比同一 Agent 的两个版本，展示模型、Prompt、Skill、工具版本绑定与运行策略的差异，并标明工具变化中哪些由 Skill 变更引起。

#### Scenario: 对比两个版本

- **WHEN** 开发者选择版本 1 与版本 4 对比
- **THEN** 系统返回资源绑定与策略参数的差异结果

#### Scenario: Skill 差异

- **WHEN** 开发者对比的两个版本挂载了不同的 Skill 版本
- **THEN** 差异结果包含 Skill 的新增、移除与版本变更条目

#### Scenario: 工具变化归因

- **WHEN** 两个版本的显式工具选择相同，但其中一个版本挂载了带入新工具的 Skill
- **THEN** 工具差异中标明新增工具由哪个 Skill 带入

## ADDED Requirements

### Requirement: Skill 引用的递归复检

Agent 版本引用 Skill 时，发布前可用性复检 MUST 递归到 Skill 版本自身状态、其对当前租户的授权，以及 Skill 内部每个工具版本的可用性与授权。任一层不可用 MUST 使发布失败并给出具体不可用资源，MUST NOT 只复检顶层引用。

#### Scenario: Skill 被停用后发布

- **WHEN** 尝试发布引用了已停用 Skill 的 Agent 版本
- **THEN** 发布被拒绝，并指明该 Skill 已停用

#### Scenario: Skill 内部工具被撤销授权

- **WHEN** 尝试发布引用了某 Skill 的版本，而该 Skill 内部的工具已对当前租户撤销授权
- **THEN** 发布被拒绝，并指明具体工具与带入它的 Skill

#### Scenario: 复检通过

- **WHEN** Skill 本身可用、已授权，且其内部全部工具版本均可用并已授权
- **THEN** 发布继续执行，不在运行期对该版本产生 Skill 相关失败

### Requirement: 快照版本兼容

Agent 版本快照 SHALL 携带快照结构版本号。缺少 Skill 声明的旧快照 MUST 按「未挂载任何 Skill」执行，且其执行行为与本次变更前保持一致。

#### Scenario: 执行旧快照

- **WHEN** 执行一个结构版本为 1、不含 Skill 声明的历史 Agent 版本
- **THEN** 执行正常完成，注入内容与工具集与变更前完全一致

#### Scenario: 新快照回放

- **WHEN** 回放一个结构版本为 2、含 Skill 声明的新版本
- **THEN** 使用快照中固化的 Skill 正文与工具集，不读取 Skill 的当前版本
