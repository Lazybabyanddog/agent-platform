"""追踪 span 的标识与执行期父子关系。

节点 span 的父子关系靠 contextvars 的栈传递：节点进入时压栈、离开时弹栈，
模型/工具调用在记录时读栈顶作为 ``parent_span_id``，无需改动端口签名。
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar, Token

SPAN_ID_LEN = 16

_node_span_stack: ContextVar[tuple[str, ...]] = ContextVar("node_span_stack", default=())


def new_span_id() -> str:
    """OTel 风格的 16 位十六进制 span 标识。"""
    return uuid.uuid4().hex[:SPAN_ID_LEN]


def run_root_span_id(run_id: uuid.UUID) -> str:
    """一次运行的根 span：节点 span 平级挂在它下面，取值与 run 一一对应。"""
    return run_id.hex[:SPAN_ID_LEN]


def push_node_span(span_id: str) -> Token[tuple[str, ...]]:
    return _node_span_stack.set((*_node_span_stack.get(), span_id))


def pop_node_span(token: Token[tuple[str, ...]]) -> None:
    _node_span_stack.reset(token)


def current_node_span_id() -> str | None:
    stack = _node_span_stack.get()
    return stack[-1] if stack else None


def current_node_span_stack() -> tuple[str, ...]:
    return _node_span_stack.get()


__all__ = [
    "SPAN_ID_LEN",
    "current_node_span_id",
    "current_node_span_stack",
    "new_span_id",
    "pop_node_span",
    "push_node_span",
    "run_root_span_id",
]
