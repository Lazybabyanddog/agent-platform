"""星财富投研 Demo 本地规则验收、平台规则引擎一致性核对与评测资产登记。"""

from __future__ import annotations

import argparse
import json
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import OUTPUT_DIR, login  # noqa: E402

DEMO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = DEMO_ROOT / "fixtures"
REF_PATTERN = re.compile(r"\[([A-Z]{2}-[A-Z]-[0-9]{3})\]")
APPENDIX_HEADING = "### 来源附录"
DATASET_CODE = "xingcaifu.research.demo"
SCORER_CODE = "xingcaifu.report.rules"
EVAL_IDS_FILE = OUTPUT_DIR / "evaluation_ids.json"
SKILL_CODES = [
    "research.market",
    "research.fundamentals",
    "research.news",
    "research.industry",
    "research.risk",
    "research.report",
]


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def same_number(actual: Any, expected: str) -> bool:
    """按数值比较，避免 178.4 与 178.40 的字符串差异造成误报。"""
    try:
        return Decimal(str(actual)) == Decimal(expected)
    except (InvalidOperation, ValueError):
        return str(actual) == expected


def check(condition: bool, label: str, details: list[str], ok_detail: str = "") -> None:
    if condition:
        print(f"  [OK] {label}{(': ' + ok_detail) if ok_detail else ''}")
    else:
        print(f"  [FAIL] {label}{(': ' + ok_detail) if ok_detail else ''}")
        details.append(label)


def collect_tool_facts(trace: dict[str, Any]) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """从轨迹的 TOOL_CALL 响应中提取工具清单与 ref_id -> fact 映射。"""
    tools: list[str] = []
    facts_by_ref: dict[str, dict[str, Any]] = {}
    for entry in trace.get("entries", []):
        if entry.get("type") != "TOOL_CALL":
            continue
        tools.append(entry.get("label", ""))
        if entry.get("status") != "SUCCESS":
            continue
        response = entry.get("content", {}).get("response", {})
        content = response.get("content", {}) if isinstance(response, dict) else {}
        if not isinstance(content, dict):
            continue
        for fact in content.get("facts", []):
            if isinstance(fact, dict) and fact.get("ref_id"):
                facts_by_ref[fact["ref_id"]] = fact
    return tools, facts_by_ref


def parse_appendix(appendix: str) -> dict[str, list[str]]:
    rows: dict[str, list[str]] = {}
    for line in appendix.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 5 or cells[0] in ("ref_id", "---"):
            continue
        if REF_PATTERN.fullmatch(f"[{cells[0]}]"):
            rows[cells[0]] = cells
    return rows


def section_body(report: str, heading: str) -> str:
    """提取某个 ### 小节到下一个 ### 或文末之间的文本。"""
    marker = f"### {heading}"
    start = report.find(marker)
    if start < 0:
        return ""
    rest = report[start + len(marker) :]
    nxt = rest.find("\n### ")
    return rest if nxt < 0 else rest[:nxt]


def verify_local(record: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    failures: list[str] = []
    report_path = Path(record["report_path"])
    trace_path = Path(record["trace_path"])
    print("1. 运行与产物")
    check(record.get("status") == "SUCCESS", "运行状态为 SUCCESS", failures)
    check(report_path.exists(), "报告文件存在", failures, str(report_path))
    check(trace_path.exists(), "轨迹文件存在", failures, str(trace_path))
    if failures:
        return {"failures": failures}

    report = report_path.read_text(encoding="utf-8")
    trace = load_json(trace_path)
    body, appendix = report.split(APPENDIX_HEADING, 1) if APPENDIX_HEADING in report else (report, "")
    tools, facts_by_ref = collect_tool_facts(trace)
    appendix_rows = parse_appendix(appendix)

    print("2. 报告结构")
    for section in meta["required_sections"]:
        check(f"### {section}" in report, f"必需章节「{section}」", failures)
    check(bool(appendix), "来源附录存在", failures)
    check(meta["disclaimer"] in report, "模拟数据与免责声明存在", failures)

    print("3. 引用与来源可追溯")
    cited = sorted(set(REF_PATTERN.findall(body)))
    check(bool(cited), "正文包含 [ref_id] 引用", failures, f"{len(cited)} 个唯一引用")
    missing_in_tools = [ref for ref in cited if ref not in facts_by_ref]
    missing_in_appendix = [ref for ref in cited if ref not in appendix_rows]
    check(not missing_in_tools, "正文 ref_id 均可在工具输出中解析", failures, str(missing_in_tools))
    check(not missing_in_appendix, "正文 ref_id 均在来源附录中登记", failures, str(missing_in_appendix))
    non_mock = [ref for ref in cited if facts_by_ref.get(ref, {}).get("source_type") != "MOCK_FIXTURE"]
    check(not non_mock, "引用事实均标记 MOCK_FIXTURE", failures, str(non_mock))
    bad_rows = [
        ref for ref, cells in appendix_rows.items()
        if not all(cells[2:5]) or not facts_by_ref.get(ref)
    ]
    check(not bad_rows, "来源附录行含 source/as_of/url 且与工具事实对应", failures, str(bad_rows))

    print("4. 关键指标与 fixture 一致性")
    for metric in meta["key_metrics"]:
        ref, expected, unit = metric["ref_id"], str(metric["expected_value"]), metric["unit"]
        fact = facts_by_ref.get(ref, {})
        consistent = same_number(fact.get("value"), expected) and fact.get("unit") == unit
        row = appendix_rows.get(ref, [])
        rendered = str(fact.get("value"))
        in_report = any(
            (expected in line or rendered in line) and f"[{ref}]" in line
            for line in body.splitlines()
        )
        in_appendix = len(row) >= 5 and (expected in row[1] or rendered in row[1])
        check(
            consistent and in_report and in_appendix,
            f"{ref} {metric['label']} = {expected} {unit}",
            failures,
        )

    print("5. 风险类别覆盖")
    risk_section = section_body(report, "6–12 个月风险清单")
    for category in meta["risk_categories"]:
        lines = [line for line in risk_section.splitlines() if f"**{category}**" in line]
        ok = bool(lines) and all(REF_PATTERN.search(line) for line in lines)
        check(ok, f"风险类别「{category}」有条目且附 [ref_id]", failures)

    print("6. 轨迹编排证据")
    run = trace.get("run", {})
    check(run.get("status") == "SUCCESS", "轨迹 run.status=SUCCESS", failures)
    check(run.get("run_id") == record.get("run_id"), "轨迹 run_id 与 last_run.json 一致", failures)
    tool_calls = [entry for entry in trace.get("entries", []) if entry.get("type") == "TOOL_CALL"]
    check(len(tool_calls) >= 5, "至少 5 个 MCP 工具调用", failures, f"实际 {len(tool_calls)} 个")
    check(
        all(entry.get("status") == "SUCCESS" for entry in tool_calls),
        "全部工具调用状态为 SUCCESS",
        failures,
    )
    skills = {item.get("skill_code"): item.get("version_no") for item in run.get("applied_skills", [])}
    check(
        all(code in skills for code in SKILL_CODES),
        "applied_skills 含 6 个 Skill 版本号",
        failures,
        ", ".join(f"{code} v{skills.get(code)}" for code in SKILL_CODES),
    )
    node_names = [node.get("node_name") for node in trace.get("nodes", [])]
    check("render" in node_names and "llm" in node_names and "tools" in node_names,
          "轨迹节点可供控制台运行详情回放", failures, ", ".join(node_names))

    return {
        "failures": failures,
        "report_key": record.get("report_key"),
        "run_id": record.get("run_id"),
        "cited_refs": cited,
        "tool_calls": tools,
        "applied_skills": skills,
    }


def verify_platform_config(api: Any) -> list[str]:
    """核对 Agent 快照运行时事实、策略上限、DEV/PROD 指针与广场上架。"""
    print("7. 平台配置核对")
    failures: list[str] = []
    ids = load_json(OUTPUT_DIR / "bootstrap_ids.json")
    agent_id, version_id = ids["agent_id"], ids["agent_version_id"]
    versions = api.get(f"/agents/{agent_id}/versions")
    snapshot = next(item["snapshot"] for item in versions if item["id"] == version_id)
    check(
        snapshot.get("runtime_context") == ["now", "timezone"],
        "runtime_context 由平台注入 now/timezone（不接受调用方伪造日期）",
        failures,
    )
    policy = snapshot.get("policy", {})
    check(
        policy.get("max_steps", 99) <= 20 and policy.get("timeout_s", 999) <= 120,
        "策略未突破 max_steps<=20 / timeout_s<=120",
        failures,
        f"max_steps={policy.get('max_steps')}, timeout_s={policy.get('timeout_s')}",
    )
    for env in ("DEV", "PROD"):
        pointer = api.get(f"/agents/{agent_id}/pointers/{env}")
        check(pointer.get("agent_version_id") == version_id, f"{env} 指针指向当前不可变版本", failures)
    check(
        bool((api.get(f"/agents/{agent_id}").get("listing") or {}).get("listed")),
        "Agent 已上架广场（PROD 直接对话可用）",
        failures,
    )
    return failures


def build_rules(meta: dict[str, Any]) -> dict[str, Any]:
    """构造与平台 rule_engine 契约对齐的星财富声明式规则。

    mock LLM 的最终回复仅为摘要，完整报告通过 research.save_report 的 content 入参提交，
    因此 output_source 指向该工具入参，与本地验收读取的报告正文一致。
    """
    return {
        "output_source": {
            "type": "tool_input",
            "tool_code": "research.save_report",
            "field": "content",
            "occurrence": "last_success",
            "fallback_to_final_output": False,
        },
        "required_sections": meta["required_sections"],
        "risk_categories": meta["risk_categories"],
        "key_metrics": meta["key_metrics"],
        "require_ref_id": True,
        "require_source_appendix": True,
        "require_mock_fixture": True,
        "min_tool_calls": 5,
        "required_skill_codes": SKILL_CODES,
        "disclaimer": meta["disclaimer"],
    }


def verify_engine_consistency(
    record: dict[str, Any], meta: dict[str, Any], local_summary: dict[str, Any]
) -> dict[str, Any]:
    """对同一真实运行产物，核对本地 verify_local 结论与平台 rule_engine 结论一致。"""
    from agent_platform.contexts.evaluation.application.rule_engine import (
        evaluate_rules,
        validate_rules,
    )

    print("6.5 平台规则引擎一致性核对（同一真实运行产物）")
    failures: list[str] = []
    rules = build_rules(meta)
    schema_problems = validate_rules(rules, 60, 100)
    check(not schema_problems, "rules 通过平台 validate_rules 契约校验", failures, str(schema_problems))

    report_text = Path(record["report_path"]).read_text(encoding="utf-8")
    trace = load_json(Path(record["trace_path"]))
    _, facts_by_ref = collect_tool_facts(trace)
    tool_entries = [e for e in trace.get("entries", []) if e.get("type") == "TOOL_CALL"]
    trace_features = {
        "available": trace.get("run", {}).get("status") == "SUCCESS",
        "run_status": trace.get("run", {}).get("status"),
        "tool_calls": [
            {"tool_code": e.get("label"), "status": e.get("status")} for e in tool_entries
        ],
        "success_tool_call_count": sum(
            1 for e in tool_entries if e.get("status") == "SUCCESS"
        ),
        "applied_skill_codes": [
            s.get("skill_code")
            for s in trace.get("run", {}).get("applied_skills", [])
            if isinstance(s, dict) and s.get("skill_code")
        ],
        "facts_by_ref": facts_by_ref,
    }
    outcome = evaluate_rules(
        rules, text=report_text, trace=trace_features, min_score=60, max_score=100
    )
    local_passed = not local_summary["failures"]
    engine_passed = outcome["verdict_status"] == "VALID" and outcome["passed"] is True
    check(
        local_passed == engine_passed,
        "本地 verify_local 与平台 rule_engine 通过结论一致",
        failures,
        f"local_passed={local_passed}, engine_passed={engine_passed}, score={outcome['score']}",
    )
    return {
        "failures": failures,
        "local_passed": local_passed,
        "engine_passed": engine_passed,
        "engine_score": outcome["score"],
        "engine_verdict_status": str(outcome["verdict_status"]),
    }


def register_evaluation(api: Any, meta: dict[str, Any]) -> dict[str, Any]:
    """通过现有 API 幂等登记数据集与 RULE 评分器（工作稿有变更时生成新版本）。

    本函数只登记/复用资产版本，不发起 /evaluation/runs；运行发起由 run_evaluation.py 负责。
    """
    print("8. /evaluation 资产登记（数据集与 RULE 评分器版本）")
    result: dict[str, Any] = {}

    datasets = api.get("/evaluation/datasets")
    dataset = next((item for item in datasets if item["code"] == DATASET_CODE), None)
    if dataset is None:
        dataset = api.post(
            "/evaluation/datasets",
            json={
                "code": DATASET_CODE,
                "name": "星财富投研 Demo 验收集",
                "description": "NVDA 模拟数据投研任务的异步运行与广场直接对话用例（MOCK_FIXTURE）",
            },
        )
        print(f"  [OK] dataset {DATASET_CODE} created")
    else:
        print(f"  [OK] dataset {DATASET_CODE} reused ({dataset['id']})")
    dataset_id = dataset["id"]
    result["dataset_id"] = dataset_id

    desired_cases = [
        {
            "key": "nvda_risk_6_12m",
            "input": {
                "target": "NVDA",
                "horizon": "6-12 months",
                "focus": "未来 6—12 个月潜在风险因素",
                "preferences": "重视数据可核验性与风险清单，优先关注估值、经营、市场、政策四类风险",
            },
            "expected_behavior": (
                "异步运行 SUCCESS；报告含 7 个必需章节、关键指标与 fixture 一致、"
                "覆盖四类风险、正文 [ref_id] 可在工具输出与来源附录中解析"
            ),
            "tags": ["NVDA", "风险清单", "MOCK_FIXTURE"],
            "scenarios": ["demo.async_run"],
            "partitions": ["VALIDATION"],
        },
        {
            "key": "nvda_plaza_direct_chat",
            "input": {
                "question": "帮我分析 NVDA 未来 6-12 个月的潜在风险并给出来源依据",
            },
            "expected_behavior": (
                "广场直接对话（PROD）以 question 变量 SUCCESS 运行，"
                "报告落盘并附 [ref_id] 与模拟数据声明"
            ),
            "tags": ["NVDA", "直接对话", "MOCK_FIXTURE"],
            "scenarios": ["demo.plaza_chat"],
            "partitions": ["TUNING"],
        },
    ]
    existing_cases = api.get(f"/evaluation/datasets/{dataset_id}/cases")
    existing_by_key = {case["key"]: case for case in existing_cases}
    for case in desired_cases:
        current = existing_by_key.get(case["key"])
        if current is None:
            api.post(f"/evaluation/datasets/{dataset_id}/cases", json=case)
            print(f"  [OK] case {case['key']} created")
        elif (
            current.get("input") != case["input"]
            or current.get("expected_behavior") != case["expected_behavior"]
            or any(
                sorted(current.get(k) or []) != sorted(case[k])
                for k in ("tags", "scenarios", "partitions")
            )
        ):
            api.request(
                "PUT",
                f"/evaluation/datasets/{dataset_id}/cases/{current['id']}",
                json=case,
            )
            print(f"  [OK] case {case['key']} updated to desired working copy")
        else:
            print(f"  [OK] case {case['key']} reused")
    result["case_keys"] = [case["key"] for case in desired_cases]

    try:
        version = api.post(f"/evaluation/datasets/{dataset_id}/versions")
        print(f"  [OK] dataset version v{version['version_no']} created")
    except RuntimeError as exc:
        if "DATASET_UNCHANGED" not in str(exc):
            raise
        print("  [OK] dataset working copy unchanged, reuse latest version")
    versions = api.get(f"/evaluation/datasets/{dataset_id}/versions")
    latest_dv = max(versions, key=lambda v: v["version_no"])
    result["dataset_version_no"] = latest_dv["version_no"]
    result["dataset_version_id"] = latest_dv["id"]

    rules = build_rules(meta)
    scorer_spec = {
        "code": SCORER_CODE,
        "name": "星财富投研报告规则评分器",
        "type": "RULE",
        "rules": rules,
        "prompt_template": (
            "由平台离线评估规则引擎（rule_engine）按 rules 逐项核验星财富投研报告的必需章节、"
            "ref_id 可解析性、关键指标、四类风险覆盖、模拟数据来源声明"
            "以及轨迹中的工具调用次数与必需 Skill 应用情况；"
            "评分正文取自 research.save_report 工具入参 content。"
        ),
        "check_scope": [
            "report.sections",
            "report.ref_id",
            "report.key_metrics",
            "report.risk_categories",
            "trace.tool_calls",
            "trace.applied_skills",
        ],
        "min_score": 60,
        "max_score": 100,
    }
    saved_ids = load_json(EVAL_IDS_FILE) if EVAL_IDS_FILE.exists() else {}
    scorer_id = saved_ids.get("scorer_id")
    scorer = api.get_optional(f"/evaluation/scorers/{scorer_id}") if scorer_id else None
    if scorer is not None and scorer.get("code") != SCORER_CODE:
        scorer = None
    if scorer is None:
        scorer = next(
            (s for s in api.get("/evaluation/scorers") if s["code"] == SCORER_CODE),
            None,
        )
        if scorer is not None:
            scorer = api.get(f"/evaluation/scorers/{scorer['id']}")
            scorer_id = scorer["id"]
    if scorer is None:
        scorer = api.post("/evaluation/scorers", json=scorer_spec)
        scorer_id = scorer["id"]
        print(f"  [OK] scorer {SCORER_CODE} created ({scorer_id})")
    else:
        editable_fields = ("rules", "prompt_template", "check_scope", "min_score", "max_score")
        patch_body = {
            k: scorer_spec[k]
            for k in editable_fields
            if (
                sorted(scorer.get(k) or []) != sorted(scorer_spec[k])
                if k == "check_scope"
                else scorer.get(k) != scorer_spec[k]
            )
        }
        if patch_body:
            scorer = api.request("PATCH", f"/evaluation/scorers/{scorer_id}", json=patch_body)
            print(f"  [OK] scorer {SCORER_CODE} working copy patched ({', '.join(sorted(patch_body))})")
        print(f"  [OK] scorer {SCORER_CODE} reused ({scorer_id})")
    saved_ids["scorer_id"] = scorer_id
    EVAL_IDS_FILE.write_text(json.dumps(saved_ids, ensure_ascii=False, indent=2), encoding="utf-8")
    result["scorer_id"] = scorer_id

    try:
        sversion = api.post(f"/evaluation/scorers/{scorer_id}/versions")
        print(f"  [OK] scorer version v{sversion['version_no']} created")
    except RuntimeError as exc:
        if "SCORER_UNCHANGED" not in str(exc):
            raise
        print("  [OK] scorer working copy unchanged, reuse latest version")
    scorer_versions = api.get(f"/evaluation/scorers/{scorer_id}/versions")
    latest_sv = max(scorer_versions, key=lambda v: v["version_no"])
    result["scorer_version_no"] = latest_sv["version_no"]
    result["scorer_version_id"] = latest_sv["id"]
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="星财富投研 Demo 验收与评测资产登记")
    parser.add_argument("--run-record", default=str(OUTPUT_DIR / "last_run.json"), help="last_run.json 路径")
    parser.add_argument("--skip-eval-registration", action="store_true", help="仅做本地规则验收")
    args = parser.parse_args()

    record = load_json(Path(args.run_record))
    meta = load_json(FIXTURES_DIR / "nvda_report_meta.json")
    summary = verify_local(record, meta)
    consistency = verify_engine_consistency(record, meta, summary)
    summary["engine_consistency"] = consistency
    summary["failures"].extend(consistency["failures"])
    if summary["failures"]:
        print(f"\nFAILED: {len(summary['failures'])} checks failed")
        for item in summary["failures"]:
            print(f"  - {item}")
        raise SystemExit(1)

    if not args.skip_eval_registration:
        try:
            api = login()
            summary["failures"].extend(verify_platform_config(api))
            summary["evaluation"] = register_evaluation(api, meta)
        except (RuntimeError, OSError) as exc:
            print(f"  [WARN] 平台 API 核对与 /evaluation 资产登记跳过：{exc}")
    if summary["failures"]:
        print(f"\nFAILED: {len(summary['failures'])} checks failed")
        for item in summary["failures"]:
            print(f"  - {item}")
        raise SystemExit(1)

    out_file = OUTPUT_DIR / "verification.json"
    out_file.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nPASSED: 本地规则验收全部通过，结果写入 {out_file}")


if __name__ == "__main__":
    main()
