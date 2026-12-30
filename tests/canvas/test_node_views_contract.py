"""`canvas/node_views.py` 的结构重写差分 golden 比对。

fixture（`tests/fixtures/node_views_cases.json`）由一次性生成器产出
（`generated_with` / `source_mtime_iso` / `source_sha256` / `head_blob_sha256`
留痕；生成器已在交付前删除）。本文件把同一批语料逐条喂给当前实现，
**0 mismatch 才绿**——不设白名单、不设 expected-divergence。

三组语料全部只喂 `NodeDetailDeps` 注入面（资产表／子组索引／画布节点全桩；
注入面的真语义由 `test_node_detail.py` 等测试件覆盖）；文本文件用本用例的
临时目录，内容戳 case 只钉**判据形状**（空／missing／`mtime:size` 且 mtime 与
stat 对得上），不回放具体 mtime 数值：

- `compose_node_detail`：图片／文本／表格／视频／分组／缺资产／无 memo 等
  18 条，输出详情 dict 全键全值（`$pairs` 编码，**键序**也是判据）；
- `build_node_summary`：各类型节点 14 条，输出摘要全键全值；
- `resolve_content_stamp`：内容未变／已变／缺失／非文本类型 14 条，
  戳的判据形状全等。

期望编码：dict → `{"$pairs": [[k, v], ...]}`；tuple → `{"$tuple": [...]}`；
list／标量原样。mismatch 用列表收集后断言 `== []`。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from canvas.node_views import (
    NodeDetailDeps,
    NodeDetailMemo,
    build_node_summary,
    compose_node_detail,
    resolve_content_stamp,
)

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_GOLDEN: dict[str, Any] = json.loads(
    (_FIXTURES / "node_views_cases.json").read_text(encoding="utf-8")
)

_GROUP_SIZES = {
    "compose_node_detail": 18,
    "build_node_summary": 14,
    "resolve_content_stamp": 14,
}


def _encode(value: Any) -> Any:
    if isinstance(value, dict):
        return {"$pairs": [[_encode(key), _encode(item)] for key, item in value.items()]}
    if isinstance(value, tuple):
        return {"$tuple": [_encode(item) for item in value]}
    if isinstance(value, list):
        return [_encode(item) for item in value]
    return value


def _write_files(tmpdir: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        target = tmpdir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="")


def _build_deps(case: dict[str, Any], tmpdir: Path):
    memo_cfg = case.get("memo")
    memo = (
        NodeDetailMemo(
            generation=memo_cfg["generation"], max_entries=memo_cfg["max_entries"]
        )
        if memo_cfg
        else None
    )
    deps = NodeDetailDeps(
        base_dir=tmpdir if case.get("base_dir") else None,
        asset_by_id=case.get("assets") or {},
        group_child_ids_by_parent=case.get("children") or {},
        canvas_nodes=case.get("canvas_nodes") or (),
        memo=memo,
    )
    return deps, memo


def _run_compose(case: dict[str, Any], tmpdir: Path) -> Any:
    _write_files(tmpdir, case.get("files") or {})
    deps, memo = _build_deps(case, tmpdir)
    kwargs = dict(
        incoming=case.get("incoming") or [],
        outgoing=case.get("outgoing") or [],
        deps=deps,
    )
    if memo is None:
        return _encode(compose_node_detail(case["node"], **kwargs))
    first = compose_node_detail(case["node"], **kwargs)
    second = compose_node_detail(case["node"], **kwargs)
    first["__mutated__"] = True
    third = compose_node_detail(case["node"], **kwargs)
    return _encode(
        {
            "result": second,
            "second_is_distinct": second is not first,
            "cache_isolated": "__mutated__" not in third,
            "memo_keys": list(memo.memo),
        }
    )


def _run_summary(case: dict[str, Any]) -> Any:
    return _encode(build_node_summary(case["node"], case.get("assets") or {}))


def _stamp_rel_path(case: dict[str, Any]):
    node = case["node"]
    asset = case.get("asset")
    if node.get("type") == "text":
        if isinstance(asset, dict):
            value = asset.get("path")
            return value if isinstance(value, str) else None
        return None
    data = node.get("data")
    value = data.get("tablePath") if isinstance(data, dict) else None
    return value if isinstance(value, str) else None


def _observe_stamp(case: dict[str, Any], tmpdir: Path, stamp: str) -> dict[str, Any]:
    if stamp == "":
        return {"kind": "empty"}
    if stamp == "missing":
        return {"kind": "missing"}
    mtime_text, size_text = stamp.split(":")
    rel = _stamp_rel_path(case)
    target = (tmpdir / rel) if rel else None
    return {
        "kind": "stamp",
        "size": int(size_text),
        "mtime_digits": mtime_text.isdigit(),
        "mtime_matches_stat": bool(
            target is not None
            and target.exists()
            and mtime_text == str(target.stat().st_mtime_ns)
        ),
    }


def _run_stamp(case: dict[str, Any], tmpdir: Path) -> Any:
    _write_files(tmpdir, case.get("files") or {})
    node = case["node"]
    asset = case.get("asset")
    base_dir = tmpdir if case.get("base_dir") else None
    stamp = resolve_content_stamp(node, asset, base_dir)
    observation = _observe_stamp(case, tmpdir, stamp)
    change = case.get("change_content")
    if change is not None:
        _write_files(tmpdir, change)
        changed_stamp = resolve_content_stamp(node, asset, base_dir)
        observation["second"] = _observe_stamp(case, tmpdir, changed_stamp)
        observation["changed"] = stamp != changed_stamp
    if case.get("repeat"):
        repeated = resolve_content_stamp(node, asset, base_dir)
        observation["stable"] = stamp == repeated
    return _encode(observation)


def test_fixture留痕字段与语料条数(golden: dict[str, Any]) -> None:
    assert golden["generated_with"]
    assert golden["source_file"] == "src/canvas/node_views.py"
    assert golden["source_mtime_iso"]
    assert len(golden["source_sha256"]) == 64
    assert len(golden["head_blob_sha256"]) == 64
    for group, size in _GROUP_SIZES.items():
        assert len(golden[group]["cases"]) == size, group


@pytest.fixture(scope="module")
def golden() -> dict[str, Any]:
    return _GOLDEN


def test_compose_node_detail_contract(
    golden: dict[str, Any], tmp_path: Path
) -> None:
    mismatches: list[str] = []
    for entry in golden["compose_node_detail"]["cases"]:
        case_dir = tmp_path / entry["case"]
        case_dir.mkdir(parents=True, exist_ok=True)
        observed = _run_compose(entry["input"], case_dir)
        if observed != entry["expected"]:
            mismatches.append(f"{entry['case']}: {observed!r}")
    assert mismatches == []


def test_build_node_summary_contract(
    golden: dict[str, Any], tmp_path: Path
) -> None:
    mismatches: list[str] = []
    for entry in golden["build_node_summary"]["cases"]:
        observed = _run_summary(entry["input"])
        if observed != entry["expected"]:
            mismatches.append(f"{entry['case']}: {observed!r}")
    assert mismatches == []


def test_resolve_content_stamp_contract(
    golden: dict[str, Any], tmp_path: Path
) -> None:
    mismatches: list[str] = []
    for entry in golden["resolve_content_stamp"]["cases"]:
        case_dir = tmp_path / entry["case"]
        case_dir.mkdir(parents=True, exist_ok=True)
        observed = _run_stamp(entry["input"], case_dir)
        if observed != entry["expected"]:
            mismatches.append(f"{entry['case']}: {observed!r}")
    assert mismatches == []
