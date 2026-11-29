"""MCP 接入点的登记校验。

接入点只表达「一个服务端 + 一套连接配置」：传输方式、地址、鉴权、请求头、超时。
这些字段与 MCP 工具契约的同名字段结构完全一致（导入时直接浅拷贝），因此端点部分
复用 `validate_mcp_endpoint()`，不写第三份规则——三份规则迟早漂移成
「接入点能登记、工具保存被拒」或「探活 401、调用正常」。

差别只在错误定位：契约里字段是 `spec.url`，接入点请求体里是 `url`，
所以这里把字段前缀改写成本接口自己的名字，其余一字不改。
"""

from __future__ import annotations

import re
from typing import Any

from agent_platform.contexts.catalog.domain.tool import (
    MAX_DESCRIPTION_LENGTH,
    validate_mcp_endpoint,
)
from agent_platform.shared.errors import ValidationFailedError

MAX_CODE_LENGTH = 64
MAX_NAME_LENGTH = 160
CODE_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")

_ENDPOINT_PREFIX = "spec."


def validate_server_spec(payload: dict[str, Any]) -> dict[str, Any]:
    """校验并归一化接入点登记入参，返回可直接落库的字段集合。"""
    code = _normalize_code(payload.get("code"))
    name = _normalize_name(payload.get("name"))
    description = _normalize_description(payload.get("description"))

    try:
        endpoint = validate_mcp_endpoint(payload)
    except ValidationFailedError as exc:
        raise _localize(exc) from exc

    return {"code": code, "name": name, "description": description, **endpoint}


def _localize(exc: ValidationFailedError) -> ValidationFailedError:
    """把 `spec.xxx` 改写成接入点请求体里的 `xxx`，不改变任何判定逻辑。"""
    details: list[dict[str, Any]] = []
    for detail in exc.details:
        field = str(detail.get("field") or "")
        if field.startswith(_ENDPOINT_PREFIX):
            field = field[len(_ENDPOINT_PREFIX) :]
        details.append({**detail, "field": field})
    return ValidationFailedError(exc.message, details=details)


def _normalize_code(raw: Any) -> str:
    code = str(raw or "").strip()
    if not code:
        raise ValidationFailedError.for_field("code", "is required")
    if len(code) > MAX_CODE_LENGTH or not CODE_PATTERN.match(code):
        raise ValidationFailedError.for_field(
            "code",
            f"must be 1~{MAX_CODE_LENGTH} characters of letters, digits, '_', '.' or '-'",
        )
    return code


def _normalize_name(raw: Any) -> str:
    name = str(raw or "").strip()
    if not name:
        raise ValidationFailedError.for_field("name", "is required")
    if len(name) > MAX_NAME_LENGTH:
        raise ValidationFailedError.for_field(
            "name", f"must be at most {MAX_NAME_LENGTH} characters"
        )
    return name


def _normalize_description(raw: Any) -> str | None:
    if raw is None:
        return None
    description = str(raw).strip()
    if not description:
        return None
    if len(description) > MAX_DESCRIPTION_LENGTH:
        raise ValidationFailedError.for_field(
            "description", f"must be at most {MAX_DESCRIPTION_LENGTH} characters"
        )
    return description
