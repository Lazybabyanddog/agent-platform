"""校验五个模拟 MCP Server 的 14 个工具契约、无状态确定性与业务终态。"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_servers"))
from common import NO_DATA, SOURCE_TYPE, TERMINAL_STATUSES  # noqa: E402

DEMO_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = DEMO_ROOT / "output"
JOBS_DIR = OUTPUT_DIR / "jobs"

EXPECTED: dict[int, dict[str, dict]] = {
    8101: {
        "get_realtime_quote": {},
        "get_historical_kline": {"start_date": "2026-07-01", "end_date": "2026-12-31"},
        "get_market_overview": {},
    },
    8102: {
        "get_company_profile": {},
        "get_financial_report": {},
        "get_valuation_metrics": {},
    },
    8103: {
        "search_financial_news": {},
        "get_company_announcements": {},
    },
    8104: {
        "search_research_reports": {},
        "get_industry_research": {},
        "get_peer_comparison": {},
    },
    8105: {
        "save_research_report": {
            "run_id": "contract-check",
            "title": "契约自检",
            "content": "## 行情表现\n契约自检内容 [MK-Q-001]",
        },
        "export_report_pdf": {"run_id": "contract-check", "title": "契约自检"},
        "query_report_job": {"task_id": "export-contract-check"},
    },
}

FACT_REQUIRED = {"ref_id", "fact", "value", "unit", "source", "as_of", "url", "source_type"}


async def _session_call(port: int, method: str, **kwargs):
    url = f"http://127.0.0.1:{port}/mcp"
    async with streamablehttp_client(url, timeout=10) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await getattr(session, method)(**kwargs)


async def check_port(port: int, tools: dict[str, dict]) -> int:
    listing = await _session_call(port, "list_tools")
    found = {tool.name: tool for tool in listing.tools}
    assert set(found) == set(tools), f"port {port}: tools mismatch {set(found)} vs {set(tools)}"
    for name, args in tools.items():
        tool = found[name]
        assert isinstance(getattr(tool, "inputSchema", None), dict), f"{name}: missing inputSchema"
        assert tool.inputSchema.get("type") == "object", f"{name}: bad inputSchema"
        assert isinstance(getattr(tool, "outputSchema", None), dict), f"{name}: missing outputSchema"

        started = time.perf_counter()
        first = await _session_call(port, "call_tool", name=name, arguments=args)
        assert not first.isError, f"{name}: remote error {first.content[0].text[:200]}"
        latency = time.perf_counter() - started
        assert latency < 60, f"{name}: took {latency:.1f}s"
        second = await _session_call(port, "call_tool", name=name, arguments=args)
        assert not second.isError, f"{name}: second call failed"
        payload = json.loads(first.content[0].text)
        payload_again = json.loads(second.content[0].text)
        assert payload == payload_again, f"{name}: stateless determinism failed"
        assert payload["status"] in TERMINAL_STATUSES, f"{name}: bad status {payload['status']}"
        for fact in payload.get("facts", []):
            assert FACT_REQUIRED <= set(fact), f"{name}: incomplete fact {fact}"
            assert fact["source_type"] == SOURCE_TYPE, f"{name}: bad source_type"
        print(f"  [OK] {name:26s} latency={latency * 1000:.0f}ms facts={len(payload.get('facts', []))}")

    if port == 8101:
        empty = await _session_call(
            port,
            "call_tool",
            name="get_historical_kline",
            arguments={"start_date": "2020-01-01", "end_date": "2020-02-01"},
        )
        payload = json.loads(empty.content[0].text)
        assert payload["status"] == NO_DATA and payload["reason"], "NO_DATA terminal failed"
        print("  [OK] get_historical_kline (NO_DATA terminal)")
    return len(tools)


def _cleanup() -> None:
    for path in [
        OUTPUT_DIR / "contract-check.md",
        OUTPUT_DIR / "contract-check.pdf",
        JOBS_DIR / "export-contract-check.json",
    ]:
        path.unlink(missing_ok=True)


async def main() -> None:
    total = 0
    for port, tools in EXPECTED.items():
        print(f"port {port}:")
        total += await check_port(port, tools)
    _cleanup()
    print(f"MCP contract check passed: {total} tools across {len(EXPECTED)} servers")


if __name__ == "__main__":
    asyncio.run(main())
