# Tasks

## 1. 文档骨架与事实源锚定

- [x] 1.1 新建 `docs/mcp-tool-onboarding.md`，按「支持范围与硬约束 / 工具粒度 / 超时与长任务 / 鉴权 / Schema 来源 / 无状态 / 手工登记流程 / 验收清单」八部分建骨架，开篇列出事实源：README 的「工具接入（HTTP / MCP）」章节、`docs/tool-contract.md`、`catalog/domain/tool.py` 的超时上限与传输白名单、`catalog/application/mcp_probe_service.py` 的结论枚举；验证：八部分齐全无空章，列出的路径逐个可打开，全文无 `TODO`
- [x] 1.2 填写「支持范围与硬约束」一节：传输仅 `streamable_http` 与 `sse`、`stdio` 被拒绝、服务端地址为绝对 `http(s)`、单次超时上限 60 秒、鉴权只支持平台密钥引用、`model_schema` 与 `input_schema` 必须结构等价；验证：逐条对照 `backend/src/agent_platform/contexts/catalog/domain/tool.py` 的 `validate_mcp_endpoint()` 与超时常量，无一条与实现不符，并在小节末尾注明每条约束对应的代码位置
- [x] 1.3 补一张字段速查表，只列字段名与指向 README 章节的链接，不复制默认值与取值规则；验证：文档中不出现与 README 重复的字段取值说明，`transport` / `url` / `tool_name` / `timeout_s` / `auth` 五个字段在本文档中仅以"见 README"形式出现

## 2. 业务侧设计约定

- [x] 2.1 写「工具粒度」一节：约定在业务动作层聚合，给出正例（`create_order`、`query_order_status`）与反例（订单增删改查四个接口各成一个工具），说明粒度过细的代价来自"每个绑定工具的契约都进每次模型请求"，并把 5~15 个/域标注为经验区间而非平台约束；验证：代价结论能指到 `backend/src/agent_platform/contexts/execution/runtime/nodes.py` 的 `ToolBinding` 构造与 `.../infrastructure/llm/langchain_adapter.py` 的 `bind_tools` 调用，且文档已标注"经验区间，不是校验规则"
- [x] 2.2 写「超时与长任务」一节：单次 ≤60 秒、平台不自动重试、超时返回的错误码；耗时动作拆成"提交返回任务标识"与"按标识查询"两个工具，给出调用序列；验证：按文档示例构造的工具契约在本地平台保存成功（超时字段不超上限），声明的错误码与 README 的失败映射一致
- [x] 2.3 写「无状态」一节：平台每次调用新建 MCP session、不复用连接，任何状态必须由入参携带或由业务侧持久化；验证：结论与 `backend/src/agent_platform/contexts/catalog/infrastructure/mcp_client.py` 的会话创建方式一致，并写出"本地长连接联调通过、上线后失败"的具体成因
- [x] 2.4 写「鉴权」一节：平台只持有单个密钥引用（`bearer` / `header`），没有调用者身份透传；需要"操作我自己的数据"语义的工具必须由 Agent 把用户标识作为入参传入、由业务侧自行校验身份；验证：该段与 `backend/src/agent_platform/contexts/catalog/application/tool_service.py` 的 `build_auth_headers()` 行为一致，且明确标注这是当前限制而非推荐做法
- [x] 2.5 写「Schema 来源」一节：入参 Schema 由代码注解生成，`model_schema` 与 `input_schema` 必须结构等价、仅注解可不同，并链接 `docs/tool-contract.md`；给出 Spring AI 的 `@Tool` / `@ToolParam` 注解片段；验证：片段中的注解与方法签名可用于一个最小 server，文档对"手写两份 Schema 会被保存拒绝"的表述与 `docs/tool-contract.md` 一致

## 3. 手工登记流程与验收清单

- [x] 3.1 写「手工登记流程」一节，按序覆盖：`POST /tools/probe-mcp` 取清单 → 创建工具 → 创建首个版本 → 授权租户 → 试调用，并补第六步"把版本绑定进 Agent 版本并发布才可被调用"，每步给出必填字段、成功标志与常见错误码；验证：对 `backend/tests/integration/mcp_server.py` 起的本地 server 按文档逐步执行，`search_documents` 能完成注册与试调用；再故意漏做授权，确认返回的错误与文档描述一致
- [x] 3.2 写「接入验收清单」，条目限定为可观察证据：探测能列出目标工具、试调用返回结构符合出参 Schema、失败错误码稳定且不透传远端原始响应、调用轨迹含远端工具名与耗时；验证：每条都能指出在响应或控制台中的具体字段位置，且不存在"符合规范"这类不可判定表述
- [x] 3.3 在 `README.md` 的 `## 工具接入（HTTP / MCP）` 章节首行加入指向 `docs/mcp-tool-onboarding.md` 的链接，保留原有字段说明与 `curl` 示例；验证：`git --no-pager diff README.md` 只新增一行链接，其余内容零改动，链接可打开

## Workflow follow-up

- 评审通过后归档本变更，并确认 `catalog/mcp-onboarding-guidance` 成为主规格。
- 本变更应先于 `add-mcp-server-registry` 归档：后者会在同一份文档追加「接入点批量导入」一节。
- 后续独立需求（不在本期）：英文版文档、最小可运行 Spring AI 样例工程。
