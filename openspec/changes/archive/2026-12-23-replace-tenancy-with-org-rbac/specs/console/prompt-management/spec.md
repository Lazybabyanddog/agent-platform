# Spec Delta

## MODIFIED Requirements

### Requirement: Prompt 管理入口与列表

控制台 SHALL 为具备 `PROMPT_READ` 的用户提供「Prompt 管理」入口，列表展示每个 Prompt 的 `code`、名称、描述与状态（`ACTIVE` / `ARCHIVED`）。列表 SHALL 支持按 `code` 或名称进行本地过滤，无需逐次请求服务端。列表为空时 SHALL 展示空状态与「新建」引导，而不是空白页面。

#### Scenario: 进入列表

- **WHEN** 具备 `PROMPT_READ` 的用户打开 Prompt 管理
- **THEN** 系统展示平台内全部 Prompt 的 code、名称、描述与状态

#### Scenario: 按关键字过滤

- **WHEN** 用户在列表搜索框输入 `code` 或名称的片段
- **THEN** 列表即时收敛为匹配项，清空输入后恢复全部

#### Scenario: 无数据

- **WHEN** 平台还没有任何 Prompt
- **THEN** 列表展示空状态与新建入口，不显示报错

### Requirement: 新建 Prompt

新建 SHALL 只采集 `code`、名称与描述三项，创建成功后进入该 Prompt 的详情页继续填写模板。`code` SHALL 在前端按后端规则（1~64 位，允许字母数字与 `_.-`）做前置校验；后端返回冲突时 SHALL 在表单上以字段级提示呈现，不丢失已填内容。缺少 `PROMPT_MANAGE` 的用户 SHALL NOT 看到新建入口。

#### Scenario: 创建成功

- **WHEN** 用户填写合法的 `code`、名称与描述并提交
- **THEN** 系统创建 Prompt 并跳转到它的详情页

#### Scenario: code 冲突

- **WHEN** 提交的 `code` 已存在
- **THEN** 界面在 `code` 字段上提示冲突，其余输入保持不变

#### Scenario: 只读用户

- **WHEN** 用户没有 `PROMPT_MANAGE` 权限
- **THEN** 新建入口不可见，直接访问新建地址也不会提交写请求
