# Spec Delta

## MODIFIED Requirements

### Requirement: 运行任务列表

视图 SHALL 按租户列出异步运行任务，按创建时间倒序并支持分页；每个列表项至少包含运行标识、Agent、版本标识、Worker 归属、状态、耗时、Token 消耗与创建时间。

列表 SHALL 支持按状态与 Agent 筛选、按运行标识搜索、按时间范围过滤；筛选与搜索结果 MUST 由服务端判定，分页总数随之变化。

对于没有 Worker 归属（同步调用、历史运行）或没有 Token 记录（未发生模型调用）的运行，对应列 SHALL 以占位符呈现，MUST NOT 显示为 `0`。

#### Scenario: 列表展示运行任务

- **WHEN** 用户打开运行管理视图
- **THEN** 列表按时间倒序展示运行任务及其状态与耗时

#### Scenario: 按状态筛选

- **WHEN** 用户按状态筛选
- **THEN** 列表只显示匹配该状态的任务

#### Scenario: 展示 Worker 归属与 Token

- **WHEN** 列表项对应一次由异步 Worker 执行且发生过模型调用的运行
- **THEN** 该行展示执行它的 Worker 标识与本次运行的输入/输出 Token 合计

#### Scenario: 按运行标识搜索

- **WHEN** 用户输入运行标识的片段并搜索
- **THEN** 列表只显示标识匹配该片段的运行，分页总数随结果更新

#### Scenario: 按时间范围过滤

- **WHEN** 用户指定开始与结束时间
- **THEN** 列表只显示在该区间内开始的运行

#### Scenario: 归属或账本缺失

- **WHEN** 某次运行没有 Worker 归属或没有 Token 记录
- **THEN** 对应单元格显示占位符而不是 `0`
