"""标签名册的**服务层**：CAS + 改一处名册 + 存一次盘（2D-4a）。

`src/canvas/tag_service.py` 的 `CanvasTags` 这一份盯五件事：

| 判据 | 实现位置 | 写错的后果 |
|---|---|---|
| 每次改整册 `revision + 1`，对不上就 409 | `_assert_revision` | 两个客户端各自改名，后到的那个静默覆盖 |
| 缺名册 → **种子化并落盘**（不是 500） | `get_registry` | GET 直接 500，客户端永远建不出名册 |
| 建只能建 `keyword`，整册 `keyword:<uuid>` | `create_tag` | id 撞车 / 用户建出第二个颜色标签 |
| 改名字时 `legacyNameKey` **要清掉** | `update_tag` | 改过名的颜色标签在读回来时被 i18n 名字盖回去 |
| 排序把 `orderMode` 置 `custom`，**整册按入参重排** | `reorder_tags` | 顺序写不进去，或漏掉的标签从名册消失 |

`CanvasTags` 是**全同步**的（不 `await`）：一次改动中间没有让出点，所以
"读 → 算 → 写"在事件循环里就是原子的。唯一的外部可见反例写在
`test_排序的应答是入参顺序_而读回来会归组`。
"""

import json
from pathlib import Path
from typing import Any

import pytest

from canvas.tag_registry import (
    CANVAS_TAG_COLOR_UNSUPPORTED_CODE,
    CANVAS_TAG_DUPLICATE_NAME_CODE,
    CANVAS_TAG_FIELDS_REQUIRED_CODE,
    CANVAS_TAG_COLOR_NOT_APPLICABLE_CODE,
    CANVAS_TAG_NAME_REQUIRED_CODE,
    CANVAS_TAG_NAME_TOO_LONG_CODE,
    CANVAS_TAG_ORDER_INCOMPLETE_CODE,
    CANVAS_TAG_REVISION_CONFLICT_CODE,
    CanvasTagDuplicateNameError,
    CanvasTagNotFoundError,
    CanvasTagRegistryCorruptedError,
    CanvasTagRegistryNotInitializedError,
    CanvasTagRequestRejectedError,
    CanvasTagRevisionConflictError,
    preset_color_tags,
    seed_tag_registry,
)
from canvas.tag_service import CanvasTags
from canvas.vault import VAULT_FILE_NAME, Vault

# 颜色标签删不掉那句——客户端可能按它做提示，字面不能改。
CANVAS_COLOR_LABEL_IMMUTABLE_MESSAGE = (
    "Canvas color labels are fixed and cannot be deleted"
)


def _service(workspace: Path) -> tuple[CanvasTags, Vault]:
    vault = Vault(workspace, sleep=lambda _seconds: None)
    return CanvasTags(vault), vault


def _ids(registry: dict) -> list[str]:
    return [tag["id"] for tag in registry["tags"]]


def _preset_id(color_name: str) -> str:
    return {
        "red": "color:red",
        "orange": "color:orange",
        "yellow": "color:yellow",
        "green": "color:green",
        "blue": "color:blue",
        "purple": "color:purple",
        "deepPurple": "color:deep-purple",
    }[color_name]


def _create(service: CanvasTags, name: str, revision: int = 0):
    return service.create_tag(name=name, revision=revision)


# ── get_registry：缺就种子化并落盘 ──────────────────────────────


def test_空工作区读名册回种子(tmp_path):
    service, _vault = _service(tmp_path)

    registry = service.get_registry()

    assert registry == seed_tag_registry()


def test_读名册会把种子落盘(tmp_path):
    """读一次就把种子**落进库**。"""
    service, _vault = _service(tmp_path)

    service.get_registry()

    assert Vault(tmp_path).canvas_tags() == seed_tag_registry()


def test_种子落盘之后第二个实例读到的是同一份(tmp_path):
    _service(tmp_path)[0].get_registry()

    assert _service(tmp_path)[0].get_registry() == seed_tag_registry()


def test_读名册不改修订号_读多少次都是零(tmp_path):
    service, _vault = _service(tmp_path)

    assert service.get_registry()["revision"] == 0
    assert service.get_registry()["revision"] == 0


def test_名册坏了是_500_不是静默给空名册(tmp_path):
    # "坏名册"从**公开写口** `set_canvas_tags` 进去（这一层不校验名册形状——
    # 判定归 `src/canvas/tag_registry.py` 的 `parse_persisted_registry`，
    # 分工写在 `src/canvas/vault.py` 的 `canvas_tags` docstring 里）。
    Vault(tmp_path).set_canvas_tags({"version": 1, "revision": 0, "tags": []})
    service, _vault = _service(tmp_path)

    with pytest.raises(CanvasTagRegistryCorruptedError):
        service.get_registry()


def test_反向读盘时名册不在那一格是_not_initialized_而不是种子():
    # ⚠️ **四条标签路由走不到这一格**：四条都先经 `get_registry()`（它会种子化）。
    # 到得了它的是直接调 `read_registry` 的那几条（`delete_tag` 等，2D-4b/4c）。
    # 这一条钉的是"守卫还在、话是那一句"——不是路由行为。
    workspace = {}

    class _FakeVault:
        def canvas_tags(self) -> object:
            return workspace.get("canvasTags")

    service = CanvasTags(_FakeVault())  # type: ignore[arg-type]

    with pytest.raises(CanvasTagRegistryNotInitializedError) as caught:
        service.read_registry()

    assert "is not initialized" in str(caught.value)


# ── create_tag ──────────────────────────────────────────────────


def test_建标签回名册与新标签两样(tmp_path):
    service, _vault = _service(tmp_path)

    mutation = _create(service, "第一幕")

    assert set(mutation.registry) == {"version", "revision", "orderMode", "tags"}
    assert mutation.tag["kind"] == "keyword"
    assert mutation.tag["name"] == "第一幕"
    assert mutation.tag["id"].startswith("keyword:")
    assert set(mutation.tag) == {"id", "kind", "name"}


def test_建标签把修订号加一(tmp_path):
    service, _vault = _service(tmp_path)

    assert _create(service, "A").registry["revision"] == 1
    assert _create(service, "B", revision=1).registry["revision"] == 2


def test_建标签之后新实例读得到(tmp_path):
    service, _vault = _service(tmp_path)
    _create(service, "A")

    registry = _service(tmp_path)[0].get_registry()

    assert "A" in [tag.get("name") for tag in registry["tags"]]
    assert registry["revision"] == 1


def test_建标签_默认序下关键字落在七个预置色之后(tmp_path):
    service, _vault = _service(tmp_path)

    registry = _create(service, "A").registry

    assert _ids(registry)[:7] == [
        _preset_id(name)
        for name in ("blue", "purple", "orange", "deepPurple", "red", "green", "yellow")
    ]
    assert registry["tags"][-1]["name"] == "A"
    assert registry["orderMode"] == "default"


def test_建标签_自定义序下追加在末尾(tmp_path):
    service, _vault = _service(tmp_path)
    _reorder_all(service, reversed_order=True)
    before = service.get_registry()

    registry = _create(service, "A", revision=1).registry

    assert _ids(registry) == _ids(before) + [registry["tags"][-1]["id"]]
    assert registry["orderMode"] == "custom"


def test_建标签名字两侧空白要修掉(tmp_path):
    service, _vault = _service(tmp_path)

    mutation = _create(service, "  A  ")

    assert mutation.tag["name"] == "A"


def test_建标签_修订号对不上回结构化冲突_带服务端此刻的版本(tmp_path):
    service, _vault = _service(tmp_path)
    _create(service, "A")

    with pytest.raises(CanvasTagRevisionConflictError) as caught:
        _create(service, "B", revision=0)

    assert caught.value.revision == 1
    assert caught.value.code == CANVAS_TAG_REVISION_CONFLICT_CODE
    assert caught.value.message == "画布标签名册已变化，请刷新后重试"


def test_建标签_撞名回结构化冲突_带撞上的那个_id(tmp_path):
    service, _vault = _service(tmp_path)
    created = _create(service, "A").tag

    with pytest.raises(CanvasTagDuplicateNameError) as caught:
        _create(service, "A", revision=1)

    assert caught.value.tag_id == created["id"]
    assert caught.value.code == CANVAS_TAG_DUPLICATE_NAME_CODE


def test_建标签_撞上预置色的回退名也算撞(tmp_path):
    # "人物"不是任何一条标签的 `name`，但它是 `color:red` 的**已知名**
    # （`src/canvas/tag_registry.py` 的 `get_canvas_tag_known_names`）——不判这一格，
    # 名册里会出现两个都叫"人物"的东西。
    service, _vault = _service(tmp_path)

    with pytest.raises(CanvasTagDuplicateNameError) as caught:
        _create(service, "人物")

    assert caught.value.tag_id == _preset_id("red")


def test_建标签_空名与全空白名都回_required(tmp_path):
    service, _vault = _service(tmp_path)

    for bad in ["", "   "]:
        with pytest.raises(CanvasTagRequestRejectedError) as caught:
            _create(service, bad)
        assert caught.value.code == CANVAS_TAG_NAME_REQUIRED_CODE


def test_建标签_超宽回_too_long_按宽度不按字数(tmp_path):
    service, _vault = _service(tmp_path)

    # 六个汉字刚好 12 宽；七个就是 14。
    assert _create(service, "人" * 6).tag["name"] == "人" * 6
    with pytest.raises(CanvasTagRequestRejectedError) as caught:
        _create(service, "人" * 7, revision=1)
    assert caught.value.code == CANVAS_TAG_NAME_TOO_LONG_CODE


def test_建标签_被拒之后名册与盘都不动(tmp_path):
    service, _vault = _service(tmp_path)
    _create(service, "A")

    with pytest.raises(CanvasTagDuplicateNameError):
        _create(service, "A", revision=1)

    assert _service(tmp_path)[0].get_registry()["revision"] == 1


# ── update_tag ──────────────────────────────────────────────────


def test_改标签_关键字改名(tmp_path):
    service, _vault = _service(tmp_path)
    created = _create(service, "A").tag

    mutation = service.update_tag(created["id"], revision=1, name="B")

    assert mutation.tag == {"id": created["id"], "kind": "keyword", "name": "B"}
    assert mutation.registry["revision"] == 2


def test_改标签_颜色标签改名之后i18n键要清掉(tmp_path):
    service, _vault = _service(tmp_path)

    mutation = service.update_tag(_preset_id("red"), revision=0, name="主角")

    assert mutation.tag == {
        "id": _preset_id("red"),
        "kind": "color",
        "color": "#FF5F57",
        "name": "主角",
    }
    assert "legacyNameKey" not in mutation.tag


def test_改标签_颜色标签只改色时名字与i18n键都留着(tmp_path):
    service, _vault = _service(tmp_path)

    mutation = service.update_tag(_preset_id("red"), revision=0, color="#0A84FF")

    assert mutation.tag == {
        "id": _preset_id("red"),
        "kind": "color",
        "color": "#0A84FF",
        "legacyNameKey": "canvasTags.preset.red",
    }


def test_改标签_不存在的_id_回_not_found(tmp_path):
    service, _vault = _service(tmp_path)

    with pytest.raises(CanvasTagNotFoundError) as caught:
        service.update_tag("keyword:nope", revision=0, name="B")

    assert caught.value.tag_id == "keyword:nope"
    assert str(caught.value) == "画布标签不存在：keyword:nope"


def test_改标签_一个字段都不给回_字段必填(tmp_path):
    service, _vault = _service(tmp_path)

    with pytest.raises(CanvasTagRequestRejectedError) as caught:
        service.update_tag(_preset_id("red"), revision=0)

    assert caught.value.code == CANVAS_TAG_FIELDS_REQUIRED_CODE
    assert str(caught.value) == "At least one canvas tag field is required"


def test_改标签_给关键字标签改色回_关键字没有颜色(tmp_path):
    service, _vault = _service(tmp_path)
    created = _create(service, "A").tag

    with pytest.raises(CanvasTagRequestRejectedError) as caught:
        service.update_tag(created["id"], revision=1, color="#0A84FF")

    assert caught.value.code == CANVAS_TAG_COLOR_NOT_APPLICABLE_CODE
    assert str(caught.value) == "关键字标签没有画布颜色"


def test_改标签_颜色不在调色板里回_不支持的颜色(tmp_path):
    service, _vault = _service(tmp_path)

    with pytest.raises(CanvasTagRequestRejectedError) as caught:
        service.update_tag(_preset_id("red"), revision=0, color="#123456")

    assert caught.value.code == CANVAS_TAG_COLOR_UNSUPPORTED_CODE
    assert str(caught.value) == "Unsupported canvas tag color"


def test_改标签_改成自己现在的名字不算撞名(tmp_path):
    service, _vault = _service(tmp_path)
    created = _create(service, "A").tag

    mutation = service.update_tag(created["id"], revision=1, name="A")

    assert mutation.tag["name"] == "A"


def test_改标签_撞别人的名字要回冲突(tmp_path):
    service, _vault = _service(tmp_path)
    first = _create(service, "A").tag
    second = _create(service, "B", revision=1).tag

    with pytest.raises(CanvasTagDuplicateNameError) as caught:
        service.update_tag(second["id"], revision=2, name="A")

    assert caught.value.tag_id == first["id"]


def test_改标签_守卫顺序是_先修订号再找标签(tmp_path):
    # 守卫顺序：先比修订号 → 再找标签 → 404。
    # 顺序反了的话，"用一个过期修订号改一个不存在的标签"会回 404 而不是 409，
    # 而客户端该做的是先刷新。
    service, _vault = _service(tmp_path)
    _create(service, "A")

    with pytest.raises(CanvasTagRevisionConflictError):
        service.update_tag("keyword:nope", revision=0, name="B")


# ── reorder_tags ────────────────────────────────────────────────


def _reorder_all(service: CanvasTags, *, reversed_order: bool, revision: int = 0):
    registry = service.get_registry()
    ids = _ids(registry)
    return service.reorder_tags(ids[::-1] if reversed_order else ids, revision=revision)


def test_排序写进自定义序并把修订号加一(tmp_path):
    service, _vault = _service(tmp_path)
    ids = _ids(service.get_registry())[::-1]

    registry = service.reorder_tags(ids, revision=0)

    assert registry["orderMode"] == "custom"
    assert registry["revision"] == 1
    assert _ids(registry) == ids


def test_排序落盘之后读回来还是那个顺序(tmp_path):
    service, _vault = _service(tmp_path)
    ids = _ids(service.get_registry())[::-1]
    service.reorder_tags(ids, revision=0)

    assert _ids(_service(tmp_path)[0].get_registry()) == ids


def test_排序的应答是入参顺序_而读回来会归组(tmp_path):
    # ⚠️ **这一格是既有行为，不是缺陷**：`reorder_tags` 回的 `registry` 是内存里那份
    # （按入参顺序），而**读**那一层走 `src/canvas/tag_registry.py` 的
    # `normalize_v2_registry`，自定义序会按"颜色在前、关键字在后"**重新归组**。
    # 所以把一个关键字排在两个颜色中间，应答是那个顺序、
    # 下一次 GET 不是。这是既有行为，**不要"修"成一致**——两边都有人读。
    service, _vault = _service(tmp_path)
    created = _create(service, "A").tag
    ids = _ids(service.get_registry())
    colors = [tag_id for tag_id in ids if tag_id != created["id"]]
    # 关键字插到第 0、1 个颜色之间——一个 `custom` 序里"颜色在前"的排列。
    interleaved = [colors[0], created["id"], *colors[1:]]
    assert interleaved != ids

    answer = service.reorder_tags(interleaved, revision=1)

    assert _ids(answer) == interleaved
    assert _ids(_service(tmp_path)[0].get_registry()) == ids


def test_排序少一个标签回_顺序不完整(tmp_path):
    service, _vault = _service(tmp_path)
    ids = _ids(service.get_registry())[:-1]

    with pytest.raises(CanvasTagRequestRejectedError) as caught:
        service.reorder_tags(ids, revision=0)

    assert caught.value.code == CANVAS_TAG_ORDER_INCOMPLETE_CODE
    assert str(caught.value) == "标签顺序必须恰好包含每个当前标签一次"


def test_排序_空表也回_顺序不完整(tmp_path):
    service, _vault = _service(tmp_path)

    with pytest.raises(CanvasTagRequestRejectedError):
        service.reorder_tags([], revision=0)


def test_排序带一个不认识的_id_回_顺序不完整(tmp_path):
    service, _vault = _service(tmp_path)
    ids = [*_ids(service.get_registry())[:-1], "keyword:zzz"]

    with pytest.raises(CanvasTagRequestRejectedError):
        service.reorder_tags(ids, revision=0)


def test_排序_修订号对不上回冲突(tmp_path):
    service, _vault = _service(tmp_path)
    _create(service, "A")

    with pytest.raises(CanvasTagRevisionConflictError) as caught:
        service.reorder_tags(_ids(service.get_registry()), revision=0)

    assert caught.value.revision == 1


def test_排序被拒之后盘上的名册没动(tmp_path):
    service, _vault = _service(tmp_path)
    before = service.get_registry()

    with pytest.raises(CanvasTagRequestRejectedError):
        service.reorder_tags([], revision=0)

    assert _service(tmp_path)[0].get_registry() == before


# ── 落盘：一次改动 = 一次整份替换 ──────────────────────────────────


def test_落盘失败要把内存中的名册撤回去(tmp_path, monkeypatch):
    """落库失败 ⇒ 名册一格没动。

    "落库"那个口是**公开写口** `Vault.commit_changes`（`set_canvas_tags`
    转发给它），monkeypatch 打在它上面，钉的是同一条不变量：
    失败的写不许留下半截状态。
    """
    service, vault = _service(tmp_path)
    service.get_registry()

    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("盘写不进去")

    monkeypatch.setattr(vault, "commit_changes", boom)
    with pytest.raises(OSError):
        _create(service, "A")

    # 库里的名册还是种子：否则"这一次改动"只活在这个进程里，
    # 下一次读回来又变回去，而调用方已经拿到了 200。
    assert Vault(tmp_path).canvas_tags() == seed_tag_registry()


def test_改标签不会碰资产行(tmp_path):
    service, vault = _service(tmp_path)
    asset = vault.create_text_asset("正文", "笔记")

    _create(service, "A")

    assert vault.get(asset["id"])["path"] == "笔记.md"


def test_改标签不写多余的文件(tmp_path):
    """一次标签改动只在工作区里留下一处东西：索引所在的 `.stardust/`。

    索引是 `<ws>/.stardust/index.sqlite`，断言是"工作区根只有 `.stardust`
    这一项"——索引长在自己的目录里，遍历工作区时不会被当成孤儿（D1 的"走查把索引当孤儿"由此从根上消失）。
    """
    service, _vault = _service(tmp_path)

    _create(service, "A")

    assert [path.name for path in tmp_path.iterdir()] == [".stardust"]
    assert (tmp_path / ".stardust" / "index.sqlite").is_file()


def test_名册的键序稳定_便于逐字节比对(tmp_path):
    """名册落库那一段 JSON 文本的**键序**稳定。

    Why 这条性质承重：列里存的就是 `json.dumps(registry)` 的文本，
    `json.loads` 读回来的键序 = 文本里的键序 ⇒ 按字节比对的断言钉得住。
    """
    service, _vault = _service(tmp_path)
    _create(service, "A")

    stored = Vault(tmp_path).canvas_tags()

    assert list(stored) == ["version", "revision", "orderMode", "tags"]
    assert list(stored["tags"][0]) == [
        "id",
        "kind",
        "color",
        "legacyNameKey",
    ]


def test_预置色标签在整轮改动中一个不少(tmp_path):
    service, _vault = _service(tmp_path)
    _create(service, "A")
    service.update_tag(_preset_id("red"), revision=1, name="主角")
    service.reorder_tags(_ids(service.get_registry())[::-1], revision=2)

    final = service.get_registry()

    assert {tag["id"] for tag in final["tags"]} >= {
        tag["id"] for tag in preset_color_tags()
    }


# ── 归属：哪些资产打了这个标签（`tagged_asset_ids`）────────────────


def _tagged_assets(vault: Vault, tag_ids: list[str]) -> tuple[dict, dict, dict]:
    """三行资产：一行打全部给定标签、一行只打第一个、一行没打。

    `tag_ids` 必须是**名册里真实存在**的 id：归属指向一个不存在的标签，读的时候
    查不出东西，而 `tagged_asset_ids` 会先因为"这个标签是谁"回答不了而 404。
    """
    both = vault.create_text_asset("一", "both", metadata={"tagIds": list(tag_ids)})
    one = vault.create_text_asset("二", "one", metadata={"tagIds": tag_ids[:1]})
    none = vault.create_text_asset("三", "none", metadata={"prompt": "没有标签"})
    return both, one, none


def test_按标签查资产_回打了这个标签的行(tmp_path):
    service, vault = _service(tmp_path)
    first = _create(service, "A").tag
    second = _create(service, "B", revision=1).tag
    both, _one, _none = _tagged_assets(vault, [first["id"], second["id"]])

    assert service.tagged_asset_ids(second["id"]) == [both["id"]]
    assert service.tagged_asset_ids(_preset_id("red")) == []


def test_按标签查资产_不存在的标签回_not_found(tmp_path):
    # `tagged_asset_ids` 第一件事就是确认标签存在——所以
    # `impact` 与 `delete` 在"这个标签是谁"这一格上都是 404，不是空结果。
    service, _vault = _service(tmp_path)

    with pytest.raises(CanvasTagNotFoundError):
        service.tagged_asset_ids("keyword:zzz")


def test_按标签查资产_名册不存在时先种子化再回_not_found(tmp_path):
    # `tagged_asset_ids` 走的是 `get_registry()`（会种子化），**不是** `read_registry`
    # ——所以这一格不是 500。
    service, _vault = _service(tmp_path)

    with pytest.raises(CanvasTagNotFoundError):
        service.tagged_asset_ids("keyword:zzz")

    assert service.get_registry()["revision"] == 0


# ── 删标签（`delete_tag`）───────────────────────────────────────


def test_删标签_名册里少一条且修订号加一(tmp_path):
    service, vault = _service(tmp_path)
    created = _create(service, "A").tag
    _tagged_assets(vault, [created["id"]])

    deletion = service.delete_tag(created["id"], revision=1)

    assert created["id"] not in _ids(deletion.registry)
    assert deletion.registry["revision"] == 2
    assert len(deletion.registry["tags"]) == 7


def test_删标签_把归属从每一行上剥掉(tmp_path):
    service, vault = _service(tmp_path)
    created = _create(service, "A").tag
    keep = _create(service, "B", revision=1).tag
    both = vault.create_text_asset(
        "一", "both", metadata={"tagIds": [created["id"], keep["id"]]}
    )
    one = vault.create_text_asset("二", "one", metadata={"tagIds": [created["id"]]})

    service.delete_tag(created["id"], revision=2)

    assert vault.get(both["id"])["metadata"] == {"tagIds": [keep["id"]]}
    # 剥完一个不剩时**把键删掉**，
    # 不是留一个空数组——留空数组意味着"这条打过标签、但一个都不剩"。
    assert vault.get(one["id"])["metadata"] == {}


def test_删标签_回执里是被剥过的那一份_tagIds(tmp_path):
    service, vault = _service(tmp_path)
    created = _create(service, "A").tag
    both = vault.create_text_asset(
        "一", "both", metadata={"tagIds": [created["id"], "keyword:other"]}
    )
    one = vault.create_text_asset("二", "one", metadata={"tagIds": [created["id"]]})

    deletion = service.delete_tag(created["id"], revision=1)

    assert deletion.updated_assets == [
        {"id": both["id"], "tagIds": ["keyword:other"]},
        {"id": one["id"], "tagIds": []},
    ]
    assert deletion.affected_asset_ids == [both["id"], one["id"]]


def test_删标签_没打这个标签的行一个字节都不动(tmp_path):
    service, vault = _service(tmp_path)
    created = _create(service, "A").tag
    none = vault.create_text_asset("三", "none", metadata={"tagIds": ["keyword:other"]})

    service.delete_tag(created["id"], revision=1)

    assert vault.get(none["id"])["metadata"] == {"tagIds": ["keyword:other"]}


def test_删标签_一个资产都没打也能删(tmp_path):
    service, _vault = _service(tmp_path)
    created = _create(service, "A").tag

    deletion = service.delete_tag(created["id"], revision=1)

    assert deletion.updated_assets == []
    assert deletion.affected_asset_ids == []
    assert len(deletion.registry["tags"]) == 7


def test_删标签_颜色标签回_400_那句原话(tmp_path):
    service, _vault = _service(tmp_path)

    with pytest.raises(CanvasTagRequestRejectedError) as caught:
        service.delete_tag(_preset_id("red"), revision=0)

    assert caught.value.code == "CANVAS_TAG_COLOR_NOT_DELETABLE"
    assert str(caught.value) == CANVAS_COLOR_LABEL_IMMUTABLE_MESSAGE


def test_删标签_颜色标签也先过修订号那一关(tmp_path):
    # 守卫顺序：修订号判据在颜色判据**之前**。
    # 反过来的话，"用一个过期修订号删颜色标签"会回 400 而不是 409，
    # 而客户端该做的是先刷新。
    service, _vault = _service(tmp_path)
    _create(service, "A")

    with pytest.raises(CanvasTagRevisionConflictError):
        service.delete_tag(_preset_id("red"), revision=0)


def test_删标签_不存在的_id_回_not_found(tmp_path):
    service, _vault = _service(tmp_path)

    with pytest.raises(CanvasTagNotFoundError) as caught:
        service.delete_tag("keyword:zzz", revision=0)

    assert caught.value.tag_id == "keyword:zzz"


def test_删标签_修订号对不上回冲突_且什么都不写(tmp_path):
    service, vault = _service(tmp_path)
    created = _create(service, "A").tag
    one = vault.create_text_asset("一", "one", metadata={"tagIds": [created["id"]]})

    with pytest.raises(CanvasTagRevisionConflictError) as caught:
        service.delete_tag(created["id"], revision=0)

    assert caught.value.revision == 1
    assert vault.get(one["id"])["metadata"] == {"tagIds": [created["id"]]}
    assert created["id"] in _ids(_service(tmp_path)[0].get_registry())


def test_删标签_名册与资产行只落一次盘(tmp_path, monkeypatch):
    # **A 结论的全部意义**：这两半必须是同一个 SQLite 事务。
    # 拆成两个文件的实现付的是"删了标签、行还留着悬空引用"。
    # 观测口是**公开写口 `commit_changes`**——一次 `commit_changes` 调用 =
    # 一个 SQL 事务罩两半，读数仍是 `[1]`。
    service, vault = _service(tmp_path)
    created = _create(service, "A").tag
    _tagged_assets(vault, [created["id"]])
    writes: list[int] = []
    real_commit = vault.commit_changes

    def counting_commit(rows: Any, canvas_tags: Any) -> None:
        writes.append(1)
        real_commit(rows, canvas_tags)

    monkeypatch.setattr(vault, "commit_changes", counting_commit)
    service.delete_tag(created["id"], revision=1)

    assert writes == [1]


def test_删标签_落盘失败时名册与行一起撤回去(tmp_path, monkeypatch):
    service, vault = _service(tmp_path)
    created = _create(service, "A").tag
    both, one, _none = _tagged_assets(vault, [created["id"]])
    before_both = vault.get(both["id"])["metadata"]
    before_one = vault.get(one["id"])["metadata"]

    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("盘写不进去")

    monkeypatch.setattr(vault, "commit_changes", boom)
    with pytest.raises(OSError):
        service.delete_tag(created["id"], revision=1)

    assert vault.get(both["id"])["metadata"] == before_both
    assert vault.get(one["id"])["metadata"] == before_one
    assert created["id"] in _ids(vault.canvas_tags())


def test_删标签_之后换一个实例读得到_两半都落盘了(tmp_path):
    service, vault = _service(tmp_path)
    created = _create(service, "A").tag
    one = vault.create_text_asset("二", "one", metadata={"tagIds": [created["id"]]})

    service.delete_tag(created["id"], revision=1)

    fresh = _service(tmp_path)[0]
    assert created["id"] not in _ids(fresh.get_registry())
    assert _service(tmp_path)[1].get(one["id"])["metadata"] == {}


def test_删标签不动别的标签的归属(tmp_path):
    service, vault = _service(tmp_path)
    first = _create(service, "A").tag
    second = _create(service, "B", revision=1).tag
    row = vault.create_text_asset(
        "一", "one", metadata={"tagIds": [first["id"], second["id"]]}
    )

    service.delete_tag(first["id"], revision=2)

    assert vault.get(row["id"])["metadata"] == {"tagIds": [second["id"]]}
    assert second["id"] in _ids(service.get_registry())
