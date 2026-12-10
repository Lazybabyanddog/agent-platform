"""insight 上下文的枚举。"""

from __future__ import annotations

from enum import StrEnum


class CallStatus(StrEnum):
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"


class NodeSpanStatus(StrEnum):
    """节点 span 状态：RUNNING 表示已进入未收尾（执行中断时保留原状）。"""

    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
