"""报告服务模拟 MCP Server（端口 8105）：落盘、导出提交与状态查询。"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Annotated

from pydantic import Field

from common import (
    DONE,
    FAILED,
    NOT_FOUND,
    OUTPUT_DIR,
    SUCCESS,
    ToolResult,
    load_fixture,
    make_server,
    make_fact,
    serve,
)

m = make_server("xingcaifu-report")
JOBS_DIR = OUTPUT_DIR / "jobs"
SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
META = load_fixture("nvda_report_meta.json")


def _safe_id(value: str) -> str:
    cleaned = value.strip()
    if not SAFE_ID.match(cleaned):
        raise ValueError(f"invalid id: {value!r}")
    return cleaned


def _stub_pdf(title: str, run_id: str) -> bytes:
    """生成单页 ASCII 占位 PDF，演示导出任务的 submit/poll 链路。"""
    line = f"Xingcaifu Research Report Demo | run_id={run_id} | {title[:60]}"
    line = "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in line)
    escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 11 Tf 40 740 Td ({escaped}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii") + body + b"\nendobj\n")
    xref_start = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_start}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def _disclaimer_fact(run_id: str) -> dict:
    return make_fact(
        ref_id=f"RP-SAVE-{run_id[:12]}",
        fact="报告保存声明",
        value=META["disclaimer"],
        unit="TEXT",
        source=META["source"],
        as_of=META["as_of"],
        url=META["url"],
    )


@m.tool(
    name="save_research_report",
    description="按 run_id 幂等保存 Markdown 研究报告到演示目录，返回文件路径、字节数与 SHA-256 摘要。",
    structured_output=True,
)
def save_research_report(
    run_id: Annotated[str, Field(description="运行标识，仅允许字母数字与 _.-")],
    content: Annotated[str, Field(description="完整 Markdown 报告正文")],
    title: Annotated[str, Field(description="报告标题")] = "星财富 AI 投研分析报告",
) -> ToolResult:
    safe_run_id = _safe_id(run_id)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTPUT_DIR / f"{safe_run_id}.md"
    payload = f"# {title}\n\n{content.strip()}\n"
    path.write_text(payload, encoding="utf-8")
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return ToolResult(
        status=SUCCESS,
        as_of=META["as_of"],
        facts=[_disclaimer_fact(safe_run_id)],
        data={
            "run_id": safe_run_id,
            "path": str(path),
            "bytes": len(payload.encode("utf-8")),
            "sha256": digest,
            "disclaimer": META["disclaimer"],
        },
    )


@m.tool(
    name="export_report_pdf",
    description="提交 PDF 导出任务并立即返回 task_id；实际产物由 query_report_job 轮询获取，不依赖 MCP 会话状态。",
    structured_output=True,
)
def export_report_pdf(
    run_id: Annotated[str, Field(description="运行标识，仅允许字母数字与 _.-")],
    title: Annotated[str, Field(description="报告标题")] = "星财富 AI 投研分析报告",
) -> ToolResult:
    safe_run_id = _safe_id(run_id)
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    task_id = f"export-{safe_run_id}"
    job_path = JOBS_DIR / f"{task_id}.json"
    job = {
        "task_id": task_id,
        "run_id": safe_run_id,
        "title": title,
        "status": "RUNNING",
        "pdf_path": str(OUTPUT_DIR / f"{safe_run_id}.pdf"),
    }
    job_path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    return ToolResult(
        status=SUCCESS,
        as_of=META["as_of"],
        facts=[],
        data={"task_id": task_id, "status": "RUNNING", "poll_tool": "query_report_job"},
    )


@m.tool(
    name="query_report_job",
    description="按 task_id 查询 PDF 导出任务进度；首次轮询落盘 PDF 并返回 DONE 终态，未知任务返回 NOT_FOUND 终态。",
    structured_output=True,
)
def query_report_job(
    task_id: Annotated[str, Field(description="export_report_pdf 返回的 task_id")],
) -> ToolResult:
    safe_task_id = _safe_id(task_id)
    job_path = JOBS_DIR / f"{safe_task_id}.json"
    if not job_path.exists():
        return ToolResult(status=NOT_FOUND, reason=f"unknown task_id {safe_task_id}", facts=[])
    job = json.loads(job_path.read_text(encoding="utf-8"))
    if job.get("status") == "FAILED":
        return ToolResult(status=FAILED, reason=job.get("reason"), facts=[], data=job)
    pdf_path = Path(job["pdf_path"])
    try:
        if not pdf_path.exists():
            pdf_path.parent.mkdir(parents=True, exist_ok=True)
            pdf_path.write_bytes(_stub_pdf(job.get("title", ""), job["run_id"]))
        job["status"] = "DONE"
        job["bytes"] = pdf_path.stat().st_size
        job_path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:  # pragma: no cover - 磁盘故障场景
        job["status"] = "FAILED"
        job["reason"] = str(exc)
        job_path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        return ToolResult(status=FAILED, reason=str(exc), facts=[], data=job)
    return ToolResult(status=DONE, as_of=META["as_of"], facts=[], data=job)


if __name__ == "__main__":
    serve(m, 8105)
