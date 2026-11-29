# Tasks

## 1. 路由与入口

- [x] 1.1 新增路由 `/agents/:agentId/invoke`（name `agent-invoke`，`meta.permission: 'agent:invoke'`，懒加载 `InvocationConsoleView.vue`）；验证：`npm run typecheck` 通过，直接访问该地址能渲染视图，无权限时跳转 `/forbidden`
- [x] 1.2 在 `AgentListView` 的行操作中增加「试调」入口；验证：点击后进入该 Agent 的试调页，URL 携带正确的 `agentId`
- [x] 1.3 在 `AgentDetailView` 头部增加「试调」入口；验证：从详情页进入后能正常解析 Agent，浏览器返回回到详情页

## 2. 环境与发布版本解析

- [x] 2.1 进入页面时并行加载 `getAgent` 与 `getPointer(agentId, env)`，展示版本号、发布记录标识与 `config_hash`；验证：对一个已在 DEV 发布的 Agent，页面显示的数字与发布页一致
- [x] 2.2 处理未发布环境：`getPointer` 返回 404 时展示「该环境未发布」，禁用调用按钮并提供跳转 `/releases` 的入口；验证：把环境切到从未发布的 TEST，按钮不可用且提示出现
- [x] 2.3 切换环境时重新解析版本，同时按变量名保留已填输入；验证：DEV 填好 `city` 后切到已发布 v1 的 PROD，`city` 内容保留、版本号变为 v1

## 3. 输入表单

- [x] 3.1 从 `getAgentVersion(version_id)` 的 `snapshot.prompt.variables` 提取变量声明，用窄类型守卫兜住 `snapshot` 是 `unknown` 的情况；验证：声明了两个变量的版本渲染出两个输入项，`snapshot` 缺 `prompt.variables` 时显示「该版本未声明输入」且页面不报错
- [x] 3.2 新增 `VariableForm.vue`，逐项渲染名称、类型、是否必填、默认值与描述；验证：必填项带必填标记，默认值在首次渲染时已填入
- [x] 3.3 前端校验必填与类型（沿用 `AgentPreviewPanel` 的 `coerce` 规则）；验证：清空必填项后点击调用，字段就地标红，DevTools Network 中没有 invoke 请求
- [x] 3.4 把服务端 422 的字段错误映射到对应输入项；验证：绕过前端校验提交类型不符的值，错误定位到具体字段，且运行列表数量不增加

## 4. 发起调用与结果呈现

- [x] 4.1 调用 `invokeAgent(agentId, { env, input })`，请求体不得包含 `model_id`、`prompt_version_id`、`tool_version_ids`；验证：Network 面板检查请求体字段
- [x] 4.2 渲染成功结果：输出正文、`steps`/`tokens`、版本号、`config_hash`、`run_id`、`trace_id`；验证：用已知输入的 Agent 调用一次，字段值与响应体一致
- [x] 4.3 渲染失败结果：失败分类与可读原因，并保留 `run_id` 供打开解剖；验证：触发一次工具失败或预算超限，页面显示分类且能继续查看该次运行
- [x] 4.4 调用进行中禁用重复提交；验证：连续快速点击只产生一条运行记录

## 5. 轨迹解剖

- [x] 5.1 新增 `TraceTimeline.vue`，把 `getRunTrace` 返回的 `LLM_CALL` 与 `TOOL_CALL` 按 `started_at` 顺序合并展示；验证：一次「模型 → 工具 → 模型」的执行显示三条且顺序一致
- [x] 5.2 模型调用条目展示模型标识、耗时、输入/输出 Token 与 `summary.tool_count`；验证：绑定工具的版本显示携带 1 个工具卡，未绑定工具的版本显示 0（而非空白）
- [x] 5.3 工具调用条目展示工具编码、参数摘要、响应摘要、状态、错误码与耗时；验证：与接口返回的 `summary`、`error_code`、`latency_ms` 逐项核对一致
- [x] 5.4 依据 `slowest_span_id` 高亮最慢步骤并显示 `slowest_latency_ms`；验证：接口给出的最慢 span 在界面上被标记，耗时不小于其他条目
- [x] 5.5 支持展开查看 `content.request` / `content.response`；`content` 为 `null` 时隐藏正文入口、只显示摘要与长度；验证：用无正文权限的账号打开同一次运行，看不到完整正文
- [x] 5.6 工具卡防御式读取：`content.request` 中存在 `tools` 时列出工具名与描述，否则只显示数量并提供「查看原始请求」；验证：分别用带 `tools` 与不带 `tools` 的请求体检查两种分支

## 6. 最近运行回看

- [x] 6.1 调用 `listRuns({ agent_id, kind: 'INVOKE' })` 展示该 Agent 的最近正式运行；验证：先在调试台产生预览运行，再回到试调页，列表里不出现预览运行
- [x] 6.2 用一次 `listAgentVersions` 建立 `agent_version_id -> version_no` 映射，耗时按 `finished_at - started_at` 计算；验证：列表中的版本号与发布记录一致，耗时与被选运行解剖中的总耗时相符
- [x] 6.3 点选运行加载解剖并写入路由 query（`?run=<id>`）；验证：选中后刷新页面，仍停留在该次运行的解剖上

## 7. 端到端验收

- [ ] 7.1 用一个绑定 HTTP 工具的真实 Agent 走完整链路：发布到 DEV → 在试调页发起调用 → 确认能看到工具卡数量与工具名 → 展开看到模型构造的参数 → 看到工具返回摘要 → 看到最终回答；验证：整个过程不依赖 curl，全部在控制台完成
- [x] 7.2 运行 `npm run typecheck` 与 `npm run build`；验证：两条命令均以退出码 0 结束
- [ ] 7.3 回归调试台：打开 `/playground`，确认会话列表、历史回放与续聊行为未变化；验证：连续打开两个历史会话，运行记录数量不增加，提问与回答顺序正确

## Workflow follow-up

- 验收通过后按项目评审要求归档本变更。
