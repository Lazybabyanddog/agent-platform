# Spec Delta

## MODIFIED Requirements

### Requirement: 菜单分组与顺序

侧栏菜单 SHALL 由固定的入口集合构成，并按语义分为五组，组标题可见：

- **工作台**：工作台、Agent 广场
- **能力目录**：Agent 管理、Prompt 管理、工具管理、Skill 管理、模型配置、凭据管理
- **运行**：运行管理、Worker 管理、发布与回滚、调试台
- **可观测性**：监控中心
- **系统管理**：用户管理、部门管理、角色管理

分组内顺序 SHALL 与上述列举顺序一致，且不随权限过滤结果重排。分组 SHALL NOT 改变入口的路由目标或跳转行为。原「Agent 列表」入口 SHALL 更名为「Agent 管理」，路由仍为 `/agents`，职责收敛为定义、修改、发布、上下架与可见范围配置；新增「Agent 广场」入口，路由为 `/plaza`，需要 `agent:read` 权限。

#### Scenario: 全权限用户看到完整分组

- **WHEN** 具备全部菜单权限的用户登录后进入控制台
- **THEN** 侧栏显示"工作台""能力目录""运行""可观测性""系统管理"五个组标题，分别下辖 2、6、4、1、3 个入口，顺序与规定一致

#### Scenario: 仅具备 agent:read 的用户看到广场与管理入口

- **WHEN** 用户仅具备 `agent:read`
- **THEN** 侧栏显示"Agent 广场"与"Agent 管理"，"工作台"组保留"Agent 广场"，"能力目录"保留"Agent 管理"，其余按权限过滤

#### Scenario: 无 agent:read 时广场与管理入口都不显示

- **WHEN** 用户不具备 `agent:read`
- **THEN** 侧栏不显示"Agent 广场"与"Agent 管理"，"工作台"组若因此无入口则显示"工作台"单入口

#### Scenario: 分组随权限收缩但顺序不变

- **WHEN** 用户具备 `run:read` 但缺少 `agent:read`、`model:read`、`secret:manage`、`agent:invoke` 及系统管理权限
- **THEN** 侧栏仍显示存在的组标题，"工作台"保留"工作台"但不含"Agent 广场"，"能力目录"只剩无需权限门槛的"Prompt 管理"和"工具管理"，"运行"只剩"运行管理"与"发布与回滚"，"可观测性"保留"监控中心"，"系统管理"整组隐藏，各保留项之间的相对顺序与全权限时相同

#### Scenario: 无权限门槛的入口对所有登录用户可见

- **WHEN** 用户不具备任何业务权限
- **THEN** "Prompt 管理"与"工具管理"仍然显示，其分组与顺序与其他入口保持一致

#### Scenario: 系统管理入口按权限点显示

- **WHEN** 用户具备 `role:manage` 但缺少 `user:manage` 与 `department:manage`
- **THEN** "系统管理"分组只显示"角色管理"，"用户管理"与"部门管理"及其图标不出现

#### Scenario: 空组不留下孤立标题

- **WHEN** 某个组内的所有入口都因权限不可见
- **THEN** 该组的组标题不显示，不出现只有标题没有入口的空分组

#### Scenario: 缺少运行读取权限时观测入口一并隐藏

- **WHEN** 用户不具备 `run:read`
- **THEN** "工作台""运行管理""可观测性"下的"监控中心"均不显示，"可观测性"组标题随之消失

## MODIFIED Requirements

### Requirement: 广场入口的图标与高亮

侧栏「Agent 广场」与「Agent 管理」SHALL 使用彼此不同、且与其它入口不同的单色语义图标；访问 `/plaza` 时 SHALL 高亮「Agent 广场」，其顶栏面包屑图标 SHALL 与侧栏「Agent 广场」图标一致。

#### Scenario: 面包屑与侧栏图标一致

- **WHEN** 用户停留在「Agent 广场」页面
- **THEN** 顶栏面包屑在标题前展示与侧栏「Agent 广场」相同形状的图标

#### Scenario: 访问广场时高亮正确入口

- **WHEN** 用户从「Agent 管理」跳到「Agent 广场」
- **THEN** 侧栏高亮项从「Agent 管理」切换到「Agent 广场」

#### Scenario: 页面切换时同步更新

- **WHEN** 用户从「Agent 广场」切换到另一个一级页面
- **THEN** 顶栏面包屑的图标随标题一同切换到对应页面的图标，不残留「Agent 广场」图标
