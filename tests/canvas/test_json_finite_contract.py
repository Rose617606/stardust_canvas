"""`canvas/json_finite.py` 与 strict 首字节判据的 golden 对照。

两份 fixture 由一次性生成器产出（覆盖 `finite_json_value` / `finite_json_number`
与 strict 首字节判据），本文件逐条比对现实现：

- `tests/fixtures/json_finite_cases.json`：`finite_json_value` /
  `finite_json_number` 对每条语料的值与键序；
- `tests/fixtures/json_first_char_cases.json`：strict 首字节判据
  （`raw.lstrip(b" \t\n\r")[:1]`）与资产中心 strict 违规文案算法
  （`_strict_violation_message`）逐条等价。

fixture 里的特殊值用标记编码：非有限浮点是 `{"$float": "NaN" | "+Inf" | "-Inf"}`，
tuple 是 `{"$tuple": [...]}`；本文件用同一套编解码恢复后逐条比对。
"""

from __future__ import annotations

import base64
import json
import math
from pathlib import Path
from typing import Any

import pytest

from canvas.json_finite import finite_json_number, finite_json_value
from server.routers.asset_center import _strict_violation_message

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

_FLOAT_TOKENS = {
    "NaN": math.nan,
    "+Inf": math.inf,
    "-Inf": -math.inf,
}


def _load(name: str) -> dict[str, Any]:
    return json.loads((_FIXTURES / name).read_text(encoding="utf-8"))


def _decode(value: Any) -> Any:
    if isinstance(value, dict):
        if set(value) == {"$float"}:
            return _FLOAT_TOKENS[value["$float"]]
        if set(value) == {"$tuple"}:
            return tuple(_decode(item) for item in value["$tuple"])
        return {key: _decode(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_decode(item) for item in value]
    return value


def _encode(value: Any) -> Any:
    if isinstance(value, float):
        if math.isnan(value):
            return {"$float": "NaN"}
        if value == math.inf:
            return {"$float": "+Inf"}
        if value == -math.inf:
            return {"$float": "-Inf"}
        return value
    if isinstance(value, tuple):
        return {"$tuple": [_encode(item) for item in value]}
    if isinstance(value, dict):
        return {key: _encode(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_encode(item) for item in value]
    return value


def _text(value: Any) -> str:
    return json.dumps(
        _encode(value), ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


_GOLDEN_A = _load("json_finite_cases.json")
_GOLDEN_B = _load("json_first_char_cases.json")

_A_CASES = _GOLDEN_A["cases"]
_B_CASES = _GOLDEN_B["cases"]
_B_STRICT_CASES = [case for case in _B_CASES if case["old_strict_reject"]]


@pytest.mark.parametrize("case", _A_CASES, ids=[case["id"] for case in _A_CASES])
def test_finite_json_value_与_cases_逐条相等(case: dict[str, Any]) -> None:
    """值与键序都要对上：文本比对带键序，`value_keys` 再单列顶层键序。"""
    value = _decode(case["input"])
    actual = finite_json_value(value)

    assert _encode(actual) == case["expected_value"]
    assert _text(actual) == case["expected_value_text"]
    if case["value_keys"] is not None:
        assert list(actual) == case["value_keys"]


@pytest.mark.parametrize("case", _A_CASES, ids=[case["id"] for case in _A_CASES])
def test_finite_json_number_与_cases_逐条相等(case: dict[str, Any]) -> None:
    """规则本体只改写非有限浮点；容器走这里时原样返回（编码后逐条比）。"""
    value = _decode(case["input"])
    actual = finite_json_number(value)

    assert _encode(actual) == case["expected_number"]
    assert _text(actual) == case["expected_number_text"]


@pytest.mark.parametrize("case", _B_CASES, ids=[case["id"] for case in _B_CASES])
def test_strict_首字节判据与_cases_逐格相等(case: dict[str, Any]) -> None:
    """三处消费点共用的判据：`raw.lstrip(b" \\t\\n\\r")[:1]`（取不到为 `None`）。

    同一判据还决定 strict 是否违规：首字节不是 `{` / `[`（含取不到）即违规。
    """
    raw = base64.b64decode(case["raw_b64"])
    first = raw.lstrip(b" \t\n\r")[:1] or None
    actual_b64 = None if first is None else base64.b64encode(first).decode("ascii")

    assert actual_b64 == case["first_b64"]
    assert (first not in (b"{", b"[")) == case["old_strict_reject"]


@pytest.mark.parametrize(
    "case", _B_STRICT_CASES, ids=[case["id"] for case in _B_STRICT_CASES]
)
def test_strict_违规文案与_cases_逐字节相等(case: dict[str, Any]) -> None:
    """资产中心的 strict 违规文案：当前算法与 golden 里存的生成时输出逐字节同。"""
    raw = base64.b64decode(case["raw_b64"])

    assert _strict_violation_message(raw) == case["old_strict_message"]


def test_strict_违规文案_前导空白加多字节首字节() -> None:
    """前导空白 + 多字节首字节：首字节单字节解码后正文里定位不到 ⇒ partial 为空串。

    这一格是 golden 语料外的补钉：按"字节位差"取 index 会把它算成 column N+1，
    与生成时的输出不同；这里把等价判据钉死（列号按字符索引算，与生成时一致）。
    """
    assert (
        _strict_violation_message("  中{}".encode("utf-8"))
        == "Expecting value: line 1 column 1 (char 0)"
    )
    assert (
        _strict_violation_message(" ﻿{}".encode("utf-8"))
        == "Expecting value: line 1 column 1 (char 0)"
    )
