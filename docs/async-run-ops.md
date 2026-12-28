# 异步执行 Worker 联调与运维

面向 `add-async-run-execution` 变更的部署侧说明：如何在真实 RabbitMQ 上跑通
「API 异步受理 → Outbox 投递 → Worker 消费 → 查询终态 → 取消 / 恢复」。

本地集成测试（`tests/integration/test_async_run.py`）在 service 层模拟 Worker 领取，
不验证 MQ 进程；本文描述的步骤用于验证进程级链路。

## 1. 进程拓扑

| 进程 | 启动命令 | 职责 |
| --- | --- | --- |
| API | `uvicorn agent_platform.main:app --port 8010` | 异步受理写 run + outbox 事件；查询、取消、resume 接口 |
| Outbox 搬运 | `python -m agent_platform.workers.outbox` | 把 `outbox_event` 中的 PENDING 事件按 `event_type` 作 routing key 发到 topic exchange |
| 执行 Worker | `python -m agent_platform.workers.runner` | 声明并消费任务队列，claim run 后执行；续约租约、检查取消标志、心跳注册、失效任务重投 |

三者缺一不可：

- 只起 API：任务停在 `PENDING`（事件堆积在 `outbox_event`）。
- 起 API + outbox：任务进队列但无人消费，状态停在 `QUEUED`，管理台可见消息堆积。
- 起 API + runner、不起 outbox：同样停在 `PENDING`——runner 不读 outbox 表。

`python -m agent_platform.workers.session_purge` 与异步执行无关，可独立启停。

离线评估（`/evaluation/runs`）额外依赖评估协调器：启动 `python -m agent_platform.workers.evaluation_coordinator`
（排障可加 `--once` 单次推进四步状态机；也可用 `pwsh -File scripts\start-worker.ps1 -Role evaluation-coordinator`）。
未启动协调器时，评估批次停在 `PENDING` 且评估单元不派发。

## 2. 启动顺序

```powershell
# 1) 依赖（PG / Redis / RabbitMQ，含管理台 15672）
docker compose -f deploy/docker-compose.dev.yml up -d
docker compose -f deploy/docker-compose.dev.yml ps      # 三个容器 healthy

# 2) 迁移（含 0018_async_run）与引导数据
cd backend
alembic upgrade head
python -m agent_platform.bootstrap

# 3) 依赖自检
python scripts/check_deps.py        # 三个 [OK]

# 4) 三个进程，各开一个终端
uvicorn agent_platform.main:app --port 8010
python -m agent_platform.workers.outbox
python -m agent_platform.workers.runner
```

runner 启动日志应包含 `worker.started`（含 `worker_id`、`max_concurrency`、`queue`），
随后每 `WORKER_HEARTBEAT_INTERVAL_S` 秒写一次 `execution.worker_instance` 心跳。

## 3. 环境变量

完整清单见 [`backend/.env.example`](../backend/.env.example)，异步执行相关：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `WORKER_ENABLED` | `true` | 预留开关；runner 进程本身不读该值（进程存在与否即启停） |
| `WORKER_ID` | `worker-01` | 非 test 环境下实际 id 追加主机名，避免多实例冲突 |
| `WORKER_MAX_CONCURRENCY` | `2` | 同时执行上限，同时作为消费者 `prefetch_count` |
| `WORKER_LEASE_TTL_S` | `60` | run / 会话租约时长 |
| `WORKER_HEARTBEAT_INTERVAL_S` | `15` | 心跳与失效恢复扫描周期；超过 2 倍未上报判离线 |
| `WORKER_LEASE_RENEW_INTERVAL_S` | `10` | 执行期续约周期，**也是取消标志的检查周期** |
| `WORKER_RECOVERY_POLL_INTERVAL_S` | `5` | 保留项，当前失效恢复跟随心跳周期 |
| `TASK_QUEUE_NAME` | `agent_platform.tasks` | 任务队列名 |
| `TASK_ROUTING_KEYS` | `["run.dispatch","run.resume"]` | 队列绑定的 routing key；list 类型必须写 JSON 数组 |

`RABBITMQ_URL` 与 outbox 进程共用同一账号；生产环境请改用独立 vhost 与最小权限账号。

## 4. RabbitMQ 拓扑

| 对象 | 名称 | 类型 | 由谁声明 |
| --- | --- | --- | --- |
| 事件交换机 | `agent_platform.events`（`EVENTS_EXCHANGE`） | topic, durable | outbox 发布时 / runner 消费时 |
| 任务队列 | `agent_platform.tasks`（`TASK_QUEUE_NAME`） | durable | runner |
| 绑定 | `run.dispatch`、`run.resume` → 任务队列 | routing key | runner |
| 死信交换机 | `agent_platform.tasks.dlx` | fanout, durable | runner（`workers/runner.py` 内硬编码） |
| 死信队列 | `agent_platform.tasks.dlq` | durable | runner（同上） |

队列声明带 `x-dead-letter-exchange=agent_platform.tasks.dlx`：处理抛异常且未被 ack 的消息
在 `message.process()` 退出后进 DLQ，避免无限重投打满 CPU。

消息体是 `EventEnvelope.to_dict()` 的整体 JSON，消费端从 `body.payload.run_id` 取任务 id；`run.resume` 额外带 `payload.resume_value`。

管理台核对：http://localhost:15672 （`agent/agent`）→ Queues and Streams →
`agent_platform.tasks` 的 `Consumers` 应 ≥ 1，`Ready`/`Unacked` 在任务完成后应为 0；
`agent_platform.tasks.dlq` 的 `Ready` 应长期为 0。

## 5. 联调验收

### 5.1 拓扑预检（runner 未启动也能跑）

```powershell
cd backend
python scripts/async_run_smoke.py --check-topology
```

按 runner 的同款参数声明 exchange / 队列 / 死信拓扑，并在无消费者时投一条探针消息
验证 `exchange -> 队列` 绑定真的生效（取回后 ack，不留垃圾）。断言：

- 声明成功——若队列已存在但死信参数不同，broker 返回 `PRECONDITION_FAILED`，脚本报失败；
- 队列已绑定全部 routing key；
- 探针消息命中队列（无消费者时才投）；
- DLQ 为空。

`--json` 输出机读结果；`--amqp-url` / `--exchange` / `--routing-keys` / `--queue` / `--dlq`
可覆盖默认值，便于核对非本机 broker。

### 5.2 一键脚本（推荐）

```powershell
cd backend
# agent 需已发布到 DEV；未发布时用 --publish-version-id 指定版本
conda run -n agent-platform python scripts/async_run_smoke.py --agent-code support-bot

# 或直接用 uuid，并顺带检查 outbox 积压（需超级用户 DSN）
python scripts/async_run_smoke.py --agent-id <uuid> --check-db `
  --db-url "postgresql+asyncpg://agent:agent@localhost:5432/agent_platform"

# 机读输出，便于 CI
python scripts/async_run_smoke.py --agent-code support-bot --json
```

脚本依次断言：

1. 登录、定位 Agent、确认目标环境有生效发布（无发布则按 `--publish-version-id` 补发布）。
2. 支线一：`POST /agents/{id}/runs` → 轮询 `GET /runs/{id}` 至终态；
   断言状态路径中出现 `RUNNING`（证明消息**被真实 Worker 消费**，而非仅落库）。
3. 支线二：再提交一次并**立即** `POST /runs/{id}/cancel`，断言终态 `CANCELLED`。
   默认不等 `RUNNING`——快任务（<1s）会在等 `RUNNING` 的空档里跑完，反而错过取消窗口；
   需要验证「`RUNNING` 期协作式停止」时加 `--cancel-when-running`（配慢任务）。
4. 支线三：管理 API 读队列与 DLQ，断言 `Consumers ≥ 1`、`Ready/Unacked = 0`、DLQ 为 0；
   `--check-db` 时额外断言 `outbox_event` 中 `run.*` 无 `PENDING` / `FAILED`。
   队列计数在 run 结束后仍可能短暂非零（outbox 轮询把消息晚投、Worker 正在处理），
   所以排空是**轮询等待**，默认最多 `--drain-wait 20` 秒，超时仍非零才算堆积。

输入变量因 Agent 而异，用 `--input '{"key": "value"}'` 传；缺变量时接口返回
`422 VALIDATION_FAILED` 并带上字段名（如 `variables.day`），据此补齐即可。

退出码：`0` 通过，`2` 前置条件不满足，`3` 链路断言失败。
若 `--timeout` 内未达终态，脚本输出当前状态路径并提示检查 runner 消费者与 outbox 积压。

### 5.3 手工核对（可选）

```sql
-- 队列侧：事件是否已投递
select status, event_type, attempts, last_error, created_at
from platform.outbox_event
where event_type like 'run.%'
order by created_at desc limit 10;

-- 任务侧：所有权与租约（execution.run 没有 created_at，按 started_at 排序）
select id, status, worker_id, attempt_no, lease_expires_at, heartbeat_at,
       cancel_requested_at, queued_at, dispatched_at
from execution.run
order by started_at desc limit 10;

-- Worker 在线情况
select worker_id, hostname, status, running_count, max_concurrency,
       cpu_usage, memory_usage, last_heartbeat
from execution.worker_instance;
```

预期：`dispatched_at` 非空、`attempt_no` 首次为 1、`worker_instance.status = ONLINE` 且
`last_heartbeat` 在 2 倍心跳周期内。

### 5.4 实测记录

2026-12-08，Windows + 本地 docker 依赖（PG/Redis/RabbitMQ），三个进程各一，Agent 取
`weather_code`（DEV 已发布 v7，输入变量 `day`）。结果：

| 项 | 观测 |
| --- | --- |
| 主链路 | `PENDING -> RUNNING -> SUCCESS`，Worker 日志有 `llm.call` SUCCESS（deepseek-flash，≈0.8–1.6s） |
| 取消支线 | 提交后立即取消：`PENDING -> CANCELLED`，Worker 记 `worker.claim_skipped`（取消标志在 claim 时生效） |
| resume | 对已 `SUCCESS` 的 run 调 `POST /runs/{id}/resume` 返回 `409 CONFLICT run is not waiting for input` |
| 队列 | `consumers=1`，结束后 `ready=0 unacked=0`，DLQ 为 0 |
| outbox | 全部 `SENT`，无 `PENDING`/`FAILED`，`attempts=1` |

实测暴露的三个坑（脚本已按此修正）：

1. **等 `RUNNING` 再取消会失败**：快任务在轮询间隔内就跑完（`PENDING -> SUCCESS`），
   取消请求到达时已终态。改为默认立即取消，`--cancel-when-running` 保留给慢任务。
2. **队列计数不能单次采样**：run 已终态后队列仍可能 `unacked=1` 十余秒（outbox 轮询晚投
   + Worker 在途），单次采样会误报"堆积"。改为轮询排空（`--drain-wait`，默认 20s）。
3. **`--input` 要按 Agent 变量填**：漏变量返回 `422`，字段形如 `variables.day`。

## 6. 故障排查

| 现象 | 排查点 |
| --- | --- |
| 受理返回 200 但 run 一直 `PENDING` | outbox 进程未启动，或 `OUTBOX_PUBLISHER_ENABLED=false`；查 `outbox_event` 的 `PENDING` 行与 `last_error` |
| run 停在 `QUEUED` | 管理台 `agent_platform.tasks` 无消费者 → runner 未启动或连接失败；runner 日志找 `worker.started` |
| run 停 `RUNNING` 且不结束 | 执行超时或模型/工具阻塞；`worker_instance.running_count` 与 `lease_expires_at` 确认 Worker 存活 |
| 任务反复被重跑 | 租约过期重投（`attempt_no` 递增）；常见原因是 Worker 卡在续约循环之外，或 `WORKER_LEASE_TTL_S` 小于实际执行环境抖动 |
| 消息进 DLQ | 队列 `agent_platform.tasks.dlq` 有堆积：消息体缺 `payload.run_id`，或 JSON 解析失败；`last_error` 与 runner 异常栈对照 |
| 取消不生效 | `RUNNING` 取消靠 Worker 在 `WORKER_LEASE_RENEW_INTERVAL_S` 周期检查；标志已落库（`cancel_requested_at`）但 Worker 不在线时不会变 `CANCELLED` |
| 发布到 PROD 后异步报无发布 | 异步受理只认目标环境指针，`environments[env]` 为 null 直接拒绝；先 `POST /agents/{id}/releases` |
| `TASK_ROUTING_KEYS` 解析报错 | 该字段是 `list[str]`，环境变量必须是 JSON 数组 `["run.dispatch","run.resume"]` |

## 7. 回滚

1. 停 runner 与 outbox 进程，把异步入口从网关/前端下线。
2. 同步入口 `POST /agents/{id}/invoke` 不依赖 Worker，照常可用。
3. 存量 `RUNNING` 任务重新起 runner 后由租约过期扫描兜底重投；不打算重跑的直接置终态。
4. 数据库迁移 `0018_async_run` 只加列 / 加表，回滚应用版本不必回滚 schema。

## 8. 已知边界

- **创建 Worker 后无 HTTP 查询接口**：`execution.worker_instance` 目前只能查库；
  面向控制台的 Worker 列表接口未包含在本变更内。
- **取消粒度是续约周期**：`RUNNING` 任务在 `WORKER_LEASE_RENEW_INTERVAL_S`（默认 10s）内响应取消；
  Graph Node 内不设协作点。
- **`WAITING` 超时未实现**：暂停任务需人工 resume 或 cancel，超时自动终结留给后续变更。
- **resume 正向链路未做进程级验证**：需要能进入 `WAITING` 的 Agent（人工确认节点），
  当前只验证了状态机拒绝（`409`）与 `run.resume` 绑定存在。正向验证留待具备该能力的环境。
- **不承诺 exactly-once**：outbox 至少一次投递 + 消费失败重投，外部工具副作用需自行幂等。
