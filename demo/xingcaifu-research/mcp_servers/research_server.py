"""研究资料模拟 MCP Server（端口 8104）。"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from common import ToolResult, load_fixture, make_server, no_data, ok, serve

m = make_server("xingcaifu-research")

FACT_KEYS = {"ref_id", "fact", "value", "unit", "source", "as_of", "url", "source_type"}


def _fact_fields(item: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if k in FACT_KEYS}


@m.tool(
    name="search_research_reports",
    description="检索 NVDA 相关模拟研报摘要、评级与目标价；可按关键词与评级筛选，无命中返回 NO_DATA。",
    structured_output=True,
)
def search_research_reports(
    query: Annotated[str, Field(description="关键词，如 估值 / 推理 / 供给；留空检索全部")] = "",
    rating: Annotated[str, Field(description="评级，如 买入 / 增持 / 中性；留空不筛选")] = "",
) -> ToolResult:
    fixture = load_fixture("nvda_research.json")
    keyword = query.strip()
    target_rating = rating.strip()
    matched = [
        item
        for item in fixture["reports"]
        if (not target_rating or item["rating"] == target_rating)
        and (
            not keyword
            or keyword in f"{item['title']} {item['summary']} {item['institution']} {item['rating']}"
        )
    ]
    if not matched:
        return no_data(f"未命中研报：query={keyword or '*'} rating={target_rating or '*'}")
    return ok(
        [_fact_fields(item) for item in matched],
        reports=[{k: v for k, v in item.items() if k != "ref_id"} for item in matched],
        count=len(matched),
    )


@m.tool(
    name="get_industry_research",
    description="查询 AI 芯片产业链研究：市场份额、上游 CoWoS/HBM、下游云厂商需求、功率与互联约束。",
    structured_output=True,
)
def get_industry_research(
    segment: Annotated[str, Field(description="产业链环节，如 上游 / 下游 / 互联；留空返回全链")] = "",
) -> ToolResult:
    fixture = load_fixture("nvda_research.json")
    seg = segment.strip()
    if not seg or seg == "全链":
        facts = fixture["industry"]["facts"]
    else:
        keywords = {
            "上游": ("TSMC", "HBM", "供应"),
            "下游": ("云厂商", "市场规模"),
            "互联": ("互联",),
            "竞争": ("份额",),
        }
        terms = keywords.get(seg, (seg,))
        facts = [
            item
            for item in fixture["industry"]["facts"]
            if any(term in item["fact"] for term in terms)
        ]
    if not facts:
        return no_data(f"未找到产业链环节 {seg}")
    return ok(facts, segment=seg or "全链", count=len(facts))


@m.tool(
    name="get_peer_comparison",
    description="查询 AI 加速器竞品对比（AMD、Google TPU、AWS Trainium、Broadcom ASIC、Intel Gaudi）的份额与定位。",
    structured_output=True,
)
def get_peer_comparison(
    peer: Annotated[str, Field(description="竞品名称关键字，如 AMD / TPU / Trainium；留空返回全部")] = "",
) -> ToolResult:
    fixture = load_fixture("nvda_research.json")
    keyword = peer.strip().lower()
    matched = [
        item
        for item in fixture["peers"]
        if not keyword or keyword in item["peer"].lower()
    ]
    if not matched:
        return no_data(f"未找到竞品 {peer}")
    return ok(
        [_fact_fields(item) for item in matched],
        peers=[{k: v for k, v in item.items() if k != "ref_id"} for item in matched],
        count=len(matched),
    )


if __name__ == "__main__":
    serve(m, 8104)
