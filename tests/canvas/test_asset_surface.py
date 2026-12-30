"""资产行面剩余两条的服务层单测：按文件夹列资产 + 资产 metadata 浅合并。

判据：

| 函数 | 行为 | 判据要点 |
|---|---|---|
| `list_assets_by_folder` | 按文件夹列资产 | 行序按 `path` 排序；`row.path.startsWith(folder + "/")` 前缀过滤；出参剥掉裸 metadata 后投影成资产信息；**响应是裸数组**（无信封） |
| `update_asset_metadata` | 浅合并资产 metadata | 缺省 metadata 从空对象起步 → 逐个 patch 键：`null` 删键、其余覆盖 → 回写 `{metadata}` → 响应 `{ok: true, metadata}`；404 消息固定为 `Asset not found: <id>` |

与 tags 写两条的**两个不同点**（各钉各的，别拿一边的结论套另一边）：

1. **metadata 读坏不 500**：metadata 解析失败或为非对象标量时回落 `{}`、**数组照收**
   （`typeof === "object"` 对数组为真）；tags 侧解析失败回 `null` 再 500。
   同一条坏行，PATCH metadata 是 200、PATCH tags 是 500——两条路各自独立，
   不能拿一面的结论去推另一面。
2. **保留键被剥掉**：保留键（`__blobRef` / `__type`）写时被摘掉——从 metadata
   里消失，不是拒绝。
"""

import json
from pathlib import Path
from typing import Any

import pytest

from canvas.asset_info import to_asset_info_from_row, without_raw_metadata
from canvas.asset_surface import (
    AssetMetadataNotFoundError,
    list_assets_by_folder,
    update_asset_metadata,
)
from canvas.vault import Vault


def _seed(workspace: Path, rows: list[dict[str, Any]]) -> Vault:
    """把行种进**库**，再让 `Vault` 读回来。

    索引是 `<ws>/.stardust/index.sqlite`；夹具走**公开写口**
    `insert_row_and_persist`，不经任何私有结构。读口拿到的仍是同一份行契约
    （那正是这些用例要断言的东西）。
    """
    vault = Vault(workspace)
    for row in rows:
        assert vault.insert_row_and_persist(row), f"夹具行没插进去：{row!r}"
    return vault


def _row(
    asset_id: str,
    path: str,
    *,
    metadata: Any = None,
    name: str | None = None,
    time: str = "2026-09-21T00:00:00.000Z",
) -> dict[str, Any]:
    return {
        "id": asset_id,
        "path": path,
        "type": "file",
        "name": name if name is not None else path.rsplit("/", 1)[-1],
        "time": time,
        "fileSize": 0,
        "metadata": metadata,
    }


# ── list_assets_by_folder ─────────────────────────────────────────


def test_列文件夹_前缀过滤_裸数组_无metadata键(tmp_path: Path) -> None:
    vault = _seed(
        tmp_path,
        [
            _row("a1", "media/a.png", metadata={"w": 1}),
            _row("a2", "media/sub/b.mp4", metadata={"w": 2}),
            _row("a3", "other/c.md"),
            _row("a4", "mediax/d.png"),
        ],
    )

    result = list_assets_by_folder(vault, "media")

    # 裸数组、无信封；顺序 = 行序按 path（media/a.png 先于 media/sub/b.mp4）
    assert [asset["id"] for asset in result] == ["a1", "a2"]
    assert all("metadata" not in asset for asset in result)
    # 投影本身 30 键——抽验两个键，投影的逐键正确性由 assets 投影的 77 例逐键断言钉住
    assert result[0]["path"] == "media/a.png"


def test_列文件夹_前缀带斜杠_不含同前缀兄弟(tmp_path: Path) -> None:
    """`path.startsWith(folder + "/")`：`mediax/y` 不匹配 `media` 那一格。"""
    vault = _seed(
        tmp_path,
        [_row("a1", "media/a.png"), _row("a2", "mediax/b.png"), _row("a3", "media")],
    )

    result = list_assets_by_folder(vault, "media")

    assert [asset["id"] for asset in result] == ["a1"]
    # 名字恰好等于 folder 的文件自身不匹配（没有尾斜杠）
    assert all(asset["id"] != "a3" for asset in result)


def test_列文件夹_空文件夹_空数组(tmp_path: Path) -> None:
    """`folder=""` → prefix="/" → 工作区相对路径不以 / 开头 → 恒空。

    本层路由的 `:path` 能匹配到空段；服务层对空 folder 一律返回空数组——
    这一格能不能到达由路由层决定，服务层不另加分支。
    """
    vault = _seed(tmp_path, [_row("a1", "media/a.png")])

    assert list_assets_by_folder(vault, "") == []


def test_列文件夹_子文件夹_递归前缀(tmp_path: Path) -> None:
    """`media/sub` 匹配 `media/sub/*` 与更深层。"""
    vault = _seed(
        tmp_path,
        [
            _row("a1", "media/a.png"),
            _row("a2", "media/sub/b.png"),
            _row("a3", "media/sub/deep/c.png"),
        ],
    )

    result = list_assets_by_folder(vault, "media/sub")

    assert [asset["id"] for asset in result] == ["a2", "a3"]


def test_列文件夹_路径非字符串_抛异常(tmp_path: Path, monkeypatch: Any) -> None:
    """`row.path.startsWith(...)` 对非字符串路径抛 TypeError → 500。

    这一格只有**手拼的行**才可达：`path` 是 `TEXT NOT NULL` 列（SQLite 的
    列亲和性会把数字转成文本），库这一层**造不出**这种行。
    于是改在**读边界**把异常行注进去——抛异常（路由层收成 500）是契约本身，
    不是静默跳过。
    """
    vault = _seed(tmp_path, [_row("a1", "media/a.png")])
    real_list = vault.list

    monkeypatch.setattr(
        vault, "list", lambda: [{**real_list()[0], "path": 123}]
    )

    with pytest.raises(AttributeError):
        list_assets_by_folder(vault, "media")


# ── update_asset_metadata ─────────────────────────────────────────


def test_改metadata_合并与响应体逐键(tmp_path: Path) -> None:
    vault = _seed(
        tmp_path,
        [_row("a1", "a.md", metadata={"tagIds": ["t1"], "keep": "old"})],
    )

    result = update_asset_metadata(vault, "a1", {"keep": "new", "added": 1})

    assert result == {"ok": True, "metadata": {"tagIds": ["t1"], "keep": "new", "added": 1}}
    stored = vault.get("a1")
    assert stored is not None
    assert stored["metadata"] == {"tagIds": ["t1"], "keep": "new", "added": 1}


def test_改metadata_null删键_其余不动(tmp_path: Path) -> None:
    vault = _seed(tmp_path, [_row("a1", "a.md", metadata={"tagIds": ["t1"], "keep": "x"})])

    result = update_asset_metadata(vault, "a1", {"tagIds": None})

    assert result == {"ok": True, "metadata": {"keep": "x"}}
    stored = vault.get("a1")
    assert stored is not None
    assert "tagIds" not in stored["metadata"]


def test_改metadata_空patch_原样回(tmp_path: Path) -> None:
    vault = _seed(tmp_path, [_row("a1", "a.md", metadata={"tagIds": ["t1"]})])

    result = update_asset_metadata(vault, "a1", {})

    assert result == {"ok": True, "metadata": {"tagIds": ["t1"]}}


def test_改metadata_无metadata行_从空起步(tmp_path: Path) -> None:
    vault = _seed(tmp_path, [_row("a1", "a.md", metadata=None)])

    result = update_asset_metadata(vault, "a1", {"w": 1})

    assert result == {"ok": True, "metadata": {"w": 1}}


def test_改metadata_嵌套整体替换不深合并(tmp_path: Path) -> None:
    """`merged[key] = value` 顶层浅合并：嵌套对象**整份替换**，不做深合并。"""
    vault = _seed(
        tmp_path, [_row("a1", "a.md", metadata={"params": {"a": 1, "b": 2}})]
    )

    result = update_asset_metadata(vault, "a1", {"params": {"c": 3}})

    assert result["metadata"] == {"params": {"c": 3}}


def test_改metadata_资产不存在_404消息逐字(tmp_path: Path) -> None:
    vault = _seed(tmp_path, [])

    with pytest.raises(AssetMetadataNotFoundError) as raised:
        update_asset_metadata(vault, "asset-zzz", {"w": 1})

    assert str(raised.value) == "Asset not found: asset-zzz"


def test_改metadata_坏JSON字符串_按空起步_200不500(tmp_path: Path) -> None:
    """metadata 解析失败时回落 `{}`：坏 JSON 字符串按空 metadata 起步。

    与 tags 侧的 500（那边解析失败回 null）是**两条路**——同一条坏行在这里 200。
    """
    vault = _seed(tmp_path, [_row("a1", "a.md", metadata="not json")])

    result = update_asset_metadata(vault, "a1", {"w": 1})

    assert result == {"ok": True, "metadata": {"w": 1}}


def test_改metadata_标量metadata_按空起步(tmp_path: Path) -> None:
    """`parsed && typeof parsed === "object" ? parsed : {}`——数字/字符串照收进 {}。"""
    vault = _seed(tmp_path, [_row("a1", "a.md", metadata=5)])

    result = update_asset_metadata(vault, "a1", {"w": 1})

    assert result == {"ok": True, "metadata": {"w": 1}}


def test_改metadata_数组metadata_展开成下标键(tmp_path: Path, monkeypatch: Any) -> None:
    """数组过得了 `typeof === "object"`，`{...array}` 展开成下标键。

    这一格只有**手拼的行**才可达：`metadata` 是 JSON 文本列，读口把非对象
    归一成 `{}`，库这一层**造不出**它。写后 metadata 变对象——下标键照 JS
    语义进 `Object.entries`。

    于是把数组行从**读边界**注进去（R8），守的仍是
    `_merge_metadata_base` 那条契约。
    """
    vault = _seed(tmp_path, [_row("a1", "a.md")])
    monkeypatch.setattr(
        vault,
        "get",
        lambda asset_id: {
            "id": "a1",
            "path": "a.md",
            "type": "file",
            "name": "a.md",
            "time": "2026-09-21T00:00:00.000Z",
            "fileSize": 0,
            "metadata": '["x", "y"]',
        },
    )

    result = update_asset_metadata(vault, "a1", {"2": "z"})

    assert result == {"ok": True, "metadata": {"0": "x", "1": "y", "2": "z"}}


def test_改metadata_保留键被剥掉(tmp_path: Path) -> None:
    """保留键 `__blobRef` / `__type` 写时被摘掉：从 metadata 消失，不是拒绝。"""
    vault = _seed(
        tmp_path, [_row("a1", "a.md", metadata={"__type": "image", "keep": "x"})]
    )

    result = update_asset_metadata(vault, "a1", {"added": 1})

    assert result == {"ok": True, "metadata": {"keep": "x", "added": 1}}
    stored = vault.get("a1")
    assert stored is not None
    assert "__type" not in stored["metadata"]


def test_改metadata_整数样键按JS键序重排(tmp_path: Path) -> None:
    """JS 对象把下标样键恒排在前面升序（`JSON.stringify({"10":1,"2":2})` →
    `{"2":2,"10":1}`）——出网与落盘的键序都照 JS 键序重建。"""
    vault = _seed(tmp_path, [_row("a1", "a.md", metadata=None)])

    result = update_asset_metadata(vault, "a1", {"10": "a", "2": "b", "x": "c"})

    assert list(result["metadata"].keys()) == ["2", "10", "x"]


def test_改metadata_非字符串键_抛异常不静默(tmp_path: Path) -> None:
    """JS 对象键只可能是字符串（json.loads 的产物必是 str）——手拼的非字符串键
    没有既定行为可循，抛比猜好。"""
    vault = _seed(tmp_path, [_row("a1", "a.md", metadata=None)])

    with pytest.raises(TypeError):
        update_asset_metadata(vault, "a1", {1: "x"})  # type: ignore[dict-item]


def test_改metadata_名册原样不丢(tmp_path: Path) -> None:
    """写行时名册**完整保留**——不是被 None 顶掉（None 是删键）。

    夹具走公开写口；断言是**读回库里的名册**（同一份行契约）。
    """
    registry = {"revision": 1, "tags": [{"id": "t1", "kind": "keyword", "name": "T"}]}
    vault = _seed(tmp_path, [_row("a1", "a.md", metadata={"tagIds": ["t1"]})])
    vault.set_canvas_tags(registry)

    update_asset_metadata(vault, "a1", {"w": 1})

    assert Vault(tmp_path).canvas_tags() == registry
