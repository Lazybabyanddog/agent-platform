"""模拟 MCP Server 共享基础设施：fixture 加载、来源元数据与业务终态。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import uvicorn
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field

DEMO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = DEMO_ROOT / "fixtures"
OUTPUT_DIR = DEMO_ROOT / "output"

SOURCE_TYPE = "MOCK_FIXTURE"
SUCCESS = "SUCCESS"
NO_DATA = "NO_DATA"
DONE = "DONE"
FAILED = "FAILED"
NOT_FOUND = "NOT_FOUND"

TERMINAL_STATUSES = [SUCCESS, NO_DATA, DONE, FAILED, NOT_FOUND]


class ToolResult(BaseModel):
    """所有模拟工具统一的输出契约，便于输出 Schema 校验与来源追溯。"""

    status: str = Field(description=f"执行状态：{', '.join(TERMINAL_STATUSES)}")
    reason: str | None = Field(default=None, description="无数据或失败原因")
    source_type: str = Field(default=SOURCE_TYPE, description="数据来源类型，模拟数据固定为 MOCK_FIXTURE")
    as_of: str | None = Field(default=None, description="数据截止日期")
    facts: list[dict[str, Any]] = Field(default_factory=list, description="带 ref_id 与来源元数据的事实条目")
    data: dict[str, Any] = Field(default_factory=dict, description="结构化补充数据")


def load_fixture(name: str) -> dict[str, Any]:
    path = FIXTURES_DIR / name
    return json.loads(path.read_text(encoding="utf-8"))


def make_fact(
    *,
    ref_id: str,
    fact: str,
    value: Any,
    unit: str,
    source: str,
    as_of: str,
    url: str,
) -> dict[str, Any]:
    return {
        "ref_id": ref_id,
        "fact": fact,
        "value": value,
        "unit": unit,
        "source": source,
        "as_of": as_of,
        "url": url,
        "source_type": SOURCE_TYPE,
    }


def ok(facts: list[dict[str, Any]], **data: Any) -> ToolResult:
    as_of = None
    for item in facts:
        as_of = item.get("as_of")
        break
    return ToolResult(status=SUCCESS, as_of=as_of, facts=facts, data=data)


def no_data(reason: str) -> ToolResult:
    return ToolResult(status=NO_DATA, reason=reason, facts=[])


def make_server(name: str) -> FastMCP:
    return FastMCP(name, host="127.0.0.1", port=0, stateless_http=True)


def serve(server: FastMCP, port: int) -> None:
    uvicorn.run(server.streamable_http_app(), host="127.0.0.1", port=port, log_level="warning")


def all_facts() -> dict[str, dict[str, Any]]:
    """汇总所有 fixture 中的事实条目，按 ref_id 索引（供本地验收脚本使用）。"""
    index: dict[str, dict[str, Any]] = {}

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "ref_id" in node and "fact" in node:
                index[node["ref_id"]] = node
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for path in sorted(FIXTURES_DIR.glob("*.json")):
        walk(json.loads(path.read_text(encoding="utf-8")))
    return index


__all__ = [
    "DEMO_ROOT",
    "FIXTURES_DIR",
    "OUTPUT_DIR",
    "SOURCE_TYPE",
    "SUCCESS",
    "NO_DATA",
    "DONE",
    "FAILED",
    "NOT_FOUND",
    "TERMINAL_STATUSES",
    "ToolResult",
    "load_fixture",
    "make_fact",
    "ok",
    "no_data",
    "make_server",
    "serve",
    "all_facts",
]
