# Skill Registry Specification

## Purpose

把「使用说明 + 工具集」打包成带版本、带授权、可被多个 Agent 复用的能力单元，使 Agent 只引用一个 Skill 版本即可获得同一套受管能力，并让这套能力的风险、授权与引用关系始终可审计、可追溯。

## Requirements

### Requirement: Skill 注册

系统 SHALL 维护 Skill 的逻辑身份，包含租户内唯一编码、名称、面向模型的触发描述、负责人、标签与状态。触发描述必填且不得为空，因为模型只能依据它判断何时应当使用该 Skill。逻辑身份本身 MUST NOT 承载可执行内容。

#### Scenario: 创建 Skill

- **WHEN** 开发者在本租户提交唯一编码、名称与触发描述
- **THEN** 系统创建 Skill 并返回标识，其状态为草稿，且尚无任何版本

#### Scenario: 缺少触发描述

- **WHEN** 提交的 Skill 未提供触发描述或仅含空白
- **THEN** 系统拒绝保存，并指明缺失字段

#### Scenario: 编码冲突

- **WHEN** 同一租户提交已存在的 Skill 编码
- **THEN** 系统拒绝创建并返回冲突错误

### Requirement: Skill 版本不可变

Skill 的正文、引用工具版本或加载模式发生变更时，系统 SHALL 生成新版本，并计算配置摘要。已生成的版本 MUST NOT 被原地修改，引用旧版本的 Agent 版本 MUST 继续看到旧内容。

#### Scenario: 修改正文生成新版本

- **WHEN** 开发者修改某个 Skill 的正文后保存
- **THEN** 系统创建版本号加一的版本，旧版本内容与其配置摘要保持不变

#### Scenario: 同配置重复保存

- **WHEN** 以与最新版本完全相同的正文、工具引用与加载模式再次保存
- **THEN** 系统拒绝保存并提示与最新版本无差异，不创建新版本

#### Scenario: 旧版本仍可读取

- **WHEN** 开发者查询一个已被新版本取代的 Skill 版本
- **THEN** 系统返回该版本的完整正文与工具引用

### Requirement: 工具引用的解析与冲突校验

Skill 版本 SHALL 以工具版本为粒度声明引用。保存时系统 MUST 校验每个被引用工具版本存在、属于本租户可见范围且已授权给本租户；任一引用不满足时 MUST 拒绝保存并指明具体工具。同一工具的不同版本 MUST NOT 同时出现在一个 Skill 版本中。单个 Skill 版本引用的工具数量 SHALL 有上限。

#### Scenario: 引用已授权工具

- **WHEN** 开发者选择本租户已授权的两个工具版本并保存
- **THEN** 系统保存版本，并在版本中记录这两个工具版本的确切标识

#### Scenario: 引用未授权工具

- **WHEN** 提交的工具版本未授权给本租户
- **THEN** 系统拒绝保存，并指明是哪个工具

#### Scenario: 同一工具多版本

- **WHEN** 同一工具的 v1 与 v2 同时被选中
- **THEN** 系统拒绝保存，并提示每个工具只能选择一个版本

#### Scenario: 引用已停用工具

- **WHEN** 提交的工具版本所属工具已被停用
- **THEN** 系统拒绝保存，并指明该工具当前不可用

#### Scenario: 引用数量超限

- **WHEN** 提交的工具引用数量超过平台上限
- **THEN** 系统拒绝保存，并返回允许的数量范围

### Requirement: 正文约束

Skill 版本的正文 SHALL 为纯文本，长度 MUST 落在平台允许区间内。平台 SHALL NOT 接受脚本、可执行附件或外部目录式资源作为 Skill 版本内容。

#### Scenario: 正文合法

- **WHEN** 开发者提交一段落在长度区间内的文本正文
- **THEN** 系统保存该正文

#### Scenario: 正文为空或超长

- **WHEN** 提交的正文为空或超过长度上限
- **THEN** 系统拒绝保存，并指明正文的允许长度

#### Scenario: 提交脚本或附件

- **WHEN** 提交内容声明了脚本文件或二进制附件
- **THEN** 系统拒绝保存，并说明平台不托管 Skill 的可执行资源

### Requirement: 加载模式声明

Skill 版本 SHALL 声明加载模式。平台本期 SHALL 仅接受全量加载模式；声明其他模式 MUST 被拒绝，避免作者以为按需加载已生效。

#### Scenario: 声明全量加载

- **WHEN** 开发者以全量加载模式保存 Skill 版本
- **THEN** 系统接受该声明，并在版本详情中呈现

#### Scenario: 声明未支持的模式

- **WHEN** 开发者声明的加载模式不属于平台已支持的模式
- **THEN** 系统拒绝保存，并列出当前支持的模式

### Requirement: 风险等级聚合

Skill 版本 SHALL 呈现聚合风险等级，取值为其所引用工具版本风险等级中的最高者。未引用任何工具的 Skill 版本按只读处理。聚合风险 MUST 随版本固化，不随后续工具风险变更而改变。

#### Scenario: 含高风险工具

- **WHEN** 某 Skill 版本引用了一个高风险工具与两个只读工具
- **THEN** 该版本呈现为高风险

#### Scenario: 不含工具

- **WHEN** 某 Skill 版本未引用任何工具
- **THEN** 该版本呈现为只读

### Requirement: 租户授权

Skill SHALL 支持授权给指定租户。未获授权的租户 MUST NOT 引用该 Skill；授权撤销后，新的引用与新的调用 MUST 被拒绝。

#### Scenario: 未授权租户引用

- **WHEN** 某租户尝试在其 Agent 版本中引用未授权给本租户的 Skill 版本
- **THEN** 系统拒绝保存该配置，并指明未授权的 Skill

#### Scenario: 授权撤销后调用

- **WHEN** 某 Skill 对某租户的授权被撤销后该租户的 Agent 发起调用
- **THEN** 调用失败关闭，并返回被撤销授权的具体 Skill

### Requirement: 引用方查询

系统 SHALL 支持查询某个 Skill 版本的引用方，至少返回引用它的 Agent 版本与这些版本在哪些环境处于发布状态，用于变更前的影响面判断。

#### Scenario: 查询引用方

- **WHEN** 开发者打开某 Skill 版本的引用方视图
- **THEN** 系统返回引用该版本的 Agent 版本列表，并标明哪些环境的发布指针指向它们

#### Scenario: 无引用方

- **WHEN** 某 Skill 版本尚未被任何 Agent 版本引用
- **THEN** 系统返回空列表，而不是错误

### Requirement: 停用与失败关闭

Skill SHALL 支持停用。停用后 MUST NOT 被新的 Agent 版本引用；引用已停用 Skill 的版本在发布与调用时 MUST 失败关闭并给出具体原因，MUST NOT 静默降级为不带该 Skill 执行。

#### Scenario: 停用后引用被拒

- **WHEN** 某 Skill 停用后开发者尝试在 Agent 版本中引用它
- **THEN** 配置保存被拒绝并指明该 Skill 已停用

#### Scenario: 已发布版本调用失败关闭

- **WHEN** 引用某 Skill 的 Agent 版本已发布后该 Skill 被停用
- **THEN** 后续调用失败并返回该 Skill 已停用，而不是忽略该 Skill 继续执行

#### Scenario: 停用前提示影响面

- **WHEN** 开发者对一个被已发布版本引用的 Skill 执行停用
- **THEN** 系统返回受影响的环境与 Agent 版本，供其确认后再停用
