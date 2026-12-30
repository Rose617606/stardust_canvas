"""`media-node`：把一行已入 vault 的资产投影成画布节点。

这一块有一格**只看名字绝对看不出来**：

    `positions` 的键是**写死的 `workflow`**（`src/canvas/media_node.py` 的
    `build_media_node` 里那个 `positions` 字面量），不是 `canvas.mode`。

画布当前是 `freeform` 时，新节点也只拿到一个 `workflow` 键——按当前模式读坐标的
一侧会读不到这个节点。这是既定的键选择，不是漏写。用例
`test_落位键写死_workflow_而不是画布当前模式` 把它钉住。

另外三格是"看着像同一个判据、其实各是一条真实取值"的：

| 判据 | 用在 | 混用的后果 |
|---|---|---|
| 真值 | `position` 有没有给 | 把 `{}` 当成没给（JS 里对象永远为真） |
| `!= null` | 尺寸能不能算出来 | 节点上多一个 `"size": null` 的键 |
| 真值 | 画布上有没有同资产的 origin | 该降级成克隆的节点变成第二个 origin |

本文件只测纯函数。服务方法与路由各自在 `test_service.py` 与
`tests/server/test_read_routes.py`。
"""

import logging
from typing import Any

import pytest

from canvas.errors import ProjectAssetAnchorUnavailableError
from canvas.media_node import (
    MediaNodeDeps,
    add_derivation_edges,
    add_node,
    build_media_node,
    ensure_derivation_edges,
    is_project_asset_anchor_path,
    normalize_source_node_ids,
    resolve_placement_lookup_path,
    to_posix_relative,
)
from canvas.models import CanvasFile, CanvasNode

# ── 夹具 ─────────────────────────────────────────────────────────


def _asset(**overrides: Any) -> dict[str, Any]:
    """一行 vault 资产。字段名是 `src/canvas/media_node.py` 的 `build_media_node` 与
    `src/canvas/asset_projection.py` 的 `build_asset_node_data` 读的那几个。"""
    asset: dict[str, Any] = {
        "id": "asset-1",
        "type": "image",
        "name": "一张图",
        "path": "media/one.png",
        "metadata": {"width": 1024, "height": 768},
    }
    asset.update(overrides)
    return asset


def _canvas(nodes: list[CanvasNode] | None = None, mode: str = "freeform") -> CanvasFile:
    return {
        "version": 1,
        "mode": mode,  # type: ignore[typeddict-item]
        "nodes": nodes or [],
        "edges": [],
    }


# ── to_posix_relative（src/canvas/media_node.py）──────────────────


def test_已经是相对路径时只把反斜杠换成斜杠():
    assert to_posix_relative("D:/ws", "media\\one.png") == "media/one.png"


def test_绝对路径先相对化再换斜杠():
    out = to_posix_relative("D:/ws", "D:/ws/media/one.png")
    assert out == "media/one.png"


def test_已经是的_posix_相对路径幂等():
    assert to_posix_relative("D:/ws", "media/one.png") == "media/one.png"


# ── 项目资产锚点：能认出来，但物化那条路本仓库没有 ────────────────


def test_锚点路径认得出_普通路径认不出():
    assert is_project_asset_anchor_path(".stardust/project-assets/a.png")
    # 单代：其它内部目录不再被识别为锚点。
    assert not is_project_asset_anchor_path(".old-internal/project-assets/a.png")
    assert not is_project_asset_anchor_path("media/one.png")


def test_锚点目录自身与绝对路径都不算锚点():
    # 锚点目录自身与绝对路径各自排除一格
    # （`src/canvas/media_node.py` 的 `is_project_asset_anchor_path`）。
    assert not is_project_asset_anchor_path(".stardust/project-assets")
    assert not is_project_asset_anchor_path("/.stardust/project-assets/a.png")


def test_非锚点路径原样通过():
    assert resolve_placement_lookup_path("media/one.png") == "media/one.png"


def test_锚点路径明确报错_不猜():
    """锚点要**物化成工作区快照**才谈得上摆放（见 `src/canvas/media_node.py` 的
    `resolve_placement_lookup_path`），那套东西本仓库没有。

    Why 不许放行：放行的话它会落到 vault 里查不到，调用方拿到的是 404
    「这个资产没入过库」——一个**指错方向**的诊断。
    """
    with pytest.raises(ProjectAssetAnchorUnavailableError) as raised:
        resolve_placement_lookup_path(".stardust/project-assets/a.png")
    assert raised.value.path == ".stardust/project-assets/a.png"


def test_锚点报错不是静默的_日志里有原始文本(caplog: pytest.LogCaptureFixture):
    with caplog.at_level(logging.ERROR, logger="canvas.media_node"):
        with pytest.raises(ProjectAssetAnchorUnavailableError):
            resolve_placement_lookup_path(".stardust/project-assets/a.png")
    assert ".stardust/project-assets/a.png" in caplog.text


# ── normalize_source_node_ids（src/canvas/media_node.py）──────────


def test_来源缺席回_None():
    assert normalize_source_node_ids(None) is None


def test_空表也回_None_不是空表():
    # 判长度而不是判真假：空数组**不是**"一串空源节点"，是"没有源节点"。
    assert normalize_source_node_ids([]) is None


def test_单个_id_包成一格表():
    assert normalize_source_node_ids("n1") == ["n1"]


def test_一串_id_原样使用():
    assert normalize_source_node_ids(["n1", "n2"]) == ["n1", "n2"]


# ── add_node（src/canvas/media_node.py）───────────────────────────


def test_加节点追加到表尾():
    node: CanvasNode = {"id": "n1", "type": "image", "positions": {}}
    out = add_node(_canvas(), node)
    assert out["nodes"] == [node]


def test_同_id_已经在了就不重复加():
    node: CanvasNode = {"id": "n1", "type": "image", "positions": {}}
    canvas = _canvas([node])
    assert add_node(canvas, node)["nodes"] == [node]


# ── add_derivation_edges（src/canvas/media_node.py）────────────────


def _nodes_with_ids(*ids: str) -> list[CanvasNode]:
    return [{"id": node_id, "type": "image", "positions": {}} for node_id in ids]


def test_派生边的_id_由两个端点推出来():
    out = add_derivation_edges(_canvas(_nodes_with_ids("s", "t")), "t", ["s"], time="T")
    assert out["addedEdges"] == [
        {
            "id": "s->t",
            "source": "s",
            "target": "t",
            "type": "derivation",
            "data": {"time": "T"},
        }
    ]
    assert out["canvas"]["edges"] == out["addedEdges"]


def test_派生边跳过_指向自己():
    out = add_derivation_edges(_canvas(_nodes_with_ids("t")), "t", ["t"], time="T")
    assert out["addedEdges"] == []


def test_派生边跳过_画布上不存在的来源():
    out = add_derivation_edges(_canvas(_nodes_with_ids("t")), "t", ["没有这个"], time="T")
    assert out["addedEdges"] == []


def test_派生边跳过重复来源_同一端点对只加一条():
    out = add_derivation_edges(
        _canvas(_nodes_with_ids("s", "t")), "t", ["s", "s"], time="T"
    )
    assert len(out["addedEdges"]) == 1


def test_已有同_id_的边就不再补():
    canvas = _canvas(_nodes_with_ids("s", "t"))
    canvas["edges"] = [{"id": "s->t", "source": "s", "target": "t", "type": "derivation"}]
    out = add_derivation_edges(canvas, "t", ["s"], time="T")
    assert out["addedEdges"] == []
    assert len(out["canvas"]["edges"]) == 1


def test_一条都没加时原样回同一份画布():
    """一条边都没加时**回的是同一份画布对象引用**，不是一份拷贝
    （`src/canvas/media_node.py` 的 `add_derivation_edges`）。调用方拿它判"这次动没动画布"。"""
    canvas = _canvas(_nodes_with_ids("t"))
    out = add_derivation_edges(canvas, "t", [], time="T")
    assert out["canvas"] is canvas


def test_来源缺席或空表_边一条不加():
    canvas = _canvas(_nodes_with_ids("t"))
    assert add_derivation_edges(canvas, "t", None, time="T")["addedEdges"] == []
    assert add_derivation_edges(canvas, "t", [], time="T")["addedEdges"] == []


# ── ensure_derivation_edges（src/canvas/media_node.py）─────────────


def test_补边入口先归一来源_空表等于没有():
    canvas = _canvas(_nodes_with_ids("s", "t"))
    assert ensure_derivation_edges(canvas, [], "t", time="T")["addedEdges"] == []
    assert ensure_derivation_edges(canvas, None, "t", time="T")["addedEdges"] == []


def test_补边入口对单个_id_也认():
    canvas = _canvas(_nodes_with_ids("s", "t"))
    out = ensure_derivation_edges(canvas, "s", "t", time="T")
    assert [edge["id"] for edge in out["addedEdges"]] == ["s->t"]


# ── build_media_node：添加节点入口的正式分支（src/canvas/media_node.py）────


def test_节点键的次序与契约表一致():
    """节点键的次序是 id / type / positions / size / assetId / data
    （`src/canvas/media_node.py` 的 `build_media_node`）。键次序进的是画布文件的
    **字节**，不是纯风格问题。"""
    out = build_media_node(_canvas(), _asset(), node_id="n1")
    assert list(out["node"].keys()) == ["id", "type", "positions", "size", "assetId", "data"]


def test_资产行投影进_data_名字与路径无条件写入():
    out = build_media_node(_canvas(), _asset(), node_id="n1")
    assert out["node"]["data"] == {
        "name": "一张图",
        "path": "media/one.png",
        "width": 1024,
        "height": 768,
    }


def test_节点类型由资产类型映射():
    for asset_type in ("image", "video", "audio"):
        out = build_media_node(_canvas(), _asset(type=asset_type), node_id="n1")
        assert out["node"]["type"] == asset_type


def test_落位键写死_workflow_而不是画布当前模式():
    """落位键写死为 `workflow`（`src/canvas/media_node.py` 的 `build_media_node`
    里那个 `positions` 字面量）。

    Why 单独一条：这一格**没有**读 `canvas.mode`。画布是 freeform 时新节点也只带
    `workflow` 键——按当前模式读坐标的一侧会读不到这个节点。这是既定行为，不"修"。
    """
    out = build_media_node(_canvas(mode="freeform"), _asset(), node_id="n1")
    assert list(out["node"]["positions"].keys()) == ["workflow"]


def test_给了_position_就原样用它():
    out = build_media_node(
        _canvas(), _asset(), {"x": 12, "y": 34}, node_id="n1"
    )
    assert out["node"]["positions"] == {"workflow": {"x": 12, "y": 34}}


def test_没给_position_时落在画布空位上():
    out = build_media_node(_canvas(), _asset(), node_id="n1")
    assert out["node"]["positions"] == {"workflow": {"x": 0, "y": 0}}


def test_尺寸按原始宽高等比缩放():
    out = build_media_node(_canvas(), _asset(), node_id="n1")
    assert out["node"]["size"] == {"width": 350, "height": 263}


def test_拿不到尺寸时节点上根本没有_size_这个键():
    """宽高不可用时 `src/canvas/node_size.py` 的 `compute_node_size` 回 `None`，
    节点上**不写这个键**。写成 `size: None` 会往画布文件里写一个 `null`，
    而第一道闸/渲染端眼里"缺字段"与"值为 null"是两回事。"""
    asset = _asset(metadata={})
    out = build_media_node(_canvas(), asset, node_id="n1")
    assert "size" not in out["node"]
    assert list(out["node"].keys()) == ["id", "type", "positions", "assetId", "data"]


def test_画布上已有同资产的_origin_时新节点降级成克隆节点():
    """`src/canvas/media_node.py` 的 `primary_node_id` 回答的是"有没有主身份"——
    它用的 `src/canvas/protocol.py` 的 `build_asset_index` **跳过克隆节点**，所以这一格
    只在"已经有 origin"时为真。"""
    origin: CanvasNode = {
        "id": "origin",
        "type": "image",
        "positions": {},
        "assetId": "asset-1",
    }
    out = build_media_node(_canvas([origin]), _asset(), node_id="n2")
    assert out["node"]["meta"] == {"cloneOf": "origin"}


def test_画布上只有克隆节点时不算已经有_origin_再摆一张是新的_origin():
    """`src/canvas/protocol.py` 的 `build_asset_index` **跳过克隆节点**——所以"画布上
    有同资产的节点"与"画布上有同资产的 origin"是两句话。

    Why 单独一条：`src/canvas/placeholder_lifecycle.py` 的
    `_resolve_canonical_reference_node_id` 认"孤零零一个克隆节点"是可以用的引用锚，
    而这里的 `primary_node_id` 要的是"画布上有没有主身份"。**两处判据不同，不要
    互相套用**。
    """
    clone: CanvasNode = {
        "id": "clone",
        "type": "image",
        "positions": {},
        "assetId": "asset-1",
        "meta": {"cloneOf": "origin"},
    }
    out = build_media_node(_canvas([clone]), _asset(), node_id="n2")
    assert "meta" not in out["node"]


def test_新资产头上没有克隆节点标记():
    out = build_media_node(_canvas(), _asset(), node_id="n1")
    assert "meta" not in out["node"]


def test_画布上有一行坏_assetId_时只跳过那一行(caplog: pytest.LogCaptureFixture):
    """磁盘上的画布可能被手改坏：`assetId` 写成对象时，`src/canvas/protocol.py` 的
    `build_asset_index` 那个**字典索引**会当场 `TypeError`（键不可哈希）。

    `src/canvas/media_node.py` 的 `primary_node_id` 这一格**不抛**——撞上坏行时只用
    读得出字符串 `assetId` 的行重算一次：坏行匹配不上，**其余行照常参与索引**。
    所以兜底必须"只跳过坏行"，而不是"整次索引作废"：后者的代价是这张卡悄悄落成
    origin，而画布上明明躺着一个真 origin。
    """
    broken: CanvasNode = {
        "id": "broken",
        "type": "image",
        "positions": {},
        "assetId": {"不是一个字符串": True},  # type: ignore[typeddict-item]
    }
    origin: CanvasNode = {
        "id": "origin",
        "type": "image",
        "positions": {},
        "assetId": "asset-1",
    }
    with caplog.at_level(logging.WARNING, logger="canvas.media_node"):
        out = build_media_node(_canvas([broken, origin]), _asset(), node_id="n2")

    assert out["node"]["meta"] == {"cloneOf": "origin"}, "坏行把好行的去重一起废掉了"
    assert "non-string assetId" in caplog.text


def test_坏_assetId_的行不参与索引但也不报错(caplog: pytest.LogCaptureFixture):
    """没有好行时，坏行给不出主节点——但也不该抛。"""
    from canvas.media_node import primary_node_id

    broken: CanvasNode = {
        "id": "broken",
        "type": "image",
        "positions": {},
        "assetId": ["坏形状"],  # type: ignore[typeddict-item]
    }
    with caplog.at_level(logging.WARNING, logger="canvas.media_node"):
        assert primary_node_id(_canvas([broken]), "asset-1") is None


def test_新节点进了画布_派生边也一并落进边表():
    source: CanvasNode = {"id": "s", "type": "image", "positions": {}}
    out = build_media_node(
        _canvas([source]), _asset(), None, ["s"], node_id="n1", time="T"
    )
    assert [node["id"] for node in out["canvas"]["nodes"]] == ["s", "n1"]
    assert [edge["id"] for edge in out["canvas"]["edges"]] == ["s->n1"]
    assert out["addedEdges"] == out["canvas"]["edges"]


def test_有来源时落在来源右侧_而不是画布原点():
    source: CanvasNode = {
        "id": "s",
        "type": "image",
        "positions": {"freeform": {"x": 0, "y": 0}},
        "size": {"width": 350, "height": 350},
    }
    out = build_media_node(_canvas([source]), _asset(), None, ["s"], node_id="n1")
    position = out["node"]["positions"]["workflow"]
    assert position["x"] > 0, "有来源却落回了原点"


def test_来源全是画布上没有的_id_时退回找空位():
    """`src/canvas/media_node.py` 的 `_resolve_position` 先筛掉画布上没有的源节点——
    筛完为空就**不**去算派生落位，直接找空位（`src/canvas/incremental_layout.py` 的
    `find_free_position`）。少了这一筛，几何引擎会因为"一个可用源节点都没有"回空，
    结果一样；差别在**有没有白跑一次**几何引擎，以及它内部会不会抛。"""
    out = build_media_node(_canvas(), _asset(), None, ["没有这个"], node_id="n1")
    assert out["node"]["positions"] == {"workflow": {"x": 0, "y": 0}}


def test_找空位扫的是画布当前模式_而落位键写的是_workflow():
    """两处口径**不一样**：找空位读 `canvas.mode`（`src/canvas/media_node.py` 的
    `_resolve_position`），落位键写 `workflow`（同一文件 `build_media_node` 里那个
    `positions` 字面量）。

    画布是 freeform 时后果很具体：**找空位那一步读的是 freeform 那份坐标，写下来的却是挂在
    `workflow` 下的坐标**。于是"找空位"这一步看得见画布上的邻居（避开了它），
    而渲染端在 freeform 视图里读这个新节点会读不到坐标。这是既定的两处口径，不是漏写。
    """
    occupied: CanvasNode = {
        "id": "occupied",
        "type": "image",
        "positions": {"freeform": {"x": 0, "y": 0}},
        "size": {"width": 350, "height": 350},
    }
    out = build_media_node(_canvas([occupied], mode="freeform"), _asset(), node_id="n1")
    # 避开邻居了（350 + 100），说明找空位真的读到了 freeform 那份坐标。
    assert out["node"]["positions"] == {"workflow": {"x": 450, "y": 0}}


def test_画布是_workflow_时扫描与落位两处口径一致():
    occupied: CanvasNode = {
        "id": "occupied",
        "type": "image",
        "positions": {"workflow": {"x": 0, "y": 0}},
        "size": {"width": 350, "height": 350},
    }
    out = build_media_node(_canvas([occupied], mode="workflow"), _asset(), node_id="n1")
    assert out["node"]["positions"] == {"workflow": {"x": 450, "y": 0}}


# ── build_media_node 的另外两格：replace_node_id / target_node_id ──
#
# 这两格**只有 `add-node` 传得到**（该路由把 `replaceNodeId` 与 `targetNodeId`
# 一起交给添加节点入口）：
#
# - `replace_node_id`：占位符**原地填充**（`src/canvas/media_node.py` 的
#   `fill_placeholder_node`）——同 id、同位置，只把 type / assetId / size / data
#   换掉，并**摘掉 `isEmpty`**；目标找不到时**不返回**，落到下面追加一个新节点
#   （那条 `[canvas-placeholder]` warning）。
# - `target_node_id`：新节点建完之后**再补一条 `newNode → target_node_id`** 的派生边
#   （`src/canvas/media_node.py` 的 `add_derivation_edges`）。方向别弄反：第二个参数
#   是**目标**。
#
# ⚠️ 原地填充那一支**在补源节点边之前就 return 了**——所以它既不加
# `source_node_ids` 的边，也不看 `target_node_id`。不"补全"。


def _placeholder(**overrides: Any) -> CanvasNode:
    """一张还没填内容的占位卡（生成中那种）。"""
    node: dict[str, Any] = {
        "id": "ph-1",
        "type": "video",
        "positions": {"freeform": {"x": 100.0, "y": 200.0}},
        "size": {"width": 350, "height": 350},
        "data": {"status": "queued"},
        "isEmpty": True,
    }
    node.update(overrides)
    return node  # type: ignore[return-value]


def test_原地填充_同_id_同位置_只换内容():
    """**原地替换**，不是追加（`src/canvas/media_node.py` 的 `fill_placeholder_node`）。

    位置保持不变：占位符摆在哪，填好的内容就出现在哪（渲染端因此不用重挂
    节点，没有 spinner→内容的闪烁）。
    """
    canvas = _canvas([_placeholder()])

    out = build_media_node(canvas, _asset(), replace_node_id="ph-1")

    assert out["node"]["id"] == "ph-1"
    assert out["node"]["positions"] == {"freeform": {"x": 100.0, "y": 200.0}}
    assert out["node"]["type"] == "image"
    assert out["node"]["assetId"] == "asset-1"
    assert out["node"]["data"] == {
        "name": "一张图",
        "path": "media/one.png",
        "width": 1024,
        "height": 768,
    }
    assert out["node"]["size"] == {"width": 350, "height": 263}
    assert out["canvas"]["nodes"] == [out["node"]]
    assert out["addedEdges"] == []


def test_原地填充_把_isEmpty_摘掉():
    """**无论真假都摘掉 `isEmpty`**（`src/canvas/media_node.py` 的
    `fill_placeholder_node`）。

    Why 必须摘：`isEmpty` 是"这张卡还是空的"的标记，渲染端拿它决定显示占位符还是
    内容。填好了还留着它，这张卡就永远是占位符的样子。
    """
    canvas = _canvas([_placeholder()])

    out = build_media_node(canvas, _asset(), replace_node_id="ph-1")

    assert "isEmpty" not in out["node"]


def test_原地填充_目标本来就没有_isEmpty_键时也不凭空加一个():
    without_flag: CanvasNode = {
        "id": "ph-1",
        "type": "video",
        "positions": {"freeform": {"x": 1.0, "y": 2.0}},
    }
    canvas = _canvas([without_flag])

    out = build_media_node(canvas, _asset(), replace_node_id="ph-1")

    assert "isEmpty" not in out["node"]
    # 目标没有 `size` / `data` 两个键，于是它们**按赋值次序追加在表尾**
    # （JS 的对象展开对已存在的键只覆盖、对没有的键才追加）。
    assert list(out["node"].keys()) == [
        "id",
        "type",
        "positions",
        "assetId",
        "size",
        "data",
    ]


def test_原地填充_目标自己的其它键与次序原样留着():
    """展开目标节点时**只覆盖同名键、不改键的位置**
    （`src/canvas/media_node.py` 的 `fill_placeholder_node`）：目标上已有的键留在
    原来的次序上，新键才追加在表尾。次序进的是画布文件的字节，所以别按"新节点字面量"
    的次序重排。
    """
    canvas = _canvas([_placeholder(parentId="group-1", meta={"hidden": True})])

    out = build_media_node(canvas, _asset(), replace_node_id="ph-1")

    assert list(out["node"].keys()) == [
        "id",
        "type",
        "positions",
        "size",
        "data",
        "parentId",
        "meta",
        "assetId",
    ]
    assert out["node"]["parentId"] == "group-1"
    assert out["node"]["meta"] == {"hidden": True}


def test_原地填充_不写_cloneOf_沿用目标自己的_meta():
    """这一支**没有** `primary_node_id` 那一段——克隆节点标记是追加分支的事。
    目标自己带的 `meta` 跟着展开走，不被覆盖。"""
    canvas = _canvas([_placeholder(meta={"cloneOf": "origin-1"})])

    out = build_media_node(canvas, _asset(), replace_node_id="ph-1")

    assert out["node"]["meta"] == {"cloneOf": "origin-1"}


def test_原地填充_算不出尺寸时_旧的_size_键被摘掉():
    """算不出来时 `src/canvas/media_node.py` 的 `fill_placeholder_node` 会把旧的
    `size` 键摘掉——也就是说**目标原来那个尺寸被抹掉**，不是留着。

    写成 `size: None` 会往画布文件里写一个 `null`：字段缺失与值为 null 在这套
    模型里是两回事（与 `test_拿不到尺寸时节点上根本没有_size_这个键` 同一条判据）。
    """
    canvas = _canvas([_placeholder()])

    out = build_media_node(canvas, _asset(metadata={}), replace_node_id="ph-1")

    assert "size" not in out["node"]


def test_原地填充_位置参数被忽略_坐标还是目标原来的():
    """`position` 在这一支**完全用不上**（它只在新增节点那个分支里被读，
    `src/canvas/media_node.py` 的 `build_media_node`）。调用方给不给 position，
    填充后的坐标都不动。"""
    canvas = _canvas([_placeholder()])

    out = build_media_node(
        canvas, _asset(), {"x": 999, "y": 999}, replace_node_id="ph-1"
    )

    assert out["node"]["positions"] == {"freeform": {"x": 100.0, "y": 200.0}}


def test_原地填充这一支不补来源边():
    """原地填充分支在 `add_derivation_edges` **之前**就返回了
    （`src/canvas/media_node.py` 的 `build_media_node`）。给占位符填内容时顺手接
    一条源节点边听着合理，但这一支不接。"""
    canvas = _canvas([_placeholder()])

    out = build_media_node(
        canvas, _asset(), source_node_ids=["ph-1"], replace_node_id="ph-1"
    )

    assert out["canvas"]["edges"] == []


def test_原地填充_目标不在画布上时退回追加一个新节点(
    caplog: pytest.LogCaptureFixture,
):
    """目标找不到时**不返回**，掉出去建一个新节点（`src/canvas/media_node.py` 的
    `build_media_node` 与 `fill_placeholder_node`）。

    现实触发条件是"读到画布"与"填充时重读画布"之间目标被别人删了。后果是同一个
    资产在画布上多出一张——处置是**留一条 warning 然后照常追加**，不是报错。
    """
    canvas = _canvas()

    with caplog.at_level(logging.WARNING):
        out = build_media_node(canvas, _asset(), replace_node_id="ph-1")

    assert len(out["canvas"]["nodes"]) == 1
    assert out["canvas"]["nodes"][0]["id"] != "ph-1"
    assert "[canvas-placeholder]" in caplog.text
    assert "id=ph-1" in caplog.text
    assert "assetId=asset-1" in caplog.text
    assert "appending a NEW node instead" in caplog.text


def test_原地填充_目标id_是空串等于没给():
    """空串走**真值**判断——空串在 JS 里为假，等于没给。

    `src/server/app.py` 的 `ADD_NODE_OPTIONAL_ID_FIELDS` 只做可选的字符串校验，
    **没有非空约束**，所以空串是合法入参、会一路走到这里。
    """
    canvas = _canvas([_placeholder()])

    out = build_media_node(canvas, _asset(), replace_node_id="")

    assert len(out["canvas"]["nodes"]) == 2
    assert out["canvas"]["nodes"][1]["id"] != "ph-1"


def test_目标节点_补一条新节点指向目标的边():
    """补边时第二个参数是**目标**，第三个是源节点列表——所以边是
    `newNode → target_node_id`（`src/canvas/media_node.py` 的 `add_derivation_edges`）。

    「参考图跟着视频卡走」那类调用就是靠这一条把新拖进来的资产挂到目标节点上。
    """
    target: CanvasNode = {
        "id": "video-1",
        "type": "video",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
    }
    canvas = _canvas([target])

    out = build_media_node(canvas, _asset(), target_node_id="video-1", node_id="n-new")

    assert [edge["id"] for edge in out["canvas"]["edges"]] == ["n-new->video-1"]
    assert out["canvas"]["edges"][0]["source"] == "n-new"
    assert out["canvas"]["edges"][0]["target"] == "video-1"
    assert out["canvas"]["edges"][0]["type"] == "derivation"
    assert out["addedEdges"] == out["canvas"]["edges"]


def test_目标节点不在画布上时不补边():
    """硬连一条指向不存在节点的边，整份画布就存不回去了（第一道闸的
    dangling-edge）。节点照建，边一条不加。"""
    canvas = _canvas()

    out = build_media_node(canvas, _asset(), target_node_id="ghost", node_id="n-new")

    assert len(out["canvas"]["nodes"]) == 1
    assert out["canvas"]["edges"] == []
    assert out["addedEdges"] == []


def test_目标id_是空串等于没给():
    """空串为假，连查都不查。"""
    target: CanvasNode = {"id": "video-1", "type": "video", "positions": {}}
    canvas = _canvas([target])

    out = build_media_node(canvas, _asset(), target_node_id="", node_id="n-new")

    assert out["canvas"]["edges"] == []


def test_来源边与目标边一起进边表():
    """两条边一起进边表时，**次序**是源节点边在前、目标边在后。"""
    source: CanvasNode = {"id": "src", "type": "image", "positions": {}}
    target: CanvasNode = {"id": "video-1", "type": "video", "positions": {}}
    canvas = _canvas([source, target])

    out = build_media_node(
        canvas,
        _asset(),
        source_node_ids=["src"],
        target_node_id="video-1",
        node_id="n-new",
    )

    assert [edge["id"] for edge in out["canvas"]["edges"]] == [
        "src->n-new",
        "n-new->video-1",
    ]
    assert [edge["id"] for edge in out["addedEdges"]] == [
        "src->n-new",
        "n-new->video-1",
    ]


def test_原地填充与目标边同时给_只走填充那一条():
    """两支同时给时，填充那一支先返回——`target_node_id` 到不了。"""
    canvas = _canvas([_placeholder(), {"id": "video-1", "type": "video", "positions": {}}])

    out = build_media_node(
        canvas, _asset(), replace_node_id="ph-1", target_node_id="video-1"
    )

    assert out["node"]["id"] == "ph-1"
    assert out["canvas"]["edges"] == []


# ── 依赖包：按路径查 / 按 id 查 ──


def test_依赖包默认空_vault_缺席时查不到资产():
    deps = MediaNodeDeps()
    assert deps.get_asset_by_path("media/one.png") is None


def test_依赖包按路径精确查_不做模糊匹配():
    deps = MediaNodeDeps(asset_by_path={"media/one.png": _asset()})
    assert deps.get_asset_by_path("media/one.png") is not None
    assert deps.get_asset_by_path("media/ONE.png") is None
    assert deps.get_asset_by_path("media") is None


def test_依赖包按_id_查_是另一条查询而不是路径那条的别名():
    """`add-node` 走的是按 **id** 查（`src/canvas/media_node.py` 的
    `MediaNodeDeps.get_asset_by_id`）；media-node / file-node 走按路径查
    （同类上的 `get_asset_by_path`）。两条查询在同一个 vault 上，键不一样。"""
    deps = MediaNodeDeps(
        asset_by_path={"media/one.png": _asset()},
        asset_by_id={"asset-1": _asset()},
    )

    assert deps.get_asset_by_id("asset-1") is not None
    assert deps.get_asset_by_id("media/one.png") is None
    assert deps.get_asset_by_path("asset-1") is None


def test_依赖包默认空_id_那边也查不到():
    assert MediaNodeDeps().get_asset_by_id("asset-1") is None
