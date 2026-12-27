"""发起一次星财富投研异步运行，轮询终态并导出运行轨迹。"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bootstrap import OUTPUT_DIR, login  # noqa: E402

TERMINAL = {"SUCCESS", "FAILED", "CANCELLED"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="运行星财富投研 Demo")
    parser.add_argument("--target", default="NVDA", help="研究标的")
    parser.add_argument("--horizon", default="6-12 months", help="研究周期")
    parser.add_argument("--focus", default="未来 6—12 个月潜在风险因素", help="重点关注")
    parser.add_argument(
        "--preferences",
        default="重视数据可核验性与风险清单，优先关注估值、经营、市场、政策四类风险",
        help="用户研究偏好（本次调用传入，非平台长期记忆）",
    )
    parser.add_argument("--report-key", default=None, help="稳定报告标识；缺省自动生成")
    parser.add_argument("--poll-interval", type=float, default=2.0, help="轮询间隔秒")
    parser.add_argument("--max-wait", type=float, default=150.0, help="最长等待秒")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    ids = json.loads((OUTPUT_DIR / "bootstrap_ids.json").read_text(encoding="utf-8"))
    agent_id = ids["agent_id"]
    report_key = args.report_key or (
        f"xingcaifu-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    )
    values = {
        "target": args.target,
        "horizon": args.horizon,
        "focus": args.focus,
        "preferences": args.preferences,
        "report_key": report_key,
    }
    api = login()
    submitted = api.post(
        f"/agents/{agent_id}/runs",
        json={"env": "DEV", "input": values, "session_id": report_key},
    )
    run_id = submitted["run_id"]
    print(f"submitted async run {run_id} (trace_id={submitted['trace_id']}, report_key={report_key})")

    deadline = time.monotonic() + args.max_wait
    last: dict = submitted
    while True:
        last = api.get(f"/runs/{run_id}")
        status = last["status"]
        print(f"  status={status}")
        if status in TERMINAL:
            break
        if time.monotonic() >= deadline:
            raise TimeoutError(f"run {run_id} did not finish within {args.max_wait}s (last={status})")
        time.sleep(args.poll_interval)

    trace_path = OUTPUT_DIR / f"{run_id}.trace.json"
    trace = api.get(f"/runs/{run_id}/trace")
    trace_path.write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")
    report_path = OUTPUT_DIR / f"{report_key}.md"
    record = {
        "run_id": run_id,
        "trace_id": last.get("trace_id"),
        "report_key": report_key,
        "agent_id": agent_id,
        "env": "DEV",
        "status": last["status"],
        "input": values,
        "output": last.get("output"),
        "error": last.get("error"),
        "report_path": str(report_path),
        "trace_path": str(trace_path),
    }
    (OUTPUT_DIR / "last_run.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"finished: status={last['status']} report={report_path} trace={trace_path}")
    if last["status"] != "SUCCESS":
        print(f"error={json.dumps(last.get('error'), ensure_ascii=False)}")
        raise SystemExit(1)
    if not report_path.exists():
        print("warning: save_research_report did not produce output/<report_key>.md; model output in last_run.json")


if __name__ == "__main__":
    main()
