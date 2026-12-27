# Design

## Context

基于 `proposal.md` 的选项 3（最小平台改动）目标。当前平台已具备的完整链路：`/mcp-servers` 接入点探活与批量导入、`Skill` 不可变版本与文本+工具引用注入、`AgentVersion` 不可变快照与 `Release` 环境指针、`/agents/{id}/runs` 异步受理 + `workers.runner` 消费、`/agents/{id}/invoke` 同步调用、Postgres checkpoint 与 `/runs/{run_id}/trace` 轨迹。

决定设计的平台硬约束（以代码为准）：

- `backend/src/agent_platform/contexts/agent/domain/snapshot.py:17`：`MAX_STEPS_LIMIT = 20`；`normalize_policy` 校验 `timeout_s <= settings.sync_max_timeout_s`（默认 120）。异步执行读同一个 `policy.timeout_s`。
- `backend/src/agent_platform/contexts/execution/runtime/nodes.py`：只有 `llm` 节点扣 `max_steps`，一次 `tools` 节点可执行同轮多个工具调用；因此 `max_steps` 约等于最多模型轮数。
- `backend/src/agent_platform/contexts/catalog/domain/skill.py`：`MAX_BODY_LENGTH = 16000`、`MAX_TOOL_REFS = 32`、`MAX_AGENT_SKILLS = 8`、`load_mode` 仅 `ALWAYS`。
- `backend/src/agent_platform/contexts/execution/runtime/context.py:52`：全部已挂载 Skill 按序拼成一条 system 消息；`langchain_adapter` 将快照工具并集全量下发给每轮模型。
- `docs/mcp-tool-onboarding.md`：仅 `streamable_http` / `sse`，单次工具调用上限 60s，每次调用新建 MCP 会话（无状态），平台不自动重试；`returns.terminal_statuses` 用于表达不可通过换参改变的业务终态。
- `backend/src/agent_platform/contexts/evaluation/api/routes.py:236`：`/evaluation/runs` 与 `/reviews` 目前返回 `EVALUATION_RUN_UNAVAILABLE`；`/evaluation/datasets` 与 `/evaluation/scorers` 的路由已实现但此前未在 `api/v1/router.py` 挂载，且 `Permission` 枚举缺 5 个 evaluation 权限点。
- `frontend/src/views/PlazaChatView.vue`：广场直接对话固定调用 `invokeAgent(id, { env: 'PROD', input: { question } })`，要求 Prompt 声明 `question` 变量且 Agent 已上架、PROD 指针存在。

## Goals / Non-Goals

**Goals:**

- 全部 Demo 增量落在独立 `demo/xingcaifu-research/` 目录，通过现有 API 装配；平台侧只做挂载 evaluation 路由与补齐权限点的最小改动。
- 数据、工具契约、Skill 正文、Prompt 与 Agent 配置均可版本化和复现；报告每个事实可回溯到工具返回的来源编号。
- 在现有 20 步 / 120 秒预算内稳定完成异步运行与广场直接对话，轨迹里可见 12 个 MCP 工具调用与六个 Skill 版本。

**Non-Goals:**

- 不修改执行图、目录模型、数据库迁移或主规格；不拆分子 Agent；不调用真实券商/行情 API 或真实大模型。
- 不做动态按需加载 Skill、平台级长期记忆、可触发的 interrupt 暂停恢复、自动评测运行调度。

## Decisions

### 1. 独立 Demo 目录 + 数据面装配脚本

新增 `demo/xingcaifu-research/`，不进入 `frontend/src`。`scripts/bootstrap.py` 通过现有 REST API 完成登记与授权，`scripts/start_servers.py` 同进程启动 5 个 MCP Server 与本地 `mock_llm.py`（9000），`scripts/run_demo.py` 发起异步运行，`scripts/verify_report.py` 做本地规则验收与评测资产登记。

替代方案：在后端加 seed 脚本或管理命令。否决，因为会触碰平台源码（仅允许选项 3 的 3 处最小挂载/权限改动）。

```
demo/xingcaifu-research/
├── README.md
├── requirements.txt
├── fixtures/                # 确定性 NVDA 数据与来源元数据
├── mcp_servers/             # 五个 FastMCP streamable_http 服务
├── assets/skills/           # 六个 Skill 纯文本正文
├── assets/prompt.json       # Prompt 消息与变量声明（含 question）
├── scripts/                 # start_servers.py / mock_llm.py / check_mcp.py / bootstrap.py / run_demo.py / verify_report.py
└── output/                  # 报告（按 report_key 命名）、轨迹、bootstrap_ids.json、evaluation_ids.json、verification.json
```

### 2. 五个模拟 MCP Server 与 14 个业务动作工具

每个服务用 `FastMCP` + `uvicorn.run(m.streamable_http_app(), ...)`，绑定独立端口；共享 `common.py` 负责 fixture 读取、`ref_id` / `source` / `as_of` / `source_type` 包装与无数据终态常量。

| 服务（端口） | 工具 | 职责 |
| --- | --- | --- |
| market (8101) | `get_realtime_quote`、`get_historical_kline`、`get_market_overview` | 最新报价、区间 K 线与成交量、大盘/板块概览 |
| company (8102) | `get_company_profile`、`get_financial_report`、`get_valuation_metrics` | 公司画像、财报三表与关键指标、PE/PS/EV/EBITDA 等估值 |
| news (8103) | `search_financial_news`、`get_company_announcements` | 按关键词/时间窗检索新闻、公司公告 |
| research (8104) | `search_research_reports`、`get_industry_research`、`get_peer_comparison` | 研报摘要、AI 芯片产业链、同业竞争格局 |
| report (8105) | `save_research_report`、`export_report_pdf`、`query_report_job` | 报告落盘、异步导出提交与状态查询 |

`export_report_pdf` 按 submit/poll 契约立即返回 `task_id`，`query_report_job` 返回明确终态（`DONE` / `FAILED` / `NOT_FOUND` 均声明在 `returns.terminal_statuses`），用于验证平台长任务工具契约（见 `docs/mcp-tool-onboarding.md` §3）。主链路不强依赖 PDF 导出，避免拉长步骤。

所有工具返回的业务事实形如 `{ref_id, fact, value, unit, source, as_of, url, source_type}`，`source_type` 固定为 `MOCK_FIXTURE`；无匹配数据时返回 `{"status": "NO_DATA", "reason": "..."}` 且标记业务终态。

### 3. Skill 与工具映射（静态挂载、逻辑选择）

六个 Skill 正文各控制在 1200–2000 字符，包含适用场景、执行步骤、必须引用的工具、输出小节模板和「事实必须带 `ref_id`、推断必须标注」的规则。`description` 写清何时使用，供模型在阶段间自行选择遵循哪份 SOP。

| Skill 编码 | 引用工具版本 | 主要输出 |
| --- | --- | --- |
| `research.market` | market 3 个 | 行情表现与量价分析 |
| `research.fundamentals` | company 3 个 | 财务与估值分析 |
| `research.news` | news 2 个 | 事件与舆情时间线 |
| `research.industry` | research 3 个 | 产业链与竞争格局 |
| `research.risk` | `get_valuation_metrics`、`search_financial_news`、`get_industry_research`（与上式同版本） | 6–12 个月四类风险清单 |
| `research.report` | report 3 个 | 结构化报告、来源附录 |

同一工具版本可被多个 Skill 引用，`_merge_tools` 按 `tool_version_id` 去重；只在同工具不同版本并存时冲突，本设计全部使用 v1，无冲突。工具引用通过 Skill 带入，Agent 配置里 `tool_version_ids` 留空，避免显式与 Skill 来源重复声明。

### 4. Prompt 与 Agent 配置

Prompt 声明变量 `target`（默认 `NVDA`）、`horizon`（`6-12 months`）、`focus`（风险侧重）、`preferences`（用户研究偏好，由调用输入传入，非平台长期记忆）、`report_key`（默认 `xingcaifu-plaza`，传给 `research.save_report.run_id`）与 `question`（可选，广场直接对话输入，非空时优先按其调整研究范围）；`runtime_context` 声明 `["now", "timezone"]`。系统消息规定研究阶段顺序、引用格式与模拟数据声明。

Agent `xingcaifu-research` 的初始 `config`：

```json
{
  "model_id": "<catalog 中已探测通过的 OpenAI 兼容模型 id>",
  "prompt_version_id": "<Prompt v1 id>",
  "tool_version_ids": [],
  "skills": [
    {"skill_version_id": "<research.market v1>"},
    {"skill_version_id": "<research.fundamentals v1>"},
    {"skill_version_id": "<research.news v1>"},
    {"skill_version_id": "<research.industry v1>"},
    {"skill_version_id": "<research.risk v1>"},
    {"skill_version_id": "<research.report v1>"}
  ],
  "params": {"temperature": 0.2},
  "policy": {
    "max_steps": 16,
    "timeout_s": 120,
    "token_budget": 40000,
    "history_token_limit": 8000,
    "session_ttl_h": 72
  },
  "runtime_context": ["now", "timezone"]
}
```

`max_steps: 16` 对应最多 16 次模型轮次，预留 8 轮以上给多工具调用与最终报告；`timeout_s: 120` 用满当前上限，本地 fixture 响应在毫秒级，给模型调用留足时间。装配后调 `GET /agents/{id}/versions/{version_id}/readiness`，通过后 `POST /agents/{id}/releases` 发布到 `DEV` 与 `PROD`，再 `POST /agents/{id}/listing` 上架广场以支持直接对话。

### 5. 本地确定性 mock LLM、异步执行与验收

平台已有 `deepseek-chat-mock` provider 指向 `127.0.0.1:9000/v1`，但该端口默认无服务，导致 probe 为 `MODEL_PROBE_UNREACHABLE`。选项 3 增加 `scripts/mock_llm.py`：最小 OpenAI 兼容接口（`GET /v1/models`、`POST /v1/chat/completions`），按 assistant tool-call 轮次确定性发起**平台注册的工具 code**（如 `research.quote`、`research.company_profile`、`research.kline`、`research.reports`、`research.save_report`），覆盖报告引用的全部 41 个 `ref_id`，最终用 fixture 拼装带来源附录的报告。它不是真实大模型，只是让 Runtime 编排链路可离线复现的桩。

`run_demo.py` 调 `POST /agents/{id}/runs`，传 `env: "DEV"` 与 `input: {target, horizon, focus, preferences, report_key}`，轮询 `GET /runs/{run_id}` 至终态，再用 `GET /runs/{run_id}/trace` 导出工具调用清单；报告通过 `save_research_report` 落盘到 `output/<report_key>.md`。广场直接对话由 `POST /agents/{id}/invoke` 传 `env: "PROD"` 与 `input: {question}`，默认落盘 `output/xingcaifu-plaza.md`。

验收分两层：数据面用 `/evaluation/datasets`（`xingcaifu.research.demo`，`nvda_risk_6_12m` + `nvda_plaza_direct_chat` 两个用例，v1）与 `/evaluation/scorers`（`xingcaifu.report.rules`，RULE v1）版本登记用例和规则评分器；实际打分由本地 `verify_report.py` 执行（不调用未实现的 `/evaluation/runs`），核对必需章节、`ref_id` 在工具输出与来源附录中可解析、关键数值与 fixture 一致、风险清单覆盖估值/经营/市场/政策四类，以及轨迹工具/Skill、平台配置。由于 `/evaluation/scorers` 无 GET list 路由，评分器 id 缓存在 `output/evaluation_ids.json` 实现幂等复用。

### 6. 最小平台改动、幂等装配与回滚

平台侧仅 3 处改动：`api/v1/router.py` 挂载 `evaluation_router`；`permissions.py` 的 `Permission` 与 `defaults.py` 的 `PERMISSION_DEFS` 补齐 `evaluation:read`、`evaluation:dataset_manage`、`evaluation:scorer_manage`、`evaluation:run_manage`、`evaluation:review`，并执行 `python -m agent_platform.bootstrap` 写入并授予 admin。

`bootstrap.py` 对每个实体按 `code` 查询：存在且已授权则复用，不存在则创建并授权；Skill/Prompt 正文变化生成新版本而非原地改写。回滚只需把 DEV/PROD 发布指针切回旧 Agent 版本或停用 Agent；停止五个 MCP Server 与 mock LLM 不影响历史轨迹与已落盘报告。

## Risks / Trade-offs

- **[全量 Skill 注入导致 token 与工具噪音]** → 每篇正文限制在 2000 字符内、简介精炼；`max_steps=16` 与 `token_budget=40000` 留余量；演示中明确说明这是零改动下的逻辑选择，不是运行时按需加载。
- **[120 秒总超时被慢模型耗尽]** → fixture 本地毫秒级返回，工具单次超时设 10 秒；把阶段数控制在约 6–8 个模型轮次；若模型供应商明显偏慢，优先降低工具调用次数而非改平台限额。
- **[20 步上限截断长报告]** → `max_steps` 只按 `llm` 节点计数，同轮可并行多个工具调用；Skill 正文要求每类数据一次取全，避免逐条查询。
- **[MCP 无状态、平台不重试]** → 报告服务按 `run_id` 幂等写文件；`query_report_job` 从服务端文件状态判终态，不依赖 MCP 会话内存。
- **[模拟数据可能被误当真实投研结论]** → 所有返回带 `source_type: MOCK_FIXTURE`，Prompt 与报告模板强制声明「演示用模拟数据，不构成投资建议」。
- **[模型不可达与外部凭据缺失]** → 用本地确定性 `deepseek-chat-mock` 桩驱动 3 轮工具调用 + 1 轮落盘；工具名必须使用平台注册 code 而非 MCP 远端名，否则触发 `model requested an unbound tool`。
- **[`/evaluation/runs` 不可用、`/evaluation/scorers` 无 list 路由]** → 评分器与数据集版本仍按现有 API 登记，评分器 id 本地持久化复用，实际验收走本地规则脚本，并如实标注范围。
- **[用户偏好无平台长期记忆]** → 偏好作为 Prompt 变量随每次调用传入，并保存在 run 的 `input` 与报告中，不宣称平台记忆能力。

## Migration Plan

1. 按 `README.md` 启动依赖服务、后端 API、outbox、runner、metrics_aggregation；执行 `python -m agent_platform.bootstrap` 写入 evaluation 权限点，确认 `deepseek-chat-mock` probe 为 `OK`。
2. 启动 `start_servers.py`（五个模拟 MCP Server `8101`–`8105` + mock LLM `9000`）。
3. 运行 `check_mcp.py` 校验 14 个工具契约，再运行 `bootstrap.py` 完成接入点、工具、Skill、Prompt、Agent 装配，发布 DEV/PROD 并上架广场（可重复执行）。
4. 运行 `run_demo.py` 触发异步研究任务；在广场用 `question` 发起直接对话；运行 `verify_report.py` 做本地规则与平台配置核对并登记 `/evaluation` 资产，最后在控制台运行详情页核对轨迹。
5. 回滚：控制台切回 DEV/PROD 旧指针或停用 `xingcaifu-research`；必要时还原 3 个后端文件；清理 `demo/xingcaifu-research/output/` 中的演示产物。

## Open Questions

以下均为运维层可延后决定，不影响本变更的规格、方案或任务拆分：

- 报告导出 PDF 的排版样式与是否对外分发，可在 Demo 跑通后再定。
- 是否将本地确定性 mock LLM 替换为真实模型供应商，由部署环境凭据决定。
