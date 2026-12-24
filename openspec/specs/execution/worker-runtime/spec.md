# Worker Runtime Specification

## Purpose

让承载 Agent 执行的 Worker 池可被注册、观测与管理——心跳、动态加载、负载与资源使用情况。

## Requirements

### Requirement: Worker 注册与心跳

每个 Worker 实例 SHALL 以唯一标识注册并周期上报心跳；超过阈值未上报心跳的 Worker SHALL 被判定为离线。

#### Scenario: Worker 上线可见

- **WHEN** 一个 Worker 启动并上报首次心跳
- **THEN** 系统记录该 Worker 为在线，并暴露其唯一标识与主机名

#### Scenario: 心跳超时判定离线

- **WHEN** 一个 Worker 超过阈值未上报心跳
- **THEN** 系统将其标记为离线

### Requirement: 动态加载 Agent 发布

Worker SHALL 按任务携带的 Agent 与发布标识加载对应执行图，并在本地缓存复用以避免重复构建；同一发布标识可复用，单次执行的状态必须隔离。

#### Scenario: 按发布加载

- **WHEN** Worker 领取一个指向特定发布的任务
- **THEN** 它加载该发布快照对应的执行图，而不是其他发布

#### Scenario: 缓存复用与状态隔离

- **WHEN** 同一发布的多个任务在同一个 Worker 上先后执行
- **THEN** 执行图被复用，但每个任务的执行状态互不影响

### Requirement: Worker 实例清单查询与访问边界

系统 SHALL 提供一次查询返回 Worker 实例清单与池级汇总（实例总数、在线数、执行中任务合计、离线数）的能力，供运维查看容量与健康状况。查询 SHALL 仅对具备 `worker:manage` 权限点的调用方开放；其他调用方 MUST 收到无权响应，且响应 MUST NOT 包含任何实例明细或汇总数字。资源采样值不可用时，查询 SHALL 以缺失值表达，不得解释为 0。

#### Scenario: 具备权限点查询实例清单

- **WHEN** 具备 `worker:manage` 权限点的用户请求 Worker 实例清单
- **THEN** 返回全部已注册实例及其状态、并发占用、资源采样与最近心跳时间，并附池级汇总

#### Scenario: 缺少权限点被拒绝

- **WHEN** 不具备 `worker:manage` 权限点的用户请求同一接口
- **THEN** 收到禁止访问的错误响应，不返回任何实例数据

#### Scenario: 资源采样缺失

- **WHEN** 某个实例上报时没有可用的 CPU 或内存采样
- **THEN** 该字段以空值返回，其余字段正常返回

#### Scenario: 超过心跳阈值的实例

- **WHEN** 一个实例超过判定阈值未上报心跳
- **THEN** 它以离线状态出现在清单中，并计入池级汇总的离线数

### Requirement: Worker 负载与资源指标

系统 SHALL 暴露每个 Worker 的当前执行任务数、最大并发能力与资源使用情况，供容量判断与调度参考。

#### Scenario: 查看 Worker 负载

- **WHEN** 运维人员查询 Worker 列表
- **THEN** 每个 Worker 显示当前执行数、最大并发与资源使用情况
