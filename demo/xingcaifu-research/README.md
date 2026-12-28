# 星财富 · AI 投研分析助手（Demo，选项 3：最小平台改动）

在现有 Agent 中台上端到端跑通的投研演示：1 个主 Agent + 6 个版本化 Skill + 5 个确定性模拟 MCP Server + 14 个工具 + 1 个带运行时上下文的 Prompt + 1 个本地确定性 OpenAI 兼容 mock LLM。除**最小平台改动**（挂载 `/evaluation` 路由、补齐 5 个 evaluation 权限点并执行 `python -m agent_platform.bootstrap`）外，不修改执行图、目录模型、数据库迁移或前端源码。

> 所有行情、财务、新闻、研报与产业链数据均为 `source_type=MOCK_FIXTURE` 的确定性模拟数据；`deepseek-chat-mock` 是本地确定性模型桩，不调用真实大模型。仅用于展示 Agent Runtime 能力，不构成投资建议。

## 目录

```
demo/xingcaifu-research/
├── fixtures/                 # 五类确定性 NVDA fixture，每条事实带 ref_id 与来源元数据
├── mcp_servers/              # 五个 FastMCP streamable_http 服务（8101-8105）
├── assets/skills/            # 六个 Skill 的触发描述、正文与工具引用
├── assets/prompt.json        # 主 Prompt 变量（含 question / report_key）与消息模板
├── scripts/
│   ├── start_servers.py      # 同进程启动五个 MCP Server 与 9000 端口 mock LLM
│   ├── check_mcp.py          # 14 个工具契约、无状态与 NO_DATA 自检
│   ├── bootstrap.py          # 幂等登记 MCP/Skill/Prompt/Agent，发布 DEV+PROD 并上架广场
│   ├── mock_llm.py           # 本地确定性 OpenAI 兼容服务（/v1/models、/v1/chat/completions）
│   ├── run_demo.py           # 发起异步运行、轮询状态并拉取轨迹
│   ├── verify_report.py      # 本地规则验收、平台 rule_engine 一致性核对与 /evaluation 资产登记
│   └── run_evaluation.py     # 构造 2+ 模型候选发起 /evaluation/runs，轮询终态并核对报告版本绑定
└── output/                   # 运行期报告、轨迹、bootstrap_ids.json、evaluation_ids.json、verification.json
```

## 前置条件

1. 按仓库根 `README.md` 启动 PostgreSQL、Redis、RabbitMQ、后端 API（`:8010`）、`workers.outbox`、`workers.runner`、`workers.metrics_aggregation`，以及离线评估协调器 `python -m agent_platform.workers.evaluation_coordinator`（在 `backend/` 目录下执行；不加 `--once` 时为常驻轮询进程）。
2. 首次部署需执行 `python -m agent_platform.bootstrap`，把新增的 evaluation 权限点写入数据库并授予 admin；否则 `/evaluation/datasets` 会因鉴权缺失返回 500。若模型目录为空（例如跑过集成测试清库），先在控制台登记指向 `http://127.0.0.1:9000/v1` 的 OpenAI 兼容供应商与 `deepseek-chat-mock` 模型（`param_template` 至少含 `temperature`），并完成 probe。
3. 安装 Python 依赖：`pip install -r requirements.txt`（后端环境已含 `mcp` 与 `uvicorn` 时可跳过）。

## 一键启动与演示

```bash
cd demo/xingcaifu-research

# 1. 启动五个模拟 MCP Server（8101-8105）与本地 mock LLM（9000）
python scripts/start_servers.py

# 2. 另开终端：校验 14 个工具的 Schema、无状态确定性与 NO_DATA 终态
python scripts/check_mcp.py

# 3. 装配平台目录，发布 DEV/PROD 并上架广场（可重复执行）
python scripts/bootstrap.py

# 4. 发起一次 NVDA 未来 6-12 个月风险研究（异步运行）
python scripts/run_demo.py

# 5. 本地规则验收 + 平台 rule_engine 一致性核对 + /evaluation 资产登记
python scripts/verify_report.py

# 6. 离线评估对照（需先确认 evaluation-coordinator 已启动；--model-ids 至少 2 个不重复模型 ID）
#    在 backend/ 目录执行：python -m agent_platform.workers.evaluation_coordinator
#    在本目录执行（DEMO_MODEL_ID 建议显式指定指向 :9000 的模型，避免选到其它 ACTIVE 模型）：
python scripts/run_evaluation.py --model-ids <model_id_a>,<model_id_b> --timeout-s 600
```

`run_evaluation.py` 参数说明：

- `--model-ids`：必填，逗号分隔的 2 个及以上不重复模型 ID；脚本以 `--agent-version-id`（默认取 `bootstrap_ids.json` 的 `agent_version_id`）为基准版本，为每个模型生成 `base_agent_version_id + overrides.model_id` 候选，差异维度仅为 `model`。
- `--agent-version-id`：可选，基准 Agent 不可变版本 ID。
- `--base-url`：可选，平台 API 地址（`http://localhost:8010` 或 `http://localhost:8010/api/v1` 均可）。
- `--timeout-s`：默认 `600` 秒；超时脚本立即以退出码 `2` 退出，打印 `run_id` 与排查提示，不会无限等待。
- 其他可选参数：`--poll-interval`、`--allow-multi-diff`、`--max-units`、`--max-tokens`、`--input-overrides`。
- 脚本会自动调用 `register_evaluation` 确保数据集与 RULE 评分器最新版本就绪，发起时传 `unique_input_keys: ["report_key"]` 避免报告落盘互相覆盖，终态后核对报告 `dataset_version_id`/`scorer_version_id` 绑定一致并打印验收集、调参集与各候选对比摘要。

离线评估使用的数据集版本与评分器版本可在前端「评估中心」（`/evaluation`）的 `数据集 / 评分器 / 运行 / 报告` 4 个 Tab 中查看，评分正文由平台从 `research.save_report` 工具入参 `content` 提取（而非最终聊天摘要）。

自定义参数（可选）：

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `PLATFORM_API_URL` | `http://localhost:8010/api/v1` | 平台 API 地址 |
| `DEMO_ADMIN_EMAIL` / `DEMO_ADMIN_PASSWORD` | `admin@example.com` / `ChangeMe123!` | 演示管理员账号 |
| `DEMO_MODEL_ID` | 目录中首个 ACTIVE 模型 | 指定演示用模型；默认使用 `deepseek-chat-mock` |
| `DEMO_RUN_ID` | 最近一次 `run_demo.py` 输出 | 兼容保留；`verify_report.py` 默认读取 `output/last_run.json` |

## 直接对话（Agent 广场）

`assets/prompt.json` 声明了可选变量 `question`，`run_demo.py` 之外的广场调用只需传 `{"question": "..."}`：

```python
api.post(f"/agents/{agent_id}/invoke", json={
    "env": "PROD",
    "input": {"question": "帮我分析 NVDA 未来 6-12 个月的潜在风险并给出来源依据"},
})
```

平台会按 Prompt 中 `report_key` 的默认值 `xingcaifu-plaza` 调用 `research.save_report` 落盘 `output/xingcaifu-plaza.md`。也可以在前端「Agent 广场」搜索 `星财富 · AI 投研分析助手` 直接提问（页面固定调用 `env: 'PROD'` 与 `input: { question }`）。

## 演示任务与验收口径

默认输入：对 `NVDA` 做全面研究，关注「未来 6—12 个月潜在风险因素」，偏好「重视数据可核验性与风险清单，优先关注估值、经营、市场、政策四类风险」。

`verify_report.py` 核验：

1. 必需 7 个章节齐全、来源附录存在、免责声明存在；
2. 正文引用的 41 个 `[ref_id]` 全部在轨迹工具输出中存在、`source_type=MOCK_FIXTURE`、并在来源附录逐条登记 `source`/`as_of`/`url`；
3. 6 个关键指标（收盘价 178.40 USD、营收 57.8B、毛利率 73.4%、TTM PE 46.2x、份额 76.0%、资本开支 320.0B）按数值与 fixture 一致；
4. 风险清单覆盖估值/经营/市场/政策四类且每条附 `[ref_id]`；
5. 轨迹含 12 个 MCP 工具调用、6 个 `applied_skills` 版本与 `render/llm/tools` 节点（控制台运行详情可回放）；
6. Agent 快照 `runtime_context=["now","timezone"]`、`max_steps=16`、`timeout_s=120`，DEV/PROD 指针一致且已上架；
7. 本地 `verify_local` 与平台 `rule_engine` 在同一真实运行产物上的通过结论一致；
8. 幂等登记 `/evaluation/datasets`（`xingcaifu.research.demo`，2 个用例：1 个 `VALIDATION`、1 个 `TUNING`）与 `/evaluation/scorers`（`xingcaifu.report.rules`，RULE）；当工作稿内容发生变化时自动 PATCH/更新并生成新版本，无变化时复用最新版本。登记函数本身不发起运行，离线评估运行由 `run_evaluation.py` 发起。

## 最小平台改动清单

| 文件 | 改动 |
| --- | --- |
| `backend/src/agent_platform/api/v1/router.py` | `include_router(evaluation_router)`，使 `/evaluation/datasets`、`/evaluation/scorers` 路由生效 |
| `backend/src/agent_platform/contexts/platform/domain/permissions.py` | `Permission` 新增 5 个 evaluation 权限点 |
| `backend/src/agent_platform/contexts/platform/application/defaults.py` | `PERMISSION_DEFS` 同步 5 个权限定义，供 `python -m agent_platform.bootstrap` 写入并授予 admin |

## 能力边界（不虚报）

- Skill 为**静态挂载 + 全量注入**，模型依据触发描述与 SOP 逻辑选择阶段，不是运行时按需加载。
- 用户研究偏好由调用输入变量传入并保存在 run.input 中，平台不提供长期记忆。
- 当前执行图无 `interrupt()` 节点，不做可触发的暂停/人工恢复；长任务通过异步受理 + Worker 执行 + 轨迹查询体现。
- `deepseek-chat-mock` 是确定性编排桩，按轮次发起绑定工具调用并拼装报告，不代表真实大模型推理质量。
- 离线评估当前切片仅启用 `RULE` 规则评分器（支持通用 `checks` 与星财富命名规则，评分正文取自 `research.save_report` 工具入参 `content`）；LLM-as-a-Judge、独立轨迹评分、在线抽样与人工评审不在本切片实现（人工评审接口保持 503 不可用）。
- `verify_report.py` 优先通过 `GET /evaluation/scorers` 按 `code` 查找评分器，并以 `output/evaluation_ids.json` 缓存 `scorer_id` 辅助复用；评分器名称创建后不可修改。

## 停止与回滚

- 停止模拟 MCP Server 与 mock LLM：结束 `start_servers.py` 进程即可；已落盘报告与历史轨迹不受影响。
- 回滚 Agent：在控制台把 `DEV`/`PROD` 发布指针切回旧版本，或停用 `xingcaifu-research`；如需撤回路由挂载则还原上述 3 个后端文件。
- 清理演示产物：删除 `output/` 下的 `<report_key>.md`、`<run_id>.trace.json`、`jobs/`、`last_run.json`、`bootstrap_ids.json`、`evaluation_ids.json` 与 `verification.json`。
