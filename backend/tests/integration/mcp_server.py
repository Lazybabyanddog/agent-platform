"""进程内真实 MCP server（streamable_http），用于验证协议级行为。

用官方 SDK 的 FastMCP + uvicorn 在后台线程起服务，端点固定在 `/mcp`，
工具 `search_documents` 的结果完全确定，便于断言"平台真的按 MCP 协议调通了"。
"""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import uvicorn
from mcp.server.fastmcp import FastMCP

DOCUMENTS = [
    {"id": "doc-1", "title": "退款政策", "score": 0.93},
    {"id": "doc-2", "title": "发票开具说明", "score": 0.81},
]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_until_listening(port: int, *, timeout_s: float = 15.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"mcp test server did not start on port {port}")


def build_server() -> FastMCP:
    server = FastMCP("test-knowledge")

    @server.tool()
    def search_documents(query: str, limit: int = 2) -> dict[str, Any]:
        """按关键词检索知识库文档。"""
        hits = [item for item in DOCUMENTS if query.strip()][: max(limit, 0)]
        return {"query": query, "hits": len(hits), "documents": hits}

    return server


def build_multi_tool_server() -> FastMCP:
    """三个确定性工具：用于批量导入、关联与漂移场景。

    刻意与 `build_server()` 分开：既有探活用例对工具清单做了有序等值断言，
    往同一个 server 上加工具会把它变成一个脆弱的测试。
    """
    server = FastMCP("test-order")

    @server.tool()
    def list_orders(status: str = "open") -> dict[str, Any]:
        """按状态列出订单。"""
        return {"status": status, "orders": [{"id": "o-1", "status": status}]}

    @server.tool()
    def create_order(customer_id: str, amount: int = 1) -> dict[str, Any]:
        """提交一张订单。"""
        return {"order_id": f"ord-{customer_id}-{amount}", "customer_id": customer_id}

    @server.tool()
    def cancel_order(order_id: str) -> dict[str, Any]:
        """取消订单。"""
        return {"order_id": order_id, "cancelled": True}

    return server


@contextmanager
def _serve(server: FastMCP) -> Iterator[str]:
    port = _free_port()
    app = server.streamable_http_app()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", lifespan="on")
    running = uvicorn.Server(config)
    thread = threading.Thread(target=lambda: asyncio.run(running.serve()), daemon=True)
    thread.start()
    try:
        _wait_until_listening(port)
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        running.should_exit = True
        thread.join(timeout=10)


@contextmanager
def local_mcp_server() -> Iterator[str]:
    """起一个本地 MCP server，产出可被客户端直接使用的 URL。"""
    with _serve(build_server()) as url:
        yield url


@contextmanager
def local_multi_tool_server() -> Iterator[str]:
    """起一个声明了三个工具的本地 MCP server。"""
    with _serve(build_multi_tool_server()) as url:
        yield url
