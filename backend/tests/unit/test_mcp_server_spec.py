"""接入点登记校验：端点规则必须与 MCP 工具契约同源，错误定位用接入点自己的字段名。"""

from __future__ import annotations

import pytest

from agent_platform.contexts.catalog.domain.mcp_server import validate_server_spec
from agent_platform.shared.errors import ValidationFailedError

BASE = {
    "code": "knowledge",
    "name": "知识库接入点",
    "transport": "streamable_http",
    "url": "https://knowledge.example.com/mcp",
    "timeout_s": 15,
}


def _field(payload: dict) -> str:
    with pytest.raises(ValidationFailedError) as excinfo:
        validate_server_spec(payload)
    return str(excinfo.value.details[0]["field"])


def test_valid_payload_is_normalized() -> None:
    normalized = validate_server_spec({**BASE, "description": "  知识库  "})

    assert normalized["code"] == "knowledge"
    assert normalized["name"] == "知识库接入点"
    assert normalized["description"] == "知识库"
    assert normalized["transport"] == "streamable_http"
    assert normalized["timeout_s"] == 15.0
    assert normalized["headers"] == {}
    assert normalized["auth"] == {"type": "none"}


def test_stdio_transport_is_rejected() -> None:
    assert _field({**BASE, "transport": "stdio"}) == "transport"


def test_relative_url_is_rejected() -> None:
    assert _field({**BASE, "url": "knowledge.example.com/mcp"}) == "url"


def test_timeout_above_platform_limit_is_rejected() -> None:
    assert _field({**BASE, "timeout_s": 61}) == "timeout_s"


def test_unknown_auth_type_is_rejected() -> None:
    assert _field({**BASE, "auth": {"type": "basic"}}) == "auth.type"


def test_illegal_code_is_rejected() -> None:
    assert _field({**BASE, "code": "知 识库"}) == "code"
