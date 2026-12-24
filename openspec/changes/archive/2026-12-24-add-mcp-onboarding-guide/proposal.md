# Proposal

## Why

平台侧的 MCP 接入能力已经完整：`type=MCP`、`POST /tools/probe-mcp` 取清单、不可变版本、`tool_grant` 授权、受控执行。但这些知识散落在三处并且都没有站在业务方视角：README 的「工具接入（HTTP / MCP）」章节是接口用法与 `curl` 示例，`docs/tool-contract.md` 讲的是两套契约的校验细节，硬约束（传输白名单、60 秒上限、拒绝 `stdio`）只存在于代码常量里。

结果是每次接入 Spring Cloud 业务域都要口头对齐一遍，而口头对齐解决不了三个会真正返工的问题：

- **粒度切错**：按 REST 资源 1:1 暴露，一个域立刻变成几十个工具。运行时会把绑定工具的全部契约塞进每次 LLM 请求（`execution/runtime/nodes.py` 的 `ToolBinding`，经 `langchain_adapter.py:144` 的 `bind_tools` 下发），工具越多，每轮 token 成本越高、选错率越大。
- **长任务撞超时**：同步等待业务处理，超过 `MAX_TIMEOUT_S`（60 秒）直接被判 `TOOL_TIMEOUT`，且平台不自动重试。
- **Schema 手写漂移**：`input_schema` 与 Spring DTO 各写一份，保存时被 `model_schema` 结构等价校验拒绝，或者调用时 `VALIDATION_FAILED`。而 MCP 的价值恰恰是让 Schema 由代码注解生成。

这三条都属于"设计期决定、运行期无法补救"的类型，必须有一份可评审、可验收的书面约定，而不是靠对话记忆。

## What Changes

- 新增 `docs/mcp-tool-onboarding.md`：面向 Spring Cloud / Spring AI 的接入规范，覆盖支持范围与硬约束、工具粒度、超时与长任务、鉴权、Schema 生成、无状态要求、手工登记五步流程、验收清单。
- 在 README 的「工具接入（HTTP / MCP）」章节顶部加一行指向该文档，把"面向业务方的设计与验收"和"面向平台开发者的接口用法"分开；README 现有字段说明与 `curl` 示例保留为字段级事实源，不搬进新文档。
- 文档里每条约束都要能被现有代码或既有规格验证，不自造平台并不存在的规则。
- 不改任何平台代码、不改 API、不动数据库。

## Capabilities

### New Capabilities

- `catalog/mcp-onboarding-guidance`: 平台对外声明的 MCP 接入约定（支持范围、粒度、超时、鉴权、Schema、无状态）与配套的接入规范文档、手工登记流程和验收清单。

## Impact

- 新增 `docs/mcp-tool-onboarding.md`；`README.md` 的工具接入章节增加一行链接。
- 与 `docs/tool-contract.md` 的分工：契约校验细节留在原文，新文档引用而不复制。
- 无代码、无迁移、无 API 变更；回滚即删除文件并还原 README 一行。
- 后续变更 `add-mcp-server-registry` 会在该文档追加「接入点批量导入」一节，因此本变更建议先归档。
