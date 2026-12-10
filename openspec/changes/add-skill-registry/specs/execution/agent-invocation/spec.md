# Spec Delta

## ADDED Requirements

### Requirement: Skill 内容注入

当执行使用的版本快照声明了 Skill 时，系统 SHALL 在渲染后的系统消息之后、会话历史之前注入 Skill 内容，注入顺序 MUST 与 Agent 版本中记录的挂载顺序一致。注入内容 MUST 完全来自快照，MUST NOT 在运行时读取 Skill 的当前版本。系统提示词与 Skill 内容 MUST 每轮重新生成，MUST NOT 在会话上下文中重复累积。

#### Scenario: 单 Skill 注入

- **WHEN** 执行一个挂载了一个 Skill 的版本
- **THEN** 模型收到的消息序列在系统消息之后包含该 Skill 的内容，且该内容与快照记录一致

#### Scenario: 多 Skill 顺序

- **WHEN** 版本按 A、B 顺序挂载了两个 Skill
- **THEN** 注入顺序为先 A 后 B，与挂载顺序一致

#### Scenario: 多轮不累积

- **WHEN** 同一会话连续执行三轮
- **THEN** 每轮只包含本轮渲染的一份 Skill 内容，历史中不出现重复注入

#### Scenario: 未挂载 Skill

- **WHEN** 执行一个未挂载任何 Skill 的版本
- **THEN** 消息序列与未引入 Skill 前一致，不产生空的注入块

### Requirement: Skill 工具集的执行期可见性

执行期模型可见的工具 SHALL 为快照中显式选择的工具与 Skill 带入的工具的并集，两者的契约、授权与风险约束完全一致。模型请求调用任一不在该并集中的工具时 MUST 被拒绝并记录为越界调用。Skill 带入的工具 MUST 与其他工具一样接受服务端二次授权与高风险拦截。

#### Scenario: 模型调用 Skill 带入的工具

- **WHEN** 模型在推理中选择了某个由 Skill 带入且已授权的工具
- **THEN** 系统按该工具版本的契约执行调用并记录，来源为对应 Skill

#### Scenario: 越界工具

- **WHEN** 模型请求调用一个既不在显式选择中、也不由任何已挂载 Skill 带入的工具
- **THEN** 系统拒绝该次调用并记录为越界，不发起任何外部请求

#### Scenario: Skill 带入的高风险工具未放行

- **WHEN** 模型请求调用由 Skill 带入的高风险工具且未显式放行
- **THEN** 系统在发起请求之前拒绝，并记录为高风险拦截

#### Scenario: Skill 带入的工具被撤销授权

- **WHEN** 执行过程中模型调用某个由 Skill 带入的工具，而该工具对当前租户的授权已被撤销
- **THEN** 系统拒绝该次调用并记录为权限失败，执行按失败或降级策略继续

### Requirement: 执行记录中的应用 Skill

每次执行 SHALL 在执行记录中保存本次实际应用的 Skill 标识与版本号，供运行解剖与问题归因查询。该记录 MUST NOT 保存可由版本快照还原的完整正文。

#### Scenario: 记录应用 Skill

- **WHEN** 一次执行使用了挂载两个 Skill 的版本
- **THEN** 该次执行的记录中可查到这两个 Skill 的编码与版本号

#### Scenario: 未使用 Skill 的执行

- **WHEN** 一次执行使用的版本未挂载任何 Skill
- **THEN** 执行记录中的应用 Skill 为空，且不影响该记录的其他字段
