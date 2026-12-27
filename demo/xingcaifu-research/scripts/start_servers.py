"""在同一进程内启动五个模拟 MCP Server（8101-8105）与本地确定性模拟模型（9000）。"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_servers"))

import company_server  # noqa: E402
import market_server  # noqa: E402
import news_server  # noqa: E402
import report_server  # noqa: E402
import research_server  # noqa: E402
from mock_llm import app as mock_llm_app  # noqa: E402

SERVERS = [
    (8101, market_server.m.streamable_http_app()),
    (8102, company_server.m.streamable_http_app()),
    (8103, news_server.m.streamable_http_app()),
    (8104, research_server.m.streamable_http_app()),
    (8105, report_server.m.streamable_http_app()),
    (9000, mock_llm_app),
]


def main() -> None:
    instances: list[uvicorn.Server] = []
    threads: list[threading.Thread] = []
    for port, app in SERVERS:
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            access_log=False,
        )
        server = uvicorn.Server(config)
        server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        instances.append(server)
        thread = threading.Thread(target=server.run, name=f"mcp-{port}", daemon=True)
        thread.start()
        threads.append(thread)
        print(f"started mock MCP server on http://127.0.0.1:{port}/mcp", flush=True)
    try:
        for thread in threads:
            thread.join()
    except KeyboardInterrupt:
        for server in instances:
            server.should_exit = True


if __name__ == "__main__":
    main()
