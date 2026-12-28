"""Graph 节点 span：把节点函数包一层，进入时压栈并落 span，离开时弹栈并收尾。

栈必须落在节点自己的执行上下文里：LangGraph 的节点跑在独立 task 中，
从事件消费侧设置的 contextvars 传不进去，因此用通用包装而不是事件驱动埋点。
包装不改变节点签名（``functools.wraps`` 保留原签名），节点内部无需感知追踪。
"""

from __future__ import annotations

import functools
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from agent_platform.contexts.execution.domain.ports import (
    NodeSpanFinish,
    NodeSpanRecord,
    NodeSpanRecorder,
)
from agent_platform.shared.logging import get_logger
from agent_platform.shared.spans import (
    new_span_id,
    pop_node_span,
    push_node_span,
    run_root_span_id,
)

logger = get_logger(__name__)

SUCCESS = "SUCCESS"
FAILED = "FAILED"

try:  # pragma: no cover - 依赖版本兜底
    from langgraph.errors import GraphInterrupt
except ImportError:  # pragma: no cover
    GraphInterrupt = None  # type: ignore[assignment, misc]


@dataclass(slots=True)
class _OpenSpan:
    span_id: str
    node_name: str
    inputs: Any
    started_at: datetime
    started: float
    token: Any


class NodeSpanTracker:
    """一次运行内的节点 span 采集器：节点平级，父 span 固定为 run 根。"""

    def __init__(
        self,
        *,
        recorder: NodeSpanRecorder,
        run_id: uuid.UUID,
        trace_id: str,
    ) -> None:
        self._recorder = recorder
        self._run_id = run_id
        self._trace_id = trace_id
        self._root_span_id = run_root_span_id(run_id)
        self._seq = 0
        self._entries: dict[str, int] = {}

    def wrap(
        self, node_name: str, func: Callable[..., Awaitable[Any]]
    ) -> Callable[..., Awaitable[Any]]:
        @functools.wraps(func)
        async def traced(*args: Any, **kwargs: Any) -> Any:
            state = args[0] if args else kwargs.get("state")
            span = await self._open(node_name, state)
            try:
                result = await func(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 - 失败也要收尾
                await self._close(span, status=FAILED, outputs=None, exc=exc)
                raise
            await self._close(span, status=SUCCESS, outputs=result, exc=None)
            return result

        return traced

    async def _open(self, node_name: str, inputs: Any) -> _OpenSpan:
        self._seq += 1
        retry_no = self._entries.get(node_name, 0)
        self._entries[node_name] = retry_no + 1
        span = _OpenSpan(
            span_id=new_span_id(),
            node_name=node_name,
            inputs=inputs,
            started_at=datetime.now(UTC),
            started=time.perf_counter(),
            token=None,
        )
        # 先压栈再落库：落库失败不影响调用归属
        span.token = push_node_span(span.span_id)
        try:
            await self._recorder.record_node_span_start(
                NodeSpanRecord(
                    run_id=self._run_id,
                    trace_id=self._trace_id,
                    span_id=span.span_id,
                    parent_span_id=self._root_span_id,
                    node_name=node_name,
                    seq=self._seq,
                    retry_no=retry_no,
                    started_at=span.started_at,
                    inputs=inputs,
                )
            )
        except Exception:  # noqa: BLE001 - 轨迹是辅助能力
            logger.warning("trace.node_span_start_failed", exc_info=True)
        return span

    async def _close(
        self,
        span: _OpenSpan,
        *,
        status: str,
        outputs: Any,
        exc: BaseException | None,
    ) -> None:
        pop_node_span(span.token)
        if GraphInterrupt is not None and isinstance(exc, GraphInterrupt):
            # 暂停在 interrupt 点：保留未收尾状态，便于区分执行未完成
            return
        latency_ms = int((time.perf_counter() - span.started) * 1000)
        try:
            await self._recorder.record_node_span_finish(
                NodeSpanFinish(
                    span_id=span.span_id,
                    status=status,
                    ended_at=datetime.now(UTC),
                    latency_ms=latency_ms,
                    inputs=span.inputs,
                    outputs=outputs,
                )
            )
        except Exception:  # noqa: BLE001 - 轨迹是辅助能力
            logger.warning("trace.node_span_finish_failed", exc_info=True)


__all__ = ["NodeSpanTracker"]
