"""声明式规则评分引擎单元测试。"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from agent_platform.contexts.evaluation.application.rule_engine import (
    evaluate_rules,
    validate_rules,
)
from agent_platform.contexts.evaluation.domain.enums import VerdictStatus

REPO_ROOT = Path(__file__).resolve().parents[3]


def test_validate_rules_unknown_operator_and_fields():
    problems = validate_rules({"checks": [{"type": "eval_python", "value": "1"}]}, 60, 100)
    assert any(p["field"] == "rules.checks[0].type" for p in problems)

    unknown_top = validate_rules({"requried_sections": ["a"]}, 60, 100)
    assert any(p["field"] == "rules.requried_sections" for p in unknown_top)
    assert any(p["field"] == "rules" for p in unknown_top)

    bad_pass = validate_rules({"required_sections": ["结论"], "pass_score": 120}, 60, 100)
    assert any(p["field"] == "rules.pass_score" for p in bad_pass)

    bad_regex = validate_rules({"checks": [{"type": "regex", "value": "("}]}, 60, 100)
    assert any("value" in p["field"] for p in bad_regex)


def test_generic_checks_all_operators_and_weights():
    rules = {
        "output_source": {"type": "final_output"},
        "checks": [
            {"id": "c1", "type": "contains", "value": "苹果", "weight": 1},
            {"id": "c2", "type": "not_contains", "value": "香蕉", "weight": 1},
            {"id": "c3", "type": "regex", "value": r"\d+\.\d+", "weight": 1},
            {"id": "c4", "type": "non_empty", "weight": 1},
            {"id": "c5", "type": "section_present", "value": "结论", "weight": 1},
            {
                "id": "c6",
                "type": "numeric_compare",
                "operator": "between",
                "value": 10,
                "max": 20,
                "pattern": r"价格[:：]\s*(\d+(?:\.\d+)?)",
                "weight": 2,
            },
        ],
    }
    assert validate_rules(rules, 60, 100) == []
    text = "### 结论\n苹果价格：15.5"
    result = evaluate_rules(rules, text=text, trace=None, min_score=60, max_score=100)
    assert result["verdict_status"] == VerdictStatus.VALID
    assert result["passed"] is True
    assert result["score"] == 100.0
    assert len(result["evidence"]) == 6

    partial = evaluate_rules(rules, text="### 结论\n香蕉价格：25", trace=None, min_score=60, max_score=100)
    assert partial["passed"] is False
    # 仅 c4 与 c5 命中（25 无小数点不匹配 c3）-> 2/7 权重
    assert partial["score"] == round(60 + 40 * (2 / 7), 2)
    assert len(partial["evidence"]) == 6
    by_id = {item["check_id"]: item["passed"] for item in partial["evidence"]}
    assert by_id == {"c1": False, "c2": False, "c3": False, "c4": True, "c5": True, "c6": False}


def test_pass_score_branch_and_required_flags():
    rules = {
        "pass_score": 70,
        "checks": [
            {"id": "a", "type": "contains", "value": "A", "required": True, "weight": 4},
            {"id": "b", "type": "contains", "value": "B", "required": False, "weight": 6},
        ],
    }
    # A 命中权重 4/10 -> score 76 >= 70 且 required A 通过
    ok = evaluate_rules(rules, text="A only", trace=None, min_score=60, max_score=100)
    assert ok["passed"] is True and ok["score"] == 76.0

    # required A 未命中，即使分数够（不会发生，但验证 required 语义）
    rules2 = {
        "pass_score": 0,
        "checks": [
            {"id": "a", "type": "contains", "value": "A", "required": True},
        ],
    }
    fail = evaluate_rules(rules2, text="nothing", trace=None, min_score=60, max_score=100)
    assert fail["passed"] is False and fail["score"] == 60.0


def test_no_dynamic_code_execution():
    marker = REPO_ROOT / "backend" / "pwned_test_marker"
    if marker.exists():
        marker.unlink()
    payload = f"__import__('pathlib').Path(r'{marker}').touch()"
    rules = {"checks": [{"type": "contains", "value": payload}]}
    result = evaluate_rules(rules, text=payload, trace=None, min_score=0, max_score=100)
    assert result["passed"] is True  # 作为纯文本包含匹配
    assert not marker.exists()

    regex_code = {"checks": [{"type": "regex", "value": re.escape(payload)}]}
    result2 = evaluate_rules(regex_code, text="hello", trace=None, min_score=0, max_score=100)
    assert result2["passed"] is False
    assert not marker.exists()


def test_trace_rules_missing_returns_trace_missing_not_zero():
    rules = {"min_tool_calls": 5, "required_skill_codes": ["research.market"]}
    result = evaluate_rules(rules, text="report", trace=None, min_score=0, max_score=100)
    assert result["verdict_status"] == VerdictStatus.TRACE_MISSING
    assert result["score"] is None and result["passed"] is None

    trace = {
        "success_tool_call_count": 3,
        "tool_calls": [{"status": "SUCCESS"} for _ in range(3)],
        "applied_skill_codes": ["research.market"],
    }
    failed = evaluate_rules(rules, text="report", trace=trace, min_score=60, max_score=100)
    assert failed["verdict_status"] == VerdictStatus.VALID
    assert failed["passed"] is False and failed["score"] is not None


def test_xingcaifu_named_rules_match_local_verifier_on_real_artifacts():
    """对 demo 已保存的真实报告与轨迹，平台规则结论与本地 verify_local 一致。"""
    out_dir = REPO_ROOT / "demo" / "xingcaifu-research" / "output"
    meta = json.loads(
        (REPO_ROOT / "demo" / "xingcaifu-research" / "fixtures" / "nvda_report_meta.json").read_text(
            encoding="utf-8"
        )
    )
    last = json.loads((out_dir / "last_run.json").read_text(encoding="utf-8"))
    report = Path(last["report_path"]).read_text(encoding="utf-8")
    trace_json = json.loads(Path(last["trace_path"]).read_text(encoding="utf-8"))

    rules = {
        "output_source": {
            "type": "tool_input",
            "tool_code": "research.save_report",
            "field": "content",
            "occurrence": "last_success",
        },
        "required_sections": meta["required_sections"],
        "risk_categories": meta["risk_categories"],
        "key_metrics": meta["key_metrics"],
        "require_ref_id": True,
        "require_source_appendix": True,
        "require_mock_fixture": True,
        "min_tool_calls": 5,
        "required_skill_codes": [
            "research.market",
            "research.fundamentals",
            "research.news",
            "research.industry",
            "research.risk",
            "research.report",
        ],
        "disclaimer": meta["disclaimer"],
    }
    assert validate_rules(rules, 60, 100) == []

    tool_entries = [e for e in trace_json["entries"] if e.get("type") == "TOOL_CALL"]
    facts_by_ref = {}
    for entry in tool_entries:
        resp = entry.get("content", {}).get("response", {}).get("content", {})
        for fact in (resp or {}).get("facts", []):
            if fact.get("ref_id"):
                facts_by_ref[fact["ref_id"]] = fact
    trace_features = {
        "tool_calls": [{"tool_code": e["label"], "status": e["status"]} for e in tool_entries],
        "success_tool_call_count": sum(1 for e in tool_entries if e["status"] == "SUCCESS"),
        "applied_skill_codes": [s["skill_code"] for s in trace_json["run"].get("applied_skills", [])],
        "facts_by_ref": facts_by_ref,
    }

    # 本地基线核验
    scripts_dir = str(REPO_ROOT / 'demo' / 'xingcaifu-research' / 'scripts')
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    from verify_report import verify_local

    local = verify_local(last, meta)
    platform = evaluate_rules(
        rules,
        text=report,
        trace=trace_features,
        min_score=60,
        max_score=100,
    )
    assert local["failures"] == [], f"本地基线失败: {local['failures']}"
    assert platform["verdict_status"] == VerdictStatus.VALID
    assert platform["passed"] is True and platform["score"] == 100.0
    failed_items = [e for e in platform["evidence"] if not e["passed"]]
    assert failed_items == [], f"平台规则未通过项: {failed_items}"
