"""`canvas/number_parse.py` 的 golden 对照。

fixture（`tests/fixtures/number_parse_cases.json`）由一次性生成器产出
（覆盖五个数值语义函数）；本文件逐条按 `func` 分派到现语义函数，
输出与生成时全等。

fixture 里的特殊值用标记编码：非有限浮点是 `{"$float": "NaN" | "+Inf" | "-Inf"}`；
生成侧在某格抛异常时记 `{"$raise": "<异常类名>"}`（`10**400` 这类超范围整数）。
本文件用同一套编解码恢复后逐条比对；`expected_text` 另钉浮点的文本形状
（含 `-0.0` 的符号）。
"""

from __future__ import annotations

import builtins
import json
import math
from pathlib import Path
from typing import Any

import pytest

from canvas import number_parse

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

_FLOAT_TOKENS = {
    "NaN": math.nan,
    "+Inf": math.inf,
    "-Inf": -math.inf,
}

_FUNCS = {
    "parse_number": number_parse.parse_number,
    "trim_number_text": number_parse.trim_number_text,
    "number_from_int": number_parse.number_from_int,
    "number_from_string": number_parse.number_from_string,
    "non_decimal_literal_value": number_parse.non_decimal_literal_value,
}


def _load(name: str) -> dict[str, Any]:
    return json.loads((_FIXTURES / name).read_text(encoding="utf-8"))


def _decode(value: Any) -> Any:
    if isinstance(value, dict):
        if set(value) == {"$float"}:
            return _FLOAT_TOKENS[value["$float"]]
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
    if isinstance(value, dict):
        return {key: _encode(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_encode(item) for item in value]
    return value


def _text(value: Any) -> str:
    return json.dumps(
        _encode(value), ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )


_GOLDEN = _load("number_parse_cases.json")
_CASES = _GOLDEN["cases"]


@pytest.mark.parametrize("case", _CASES, ids=[case["id"] for case in _CASES])
def test_number_parse_与_cases_逐条相等(case: dict[str, Any]) -> None:
    """按 `func` 分派到改名后的函数；值与文本（含 `-0.0` 符号）都与生成时全等。"""
    func = _FUNCS[case["func"]]
    value = _decode(case["input"])
    expected = case["expected"]

    if isinstance(expected, dict) and set(expected) == {"$raise"}:
        exception_type = getattr(builtins, expected["$raise"])
        with pytest.raises(exception_type):
            func(value)
        return

    actual = func(value)

    assert _encode(actual) == expected
    assert _text(actual) == case["expected_text"]
