"""节点 span 采集：栈配对、父子归属、循环次数与失败收尾。"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from agent_platform.contexts.execution.domain.ports import NodeSpanFinish, NodeSpanRecord
from agent_platform.contexts.execution.runtime.span_tracker import NodeSpanTracker
from agent_platform.shared.spans import current_node_span_id, run_root_span_id

RUN_ID = uuid.uuid4()
TRACE_ID = "trace-unit"


class FakeRecorder:
    def __init__(self) -> None:
        self.started: list[NodeSpanRecord] = []
        self.finished: list[NodeSpanFinish] = []

    async def record_node_span_start(self, record: NodeSpanRecord) -> None:
        self.started.append(record)

    async def record_node_span_finish(self, finish: NodeSpanFinish) -> None:
        self.finished.append(finish)


class BoomError(RuntimeError):
    pass


async def test_stack_pairs_within_node_lifetime() -> None:
    recorder = FakeRecorder()
    tracker = NodeSpanTracker(recorder=recorder, run_id=RUN_ID, trace_id=TRACE_ID)
    seen: list[str | None] = []

    async def node(state: dict[str, Any]) -> dict[str, Any]:
        seen.append(current_node_span_id())
        return {"ok": True}

    wrapped = tracker.wrap("render", node)
    assert current_node_span_id() is None

    await wrapped({"input": {}})

    assert len(recorder.started) == 1
    assert seen == [recorder.started[0].span_id]
    # 离开节点后栈复原
    assert current_node_span_id() is None


async def test_span_records_topology_and_loop_counter() -> None:
    recorder = FakeRecorder()
    tracker = NodeSpanTracker(recorder=recorder, run_id=RUN_ID, trace_id=TRACE_ID)

    async def node(state: dict[str, Any]) -> dict[str, Any]:
        return {"step": state.get("step", 0) + 1}

    wrapped = tracker.wrap("llm", node)
    await wrapped({"step": 0})
    await wrapped({"step": 1})

    first, second = recorder.started
    assert [item.seq for item in (first, second)] == [1, 2]
    assert [item.retry_no for item in (first, second)] == [0, 1]
    # 节点平级：父 span 都是 run 根
    assert {item.parent_span_id for item in (first, second)} == {run_root_span_id(RUN_ID)}
    assert [item.status for item in recorder.finished] == ["SUCCESS", "SUCCESS"]
    assert all(item.ended_at is not None for item in recorder.finished)
    assert all(item.latency_ms >= 0 for item in recorder.finished)


async def test_failure_still_closes_span() -> None:
    recorder = FakeRecorder()
    tracker = NodeSpanTracker(recorder=recorder, run_id=RUN_ID, trace_id=TRACE_ID)

    async def node(state: dict[str, Any]) -> dict[str, Any]:
        raise BoomError("boom")

    with pytest.raises(BoomError):
        await tracker.wrap("tools", node)({"input": {}})

    assert len(recorder.finished) == 1
    assert recorder.finished[0].status == "FAILED"
    assert current_node_span_id() is None


async def test_record_failure_does_not_break_execution() -> None:
    class BrokenRecorder(FakeRecorder):
        async def record_node_span_start(self, record: NodeSpanRecord) -> None:
            raise RuntimeError("db down")

    tracker = NodeSpanTracker(recorder=BrokenRecorder(), run_id=RUN_ID, trace_id=TRACE_ID)

    async def node(state: dict[str, Any]) -> dict[str, Any]:
        assert current_node_span_id() is not None
        return {"ok": True}

    assert await tracker.wrap("render", node)({}) == {"ok": True}
