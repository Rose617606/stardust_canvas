"""MCP 工具入参的共用清洗。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def required_text(arguments: Mapping[str, Any], key: str) -> str | None:
    """空串与全空白都算没给；保留原值，由各业务路由执行自己的清洗规则。"""
    value = arguments.get(key)
    if not isinstance(value, str) or not value.strip():
        return None
    return value


__all__ = ["required_text"]
