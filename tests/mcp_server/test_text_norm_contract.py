"""`mcp_server/text_norm.py` 的差分语料逐条比对。

fixture `tests/fixtures/text_norm_cases.json` 由一次性生成器一次生成
（生成器在交付前删除；`generated_with` / `source_file` / `source_mtime_iso`
/ `source_sha256` 记在 fixture 里留痕）。本文件逐条比对现实现，**必须 0 mismatch**：

- `trim_start`：25 个可去码位 × 五个位置＋Python 独有 5 码位的反例＋补充样本；
- `ascii_trim`：ASCII 空白六件 × 五个位置＋非 ASCII 空白反例＋补充样本；
- `utf16_length`：BMP / astral / 混合样本的码元数。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import pytest

from mcp_server.text_norm import ascii_trim, trim_start_text, utf16_length

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_GOLDEN = _FIXTURES / "text_norm_cases.json"


@pytest.fixture(scope="module")
def golden() -> dict[str, Any]:
    return json.loads(_GOLDEN.read_text(encoding="utf-8"))


def test_fixture留痕字段齐全(golden: dict[str, Any]) -> None:
    assert golden["generated_with"]
    assert golden["source_file"] == "src/mcp_server/text_norm.py"
    assert golden["source_mtime_iso"]
    assert len(golden["source_sha256"]) == 64


def _assert_group(
    cases: list[dict[str, Any]], fn: Callable[[str], Any]
) -> None:
    mismatches = [case for case in cases if fn(case["input"]) != case["expected"]]
    assert mismatches == [], f"{len(mismatches)} mismatch"


def test_trim_start逐条比对(golden: dict[str, Any]) -> None:
    cases = golden["trim_start"]["cases"]
    _assert_group(cases, trim_start_text)
    assert len(cases) == 158


def test_ascii_trim逐条比对(golden: dict[str, Any]) -> None:
    cases = golden["ascii_trim"]["cases"]
    _assert_group(cases, ascii_trim)
    assert len(cases) == 93


def test_utf16_length逐条比对(golden: dict[str, Any]) -> None:
    cases = golden["utf16_length"]["cases"]
    _assert_group(cases, utf16_length)
    assert len(cases) == 20
