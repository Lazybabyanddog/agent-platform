"""发起星财富投研多候选离线评估，轮询至终态并打印报告摘要。

默认使用唯一化的 report_key（避免多个单元互相覆盖落盘报告），轮询超过 --timeout-s
主动非零退出并打印运行 ID 与排查提示，绝不无限静默等待。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bootstrap  # noqa: E402
from verify_report import (  # noqa: E402
    FIXTURES_DIR,
    OUTPUT_DIR,
    load_json,
    register_evaluation,
)

TERMINAL_STATUSES = {"SUCCESS", "FAILED", "CANCELLED"}


def normalize_api_base(raw: str) -> str:
    base = raw.strip().rstrip("/")
    if not base:
        raise ValueError("base-url 不能为空")
    if not base.endswith("/api/v1"):
        base = f"{base}/api/v1"
    return base


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="发起星财富 Demo 离线评估（2 组以上候选对照）并轮询报告",
    )
    parser.add_argument(
        "--model-ids",
        required=True,
        help="逗号分隔的 2 个及以上不重复模型 ID，各候选在基准 Agent 版本上覆盖 model_id",
    )
    parser.add_argument(
        "--agent-version-id",
        default=None,
        help="基准 Agent 版本 ID（base_agent_version_id）；缺省读取 output/bootstrap_ids.json",
    )
    parser.add_argument(
        "--base-url",
        default=bootstrap.API_BASE,
        help="平台 API 地址（可传 http://host:8010 或完整 .../api/v1），默认取 PLATFORM_API_URL",
    )
    parser.add_argument(
        "--timeout-s",
        type=float,
        default=600.0,
        help="轮询最长等待秒数（默认 600），超时主动退出并打印运行 ID 与排查提示",
    )
    parser.add_argument("--poll-interval", type=float, default=3.0, help="轮询间隔秒数（默认 3）")
    parser.add_argument("--allow-multi-diff", action="store_true", help="允许多差异维度候选对照")
    parser.add_argument("--max-units", type=int, default=None, help="可选：单元执行数预算上限")
    parser.add_argument("--max-tokens", type=int, default=None, help="可选：Token 预算上限")
    parser.add_argument(
        "--input-overrides",
        default=None,
        help="可选：JSON 对象字符串，作为所有候选共享的 Prompt 入参覆盖",
    )
    return parser


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.timeout_s <= 0:
        parser.error("--timeout-s 必须大于 0")
    if args.poll_interval <= 0:
        parser.error("--poll-interval 必须大于 0")
    if args.max_units is not None and args.max_units <= 0:
        parser.error("--max-units 必须大于 0")
    if args.max_tokens is not None and args.max_tokens <= 0:
        parser.error("--max-tokens 必须大于 0")

    model_ids = [m.strip() for m in args.model_ids.split(",") if m.strip()]
    if len(model_ids) < 2 or len(set(model_ids)) != len(model_ids):
        parser.error("--model-ids 需至少提供 2 个不重复的模型 ID，以构造 2 组以上候选")
    args.resolved_model_ids = model_ids

    if not args.agent_version_id:
        ids_file = OUTPUT_DIR / "bootstrap_ids.json"
        if not ids_file.exists():
            parser.error(
                "未指定 --agent-version-id 且 output/bootstrap_ids.json 不存在，请先运行 bootstrap.py"
            )
        args.agent_version_id = load_json(ids_file)["agent_version_id"]

    try:
        args.resolved_base_url = normalize_api_base(args.base_url)
    except ValueError as exc:
        parser.error(str(exc))

    args.resolved_input_overrides = None
    if args.input_overrides is not None:
        try:
            parsed = json.loads(args.input_overrides)
        except json.JSONDecodeError as exc:
            parser.error(f"--input-overrides 不是合法 JSON：{exc}")
        if not isinstance(parsed, dict):
            parser.error("--input-overrides 必须是 JSON 对象")
        args.resolved_input_overrides = parsed
    return args


def _fmt_rate(value: Any) -> str:
    return "N/A" if value is None else f"{float(value) * 100:.2f}%"


def _print_metric_block(title: str, block: dict[str, Any]) -> None:
    print(
        f"  {title}: pass_rate={_fmt_rate(block.get('pass_rate'))}, "
        f"avg_score={block.get('avg_score')}, "
        f"passed={block.get('passed')}, failed_verdict={block.get('failed_verdict')}, "
        f"valid_count={block.get('valid_count')}/{block.get('total_units')}, "
        f"failure_counts={block.get('failure_counts')}"
    )


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    bootstrap.API_BASE = args.resolved_base_url
    api = bootstrap.login()

    meta = load_json(FIXTURES_DIR / "nvda_report_meta.json")
    reg = register_evaluation(api, meta)
    dataset_version_id = reg["dataset_version_id"]
    scorer_version_id = reg["scorer_version_id"]
    print(
        f"[OK] 绑定版本 dataset_version_id={dataset_version_id} (v{reg['dataset_version_no']}), "
        f"scorer_version_id={scorer_version_id} (v{reg['scorer_version_no']})",
        flush=True,
    )

    model_names: dict[str, str] = {}
    try:
        for m in api.get("/models"):
            model_names[str(m.get("id"))] = str(m.get("name") or m.get("code") or "")
    except RuntimeError:
        pass

    candidates = []
    for idx, model_id in enumerate(args.resolved_model_ids, start=1):
        label_suffix = model_names.get(model_id) or model_id[:8]
        candidates.append(
            {
                "key": f"model-{idx}",
                "label": f"model-{idx} ({label_suffix})",
                "base_agent_version_id": args.agent_version_id,
                "overrides": {"model_id": model_id},
            }
        )

    payload: dict[str, Any] = {
        "dataset_version_id": dataset_version_id,
        "scorer_version_id": scorer_version_id,
        "candidates": candidates,
        "unique_input_keys": ["report_key"],
        "allow_multi_diff": bool(args.allow_multi_diff),
        "env": "DEV",
    }
    if args.max_units is not None:
        payload["max_units"] = args.max_units
    if args.max_tokens is not None:
        payload["max_tokens"] = args.max_tokens
    if args.resolved_input_overrides is not None:
        payload["input_overrides"] = args.resolved_input_overrides

    created = api.post("/evaluation/runs", json=payload)
    run_id = str(created["id"])
    print(f"[OK] 已发起离线评估 run_id={run_id}，共 {len(candidates)} 组候选", flush=True)

    started = time.monotonic()
    deadline = started + args.timeout_s
    last_status = ""
    while True:
        detail = api.get(f"/evaluation/runs/{run_id}")
        status = str(detail["status"])
        elapsed = time.monotonic() - started
        progress = detail.get("progress") or {}
        summary_line = (
            f"  elapsed={elapsed:.1f}s status={status} progress={json.dumps(progress, ensure_ascii=False)}"
        )
        if status != last_status:
            print(summary_line, flush=True)
            last_status = status
        else:
            print(f"  elapsed={elapsed:.1f}s status={status} (polling)", flush=True)

        if status in TERMINAL_STATUSES:
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print(
                f"\n[TIMEOUT] 离线评估 run_id={run_id} 超过 --timeout-s={args.timeout_s}s 仍未终态 "
                f"（当前 status={status}, coordinator_hint={detail.get('coordinator_hint')}）。",
                file=sys.stderr,
                flush=True,
            )
            print(
                "排查提示：\n"
                "  1. 确认 evaluation-coordinator 已启动：\n"
                "     python -m agent_platform.workers.evaluation_coordinator\n"
                "  2. 确认 outbox 与 runner 进程在线，且 RabbitMQ/PostgreSQL 正常\n"
                "  3. 确认星财富 mock LLM(:9000) 与 5 个 MCP Server(:8101-8105) 已启动\n"
                "  4. 手动查询进度：GET "
                f"{args.resolved_base_url}/evaluation/runs/{run_id} 或控制台「评估中心」",
                file=sys.stderr,
                flush=True,
            )
            return 2
        time.sleep(min(args.poll_interval, max(0.05, remaining)))

    report = api.get(f"/evaluation/runs/{run_id}/report")
    bound_dataset = str(report.get("dataset_version_id"))
    bound_scorer = str(report.get("scorer_version_id"))
    if bound_dataset != str(dataset_version_id) or bound_scorer != str(scorer_version_id):
        print(
            f"[FAIL] 报告版本绑定不一致：期望 ({dataset_version_id}, {scorer_version_id})，"
            f"实际 ({bound_dataset}, {bound_scorer})",
            file=sys.stderr,
        )
        return 1

    print(f"\n[OK] 运行终态 status={status}，报告 ready={report.get('ready')}，版本绑定核对一致")
    if report.get("source_run_id"):
        print(f"  复跑来源 source_run_id={report['source_run_id']}")
    print(f"  diff_dimensions={report.get('diff_dimensions')}")
    _print_metric_block("验收集(VALIDATION)", report.get("validation") or {})
    _print_metric_block("调参集(TUNING)", report.get("tuning") or {})
    _print_metric_block("整体(overall)", report.get("overall") or {})

    print("\n各候选对比摘要：")
    for item in report.get("by_candidate") or []:
        val = item.get("validation") or {}
        tun = item.get("tuning") or {}
        cost = item.get("cost") or {}
        print(
            f"  - {item.get('candidate_key')} [{item.get('label')}] model_id={item.get('model_id')}\n"
            f"      验收集通过率={_fmt_rate(val.get('pass_rate'))} 均分={val.get('avg_score')} "
            f"(valid={val.get('valid_count')}, 未通过={val.get('failed_verdict')}, "
            f"failure_counts={val.get('failure_counts')})\n"
            f"      调参集通过率={_fmt_rate(tun.get('pass_rate'))} 均分={tun.get('avg_score')} | "
            f"Token={cost.get('total_tokens')} LLM调用={cost.get('llm_call_count')}"
        )

    compare = api.post("/evaluation/reports/compare", json={"run_ids": [run_id]})
    if compare.get("compatible"):
        print(f"  同运行候选对比 compatible=True, 独有失败项数={len(compare.get('unique_failures') or [])}")
    else:
        print(f"  同运行候选对比 compatible=False, mismatches={compare.get('mismatches')}")

    return 0 if status == "SUCCESS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
