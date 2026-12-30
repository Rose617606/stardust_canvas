"""`POST api/canvas/nodes-group` —— 内核 / 服务装配 / 路由，三层各钉各的。

期望值一律取可观察行为，逐条在用例里钉出来：

1. **字面形状** —— 键序、值是否转换：键序就是落盘字节，`data` 上的条件键
   按各自的判据取舍。
2. **边界输入** —— 空串、空表、`null`、布尔、数字字符串，各按 JS 的取真与
   隐式转换规则处理。

三层为什么这样分：

- 内核（`build_image_nodes_for_batch`）——**位置**这类几何预期只钉在这一层，
  因为它在进组之前，坐标还没被三趟几何重排，那一层不是它的账。
- 服务装配（`add_nodes_and_group`）——钉**结构性事实**：几个节点、建没建组、
  孩子挂没挂 `parentId`、边有几条、盘上有没有写。
- 路由——钉**出网形状**：状态码、体的键、形状闸的四格。
"""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.nodes_group import add_nodes_and_group, build_image_nodes_for_batch
from canvas.service import Canvas
from server.app import create_app
from server.routers.nodes_group import router as nodes_group_router


# ── 夹具与工具 ─────────────────────────────────────────────────────


def _canvas(nodes: list[dict] | None = None, edges: list[dict] | None = None, mode: str = "freeform") -> dict:
    return {"version": 1, "mode": mode, "nodes": nodes or [], "edges": edges or []}


def _asset(asset_id: str, **over: Any) -> dict:
    """一条资产行。键取 `canvas/nodes_group.py` 的 `build_image_nodes_for_batch` 读的那五个。"""
    row = {
        "id": asset_id,
        "path": f"media/{asset_id}.png",
        "type": "image",
        "name": f"{asset_id}.png",
        "metadata": {},
    }
    row.update(over)
    return row


@pytest.fixture
def service(tmp_path: Path) -> Canvas:
    return Canvas(tmp_path / "canvas.json")


def _enroll(service: Canvas, tmp_path: Path, asset_id: str, metadata: dict) -> dict:
    """真在盘上放一个文件、真入册，回那一行。（文件不存在会被 `Vault.enroll_asset` 拒，见 `canvas/vault.py` 的 `REJECT_FILE_NOT_FOUND`。）"""
    workspace = tmp_path
    (workspace / "media").mkdir(parents=True, exist_ok=True)
    target = workspace / "media" / f"{asset_id}.png"
    target.write_bytes(b"\x89PNG\r\n\x1a\n")
    outcome = service.vault.enroll_asset(str(target), name=f"{asset_id}.png", metadata=metadata)
    assert outcome.kind == "enrolled", outcome.reason
    return outcome.record


# ── A. 内核：`build_image_nodes_for_batch` ──────────────────────────


def test_内核_data_的键与键序逐字固定():
    """节点对象字面量的键序就是落盘字节。

    一个 1000×500 的资产、metadata 四项给齐时：`size` 夹在 `positions` 与
    `assetId` **之间**；`data` 的键依次是 `name`、`path`、`params`、`prompt`、
    `model`、`width`、`height`。把 `size` 挪到最后、或把 `width` 提到 `prompt`
    前面，落盘字节就变了。
    """
    built = build_image_nodes_for_batch(
        _canvas(),
        [_asset("asset-1", metadata={"width": 1000, "height": 500, "prompt": "p", "model": "m"})],
        None,
    )

    assert len(built["nodeIds"]) == 1
    node = built["addedNodes"][0]
    assert list(node.keys()) == ["id", "type", "positions", "size", "assetId", "data"]
    assert node["size"] == {"width": 350, "height": 175}
    assert node["assetId"] == "asset-1"
    assert list(node["data"].keys()) == [
        "name",
        "path",
        "params",
        "prompt",
        "model",
        "width",
        "height",
    ]
    assert node["data"]["params"] == {"order": "0"}
    assert node["data"]["width"] == 1000
    assert node["data"]["height"] == 500


def test_内核_prompt_与_model_走_JS_真值_空串不写空数组照写():
    """`prompt` / `model` 按 **JS 真值**取舍：只有假值不写键。

    `prompt=[]` / `prompt={}` 在 JS 里是**真**——照写；`prompt=""` / `prompt=0` /
    `model=null` 不写；`model="  "` 写的是空白串（不 trim）。按 Python 的
    `if prompt:` 写，空表与空对象两格会静默丢键。
    """
    def data_of(metadata: dict) -> dict:
        built = build_image_nodes_for_batch(_canvas(), [_asset("a", metadata=metadata)], None)
        return built["addedNodes"][0]["data"]

    assert "prompt" not in data_of({"prompt": ""})
    assert data_of({"prompt": []})["prompt"] == []
    assert data_of({"prompt": {}})["prompt"] == {}
    assert "prompt" not in data_of({"prompt": 0})
    assert "model" not in data_of({"model": None})
    assert data_of({"model": "  "})["model"] == "  "


def test_内核_宽高走_不等于_null_零也要写():
    """宽高的判据是 `!= null`：挡 `null`/`undefined`，**不挡 0**。

    `width=0 height=0` 照写；`height=null` 不写该键；metadata 为空（`{}` 或 `[]`，
    数组取 `.width` 是 `undefined`）时四个条件键一个都没有。
    """
    def data_of(metadata: Any) -> dict:
        built = build_image_nodes_for_batch(_canvas(), [_asset("a", metadata=metadata)], None)
        return built["addedNodes"][0]["data"]

    zero = data_of({"width": 0, "height": 0})
    assert zero["width"] == 0 and zero["height"] == 0
    half = data_of({"width": 800, "height": None})
    assert half["width"] == 800 and "height" not in half
    assert set(data_of({})) == {"name", "path", "params"}
    assert set(data_of([])) == {"name", "path", "params"}


def test_内核_算不出尺寸时不写_size_键():
    """`computeNodeSize` 回 `undefined` 时 `size: undefined` —— **序列化时这个键会消失**。

    算不出尺寸（例如 metadata 为空、宽高都取不到）时，节点里就没有 `size` 这个键。

    ⚠️ 这不是"尺寸是 null"，是"这个节点没有 size 这个键"——第一道闸把 `size` 当
    **可选**（`canvas/validate.py` 的 `_check_optional`）。写成 `"size": None` 是另一回事。
    """
    built = build_image_nodes_for_batch(_canvas(), [_asset("a", metadata={})], None)
    node = built["addedNodes"][0]
    assert "size" not in node
    assert list(node.keys()) == ["id", "type", "positions", "assetId", "data"]


def test_内核_位置键是当前画布模式():
    """`positions` 的键取当前画布模式：`mode=workflow` 时是 `{"workflow": {"x":0,"y":0}}`。"""
    built = build_image_nodes_for_batch(
        _canvas(mode="workflow"), [_asset("a", metadata={"width": 400, "height": 400})], None
    )
    assert list(built["addedNodes"][0]["positions"]) == ["workflow"]


def test_内核_画布缺_mode_键时坐标挂在_undefined_键下():
    """缺 `mode` 时**不许兜底**：坐标挂在 `"undefined"` 键下。

    `workingCanvas.mode` 在这段里出现三次（派生落点 / 找空位 / 写 `positions`
    的键），三处都取原值。若在 `mode = working_canvas.get("mode") or
    _DEFAULT_MODE` 上兜一层 `"workflow"`，缺 `mode` 的画布就会把坐标挂到
    `"workflow"` 键下——同一份缺 `mode` 的画布因此落成不同的字节。

    JS 的对象键先过 `ToString`：`String(undefined)` 是 `"undefined"`；
    `canvas/group_ops.py` 的 `_js_property_key` 做的就是这件事（三处一致）。
    """
    canvas = _canvas(mode="freeform")
    del canvas["mode"]

    built = build_image_nodes_for_batch(
        canvas, [_asset("a", metadata={"width": 400, "height": 400})], None
    )

    assert list(built["addedNodes"][0]["positions"]) == ["undefined"]


def test_内核_多资产的_order_按资产下标_且第二张往右让开第一张():
    """`params.order` 是 `String(assetIndex)`，落点逐个重算。

    两个 400×400 的资产、没有源节点时：order 依次 `"0"`、`"1"`；第二张在
    **x=450**（350 + 100 的间距），不是换行——`find_free_position`
    （`canvas/incremental_layout.py`）按行找空位。
    """
    built = build_image_nodes_for_batch(
        _canvas(),
        [
            _asset("a", metadata={"width": 400, "height": 400}),
            _asset("b", metadata={"width": 400, "height": 400}),
        ],
        None,
    )
    orders = [node["data"]["params"]["order"] for node in built["addedNodes"]]
    positions = [node["positions"]["freeform"] for node in built["addedNodes"]]
    assert orders == ["0", "1"]
    assert positions == [{"x": 0, "y": 0}, {"x": 450, "y": 0}]


def test_内核_来源在画布上_贴它右边摆并连一条派生边():
    """源节点存在 → 贴源节点右边摆 + 连一条派生边。

    源节点 `src` 在 (100,100)、350×350；新资产 400×400：落点 =
    100 + 350 + 100 = **550**；边 id 是 `source->target` 拼出来的
    （`canvas/protocol.py` 的 `derive_edge_id`），**没有前缀**。
    """
    source = {"id": "src", "type": "image", "positions": {"freeform": {"x": 100, "y": 100}}, "size": {"width": 350, "height": 350}}
    built = build_image_nodes_for_batch(
        _canvas([source]), [_asset("a", metadata={"width": 400, "height": 400})], "src"
    )

    node = built["addedNodes"][0]
    assert node["positions"]["freeform"] == {"x": 550, "y": 100}
    assert len(built["addedEdges"]) == 1
    edge = built["addedEdges"][0]
    assert edge["source"] == "src" and edge["target"] == node["id"]
    assert edge["type"] == "derivation"
    assert edge["id"] == f"src->{node['id']}"


def test_内核_有来源时第二张贴在第一张下面_垂直堆叠():
    """有源节点时第二张往**下**叠（`verticalStacking: true`）。

    同一个源节点、两张 400×400：positions 是 (550,100) 与 (550,550)，边两条。
    第二张在 **y=550**（100 + 350 + 100）——第一张已经是源节点的兄弟了
    （`canvas/incremental_layout.py` 的
    `get_derived_node_position_from_canvas_multi` 从派生边找兄弟），所以它往**下**叠。
    与没有源节点时"往右让"（450,0）正是两条不同的路。
    """
    source = {"id": "src", "type": "image", "positions": {"freeform": {"x": 100, "y": 100}}, "size": {"width": 350, "height": 350}}
    built = build_image_nodes_for_batch(
        _canvas([source]),
        [
            _asset("a", metadata={"width": 400, "height": 400}),
            _asset("b", metadata={"width": 400, "height": 400}),
        ],
        "src",
    )
    assert [n["positions"]["freeform"] for n in built["addedNodes"]] == [
        {"x": 550, "y": 100},
        {"x": 550, "y": 550},
    ]
    assert len(built["addedEdges"]) == 2


def test_内核_来源不在画布上_不连边():
    """`addDerivationEdges` 跳过"画布上没有这个源节点"。

    `sourceNodeId="nope"`：不连边，落点退回找空位的 (0,0)。
    """
    built = build_image_nodes_for_batch(
        _canvas(), [_asset("a", metadata={"width": 400, "height": 400})], "nope"
    )
    assert built["addedEdges"] == []
    assert built["addedNodes"][0]["positions"]["freeform"] == {"x": 0, "y": 0}


def test_内核_来源在画布但没有坐标_照样连边_落点退回找空位():
    """存在性判据只看**节点在不在**，不看它有没有坐标。

    源节点在画布上、`positions: {}` 时两条同时成立——边连上了（`addDerivationEdges`
    拿的是 `sourceIdList`，不是过滤后的 `presentSourceIds`），落点退回
    `findFreePosition` 的 (0,0)。
    """
    source = {"id": "src", "type": "image", "positions": {}, "size": {"width": 350, "height": 350}}
    built = build_image_nodes_for_batch(
        _canvas([source]), [_asset("a", metadata={"width": 400, "height": 400})], "src"
    )
    assert len(built["addedEdges"]) == 1
    assert built["addedNodes"][0]["positions"]["freeform"] == {"x": 0, "y": 0}


def test_内核_数字字符串宽高_算得出尺寸():
    """`computeNodeSize` 的判据不是 `typeof`，是 `!w` + 比较——**隐式转换会替它转**。

    数字字符串宽高（`"100"`×`"50"`）算得出 350×175 的 size，布尔宽高
    （`true`×`true`）算出 350×350；两条同时成立：`data.width` **存传入值**、
    `size` **算出来**——两条独立的线。
    """
    built = build_image_nodes_for_batch(
        _canvas(), [_asset("a", metadata={"width": "100", "height": "50"})], None
    )
    assert built["addedNodes"][0]["size"] == {"width": 350, "height": 175}
    # `data` 里那两个键**存的是字符串**（存的是传入值，不是转过的数）。
    # 实现里最容易被"顺手"一起转掉的就是这里。
    assert built["addedNodes"][0]["data"]["width"] == "100"
    assert built["addedNodes"][0]["data"]["height"] == "50"


def test_内核_布尔宽高_也算得出尺寸():
    """`width=true height=true` → `size {"width":350,"height":350}`、`data` 存 `true`。

    与上一条**同一个根**（隐式转换），但走的是另一支（`Number(true)` 是 1）——
    分开钉是因为布尔必须排在 `int` 之前（Python 的 `isinstance(True, int)` 为真）。
    """
    built = build_image_nodes_for_batch(
        _canvas(), [_asset("a", metadata={"width": True, "height": True})], None
    )
    assert built["addedNodes"][0]["size"] == {"width": 350, "height": 350}
    assert built["addedNodes"][0]["data"]["width"] is True


def test_内核_认不出的资产类型落成_file_节点():
    """`mediaTypeToNodeType` 的兜底是 `file`，不是 `image`。

    认不出的类型（`type="weird"`）落成 `file` 节点。
    """
    built = build_image_nodes_for_batch(_canvas(), [_asset("a", type="weird", metadata={})], None)
    assert built["addedNodes"][0]["type"] == "file"


def test_内核_空资产表_画布原样回():
    """资产表为空：`nodeIds` / `addedNodes` / `addedEdges` 都是空表，画布按同一对象回。"""
    canvas = _canvas()
    built = build_image_nodes_for_batch(canvas, [], "src")
    assert built["nodeIds"] == []
    assert built["addedNodes"] == []
    assert built["addedEdges"] == []
    assert built["canvas"] is canvas


# ── B. 服务装配：`add_nodes_and_group` ─────────────────────────────


async def test_服务_解析不出的资产静默丢弃(service, tmp_path):
    """解析不出的资产直接丢弃（`records = …filter((r) => r != null)`）。

    一个能解析 + 一个查不到 → 只建一个节点；**不报错、不出网提示**。
    """
    row = _enroll(service, tmp_path, "one", {"width": 400, "height": 400})

    result = await add_nodes_and_group(
        service, source_node_id="src", asset_ids=[row["id"], "查不到"]
    )

    assert len(result["nodeIds"]) == 1
    # 一个节点建不起组（`builtNodeIds.length >= 2`）。
    assert result["groupId"] is None


async def test_服务_一个都解析不出时回双空且一个字节都不落盘(service, tmp_path):
    """早退发生在 `getCanvas()` **之前**——连画布都不读，更不落盘。"""
    canvas_path = tmp_path / "canvas.json"

    result = await add_nodes_and_group(
        service, source_node_id="src", asset_ids=["nope", "也没有"]
    )

    assert result == {"nodeIds": [], "groupId": None}
    assert not canvas_path.exists()


async def test_服务_单个节点建不起组但照样落盘(service, tmp_path):
    """落盘（`persistLocked`）在 `if (builtNodeIds.length >= 2)` **之外**。

    这条路的语义：少于两个节点不建组，但那张卡**要落到画布上**。
    """
    row = _enroll(service, tmp_path, "one", {"width": 400, "height": 400})

    result = await add_nodes_and_group(
        service, source_node_id="src", asset_ids=[row["id"]]
    )

    assert result["groupId"] is None
    on_disk = json.loads((tmp_path / "canvas.json").read_text(encoding="utf-8"))
    assert [node["id"] for node in on_disk["nodes"]] == result["nodeIds"]


async def test_服务_两个以上建组_孩子挂上_parentId_组节点落盘(service, tmp_path):
    """两个以上节点：`groupNodesInCanvas` → 三趟几何 → 落盘。

    组节点的形状由引擎给（`group-` 前缀 id、`type: "group"`、
    `data.label`）；这里只钉"组真的建起来了、孩子真的挂上去了"。
    """
    first = _enroll(service, tmp_path, "one", {"width": 400, "height": 400})
    second = _enroll(service, tmp_path, "two", {"width": 400, "height": 400})

    result = await add_nodes_and_group(
        service, source_node_id="src", asset_ids=[first["id"], second["id"]]
    )

    assert result["groupId"], "两个节点应该建起组"
    on_disk = json.loads((tmp_path / "canvas.json").read_text(encoding="utf-8"))
    by_id = {node["id"]: node for node in on_disk["nodes"]}
    group = by_id[result["groupId"]]
    assert group["type"] == "group"
    for node_id in result["nodeIds"]:
        assert by_id[node_id]["parentId"] == result["groupId"]
    # 出网体只有两个键。
    assert set(result) == {"nodeIds", "groupId"}


async def test_服务_标签下传并真的写进组节点(service, tmp_path):
    """`opts.label` 一路透传到 `groupNodesInCanvas`。

    ⚠️ 别拿整份 `data` 比：建组之后那三趟几何会把 `data.frameMode` 刷成 `"auto"`
    （引擎既有行为）。
    """
    first = _enroll(service, tmp_path, "one", {"width": 400, "height": 400})
    second = _enroll(service, tmp_path, "two", {"width": 400, "height": 400})

    result = await add_nodes_and_group(
        service,
        source_node_id="src",
        asset_ids=[first["id"], second["id"]],
        label="切片",
    )

    on_disk = json.loads((tmp_path / "canvas.json").read_text(encoding="utf-8"))
    group = next(n for n in on_disk["nodes"] if n["id"] == result["groupId"])
    assert group["data"]["label"] == "切片"


def _child_positions(tmp_path: Path, node_ids: list[str]) -> list[dict]:
    on_disk = json.loads((tmp_path / "canvas.json").read_text(encoding="utf-8"))
    mode = on_disk["mode"]
    by_id = {node["id"]: node for node in on_disk["nodes"]}
    return [by_id[node_id]["positions"][mode] for node_id in node_ids]


# ⚠️ **两张孩子看不出 grid 与 vertical 的差别**——两条路都是单列：
# `pickGridCols(2) = max(1, round(√2)) = 1`，
# 而 `placeVerticalLayered` 在孩子之间**没有内部边**时 laneCount=2、layerCount=1，
# 也是单列。所以下面的布局用例一律用**三张**：
# `pickGridCols(3) = max(1, round(√3)) = 2` → 两列，第 0、1 张同一行、第 2 张下一行；
# vertical 仍是三层同一列（`layerOrigins[0] = 0` 给所有孩子同一个 x）。


async def test_服务_缺省布局是_grid_三张排成两列(service, tmp_path):
    """`opts.layout ?? "grid"` → `relayoutGroupChildren` 走 `placeGrid`。

    - `pickGridCols(n) = Math.max(1, Math.round(Math.sqrt(n)))`——`n=3` 得 **2 列**；
    - `placeGrid` 的 `row = Math.floor(i / cols)`、`relY = rowYs[row]`
      ——于是**下标 0、1 同一行、下标 2 下一行**。

    只钉"同排 / 不同排"这个二元结构，不去碰具体像素值。
    """
    asset_ids = [_enroll(service, tmp_path, f"a{i}", {"width": 400, "height": 400})["id"] for i in range(3)]

    result = await add_nodes_and_group(
        service, source_node_id="src", asset_ids=asset_ids, layout=None
    )

    positions = _child_positions(tmp_path, result["nodeIds"])
    assert positions[0]["y"] == positions[1]["y"], "grid(3) 是两列，前两张该同一行"
    assert positions[2]["y"] > positions[0]["y"], "第三张该落到下一行"


async def test_服务_竖排_三张排成一列(service, tmp_path):
    """`layout: "vertical"` → `placeVerticalLayered`。

    孩子之间没有内部边时 `depth` 全是 0、`rowIdx` 是 0/1/2，于是
    `relX = layerOrigins[0] = 0`（所有人同一个 x）、`relY = laneOrigins[rowIdx]`
    逐个递增——**一列**。
    """
    asset_ids = [_enroll(service, tmp_path, f"a{i}", {"width": 400, "height": 400})["id"] for i in range(3)]

    result = await add_nodes_and_group(
        service, source_node_id="src", asset_ids=asset_ids, layout="vertical"
    )

    positions = _child_positions(tmp_path, result["nodeIds"])
    assert [p["x"] for p in positions] == [positions[0]["x"]] * 3, "vertical 所有孩子同一个 x"
    assert positions[0]["y"] < positions[1]["y"] < positions[2]["y"]


async def test_服务_来源在画布上时_新节点连出派生边(service, tmp_path):
    """`buildImageNodesForBatch` 的边要真的落进落盘的那份画布。"""
    await service.replace_canvas(
        canvas=_canvas(
            [
                {
                    "id": "src",
                    "type": "image",
                    "positions": {"freeform": {"x": 100, "y": 100}},
                    "size": {"width": 350, "height": 350},
                }
            ]
        ),
        source="internal",
    )
    row = _enroll(service, tmp_path, "one", {"width": 400, "height": 400})

    result = await add_nodes_and_group(
        service, source_node_id="src", asset_ids=[row["id"]]
    )

    on_disk = json.loads((tmp_path / "canvas.json").read_text(encoding="utf-8"))
    edges = [e for e in on_disk["edges"] if e["target"] == result["nodeIds"][0]]
    assert [e["source"] for e in edges] == ["src"]
    assert edges[0]["type"] == "derivation"


# ── C. 路由：`POST api/canvas/nodes-group` ─────────────────────────


@pytest.fixture
def client(tmp_path: Path):
    """真 `create_app`——接线在 `app.py`，夹具不自己装。"""
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client, app.state.canvas_service, tmp_path


def _seed_assets(service: Canvas, tmp_path: Path, count: int = 2) -> list[str]:
    ids = []
    for index in range(count):
        row = _enroll(service, tmp_path, f"a{index}", {"width": 400, "height": 400})
        ids.append(row["id"])
    return ids


def test_路由_成功回_201_且体里只有两个键(client):
    """`@Post("nodes-group")` **没有** `@HttpCode` → 落 POST 的默认状态码 **201**。
    本路由只声明路径与处理函数，不额外写状态码——没写就按 POST 的默认值走，
    这条用例钉的正是这个默认值。

    出网体是 `{ nodeIds, groupId }` 两个键——返回的是一个新对象字面量，
    `res.placeholderIds` 那个内部名字**不出网**。
    """
    test_client, service, tmp_path = client
    asset_ids = _seed_assets(service, tmp_path)

    response = test_client.post(
        "/api/canvas/nodes-group", json={"sourceNodeId": "src", "assetIds": asset_ids}
    )

    assert response.status_code == 201
    body = response.json()
    assert list(body.keys()) == ["nodeIds", "groupId"]
    assert len(body["nodeIds"]) == 2
    assert body["groupId"]


def test_路由_解析不出的资产静默丢弃后照样_201(client):
    """过滤在服务层——路由这一层看不到"丢弃"，只有少了的 nodeIds。"""
    test_client, service, tmp_path = client
    asset_ids = _seed_assets(service, tmp_path, count=1)

    response = test_client.post(
        "/api/canvas/nodes-group",
        json={"sourceNodeId": "src", "assetIds": [asset_ids[0], "查不到", "也没有"]},
    )

    assert response.status_code == 201
    body = response.json()
    assert len(body["nodeIds"]) == 1
    assert body["groupId"] is None


def test_路由_一个都解析不出_回_201_与双空(client):
    """空资产表回的是 `{nodeIds: [], groupId: null}`——一次**空操作**，不是错误。"""
    test_client, _service, _tmp = client

    response = test_client.post(
        "/api/canvas/nodes-group", json={"sourceNodeId": "src", "assetIds": ["nope"]}
    )

    assert response.status_code == 201
    assert response.json() == {"nodeIds": [], "groupId": None}


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"sourceNodeId": "", "assetIds": ["a"]},
        {"sourceNodeId": 42, "assetIds": ["a"]},
        {"sourceNodeId": None, "assetIds": ["a"]},
        {"sourceNodeId": "src"},
        {"sourceNodeId": "src", "assetIds": []},
        {"sourceNodeId": "src", "assetIds": "a"},
        {"sourceNodeId": "src", "assetIds": ["a", 1]},
        {"sourceNodeId": "src", "assetIds": ["a", None]},
    ],
)
def test_路由_形状闸四格都回_400(client, payload):
    """`AddNodesGroupDto` 的四条约束：

    | 字段 | 装饰器 | 挡什么 |
    |---|---|---|
    | `sourceNodeId` | `@IsString() @IsNotEmpty()` | 缺 / `""` / 非字符串 |
    | `assetIds` | `@IsArray() @ArrayMinSize(1) @IsString({each:true})` | 缺 / 空表 / 非数组 / 含非字符串项 |
    | `label` | `@IsOptional() @IsString()` | 非字符串 |
    | `layout` | `@IsOptional() @IsIn(["grid","vertical"])` | 表外的值 |

    `@IsNotEmpty` 的判据是 `value !== "" && value !== null && value !== undefined`
    ——所以 `""` 与 `null` **都**拒。
    """
    test_client, _service, _tmp = client

    response = test_client.post("/api/canvas/nodes-group", json=payload)

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"


@pytest.mark.parametrize("label", [42, True, ["x"], {"a": 1}])
def test_路由_标签不是字符串回_400(client, label):
    """`@Transform(normalizeGroupLabel)` 先跑，非字符串**不转换、直接穿过**，
    随后被 `@IsString()` 拒——所以是 400，不是"静默当成没给"。

    这是"类型语义伪装成语义等价"那一类：引擎那个 `normalizeGroupLabel`
    对非字符串回 `void 0`，直接拿它当闸用，`label: 42` 会变成一次
    "没有标签的 201"。
    """
    test_client, _service, _tmp = client

    response = test_client.post(
        "/api/canvas/nodes-group",
        json={"sourceNodeId": "src", "assetIds": ["a"], "label": label},
    )

    assert response.status_code == 400
    assert response.json()["message"] == "label must be a string"


def test_路由_标签_null_等同没给(client):
    """`@IsOptional()` 豁免 `null`（`value === null || value === undefined`
    就跳过校验），控制器也不带 `??` 兜底。"""
    test_client, service, tmp_path = client
    asset_ids = _seed_assets(service, tmp_path)

    response = test_client.post(
        "/api/canvas/nodes-group",
        json={"sourceNodeId": "src", "assetIds": asset_ids, "label": None},
    )

    assert response.status_code == 201
    assert response.json()["groupId"]


def test_路由_标签全空白_当归一化成没有(client):
    """`trimmed.length === 0 → return void 0`。

    组节点的 `data` 里**不该有 `label` 这个键**（`normalizeLabel` 回没有就不写，
    `canvas/group_ops.py` 的 `group_nodes_in_canvas` 里 `{"label": normalized_label}
    if normalized_label else {}`）。
    """
    test_client, service, tmp_path = client
    asset_ids = _seed_assets(service, tmp_path)

    response = test_client.post(
        "/api/canvas/nodes-group",
        json={"sourceNodeId": "src", "assetIds": asset_ids, "label": "  \t\n "},
    )

    group_id = response.json()["groupId"]
    on_disk = json.loads((tmp_path / "canvas.json").read_text(encoding="utf-8"))
    group = next(n for n in on_disk["nodes"] if n["id"] == group_id)
    assert "label" not in group["data"]


def test_路由_标签先_trim_再落进组节点(client):
    """`value.trim()`——**转换发生在校验之前**，落盘的是 trim 过的。"""
    test_client, service, tmp_path = client
    asset_ids = _seed_assets(service, tmp_path)

    response = test_client.post(
        "/api/canvas/nodes-group",
        json={"sourceNodeId": "src", "assetIds": asset_ids, "label": "  切片  "},
    )

    group_id = response.json()["groupId"]
    on_disk = json.loads((tmp_path / "canvas.json").read_text(encoding="utf-8"))
    group = next(n for n in on_disk["nodes"] if n["id"] == group_id)
    assert group["data"]["label"] == "切片"


@pytest.mark.parametrize("layout", ["horizontal", "GRID", "", 3, True])
def test_路由_布局表外的值回_400(client, layout):
    """`@IsIn(GROUP_LAYOUT_KINDS)`，而 `GROUP_LAYOUT_KINDS = ["grid","vertical"]`。

    ⚠️ **内层 `relayoutGroupChildren` 还认 `"horizontal"`**——内层合法、
    外层不合法。把 `horizontal` 补进这个表，"看起来更一致"，实际是把 DTO
    放开到校验表之外的值。
    """
    test_client, _service, _tmp = client

    response = test_client.post(
        "/api/canvas/nodes-group",
        json={"sourceNodeId": "src", "assetIds": ["a"], "layout": layout},
    )

    assert response.status_code == 400
    assert response.json()["message"] == "layout must be one of grid, vertical"


def test_路由_布局_null_与_grid_落出同一份坐标(client):
    """`body.layout ?? "grid"`——`??` 只挡 `null`/`undefined`，所以 `null` 落回 `"grid"`。

    判据取**两次跑的坐标完全相同**：一次 `layout: null`、一次 `layout: "grid"`，
    同一批资产、同一个源节点。这比"像不像网格"硬——后者要靠眼睛认形状，
    前者是同一性。**三张**（两张看不出 grid 与 vertical 的差别，理由见上面那段）。
    """
    test_client, service, tmp_path = client
    asset_ids = _seed_assets(service, tmp_path, count=3)

    def run(layout_payload: dict) -> list[dict]:
        response = test_client.post(
            "/api/canvas/nodes-group",
            json={"sourceNodeId": "src", "assetIds": asset_ids, **layout_payload},
        )
        assert response.status_code == 201
        return _child_positions(tmp_path, response.json()["nodeIds"])

    assert run({"layout": None}) == run({"layout": "grid"})
    assert run({"layout": None}) == run({})


def test_路由_坏_JSON_回_400_带_INVALID_JSON(client):
    """解析层的事归解析层——body 不是 JSON 文档时第一道闸还没轮到。"""
    test_client, _service, _tmp = client

    response = test_client.post(
        "/api/canvas/nodes-group",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json() == {"code": "INVALID_JSON"}


def test_路由_零长度_body_等同空对象(client):
    """`json.loads(raw) if raw else {}`——零长度 body 走空对象那条路，
    于是缺 `sourceNodeId` → 400。"""
    test_client, _service, _tmp = client

    response = test_client.post("/api/canvas/nodes-group", content=b"")

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"
