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

Worker SHALL 按任务携带的租户、Agent 与发布标识加载对应执行图，并在本地缓存复用以避免重复构建；同一发布标识可复用，单次执行的状态必须隔离。

#### Scenario: 按发布加载

- **WHEN** Worker 领取一个指向特定发布的任务
- **THEN** 它加载该发布快照对应的执行图，而不是其他发布

#### Scenario: 缓存复用与状态隔离

- **WHEN** 同一发布的多个任务在同一个 Worker 上先后执行
- **THEN** 执行图被复用，但每个任务的执行状态互不影响

### Requirement: Worker 负载与资源指标

系统 SHALL 暴露每个 Worker 的当前执行任务数、最大并发能力与资源使用情况，供容量判断与调度参考。

#### Scenario: 查看 Worker 负载

- **WHEN** 运维人员查询 Worker 列表
- **THEN** 每个 Worker 显示当前执行数、最大并发与资源使用情况
