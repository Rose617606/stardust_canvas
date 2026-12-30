"""`canvas/value_semantics.py` 的差分语料逐条比对。

fixture `tests/fixtures/value_semantics_cases.json` 由一次性生成器一次生成
（生成器已在交付前删除；`generated_with` / `source_mtime_iso` / `source_sha256`
记在 fixture 里留痕）。本文件逐条比对现实现，**必须 0 mismatch**：

- `trim`：25 个可去码位 × 五个位置＋Python 独有 5 码位的反例＋混合样本，
  外加全 BMP 扫描（归全集与 `str.strip()` 的双向差集）；
- `truthy`：14 个值（`None` / 布尔 / 数字 / 空容器 / 元组 / 字符串 / 非有限浮点）；
- `integer`：14 个值（浮点、布尔、大整数、字符串、`None`、非有限浮点）。

特殊值编码与 `json_finite_cases` 同一套：非有限浮点是
`{"$float": "NaN" | "+Inf" | "-Inf"}`，元组是 `{"$tuple": [...]}`。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from canvas.value_semantics import is_integer, is_truthy, trim_text

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_GOLDEN = _FIXTURES / "value_semantics_cases.json"

_FLOAT_TOKENS = {
    "NaN": math.nan,
    "+Inf": math.inf,
    "-Inf": -math.inf,
}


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


@pytest.fixture(scope="module")
def golden() -> dict[str, Any]:
    return json.loads(_GOLDEN.read_text(encoding="utf-8"))


def test_fixture留痕字段齐全(golden: dict[str, Any]) -> None:
    assert golden["generated_with"]
    assert golden["source_mtime_iso"]
    assert golden["source_sha256"]
    assert len(golden["source_sha256"]) == 64


def test_trim逐条比对(golden: dict[str, Any]) -> None:
    mismatches = [
        case
        for case in golden["trim"]["cases"]
        if trim_text(case["input"]) != case["expected"]
    ]
    assert mismatches == [], f"{len(mismatches)} mismatch"
    assert len(golden["trim"]["cases"]) == 163


def test_trim全BMP扫描比对(golden: dict[str, Any]) -> None:
    trimmed = {cp for cp in range(0x10000) if trim_text(chr(cp)) == ""}
    stripped = {cp for cp in range(0x10000) if chr(cp).strip() == ""}
    scan = golden["trim"]["bmp_scan"]
    assert sorted(trimmed) == scan["trimmed_all"]
    assert sorted(trimmed - stripped) == scan["trim_only_vs_str_strip"]
    assert sorted(stripped - trimmed) == scan["strip_only_vs_trim"]

    # 双向差集的具体读数：本实现多去 BOM；`str.strip()` 多去 5 个分隔符/NEL。
    assert scan["trim_only_vs_str_strip"] == [0xFEFF]
    assert scan["strip_only_vs_trim"] == [0x1C, 0x1D, 0x1E, 0x1F, 0x85]


def test_truthy逐条比对(golden: dict[str, Any]) -> None:
    mismatches = [
        case
        for case in golden["truthy"]
        if is_truthy(_decode(case["value"])) != case["expected"]
    ]
    assert mismatches == [], f"{len(mismatches)} mismatch"
    assert len(golden["truthy"]) == 14


def test_integer逐条比对(golden: dict[str, Any]) -> None:
    mismatches = [
        case
        for case in golden["integer"]
        if is_integer(_decode(case["value"])) != case["expected"]
    ]
    assert mismatches == [], f"{len(mismatches)} mismatch"
    assert len(golden["integer"]) == 14
