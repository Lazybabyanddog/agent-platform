"""Worker 池级汇总：空池、在线/离线混合与执行中任务的加总口径。"""

from __future__ import annotations

from datetime import UTC, datetime

from agent_platform.contexts.execution.application.worker_service import summarize_workers
from agent_platform.contexts.execution.domain.enums import WorkerStatus
from agent_platform.contexts.execution.infrastructure.tables import WorkerInstance


def _worker(worker_id: str, *, status: WorkerStatus, running: int) -> WorkerInstance:
    return WorkerInstance(
        worker_id=worker_id,
        hostname=f"{worker_id}.local",
        status=status,
        max_concurrency=4,
        running_count=running,
        last_heartbeat=datetime.now(UTC),
    )


def test_summary_of_empty_pool() -> None:
    summary = summarize_workers([])
    assert (summary.total, summary.online, summary.running, summary.offline) == (0, 0, 0, 0)


def test_summary_counts_offline_as_abnormal() -> None:
    summary = summarize_workers(
        [
            _worker("w1", status=WorkerStatus.ONLINE, running=2),
            _worker("w2", status=WorkerStatus.ONLINE, running=1),
            _worker("w3", status=WorkerStatus.OFFLINE, running=0),
        ]
    )
    assert summary.total == 3
    assert summary.online == 2
    assert summary.offline == 1
    # 执行中任务是各实例加总，离线上报的残留计数也计入（与实例卡片一致）
    assert summary.running == 3
