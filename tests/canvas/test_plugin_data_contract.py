"""`canvas/plugin_data.py` 的 golden 对照：`bucket_keys` / `storage_json_text` / `_storage_number_shape`。

fixture 由一次性生成器产出（覆盖 `bucket_keys` / `storage_json_text` /
`_storage_number_shape` 三函数，见 `tests/fixtures/plugin_data_cases.json`
的 `generated_with`）；本文件按 `func` 分派到现实现，逐条全等比对——
**行为零变化**由这一层钉住（含 `1e-07` 那条已知未对齐的文本形状，如实钉住）。

特殊值沿用 B2 的标记编码：非有限浮点是
`{"$float": "NaN" | "+Inf" | "-Inf"}`，键序有意义的对象是
`{"$dict_order": [[key, encoded_value], ...]}`——键序用显式有序对比较，
不受 `dict` 相等性忽略顺序的影响。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Callable

import pytest

from canvas.plugin_data import (
    _storage_number_shape,
    bucket_keys,
    storage_json_text,
)

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

_FLOAT_TOKENS = {
    "NaN": math.nan,
    "+Inf": math.inf,
    "-Inf": -math.inf,
}


def _load() -> dict[str, Any]:
    return json.loads(
        (_FIXTURES / "plugin_data_cases.json").read_text(encoding="utf-8")
    )


def _decode(value: Any) -> Any:
    if isinstance(value, dict):
        if set(value) == {"$float"}:
            return _FLOAT_TOKENS[value["$float"]]
        if set(value) == {"$dict_order"}:
            return {key: _decode(item) for key, item in value["$dict_order"]}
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
        return {"$dict_order": [[key, _encode(item)] for key, item in value.items()]}
    if isinstance(value, (list, tuple)):
        return [_encode(item) for item in value]
    return value


_GOLDEN = _load()
_CASES = _GOLDEN["cases"]

_FUNCS: dict[str, Callable[[Any], Any]] = {
    "bucket_keys": bucket_keys,
    "storage_json_text": storage_json_text,
    "_storage_number_shape": _storage_number_shape,
}


@pytest.mark.parametrize("case", _CASES, ids=[case["id"] for case in _CASES])
def test_plugin_data_contract_逐条相等(case: dict[str, Any]) -> None:
    """改名前后逐条全等：值与键序、以及文本形状都按 fixture 里钉住的输出。"""
    actual = _FUNCS[case["func"]](_decode(case["input"]))

    assert _encode(actual) == case["expected"]
