"""通过现有平台 API 幂等装配星财富投研 Demo（零平台源码改动）。"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx

DEMO_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = DEMO_ROOT / "output"
API_BASE = os.getenv("PLATFORM_API_URL", "http://localhost:8010/api/v1").rstrip("/")
ADMIN_EMAIL = os.getenv("DEMO_ADMIN_EMAIL", "admin@example.com")
ADMIN_PASSWORD = os.getenv("DEMO_ADMIN_PASSWORD", "ChangeMe123!")

MCP_SERVERS: list[dict[str, Any]] = [
    {
        "code": "xingcaifu.market",
        "name": "星财富模拟行情服务",
        "description": "NVDA 模拟报价、月线与市场概览",
        "port": 8101,
        "tools": [
            ("get_realtime_quote", "research.quote"),
            ("get_historical_kline", "research.kline"),
            ("get_market_overview", "research.market_overview"),
        ],
    },
    {
        "code": "xingcaifu.company",
        "name": "星财富模拟公司数据服务",
        "description": "NVDA 模拟公司画像、财报与估值",
        "port": 8102,
        "tools": [
            ("get_company_profile", "research.company_profile"),
            ("get_financial_report", "research.financial_report"),
            ("get_valuation_metrics", "research.valuation_metrics"),
        ],
    },
    {
        "code": "xingcaifu.news",
        "name": "星财富模拟新闻资讯服务",
        "description": "NVDA 模拟新闻与公司公告",
        "port": 8103,
        "tools": [
            ("search_financial_news", "research.financial_news"),
            ("get_company_announcements", "research.announcements"),
        ],
    },
    {
        "code": "xingcaifu.research",
        "name": "星财富模拟研究资料服务",
        "description": "模拟研报、AI 芯片产业链与竞品对比",
        "port": 8104,
        "tools": [
            ("search_research_reports", "research.reports"),
            ("get_industry_research", "research.industry"),
            ("get_peer_comparison", "research.peers"),
        ],
    },
    {
        "code": "xingcaifu.report",
        "name": "星财富模拟报告服务",
        "description": "报告落盘与 PDF 导出 submit/poll",
        "port": 8105,
        "tools": [
            ("save_research_report", "research.save_report"),
            ("export_report_pdf", "research.export_pdf"),
            ("query_report_job", "research.query_job"),
        ],
    },
]


class Api:
    def __init__(self, token: str) -> None:
        self.client = httpx.Client(
            base_url=API_BASE,
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
        )

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self.client.request(method, path, **kwargs)
        if response.status_code >= 400:
            raise RuntimeError(f"{method} {path} -> {response.status_code}: {response.text[:600]}")
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    def get(self, path: str) -> Any:
        return self.request("GET", path)

    def get_optional(self, path: str) -> Any:
        try:
            return self.request("GET", path)
        except RuntimeError as exc:
            if "-> 404:" in str(exc):
                return None
            raise

    def post(self, path: str, **kwargs: Any) -> Any:
        return self.request("POST", path, **kwargs)


def login() -> Api:
    with httpx.Client(timeout=15) as client:
        response = client.post(
            f"{API_BASE}/auth/login",
            json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
        )
        if response.status_code >= 400:
            raise RuntimeError(f"login failed: {response.status_code}: {response.text[:400]}")
        return Api(response.json()["access_token"])


def by_code(items: list[dict[str, Any]], code: str) -> dict[str, Any] | None:
    return next((item for item in items if item.get("code") == code), None)


def bootstrap_mcp(api: Api) -> dict[str, str]:
    """登记五个接入点、探活、批量导入 14 个工具并逐个授权；返回 code -> tool_version_id。"""
    tools_by_code: dict[str, str] = {}
    existing_servers = api.get("/mcp-servers")
    existing_tools = api.get("/tools")

    for spec in MCP_SERVERS:
        server = by_code(existing_servers, spec["code"])
        if server is None:
            server = api.post(
                "/mcp-servers",
                json={
                    "code": spec["code"],
                    "name": spec["name"],
                    "description": spec["description"],
                    "transport": "streamable_http",
                    "url": f"http://127.0.0.1:{spec['port']}/mcp",
                    "auth": {"type": "none"},
                    "timeout_s": 10,
                },
            )
            existing_servers.append(server)
        server_id = server["id"]

        probe = api.post(f"/mcp-servers/{server_id}/probe")
        if probe.get("verdict") != "OK":
            raise RuntimeError(f"probe failed for {spec['code']}: {probe}")
        print(f"  [OK] probe {spec['code']}: {probe['tool_count']} tools, {probe['latency_ms']}ms")

        imported = api.post(
            f"/mcp-servers/{server_id}/import-tools",
            json={
                "tools": [
                    {"remote_name": remote, "code": code}
                    for remote, code in spec["tools"]
                ],
                "risk_level": "READ_ONLY",
            },
        )
        failed = [item for item in imported if item["status"] == "failed"]
        if failed:
            raise RuntimeError(f"import failed for {spec['code']}: {failed}")

        for remote, code in spec["tools"]:
            tool = by_code(existing_tools, code)
            if tool is None:
                existing_tools = api.get("/tools")
                tool = by_code(existing_tools, code)
            if tool is None:
                raise RuntimeError(f"imported tool not found: {code}")
            if not tool.get("granted"):
                api.post(f"/tools/{tool['id']}/grant")
                tool["granted"] = True
            versions = api.get(f"/tools/{tool['id']}/versions")
            latest = max(versions, key=lambda item: item["version_no"])
            if latest["version_no"] != 1:
                raise RuntimeError(f"expected v1 for {code}, got v{latest['version_no']}")
            tools_by_code[code] = latest["id"]
        print(f"  [OK] imported & granted {len(spec['tools'])} tools from {spec['code']}")

    expected_count = sum(len(spec["tools"]) for spec in MCP_SERVERS)
    if len(tools_by_code) != expected_count:
        raise RuntimeError(f"expected {expected_count} tools, got {len(tools_by_code)}")
    return tools_by_code


SKILL_ORDER = [
    "research.market",
    "research.fundamentals",
    "research.news",
    "research.industry",
    "research.risk",
    "research.report",
]


def load_asset(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def bootstrap_skills(api: Api, tool_versions: dict[str, str]) -> dict[str, str]:
    """按固定顺序创建 6 个 Skill 版本、绑定工具版本并授权；返回 code -> skill_version_id。"""
    skills_dir = DEMO_ROOT / "assets" / "skills"
    existing_skills = api.get("/skills")
    skill_versions: dict[str, str] = {}

    for code in SKILL_ORDER:
        asset = load_asset(skills_dir / f"{code}.json")
        skill = by_code(existing_skills, code)
        if skill is None:
            skill = api.post(
                "/skills",
                json={
                    "code": asset["code"],
                    "name": asset["name"],
                    "description": asset["description"],
                    "tags": ["星财富", "投研demo"],
                },
            )
            existing_skills.append(skill)
        skill_id = skill["id"]
        desired_tool_ids = [tool_versions[tool_code] for tool_code in asset["tools"]]
        versions = api.get(f"/skills/{skill_id}/versions")
        latest = max(versions, key=lambda item: item["version_no"]) if versions else None
        if (
            latest is None
            or latest["body"] != asset["body"]
            or {item["tool_version_id"] for item in latest.get("tool_refs", [])} != set(desired_tool_ids)
        ):
            latest = api.post(
                f"/skills/{skill_id}/versions",
                json={
                    "body": asset["body"],
                    "tool_version_ids": desired_tool_ids,
                    "load_mode": "always",
                    "note": "星财富投研 Demo Skill",
                },
            )
            print(f"  [OK] skill version {code} v{latest['version_no']}")
        else:
            print(f"  [OK] skill version {code} v{latest['version_no']} (reused)")
        if not api.get(f"/skills/{skill_id}/grant").get("granted"):
            api.post(f"/skills/{skill_id}/grant")
        skill_versions[code] = latest["id"]

    if len(skill_versions) != len(SKILL_ORDER):
        raise RuntimeError("skill count mismatch")
    return skill_versions


def bootstrap_prompt(api: Api) -> str:
    asset = load_asset(DEMO_ROOT / "assets" / "prompt.json")
    prompt = by_code(api.get("/prompts"), asset["code"])
    if prompt is None:
        prompt = api.post(
            "/prompts",
            json={
                "code": asset["code"],
                "name": asset["name"],
                "description": asset["description"],
            },
        )
    versions = api.get(f"/prompts/{prompt['id']}/versions")
    latest = max(versions, key=lambda item: item["version_no"]) if versions else None
    if (
        latest is None
        or latest["messages"] != asset["messages"]
        or latest["variables"] != asset["variables"]
    ):
        latest = api.post(
            f"/prompts/{prompt['id']}/versions",
            json={
                "messages": asset["messages"],
                "variables": asset["variables"],
                "note": "星财富投研 Demo Prompt",
            },
        )
    print(f"  [OK] prompt {asset['code']} v{latest['version_no']}")
    return latest["id"]


AGENT_CODE = "xingcaifu-research"
POLICY = {
    "max_steps": 16,
    "timeout_s": 120,
    "token_budget": 40000,
    "history_token_limit": 8000,
    "session_ttl_h": 72,
}


def resolve_model_id(api: Api) -> str:
    models = api.get("/models")
    override = os.getenv("DEMO_MODEL_ID")
    if override:
        model = next((item for item in models if item["id"] == override), None)
        if model is None:
            raise RuntimeError(f"DEMO_MODEL_ID not found: {override}")
    else:
        model = next((item for item in models if item.get("status") == "ACTIVE"), None)
        if model is None:
            raise RuntimeError("no ACTIVE model in catalog; register and probe one first")
    return model["id"]


def bootstrap_agent(api: Api, skills: dict[str, str], prompt_version_id: str) -> dict[str, str]:
    model_id = resolve_model_id(api)
    desired_skills = [{"skill_version_id": skills[code]} for code in SKILL_ORDER]
    config = {
        "model_id": model_id,
        "prompt_version_id": prompt_version_id,
        "tool_version_ids": [],
        "skills": desired_skills,
        "params": {"temperature": 0.2},
        "policy": POLICY,
        "runtime_context": ["now", "timezone"],
    }

    agents = api.get("/agents")
    agent = by_code(agents.get("items", []), AGENT_CODE)
    if agent is None:
        agent = api.post(
            "/agents",
            json={
                "code": AGENT_CODE,
                "name": "星财富 · AI 投研分析助手",
                "description": "零平台改动投研 Demo：单主 Agent + 6 Skill + 5 模拟 MCP，演示异步执行与来源可追溯报告",
                "tags": ["星财富", "投研demo"],
                "config": config,
            },
        )
        version = api.get(f"/agents/{agent['id']}/versions")[0]
        print(f"  [OK] agent {AGENT_CODE} created v{version['version_no']}")
    else:
        versions = api.get(f"/agents/{agent['id']}/versions")
        latest = max(versions, key=lambda item: item["version_no"])
        snap = latest["snapshot"]
        matches = (
            snap.get("model", {}).get("model_id") == model_id
            and snap.get("prompt", {}).get("prompt_version_id") == prompt_version_id
            and [item["skill_version_id"] for item in snap.get("skills", [])]
            == [item["skill_version_id"] for item in desired_skills]
            and snap.get("policy") == POLICY
            and snap.get("runtime_context") == ["now", "timezone"]
        )
        if not matches:
            version = api.post(f"/agents/{agent['id']}/versions", json=config)
            print(f"  [OK] agent {AGENT_CODE} new version v{version['version_no']}")
        else:
            version = latest
            print(f"  [OK] agent {AGENT_CODE} v{version['version_no']} (reused)")

    agent_id = agent["id"]
    version_id = version["id"]
    readiness = api.get(f"/agents/{agent_id}/versions/{version_id}/readiness")
    if not readiness.get("ready"):
        raise RuntimeError(f"readiness failed: {readiness}")
    print(f"  [OK] readiness ready=True, {len(readiness.get('bindings', []))} bindings")

    for env in ("DEV", "PROD"):
        pointer = api.get_optional(f"/agents/{agent_id}/pointers/{env}")
        if pointer is None or pointer.get("agent_version_id") != version_id:
            api.post(
                f"/agents/{agent_id}/releases",
                json={
                    "agent_version_id": version_id,
                    "env": env,
                    "note": "星财富投研 Demo 发布",
                },
            )
        pointer = api.get(f"/agents/{agent_id}/pointers/{env}")
        if pointer.get("agent_version_id") != version_id:
            raise RuntimeError(f"{env} pointer mismatch: {pointer}")
        print(f"  [OK] {env} pointer -> v{pointer['version_no']} ({version_id})")

    current = api.get(f"/agents/{agent_id}")
    if not (current.get("listing") or {}).get("listed"):
        api.post(f"/agents/{agent_id}/listing", json={"listed": True})
    current = api.get(f"/agents/{agent_id}")
    if not (current.get("listing") or {}).get("listed"):
        raise RuntimeError("agent listing failed")
    print("  [OK] agent listed in Plaza (PROD direct chat enabled)")
    return {
        "agent_id": agent_id,
        "agent_version_id": version_id,
        "agent_version_no": str(pointer["version_no"]),
        "model_id": model_id,
    }


def main() -> None:
    api = login()
    print(f"logged in to {API_BASE}")
    tools = bootstrap_mcp(api)
    print(f"MCP bootstrap done: {len(tools)} tool versions granted")
    skills = bootstrap_skills(api, tools)
    print(f"Skill bootstrap done: {len(skills)} skills granted")
    prompt_version_id = bootstrap_prompt(api)
    agent_info = bootstrap_agent(api, skills, prompt_version_id)
    result = {
        **agent_info,
        "prompt_version_id": prompt_version_id,
        "tool_versions": tools,
        "skill_versions": skills,
    }
    (DEMO_ROOT / "output" / "bootstrap_ids.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
