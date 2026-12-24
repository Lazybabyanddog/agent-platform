from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from agent_platform.shared.hashing import config_hash


def case_digest(case: dict[str, Any]) -> str:
    payload = {
        "key": case["key"],
        "input": case["input"],
        "expected_behavior": case["expected_behavior"],
        "tags": sorted(set(case["tags"])),
        "scenarios": sorted(set(case["scenarios"])),
        "partitions": sorted({str(partition) for partition in case["partitions"]}),
        "status": str(getattr(case["status"], "value", case["status"])),
    }
    return config_hash(payload)


def dataset_digest(cases: Iterable[dict[str, Any]]) -> str:
    return config_hash(sorted(case_digest(case) for case in cases))
