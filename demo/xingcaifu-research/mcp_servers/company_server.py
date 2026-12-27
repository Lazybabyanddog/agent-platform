"""公司数据模拟 MCP Server（端口 8102）。"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from common import ToolResult, load_fixture, make_server, no_data, ok, serve

m = make_server("xingcaifu-company")


@m.tool(
    name="get_company_profile",
    description="查询 NVDA 公司画像、主营收入构成与客户集中度；返回带 ref_id 的事实列表。",
    structured_output=True,
)
def get_company_profile(
    symbol: Annotated[str, Field(description="股票代码，如 NVDA")] = "NVDA",
) -> ToolResult:
    fixture = load_fixture("nvda_company.json")
    if symbol.upper() != fixture["symbol"]:
        return no_data(f"模拟公司库仅包含 {fixture['symbol']}，未找到 {symbol}")
    return ok(
        fixture["profile"]["facts"],
        fiscal_period=fixture["fiscal_period"],
    )


@m.tool(
    name="get_financial_report",
    description="查询 NVDA 财报三表与关键经营指标（营收、毛利率、净利润、现金流、存货）；可按财报期筛选。",
    structured_output=True,
)
def get_financial_report(
    symbol: Annotated[str, Field(description="股票代码，如 NVDA")] = "NVDA",
    period: Annotated[str, Field(description="财报期，如 FY2027 Q3；留空返回最新期")] = "FY2027 Q3",
) -> ToolResult:
    fixture = load_fixture("nvda_company.json")
    if symbol.upper() != fixture["symbol"]:
        return no_data(f"模拟公司库仅包含 {fixture['symbol']}，未找到 {symbol}")
    if period.strip() and not fixture["fiscal_period"].startswith(period.strip()):
        return no_data(f"未找到财报期 {period}，当前仅提供 {fixture['fiscal_period']}")
    return ok(
        fixture["financial"]["facts"],
        fiscal_period=fixture["fiscal_period"],
    )


@m.tool(
    name="get_valuation_metrics",
    description="查询 NVDA 估值指标（TTM PE、Forward PE、PS、EV/EBITDA、FCF 收益率与一致预期目标价）。",
    structured_output=True,
)
def get_valuation_metrics(
    symbol: Annotated[str, Field(description="股票代码，如 NVDA")] = "NVDA",
) -> ToolResult:
    fixture = load_fixture("nvda_company.json")
    if symbol.upper() != fixture["symbol"]:
        return no_data(f"模拟公司库仅包含 {fixture['symbol']}，未找到 {symbol}")
    return ok(fixture["valuation"]["facts"], as_of=fixture["as_of"])


if __name__ == "__main__":
    serve(m, 8102)
