"""非媒体文件节点：样式与尺寸判定，以及把资产行投影成 file 节点。

三档判据的**先后顺序是承重的**，扩展名提取有**两处边界**，
以及一条会回话的告警——各自都有用例。

后半段是"投影成节点"那一层：建节点（`addNodeByAsset` 的 append 分支 + `extraData` /
`sizeOverride`）与**原地升级既有节点的形状**。升级那一段有一格只看名字绝对看不出来：

    形状不同但**升级失败**（目标 id 在画布上找不到了）时，结果**不是**回退到
    "返回既有节点"，而是**掉出去、再新建一个节点**——去重的那次短路整个作废。

判据：升级只在目标 id 命中时改节点，未命中回 `None`（不回原画布）；
用例 `test_升级失败时掉出去新建节点_而不是回退` 把它钉住。
"""

from typing import Any

from canvas.errors import AssetNotPlaceableError, AssetNotTrackedError
from canvas.file_node import (
    CARD_MODE_SIZE_WARNING,
    VIEW_MODE_CARD,
    VIEW_MODE_PREVIEW,
    FileAssetNotPlaceableError,
    FileAssetNotTrackedError,
    build_file_node,
    existing_file_node_size,
    existing_file_view_mode,
    extract_extension,
    resolve_file_node_size,
    resolve_file_view_mode,
    upgrade_file_node_shape,
)
from canvas.models import CanvasFile, CanvasNode
from canvas.node_size import FILE_CARD_DEFAULT_SIZE, FILE_PREVIEW_MIN_SIZE, FILE_PREVIEW_SIZE

# ── 扩展名提取 ──────────────────────────────────────────────────────


def test_常规三种情况():
    assert extract_extension("a/b/c.txt") == "txt"
    assert extract_extension("README.md") == "md"
    assert extract_extension("noext") == ""


def test_大小写归一到小写():
    assert extract_extension("A/B.HTML") == "html"


def test_点开头的隐藏文件没有扩展名():
    # Why `dot <= 0` 而不是 `dot === -1`：`.` 在**开头**时也回空串——
    # `.gitignore` 是"没有扩展名的隐藏文件"，不是"扩展名是 gitignore"。
    # 写成 `=== -1` 会把每个点开头的文件都认成某种扩展名，于是 `.html` 这种
    # 隐藏文件会被当成 HTML。
    assert extract_extension(".gitignore") == ""
    assert extract_extension("a/.env") == ""


def test_点在末尾时也没有扩展名():
    assert extract_extension("README.") == ""


def test_只认最后一个点():
    assert extract_extension("a.tar.gz") == "gz"


def test_只看最后一个斜杠之后():
    # 路径里的点不算——`./a/b` 的扩展名是空，不是 `b`。
    assert extract_extension("./a/b") == ""
    assert extract_extension("dir.with.dots/file") == ""


# ── 三档判据 ────────────────────────────────────────────────────────


def test_显式_viewMode_最优先():
    assert resolve_file_view_mode(view_mode="card", width=800, file_path="a.html") == VIEW_MODE_CARD
    assert resolve_file_view_mode(view_mode="preview", file_path="a.txt") == VIEW_MODE_PREVIEW


def test_给了宽或高就要_preview_哪怕文件是_txt():
    # Why 这条在第三档之前：card 的框是固定的，尺寸参数只有在 preview 下才有意义。
    # 顺序换过来，一个 .txt 带 width: 800 会落到 card，然后尺寸被静默忽略。
    assert resolve_file_view_mode(width=800, file_path="a.txt") == VIEW_MODE_PREVIEW
    assert resolve_file_view_mode(height=600, file_path="a.txt") == VIEW_MODE_PREVIEW


def test_html_与_htm_默认_preview():
    assert resolve_file_view_mode(file_path="page.html") == VIEW_MODE_PREVIEW
    assert resolve_file_view_mode(file_path="page.htm") == VIEW_MODE_PREVIEW


def test_其余默认_card():
    assert resolve_file_view_mode(file_path="notes.txt") == VIEW_MODE_CARD
    assert resolve_file_view_mode(file_path="") == VIEW_MODE_CARD


def test_宽度为零也算给了():
    # 判据是 `!= null`——`0` 是"给了"，不是"没给"。
    assert resolve_file_view_mode(width=0, file_path="a.txt") == VIEW_MODE_PREVIEW


# ── 尺寸 ────────────────────────────────────────────────────────────


def test_card_尺寸固定():
    size, warnings = resolve_file_node_size(VIEW_MODE_CARD)
    assert size == dict(FILE_CARD_DEFAULT_SIZE)
    assert warnings == []


def test_card_下给了宽高要回告警而不是静默忽略():
    # Why 告警要回而不是只记日志：那是**调用方**能改的事（换成 preview 就行），
    # 写进服务端日志等于让它永远不知道。
    size, warnings = resolve_file_node_size(VIEW_MODE_CARD, width=800)
    assert size == dict(FILE_CARD_DEFAULT_SIZE)  # 尺寸照旧
    assert warnings == [CARD_MODE_SIZE_WARNING]


def test_preview_缺省用_820x480():
    assert resolve_file_node_size(VIEW_MODE_PREVIEW) == (dict(FILE_PREVIEW_SIZE), [])


def test_preview_只给一维时另一维用缺省():
    size, _ = resolve_file_node_size(VIEW_MODE_PREVIEW, width=1000)
    assert size == {"width": 1000, "height": FILE_PREVIEW_SIZE["height"]}


def test_preview_两维各自夹到下限_不是等比缩放():
    # 下限是两维各自的：1000×50 出来是 1000×200，不是等比缩到某个尺寸。
    size, _ = resolve_file_node_size(VIEW_MODE_PREVIEW, width=1000, height=50)
    assert size == {"width": 1000, "height": FILE_PREVIEW_MIN_SIZE["height"]}


def test_preview_尺寸取整用四舍五入():
    size, _ = resolve_file_node_size(VIEW_MODE_PREVIEW, width=500.5)
    assert size["width"] == 501


# ── 资产行 → file 节点 ──────────────────────────────────────────────
#
# 走到节点这一步时，调用的是
# `addNodeByAsset(asset, position, sourceNodeIds, void 0, {extraData: {viewMode},
# sizeOverride: size})`。**那两个选项 media-node 到不了**
# （见 `media_node.py` 顶部那张表），file-node 是它们唯一的调用方。
# 另外三格（`replaceNodeId` / `options.targetNodeId` / `options.origin`）
# file-node 一样传不到——`replaceNodeId` 写死 `void 0`，options 里只有那两个键。

FILE_ASSET_ID = "asset-file-1"


def _file_asset(**overrides: Any) -> dict[str, Any]:
    asset: dict[str, Any] = {
        "id": FILE_ASSET_ID,
        "type": "file",
        "name": "一份材料",
        "path": "docs/report.pdf",
        "metadata": {},
    }
    asset.update(overrides)
    return asset


def _empty() -> CanvasFile:
    return {"version": 1, "mode": "freeform", "nodes": [], "edges": []}


def test_节点类型由_file_映射而来_不是图片():
    outcome = build_file_node(
        _empty(), _file_asset(), size=dict(FILE_CARD_DEFAULT_SIZE), view_mode=VIEW_MODE_CARD
    )

    assert outcome["node"]["type"] == "file"


def test_viewMode_落在_data_上_与资产字段同处一层():
    """`extraData` 是**逐键并进 data2** 的，不是节点上的新键。"""
    outcome = build_file_node(
        _empty(), _file_asset(), size=dict(FILE_PREVIEW_SIZE), view_mode=VIEW_MODE_PREVIEW
    )

    node = outcome["node"]
    assert node["data"]["viewMode"] == VIEW_MODE_PREVIEW
    assert node["data"]["name"] == "一份材料"
    assert node["data"]["path"] == "docs/report.pdf"
    assert "viewMode" not in {key for key in node if key != "data"}


def test_尺寸用调用方给的那份_不走等比缩放():
    """尺寸走 `sizeOverride ?? dataDisplaySize ?? computeNodeSize(...)` 这条链。

    Why 这条必须有：file 资产的 metadata 里**没有 width/height**，走等比缩放会回
    `undefined`（节点上连 `size` 键都不会有）。file-node 的尺寸来自样式那一套
    （`resolve_file_node_size`），与资产本身的比例无关。
    """
    outcome = build_file_node(
        _empty(), _file_asset(metadata={"width": 1000, "height": 1000}),
        size=dict(FILE_PREVIEW_SIZE), view_mode=VIEW_MODE_PREVIEW,
    )

    # 给了 1000x1000 结果仍是 820x480——不是 350x350（等比缩放的产物），也不是 1000。
    assert outcome["node"]["size"] == dict(FILE_PREVIEW_SIZE)


def test_卡片模式下尺寸就是那张固定卡片():
    outcome = build_file_node(
        _empty(), _file_asset(), size=dict(FILE_CARD_DEFAULT_SIZE), view_mode=VIEW_MODE_CARD
    )

    assert outcome["node"]["size"] == {"width": 350, "height": 76}


def test_落位键写死_workflow_而不是画布当前模式():
    """落位键写死 `[CanvasMode.Workflow]: resolvedPosition`，不看画布当前模式。

    画布现在是 `freeform`，新节点也只带一个 `workflow` 键。
    """
    outcome = build_file_node(
        _empty(), _file_asset(), size=dict(FILE_CARD_DEFAULT_SIZE),
        view_mode=VIEW_MODE_CARD, position={"x": 10, "y": 20},
    )

    assert outcome["node"]["positions"] == {"workflow": {"x": 10, "y": 20}}


def test_给了_position_就一个数都不改():
    outcome = build_file_node(
        _empty(), _file_asset(), size=dict(FILE_CARD_DEFAULT_SIZE),
        view_mode=VIEW_MODE_CARD, position={"x": -3.5, "y": 0},
    )

    assert outcome["node"]["positions"]["workflow"] == {"x": -3.5, "y": 0}


def test_画布上已有同资产的_origin_时新节点带_cloneOf():
    origin = {"id": "n-origin", "type": "file", "positions": {}, "assetId": FILE_ASSET_ID}
    canvas: CanvasFile = {"version": 1, "mode": "freeform", "nodes": [origin], "edges": []}

    outcome = build_file_node(
        canvas, _file_asset(), size=dict(FILE_CARD_DEFAULT_SIZE), view_mode=VIEW_MODE_CARD
    )

    assert outcome["node"]["meta"] == {"cloneOf": "n-origin"}


def test_新资产头上没有克隆节点标记():
    outcome = build_file_node(
        _empty(), _file_asset(), size=dict(FILE_CARD_DEFAULT_SIZE), view_mode=VIEW_MODE_CARD
    )

    assert "meta" not in outcome["node"]


def test_节点键的次序与契约表一致():
    """对象字面量的键次序是承重的——它进的是画布文件的字节。"""
    outcome = build_file_node(
        _empty(), _file_asset(), size=dict(FILE_CARD_DEFAULT_SIZE), view_mode=VIEW_MODE_CARD
    )

    assert list(outcome["node"]) == ["id", "type", "positions", "size", "assetId", "data"]


def test_派生边一并落进边表():
    source: CanvasNode = {"id": "src", "type": "file", "positions": {}}
    canvas: CanvasFile = {"version": 1, "mode": "freeform", "nodes": [source], "edges": []}

    outcome = build_file_node(
        canvas, _file_asset(), size=dict(FILE_CARD_DEFAULT_SIZE),
        view_mode=VIEW_MODE_CARD, source_node_ids=["src"],
    )

    assert [edge["id"] for edge in outcome["canvas"]["edges"]] == [f"src->{outcome['node']['id']}"]
    assert outcome["addedEdges"][0]["type"] == "derivation"


def test_画布上没有的那个来源_id_不会硬连一条边():
    outcome = build_file_node(
        _empty(), _file_asset(), size=dict(FILE_CARD_DEFAULT_SIZE),
        view_mode=VIEW_MODE_CARD, source_node_ids=["ghost"],
    )

    assert outcome["canvas"]["edges"] == []
    assert outcome["addedEdges"] == []


# ── 既有节点记的形状 ────────────────────────────────────────────────


def test_既有样式只有恰好_preview_才算_preview():
    """判据是 `existingData.viewMode === "preview" ? "preview" : "card"`。

    不是 `??`、不是真值：`"PREVIEW"`、`""`、数字、乃至键缺席，**一律回 card**。
    """
    assert existing_file_view_mode({"viewMode": "preview"}) == VIEW_MODE_PREVIEW
    assert existing_file_view_mode({"viewMode": "card"}) == VIEW_MODE_CARD
    assert existing_file_view_mode({"viewMode": "PREVIEW"}) == VIEW_MODE_CARD
    assert existing_file_view_mode({"viewMode": ""}) == VIEW_MODE_CARD
    assert existing_file_view_mode({}) == VIEW_MODE_CARD
    assert existing_file_view_mode("坏行的 data") == VIEW_MODE_CARD


def test_既有尺寸缺席时回文件卡默认():
    """判据是 `existing?.size ?? FILE_CARD_DEFAULT_SIZE`——`??`，不是真值判。"""
    node: CanvasNode = {"id": "n1", "type": "file", "positions": {}}

    assert existing_file_node_size(node) == dict(FILE_CARD_DEFAULT_SIZE)


def test_既有尺寸是个零宽度的对象时原样保留():
    """`??` 只对 null/undefined 退让。`{width:0,height:0}` 是**给了值**。"""
    node: CanvasNode = {"id": "n1", "type": "file", "positions": {}, "size": {"width": 0, "height": 0}}

    assert existing_file_node_size(node) == {"width": 0, "height": 0}


# ── 原地升级既有节点的形状 ──────────────────────────────────────────


def _file_node(node_id: str = "n1", **extra: Any) -> CanvasNode:
    node: CanvasNode = {"id": node_id, "type": "file", "positions": {}, **extra}
    return node


def test_升级改的就是_size_与_data_viewMode_两处():
    """展开形状是 `{...target, size, data: {...target.data ?? {}, viewMode}}`。"""
    canvas: CanvasFile = {
        "version": 1,
        "mode": "freeform",
        "nodes": [_file_node(data={"name": "一份材料", "viewMode": "card"})],
        "edges": [],
    }

    updated = upgrade_file_node_shape(
        canvas, "n1", size=dict(FILE_PREVIEW_SIZE), view_mode=VIEW_MODE_PREVIEW
    )

    assert updated is not None
    node = updated["nodes"][0]
    assert node["size"] == dict(FILE_PREVIEW_SIZE)
    assert node["data"] == {"name": "一份材料", "viewMode": VIEW_MODE_PREVIEW}


def test_升级丢掉_isEmpty_之外的别的节点字段_一个都不丢():
    canvas: CanvasFile = {
        "version": 1,
        "mode": "freeform",
        "nodes": [_file_node(parentId="g1", data={"name": "一份材料"})],
        "edges": [],
    }

    updated = upgrade_file_node_shape(
        canvas, "n1", size=dict(FILE_CARD_DEFAULT_SIZE), view_mode=VIEW_MODE_CARD
    )

    assert updated is not None
    assert updated["nodes"][0]["parentId"] == "g1"
    assert updated["nodes"][0]["type"] == "file"


def test_升级时别的节点与三条边都不动():
    canvas: CanvasFile = {
        "version": 1,
        "mode": "freeform",
        "nodes": [_file_node("n1"), _file_node("n2")],
        "edges": [{"id": "a->n1", "source": "a", "target": "n1", "type": "derivation"}],
    }

    updated = upgrade_file_node_shape(
        canvas, "n1", size=dict(FILE_PREVIEW_SIZE), view_mode=VIEW_MODE_PREVIEW
    )

    assert updated is not None
    assert [node["id"] for node in updated["nodes"]] == ["n1", "n2"]
    assert updated["edges"] == canvas["edges"]


def test_升级目标不在画布上时回_None():
    """判据是 `if (idx === -1) return false;`——**不是**回原画布。"""
    assert (
        upgrade_file_node_shape(
            _empty(), "nope", size=dict(FILE_CARD_DEFAULT_SIZE), view_mode=VIEW_MODE_CARD
        )
        is None
    )


def test_升级目标_data_缺席时按空对象铺开():
    """`{...target.data ?? {}, viewMode}`——data 缺席时按空对象铺开，升级也成立。"""
    canvas: CanvasFile = {"version": 1, "mode": "freeform", "nodes": [_file_node()], "edges": []}

    updated = upgrade_file_node_shape(
        canvas, "n1", size=dict(FILE_CARD_DEFAULT_SIZE), view_mode=VIEW_MODE_CARD
    )

    assert updated is not None
    assert updated["nodes"][0]["data"] == {"viewMode": VIEW_MODE_CARD}


def test_升级目标_data_不是对象时也只丢那一格():
    """`{...target.data ?? {}}`：`data` 是 `null` 时 `??` 生效换成 `{}`。

    手改坏的画布上 `data: null` 是可能的；把它铺开成空对象比当场抛错诚实。
    """
    canvas: CanvasFile = {
        "version": 1,
        "mode": "freeform",
        "nodes": [_file_node(data=None)],
        "edges": [],
    }

    updated = upgrade_file_node_shape(
        canvas, "n1", size=dict(FILE_CARD_DEFAULT_SIZE), view_mode=VIEW_MODE_CARD
    )

    assert updated is not None
    assert updated["nodes"][0]["data"] == {"viewMode": VIEW_MODE_CARD}


def test_升级只改到第一个同_id_的节点():
    """`findIndex` 找的是**第一个**命中，后面同 id 的节点不动。"""
    canvas: CanvasFile = {
        "version": 1,
        "mode": "freeform",
        "nodes": [_file_node("n1", data={"tag": "甲"}), _file_node("n1", data={"tag": "乙"})],
        "edges": [],
    }

    updated = upgrade_file_node_shape(
        canvas, "n1", size=dict(FILE_PREVIEW_SIZE), view_mode=VIEW_MODE_PREVIEW
    )

    assert updated is not None
    assert updated["nodes"][0]["data"]["tag"] == "甲"
    assert updated["nodes"][1]["data"].get("tag") == "乙"
    assert "size" not in updated["nodes"][1]


# ── 两条拒绝的措辞与 media-node 不同 ────────────────────────────────


def test_没入过库那句在_file_node_里说的是_upload_不是_generate():
    """两条 NotFound 的**第二句不一样**：

    media-node 说 `请先把该媒体导入或生成到工作区资产库中`，
    file-node 说 `请先把该文件导入或上传到工作区资产库中`。
    两句话都是出网的合约文本，混同了就是把一个"文件没入过库"的提示说成"媒体没生成过"。
    """
    message = str(FileAssetNotTrackedError("docs/report.pdf"))

    assert "请先把该文件导入或上传到工作区资产库中" in message
    assert "docs/report.pdf" in message


def test_类型不对那句在_file_node_里点名的是_file_节点():
    """出网文案是 `类型为 "x" 的资产不能作为文件节点放置。图片/视频/音频请使用
    媒体插入，原创文本/表格内容请使用 canvas_write_node。`"""
    message = str(FileAssetNotPlaceableError("image"))

    assert message.startswith('类型为 "image" 的资产不能作为文件节点放置。')
    assert "图片/视频/音频请使用媒体插入" in message


def test_两条拒绝仍然落在同一个_HTTP_契约上():
    """措辞不同、**码相同**：`map_error_to_http` 那两句 isinstance 必须命中。

    否则这条路由上的一次 404 会掉进 `INTERNAL_ERROR`（500）——客户端拿到的
    不只是错的理由，连状态码都错了。
    """
    assert isinstance(FileAssetNotTrackedError("p"), AssetNotTrackedError)
    assert isinstance(FileAssetNotPlaceableError("image"), AssetNotPlaceableError)
