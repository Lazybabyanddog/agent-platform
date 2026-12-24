# Spec Delta

## ADDED Requirements

### Requirement: 发布变化对广场状态的影响

Agent 的 PROD 发布指针变化（发布新版本、回滚到历史发布记录）SHALL 使广场卡片展示的版本号与最近发布时间随之更新，且 MUST NOT 改变已上架/已下架状态。PROD 指针被清空或环境不再有生效发布时，广场 SHALL 立即停止收录该 Agent；重新在 PROD 发布后，若仍处于上架状态则恢复收录。

#### Scenario: 回滚后广场卡片版本回退

- **WHEN** 管理员把一个已上架的 Agent 的 PROD 指针从 v3 回滚到 v1
- **THEN** 广场卡片仍展示该 Agent，版本号变为 v1

#### Scenario: 发布新版本后版本号前进

- **WHEN** 管理员把已上架 Agent 的 PROD 指针从 v2 更新到 v4
- **THEN** 广场卡片版本号变为 v4，上架状态保持为已上架

#### Scenario: 上架状态与发布记录互相独立

- **WHEN** 管理员对一个已上架 Agent 执行发布或回滚
- **THEN** 上架状态不变，发布记录与指针的既有语义不变
