# Spec Delta

## Purpose

提供一套以最小平台改动（挂载既有 evaluation 路由与补齐权限点）部署和验收的投研分析 Demo 资产，用确定性模拟数据、本地确定性 mock LLM 与版本化 Skill/Prompt/Agent 配置展示现有 Agent Runtime 的多 MCP 编排、异步执行、广场直接对话和来源可追溯报告能力。

## ADDED Requirements

### Requirement: 确定性模拟数据服务

Demo SHALL 提供行情、公司数据、新闻资讯、研究资料、报告服务五类独立 MCP 数据服务，以确定性 fixture 响应投研查询，不依赖真实券商 API 授权或外部账户权限。每条返回数据 MUST 携带 `source`、`as_of`、`source_type` 来源元数据，并明确标识为模拟数据。

#### Scenario: 同一查询重复调用结果稳定
- **WHEN** 以相同参数连续两次调用任一数据服务工具
- **THEN** 两次返回的业务数据、来源标识与 `as_of` 完全一致

#### Scenario: 数据无真实行情授权依赖
- **WHEN** 在没有券商凭据与外部网络访问的环境下启动五个模拟服务
- **THEN** 针对演示标的 NVDA 的查询仍返回完整的模拟行情、财务、新闻和产业链数据，且 `source_type` 为模拟来源

### Requirement: MCP 契约与接入合规

Demo SHALL 以业务动作粒度定义工具，全部通过 `streamable_http` 暴露，并满足平台现有接入约束：绝对 HTTP 地址、单次调用不超过 60 秒、每次调用无会话状态、明确的 `input_schema` 与 `output_schema`。

#### Scenario: 接入点探活与批量导入成功
- **WHEN** 将五个服务登记为 `/mcp-servers` 接入点并执行 probe 与 import-tools
- **THEN** 每个接入点 verdict 为 `OK`，导入工具带远端 Schema 生成 v1 且未自动授权

#### Scenario: 无状态调用可重复
- **WHEN** 在无共享会话状态的条件下按任意顺序重复调用同一工具
- **THEN** 输出不依赖此前任何调用的参数、游标或临时文件

### Requirement: 业务终态与来源元数据契约

工具返回 SHALL 将「查询命中但无数据」表达为明确的业务终态，并声明 `returns.terminal_statuses`，使模型不把空结果当成可重试失败；返回内容中的事实条目 MUST 带有可供报告引用的来源编号。

#### Scenario: 查询无匹配结果
- **WHEN** 以 fixture 中不存在的时间区间查询历史行情
- **THEN** 工具以成功状态返回明确的无数据终态与原因，而非协议异常或超时

#### Scenario: 事实条目可引用
- **WHEN** 任一行情、财务、新闻或研报工具返回数据
- **THEN** 每条事实含唯一 `ref_id` 与 `source`、`as_of`、`url` 字段，供报告正文与来源附录对应

### Requirement: 版本化 Skill 资产

Demo SHALL 提供六个 Skill：市场行情分析、公司基本面研究、新闻舆情分析、行业产业链分析、风险识别、研究报告生成。每个 Skill MUST 具备非空的模型触发描述、不超过 16000 字符的纯文本操作步骤与输出格式约束、已授权工具版本引用，并保存为不可变版本且完成平台授权。

#### Scenario: Skill 授权后可被 Agent 挂载
- **WHEN** 六个 Skill 各自保存首个版本并完成 `/skills/{id}/grant`
- **THEN** Agent 版本可绑定这六个 Skill 版本，且注入顺序与配置顺序一致

#### Scenario: Skill 正文只承载文本与工具引用
- **WHEN** 检查任一 Skill 版本内容
- **THEN** 正文为纯文本，不含可执行脚本或附件，依赖的 MCP 工具通过工具版本引用带入

### Requirement: Prompt 变量与运行时事实

Demo SHALL 声明由调用方提供的研究变量（目标标的、研究周期、关注重点、偏好、报告标识 `report_key` 与广场直接对话输入 `question`）以及由平台注入的 `runtime_context`（`now`、`timezone`）。Prompt MUST 要求模型区分事实与推断、按来源编号引用证据，且不接受调用方伪造当前时间。

#### Scenario: 运行时事实防伪造
- **WHEN** 调用方在输入中传入与当前时间不一致的日期字段
- **THEN** 注入的当前时间与时区仍由平台生成，模板变量中的日期不改变运行时上下文消息

#### Scenario: 报告生成遵循引用约束
- **WHEN** 模型撰写报告正文
- **THEN** 每个关键财务数字与重大事件均带有工具返回的 `ref_id`，无来源支撑的判断显式标注为推断

### Requirement: 单一主 Agent 版本与发布

Demo SHALL 使用一个主 Agent 挂载全部六个 Skill 版本，不拆分子 Agent；配置与策略 MUST 落在平台现有限额内（`max_steps` 不超过 20、`timeout_s` 不超过 120、Skill 挂载数不超过 8），经发布体检后发布到 DEV 与 PROD 环境并上架 Agent 广场。

#### Scenario: 发布体检通过
- **WHEN** 对装配完成的 Agent 版本调用 readiness 检查并发布到 DEV 与 PROD，然后上架广场
- **THEN** 模型、Prompt、六个 Skill 及其引用工具全部可用，DEV/PROD 指针固定到该不可变版本，且 Agent 在广场可见

#### Scenario: 超出平台策略上限被拒绝
- **WHEN** 提交的 `policy.max_steps` 大于 20 或 `policy.timeout_s` 大于 120
- **THEN** 版本保存被平台校验拒绝，Demo 不依赖放宽平台限额

### Requirement: 异步演示任务与全链路轨迹

Demo SHALL 通过异步受理接口执行一次「英伟达（NVDA）最近市场表现、财务情况、行业竞争格局、AI 芯片产业链、近期重大新闻及未来 6–12 个月主要风险」研究任务，并返回可查询的运行状态和轨迹。

#### Scenario: 异步运行完成并记录编排证据
- **WHEN** 对 DEV 版本的 `xingcaifu-research` 发起一次异步运行并轮询至终态
- **THEN** 运行状态为 `SUCCESS`，轨迹包含多个 MCP 工具调用节点与 `applied_skills` 中的六个 Skill 版本号

#### Scenario: 控制台可回放运行
- **WHEN** 在运行详情页查看该次运行
- **THEN** 可看到输入、最终报告输出、应用 Skill 标识及工具调用耗时与状态

### Requirement: Agent 广场直接对话

Demo SHALL 支持以 `question` 变量在 Agent 广场对已上架的 PROD 版本直接提问，由本地确定性 mock LLM 按绑定工具 code 完成多轮采集与报告落盘，且报告引用的每个 `ref_id` 均来自实际工具输出。

#### Scenario: 广场直接对话返回可追溯报告
- **WHEN** 以 `env: "PROD"` 与 `input: {question}` 调用同步 invoke 接口
- **THEN** 运行返回 `SUCCESS`，`output/xingcaifu-plaza.md` 落盘，轨迹包含多个 MCP 工具调用与六个 Skill 版本，且无未绑定工具或未知变量错误

### Requirement: 来源可追溯的研究报告与验收口径

Demo SHALL 产出结构化研究报告，覆盖行情表现、财务与估值、竞争格局与 AI 芯片产业链、近期重大新闻、未来 6–12 个月风险清单、结论与来源附录；通过 `/evaluation/datasets` 与 `/evaluation/scorers` 幂等登记用例和规则评分器版本，并提供不调用 `/evaluation/runs` 的本地规则验收，核对结构完整、`ref_id` 可解析、关键指标与 fixture 一致及风险类别覆盖。

#### Scenario: 报告结构与来源核验通过
- **WHEN** 对生成的报告运行本地验收脚本
- **THEN** 必需章节齐全，正文引用的每个 `ref_id` 均存在于工具输出与来源附录，关键指标与 fixture 数值一致，风险清单覆盖估值、经营、市场、政策四类

#### Scenario: 不虚报平台未实现的能力
- **WHEN** 验收报告说明演示覆盖范围
- **THEN** 明确标注数据为模拟数据、模型为本地确定性桩、偏好由调用输入传入、评测为本地规则校验，不声称具备动态 Skill 加载、平台长期记忆或 interrupt 暂停恢复
