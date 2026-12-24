# Agent Avatar Specification

## Purpose

管理员从项目内置的小头像图标库为 Agent 选择或清除展示头像。头像是 Agent 级的基础资料，不引入上传、运行参数或独立的发布维度。

## Requirements

### Requirement: 管理员选择内置头像

系统 SHALL 为具备 `agent:manage` 权限的管理员提供 Agent 管理中的头像配置入口，列出同一套内置图标和图标名称，允许从当前库选择或清除头像。保存成功 SHALL 回显所选图标并回写 Agent 管理列表；取消编辑 MUST NOT 改变原头像。配置 MUST NOT 修改 Agent 名称、描述、标签、版本、发布、上架或可见范围。

#### Scenario: 选择图标后刷新仍保留

- **WHEN** 管理员为已有 Agent 选择内置图标并保存，随后刷新 Agent 管理页面
- **THEN** 该 Agent 仍显示所选图标，再次打开选择器时当前图标为已选状态

#### Scenario: 清除头像退回占位

- **WHEN** 管理员清空一个已配置头像的 Agent 的头像并保存
- **THEN** 管理列表和后续广场响应均恢复为无头像，不保存任意自定义图片地址

#### Scenario: 取消配置不保存草稿

- **WHEN** 管理员在头像选择器中切换图标后取消
- **THEN** 不调用保存接口，原头像保持不变

#### Scenario: 普通成员只能查看

- **WHEN** 仅具备 `agent:read` 的用户访问 Agent 管理
- **THEN** 其看不到头像配置入口；在界面上设置图标不代替服务端权限校验

### Requirement: 头像标识与兼容口径

系统 SHALL 仅在 Agent 资料中存储受支持的内置图标标识，空值 SHALL 表示不指定头像；未配置的历史或新建 Agent MUST 继续可读取并展示通用占位，选择或清除头像 MUST NOT 改变其运行或发布状态。读取头像 MUST NOT 依赖外部图片服务或模型可调用性。

#### Scenario: 历史 Agent 尚无头像

- **WHEN** 既有 Agent 在升级后未配置头像，并被符合条件的成员查看
- **THEN** 广场仍展示该 Agent，头像位置为通用占位而非管理员设置错误

#### Scenario: 前后端认识不同的图标库版本

- **WHEN** 响应携带当前前端内置库尚不支持的未知标识，或标识为空
- **THEN** 前端退回通用占位，不回显原始标识，不请求任意外部图片地址

#### Scenario: Agent 没有 PROD 发布

- **WHEN** 管理员为只存在草稿或只在其它环境发布的 Agent 配置头像
- **THEN** 头像可以保存，但不会使该 Agent 出现在广场或变成已上架

### Requirement: 服务端维护头像配置权限

头像更新 SHALL 要求 `agent:manage`，仅具备 `agent:read` 的成员 MUST 被拒绝修改。无效标识与不存在的 Agent MUST 被拒绝并返回可读错误，不能留下部分更新。

#### Scenario: 直接写入头像需要管理权限

- **WHEN** 具备 `agent:read` 但不具备 `agent:manage` 的成员提交头像配置或清空请求
- **THEN** 服务端拒绝请求，Agent 的原头像保持不变

#### Scenario: 无效图标不落库

- **WHEN** 管理员提交服务端支持的库中不存在的图标标识
- **THEN** 服务端拒绝该配置，Agent 的其它资料和原头像保持不变

### Requirement: 头像与 Agent 响应契约

Agent 与广场响应 SHALL 以可空字段 `avatar_key` 返回内置图标标识，头像更新接口 MUST 只修改该标识，不要求同时保存版本或重新发布。头像键和标识不表达 Agent 环境、版本或所属人。

#### Scenario: 直接写入头像需要管理权限

- **WHEN** 具备 `agent:read` 但不具备 `agent:manage` 的成员提交头像配置或清空请求
- **THEN** 服务端拒绝请求，Agent 的原头像保持不变

#### Scenario: 无效图标不落库

- **WHEN** 管理员提交服务端支持的库中不存在的图标标识
- **THEN** 服务端拒绝该配置，Agent 的其它资料和原头像保持不变

### Requirement: 头像随 Agent 广场查询传递

广场返回的 Agent 响应 SHALL 包含头像标识，供小头像组件渲染。管理员头像更新 SHALL 在头像标识保存后于下一次成功查询时体现，不要求重新发布 PROD 或刷新已有发布记录。头像更新 MUST NOT 改变既有上架状态、可见范围过滤和收录数量。

#### Scenario: 仅管理员更改头像即可更新广场

- **WHEN** 管理员给一个 PROD 已发布、已上架且在成员可见范围内的 Agent 更换头像，成员重新打开广场或刷新列表
- **THEN** 成员看到新头像，原有效发布版本号不变，成员是否看到该条目与更换前相同
