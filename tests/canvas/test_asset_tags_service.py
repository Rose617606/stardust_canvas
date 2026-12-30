"""资产标签服务层的单测：正常 + 边界 + 异常。

判据在 `canvas/asset_tags.py` 的 `AssetTags` 三个服务方法与两个纯函数（
`validate_asset_tag_ids` / `mutate_canvas_asset_tag_ids`）；这一层钉**线上看得见
的行为**与"改坏会怎么红"（每个断言背后都有一处改坏点）：

| 钉什么 | 改坏它 |
|---|---|
| `update_asset_tags` 回 `{ok, tagIds}`，`tagIds` 是写后那一份 | 把 `tagIds` 回成入参（不经过服务算出来的那份） |
| 清空（`tagIds: []`）→ metadata 的 `tagIds` **整键删掉**（不是留 `[]`） | 把 `pop` 换成 `= []` |
| 失败**整笔不落**（第 2 条 404，第 1 条也不写） | 把两段循环合成一段（边判边写） |
| mutate 的 skip-if-unchanged：无变化行**不进 commit** | 删掉 `continue` |
| 名册 revision **不动**（三条写路由都不写名册） | 把 `canvas_tags` 换成 `None` 或 +1 |
"""

import json
from pathlib import Path
from typing import Any

import pytest

from canvas.asset_tags import (
    MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH,
    MAX_COLOR_TAGS_PER_ASSET,
    AssetTagAssetNotFoundError,
    AssetTagMetadataInvalidError,
    AssetTagRequestRejectedError,
    AssetTags,
    mutate_canvas_asset_tag_ids,
    validate_asset_tag_ids,
)
from canvas.tag_registry import CanvasTagNotFoundError, seed_tag_registry
from canvas.vault import Vault

KEYWORD_MONEY = {"id": "keyword:money", "kind": "keyword", "name": "金钱"}
KEYWORD_HABIT = {"id": "keyword:habit", "kind": "keyword", "name": "习惯"}
COLOR_RED = {
    "id": "color:red",
    "kind": "color",
    "color": "#FF5F57",
    "legacyNameKey": "canvasTags.preset.red",
}
COLOR_BLUE = {
    "id": "color:blue",
    "kind": "color",
    "color": "#0A84FF",
    "legacyNameKey": "canvasTags.preset.blue",
}


def _registry() -> dict[str, Any]:
    """一条规范化形态的名册：7 预置色 + 3 关键字，custom 序（不动点）。"""
    return {
        "version": 2,
        "revision": 5,
        "orderMode": "custom",
        "tags": [
            *seed_tag_registry()["tags"],
            {"id": "keyword:money", "kind": "keyword", "name": "金钱"},
            {"id": "keyword:habit", "kind": "keyword", "name": "习惯"},
            {"id": "keyword:read", "kind": "keyword", "name": "阅读"},
        ],
    }


class _SpyVault(Vault):
    """记下每次 `commit_changes` 收到哪些行 id——"跳过无变化行"由此可观测。"""

    def __init__(self, workspace_dir: Path | str, **kwargs: Any) -> None:
        super().__init__(workspace_dir, **kwargs)
        self.commit_ids: list[str] = []

    def commit_changes(self, rows: Any, canvas_tags: Any) -> None:
        self.commit_ids.extend(
            row.get("id") for row in rows if isinstance(row, dict) and "id" in row
        )
        super().commit_changes(rows, canvas_tags)


def _seed_vault(
    workspace: Path, registry: dict[str, Any] | None, rows: list[dict[str, Any]]
) -> Vault:
    """把行与名册种进**库**：行走 `insert_row_and_persist`，名册走 `set_canvas_tags`。

    行的形状与读口返回值仍是同一份契约。夹具不手写落盘字节，避免与存储层的
    归一规则（`metadata` 为 JSON 文本列，非对象读成 `{}`）脱钩；索引落在
    `<ws>/.stardust/index.sqlite`。
    """
    vault = Vault(workspace)
    for row in rows:
        assert vault.insert_row_and_persist(row), f"夹具行没插进去：{row!r}"
    if registry is not None:
        vault.set_canvas_tags(registry)
    return vault


def _row(asset_id: str, metadata: Any = None) -> dict[str, Any]:
    return {
        "id": asset_id,
        "path": f"{asset_id}.md",
        "type": "file",
        "name": f"{asset_id}.md",
        "time": "2026-09-21T00:00:00.000Z",
        "fileSize": 0,
        "metadata": metadata,
    }


# ── 纯函数 ─────────────────────────────────────────────────────────


def test_validate_未知标签回_unknown_tag() -> None:
    invalid = validate_asset_tag_ids(["keyword:ghost"], _registry())

    assert invalid == {"code": "unknown-tag", "tagId": "keyword:ghost"}


def test_validate_重复标签回_duplicate_tag() -> None:
    invalid = validate_asset_tag_ids(
        ["keyword:money", "keyword:money"], _registry()
    )

    assert invalid == {"code": "duplicate-tag", "tagId": "keyword:money"}


def test_validate_两个色回_color_limit() -> None:
    invalid = validate_asset_tag_ids(["color:red", "color:blue"], _registry())

    assert invalid == {"code": "color-limit", "limit": MAX_COLOR_TAGS_PER_ASSET}


def test_validate_合法组合回_None() -> None:
    assert validate_asset_tag_ids([], _registry()) is None
    assert validate_asset_tag_ids(["keyword:money", "color:red"], _registry()) is None


def test_mutate_remove_去掉全部副本() -> None:
    result = mutate_canvas_asset_tag_ids(
        ["keyword:money", "color:red", "keyword:money"],
        KEYWORD_MONEY,
        _registry(),
        "remove",
    )

    assert result == ["color:red"]


def test_mutate_keyword_assign_已在原样_不在追加() -> None:
    registry = _registry()

    present = mutate_canvas_asset_tag_ids(
        ["keyword:money", "color:red"], KEYWORD_MONEY, registry, "assign"
    )
    absent = mutate_canvas_asset_tag_ids(
        ["color:red"], KEYWORD_MONEY, registry, "assign"
    )

    assert present == ["keyword:money", "color:red"]
    assert absent == ["color:red", "keyword:money"]


def test_mutate_色assign_新色置前_旧色全摘_关键字保留() -> None:
    result = mutate_canvas_asset_tag_ids(
        ["color:red", "keyword:money", "color:blue"],
        COLOR_BLUE,
        _registry(),
        "assign",
    )

    assert result == ["color:blue", "keyword:money"]


# ── update_asset_tags ──────────────────────────────────────────────


def test_update_贴标签_回应与落盘一致(tmp_path: Path) -> None:
    vault = _seed_vault(tmp_path, _registry(), [_row("asset-a", {"prompt": "x"})])
    service = AssetTags(vault)

    result = service.update_asset_tags("asset-a", ["keyword:money"])

    assert result == {"ok": True, "tagIds": ["keyword:money"]}
    assert vault.get("asset-a")["metadata"] == {
        "prompt": "x",
        "tagIds": ["keyword:money"],
    }


def test_update_清空_整键删掉不是留空表(tmp_path: Path) -> None:
    vault = _seed_vault(
        tmp_path, _registry(), [_row("asset-a", {"tagIds": ["keyword:money"]})]
    )
    service = AssetTags(vault)

    result = service.update_asset_tags("asset-a", [])

    assert result == {"ok": True, "tagIds": []}
    assert vault.get("asset-a")["metadata"] == {}


def test_update_id两侧空白_trim后命中(tmp_path: Path) -> None:
    vault = _seed_vault(tmp_path, _registry(), [_row("asset-a", {"prompt": "x"})])
    service = AssetTags(vault)

    result = service.update_asset_tags(" asset-a ", ["keyword:money"])

    assert result["ok"] is True
    assert vault.get("asset-a")["metadata"]["tagIds"] == ["keyword:money"]


def test_update_未知标签_400_且不落盘(tmp_path: Path) -> None:
    vault = _seed_vault(tmp_path, _registry(), [_row("asset-a", {"prompt": "x"})])
    service = AssetTags(vault)

    with pytest.raises(AssetTagRequestRejectedError) as caught:
        service.update_asset_tags("asset-a", ["keyword:ghost"])

    assert str(caught.value) == "未知的标签 id：keyword:ghost"
    assert vault.get("asset-a")["metadata"] == {"prompt": "x"}


def test_update_两个色_400_color_limit(tmp_path: Path) -> None:
    vault = _seed_vault(tmp_path, _registry(), [_row("asset-a", {})])
    service = AssetTags(vault)

    with pytest.raises(AssetTagRequestRejectedError) as caught:
        service.update_asset_tags("asset-a", ["color:red", "color:blue"])

    assert str(caught.value) == (
        f"每个资产最多允许 {MAX_COLOR_TAGS_PER_ASSET} 个颜色标签指派"
    )


def test_update_资产不存在_404(tmp_path: Path) -> None:
    vault = _seed_vault(tmp_path, _registry(), [_row("asset-a", {})])
    service = AssetTags(vault)

    with pytest.raises(AssetTagAssetNotFoundError) as caught:
        service.update_asset_tags("asset-zzz", ["keyword:money"])

    assert str(caught.value) == "Asset not found: asset-zzz"


def test_update_空白id_400(tmp_path: Path) -> None:
    vault = _seed_vault(tmp_path, _registry(), [_row("asset-a", {})])
    service = AssetTags(vault)

    with pytest.raises(AssetTagRequestRejectedError) as caught:
        service.update_asset_tags("   ", ["keyword:money"])

    assert str(caught.value) == "Asset id is required"


def test_update_metadata读不成对象_500(tmp_path: Path, monkeypatch: Any) -> None:
    """`metadata` 读不成对象 ⇒ 500（不是静默当空）。

    存储层造不出这种行：`metadata` 是 JSON 文本列，读口经
    `src/canvas/vault_store/repo.py` 的 `_split_metadata` 把"非对象"归一成 `{}`（R8）
    ⇒ 那一格在存储层**不可达**。⇒ 夹具在**读边界**把坏行注进去——
    守的仍是服务层那条契约（坏行 ⇒ 500，不许静默当空），
    不假装存储层能装下它。
    """
    vault = _seed_vault(tmp_path, _registry(), [_row("asset-a", {})])
    monkeypatch.setattr(
        vault, "get", lambda asset_id: {"id": "asset-a", "path": "asset-a.md", "metadata": []}
    )
    service = AssetTags(vault)

    with pytest.raises(AssetTagMetadataInvalidError) as caught:
        service.update_asset_tags("asset-a", ["keyword:money"])

    assert str(caught.value) == "Invalid asset metadata: asset-a"


def test_update_metadata空_照贴(tmp_path: Path) -> None:
    vault = _seed_vault(tmp_path, _registry(), [_row("asset-a", None)])
    service = AssetTags(vault)

    service.update_asset_tags("asset-a", ["keyword:money"])

    assert vault.get("asset-a")["metadata"] == {"tagIds": ["keyword:money"]}


def test_update_名册不动(tmp_path: Path) -> None:
    registry = _registry()
    vault = _seed_vault(tmp_path, registry, [_row("asset-a", {})])
    service = AssetTags(vault)

    service.update_asset_tags("asset-a", ["keyword:money"])

    assert vault.canvas_tags() == registry


# ── update_asset_tags_batch ────────────────────────────────────────


def test_batch_两条_一贴一清(tmp_path: Path) -> None:
    vault = _seed_vault(
        tmp_path,
        _registry(),
        [_row("asset-a", {}), _row("asset-b", {"tagIds": ["keyword:money"]})],
    )
    service = AssetTags(vault)

    result = service.update_asset_tags_batch(
        [
            {"assetId": "asset-a", "tagIds": ["keyword:habit"]},
            {"assetId": "asset-b", "tagIds": []},
        ]
    )

    assert result == {
        "ok": True,
        "updatedAssets": [
            {"id": "asset-a", "tagIds": ["keyword:habit"]},
            {"id": "asset-b", "tagIds": []},
        ],
    }
    assert vault.get("asset-b")["metadata"] == {}


def test_batch_重复资产_400(tmp_path: Path) -> None:
    vault = _seed_vault(tmp_path, _registry(), [_row("asset-a", {})])
    service = AssetTags(vault)

    with pytest.raises(AssetTagRequestRejectedError) as caught:
        service.update_asset_tags_batch(
            [{"assetId": "asset-a", "tagIds": []}, {"assetId": "asset-a", "tagIds": []}]
        )

    assert str(caught.value) == "Duplicate asset id: asset-a"


def test_batch_空批与超限_400(tmp_path: Path) -> None:
    vault = _seed_vault(tmp_path, _registry(), [_row("asset-a", {})])
    service = AssetTags(vault)

    with pytest.raises(AssetTagRequestRejectedError) as caught:
        service.update_asset_tags_batch([])
    assert str(caught.value) == "At least one asset tag assignment is required"

    over_limit = [{"assetId": "asset-a", "tagIds": []}] * (
        MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH + 1
    )
    with pytest.raises(AssetTagRequestRejectedError) as caught:
        service.update_asset_tags_batch(over_limit)
    assert str(caught.value) == (
        f"一批最多允许 {MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH} 条资产标签指派"
    )


def test_batch_第二条失败_整笔不落(tmp_path: Path) -> None:
    """第 2 条 404 → 第 1 条也**不写**（两段循环：先全部验完，再统一 UPDATE）。"""
    vault = _seed_vault(
        tmp_path,
        _registry(),
        [_row("asset-a", {"prompt": "x"}), _row("asset-b", {})],
    )
    service = AssetTags(vault)

    with pytest.raises(AssetTagAssetNotFoundError):
        service.update_asset_tags_batch(
            [
                {"assetId": "asset-a", "tagIds": ["keyword:money"]},
                {"assetId": "asset-zzz", "tagIds": []},
            ]
        )

    assert vault.get("asset-a")["metadata"] == {"prompt": "x"}


# ── mutate_asset_tags_batch ────────────────────────────────────────


def test_mutate_assign两条_回应与落盘一致(tmp_path: Path) -> None:
    vault = _seed_vault(
        tmp_path,
        _registry(),
        [_row("asset-a", {}), _row("asset-b", {"tagIds": ["keyword:habit"]})],
    )
    service = AssetTags(vault)

    result = service.mutate_asset_tags_batch(
        {"assetIds": ["asset-a", "asset-b"], "tagId": "keyword:money", "operation": "assign"}
    )

    assert result == {
        "ok": True,
        "updatedAssets": [
            {"id": "asset-a", "tagIds": ["keyword:money"]},
            {"id": "asset-b", "tagIds": ["keyword:habit", "keyword:money"]},
        ],
    }
    assert vault.get("asset-b")["metadata"]["tagIds"] == [
        "keyword:habit",
        "keyword:money",
    ]


def test_mutate_无变化行不进commit(tmp_path: Path) -> None:
    """skip-if-unchanged：remove 一个没打过的标签 → 不写盘。

    改坏会怎么红：删掉 `continue` → 无变化行也进 `commit_changes` → 下面的
    `commit_ids == []` 红。无变化不落盘既省 I/O，也让「写过了」只对应真写入，
    不会把「跳过」伪装成「已写」。
    """
    # 种子走公开写口：行经 `insert_row_and_persist`，名册经 `set_canvas_tags`；
    # 索引在 `<ws>/.stardust/index.sqlite`。
    spy_vault = _SpyVault(tmp_path)
    assert spy_vault.insert_row_and_persist(_row("asset-a", {"prompt": "x"}))
    spy_vault.set_canvas_tags(_registry())
    service = AssetTags(spy_vault)

    result = service.mutate_asset_tags_batch(
        {"assetIds": ["asset-a"], "tagId": "keyword:money", "operation": "remove"}
    )

    assert result["updatedAssets"] == [{"id": "asset-a", "tagIds": []}]
    assert spy_vault.get("asset-a")["metadata"] == {"prompt": "x"}
    assert spy_vault.commit_ids == []


def test_mutate_色assign替换旧色置前(tmp_path: Path) -> None:
    vault = _seed_vault(
        tmp_path,
        _registry(),
        [_row("asset-a", {"tagIds": ["color:red", "keyword:money"]})],
    )
    service = AssetTags(vault)

    result = service.mutate_asset_tags_batch(
        {"assetIds": ["asset-a"], "tagId": "color:blue", "operation": "assign"}
    )

    assert result["updatedAssets"] == [
        {"id": "asset-a", "tagIds": ["color:blue", "keyword:money"]}
    ]


def test_mutate_标签不存在_404(tmp_path: Path) -> None:
    vault = _seed_vault(tmp_path, _registry(), [_row("asset-a", {})])
    service = AssetTags(vault)

    with pytest.raises(CanvasTagNotFoundError) as caught:
        service.mutate_asset_tags_batch(
            {"assetIds": ["asset-a"], "tagId": "keyword:ghost", "operation": "assign"}
        )

    assert str(caught.value) == "画布标签不存在：keyword:ghost"


def test_mutate_重复资产_400(tmp_path: Path) -> None:
    vault = _seed_vault(tmp_path, _registry(), [_row("asset-a", {})])
    service = AssetTags(vault)

    with pytest.raises(AssetTagRequestRejectedError) as caught:
        service.mutate_asset_tags_batch(
            {"assetIds": ["asset-a", "asset-a"], "tagId": "keyword:money", "operation": "assign"}
        )

    assert str(caught.value) == "Duplicate asset id: asset-a"


def test_mutate_空资产表与超限_400(tmp_path: Path) -> None:
    vault = _seed_vault(tmp_path, _registry(), [_row("asset-a", {})])
    service = AssetTags(vault)

    with pytest.raises(AssetTagRequestRejectedError) as caught:
        service.mutate_asset_tags_batch(
            {"assetIds": [], "tagId": "keyword:money", "operation": "assign"}
        )
    assert str(caught.value) == "At least one asset id is required"

    over_limit = ["asset-a"] * (MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH + 1)
    with pytest.raises(AssetTagRequestRejectedError) as caught:
        service.mutate_asset_tags_batch(
            {"assetIds": over_limit, "tagId": "keyword:money", "operation": "assign"}
        )
    assert str(caught.value) == (
        f"一批最多允许 {MAX_CANVAS_TAG_ASSIGNMENTS_PER_BATCH} 个资产 id"
    )


def test_mutate_资产不存在_404(tmp_path: Path) -> None:
    vault = _seed_vault(tmp_path, _registry(), [_row("asset-a", {})])
    service = AssetTags(vault)

    with pytest.raises(AssetTagAssetNotFoundError) as caught:
        service.mutate_asset_tags_batch(
            {"assetIds": ["asset-zzz"], "tagId": "keyword:money", "operation": "assign"}
        )

    assert str(caught.value) == "Asset not found: asset-zzz"


def test_mutate_metadata读不成对象_500(tmp_path: Path, monkeypatch: Any) -> None:
    """见 `test_update_metadata读不成对象_500`：坏行今天只能在**读边界**注进去。"""
    vault = _seed_vault(tmp_path, _registry(), [_row("asset-a", {})])
    monkeypatch.setattr(
        vault, "get", lambda asset_id: {"id": "asset-a", "path": "asset-a.md", "metadata": 5}
    )
    service = AssetTags(vault)

    with pytest.raises(AssetTagMetadataInvalidError) as caught:
        service.mutate_asset_tags_batch(
            {"assetIds": ["asset-a"], "tagId": "keyword:money", "operation": "assign"}
        )

    assert str(caught.value) == "Invalid asset metadata: asset-a"


def test_mutate_名册不动(tmp_path: Path) -> None:
    registry = _registry()
    vault = _seed_vault(tmp_path, registry, [_row("asset-a", {})])
    service = AssetTags(vault)

    service.mutate_asset_tags_batch(
        {"assetIds": ["asset-a"], "tagId": "keyword:money", "operation": "assign"}
    )

    assert vault.canvas_tags() == registry


def test_名册缺失时先种子化(tmp_path: Path) -> None:
    """`getRegistry()` 会种子化：没有名册的工作区第一次写也能走通。"""
    vault = _seed_vault(tmp_path, None, [_row("asset-a", {})])
    service = AssetTags(vault)

    result = service.update_asset_tags("asset-a", ["color:red"])

    assert result["ok"] is True
    assert vault.canvas_tags()["tags"]  # 种子名册已落盘
