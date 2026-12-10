"""异步执行进程级联调脚本：API 受理 -> Outbox 投递 -> Worker 消费 -> 查询终态。

与 ``tests/integration/test_async_run.py`` 的区别：集成测试在 service 层模拟 Worker 领取，
本脚本走真实进程链路，用来验证 RabbitMQ 里的消息确实被 ``workers.runner`` 消费。

用法（backend/ 目录，API、outbox、runner 三个进程都已启动）::

    python scripts/async_run_smoke.py --agent-code support-bot
    python scripts/async_run_smoke.py --agent-id <uuid> --env DEV --timeout 180
    python scripts/async_run_smoke.py --agent-code support-bot --skip-cancel
    python scripts/async_run_smoke.py --check-topology     # 只校验拓扑，不调 API

退出码：

- 0：链路全部通过
- 2：前置条件不满足（登录失败、Agent 未发布、队列无消费者）
- 3：链路断言失败（任务未达终态、取消未生效、消息堆积）

输出为纯 ASCII，避免 Windows 控制台编码问题；``--json`` 输出机读结果。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

TERMINAL = {"SUCCESS", "FAILED", "CANCELLED"}
"""Run 终态；到达后不再变化（终态不可逆）。"""

DLX_NAME = "agent_platform.tasks.dlx"
DLQ_NAME = "agent_platform.tasks.dlq"
"""死信拓扑与 ``workers/runner.py`` 中的声明保持一致，漂移会导致 PRECONDITION_FAILED。"""

CANARY_KEY = "run.dispatch"


class PreflightFailure(RuntimeError):
    """前置条件不满足：环境没准备好，不是链路 bug。"""


class SmokeFailure(RuntimeError):
    """链路断言失败：消息没被消费、任务没推进等。"""


@dataclass
class RunTrace:
    run_id: str
    trace_id: str | None = None
    transitions: list[tuple[str, float]] = field(default_factory=list)
    final: dict[str, Any] | None = None

    def record(self, status: str) -> None:
        if not self.transitions or self.transitions[-1][0] != status:
            self.transitions.append((status, time.monotonic()))

    @property
    def path(self) -> str:
        return " -> ".join(item for item, _ in self.transitions)

    @property
    def reached_running(self) -> bool:
        """Worker 是否真的抢到了这个任务（PENDING -> RUNNING 才算走完消费链路）。"""
        return any(item == "RUNNING" for item, _ in self.transitions)


def _log(message: str) -> None:
    print(message, flush=True)


def _api_client(base_url: str, timeout: float) -> httpx.Client:
    return httpx.Client(base_url=f"{base_url.rstrip('/')}/api/v1", timeout=timeout)


def _login(
    client: httpx.Client, *, tenant_code: str, email: str, password: str
) -> dict[str, str]:
    response = client.post(
        "/auth/login",
        json={"tenant_code": tenant_code, "email": email, "password": password},
    )
    if response.status_code != 200:
        raise PreflightFailure(
            f"login failed ({response.status_code}): {response.text[:200]}"
        )
    token = response.json().get("access_token")
    if not token:
        raise PreflightFailure("login response has no access_token")
    return {"Authorization": f"Bearer {token}"}


def _resolve_agent_id(
    client: httpx.Client, headers: dict[str, str], *, agent_id: str | None, agent_code: str | None
) -> str:
    if agent_id:
        return agent_id
    if not agent_code:
        raise PreflightFailure("either --agent-id or --agent-code is required")
    response = client.get("/agents", params={"q": agent_code, "page_size": 50}, headers=headers)
    if response.status_code != 200:
        raise PreflightFailure(f"list agents failed ({response.status_code}): {response.text[:200]}")
    matches = [item for item in response.json().get("items", []) if item.get("code") == agent_code]
    if not matches:
        raise PreflightFailure(f"agent code '{agent_code}' not found")
    return str(matches[0]["id"])


def _ensure_published(
    client: httpx.Client,
    headers: dict[str, str],
    *,
    agent_id: str,
    env: str,
    publish_version_id: str | None,
) -> dict[str, Any]:
    detail = client.get(f"/agents/{agent_id}", headers=headers)
    if detail.status_code != 200:
        raise PreflightFailure(f"get agent failed ({detail.status_code}): {detail.text[:200]}")
    active = (detail.json().get("environments") or {}).get(env)
    if active:
        _log(
            f"[OK]  env {env} uses version {active.get('version_no')} "
            f"(release {active.get('release_id')})"
        )
        return active
    if not publish_version_id:
        raise PreflightFailure(
            f"agent has no release in env {env}; pass --publish-version-id to publish one"
        )
    released = client.post(
        f"/agents/{agent_id}/releases",
        headers=headers,
        json={"agent_version_id": publish_version_id, "env": env},
    )
    if released.status_code not in (200, 201):
        raise PreflightFailure(f"release failed ({released.status_code}): {released.text[:200]}")
    _log(f"[OK]  published version {publish_version_id} to {env}")
    return released.json()


def _submit(
    client: httpx.Client, headers: dict[str, str], *, agent_id: str, env: str, payload: dict[str, Any]
) -> RunTrace:
    response = client.post(f"/agents/{agent_id}/runs", headers=headers, json={"env": env, "input": payload})
    if response.status_code not in (200, 201, 202):
        raise PreflightFailure(f"submit run failed ({response.status_code}): {response.text[:300]}")
    body = response.json()
    trace = RunTrace(run_id=str(body["run_id"]), trace_id=response.headers.get("X-Trace-Id"))
    trace.record(str(body["status"]))
    _log(f"[OK]  submitted run {trace.run_id} (trace {trace.trace_id}) status={body['status']}")
    return trace


def _poll(
    client: httpx.Client,
    headers: dict[str, str],
    trace: RunTrace,
    *,
    timeout_s: float,
    poll_interval: float,
    until: set[str] | None = None,
) -> dict[str, Any]:
    """轮询 run 直到终态（或 ``until`` 中的状态），返回最后一次响应体。"""
    target = TERMINAL if until is None else (TERMINAL | until)
    deadline = time.monotonic() + timeout_s
    while True:
        response = client.get(f"/runs/{trace.run_id}", headers=headers)
        if response.status_code != 200:
            raise PreflightFailure(f"get run failed ({response.status_code}): {response.text[:200]}")
        body = response.json()
        trace.record(str(body["status"]))
        if str(body["status"]) in target:
            trace.final = body
            return body
        if time.monotonic() >= deadline:
            raise SmokeFailure(
                f"run {trace.run_id} not terminal after {timeout_s:.0f}s; "
                f"path={trace.path} hint=check runner consumer / outbox backlog"
            )
        time.sleep(poll_interval)


def _cancel(client: httpx.Client, headers: dict[str, str], run_id: str) -> dict[str, Any]:
    response = client.post(f"/runs/{run_id}/cancel", headers=headers)
    if response.status_code != 200:
        raise SmokeFailure(
            f"cancel failed ({response.status_code}): {response.text[:300]} "
            "hint=run may already be terminal; use a slower agent or --cancel-when-running"
        )
    return response.json()


def _mq_queue(
    queue: str, *, mgmt_url: str, user: str, password: str, timeout: float
) -> dict[str, Any] | None:
    """读 RabbitMQ 管理 API 的队列统计；不可达或不存在返回 None。"""
    url = f"{mgmt_url.rstrip('/')}/api/queues/%2F/{queue}"
    try:
        with httpx.Client(timeout=timeout) as client:
            response = client.get(url, auth=(user, password))
    except httpx.HTTPError as exc:
        _log(f"[WARN] management API unreachable ({type(exc).__name__}); skip queue checks")
        return None
    if response.status_code == 404:
        _log(f"[WARN] queue '{queue}' does not exist yet; is the runner started?")
        return None
    if response.status_code != 200:
        _log(f"[WARN] management API returned {response.status_code} for '{queue}'")
        return None
    return response.json()


def _wait_drained(args: argparse.Namespace) -> tuple[bool, dict[str, Any] | None]:
    """轮询队列直到 ready/unacked 归零；超时返回最后一次快照与 False。"""
    deadline = time.monotonic() + max(args.drain_wait, 1.0)
    stats: dict[str, Any] | None = None
    while True:
        stats = _mq_queue(
            args.queue,
            mgmt_url=args.mgmt_url,
            user=args.mgmt_user,
            password=args.mgmt_password,
            timeout=args.http_timeout,
        )
        if stats is None:
            return False, None
        if not int(stats.get("messages_ready", 0)) and not int(
            stats.get("messages_unacknowledged", 0)
        ):
            return True, stats
        if time.monotonic() >= deadline:
            return False, stats
        time.sleep(1.0)


async def _outbox_counts(dsn: str) -> dict[str, int]:
    """按状态统计 run.* 事件，用于区分「没投递」和「投递了但没被消费」。"""
    import asyncpg

    conn = await asyncpg.connect(dsn=dsn.replace("postgresql+asyncpg://", "postgresql://"), timeout=5)
    try:
        rows = await conn.fetch(
            "select status::text as status, count(*) as total "
            "from platform.outbox_event where event_type like 'run.%' group by 1 order by 1"
        )
    finally:
        await conn.close()
    return {row["status"]: int(row["total"]) for row in rows}


def _context(args: argparse.Namespace) -> dict[str, Any]:
    if not args.input:
        return {"question": "async smoke"}
    try:
        payload = json.loads(args.input)
    except json.JSONDecodeError as exc:
        raise PreflightFailure(
            f"--input is not valid JSON ({exc}); shell escaping often mangles quotes, "
            'pass it as \'{"key": "value"}\''
        ) from exc
    if not isinstance(payload, dict):
        raise PreflightFailure("--input must be a JSON object")
    return payload


def run(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    report: dict[str, Any] = {"ok": False, "checks": []}
    payload = _context(args)

    def check(name: str, ok: bool, detail: str = "") -> None:
        report["checks"].append({"name": name, "ok": ok, "detail": detail})
        _log(f"[{'OK' if ok else 'FAIL'}]  {name}{(' - ' + detail) if detail else ''}")

    with _api_client(args.base_url, args.http_timeout) as client:
        headers = _login(
            client,
            tenant_code=args.tenant_code,
            email=args.email,
            password=args.password,
        )
        _log(f"[OK]  logged in as {args.email} @ {args.tenant_code}")
        agent_id = _resolve_agent_id(
            client, headers, agent_id=args.agent_id, agent_code=args.agent_code
        )
        _log(f"[OK]  agent {agent_id}")
        version = _ensure_published(
            client,
            headers,
            agent_id=agent_id,
            env=args.env,
            publish_version_id=args.publish_version_id,
        )
        report["agent_id"] = agent_id
        report["release"] = version

        # --- 支线 1：受理 -> Worker 消费 -> 终态 ---
        main_trace = _submit(client, headers, agent_id=agent_id, env=args.env, payload=payload)
        final = _poll(
            client,
            headers,
            main_trace,
            timeout_s=args.timeout,
            poll_interval=args.poll_interval,
        )
        report["run"] = {
            "run_id": main_trace.run_id,
            "trace_id": main_trace.trace_id,
            "path": main_trace.path,
            "status": final["status"],
            "output": final.get("output"),
            "error": final.get("error"),
        }
        check(
            "worker consumed dispatch",
            main_trace.reached_running,
            f"path={main_trace.path}",
        )
        check(
            "run reached terminal state",
            final["status"] in {"SUCCESS", "FAILED"},
            f"status={final['status']}",
        )
        if final["status"] == "FAILED":
            _log(f"[WARN] run failed: {json.dumps(final.get('error'), ensure_ascii=False)[:400]}")

        # --- 支线 2：取消 ---
        # 默认提交后立即取消：快任务可能在一个轮询周期内跑完，先等 RUNNING 反而错过取消窗口。
        # 需要验证「RUNNING 期协作式停止」时用 --cancel-when-running（适合慢任务）。
        cancel_trace: RunTrace | None = None
        if not args.skip_cancel:
            cancel_trace = _submit(client, headers, agent_id=agent_id, env=args.env, payload=payload)
            if args.cancel_when_running:
                try:
                    _poll(
                        client,
                        headers,
                        cancel_trace,
                        timeout_s=args.cancel_wait,
                        poll_interval=args.poll_interval,
                        until={"RUNNING"},
                    )
                except SmokeFailure:
                    _log(f"[WARN] cancel target path={cancel_trace.path} before request")
            _log(f"[INFO] cancel target status={cancel_trace.transitions[-1][0]}")
            _cancel(client, headers, cancel_trace.run_id)
            cancelled = _poll(
                client,
                headers,
                cancel_trace,
                timeout_s=args.timeout,
                poll_interval=args.poll_interval,
            )
            report["cancel_run"] = {
                "run_id": cancel_trace.run_id,
                "path": cancel_trace.path,
                "status": cancelled["status"],
            }
            check(
                "cancel reached CANCELLED",
                cancelled["status"] == "CANCELLED",
                f"path={cancel_trace.path}",
            )

        # --- 支线 3：队列健康（管理 API + 可选 DB） ---
        # outbox 是轮询扫描表，消息可能在 run 结束后才落地；单次采样会把 in-flight 误判成堆积，
        # 因此轮询等待排空，超过 --settle 仍有残留才算失败。
        drained, queue_stats = _wait_drained(args)
        if queue_stats is not None:
            consumers = int(queue_stats.get("consumers", 0))
            ready = int(queue_stats.get("messages_ready", 0))
            unacked = int(queue_stats.get("messages_unacknowledged", 0))
            report["queue"] = {
                "name": args.queue,
                "consumers": consumers,
                "messages_ready": ready,
                "messages_unacknowledged": unacked,
            }
            check("queue has consumer", consumers >= 1, f"consumers={consumers}")
            check("queue drained", drained, f"ready={ready} unacked={unacked}")
        dlq_stats = _mq_queue(
            args.dlq,
            mgmt_url=args.mgmt_url,
            user=args.mgmt_user,
            password=args.mgmt_password,
            timeout=args.http_timeout,
        )
        if dlq_stats is not None:
            dlq_messages = int(dlq_stats.get("messages", 0))
            report["dlq"] = {"name": args.dlq, "messages": dlq_messages}
            check("dead letter queue empty", dlq_messages == 0, f"messages={dlq_messages}")

        if args.check_db:
            dsn = args.db_url or os.environ.get("MIGRATION_DATABASE_URL", "")
            if not dsn:
                _log("[WARN] --check-db needs --db-url or MIGRATION_DATABASE_URL; skip")
            else:
                counts = asyncio.run(_outbox_counts(dsn))
                report["outbox"] = counts
                check("outbox has no FAILED run events", counts.get("FAILED", 0) == 0, f"{counts}")
                check("outbox has no PENDING run events", counts.get("PENDING", 0) == 0, f"{counts}")

    report["ok"] = all(item["ok"] for item in report["checks"])
    return (0 if report["ok"] else 3), report


async def _topology_check(
    *,
    amqp_url: str,
    exchange_name: str,
    queue_name: str,
    routing_keys: list[str],
    dlq_name: str,
) -> dict[str, Any]:
    """按 ``workers/runner.py`` 的同款参数声明拓扑，验证 broker 侧配置能否对齐。

    参数与 runner 不一致时（例如队列已存在但死信参数不同）broker 会返回
    ``PRECONDITION_FAILED``，这正是启动前要提前暴露的问题。
    """
    import aio_pika

    info: dict[str, Any] = {}
    connection = await aio_pika.connect_robust(amqp_url, timeout=5)
    channel = await connection.channel()
    try:
        exchange = await channel.declare_exchange(
            exchange_name, aio_pika.ExchangeType.TOPIC, durable=True
        )
        dlx = await channel.declare_exchange(DLX_NAME, aio_pika.ExchangeType.FANOUT, durable=True)
        dlq = await channel.declare_queue(dlq_name, durable=True)
        await dlq.bind(dlx)
        queue = await channel.declare_queue(
            queue_name, durable=True, arguments={"x-dead-letter-exchange": DLX_NAME}
        )
        for key in routing_keys:
            await queue.bind(exchange, routing_key=key)
        declared = queue.declaration_result
        info["queue"] = {
            "name": queue_name,
            "consumers": declared.consumer_count,
            "messages": declared.message_count,
        }
        info["bindings"] = list(routing_keys)
        # 没有消费者时投一条探针消息，验证 exchange -> queue 绑定真的生效，随后取回并 ack
        if declared.consumer_count == 0:
            await exchange.publish(
                aio_pika.Message(
                    body=b'{"event_type": "run.dispatch", "probe": true}',
                    content_type="application/json",
                ),
                routing_key=CANARY_KEY,
            )
            message = await queue.get(timeout=5, fail=False)
            if message is None:
                info["canary"] = "lost"
            else:
                await message.ack()
                info["canary"] = "routed"
        else:
            info["canary"] = "skipped: consumers attached"
        info["dlq_messages"] = int(dlq.declaration_result.message_count)
    finally:
        await connection.close()
    return info


def _run_topology(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    report: dict[str, Any] = {"mode": "topology", "ok": False, "checks": []}

    def check(name: str, ok: bool, detail: str = "") -> None:
        report["checks"].append({"name": name, "ok": ok, "detail": detail})
        _log(f"[{'OK' if ok else 'FAIL'}]  {name}{(' - ' + detail) if detail else ''}")

    try:
        routing_keys = json.loads(args.routing_keys)
        if not isinstance(routing_keys, list):
            raise ValueError("routing keys must be a JSON array")
        info = asyncio.run(
            _topology_check(
                amqp_url=args.amqp_url,
                exchange_name=args.exchange,
                queue_name=args.queue,
                routing_keys=[str(key) for key in routing_keys],
                dlq_name=args.dlq,
            )
        )
    except Exception as exc:  # noqa: BLE001 - 诊断模式要打印任何 broker 异常
        check("topology declared", False, f"{type(exc).__name__}: {str(exc)[:200]}")
        return 3, report
    report["topology"] = info
    check("topology declared", True, f"queue={args.queue} exchange={args.exchange}")
    check("queue bound to all routing keys", len(info["bindings"]) >= 1, f"{info['bindings']}")
    check(
        "canary message routed",
        info["canary"] in {"routed", "skipped: consumers attached"},
        info["canary"],
    )
    check("dead letter queue empty", info["dlq_messages"] == 0, f"messages={info['dlq_messages']}")
    report["ok"] = all(item["ok"] for item in report["checks"])
    return (0 if report["ok"] else 3), report


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Async run end-to-end smoke against real RabbitMQ")
    parser.add_argument("--base-url", default="http://localhost:8010", help="API base url")
    parser.add_argument("--tenant-code", default="default")
    parser.add_argument("--email", default=os.environ.get("BOOTSTRAP_ADMIN_EMAIL", "admin@example.com"))
    parser.add_argument(
        "--password", default=os.environ.get("BOOTSTRAP_ADMIN_PASSWORD", "ChangeMe123!")
    )
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--agent-id", help="agent uuid to run")
    target.add_argument("--agent-code", help="agent code to resolve via GET /agents")
    parser.add_argument(
        "--check-topology",
        action="store_true",
        help="only verify broker topology declaration (no API calls, runner may be stopped)",
    )
    parser.add_argument(
        "--amqp-url",
        default=os.environ.get("RABBITMQ_URL", "amqp://agent:agent@localhost:5672/"),
    )
    parser.add_argument(
        "--exchange", default=os.environ.get("EVENTS_EXCHANGE", "agent_platform.events")
    )
    parser.add_argument(
        "--routing-keys",
        default=os.environ.get("TASK_ROUTING_KEYS", '["run.dispatch","run.resume"]'),
        help="JSON array of routing keys bound to the task queue",
    )
    parser.add_argument("--env", default="DEV", choices=["DEV", "TEST", "PROD"])
    parser.add_argument("--input", default='{"question": "async smoke"}', help="JSON object")
    parser.add_argument(
        "--publish-version-id",
        help="publish this version to --env when the env has no active release",
    )
    parser.add_argument("--timeout", type=float, default=120.0, help="per-run wall clock limit (s)")
    parser.add_argument("--cancel-wait", type=float, default=30.0, help="wait for RUNNING before cancel (s)")
    parser.add_argument(
        "--cancel-when-running",
        action="store_true",
        help="wait for RUNNING before cancel (only meaningful for slow runs)",
    )
    parser.add_argument(
        "--drain-wait",
        type=float,
        default=20.0,
        help="max seconds to wait for queue ready/unacked to reach 0 (outbox polls, expect lag)",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=0.5,
        help="status poll interval (s); keep small so fast runs are still sampled",
    )
    parser.add_argument("--http-timeout", type=float, default=10.0)
    parser.add_argument("--skip-cancel", action="store_true", help="only check submit-to-terminal")
    parser.add_argument("--mgmt-url", default="http://localhost:15672", help="RabbitMQ management API")
    parser.add_argument("--mgmt-user", default=os.environ.get("RABBITMQ_USER", "agent"))
    parser.add_argument("--mgmt-password", default=os.environ.get("RABBITMQ_PASS", "agent"))
    parser.add_argument("--queue", default=os.environ.get("TASK_QUEUE_NAME", "agent_platform.tasks"))
    parser.add_argument("--dlq", default=DLQ_NAME)
    parser.add_argument("--check-db", action="store_true", help="also inspect outbox backlog")
    parser.add_argument("--db-url", help="superuser DSN for outbox checks (RLS bypass)")
    parser.add_argument("--json", action="store_true", help="print machine-readable report")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        if args.check_topology:
            code, report = _run_topology(args)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            _log("[DONE] topology checked" if code == 0 else "[FAIL]  topology mismatch")
            return code
        code, report = run(args)
    except PreflightFailure as exc:
        _log(f"[FAIL]  preflight: {exc}")
        if args.json:
            print(json.dumps({"ok": False, "preflight": str(exc)}, ensure_ascii=False))
        return 2
    except SmokeFailure as exc:
        _log(f"[FAIL]  {exc}")
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 3
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    if code == 0:
        _log("[DONE] async run chain verified")
    return code


if __name__ == "__main__":
    sys.exit(main())
