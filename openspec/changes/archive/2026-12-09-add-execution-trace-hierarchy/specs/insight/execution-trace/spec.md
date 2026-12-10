# Spec Delta

## ADDED Requirements

### Requirement: Graph 节点 span 记录

系统 SHALL 记录一次执行中每个 Graph 节点的名称、开始与结束时间、耗时、重试次数、状态与输入输出摘要，并与运行标识及追踪标识关联。

#### Scenario: 节点执行被记录

- **WHEN** 一次执行经过多个 Graph 节点
- **THEN** 每个节点落一条记录，包含节点名、耗时与状态

#### Scenario: 循环节点多次执行

- **WHEN** 某节点在一次执行中被反复进入多次
- **THEN** 每次进入都留下独立记录，按顺序可区分

#### Scenario: 节点摘要脱敏

- **WHEN** 节点输入输出摘要中包含敏感字段
- **THEN** 落库与查询结果中该字段以掩码呈现

### Requirement: span 层级与树状组装

模型调用与工具调用的 span SHALL 关联到其所属的 Graph 节点，链路查询 SHALL 按层级组装成树，返回一次执行的完整拓扑。

#### Scenario: 调用归属到节点

- **WHEN** 一次模型调用发生在某个 Graph 节点内
- **THEN** 该模型调用记录可定位到所属节点

#### Scenario: 按树返回链路

- **WHEN** 运维人员查询一次执行的追踪
- **THEN** 返回结果按节点层级组织，模型与工具调用挂在对应节点下

#### Scenario: 定位最慢节点

- **WHEN** 运维人员查看一次失败运行的链路
- **THEN** 返回结果可识别最耗时的节点或调用

### Requirement: 运行指标趋势

系统 SHALL 支持按时间序列聚合查询 Token 消耗、耗时分布与成功率趋势。

#### Scenario: Token 消耗趋势

- **WHEN** 运维人员查询某 Agent 在某时间范围的 Token 消耗趋势
- **THEN** 系统返回按时间分桶的输入与输出 Token 总量

#### Scenario: 成功率趋势

- **WHEN** 运维人员查询某 Agent 的成功率趋势
- **THEN** 系统返回按时间分桶的成功率序列
