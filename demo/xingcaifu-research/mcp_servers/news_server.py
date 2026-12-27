"""新闻资讯模拟 MCP Server（端口 8103）。"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from common import ToolResult, load_fixture, make_server, no_data, ok, serve

m = make_server("xingcaifu-news")


def _fact_fields(item: dict[str, Any]) -> dict[str, Any]:
    keys = {"ref_id", "fact", "value", "unit", "source", "as_of", "url", "source_type"}
    return {k: v for k, v in item.items() if k in keys}


@m.tool(
    name="search_financial_news",
    description="按关键词、日期区间与分类检索 NVDA 相关财经新闻与舆情，返回带 ref_id 的事实条目；无命中返回 NO_DATA。",
    structured_output=True,
)
def search_financial_news(
    query: Annotated[str, Field(description="关键词，如 出口管制 / 资本开支 / ASIC；留空检索全部")] = "",
    start_date: Annotated[str, Field(description="起始日期 YYYY-MM-DD")] = "2026-01-01",
    end_date: Annotated[str, Field(description="结束日期 YYYY-MM-DD")] = "2026-12-31",
    category: Annotated[str, Field(description="分类，如 财报 / 政策 / 产业链；留空不筛选")] = "",
) -> ToolResult:
    fixture = load_fixture("nvda_news.json")
    keyword = query.strip()
    cat = category.strip()
    matched = []
    for item in fixture["news"]:
        if not (start_date <= item["date"] <= end_date):
            continue
        if cat and cat != item["category"]:
            continue
        if keyword and keyword not in f"{item['title']} {item['summary']} {item['category']}":
            continue
        matched.append(item)
    if not matched:
        return no_data(f"未命中新闻：query={keyword or '*'} category={cat or '*'} {start_date}~{end_date}")
    facts = [_fact_fields(item) for item in matched]
    return ok(
        facts,
        items=[{k: v for k, v in item.items() if k != "ref_id"} for item in matched],
        count=len(matched),
    )


@m.tool(
    name="get_company_announcements",
    description="按日期区间查询 NVDA 公司公告（业绩、回购、产能协议与季报），返回带 ref_id 的事实条目。",
    structured_output=True,
)
def get_company_announcements(
    symbol: Annotated[str, Field(description="股票代码，如 NVDA")] = "NVDA",
    start_date: Annotated[str, Field(description="起始日期 YYYY-MM-DD")] = "2026-01-01",
    end_date: Annotated[str, Field(description="结束日期 YYYY-MM-DD")] = "2026-12-31",
) -> ToolResult:
    fixture = load_fixture("nvda_news.json")
    if symbol.upper() != fixture["symbol"]:
        return no_data(f"模拟公告库仅包含 {fixture['symbol']}，未找到 {symbol}")
    matched = [
        item
        for item in fixture["announcements"]
        if start_date <= item["date"] <= end_date
    ]
    if not matched:
        return no_data(f"{start_date}~{end_date} 区间内无公司公告")
    return ok(
        [_fact_fields(item) for item in matched],
        items=[{k: v for k, v in item.items() if k != "ref_id"} for item in matched],
        count=len(matched),
    )


if __name__ == "__main__":
    serve(m, 8103)
