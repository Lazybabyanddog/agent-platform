"""Worker 池的只读聚合：把实例列表压成池级概览。

平台级资源，调用方需自行完成访问控制（仅平台管理员）。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from agent_platform.contexts.execution.domain.enums import WorkerStatus
from agent_platform.contexts.execution.infrastructure.tables import WorkerInstance


@dataclass(frozen=True, slots=True)
class WorkerPoolSummary:
    total: int
    online: int
    running: int
    offline: int


def summarize_workers(instances: Sequence[WorkerInstance]) -> WorkerPoolSummary:
    """状态只有 ONLINE/OFFLINE 两态，因此"异常实例"就是离线数。"""
    online = sum(1 for item in instances if item.status == WorkerStatus.ONLINE)
    return WorkerPoolSummary(
        total=len(instances),
        online=online,
        running=sum(item.running_count for item in instances),
        offline=len(instances) - online,
    )
