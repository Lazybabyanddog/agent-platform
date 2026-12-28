"""声明式规则评分引擎：固定算子解释执行，绝不调用 eval/exec。

支持两种兼容形态（可单独或组合使用）：
1. 通用 ``rules.checks`` 数组（contains / not_contains / regex / non_empty /
   section_present / numeric_compare）。
2. 星财富等已登记评分器使用的顶层命名规则键（required_sections、key_metrics、min_tool_calls 等）。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Any

from agent_platform.contexts.evaluation.domain.enums import VerdictStatus

ALLOWED_CHECK_TYPES = frozenset(
    {"contains", "not_contains", "regex", "non_empty", "section_present", "numeric_compare"}
)
NUMERIC_OPERATORS = frozenset({"gte", "lte", "gt", "lt", "eq", "between"})
OUTPUT_SOURCE_TYPES = frozenset({"final_output", "tool_input", "tool_output"})

NAMED_RULE_KEYS = frozenset(
    {
        "required_sections",
        "risk_categories",
        "key_metrics",
        "require_ref_id",
        "require_source_appendix",
        "require_mock_fixture",
        "min_tool_calls",
        "required_skill_codes",
        "disclaimer",
    }
)
RESERVED_RULE_KEYS = frozenset({"checks", "output_source", "pass_score"})
ALLOWED_TOP_KEYS = NAMED_RULE_KEYS | RESERVED_RULE_KEYS
TRACE_RULE_KEYS = frozenset({"min_tool_calls", "required_skill_codes"})

REF_PATTERN = re.compile(r"\[([A-Z]{2}-[A-Z]-\d{3})\]")
APPENDIX_HEADING = "### 来源附录"
NUMBER_PATTERN = re.compile(r"-?\d+(?:\.\d+)?")


def _is_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float, Decimal)):
        return True
    if isinstance(value, str) and value.strip():
        try:
            Decimal(value.strip())
            return True
        except InvalidOperation:
            return False
    return False


def _decimal(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None


def _str_list_problems(value: Any, field: str) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value or not all(isinstance(v, str) and v.strip() for v in value):
        return [{"field": field, "reason": "must be a non-empty list of non-empty strings"}]
    return []


def _validate_output_source(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, dict):
        return [{"field": "rules.output_source", "reason": "must be an object"}]
    problems: list[dict[str, Any]] = []
    src_type = value.get("type")
    if src_type not in OUTPUT_SOURCE_TYPES:
        problems.append({"field": "rules.output_source.type", "reason": f"unsupported type {src_type!r}"})
    if src_type in {"tool_input", "tool_output"}:
        if not isinstance(value.get("tool_code"), str) or not value["tool_code"].strip():
            problems.append({"field": "rules.output_source.tool_code", "reason": "tool_code is required"})
        if not isinstance(value.get("field"), str) or not value["field"].strip():
            problems.append({"field": "rules.output_source.field", "reason": "field is required"})
        occurrence = value.get("occurrence", "last_success")
        if not (
            occurrence in {"last_success", "first_success"}
            or (isinstance(occurrence, int) and not isinstance(occurrence, bool) and occurrence >= 1)
        ):
            problems.append({"field": "rules.output_source.occurrence", "reason": "invalid occurrence"})
    if "fallback_to_final_output" in value and not isinstance(value["fallback_to_final_output"], bool):
        problems.append(
            {"field": "rules.output_source.fallback_to_final_output", "reason": "must be boolean"}
        )
    return problems


def validate_rules(rules: Any, min_score: int, max_score: int) -> list[dict[str, Any]]:
    """校验声明式规则配置；返回问题列表（为空表示合法）。"""
    if not isinstance(rules, dict):
        return [{"field": "rules", "reason": "rules must be an object"}]
    problems: list[dict[str, Any]] = []
    for key in rules:
        if key not in ALLOWED_TOP_KEYS:
            problems.append({"field": f"rules.{key}", "reason": "unknown rule field"})
    if "output_source" in rules:
        problems.extend(_validate_output_source(rules["output_source"]))
    if "pass_score" in rules and (
        not _is_number(rules["pass_score"]) or not (min_score <= float(rules["pass_score"]) <= max_score)
    ):
        problems.append(
            {
                "field": "rules.pass_score",
                "reason": f"pass_score must be a number between {min_score} and {max_score}",
            }
        )
    if "checks" in rules:
        checks = rules["checks"]
        if not isinstance(checks, list) or not checks:
            problems.append({"field": "rules.checks", "reason": "checks must be a non-empty array"})
        else:
            for index, item in enumerate(checks):
                prefix = f"rules.checks[{index}]"
                if not isinstance(item, dict):
                    problems.append({"field": prefix, "reason": "check item must be an object"})
                    continue
                ctype = item.get("type")
                if ctype not in ALLOWED_CHECK_TYPES:
                    problems.append({"field": f"{prefix}.type", "reason": f"unknown rule operator {ctype!r}"})
                    continue
                if ctype in {"contains", "not_contains", "section_present"} and (
                    not isinstance(item.get("value"), str) or not item["value"].strip()
                ):
                    problems.append({"field": f"{prefix}.value", "reason": "non-empty string value required"})
                if ctype == "regex":
                    pattern = item.get("value")
                    if not isinstance(pattern, str) or not pattern:
                        problems.append({"field": f"{prefix}.value", "reason": "non-empty regex required"})
                    else:
                        try:
                            re.compile(pattern)
                        except re.error:
                            problems.append(
                                {"field": f"{prefix}.value", "reason": "invalid regular expression"}
                            )
                if ctype == "numeric_compare":
                    if not _is_number(item.get("value")):
                        problems.append({"field": f"{prefix}.value", "reason": "numeric value required"})
                    op = item.get("operator")
                    if op not in NUMERIC_OPERATORS:
                        problems.append(
                            {
                                "field": f"{prefix}.operator",
                                "reason": f"operator must be in {sorted(NUMERIC_OPERATORS)}",
                            }
                        )
                    if op == "between" and not _is_number(item.get("max")):
                        problems.append(
                            {"field": f"{prefix}.max", "reason": "between operator requires numeric max"}
                        )
                    if "pattern" in item and item["pattern"] is not None:
                        try:
                            re.compile(str(item["pattern"]))
                        except re.error:
                            problems.append(
                                {"field": f"{prefix}.pattern", "reason": "invalid extraction regex"}
                            )
                if "weight" in item and (not _is_number(item["weight"]) or float(item["weight"]) <= 0):
                    problems.append({"field": f"{prefix}.weight", "reason": "weight must be positive"})
                if "required" in item and not isinstance(item["required"], bool):
                    problems.append({"field": f"{prefix}.required", "reason": "required must be boolean"})
                if "id" in item and (not isinstance(item["id"], str) or not item["id"].strip()):
                    problems.append({"field": f"{prefix}.id", "reason": "id must be non-empty string"})

    if "required_sections" in rules:
        problems.extend(_str_list_problems(rules["required_sections"], "rules.required_sections"))
    if "risk_categories" in rules:
        problems.extend(_str_list_problems(rules["risk_categories"], "rules.risk_categories"))
    if "required_skill_codes" in rules:
        problems.extend(_str_list_problems(rules["required_skill_codes"], "rules.required_skill_codes"))
    if "min_tool_calls" in rules:
        mtc = rules["min_tool_calls"]
        if not isinstance(mtc, int) or isinstance(mtc, bool) or mtc < 0:
            problems.append(
                {"field": "rules.min_tool_calls", "reason": "min_tool_calls must be a non-negative integer"}
            )
    for flag in ("require_ref_id", "require_source_appendix", "require_mock_fixture"):
        if flag in rules and not isinstance(rules[flag], bool):
            problems.append({"field": f"rules.{flag}", "reason": f"{flag} must be boolean"})
    if "disclaimer" in rules and (
        not isinstance(rules["disclaimer"], str) or not rules["disclaimer"].strip()
    ):
        problems.append({"field": "rules.disclaimer", "reason": "disclaimer must be non-empty string"})
    if "key_metrics" in rules:
        km = rules["key_metrics"]
        if isinstance(km, dict):
            if not km or not all(isinstance(k, str) and k.strip() for k in km):
                problems.append(
                    {
                        "field": "rules.key_metrics",
                        "reason": "key_metrics object keys must be non-empty strings",
                    }
                )
        elif isinstance(km, list):
            if not km:
                problems.append(
                    {"field": "rules.key_metrics", "reason": "key_metrics list must be non-empty"}
                )
            for index, entry in enumerate(km):
                if (
                    not isinstance(entry, dict)
                    or not isinstance(entry.get("ref_id"), str)
                    or "expected_value" not in entry
                ):
                    problems.append(
                        {
                            "field": f"rules.key_metrics[{index}]",
                            "reason": "each key metric needs ref_id and expected_value",
                        }
                    )
        else:
            problems.append(
                {"field": "rules.key_metrics", "reason": "key_metrics must be an array or object"}
            )

    has_named = any(key in rules for key in NAMED_RULE_KEYS)
    has_checks = isinstance(rules.get("checks"), list) and bool(rules.get("checks"))
    if not has_named and not has_checks:
        problems.append({"field": "rules", "reason": "at least one rule check is required"})
    return problems


def _appendix_rows(text: str) -> dict[str, list[str]]:
    rows: dict[str, list[str]] = {}
    _, sep, appendix = text.partition(APPENDIX_HEADING)
    if not sep:
        return rows
    for line in appendix.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) < 2 or cells[0] in ("ref_id", "---"):
            continue
        if re.fullmatch(r"[A-Z]{2}-[A-Z]-\d{3}", cells[0]):
            rows[cells[0]] = cells
    return rows


def _section_body(text: str, heading_keyword: str) -> str:
    for line in text.splitlines():
        if line.startswith("### ") and heading_keyword in line:
            rest = text[text.index(line) + len(line) :]
            nxt = rest.find("\n### ")
            return rest if nxt < 0 else rest[:nxt]
    return ""


def _same_number(a: Any, b: Any) -> bool:
    da, db = _decimal(a), _decimal(b)
    if da is not None and db is not None:
        return da == db
    return str(a) == str(b)


class _Check:
    def __init__(
        self,
        *,
        check_id: str,
        label: str,
        weight: float,
        required: bool,
        needs_trace: bool,
        fn,
        expected: str,
    ) -> None:
        self.id = check_id
        self.label = label
        self.weight = weight
        self.required = required
        self.needs_trace = needs_trace
        self.fn = fn
        self.expected = expected


def _compile_named_checks(rules: dict[str, Any]) -> list[_Check]:
    checks: list[_Check] = []
    idx = 0

    def add(label: str, fn, expected: str, *, needs_trace: bool = False) -> None:
        nonlocal idx
        idx += 1
        checks.append(
            _Check(
                check_id=f"named_{idx}",
                label=label,
                weight=1.0,
                required=True,
                needs_trace=needs_trace,
                fn=fn,
                expected=expected,
            )
        )

    for section in rules.get("required_sections", []):
        add(
            f"必需章节「{section}」",
            lambda text, trace, s=section: bool(
                re.search(rf"^###\s+{re.escape(s)}(?:\s|$)", text, flags=re.M)
            ),
            f"包含章节 ### {section}",
        )

    if rules.get("risk_categories"):
        risk_cats = list(rules["risk_categories"])

        def check_risk(text: str, trace: dict[str, Any] | None) -> bool:
            body = _section_body(text, "风险清单")
            if not body:
                return False
            return all(
                any(f"**{cat}**" in line and REF_PATTERN.search(line) for line in body.splitlines())
                for cat in risk_cats
            )

        add("风险类别覆盖并附引用", check_risk, f"覆盖 {', '.join(risk_cats)}")

    km = rules.get("key_metrics")
    if km:
        metrics = (
            list(km)
            if isinstance(km, list)
            else [{"ref_id": None, "label": k, "expected_value": v} for k, v in km.items()]
        )
        for metric in metrics:
            ref_id = metric.get("ref_id")
            label = metric.get("label") or ref_id or "指标"
            expected_value = metric["expected_value"]
            unit = metric.get("unit")

            def check_metric(
                text: str, trace: dict[str, Any] | None, m=metric, r=ref_id, ev=expected_value, u=unit
            ) -> bool:
                body, _, appendix = text.partition(APPENDIX_HEADING)
                rows = _appendix_rows(text)
                facts = (trace or {}).get("facts_by_ref") or {}
                if r and r in facts:
                    fact = facts[r]
                    if u is not None and fact.get("unit") is not None and fact.get("unit") != u:
                        return False
                    fact_val = fact.get("value")
                    if not _same_number(fact_val, ev):
                        return False
                    rendered = str(fact_val)
                    in_report = any(
                        (str(ev) in line or rendered in line) and f"[{r}]" in line
                        for line in body.splitlines()
                    )
                    row = rows.get(r, [])
                    in_appendix = len(row) >= 2 and (str(ev) in row[1] or rendered in row[1])
                    return in_report and in_appendix
                # 无轨迹事实时按正文文本核对：包含 [ref_id] 的行出现期望值
                needle_values = {str(ev).rstrip("0").rstrip(".") if "." in str(ev) else str(ev), str(ev)}
                if _is_number(ev):
                    d = _decimal(ev)
                    assert d is not None
                    needle_values.add(f"{d.normalize()}")
                    needle_values.add(f"{float(d):g}")
                for line in body.splitlines():
                    if r and f"[{r}]" not in line:
                        continue
                    for needle in needle_values:
                        if needle and needle in line:
                            return True
                return False

            add(
                f"关键指标 {label} = {expected_value}",
                check_metric,
                f"{label}={expected_value}{unit or ''}",
                needs_trace=False,
            )

    if rules.get("require_ref_id"):

        def check_ref(text: str, trace: dict[str, Any] | None) -> bool:
            body = text.split(APPENDIX_HEADING, 1)[0]
            cited = set(REF_PATTERN.findall(body))
            rows = _appendix_rows(text)
            if not cited or not cited.issubset(rows.keys()):
                return False
            facts = (trace or {}).get("facts_by_ref") if trace else None
            if facts and not cited.issubset(facts.keys()):
                return False
            return True

        add("正文引用可在来源附录解析", check_ref, "ref_id 均在来源附录中登记")

    if rules.get("require_source_appendix"):

        def check_appendix(text: str, trace: dict[str, Any] | None) -> bool:
            if APPENDIX_HEADING not in text:
                return False
            rows = _appendix_rows(text)
            return bool(rows) and all(len(cells) >= 5 and all(cells[2:5]) for cells in rows.values())

        add("来源附录完整", check_appendix, "附录行含 ref_id/摘要/source/as_of/url")

    if rules.get("require_mock_fixture"):

        def check_mock(text: str, trace: dict[str, Any] | None) -> bool:
            facts = (trace or {}).get("facts_by_ref") if trace else None
            if facts:
                return all(f.get("source_type") == "MOCK_FIXTURE" for f in facts.values())
            return "MOCK_FIXTURE" in text or "模拟数据" in text

        add("模拟数据来源声明", check_mock, "MOCK_FIXTURE 或模拟数据声明", needs_trace=False)

    if "min_tool_calls" in rules:
        min_calls = int(rules["min_tool_calls"])
        add(
            f"至少 {min_calls} 次工具调用",
            lambda text, trace, n=min_calls: (
                trace.get("success_tool_call_count", 0) >= n
                and all(t.get("status") == "SUCCESS" for t in trace.get("tool_calls", []))
            ),
            f"成功工具调用数 >= {min_calls} 且全部成功",
            needs_trace=True,
        )

    if rules.get("required_skill_codes"):
        skill_codes = set(rules["required_skill_codes"])
        add(
            "必需 Skill 已应用",
            lambda text, trace, s=skill_codes: s.issubset(set(trace.get("applied_skill_codes", []))),
            f"applied_skills 包含 {', '.join(sorted(skill_codes))}",
            needs_trace=True,
        )

    if rules.get("disclaimer"):
        disc = rules["disclaimer"]
        add(
            "免责声明存在",
            lambda text, trace, d=disc: d in text,
            disc,
        )

    return checks


def _compile_generic_checks(raw_checks: list[dict[str, Any]]) -> list[_Check]:
    compiled: list[_Check] = []
    for i, item in enumerate(raw_checks):
        ctype = item["type"]
        cid = item.get("id") or f"check_{i + 1}"
        label = item.get("label") or f"{ctype}: {item.get('value', '')}"
        weight = float(item.get("weight", 1))
        required = bool(item.get("required", True))
        value = item.get("value")

        fn: Callable[[str, dict[str, Any] | None], bool]
        if ctype == "contains":

            def contains_fn(text: str, trace: dict[str, Any] | None, v: Any = value) -> bool:
                return str(v) in text

            fn = contains_fn
            expected = f"包含 {value!r}"
        elif ctype == "not_contains":

            def not_contains_fn(text: str, trace: dict[str, Any] | None, v: Any = value) -> bool:
                return str(v) not in text

            fn = not_contains_fn
            expected = f"不包含 {value!r}"
        elif ctype == "regex":
            str_pattern: re.Pattern[str] = re.compile(str(value))

            def regex_fn(text: str, trace: dict[str, Any] | None, p: re.Pattern[str] = str_pattern) -> bool:
                return bool(p.search(text))

            fn = regex_fn
            expected = f"匹配正则 {value!r}"
        elif ctype == "non_empty":

            def non_empty_fn(text: str, trace: dict[str, Any] | None) -> bool:
                return bool(text.strip())

            fn = non_empty_fn
            expected = "正文非空"
        elif ctype == "section_present":

            def section_fn(text: str, trace: dict[str, Any] | None, s: str = str(value)) -> bool:
                return bool(re.search(rf"^###\s+{re.escape(s)}(?:\s|$)", text, flags=re.M))

            fn = section_fn
            expected = f"存在章节 ### {value}"
        else:  # numeric_compare
            op = item["operator"]
            target = _decimal(value)
            upper = _decimal(item.get("max"))
            num_pattern: re.Pattern[str] = (
                re.compile(str(item["pattern"])) if item.get("pattern") else NUMBER_PATTERN
            )

            def numeric_fn(
                text: str,
                trace: dict[str, Any] | None,
                p: re.Pattern[str] = num_pattern,
                operator: str = op,
                t: Decimal | None = target,
                u: Decimal | None = upper,
            ) -> bool:
                m = p.search(text)
                if not m:
                    return False
                raw = m.group(1) if m.groups() else m.group(0)
                num = _decimal(raw)
                if num is None or t is None:
                    return False
                if operator == "gte":
                    return num >= t
                if operator == "lte":
                    return num <= t
                if operator == "gt":
                    return num > t
                if operator == "lt":
                    return num < t
                if operator == "eq":
                    return num == t
                return u is not None and t <= num <= u

            fn = numeric_fn
            expected = f"{op} {value}" + (f"..{item.get('max')}" if op == "between" else "")

        compiled.append(
            _Check(
                check_id=cid,
                label=label,
                weight=weight,
                required=required,
                needs_trace=False,
                fn=fn,
                expected=expected,
            )
        )
    return compiled


def evaluate_rules(
    rules: dict[str, Any],
    *,
    text: str,
    trace: dict[str, Any] | None,
    min_score: int,
    max_score: int,
) -> dict[str, Any]:
    """对已解析的评分正文执行规则求值，返回 verdict_status/score/passed/evidence。"""
    compiled = _compile_named_checks(rules) + _compile_generic_checks(rules.get("checks", []))
    needs_trace_missing = trace is None and any(c.needs_trace for c in compiled)

    total_weight = sum(c.weight for c in compiled) or 1.0
    hit_weight = 0.0
    required_all_passed = True
    evidence: list[dict[str, Any]] = []

    for check in compiled:
        if check.needs_trace and trace is None:
            hit = False
            actual_summary = "轨迹特征缺失"
        else:
            hit = bool(check.fn(text, trace))
            actual_summary = "命中" if hit else "未命中"
            if check.id.startswith("named_") and check.label.startswith("至少"):
                actual_summary = (
                    f"实际成功工具调用 {trace.get('success_tool_call_count', 0) if trace else 0} 次"
                )
        if hit:
            hit_weight += check.weight
        if check.required and not hit:
            required_all_passed = False
        evidence.append(
            {
                "check_id": check.id,
                "label": check.label,
                "expected": check.expected,
                "actual": actual_summary,
                "passed": hit,
                "weight": check.weight,
                "required": check.required,
            }
        )

    ratio = hit_weight / total_weight
    score = round(min_score + (max_score - min_score) * ratio, 2)
    pass_score = rules.get("pass_score")

    if needs_trace_missing:
        return {
            "verdict_status": VerdictStatus.TRACE_MISSING,
            "score": None,
            "passed": None,
            "evidence": evidence,
            "error": {"reason": "trace features unavailable for trajectory rules"},
        }

    if pass_score is not None:
        passed = required_all_passed and score >= float(pass_score)
    else:
        passed = all(item["passed"] for item in evidence)

    return {
        "verdict_status": VerdictStatus.VALID,
        "score": score,
        "passed": passed,
        "evidence": evidence,
        "error": None,
    }
