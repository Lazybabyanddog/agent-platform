"""Agent 展示资料的内置头像；键为稳定标识，不包含资源地址。"""

AVATAR_KEYS = frozenset({
    "spark", "assistant", "guide", "compass", "insight", "support",
    "code", "tools", "data", "document", "translate", "idea",
})


def normalize_avatar_key(value: str | None) -> str | None:
    """null 清除头像；仅接受已上线的内置键，不推导图片或模块路径。"""
    if value is None:
        return None
    if not isinstance(value, str) or value not in AVATAR_KEYS:
        raise ValueError("头像须为内置图标键")
    return value
