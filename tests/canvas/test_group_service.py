"""分组的服务层：`group_nodes` 负责建组与合并的装配。

纯函数层的判据在纯函数测试里；这一层只验**装配**——早退、播种、落盘意图，
以及三种"没建成"各自回什么。

| 情形 | 要求 | 做错的后果 |
|---|---|---|
| 少于 2 个 id | **早退，连画布都不读** | 白读一次盘；且这一格与"读完之后恰好不够两个"不是同一条路 |
| 缺坐标 | **抛结构化 400**，不是回 `groupId: null` | 客户端把"渲染端还没落盘"当成"这几个 id 不该建组"，重试方向完全不同 |
| `skippedNodes` | **三个出网口都带**（空操作 / 成功 / 400 体） | 部分丢弃静默——"我建了组但有两个 id 没进去"变成看不见 |
| 落盘意图 | `buildGroupMutationWrite` | MERGE 解散掉的组节点会被第二道闸当成无举证的删除，**当场 409** |

⚠️ 这一层的锁粒度是：`get_canvas` + `replace_canvas` 分两次取锁，中间的窗口里
别的写者可能已经落盘。代价是后写覆盖先写、或第二道闸按"删了没举证"拒绝——
方向安全：宁可拒，不把画布改坏。
"""

from pathlib import Path
from typing import Any

import pytest

from canvas.errors import CanvasDestructiveSaveRejectedError
from canvas.group_ops import GroupNodesRefusedError
from canvas.models import empty_canvas
from canvas.service import Canvas


async def _service(canvas_path: Path) -> Canvas:
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=empty_canvas(), source="renderer")
    return service


def _canvas(*nodes: dict[str, Any], mode: str = "workflow") -> dict[str, Any]:
    canvas = empty_canvas()
    canvas["mode"] = mode
    canvas["nodes"] = list(nodes)
    return canvas


def _at(x: int, y: int, mode: str = "workflow") -> dict[str, Any]:
    return {mode: {"x": x, "y": y}}


def _loose(node_id: str, x: int, y: int) -> dict[str, Any]:
    # 几何只认记录的 `size`：夹具给每个参与者一个可用尺寸（缺省与坏值的处置由
    # `test_尺寸是坏值的节点不进包围盒`、`test_尺寸缺失的节点按类型默认框进入包围盒`
    # 与 `test_全部尺寸不可用_显式拒绝_incomplete_sizes` 单钉）。
    return {
        "id": node_id,
        "type": "image",
        "positions": _at(x, y),
        "size": {"width": 100, "height": 100},
    }


# ── 早退 ──────────────────────────────────────────────────────


async def test_少于两个_id_时早退且不读画布(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """少于两个 id 时直接回空结果，**发生在任何读盘之前**——一个 id 连盘都不读。

    这一格与"先读画布、读完才发现不够两个"不是同一条路：
    先读再判会让无效调用白付一次读盘。
    """
    service = await _service(tmp_path / "canvas.json")
    reads: list[int] = []
    original = service._load_canvas_unlocked

    async def spy() -> Any:
        reads.append(1)
        return await original()

    monkeypatch.setattr(service, "_load_canvas_unlocked", spy)

    empty_result = {
        "groupId": None,
        "addedNodes": [],
        "removedNodeIds": [],
        "updatedNodes": [],
    }
    assert await service.group_nodes([]) == empty_result
    assert await service.group_nodes(["n1"]) == empty_result
    assert reads == [], "少于两条时不该读画布"


# ── 建组 ──────────────────────────────────────────────────────


async def test_两个外散节点建组_出网四键并落盘(tmp_path: Path):
    """出网体 `{groupId, addedNodes, removedNodeIds, updatedNodes}`，
    并且 `persistLocked` 真落了盘——组在磁盘上、孩子挂着 `parentId`。"""
    service = await _service(tmp_path / "canvas.json")
    await service.replace_canvas(
        canvas=_canvas(_loose("n1", 10, 20), _loose("n2", 200, 300)), source="internal"
    )

    result = await service.group_nodes(["n1", "n2"])

    assert list(result) == ["groupId", "addedNodes", "removedNodeIds", "updatedNodes"]
    group_id = result["groupId"]
    assert isinstance(group_id, str) and group_id.startswith("group-")
    assert [node["id"] for node in result["addedNodes"]] == [group_id]
    assert result["removedNodeIds"] == []

    on_disk = await service.get_canvas()
    assert [node["id"] for node in on_disk["nodes"]][-1] == group_id
    children = [node for node in on_disk["nodes"] if node["id"] in ("n1", "n2")]
    assert [node["parentId"] for node in children] == [group_id, group_id]


async def test_标签与布局下传到引擎(tmp_path: Path):
    """`label` 与 `layout` 两个选项一路传到建组。

    `layout` 非空时先播种临时坐标再排布——所以**没有坐标的两个节点也能建组**，
    这正是 `group_ops.py` 的 `seed_missing_positions_for_layout` 存在的理由：
    渲染端在 layout 模式下故意不落盘位置，不播种就永远过不了包围盒那道闸。
    """
    service = await _service(tmp_path / "canvas.json")
    await service.replace_canvas(
        canvas=_canvas(
            {
                "id": "n1",
                "type": "image",
                "positions": {},
                "size": {"width": 100, "height": 100},
            },
            {
                "id": "n2",
                "type": "image",
                "positions": {},
                "size": {"width": 100, "height": 100},
            },
        ),
        source="internal",
    )

    result = await service.group_nodes(["n1", "n2"], label="  一组  ", layout="grid")

    group_node = result["addedNodes"][0]
    # ⚠️ 只钉 `label` 这一个键：建组之后的几何收口（`group_ops.py` 的
    # `run_group_layout_pipeline` 与 `group_layout.py` 的 `relayout_group_children`）
    # 会把 `data.frameMode` 刷成 `"auto"`——那是**引擎的行为**，
    # 拿整份 `data` 去比会红在一处完全正确的地方。
    assert group_node["data"]["label"] == "一组"
    on_disk = await service.get_canvas()
    children = [node for node in on_disk["nodes"] if node["id"] in ("n1", "n2")]
    assert all(node["positions"]["workflow"] for node in children), "layout 非空时应有坐标"


async def test_尺寸是坏值的节点不进包围盒(tmp_path: Path):
    """`size` 是**坏值**（存在但不可用）的参与者**不进包围盒**：组框只按可用尺寸的
    节点算——那个节点照样挂进组（绝对坐标不动）。

    缺键 / `null` 走类型默认框的那一格由 `test_尺寸缺失的节点按类型默认框进入包围盒`
    单钉；这一格钉坏值不兜默认框：n1 = 100×100 @ (0,0) ⇒ 组框 = 148×172（内边距
    24/48/24）。若把坏值也按默认框（350×350）算，组框会变成 698×722——那是本用例的牙。
    """
    service = await _service(tmp_path / "canvas.json")
    await service.replace_canvas(
        canvas=_canvas(
            _loose("n1", 0, 0),
            {
                "id": "n2",
                "type": "image",
                "positions": _at(300, 300),
                # 坏值必须是**落盘校验放行、几何判据不接受**的形状（非正宽）——
                # 字符串宽会在 `replace_canvas` 的字段类型闸上先被拒。
                "size": {"width": 0, "height": 100},
            },
        ),
        source="internal",
    )

    result = await service.group_nodes(["n1", "n2"])
    group_id = result["groupId"]
    assert group_id, "有一个可用尺寸就应该建得起来"
    on_disk = await service.get_canvas()
    group = next(node for node in on_disk["nodes"] if node["id"] == group_id)
    assert group["size"] == {"width": 148, "height": 172}
    assert group["positions"]["workflow"] == {"x": -24, "y": -48}
    assert "NaN" not in (tmp_path / "canvas.json").read_text(encoding="utf-8")
    child = next(node for node in on_disk["nodes"] if node["id"] == "n2")
    assert child["parentId"] == group_id


async def test_尺寸缺失的节点按类型默认框进入包围盒(tmp_path: Path):
    """缺 `size`（缺键 / `null`）的参与者按**类型默认框**参与包围盒。

    这是产品的真实行为：文本节点经 `build_media_node` 落盘不带 `size` 键，真机靠
    该兜底才分得成组。n1 = 100×100 @ (0,0)；n2 类型 image 无 `size` ⇒ 默认
    350×350 @ (300,300)：宽 = max(100, 300+350) + 24×2 = 698；高 = 同一边
    + 48 + 24 = 722；原点 = (0-24, 0-48)。落盘文本里不许出现 `NaN`，n2 照样挂进组。
    """
    service = await _service(tmp_path / "canvas.json")
    await service.replace_canvas(
        canvas=_canvas(
            _loose("n1", 0, 0),
            {"id": "n2", "type": "image", "positions": _at(300, 300)},
        ),
        source="internal",
    )

    result = await service.group_nodes(["n1", "n2"])
    group_id = result["groupId"]
    assert group_id, "缺省尺寸有类型默认框兜底，应该建得起来"
    on_disk = await service.get_canvas()
    group = next(node for node in on_disk["nodes"] if node["id"] == group_id)
    assert group["size"] == {"width": 698, "height": 722}
    assert group["positions"]["workflow"] == {"x": -24, "y": -48}
    assert "NaN" not in (tmp_path / "canvas.json").read_text(encoding="utf-8")
    child = next(node for node in on_disk["nodes"] if node["id"] == "n2")
    assert child["parentId"] == group_id


async def test_全部尺寸不可用_显式拒绝_incomplete_sizes(tmp_path: Path):
    """参与者尺寸**存在但都不可用**（坏值）⇒ **显式拒绝**（`incomplete-sizes`），
    不是编默认框建组。

    两个节点都有坐标、`size` 都是坏形状：几何算不出包围盒。拒绝体带结构化字段
    `{code, mode, missingNodeIds}`（与缺坐标那一格同一形状、不同 code），
    且**一个字节都不落盘**。
    """
    service = await _service(tmp_path / "canvas.json")
    await service.replace_canvas(
        canvas=_canvas(
            {
                "id": "n1",
                "type": "image",
                "positions": _at(0, 0),
                "size": {"width": 0, "height": 100},
            },
            {
                "id": "n2",
                "type": "image",
                "positions": _at(100, 100),
                "size": {"width": 100, "height": 0},
            },
        ),
        source="internal",
    )
    before = (tmp_path / "canvas.json").read_bytes()

    with pytest.raises(GroupNodesRefusedError) as excinfo:
        await service.group_nodes(["n1", "n2"])

    refused = excinfo.value
    assert refused.code == "incomplete-sizes"
    assert refused.mode == "workflow"
    assert refused.missing_node_ids == ["n1", "n2"]
    assert (tmp_path / "canvas.json").read_bytes() == before, "被拒时不该落盘"


async def test_没有_layout_时缺坐标的那一格抛结构化错误(tmp_path: Path):
    """缺坐标时抛结构化拒绝 `{code, mode, missingNodeIds, …}`，不是回 `groupId: null`。

    **这一格是一次"现在还不能做"，不是一个"没什么可做"**——两者对调用方的含义不同。
    且这一刻**一个字节都没落盘**：`persistLocked` 排在拒绝之后，抛出不改盘。
    """
    service = await _service(tmp_path / "canvas.json")
    await service.replace_canvas(
        canvas=_canvas(
            {"id": "n1", "type": "image", "positions": {}},
            {"id": "n2", "type": "image", "positions": {}},
        ),
        source="internal",
    )
    before = (tmp_path / "canvas.json").read_bytes()

    with pytest.raises(GroupNodesRefusedError) as excinfo:
        await service.group_nodes(["n1", "n2"])

    refused = excinfo.value
    assert refused.code == "incomplete-positions"
    assert refused.mode == "workflow"
    assert refused.missing_node_ids == ["n1", "n2"]
    assert refused.skipped_nodes == []
    assert (tmp_path / "canvas.json").read_bytes() == before, "被拒时不该落盘"


async def test_缺坐标的_400_体也带_skippedNodes(tmp_path: Path):
    """拒绝体里也带 `skippedNodes`，且它排在 `message` **之前**。

    所以 `skippedNodes` 不是成功路径的专属——"这两个没建起来、顺带还有一个 id 画布上没有"
    要在同一份拒绝里说全。
    """
    service = await _service(tmp_path / "canvas.json")
    await service.replace_canvas(
        canvas=_canvas(
            {"id": "n1", "type": "image", "positions": {}},
            {"id": "n2", "type": "image", "positions": {}},
        ),
        source="internal",
    )

    with pytest.raises(GroupNodesRefusedError) as excinfo:
        await service.group_nodes(["n1", "n2", "没有这个"])

    assert excinfo.value.skipped_nodes == [{"nodeId": "没有这个", "reason": "unknown"}]


# ── 空操作 ────────────────────────────────────────────────────


async def test_一个都没建成时回空操作并带上被跳过的_id(tmp_path: Path):
    """`groupId: null` + 四张空表 + `skippedNodes`。

    这一格**不是错误**：两个 id 画布上都没有，那就没有可建的东西——但要在
    `skippedNodes` 里说清是哪两个、为什么。
    """
    service = await _service(tmp_path / "canvas.json")

    result = await service.group_nodes(["x", "y"])

    assert result == {
        "groupId": None,
        "addedNodes": [],
        "removedNodeIds": [],
        "updatedNodes": [],
        "skippedNodes": [
            {"nodeId": "x", "reason": "unknown"},
            {"nodeId": "y", "reason": "unknown"},
        ],
    }


async def test_重复的_id_去重之后只剩一个时回空操作(tmp_path: Path):
    """`nodeIds` 里的重复 id **只算一次**（`group_ops.py` 的 `group_nodes_in_canvas`
    用 `seen` 去重），所以 `["n1","n1"]` 是**一条**参与者、不是两条。

    这一格从路由**走得到**：传输层按 `GROUP_MIN_NODE_IDS` 数的是**数组长度**，
    重复 id 一样过闸——于是 `["n1","n1"]` 会落到"没有可建的东西"这一格，
    且 `skippedNodes` 是空的（重复的 id 不算"被跳过"，它是被去重了）。
    两件事长得像，出网字节不一样。
    """
    service = await _service(tmp_path / "canvas.json")
    await service.replace_canvas(
        canvas=_canvas(_loose("n1", 0, 0), _loose("n2", 100, 100)), source="internal"
    )

    result = await service.group_nodes(["n1", "n1"])

    assert result == {
        "groupId": None,
        "addedNodes": [],
        "removedNodeIds": [],
        "updatedNodes": [],
    }


async def test_没有可跳过的_id_时出网不带_skippedNodes(tmp_path: Path):
    """`skippedNodes` 只在**非空**时出现——空表不进契约。

    这一格钉的是"键在不在"：多一个 `skippedNodes: []` 会改变出网字节。
    """
    service = await _service(tmp_path / "canvas.json")
    await service.replace_canvas(
        canvas=_canvas(_loose("n1", 0, 0), _loose("n2", 100, 100)), source="internal"
    )

    result = await service.group_nodes(["n1", "n2"])

    assert "skippedNodes" not in result


async def test_成功路径上被跳过的_id_照样出网(tmp_path: Path):
    """成功那一支也带 `skippedNodes`。

    MERGE 那种形状可以"建成功了、同时悄悄丢下几个已经属于别的组的 id"——
    这条路径上不报出来，调用方就再也看不到了。
    """
    service = await _service(tmp_path / "canvas.json")
    await service.replace_canvas(
        canvas=_canvas(
            _loose("n1", 0, 0),
            _loose("n2", 100, 100),
            {"id": "g0", "type": "group", "positions": _at(0, 0), "data": {}},
            {
                "id": "c0",
                "type": "image",
                "parentId": "g0",
                "positions": _at(1, 1),
            },
        ),
        source="internal",
    )

    result = await service.group_nodes(["g0", "n1", "n2", "c0"])

    assert result["groupId"] == "g0", "选中的第一个组当靶子"
    assert result["skippedNodes"] == [
        {"nodeId": "c0", "reason": "already-grouped", "parentId": "g0"}
    ]


# ── 落盘意图 ──────────────────────────────────────────────────


async def test_合并两个组时解散的组节点被授权删除(tmp_path: Path):
    """落盘时带 `buildGroupMutationWrite(removedNodeIds)` 那份系统意图。

    MERGE 会把非靶子的组从画布上删掉。**没有那份 `systemMutationIntent`，
    第二道闸会当场拒绝**（"删除必须按 id 举证"），所以这一格同时验的是接线：
    组没了、盘上真的少了它、而且没有 409。
    """
    service = await _service(tmp_path / "canvas.json")
    await service.replace_canvas(
        canvas=_canvas(
            {"id": "g1", "type": "group", "positions": _at(0, 0), "data": {}},
            {"id": "g2", "type": "group", "positions": _at(500, 500), "data": {}},
            {
                "id": "c1",
                "type": "image",
                "parentId": "g1",
                "positions": _at(10, 10),
                "size": {"width": 100, "height": 100},
            },
            {
                "id": "c2",
                "type": "image",
                "parentId": "g2",
                "positions": _at(510, 510),
                "size": {"width": 100, "height": 100},
            },
        ),
        source="internal",
    )

    result = await service.group_nodes(["g1", "g2"])

    assert result["groupId"] == "g1"
    assert result["removedNodeIds"] == ["g2"]
    on_disk = await service.get_canvas()
    assert "g2" not in {node["id"] for node in on_disk["nodes"]}
    adopted = next(node for node in on_disk["nodes"] if node["id"] == "c2")
    assert adopted["parentId"] == "g1"


async def test_读与落盘之间别人加了节点时被第二道闸拒绝(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """落盘那条路上还有**第三个出口**：`persistLocked` 会把破坏性写入拒绝转成 409，
    本仓库对应 `CanvasDestructiveSaveRejectedError`。

    它在这条路由上**怎么才会出现**：这一层的锁粒度是"读画布"与"落盘"分两次取锁。
    中间那个窗口里另一个写者落了盘，手里那份快照就**少了别人新增的东西**，
    第二道闸按"删了没举证"拒绝。这不是缺陷，是那个窗口的既定代价（方向安全：拒，不改坏）。

    这里把那扇窗**确定性地**打开：让 `get_canvas` 在返回前先落一份带 `n3` 的画布。
    """
    service = await _service(tmp_path / "canvas.json")
    await service.replace_canvas(
        canvas=_canvas(_loose("n1", 0, 0), _loose("n2", 100, 100)), source="internal"
    )
    fresh_read = service.get_canvas

    async def read_then_another_writer_wins() -> Any:
        stale = await fresh_read()
        await service.replace_canvas(
            canvas=_canvas(_loose("n1", 0, 0), _loose("n2", 100, 100), _loose("n3", 9, 9)),
            source="internal",
        )
        return stale

    monkeypatch.setattr(service, "get_canvas", read_then_another_writer_wins)

    with pytest.raises(CanvasDestructiveSaveRejectedError):
        await service.group_nodes(["n1", "n2"])

    # 被拒之后权威文件仍是另一次写入的那一份（被拒的候选一个字都没落进去）
    on_disk = await fresh_read()
    assert [node["id"] for node in on_disk["nodes"]] == ["n1", "n2", "n3"]
