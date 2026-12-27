"""演示用确定性 OpenAI 兼容模型（127.0.0.1:9000）。

仅用于星财富 Demo 在无外部模型凭据时跑通完整 Runtime 链路：
按对话轮次确定性发起工具调用，并直接使用 fixture 拼装带 [ref_id] 的研究报告。
它不调用真实大模型，也不伪装成真实投研结论。
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

import uvicorn

DEMO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = DEMO_ROOT / "fixtures"
MODEL_NAME = "deepseek-chat-mock"


def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def _facts() -> dict[str, dict[str, Any]]:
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


FACTS = _facts()
META = _load("nvda_report_meta.json")


def _cite(ref_id: str) -> str:
    item = FACTS[ref_id]
    return f"{item['fact']}：**{item['value']} {item['unit']}** [{ref_id}]"


def _last_user(messages: list[dict[str, Any]]) -> str:
    for message in reversed(messages):
        if message.get("role") == "user":
            return str(message.get("content") or "")
    return ""


def _report_key(messages: list[dict[str, Any]]) -> str:
    text = _last_user(messages)
    match = re.search(r"report_key（([A-Za-z0-9_.-]+)）", text)
    return match.group(1) if match else "xingcaifu-plaza"


def _question(messages: list[dict[str, Any]]) -> str:
    text = _last_user(messages)
    match = re.search(r"用户直接对话输入[^\n]*：(.+)", text)
    return match.group(1).strip() if match else ""


def build_report(report_key: str, question: str) -> str:
    news = _load("nvda_news.json")["news"]
    news_by_ref = {item["ref_id"]: item for item in news}
    lines: list[str] = [
        "## 星财富 AI 投研分析报告（演示用模拟数据）",
        "",
        f"> 报告标识：{report_key}；数据截止：{META['as_of']}",
        f"> 数据声明：{META['disclaimer']}",
    ]
    if question:
        lines.append(f"> 直接对话输入：{question}")
    lines.extend([
        "",
        "### 行情表现",
        f"- 最新价格与市值：{_cite('MK-Q-001')}；{_cite('MK-Q-002')}。",
        f"- 52 周区间：{_cite('MK-Q-003')} / {_cite('MK-Q-004')}。",
        f"- 阶段涨跌：{_cite('MK-Q-005')}；{_cite('MK-Q-006')}；月线收盘 {_cite('MK-K-006')}。",
        f"- 相对强弱与波动：{_cite('MK-O-003')}；{_cite('MK-O-004')}。",
        "",
        "### 财务与估值",
        f"- 收入与增长：{_cite('CO-F-001')}；{_cite('CO-F-002')}；{_cite('CO-F-003')}。",
        f"- 盈利与现金：{_cite('CO-F-004')}；{_cite('CO-F-005')}；{_cite('CO-F-008')}；{_cite('CO-F-009')}。",
        f"- 客户结构：{_cite('CO-P-001')}；{_cite('CO-P-004')}。",
        f"- 估值水平：{_cite('CO-V-001')}；{_cite('CO-V-002')}；{_cite('CO-V-005')}；{_cite('CO-V-006')}。",
        "",
        "### 竞争格局与 AI 芯片产业链",
        f"- 市场地位：{_cite('RS-I-001')}；市场规模 {_cite('RS-I-007')}。",
        f"- 上游供给：{_cite('RS-I-002')}；{_cite('RS-I-003')}。",
        f"- 下游需求：{_cite('RS-I-004')}；{_cite('NW-N-005')}。",
        f"- 竞品替代：{_cite('RS-P-001')}；{_cite('RS-P-004')}。",
        f"- 观点交叉验证：乐观观点目标价 {_cite('RS-R-001')}，谨慎观点目标价 {_cite('RS-R-003')}；分歧集中在供给兑现与估值倍数（推断）。",
        "",
        "### 近期重大新闻",
    ])
    for ref_id in [f"NW-N-{i:03d}" for i in range(1, 8)]:
        item = news_by_ref[ref_id]
        lines.append(f"- {item['date']}｜{item['category']}｜{item['sentiment']}｜{item['title']} [{ref_id}]")
    lines.extend([
        f"- 公告核对：{_cite('NW-A-001')}；{_cite('NW-A-002')}。",
        "",
        "### 6–12 个月风险清单",
        f"- **估值风险**：{_cite('CO-V-001')}、{_cite('CO-V-004')}；若增速回落，高倍数面临压缩（推断）。[CO-V-001] [CO-V-004]",
        f"- **经营风险**：{_cite('CO-F-009')}、{_cite('RS-I-002')}、{_cite('RS-I-003')}；存货与上游瓶颈并存，交付节奏存在不确定性（推断）。[CO-F-009] [RS-I-002] [RS-I-003]",
        f"- **市场风险**：{_cite('NW-N-004')}、{_cite('NW-N-007')}；客户自研 ASIC 与资本开支回报验证可能压制采购增速（推断）。[NW-N-004] [NW-N-007]",
        f"- **政策风险**：{_cite('NW-N-002')}、{_cite('NW-N-006')}；出口许可与反垄断问询可能影响交付与生态开放（推断）。[NW-N-002] [NW-N-006]",
        "",
        "### 结论",
        f"- 数据事实：{_cite('CO-F-002')}、{_cite('CO-F-004')}、{_cite('RS-I-001')} 显示经营与份额仍强；{_cite('CO-V-001')} 与 {_cite('NW-N-002')} 提示估值与政策约束。",
        "- 综合判断（推断）：未来 6—12 个月核心变量在于上游供给兑现、云厂商资本开支持续性及政策边界；上述内容仅用于 Agent Runtime 演示，不构成投资建议。",
        "",
        "### 来源附录",
        "| ref_id | 事实摘要 | source | as_of | url |",
        "| --- | --- | --- | --- | --- |",
    ])
    cited = sorted(set(re.findall(r"\[([A-Z]{2}-[A-Z]-\d{3})\]", "\n".join(lines))))
    for ref_id in cited:
        item = FACTS[ref_id]
        lines.append(
            f"| {ref_id} | {item['fact']}: {item['value']} {item['unit']} | {item['source']} | {item['as_of']} | {item['url']} |"
        )
    lines.append("")
    lines.append(f"> {META['disclaimer']}")
    return "\n".join(lines)


def _tool_call(call_id: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
    }


def _completion(messages: list[dict[str, Any]], model: str) -> dict[str, Any]:
    turns = sum(
        1
        for message in messages
        if message.get("role") == "assistant" and message.get("tool_calls")
    )
    prefix = f"call_{uuid.uuid4().hex[:8]}"
    if turns == 0:
        calls = [
            _tool_call(f"{prefix}_1", "research.quote", {"symbol": "NVDA"}),
            _tool_call(f"{prefix}_2", "research.kline", {"symbol": "NVDA", "start_date": "2026-07-01", "end_date": "2026-12-31"}),
            _tool_call(f"{prefix}_3", "research.market_overview", {"benchmark": "NASDAQ100"}),
            _tool_call(f"{prefix}_4", "research.company_profile", {"symbol": "NVDA"}),
            _tool_call(f"{prefix}_5", "research.financial_report", {"symbol": "NVDA", "period": "FY2027 Q3"}),
            _tool_call(f"{prefix}_6", "research.valuation_metrics", {"symbol": "NVDA"}),
            _tool_call(f"{prefix}_7", "research.industry", {"segment": "全链"}),
        ]
        message = {"role": "assistant", "content": "", "tool_calls": calls}
        finish = "tool_calls"
    elif turns == 1:
        calls = [
            _tool_call(f"{prefix}_1", "research.reports", {"query": "", "rating": ""}),
            _tool_call(f"{prefix}_2", "research.financial_news", {"start_date": "2026-10-01", "end_date": "2026-12-31"}),
            _tool_call(f"{prefix}_3", "research.peers", {}),
            _tool_call(f"{prefix}_4", "research.announcements", {"symbol": "NVDA", "start_date": "2026-11-01", "end_date": "2026-12-31"}),
        ]
        message = {"role": "assistant", "content": "", "tool_calls": calls}
        finish = "tool_calls"
    elif turns == 2:
        report_key = _report_key(messages)
        question = _question(messages)
        content = build_report(report_key, question)
        calls = [
            _tool_call(
                f"{prefix}_1",
                "research.save_report",
                {"run_id": report_key, "title": "星财富 AI 投研分析报告（演示用模拟数据）", "content": content},
            )
        ]
        message = {"role": "assistant", "content": "", "tool_calls": calls}
        finish = "tool_calls"
    else:
        report_key = _report_key(messages)
        content = (
            f"已完成 NVDA 投研分析（演示用模拟数据，不构成投资建议）。\n"
            f"报告已通过 research.save_report 落盘，report_key={report_key}，"
            f"包含行情表现、财务与估值、竞争格局与 AI 芯片产业链、近期重大新闻、"
            f"6–12 个月四类风险清单及来源附录，关键数据均附 [ref_id]。"
        )
        message = {"role": "assistant", "content": content}
        finish = "stop"

    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model or MODEL_NAME,
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": {"prompt_tokens": 1200, "completion_tokens": 600, "total_tokens": 1800},
    }


async def _read_body(receive: Any) -> bytes:
    chunks: list[bytes] = []
    while True:
        event = await receive()
        if event["type"] == "http.disconnect":
            break
        chunks.append(event.get("body", b""))
        if not event.get("more_body", False):
            break
    return b"".join(chunks)


async def _respond(send: Any, status: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [(b"content-type", b"application/json; charset=utf-8")],
    })
    await send({"type": "http.response.body", "body": body})


async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
    if scope["type"] == "lifespan":
        while True:
            event = await receive()
            if event["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif event["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return
        return
    if scope["type"] != "http":
        return
    path = scope["path"].rstrip("/")
    method = scope["method"].upper()
    if path == "/v1/models" and method == "GET":
        await _respond(send, 200, {
            "object": "list",
            "data": [{"id": MODEL_NAME, "object": "model", "owned_by": "xingcaifu-demo"}],
        })
        return
    if path == "/v1/chat/completions" and method == "POST":
        payload = json.loads(await _read_body(receive))
        await _respond(send, 200, _completion(payload.get("messages") or [], payload.get("model")))
        return
    await _respond(send, 404, {"error": {"message": "not found"}})


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=9000, log_level="warning")
