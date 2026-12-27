# Tasks

## 1. Demo 目录与确定性 fixture

- [x] 1.1 创建 `demo/xingcaifu-research/` 目录结构（`fixtures/`、`mcp_servers/`、`assets/skills/`、`scripts/`、`output/`）与 `requirements.txt`，验证目录与依赖清单齐备
- [x] 1.2 编写 NVDA 五类 fixture（行情、公司与估值、新闻公告、研报与产业链、报告元数据），每条事实含 `ref_id`、`source`、`as_of`、`url`、`source_type: MOCK_FIXTURE`，验证 JSON 可解析且 `ref_id` 全局唯一
- [x] 1.3 实现 `mcp_servers/common.py` 的 fixture 加载、带来源元数据包装与 `NO_DATA` 业务终态构造，验证相同入参重复调用输出一致且无匹配查询返回明确终态

## 2. 五个模拟 MCP Server 与工具契约

- [x] 2.1 实现 `market_server.py`（8101）的 `get_realtime_quote`、`get_historical_kline`、`get_market_overview`，验证服务启动后远端清单含 3 个工具及 `inputSchema`
- [x] 2.2 实现 `company_server.py`（8102）的 `get_company_profile`、`get_financial_report`、`get_valuation_metrics`，验证 3 个工具输出数值与 fixture 一致
- [x] 2.3 实现 `news_server.py`（8103）的 `search_financial_news`、`get_company_announcements`，验证关键词与时间窗筛选可命中并可返回 `NO_DATA` 终态
- [x] 2.4 实现 `research_server.py`（8104）的 `search_research_reports`、`get_industry_research`、`get_peer_comparison`，验证 3 个工具返回带 `ref_id` 的研报与产业链事实
- [x] 2.5 实现 `report_server.py`（8105）的 `save_research_report`、`export_report_pdf`、`query_report_job`，其中导出按 submit/poll 返回 `task_id` 与明确终态，验证按 `run_id` 幂等落盘且状态查询在非会话依赖下正确
- [x] 2.6 添加 MCP 契约自检脚本并验证 14 个工具均满足：`streamable_http`、输入/输出 Schema 明确、单次响应 <60s、连续无状态调用结果稳定

## 3. Skill 正文与 Prompt 资产

- [x] 3.1 编写 6 个 Skill 正文文件（市场行情分析、公司基本面研究、新闻舆情分析、行业产业链分析、风险识别、研究报告生成），各含触发描述、操作步骤、输出小节模板、`ref_id` 引用与模拟数据声明，验证每个正文非空且不超过 16000 字符
- [x] 3.2 编写 `assets/prompt.json`，声明变量 `target`、`horizon`、`focus`、`preferences`、`report_key` 与广场直接对话变量 `question`，以及 `runtime_context: ["now", "timezone"]`，并规定研究阶段顺序、引用格式与「不构成投资建议」声明，验证模板变量与验收输入字段一致

## 4. 最小平台改动与数据面装配（选项 3）

- [x] 4.1 编写 `scripts/bootstrap.py`：登录、登记 5 个 `/mcp-servers`、逐个 probe、`import-tools` 导入 14 个工具并逐工具 `/grant`，验证 14 个工具均为 v1 且已授权
- [x] 4.2 扩展 `bootstrap.py`：按 `assets/skills/` 创建 6 个 Skill 版本、绑定对应工具版本并 `/skills/{id}/grant`，再创建 Prompt 版本，验证 6 个 Skill 授权成功且工具引用无版本冲突
- [x] 4.3 扩展 `bootstrap.py`：按 design.md 创建 `xingcaifu-research` Agent 版本（`max_steps: 16`、`timeout_s: 120`、按序挂载 6 个 Skill），执行 `readiness` 检查，发布 `DEV` 与 `PROD` 并上架 Agent 广场，验证两个指针均指向该不可变版本
- [x] 4.4 编写 `demo/xingcaifu-research/README.md` 运行手册（依赖启动、MCP 与 mock LLM 启动、bootstrap、异步运行、直接对话、验收命令与能力边界），验证手册命令与脚本参数一致
- [x] 4.5 选项 3 最小平台改动：在 `api/v1/router.py` 挂载 `evaluation_router`，在 `permissions.py` 与 `defaults.py` 补齐 5 个 evaluation 权限点并执行 `python -m agent_platform.bootstrap`；新增 `scripts/mock_llm.py`（9000）作为确定性 OpenAI 兼容模型桩，`start_servers.py` 一并启动

## 5. 演示运行、轨迹与验收

- [x] 5.1 编写 `scripts/run_demo.py`：对 DEV 版本发起一次「英伟达 NVDA 未来 6–12 个月潜在风险」异步运行，轮询至终态并拉取 `/runs/{run_id}/trace`，验证运行 `SUCCESS` 且报告落地
- [x] 5.2 编写 `scripts/verify_report.py` 并通过 `/evaluation/datasets`（`xingcaifu.research.demo` 2 用例 v1）与 `/evaluation/scorers`（`xingcaifu.report.rules` RULE v1）登记用例及规则评分器版本；本地校验必需章节、`ref_id` 在工具输出与来源附录中可解析、关键数值与 fixture 一致、风险覆盖估值/经营/市场/政策四类，验证脚本通过且不调用 `/evaluation/runs`
- [x] 5.3 端到端集成验收：核对轨迹包含 12 个 MCP 工具调用与 `applied_skills` 中 6 个 Skill 版本号，控制台运行详情可通过 `/runs/{run_id}` 与 `/runs/{run_id}/trace` 回放，PROD 广场直接对话（`question` 变量）返回 `SUCCESS`，并逐条核对 `specs/demo/ai-investment-research/spec.md` 的场景
