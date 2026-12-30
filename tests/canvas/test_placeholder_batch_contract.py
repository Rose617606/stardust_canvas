"""`canvas/placeholder_batch.py` 的结构重写差分 golden 比对。

fixture（`tests/fixtures/placeholder_batch_cases.json`）由一次性生成器产出
（`generated_with` / `source_mtime_iso` / `source_sha256` 留痕；生成器已在
交付前删除）。本文件把同一批语料逐条喂给当前实现，**0 mismatch 才绿**——
不设白名单、不设 expected-divergence。

三组语料，全部跨模块协作者以桩替换（`placeholder_node_size` /
`normalize_source_node_ids` / `add_derivation_edges` /
`resolve_derived_or_free_position` / `resolve_asset_id_from_node` /
`parse_aspect_ratio` / `js_round`），注入回调（`asset_dimensions` /
`new_placeholder_id` / `now`）全部以假回调替换。golden 钉的是**本模块自己的
控制流与产物形状**（键序、缺省语义、调用参数与次序、早退与异常）；被桩函数的
真实语义由各自的测试件覆盖。

- `create_placeholder`：单源／多源／缺源／重复 id／坏 nodes 表／缺 mode／
  既有边表／假值源 id——输出节点结构与异常型别/文案逐字；
- `build_placeholders_for_batch`：null 与缺键的区分、来源不存在、空来源 id、
  资产宽高回退（含 `.5` 取整）、空 cells、坏 nodes 表——输出 dict 全等；
- `resolve_placeholder_aspect_ratio`：请求比例命中／无效回退／无源／源不在
  画布／无 assetId／宽高各边界（0／负／None／空串／字符串比较）——返回值全等。

期望编码：dict → `{"$pairs": [[k, v], ...]}`（**键序**也是判据）；tuple →
`{"$tuple": [...]}`；list／标量原样。mismatch 用列表收集后断言 `== []`。
"""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

import pytest

import canvas.placeholder_batch as placeholder_batch

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_GOLDEN: dict[str, Any] = json.loads(
    (_FIXTURES / "placeholder_batch_cases.json").read_text(encoding="utf-8")
)

_CALL_KEYS = (
    "placeholder_node_size",
    "normalize_source_node_ids",
    "add_derivation_edges",
    "resolve_derived_or_free_position",
    "resolve_asset_id_from_node",
    "parse_aspect_ratio",
    "js_round",
    "asset_dimensions",
    "new_placeholder_id",
    "now",
)

_GROUP_SIZES = {
    "create_placeholder": 9,
    "build_placeholders_for_batch": 8,
    "resolve_placeholder_aspect_ratio": 15,
}


def _encode(value: Any) -> Any:
    if isinstance(value, dict):
        return {"$pairs": [[_encode(key), _encode(item)] for key, item in value.items()]}
    if isinstance(value, tuple):
        return {"$tuple": [_encode(item) for item in value]}
    if isinstance(value, list):
        return [_encode(item) for item in value]
    return value


def _decode(value: Any) -> Any:
    if isinstance(value, dict):
        if set(value) == {"$tuple"}:
            return tuple(_decode(item) for item in value["$tuple"])
        return {key: _decode(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_decode(item) for item in value]
    return value


class _Stubs:
    """跨模块协作者全桩：记录调用参数/次序，回确定值。"""

    def __init__(self, dims: dict[str, list[Any]]) -> None:
        self.dims = dims
        self.calls: dict[str, list[Any]] = {key: [] for key in _CALL_KEYS}

    def placeholder_node_size(
        self, status: Any, aspect_ratio: Any, media_type: Any
    ) -> dict[str, Any]:
        self.calls["placeholder_node_size"].append([status, aspect_ratio, media_type])
        return {"mock": [status, aspect_ratio, media_type]}

    def normalize_source_node_ids(self, source_node_ids: Any) -> list[Any]:
        recorded = (
            list(source_node_ids)
            if isinstance(source_node_ids, list)
            else source_node_ids
        )
        self.calls["normalize_source_node_ids"].append(recorded)
        return list(source_node_ids) if isinstance(source_node_ids, list) else []

    def add_derivation_edges(
        self, canvas: Any, target_id: Any, source_ids: Any, time: Any = None
    ) -> dict[str, Any]:
        self.calls["add_derivation_edges"].append(
            [target_id, list(source_ids) if source_ids else source_ids, time]
        )
        return {
            "canvas": canvas,
            "addedEdges": [
                {
                    "id": f"edge:{target_id}:{index}",
                    "source": source,
                    "target": target_id,
                    "data": {"time": time},
                }
                for index, source in enumerate(source_ids or [])
            ],
        }

    def resolve_derived_or_free_position(
        self,
        canvas: Any,
        source_node_id: Any,
        mode: Any,
        size: Any,
        options: Any = None,
    ) -> dict[str, float]:
        self.calls["resolve_derived_or_free_position"].append(
            [len(canvas["nodes"]), source_node_id, mode, size, options]
        )
        return {
            "x": float(len(canvas["nodes"]) * 10),
            "y": float(len(canvas.get("edges", [])) * 5),
        }

    def resolve_asset_id_from_node(self, node: Any) -> Any:
        self.calls["resolve_asset_id_from_node"].append(node.get("id"))
        return node.get("assetId")

    def parse_aspect_ratio(self, ratio: Any) -> dict[str, float] | None:
        self.calls["parse_aspect_ratio"].append(ratio)
        if not isinstance(ratio, str):
            return None
        parts = ratio.split(":")
        if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
            return None
        width, height = int(parts[0]), int(parts[1])
        if width == 0 or height == 0:
            return None
        return {"w": float(width), "h": float(height)}

    def js_round(self, value: float) -> int:
        self.calls["js_round"].append(value)
        return math.floor(value + 0.5)

    def asset_dimensions(self, asset_id: str) -> tuple[Any, Any]:
        self.calls["asset_dimensions"].append(asset_id)
        return tuple(self.dims.get(asset_id, (None, None)))

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            placeholder_batch, "placeholder_node_size", self.placeholder_node_size
        )
        monkeypatch.setattr(
            placeholder_batch,
            "normalize_source_node_ids",
            self.normalize_source_node_ids,
        )
        monkeypatch.setattr(
            placeholder_batch, "add_derivation_edges", self.add_derivation_edges
        )
        monkeypatch.setattr(
            placeholder_batch,
            "resolve_derived_or_free_position",
            self.resolve_derived_or_free_position,
        )
        monkeypatch.setattr(
            placeholder_batch,
            "resolve_asset_id_from_node",
            self.resolve_asset_id_from_node,
        )
        monkeypatch.setattr(
            placeholder_batch, "parse_aspect_ratio", self.parse_aspect_ratio
        )
        monkeypatch.setattr(placeholder_batch, "js_round", self.js_round)


def _run_create(case: dict[str, Any], stubs: _Stubs) -> dict[str, Any]:
    canvas = _decode(case["canvas"])
    before = copy.deepcopy(canvas)
    kwargs = _decode(case["kwargs"])
    try:
        result = placeholder_batch.create_placeholder(canvas, **kwargs)
    except Exception as error:  # noqa: BLE001 - 异常型别/文案是 golden 判据
        return {
            "raises": type(error).__name__,
            "message": str(error),
            "calls": stubs.calls,
        }
    entry: dict[str, Any] = {
        "result": result,
        "calls": stubs.calls,
        "input_unchanged": canvas == before,
    }
    if case.get("same_object"):
        entry["same_object"] = result["canvas"] is canvas
    return entry


async def _run_batch(case: dict[str, Any], stubs: _Stubs) -> dict[str, Any]:
    canvas = _decode(case["canvas"])
    before = copy.deepcopy(canvas)
    cells = _decode(case["cells"])
    ids = iter(case.get("ids", []))
    nows = iter(case.get("nows", []))

    def new_placeholder_id() -> str:
        stubs.calls["new_placeholder_id"].append(True)
        return next(ids)

    def now() -> str:
        stubs.calls["now"].append(True)
        return next(nows)

    try:
        result = await placeholder_batch.build_placeholders_for_batch(
            canvas,
            source_node_id=_decode(case["source_node_id"]),
            cells=cells,
            asset_dimensions=stubs.asset_dimensions,
            new_placeholder_id=new_placeholder_id,
            now=now,
        )
    except placeholder_batch.PlaceholderSourceNotFoundError as error:
        return {
            "raises": "PlaceholderSourceNotFoundError",
            "code": error.code,
            "message": error.message,
            "source_node_id": _decode(case["source_node_id"]),
            "str": str(error),
            "body": error.body(),
            "calls": stubs.calls,
            "input_unchanged": canvas == before,
        }
    except Exception as error:  # noqa: BLE001 - 异常型别/文案是 golden 判据
        return {
            "raises": type(error).__name__,
            "message": str(error),
            "calls": stubs.calls,
            "input_unchanged": canvas == before,
        }
    entry: dict[str, Any] = {
        "result": result,
        "calls": stubs.calls,
        "input_unchanged": canvas == before,
    }
    if case.get("same_object"):
        entry["same_object"] = result["canvas"] is canvas
    return entry


async def _run_ratio(case: dict[str, Any], stubs: _Stubs) -> dict[str, Any]:
    canvas = _decode(case["canvas"])
    try:
        result = await placeholder_batch.resolve_placeholder_aspect_ratio(
            _decode(case["requested_ratio"]),
            _decode(case["source_node_id"]),
            canvas,
            asset_dimensions=stubs.asset_dimensions,
        )
    except Exception as error:  # noqa: BLE001 - 异常型别/文案是 golden 判据
        return {
            "raises": type(error).__name__,
            "message": str(error),
            "calls": stubs.calls,
        }
    return {"result": result, "calls": stubs.calls}


def test_fixture留痕字段与语料条数(golden: dict[str, Any]) -> None:
    assert golden["generated_with"]
    assert golden["source_file"] == "src/canvas/placeholder_batch.py"
    assert golden["source_mtime_iso"]
    assert len(golden["source_sha256"]) == 64
    for group, size in _GROUP_SIZES.items():
        assert len(golden[group]["cases"]) == size, group


@pytest.fixture(scope="module")
def golden() -> dict[str, Any]:
    return _GOLDEN


@pytest.mark.asyncio
async def test_create_placeholder_contract(
    golden: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    mismatches: list[str] = []
    for case in golden["create_placeholder"]["cases"]:
        stubs = _Stubs({})
        stubs.install(monkeypatch)
        observed = _encode(_run_create(case, stubs))
        if observed != case["expected"]:
            mismatches.append(f"{case['case']}: {observed!r}")
    assert mismatches == []


@pytest.mark.asyncio
async def test_build_placeholders_for_batch_contract(
    golden: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    mismatches: list[str] = []
    for case in golden["build_placeholders_for_batch"]["cases"]:
        stubs = _Stubs(case["dims"])
        stubs.install(monkeypatch)
        observed = _encode(await _run_batch(case, stubs))
        if observed != case["expected"]:
            mismatches.append(f"{case['case']}: {observed!r}")
    assert mismatches == []


@pytest.mark.asyncio
async def test_resolve_placeholder_aspect_ratio_contract(
    golden: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    mismatches: list[str] = []
    for case in golden["resolve_placeholder_aspect_ratio"]["cases"]:
        stubs = _Stubs(case["dims"])
        stubs.install(monkeypatch)
        observed = _encode(await _run_ratio(case, stubs))
        if observed != case["expected"]:
            mismatches.append(f"{case['case']}: {observed!r}")
    assert mismatches == []
