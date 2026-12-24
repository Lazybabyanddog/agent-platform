# Spec Delta

## MODIFIED Requirements

### Requirement: Agent 逻辑身份

系统 SHALL 维护 Agent 的逻辑身份，包含平台内全局唯一编码、名称、类型、负责人、标签与状态。逻辑身份本身不承载可执行配置。

#### Scenario: 创建 Agent

- **WHEN** 开发者提交唯一编码与名称
- **THEN** 系统创建 Agent 并返回标识，其状态为草稿

#### Scenario: 编码冲突

- **WHEN** 提交已存在的 Agent 编码
- **THEN** 系统拒绝创建并返回冲突错误

### Requirement: 引用不可用时失败关闭

当 Agent 版本引用的资源版本被停用、被删除或不再授权使用时，发布与发布后的调用 MUST 失败关闭并给出具体原因。

#### Scenario: 引用资源被撤销授权

- **WHEN** 某 Agent 版本引用的工具的授权被撤销后发起调用
- **THEN** 调用失败并返回被撤销授权的具体资源

#### Scenario: 发布引用已停用资源

- **WHEN** 尝试发布引用了已停用 Prompt 版本的 Agent 版本
- **THEN** 发布被拒绝并返回具体不可用原因

### Requirement: 发布事件通知

系统 SHALL 在发布成功时通过消息通道至少一次投递发布事件，事件包含 Agent、版本、环境与发布记录标识。重复投递不影响系统状态。

#### Scenario: 发布后产生事件

- **WHEN** 某版本成功发布到某环境
- **THEN** 系统向外投递一条可被订阅者识别为发布完成的业务事件

#### Scenario: 重复投递

- **WHEN** 同一条发布事件被投递两次
- **THEN** 订阅方再次收到事件，平台侧状态不产生重复发布记录
