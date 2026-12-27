"""行情数据模拟 MCP Server（端口 8101）。"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from common import ToolResult, load_fixture, make_server, no_data, ok, serve

m = make_server("xingcaifu-market")


@m.tool(
    name="get_realtime_quote",
    description="查询 NVDA 最新行情报价、市值、52 周高低、涨跌幅与成交量；返回带 ref_id 与来源元数据的事实列表。",
    structured_output=True,
)
def get_realtime_quote(
    symbol: Annotated[str, Field(description="股票代码，如 NVDA")] = "NVDA",
) -> ToolResult:
    fixture = load_fixture("nvda_market.json")
    if symbol.upper() != fixture["symbol"]:
        return no_data(f"模拟行情库仅包含 {fixture['symbol']}，未找到 {symbol}")
    quote = fixture["quote"]
    return ok(quote["facts"], quote={k: v for k, v in quote.items() if k != "facts"})


@m.tool(
    name="get_historical_kline",
    description="查询 NVDA 指定日期区间的月线走势与成交量；区间无数据时返回 NO_DATA 业务终态。",
    structured_output=True,
)
def get_historical_kline(
    symbol: Annotated[str, Field(description="股票代码，如 NVDA")] = "NVDA",
    start_date: Annotated[str, Field(description="起始日期 YYYY-MM-DD")] = "2026-07-01",
    end_date: Annotated[str, Field(description="结束日期 YYYY-MM-DD")] = "2026-12-31",
) -> ToolResult:
    fixture = load_fixture("nvda_market.json")
    if symbol.upper() != fixture["symbol"]:
        return no_data(f"模拟行情库仅包含 {fixture['symbol']}，未找到 {symbol}")
    bars = [bar for bar in fixture["kline"] if start_date <= bar["date"] <= end_date]
    if not bars:
        return no_data(f"{start_date}~{end_date} 区间内无月线数据")
    facts = [
        {k: v for k, v in bar.items() if k in {"ref_id", "fact", "value", "unit", "source", "as_of", "url", "source_type"}}
        for bar in bars
    ]
    return ok(facts, bars=bars)


@m.tool(
    name="get_market_overview",
    description="查询纳斯达克 100 与半导体板块的市场概览、相对强弱及 NVDA 波动率指标。",
    structured_output=True,
)
def get_market_overview(
    benchmark: Annotated[str, Field(description="基准指数代码，如 NASDAQ100")] = "NASDAQ100",
) -> ToolResult:
    fixture = load_fixture("nvda_market.json")
    if benchmark.upper() != "NASDAQ100":
        return no_data(f"模拟市场概览仅支持 NASDAQ100，未找到 {benchmark}")
    return ok(fixture["overview"]["facts"], benchmark=benchmark)


if __name__ == "__main__":
    serve(m, 8101)
