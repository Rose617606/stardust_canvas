"""`canvas/asset_info.py` 的结构重写差分 golden 比对。

fixture（`tests/fixtures/asset_info_cases.json`）由一次性生成器产出
（`generated_with` / `source_mtime` / `source_sha256` 留痕）；本文件把同一批语料
逐条喂给当前实现，**0 mismatch 才绿**——不设白名单、不设 expected-divergence。

三组语料：

1. `to_asset_info_from_row`：既有测试 fixture 行＋边界行（缺键行／多键行／
   `None` 时间／epoch 数值／带时区 ISO／非法时间串／raw metadata 有与无），
   同时钉**出网键序**（`expected_keys`）与全等值；
2. `rows_ordered_by_path`：未排序／重复路径（稳定序）／空表／单行／缺 path／
   `None` path；
3. `_project_time`：全边界值直调（含正则形状的三个边角语义：尾随换行被 `$`
   放行、Unicode 十进制数字被 `\\d` 放行、形状合法但日历越界照收）。

mismatch 用列表收集后断言 `== []`：失败时一次打印全部偏离项，而不是只报第一条。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from canvas import asset_info

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_GOLDEN: dict[str, Any] = json.loads(
    (_FIXTURES / "asset_info_cases.json").read_text(encoding="utf-8")
)

_GROUP_SIZES = {
    "to_asset_info_from_row": 35,
    "rows_ordered_by_path": 6,
    "_project_time": 22,
}


def _projection_mismatches() -> list[str]:
    mismatches: list[str] = []
    for case in _GOLDEN["to_asset_info_from_row"]["cases"]:
        name = case["case"]
        if "raises" in case:
            try:
                asset_info.to_asset_info_from_row(case["row"])
            except ValueError as error:
                if str(error) != case["message"]:
                    mismatches.append(
                        f"{name}: message {str(error)!r} != {case['message']!r}"
                    )
            except Exception as error:  # noqa: BLE001 - 逐类报出偏离，不静默
                mismatches.append(
                    f"{name}: raised {type(error).__name__}, expected ValueError"
                )
            else:
                mismatches.append(f"{name}: returned normally, expected ValueError")
            continue
        info = asset_info.to_asset_info_from_row(case["row"])
        if list(info.keys()) != case["expected_keys"]:
            mismatches.append(
                f"{name}: keys {list(info.keys())!r} != {case['expected_keys']!r}"
            )
        if info != case["expected"]:
            mismatches.append(f"{name}: value {info!r} != {case['expected']!r}")
    return mismatches


def _order_mismatches() -> list[str]:
    mismatches: list[str] = []
    for case in _GOLDEN["rows_ordered_by_path"]["cases"]:
        name = case["case"]
        ordered = asset_info.rows_ordered_by_path(case["rows"])
        if ordered != case["expected"]:
            mismatches.append(f"{name}: {ordered!r} != {case['expected']!r}")
    return mismatches


def _time_mismatches() -> list[str]:
    mismatches: list[str] = []
    for case in _GOLDEN["_project_time"]["cases"]:
        name = case["case"]
        if "raises" in case:
            try:
                asset_info._project_time(case["input"])
            except ValueError as error:
                if str(error) != case["message"]:
                    mismatches.append(
                        f"{name}: message {str(error)!r} != {case['message']!r}"
                    )
            except Exception as error:  # noqa: BLE001 - 逐类报出偏离，不静默
                mismatches.append(
                    f"{name}: raised {type(error).__name__}, expected ValueError"
                )
            else:
                mismatches.append(f"{name}: returned normally, expected ValueError")
            continue
        projected = asset_info._project_time(case["input"])
        if projected != case["expected"]:
            mismatches.append(f"{name}: {projected!r} != {case['expected']!r}")
    return mismatches


def test_投影语料_0_mismatch() -> None:
    assert _projection_mismatches() == []


def test_排序语料_0_mismatch() -> None:
    assert _order_mismatches() == []


def test_时间边界_0_mismatch() -> None:
    assert _time_mismatches() == []


def test_语料规模与生成留痕齐全() -> None:
    """fixture 三组条数钉住（截断会当场红）＋ provenance 三件非空。"""
    for group, expected_size in _GROUP_SIZES.items():
        assert len(_GOLDEN[group]["cases"]) == expected_size, group
    assert _GOLDEN["generated_with"]
    assert _GOLDEN["source_mtime"]
    sha = _GOLDEN["source_sha256"]
    assert len(sha) == 64 and set(sha) <= set("0123456789abcdef")
