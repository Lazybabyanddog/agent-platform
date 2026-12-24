# Agent Plaza Specification

## Purpose

让内部同事能在一个独立的「Agent 广场」里发现并使用已发布的可试用 Agent：广场只收录当前 PROD 已发布且已上架的 Agent，以卡片呈现，并支持按账号配置可见范围；上架/下架是独立于运行状态的展示与授权维度。

## Requirements

### Requirement: 广场收录口径

广场 SHALL 只收录同时满足以下条件的 Agent：未删除、当前 `PROD` 环境有生效发布指针、且处于上架状态。收录与否 MUST 由 PROD 发布指针与上架状态共同决定，MUST NOT 以 `AgentStatus`（`ACTIVE/INACTIVE/DRAFT/ARCHIVED`）或其它环境的发布指针作为收录条件。

#### Scenario: PROD 已发布且已上架则收录

- **WHEN** 某 Agent 已上架，且其 PROD 指针指向一条发布记录
- **THEN** 广场列表包含该 Agent，即使卡片不再展示版本号

#### Scenario: PROD 已发布但未上架不收录

- **WHEN** 某 Agent 的 PROD 指针存在但处于下架状态
- **THEN** 广场列表不包含该 Agent

#### Scenario: 已上架但 PROD 未发布不收录

- **WHEN** 某 Agent 已上架，但只有 DEV 或 TEST 的发布指针、PROD 指针为 null
- **THEN** 广场列表不包含该 Agent

#### Scenario: 停用状态的 Agent 不因上架而收录

- **WHEN** 某 Agent 的 PROD 指针存在且已上架，但其 `status` 被改为 `INACTIVE`
- **THEN** 广场列表不包含该 Agent，停用本身不改动上架状态

### Requirement: 上架与下架状态

系统 SHALL 为每个 Agent 维护独立于 `AgentStatus` 的上架/下架状态。上架/下架 MUST NOT 修改 Agent 的 `status`、发布记录、发布指针或运行行为，也 MUST NOT 触发发布事件。上架/下架的唯一效果是决定该 Agent 是否可进入广场以及是否允许被配置可见范围。上架前 MUST 校验该 Agent 当前 PROD 有生效发布，否则拒绝上架。

#### Scenario: 上架不改变运行状态

- **WHEN** 管理员把一个 PROD 已发布的 Agent 置为上架
- **THEN** 该 Agent 的 `status` 与 PROD 指针保持不变，且不产生新的发布记录

#### Scenario: 下架不阻断调用

- **WHEN** 管理员把一个已上架的 Agent 置为下架
- **THEN** 广场不再收录它，但已发布的 Agent 仍可被现有调用路径正常调用

#### Scenario: 无 PROD 发布时上架被拒绝

- **WHEN** 管理员尝试上架一个 PROD 尚未发布（PROD 指针为 null）的 Agent
- **THEN** 系统拒绝上架并返回可读原因，不改变其上架状态

### Requirement: 广场卡片展示

广场 SHALL 以多列卡片展示每个收录的 Agent。卡片以小型方形头像搭配完整名称，下面只展示描述和最近发布时间，不再把环境名、当前版本、所属人、标签或内部编码作为展示字段。未配置头像时 SHALL 显示通用占位，有描述时最多两行，空描述不显示「暂无简介」或显眼的空标签栏。卡片 SHALL 让整卡易点击、能用键盘触发，并用可见文字或等价可访问名称表明可以进入对话。

#### Scenario: 卡片以头像和基础资料为主

- **WHEN** 成员查看一个已发布、已上架并为它选择过内置头像的 Agent
- **THEN** 卡片同时显示小头像、名称、描述和发布时间，没有环境、当前版本号、所属人、标签或内部编码

#### Scenario: 小头像保持可读性

- **WHEN** 成员在桌面窄列或手机宽度下查看带较长名称和描述的 Agent，且有头像
- **THEN** 卡片保持小头像与名称并排，描述最多两行，完整名称可辨识，底部时间与进入对话的入口不互相遮挡

#### Scenario: 无头像或无描述仍可进入对话

- **WHEN** 成员查看尚无头像且简介为空的上架 Agent，并点击卡片或用键盘触发
- **THEN** 卡片显示通用占位和名称，只展示正常的发布时间；系统以该 Agent 与 PROD 环境打开对话界面，无需再次选择 Agent 或环境

### Requirement: 按账号配置可见范围

系统 SHALL 支持按账号（用户/角色/部门）配置某个已上架 Agent 在广场的可见范围。配置仅作用于广场查询，MUST NOT 作用于 Agent 管理列表、发布、调用或运行记录。未配置可见范围时 SHALL 默认对所有具备 `agent:read` 的登录成员可见；已配置时 SHALL 只对命中配置的主体可见。下架期间可见范围配置 MUST 保留；重新上架后继续生效。

#### Scenario: 未配置时对成员可见

- **WHEN** 某 Agent 已上架且未配置任何可见范围，普通成员打开广场
- **THEN** 广场列表包含该 Agent

#### Scenario: 配置可见范围后对范围外成员隐藏

- **WHEN** 管理员把某已上架 Agent 的可见范围配置为仅角色 A，成员 B 不具备角色 A
- **THEN** 成员 B 的广场列表不包含该 Agent，而其 Agent 管理列表与调用能力不受影响

#### Scenario: 下架期间可见配置保留

- **WHEN** 管理员把已配置可见范围的 Agent 下架，随后重新上架
- **THEN** 重新上架后原有可见范围配置仍然生效

### Requirement: 广场入口与可见性

广场 SHALL 作为独立的侧栏菜单入口存在，路径为 `/plaza`，标题为「Agent 广场」，需要 `agent:read` 权限。该菜单 SHALL 对具备 `agent:read` 的成员可见，与是否具备 `agent:manage` 无关。广场列表查询本身 SHALL 再次校验 `agent:read` 与可见范围，不可依赖前端隐藏作为安全边界。

#### Scenario: 普通成员能看到广场入口

- **WHEN** 一个只具备 `agent:read` 与 `agent:invoke` 的成员登录控制台
- **THEN** 侧栏出现「Agent 广场」入口并可访问 `/plaza`

#### Scenario: 无 agent:read 时入口隐藏

- **WHEN** 用户不具备 `agent:read`
- **THEN** 侧栏不显示「Agent 广场」，直接访问 `/plaza` 返回无权访问

#### Scenario: 直接请求广场接口同样受限

- **WHEN** 不具备 `agent:read` 的用户调用广场列表接口
- **THEN** 服务端拒绝请求且不返回任何 Agent 信息
