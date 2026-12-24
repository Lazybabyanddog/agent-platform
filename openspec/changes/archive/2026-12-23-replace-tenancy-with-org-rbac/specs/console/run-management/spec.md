# Spec Delta

## MODIFIED Requirements

### Requirement: 运行任务列表

视图 SHALL 列出平台内的异步运行任务，按创建时间倒序并支持分页；每个列表项至少包含运行标识、Agent、状态、耗时与创建时间，并支持按状态与 Agent 筛选。

#### Scenario: 列表展示运行任务

- **WHEN** 用户打开运行管理视图
- **THEN** 列表按时间倒序展示运行任务及其状态与耗时

#### Scenario: 按状态筛选

- **WHEN** 用户按状态筛选
- **THEN** 列表只显示匹配该状态的任务
