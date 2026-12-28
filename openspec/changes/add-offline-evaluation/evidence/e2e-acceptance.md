# 6.3 星财富 Demo 离线评估端到端验收记录

验收时间：2026-12-28 09:25–09:40（本地开发环境，连接开发库 `agent_platform`，非测试库）。

## 1. 环境与服务就绪

- 基础设施：PostgreSQL、Redis、RabbitMQ 正常。
- 常驻进程（用户原有进程，验收期间未重启）：
  - API：`uvicorn agent_platform.main:app --host 127.0.0.1 --port 8010 --reload`（PID 34124，`:8010` LISTENING）
  - outbox：`python -m agent_platform.workers.outbox`（PID 33548）
  - runner：`python -m agent_platform.workers.runner`（PID 6864）
- 本次验收启动的进程：
  - 星财富 5 个 MCP Server（`8101`–`8105`）与 mock LLM（`127.0.0.1:9000`）：`python demo/xingcaifu-research/scripts/start_servers.py`（后台任务 `3n1db9`，`netstat` 确认 6 个端口均 LISTENING）。
  - 离线评估协调器：`python -m agent_platform.workers.evaluation_coordinator`（后台任务 `deLioN`，工作目录 `backend/`）。
  - 前端开发服务器：`http://localhost:5172`（Vite dev server，后台任务 `RawMsi`）。

## 2. 模型与 Agent 装配

因开发库中原有 ACTIVE 模型指向冒烟用不可达地址 `http://127.0.0.1:9/v1`，显式创建指向 mock LLM 的供应商与两个 ACTIVE 模型并探活：

- 供应商：`xingcaifu-mock-provider`（`base_url=http://127.0.0.1:9000/v1`，ID `01a2ba46-2a3a-7000-877f-4b549f8d3e3f`）。
- 模型 A：`code=xingcaifu-mock-a`，ID `01a2ba46-2a5b-7000-9301-25ff2fb0e863`，`probe verdict=OK, observed_model_name=deepseek-chat-mock`，状态 `ACTIVE`。
- 模型 B：`code=xingcaifu-mock-b`，ID `01a2ba46-2aff-7000-9938-f54c4fe2958e`，`probe verdict=OK, observed_model_name=deepseek-chat-mock`，状态 `ACTIVE`。

装配命令（显式指定 `DEMO_MODEL_ID` 防止选到不可达冒烟模型）：

```bash
cd demo/xingcaifu-research
DEMO_MODEL_ID=01a2ba46-2a5b-7000-9301-25ff2fb0e863 python scripts/bootstrap.py
```

结果：Agent `xingcaifu-research` 生成版本 `v2`（`agent_version_id=01a2ba46-7626-7000-aa42-87814a79b46f`），`readiness ready=True, 22 bindings`，DEV/PROD 指针均指向 v2，已上架广场；`output/bootstrap_ids.json` 的 `model_id` 核对为 `01a2ba46-2a5b-7000-9301-25ff2fb0e863`。

## 3. 普通调用基线与 6.1 一致性核对

```bash
python scripts/run_demo.py
python scripts/verify_report.py
```

- `run_demo.py`：`run_id=01a2ba46-a3d8-7000-ba04-a8868f8c09f6`，`status=SUCCESS`，报告落盘 `xingcaifu-20261228-093156-279999.md`。
- `verify_report.py`：
  - 本地 `verify_local` 全部 `[OK]`（7 必需章节、41 个 `[ref_id]` 可追溯、6 个关键指标与 fixture 一致、四类风险覆盖、12 个 MCP 工具调用全 SUCCESS、6 个 `applied_skills` 版本号）。
  - 6.5 平台规则引擎一致性核对：`rules 通过平台 validate_rules 契约校验: []`，`本地 verify_local 与平台 rule_engine 通过结论一致: local_passed=True, engine_passed=True, score=100.0`。
  - 7. 平台配置核对全部 `[OK]`（`runtime_context=["now","timezone"]`、`max_steps=16, timeout_s=120.0`、DEV/PROD 指针一致、已上架广场）。
  - 8. `/evaluation` 资产登记幂等复用：`dataset_version_id=01a2ba44-ada8-7000-8afa-d41b96f3203e (v1)`，`scorer_version_id=01a2ba44-ae07-7000-9719-bca1b1971131 (v1)`，连续重复调用不产生伪差异或多余版本。
  - 最终输出：`PASSED: 本地规则验收全部通过`。

## 4. 离线评估对照（`run_evaluation.py`）

执行命令：

```bash
python scripts/run_evaluation.py \
  --model-ids 01a2ba46-2a5b-7000-9301-25ff2fb0e863,01a2ba46-2aff-7000-9938-f54c4fe2958e \
  --agent-version-id 01a2ba46-7626-7000-aa42-87814a79b46f \
  --base-url http://localhost:8010 --timeout-s 540 --poll-interval 3
```

关键输出（全程约 18 秒完成终态，脚本总耗时 23.8 秒）：

- 发起：`run_id=01a2ba47-31b7-7004-a4ef-4dd77252c6d5`，绑定数据集 v1 与 RULE 评分器 v1，`unique_input_keys=["report_key"]`（各单元注入唯一 `eval-...` 值，避免报告落盘覆盖）。
- 状态流转：`PENDING (4 pending)` → `RUNNING (4 executing)` → `SUCCESS (4 completed / 0 failed / 0 cancelled)`。
- 报告核对：`ready=True`，报告 `dataset_version_id` / `scorer_version_id` 与发起绑定完全一致，`diff_dimensions=['model']`。
- 验收集（VALIDATION）：`pass_rate=100.00%, avg_score=100.0, passed=2, failed_verdict=0, valid_count=2/2`。
- 调参集（TUNING）：`pass_rate=100.00%, avg_score=100.0, passed=2, failed_verdict=0, valid_count=2/2`。
- 各候选：`model-1 (xingcaifu-mock-a)` 与 `model-2 (xingcaifu-mock-b)` 验收集/调参集通过率均为 100.00%、均分 100.0（各自 Token=14400、LLM 调用=8，均来自完整 `research.save_report` 报告正文规则核验而非最终摘要）。

## 5. 复跑与跨运行对比

调用 `POST /evaluation/runs/01a2ba47-31b7-7004-a4ef-4dd77252c6d5/rerun` 创建复跑批次 `01a2ba47-c2af-7000-a33d-719d1c376f3d`（`source_run_id` 指向原批次），约 18 秒达 `SUCCESS`（4/4 完成）。

- 复跑报告 `ready=True`，验收集通过率 `1.0`。
- `POST /evaluation/reports/compare`（`run_ids=[原批次, 复跑批次]`）：`compatible=True`，`groups=2`，`unique_failures=0`。

## 6. 监控中心普通调用成功率未受评估影响

查询 `GET /api/v1/metrics/runs?kind=INVOKE` 与默认查询 `GET /api/v1/metrics/runs`（默认 `include_preview=false`）：

| 时点 | `kind=INVOKE` total | succeeded | failed | success_rate | 默认查询 total / success_rate |
| --- | --- | --- | --- | --- | --- |
| 普通调用后、离线评估前 | 1 | 1 | 0 | 1.0 | 1 / 1.0 |
| 2 个评估批次（8 个单元）完成后 | 1 | 1 | 0 | 1.0 | 1 / 1.0 |

评估产生的执行 Run 均为 `kind=PREVIEW`（`kind=PREVIEW` 单独查询计数为 42 → 50），未混入普通调用监控分母，普通调用成功率保持 `1.0` 不变。

## 7. 前端「评估中心」4 个 Tab 浏览器核对

环境：Vite dev server `http://127.0.0.1:5172` + 真实 API `:8010`，使用 `playwright-core` + 系统 Chrome（headless）以管理员账号登录核对，结果 **10/10 全部通过**（无未捕获 JS 异常）：

1. 数据集 Tab：展示 `xingcaifu.research.demo`，用例 `nvda_risk_6_12m`（VALIDATION）与 `nvda_plaza_direct_chat`（TUNING）齐全，已生成版本表展示 v1（验收集 1 / 调参集 1）。
2. 评分器 Tab：展示 `xingcaifu.report.rules`（RULE）与 v1 版本，版本快照中可见 `output_source` 为 `research.save_report` / `tool_input`。
3. 评估运行 Tab：列表与详情展示目标批次成功终态、`4/4` 完成进度、候选 `model-1`/`model-2` 与差异维度 `model`。
4. 报告对比 Tab：验收集结论卡 `100.00%` 与调参集独立统计 `100.00%`；「对比本批候选」与跨运行多选（原批次 + 复跑批次）「对比所选运行」均 `compatible=true`，并列展示两组通过率/均分/Token 调用与独有失败清单（0 项），无版本不一致拦截。
5. 监控中心页面可正常打开。

截图与结构化结果保存于本机临时目录 `%TEMP%/xingcaifu-e2e-shots/`（`1-datasets.png` … `6-monitoring.png` 与 `results.json`，未将二进制截图提交进仓库）。
