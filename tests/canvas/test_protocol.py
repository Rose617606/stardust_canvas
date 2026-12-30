"""画布协议层的纯函数：标识符解析与资产索引。

被测的都是纯函数：节点与 id 的解析、资产索引、边的摘要、路径安全闸。
它们**小**、**每个都有边界**——正因如此最容易"看着像就写"。

判据按 JS 的语义落地：`!= null` 同时排除 null 与 undefined，空串在真值判断里
为假、在 `??` 里不算 nullish；这些区分点每一处都单独钉了测试。
"""

from canvas.protocol import (
    build_asset_index,
    derive_edge_id,
    is_clone_node,
    is_empty_placeholder_id,
    parse_node_id,
    resolve_asset_id_from_node,
    resolve_canvas_node_data_path,
    to_edge_summary,
)


def _node(node_id: str, **extra: object) -> dict:
    return {"id": node_id, "type": "image", "positions": {}, **extra}


# ── isCloneNode：`node.meta?.cloneOf != null` ─────────────────────────


def test_有_cloneOf_就是克隆节点():
    assert is_clone_node(_node("n1", meta={"cloneOf": "n0"})) is True


def test_没有_meta_或没有_cloneOf_不是克隆节点():
    assert is_clone_node(_node("n1")) is False
    assert is_clone_node(_node("n1", meta={})) is False
    assert is_clone_node(_node("n1", meta={"hidden": True})) is False


def test_cloneOf_显式为_null_不是克隆节点():
    # 判据是 `!= null`（**宽松**相等）——它同时排除 null 与 undefined。
    # 而 `!= null` 对其他假值是**真**：0 / "" 都算"有 cloneOf"。
    assert is_clone_node(_node("n1", meta={"cloneOf": None})) is False
    assert is_clone_node(_node("n1", meta={"cloneOf": ""})) is True
    assert is_clone_node(_node("n1", meta={"cloneOf": 0})) is True


# ── buildAssetIndex：assetId → 节点 id ──────────────────────────────


def test_资产索引_跳过克隆节点():
    # 一个资产可以对应多个节点：第一个上画布的是 origin，后续的是 clone。
    # 索引只认 origin——克隆节点被跳过。
    index = build_asset_index([
        _node("origin", assetId="a1"),
        _node("clone", assetId="a1", meta={"cloneOf": "origin"}),
    ])
    assert index == {"a1": "origin"}


def test_资产索引_撞车时后写覆盖():
    # Why 这条容易写反：`index.set(n.assetId, n.id)` 的 set 是**覆盖**，
    # 所以同一 assetId 出现两个非克隆节点时，**最后一个赢**。
    # 按"第一个赢"（setdefault / if not in）写出来，在这份输入上结果不同。
    # 现实里不该出现两个非克隆节点（它们在别处会被判成别名而自愈），
    # 但**这里的判据是"后写覆盖"**，写成"第一个赢"就错。
    index = build_asset_index([
        _node("first", assetId="a1"),
        _node("second", assetId="a1"),
    ])
    assert index == {"a1": "second"}


def test_资产索引_assetId_为假值时跳过():
    # 判据是 `if (n.assetId)`——**JS 真值判断**，空串为假。
    index = build_asset_index([_node("n1", assetId=""), _node("n2", assetId="a2")])
    assert index == {"a2": "n2"}


def test_资产索引_没有_assetId_的节点不进索引():
    index = build_asset_index([_node("n1"), _node("g1", type="group")])
    assert index == {}


# ── deriveEdgeId ────────────────────────────────────────────────────


def test_边_id_是_源到目标():
    assert derive_edge_id("n1", "n2") == "n1->n2"


# ── parseNodeId ─────────────────────────────────────────────────────


def test_节点_id_不带波浪号时整个就是_assetId():
    assert parse_node_id("abc") == {"assetId": "abc"}


def test_节点_id_按最后一个波浪号切():
    # 判据 `id.lastIndexOf("~")`——不是第一个。`a~b~c` 要切成 assetId="a~b"、cloneId="c"。
    assert parse_node_id("a~b~c") == {"assetId": "a~b", "cloneId": "c"}


def test_节点_id_以波浪号结尾时_cloneId_是空串():
    assert parse_node_id("abc~") == {"assetId": "abc", "cloneId": ""}


# ── isEmptyPlaceholderId ────────────────────────────────────────────


def test_空占位符_id_认前缀():
    assert is_empty_placeholder_id("empty-1234") is True
    assert is_empty_placeholder_id("n-1234") is False
    assert is_empty_placeholder_id("") is False


# ── resolveAssetIdFromNode：三级兜底 ────────────────────────────────


def test_解_assetId_优先取顶层():
    assert resolve_asset_id_from_node(_node("n1", assetId="a1", data={"assetId": "a2"})) == "a1"


def test_解_assetId_顶层缺失时取_data_里的():
    assert resolve_asset_id_from_node(_node("n1", data={"assetId": "a2"})) == "a2"


def test_解_assetId_data_里是空串时不吃它_继续往下兜():
    # 判据 `typeof dataAssetId === "string" && dataAssetId.length > 0`——**空串不算**。
    # 而顶层那一级用的是 `??`，空串**算**（空串不是 nullish）。两级判据不同，别混成一种。
    assert resolve_asset_id_from_node(_node("n1", data={"assetId": ""})) == "n1"


def test_解_assetId_最后一级从节点_id_反解():
    # `id === assetId` 是资产节点自身的形状，
    # `assetId~cloneId` 是克隆节点。两者都靠 id 反解。
    assert resolve_asset_id_from_node(_node("a1")) == "a1"
    assert resolve_asset_id_from_node(_node("a1~c1")) == "a1"


def test_解_assetId_顶层是空串时不往下兜():
    # `??` 只对 null / undefined 退让，空串直接返回（空串不是 nullish）。
    assert resolve_asset_id_from_node(_node("n1", assetId="", data={"assetId": "a2"})) == ""


# ── toEdgeSummary：**只有三个字段** ──────────────────────────────────


def test_边摘要只给三样() -> None:
    # Why 值得单独钉：边上还有 `id` 与 `data`（含 time / prompt / model），
    # 而摘要**一个都不给**。顺手把整个边对象丢出去，会把血缘快照一并漏给 agent。
    edge = {
        "id": "e1",
        "source": "n1",
        "target": "n2",
        "type": "derivation",
        "data": {"time": "2026-09-20T00:00:00.000Z", "prompt": "猫", "model": "H3"},
    }
    assert to_edge_summary(edge) == {"source": "n1", "target": "n2", "type": "derivation"}


def test_边摘要_缺字段时是缺键不是_null() -> None:
    # 实现就是直接取三个键——缺失时值 undefined，序列化后键消失。
    assert to_edge_summary({"source": "n1"}) == {"source": "n1"}


# ── resolveCanvasNodeDataPath：路径安全闸 ────────────────────────────


def test_数据路径_反斜杠转正斜杠并去掉开头的点斜杠() -> None:
    assert resolve_canvas_node_data_path({"data": {"path": "  .\\a\\b.md  "}}) == "a/b.md"


def test_数据路径_拒绝一切越界形状() -> None:
    # Why 这道闸只有一种用途：把"节点自称的文件在哪"收敛成**相对工作区**的路径。
    # 越界形状一个都不能放——放到哪一步就是读到工作区外面去。
    for bad in (
        "/etc/passwd",              # 绝对路径
        "C:/Windows/system32",      # 盘符
        r"c:\windows",           # 盘符（反斜杠）
        "http://example.com/x",     # URL
        "https://example.com/x",    # URL
        "a/../../b.md",             # 含 .. 段
        "../b.md",                  # 开头就是 ..
        "..",                       # 单独一个 ..
        "",
        "   ",
    ):
        assert resolve_canvas_node_data_path({"data": {"path": bad}}) is None, bad


def test_数据路径_单独一个点不被拒_与直觉相反() -> None:
    # Why 这条专门钉一个反直觉的地方（按"该拒"的清单写会红）：
    # 归一只有两步——反斜杠转正斜杠、去掉开头的 `./`。`"."` **两步都不动它**，
    # 于是它既不是空串、也不以 `/` 开头、也不含 `..` 段，**直接通过**。
    # 按"看着像越界就拒"写会不符——而这道闸的判据是**枚举**，不是感觉。
    assert resolve_canvas_node_data_path({"data": {"path": "."}}) == "."


def test_数据路径_不是字符串或没有_data_时为_None() -> None:
    assert resolve_canvas_node_data_path({"data": {"path": 123}}) is None
    assert resolve_canvas_node_data_path({"data": {}}) is None
    assert resolve_canvas_node_data_path({}) is None


def test_数据路径_含点点但不是一个段时放行() -> None:
    # `..` 只有在**自成一段**时才是越界；`a..b.md` / `..hidden` 都是正常文件名。
    assert resolve_canvas_node_data_path({"data": {"path": "a..b.md"}}) == "a..b.md"
    assert resolve_canvas_node_data_path({"data": {"path": "notes/..hidden.md"}}) == "notes/..hidden.md"
