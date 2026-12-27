# Proposal

## Why

需要一个能在现有 Agent 中台上端到端跑通的投研 Agent Demo，用来展示多 MCP 编排、版本化 Skill、不可变 Agent 版本与发布、异步执行和全链路轨迹，而不依赖券商 API 授权，也不等待平台侧新增动态加载、长期记忆或评测调度能力。

## What Changes

- 新增 5 个独立模拟 MCP Server（行情、公司数据、新闻资讯、研究资料、报告服务），基于确定性 fixture 提供数据，全部走 `streamable_http`，每条返回携带来源元数据。
- 新增约 14 个业务动作级 MCP 工具契约，通过现有 `/mcp-servers` 接入点探活与批量导入，并逐工具授权。
- 新增 6 个版本化 Skill（市场行情分析、公司基本面研究、新闻舆情分析、行业产业链分析、风险识别、研究报告生成），每个含触发描述、纯文本操作步骤、输出格式约束和已授权工具版本引用，并逐一授权。
- 新增 1 个带变量与 `runtime_context` 声明的 Prompt 版本。
- 新增 1 个主 Agent `xingcaifu-research` 的初始配置与 `DEV`/`PROD` 发布并上架广场，挂载 6 个 Skill 并按现有策略上限运行异步任务；Prompt 增加 `question` 变量以支持广场直接对话。
- 新增本地确定性 OpenAI 兼容模型桩 `deepseek-chat-mock`（`127.0.0.1:9000`），按轮次调用已绑定工具并拼装带 `[ref_id]` 的报告，使无外部模型凭据时也能跑通完整 Runtime 链路。
- 选项 3 允许的最小平台改动：在 `api/v1/router.py` 挂载已实现的 `evaluation_router`，在 `permissions.py` 与 `defaults.py` 补齐 5 个 evaluation 权限点并执行 `python -m agent_platform.bootstrap`；不改动执行图、目录模型、数据库迁移、OpenSpec 主规格或 `frontend/src`。
- 新增演示调用脚本与本地验收清单，覆盖「英伟达（NVDA）未来 6–12 个月潜在风险」任务及广场直接对话，登记 `/evaluation/datasets` 与 `/evaluation/scorers` 版本，本地核验报告结构、来源可回溯性和关键指标一致性，不调用 `/evaluation/runs`。

## Capabilities

### New Capabilities

- `demo/ai-investment-research`: 最小平台改动投研 Demo 的可观察行为——模拟 MCP 数据服务、确定性 mock LLM、版本化 Skill/Prompt/Agent 配置、广场直接对话、来源可追溯的研究报告与验收口径。

### Modified Capabilities

None（本变更不改变平台任何主规格需求；仅挂载既有 evaluation 路由与补齐权限点）。

## Impact

- 新增目录：`demo/xingcaifu-research/`（模拟 MCP Server、mock LLM、fixture 数据、Skill 正文、装配与验收脚本、运行手册）。
- 最小平台源码改动（3 个文件）：`backend/src/agent_platform/api/v1/router.py`、`backend/src/agent_platform/contexts/platform/domain/permissions.py`、`backend/src/agent_platform/contexts/platform/application/defaults.py`。
- 现有平台 API 通过数据面调用，不改动接口与实现：`/mcp-servers`、`/tools`、`/skills`、`/prompts`、`/agents`、`/agents/{id}/runs`、`/agents/{id}/invoke`、`/runs/{id}/trace`、`/evaluation/datasets`、`/evaluation/scorers`。
- 运行依赖：已启动的 PostgreSQL/Redis/RabbitMQ、API、outbox、runner、metrics_aggregation 进程，以及目录中的 `deepseek-chat-mock` 模型；Python 3.12 与 `mcp`、`uvicorn` 已在后端开发依赖内。
- 明确排除：真实券商/行情 API 授权、真实大模型推理、动态按需加载 Skill、平台级长期记忆、可触发的 interrupt 暂停恢复、`/evaluation/runs` 自动评分调度。
