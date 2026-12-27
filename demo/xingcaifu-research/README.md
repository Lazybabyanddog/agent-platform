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
│   └── verify_report.py      # 本地规则验收、平台配置核对与 /evaluation 资产登记
└── output/                   # 运行期报告、轨迹、bootstrap_ids.json、evaluation_ids.json、verification.json
```

## 前置条件

1. 按仓库根 `README.md` 启动 PostgreSQL、Redis、RabbitMQ、后端 API（`:8010`）、`workers.outbox`、`workers.runner`、`workers.metrics_aggregation`。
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

# 5. 本地规则验收 + 平台配置核对 + /evaluation 资产登记
python scripts/verify_report.py
```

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
7. 幂等登记 `/evaluation/datasets`（`xingcaifu.research.demo`，2 个用例，v1）与 `/evaluation/scorers`（`xingcaifu.report.rules`，RULE v1）；**不调用 `/evaluation/runs`**。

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
- 评测使用本地规则脚本；`/evaluation/runs` 与人工评审仍是 stub；`/evaluation/scorers` 未提供 GET list 路由（405），脚本通过 `output/evaluation_ids.json` 幂等复用评分器 id。

## 停止与回滚

- 停止模拟 MCP Server 与 mock LLM：结束 `start_servers.py` 进程即可；已落盘报告与历史轨迹不受影响。
- 回滚 Agent：在控制台把 `DEV`/`PROD` 发布指针切回旧版本，或停用 `xingcaifu-research`；如需撤回路由挂载则还原上述 3 个后端文件。
- 清理演示产物：删除 `output/` 下的 `<report_key>.md`、`<run_id>.trace.json`、`jobs/`、`last_run.json`、`bootstrap_ids.json`、`evaluation_ids.json` 与 `verification.json`。
