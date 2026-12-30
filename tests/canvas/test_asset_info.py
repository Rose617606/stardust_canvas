"""`asset_info` 模块：一行资产 → 网关 `AssetInfo` 30 键投影。

本文件钉**手写的结构与边界**（出网形状的端到端专件另有覆盖）：

| 钉什么 | 行为 |
|---|---|
| 键序 | 出网对象的键顺序（出网字节的契约） |
| `prompt`/`model`/`description` | `?? ""` 语义：缺键与 `None` 都出 `""`；**不是** `or`，`0` 照收 |
| `width`/`height` 等 17 键 | **在才写**：键缺席才缺席；显式 `null` 照出 `null` |
| `tagIds` | 只收**数组**（过滤非字符串项）；不是数组 → **整键缺席**（与 `metadata_tag_ids` 的 `[]` 不同） |
| `status` | 读**行上的列**：`missing` 照出、其余 `active`；列由 `run_reconcile` 维护 |
| `candidate` | 行上 `candidate_asset_id`／`candidate_path` **都真值**才出 `{asset_id, path}`（排在 `status` 后）；否则整键缺席（2026-10-01 小修批接上，此前恒缺席） |
| `time` | 直取存储值（定宽 UTC ISO 串）；`None` → epoch；非规范值 → 抛，路由层收成 500 |
| `type` | 优先取存储值（enroll 时按同一函数算过）；缺失 → 从 path 重算（按扩展名判型） |
| `without_raw_metadata` | 只摘 `metadata` 一个键、**不动原对象** |
| 列表序 | `ORDER BY path`（SQLite BINARY 字节序 == Python str 序，UTF-8 保序） |
"""

from typing import Any

import pytest

from canvas.asset_info import (
    rows_ordered_by_path,
    to_asset_info_from_row,
    without_raw_metadata,
)


def _row(**overrides: Any) -> dict[str, Any]:
    """一行资产行（`src/canvas/vault.py` 行形状的 8 键超集）。"""
    row: dict[str, Any] = {
        "id": "a1",
        "path": "notes/hello.md",
        "type": "text",
        "name": "hello.md",
        "time": "2026-09-21T07:12:34.567Z",
        "fileSize": 12,
        "metadata": {},
    }
    row.update(overrides)
    return row


# ── 30 键结构与键序 ──────────────────────────────────────────────


def test_最小行_键集与键序逐字对齐() -> None:
    """最小行 → 11 个键，顺序 = 出网对象的键顺序（"在才写"那一族与 candidate 全缺）。

    改坏会怎么红：① 少一个无条件键（如 `status`）→ 键数断言红；② 键序写错
    （如 `time` 排到 `fileSize` 前）→ 与期望键列表逐位不等红。
    """
    info = to_asset_info_from_row(_row())

    expected_keys = [
        "id", "path", "type", "name", "prompt", "model", "description", "time",
        "fileSize", "metadata", "status",
    ]
    assert list(info.keys()) == expected_keys
    assert info["prompt"] == ""
    assert info["model"] == ""
    assert info["description"] == ""
    assert info["status"] == "active"
    assert info["metadata"] == {}
    # 两格都是条件键：没有可投影的值 → 整键缺席（不是显式空值）。
    assert "tagIds" not in info
    assert "candidate" not in info


def test_status_照行上的列走_missing行出missing() -> None:
    """★ P3（B13）：`status` 读**行上的列**，不再硬写。

    行上的状态列严格等于 `missing` 就出 `missing`，其余一律 `active`（含列缺席、
    `None`、坏形状）。这张投影的调用方（`src/server/routers/assets.py` 的
    `get_all_assets`、`src/canvas/asset_surface.py` 的 `list_assets_by_folder`）都不传
    覆盖值，所以行为只由列决定。

    改坏会怎么红：把状态判据改回硬写（恒 `active`）⇒ 第一条断言红；把判据写成
    `is_truthy(row.get("status"))` 之类（任何非空串都出 `missing`）⇒ 第二条（`active`
    行）红。
    """
    assert to_asset_info_from_row(_row(status="missing"))["status"] == "missing"
    assert to_asset_info_from_row(_row(status="active"))["status"] == "active"
    # 列缺席（旧行/手造行）与坏形状都落 `active`——严格等判据只认 `"missing"`。
    assert to_asset_info_from_row(_row())["status"] == "active"
    assert to_asset_info_from_row(_row(status=None))["status"] == "active"
    assert to_asset_info_from_row(_row(status="weird"))["status"] == "active"


def test_候选指针_两列都真值才出_且排在_status_后() -> None:
    """★ 2026-10-01 小修批：行上两列都真值 ⇒ 出 `{asset_id, path}`，位置在 `status` 之后。

    两键都出时键序是 `asset_id` 在前、`path` 在后；任一列不为真值 ⇒ 整键缺席。
    """
    info = to_asset_info_from_row(
        _row(candidate_asset_id="cand-1", candidate_path="miss/new.png")
    )
    assert list(info.keys())[-2:] == ["status", "candidate"]
    assert info["candidate"] == {"asset_id": "cand-1", "path": "miss/new.png"}


@pytest.mark.parametrize(
    "overrides",
    [
        {"candidate_asset_id": "cand-1"},  # 只有 id
        {"candidate_path": "miss/new.png"},  # 只有 path
        {"candidate_asset_id": "", "candidate_path": "miss/new.png"},  # 空串是假值
        {"candidate_asset_id": None, "candidate_path": None},
    ],
)
def test_候选指针_差一半就整键缺席(overrides: dict[str, Any]) -> None:
    """**两列都真值**才建对象；任一为假 ⇒ 整键不出现。"""
    assert "candidate" not in to_asset_info_from_row(_row(**overrides))


def test_全量元数据_十六个在才写的键全部出网() -> None:
    metadata = {
        "prompt": "一只猫",
        "model": "h3",
        "description": "desc",
        "width": 1920,
        "height": 1080,
        "aspect_ratio": "16:9",
        "voice_id": "v1",
        "lyrics": "la la",
        "composition_plan": ["shot1"],
        "params": {"steps": 30},
        "backend": "ref2va",
        "model_id": "m-9",
        "source_tool": "canvas",
        "cloud_trace_id": "trace-1",
        "cloud_task_id": "task-1",
        "gateway_task_id": "gt-1",
        "provider_task_id": "pt-1",
        "duration": 12.5,
        "reference_images": ["r1"],
        "subtitle_path": "subs/hello.srt",
        "tagIds": ["t1", 7, "t2", None, "t3"],
    }
    info = to_asset_info_from_row(_row(metadata=metadata))

    assert info["width"] == 1920
    assert info["height"] == 1080
    assert info["aspect_ratio"] == "16:9"
    assert info["voice_id"] == "v1"
    assert info["lyrics"] == "la la"
    assert info["composition_plan"] == ["shot1"]
    assert info["params"] == {"steps": 30}
    assert info["backend"] == "ref2va"
    assert info["model_id"] == "m-9"
    assert info["source_tool"] == "canvas"
    assert info["cloud_trace_id"] == "trace-1"
    assert info["cloud_task_id"] == "task-1"
    assert info["gateway_task_id"] == "gt-1"
    assert info["provider_task_id"] == "pt-1"
    assert info["duration"] == 12.5
    assert info["reference_images"] == ["r1"]
    assert info["subtitle_path"] == "subs/hello.srt"
    # 只收数组里的字符串项（非字符串项过滤掉）。
    assert info["tagIds"] == ["t1", "t2", "t3"]
    assert info["metadata"] == metadata


def test_元数据显式_null_照出_null_键缺席才缺席() -> None:
    """键缺席与显式 `null` 不是一回事：缺席不出键，显式 `null` 照出 `null`。

    改坏会怎么红：把 `"width": None` 写成"键缺席"，本用例的 `"width" in info` 断言红。
    """
    info = to_asset_info_from_row(_row(metadata={"width": None, "duration": None}))

    assert "width" in info
    assert info["width"] is None
    assert "duration" in info
    assert info["duration"] is None
    assert "height" not in info  # 缺席的键不出网


def test_tagIds_不是数组就整键缺席() -> None:
    """只有数组才算——字符串 / 数字 / 对象都不算。

    改坏会怎么红：若实现借用了 `metadata_tag_ids`（非数组回 `[]`），
    本用例的 `"tagIds" not in info` 会红——这正是两处语义的分界（`[]` vs 缺席）。
    """
    for bad in ("t1", 7, {"t1": True}, None, True):
        info = to_asset_info_from_row(_row(metadata={"tagIds": bad}))
        assert "tagIds" not in info


def test_tagIds_空数组照出空数组() -> None:
    info = to_asset_info_from_row(_row(metadata={"tagIds": []}))
    assert info["tagIds"] == []


def test_prompt_零值不塌成空串() -> None:
    """`?? ""` 语义只挡空值（缺键 / `None`）——`0` 是值，照出。

    改坏会怎么红：写成 `metadata.get("prompt") or ""` 会把 `0` 塌成 `""`，断言红。
    """
    info = to_asset_info_from_row(_row(metadata={"prompt": 0, "model": 0, "description": 0}))
    assert info["prompt"] == 0
    assert info["model"] == 0
    assert info["description"] == 0


def test_duration_零值照出() -> None:
    info = to_asset_info_from_row(_row(metadata={"duration": 0}))
    assert info["duration"] == 0


def test_元数据缺失或读不成对象_按空对象() -> None:
    """元数据读不成对象 → `{}`（坏串 / 数组 / 标量同一格）。

    改坏会怎么红：读不成对象时若抛错（而不是回落 `{}`），本用例直接红。
    """
    for metadata in (None, "not json", 12, ["x"]):
        info = to_asset_info_from_row(_row(metadata=metadata))
        assert info["metadata"] == {}
        assert info["prompt"] == ""


def test_元数据是对象原样并入() -> None:
    info = to_asset_info_from_row(_row(metadata={"custom": "keep"}))
    assert info["metadata"] == {"custom": "keep"}


# ── time 的投影（规范 ISO 串直取；`None` → epoch；其余抛）──


def test_time_规范形状直取() -> None:
    info = to_asset_info_from_row(_row(time="2026-09-21T07:12:34.567Z"))
    assert info["time"] == "2026-09-21T07:12:34.567Z"


def test_time_缺席按_JS_new_Date_null_出_epoch() -> None:
    """`None` → epoch（1970）；"坏形状"是另一格（抛错），两者必须分开。

    改坏会怎么红：把 None 与"坏形状"混成同一格（都抛），本用例红——两格必须分开。
    """
    info = to_asset_info_from_row(_row(time=None))
    assert info["time"] == "1970-01-01T00:00:00.000Z"


@pytest.mark.parametrize(
    "bad_time",
    ["", "garbage", "2026-09-21", "2026-09-21T07:12:34Z", 1726900000000, True],
)
def test_time_非规范值_抛ValueError_收成500(bad_time: Any) -> None:
    """非规范值 → 抛 `ValueError`；路由层收成 500。

    改坏会怎么红：直取而不校验，坏值会以 200 出网（不该出现的形状），本用例红。
    """
    with pytest.raises(ValueError):
        to_asset_info_from_row(_row(time=bad_time))


# ── type 的投影（存储值优先；缺失则按 path 扩展名重算）────


def test_type_优先取存储值() -> None:
    info = to_asset_info_from_row(_row(type="video"))
    assert info["type"] == "video"


def test_type_缺失_从路径重算() -> None:
    """存储值缺失时按 path 的扩展名判型（无扩展名 → `file`）。"""
    info = to_asset_info_from_row(_row(type=None, path="photo.png"))
    assert info["type"] == "image"
    info = to_asset_info_from_row(_row(type=None, path="notes/plain"))
    assert info["type"] == "file"


# ── without_raw_metadata（只摘 `metadata` 一个键）─────────────────


def test_without_raw_metadata_只摘_metadata_一个键() -> None:
    info = to_asset_info_from_row(_row(metadata={"prompt": "p"}))
    stripped = without_raw_metadata(info)

    assert "metadata" not in stripped
    assert stripped["prompt"] == "p"
    assert stripped["id"] == "a1"
    # 摘键时造新对象——**不动原对象**。
    assert "metadata" in info


def test_without_raw_metadata_原本没有_metadata_原样返回() -> None:
    """原本没有 `metadata` 键时原样返回（一份拷贝，同样不动入参）。"""
    asset = {"id": "a1", "path": "x.md"}
    assert without_raw_metadata(asset) == asset


# ── 列表序：ORDER BY path ─────────────────────────────────────


def test_rows_ordered_by_path_按路径字典序() -> None:
    """SQLite `ORDER BY path`（BINARY 排序）== Python `str` 序：UTF-8 保码点序。

    改坏会怎么红：用 `Vault.list` 的 `(time, id)` 序（那是另一条序），
    本用例的期望顺序红——两条序必须分开。
    """
    rows = [
        {"id": "2", "path": "z.md"},
        {"id": "3", "path": "标题.md"},
        {"id": "1", "path": "a.md"},
        {"id": "4", "path": "b/inside.md"},
    ]
    ordered = rows_ordered_by_path(rows)
    # UTF-8 字节序：'a' < 'b/' < 'z'(0x7A) < '标'(0xE68087) —— SQLite BINARY 同序。
    assert [row["id"] for row in ordered] == ["1", "4", "2", "3"]


def test_rows_ordered_by_path_不改变原列表() -> None:
    rows = [{"id": "2", "path": "z.md"}, {"id": "1", "path": "a.md"}]
    rows_ordered_by_path(rows)
    assert rows[0]["id"] == "2"
