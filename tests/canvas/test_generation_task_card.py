"""起点：造一张「生成任务卡」—— 能被那道类型闸拾起、落盘之后 `model_id` 还在。

## 本件为什么存在（一句话）

我方画布上**今天没有任何办法"开一个生成任务"**——画布空空，点「跑这一组」什么也不会
发生：`is_reexecutable_generation_node` 那条链什么都缺不了，**就缺一个能被它拾起来的节点**。
本模块造那个节点。

## ★ 验收就一句：**造一张卡、落盘、再从盘上读回来 —— `data.model_id` 还在不在**

2026-10-26（P-283/P-286）之后，`model_id` / `prompt` / `params` 是**节点自有**的键：
本版没有资产库 meta 层，保存时不许裁（共享键表
`src/canvas/asset_projected_data_keys.json` 里 `prune=false`）。所以：

- 头号用例仍然必须**从盘上读回来**（不是读内存里那个对象）——内存那道只能回答
  "我刚写进去什么"，回答不了"裁剪表放它过去了吗"；
- 节点**带 `assetId`** 时这三格也必须还在（P-286 的真实形态：产物卡有资产行）——
  这一条由下面第 2 节的正面用例钉住；
- 卡上构造器不写 `assetId`（`src/canvas/validate.py` 的 `validate_field_types`：
  缺键放行；键在就必须是非空 `str`）——那是新卡的形状，不再与裁剪表有关。

反面那一格同等重要（「反向也要有牙」）：这张表**仍在工作**——给同一个节点挂上
`assetId` 之后，仍属资产投影的 `backend` **必须被裁掉**。防将来有人"顺手"把整张表删空。

## 卡形

- 构造器写 `{id, type, positions, data, size, isEmpty}` 六键，键次序进画布文件字节；
- 尺寸按类型分支：图片按比例算、视频用硬表、音频走类型默认表，文本写死
  `TEXT_CARD_DEFAULT_SIZE`、**不碰比例**；
- `isEmpty` 是**节点顶层**的键（显式哨兵），`data` 里没有这一格。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from canvas.generation_task_card import (
    build_generation_task_node,
    is_empty_generation_task_node,
)
from canvas.group_execution import is_reexecutable_generation_node
from canvas.media_node import add_node
from canvas.models import empty_canvas
from canvas.node_size import (
    AUDIO_CARD_SIZE,
    IMAGE_CARD_DEFAULT_SIZE,
    TEXT_CARD_DEFAULT_SIZE,
    VIDEO_EMPTY_CARD_SIZE,
    empty_size_from_ratio,
)
from canvas.service import Canvas

# ── 夹具 ─────────────────────────────────────────────────────────


def _canvas_path(tmp_path: Path) -> Path:
    return tmp_path / "canvas.json"


async def _service(canvas_path: Path) -> Canvas:
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=empty_canvas(), source="renderer")
    return service


def _read_persisted(canvas_path: Path) -> dict[str, Any]:
    """★ **从盘上读回来** —— 绕开服务的缓存与刚写进去的那个内存对象。

    这是本件头号用例的判据本体：读内存只能证明"我写进去了什么"，
    回答不了"裁剪表放它过去了吗"（裁剪发生在 `_persist_pipeline` 的 ② 步，
    写盘用的是裁剪**后**的那一份，`src/canvas/service.py` 的 `Canvas._persist_pipeline`）。
    """
    return json.loads(canvas_path.read_text(encoding="utf-8"))


def _node_by_id(canvas: dict[str, Any], node_id: str) -> dict[str, Any]:
    for node in canvas["nodes"]:
        if node["id"] == node_id:
            return node
    raise AssertionError(f"盘上没有这个节点：{node_id}（盘上共 {len(canvas['nodes'])} 个）")


# ══════════════════════════════════════════════════════════════════
# 1. ★★ 头号用例：造卡 → 落盘 → 从盘上读回来
# ══════════════════════════════════════════════════════════════════


async def test_头号用例_落盘之后_model_id_还在(tmp_path: Path) -> None:
    """★★ **本件的验收就是这一条。**

    造卡 → 落盘 → **从盘上把字节读回来** ⇒ `data.model_id` 还在、**没有 `assetId` 键**、
    `isEmpty is True`。三样缺一条，这一件就是没做成（不许说"基本可用"）。
    """
    canvas_path = _canvas_path(tmp_path)
    service = await _service(canvas_path)

    result = await service.create_generation_task_card(
        node_type="image", model_id="comfyui-t2i-v1"
    )
    node_id = result["nodeId"]

    disk = _read_persisted(canvas_path)
    node = _node_by_id(disk, node_id)

    assert node["data"]["model_id"] == "comfyui-t2i-v1"
    assert "assetId" not in node, "带 assetId 的节点会在写盘时被裁掉 data.model_id"
    assert node["isEmpty"] is True
    assert node["type"] == "image"


async def test_落盘之后节点还过得了那道类型闸(tmp_path: Path) -> None:
    """★ 能被拾起：**用那个真函数验**（`src/canvas/group_execution.py` 的 `is_reexecutable_generation_node`），
    不是自己写一套判据，也**不是**拿内存里那个节点验。
    """
    canvas_path = _canvas_path(tmp_path)
    service = await _service(canvas_path)

    result = await service.create_generation_task_card(
        node_type="image", model_id="m1"
    )

    disk = _read_persisted(canvas_path)
    node = _node_by_id(disk, result["nodeId"])
    assert is_reexecutable_generation_node(node) is True


async def test_卡落进的是画布当前那个_mode(tmp_path: Path) -> None:
    """`positions` 按**画布自己的 mode** 分键。

    Why 不能写死 `workflow`：写侧 `src/canvas/position_canonical.py` 的
    `canonicalize_canvas_positions` 会把非法 mode 键**整个丢掉**，写死的结果是在自由画布上
    新建的卡读回来 `positions: {}`——前端 `web/src/canvas/useCanvasDocument.ts` 的
    `projectNode` 那句 `positions[mode] ?? {x:0,y:0}` 就把它摆到原点。
    """
    canvas_path = _canvas_path(tmp_path)
    service = await _service(canvas_path)
    freeform = empty_canvas()
    freeform["mode"] = "freeform"
    await service.replace_canvas(canvas=freeform, source="renderer")

    result = await service.create_generation_task_card(
        node_type="image", model_id="m1", position={"x": 17, "y": 23}
    )

    node = _node_by_id(_read_persisted(canvas_path), result["nodeId"])
    assert node["positions"] == {"freeform": {"x": 17, "y": 23}}


async def test_不给位置时落在那个默认点(tmp_path: Path) -> None:
    """不给位置时落在 `{ x: 100, y: 100 }`——构造器的兜底点。"""
    canvas_path = _canvas_path(tmp_path)
    service = await _service(canvas_path)
    result = await service.create_generation_task_card(node_type="image", model_id="m1")
    node = _node_by_id(_read_persisted(canvas_path), result["nodeId"])
    assert node["positions"]["workflow"] == {"x": 100, "y": 100}


# ══════════════════════════════════════════════════════════════════
# 2. ★ 两向都要有牙：挂上资产之后 model_id 仍在、backend 仍被裁
# ══════════════════════════════════════════════════════════════════


async def test_给同一张卡挂上资产之后_model_id_仍在(tmp_path: Path) -> None:
    """★ P-286 的真实形态：产物任务卡**带资产行**，`model_id` 不许被裁。

    做法刻意贴着头号用例：同一个服务、同一个落盘路径，只多给节点一个 `assetId`
    键。本版没有资产库 meta 层 ⇒ `model_id` 剪了就没有任何回填路径，产物卡会
    丢掉「重新生成」入口。
    """
    canvas_path = _canvas_path(tmp_path)
    service = await _service(canvas_path)
    result = await service.create_generation_task_card(node_type="image", model_id="m1")

    canvas = await service.get_canvas()
    node = _node_by_id(canvas, result["nodeId"])
    node["assetId"] = "asset-1"  # 只有这一处不同：从"空卡"变成"有资产的卡"

    await service.replace_canvas(canvas=canvas, source="internal")

    persisted = _node_by_id(_read_persisted(canvas_path), result["nodeId"])
    assert persisted["data"]["model_id"] == "m1", (
        "P-286 回归——节点带资产时 model_id 被裁掉了，产物卡的「重新生成」入口会消失"
    )


async def test_给同一张卡挂上资产之后_backend_仍被裁(tmp_path: Path) -> None:
    """★ 反向牙：裁剪表**不是被一刀切删空**——仍属资产投影的键照旧工作。

    `backend` 的权威在资产行（本版唯一执行者缺省值同值），所以有 assetId 时仍剪。
    这一条与头号用例合起来才是完整判据：单看正面用例，"裁剪表根本没跑"也能全绿。
    """
    canvas_path = _canvas_path(tmp_path)
    service = await _service(canvas_path)
    result = await service.create_generation_task_card(
        node_type="video", model_id="h3_t2v", backend="comfyui"
    )

    canvas = await service.get_canvas()
    node = _node_by_id(canvas, result["nodeId"])
    node["assetId"] = "asset-1"

    await service.replace_canvas(canvas=canvas, source="internal")

    persisted = _node_by_id(_read_persisted(canvas_path), result["nodeId"])
    assert persisted["data"]["model_id"] == "h3_t2v"
    assert "backend" not in persisted["data"], (
        "裁剪表没生效——节点带资产时仍属资产投影的 backend 必须被裁掉"
    )


async def test_给同一张卡挂上资产之后_prompt_params_与三参考桶仍在(tmp_path: Path) -> None:
    """★ P-283/P-286 的真实形态：产物卡带 assetId，用户写下的生成数据不许被裁。

    Why 单列：同节已有的「落盘之后 … 都还在」两条用的是**没有 assetId** 的卡，
    裁剪分支根本不会进——2026-10-27 假绿补牙实测：后端重剪六键的刀下，那两条
    仍绿。这一条把 assetId 挂上，走 `_persist_pipeline` 的真实裁剪分支，读的是
    盘上字节，不是内存对象。
    """
    canvas_path = _canvas_path(tmp_path)
    service = await _service(canvas_path)
    result = await service.create_generation_task_card(
        node_type="video", model_id="h3_t2v"
    )

    canvas = await service.get_canvas()
    node = _node_by_id(canvas, result["nodeId"])
    node["assetId"] = "asset-1"
    node["data"].update(
        {
            "prompt": "屋顶追逐，实拍质感",
            "params": {"duration": "10", "resolution": "768P"},
            "referenceImageIds": ["img-1"],
            "referenceVideoIds": ["vid-1"],
            "referenceAudioIds": ["aud-1"],
        }
    )

    await service.replace_canvas(canvas=canvas, source="internal")

    persisted = _node_by_id(_read_persisted(canvas_path), result["nodeId"])
    assert persisted["data"]["model_id"] == "h3_t2v"
    assert persisted["data"]["prompt"] == "屋顶追逐，实拍质感"
    assert persisted["data"]["params"] == {"duration": "10", "resolution": "768P"}
    assert persisted["data"]["referenceImageIds"] == ["img-1"]
    assert persisted["data"]["referenceVideoIds"] == ["vid-1"]
    assert persisted["data"]["referenceAudioIds"] == ["aud-1"]


# ══════════════════════════════════════════════════════════════════
# 3. 造出来的卡长什么样（逐键钉住）
# ══════════════════════════════════════════════════════════════════


def test_卡的键次序按契约定序() -> None:
    """键次序固定为 `id / type / positions / data / size / isEmpty`。

    键次序进的是画布文件的字节（与 `src/canvas/media_node.py` 的 `build_media_node`
    同一判据）。
    """
    node = build_generation_task_node(
        node_id="n1", node_type="image", model_id="m1"
    )
    assert list(node.keys()) == ["id", "type", "positions", "data", "size", "isEmpty"]


def test_卡上没有_assetId_这个键() -> None:
    """★ 连 `assetId: None` 都不行：`src/canvas/validate.py` 的 `validate_field_types` 的 `assetId` 判定是"键在就必须是 str"。

    这一条与头号用例是**两条**：那条读盘上的字节，这条钉构造器当场就不写它
    （盘上少一个键也可能是别处删的）。
    """
    node = build_generation_task_node(
        node_id="n1", node_type="image", model_id="m1"
    )
    assert "assetId" not in node


def test_isEmpty_在顶层且是真() -> None:
    """`isEmpty` 是**节点顶层**的显式哨兵。

    ★ 反例同一条：`data` 里**没有** `isEmpty`。
    """
    node = build_generation_task_node(
        node_id="n1", node_type="image", model_id="m1"
    )
    assert node["isEmpty"] is True
    assert "isEmpty" not in node["data"]


def test_model_id_落在_data_里() -> None:
    node = build_generation_task_node(
        node_id="n1", node_type="video", model_id="wf-9"
    )
    assert node["data"] == {"model_id": "wf-9"}


def test_节点不带来源边也不带其它键() -> None:
    """这张卡是**起点**：没有来源节点、没有 `meta`、没有 `groupId`。

    来源边在**别处**补；本件不碰边（产物回来那条「新建节点 ＋ 一条推导边」的形状由
    `src/engines/canvas_materializer.py` 的 `CanvasMaterializer` 管，本件不动它）。
    """
    node = build_generation_task_node(
        node_id="n1", node_type="audio", model_id="m1"
    )
    assert set(node) == {"id", "type", "positions", "data", "size", "isEmpty"}


# ══════════════════════════════════════════════════════════════════
# 4. 四种类型各一遍（尺寸各按类型）
# ══════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    "node_type,expected_size",
    [
        ("image", IMAGE_CARD_DEFAULT_SIZE),
        ("video", VIDEO_EMPTY_CARD_SIZE),
        ("audio", AUDIO_CARD_SIZE),
        ("text", TEXT_CARD_DEFAULT_SIZE),
    ],
)
def test_四种类型的尺寸(node_type: str, expected_size: dict[str, int]) -> None:
    """四种类型都能建，尺寸各按类型：
    image `empty_size_from_ratio("1:1")` → 350×350、video `VIDEO_EMPTY_CARD_SIZE` → 350×280、
    audio `default_node_size_for_type("audio")` → 350×150、
    text 写死 `TEXT_CARD_DEFAULT_SIZE` → **400×600**（用户 2026-10-28 拍板的产品值）。
    """
    node = build_generation_task_node(
        node_id="n1", node_type=node_type, model_id="m1"
    )
    assert node["size"] == expected_size


@pytest.mark.parametrize("node_type", ["image", "video", "audio", "text"])
def test_四种类型都过得了那道闸(node_type: str) -> None:
    """类型闸放行的是这四种（`_REEECUTABLE_NODE_TYPES`），而这四种也正是本件造得出来的。"""
    node = build_generation_task_node(
        node_id="n1", node_type=node_type, model_id="m1"
    )
    assert is_reexecutable_generation_node(node) is True


def test_文本卡默认尺寸_用户拍板为产品值() -> None:
    """用户 2026-10-28 拍板：文本卡落位 footprint = **400×600**。

    断言写死产品值：常量一旦被改回 350×500，这里红。
    """
    node = build_generation_task_node(
        node_id="n1", node_type="text", model_id="m1"
    )
    assert node["size"] == {"width": 400, "height": 600}
    assert TEXT_CARD_DEFAULT_SIZE == {"width": 400, "height": 600}


def test_文本卡不吃比例() -> None:
    """★ **文本那一支根本不看 `aspectRatio`**（只写 `size` / `isEmpty` / `data`，
    不做比例换算）。

    ⇒ 于是"调用方给了比例"这件事在 text 上**无声地不生效**。本件把它钉住
    （不是"忘了传"），另在路由那一层登记。
    """
    node = build_generation_task_node(
        node_id="n1", node_type="text", model_id="m1", aspect_ratio="16:9"
    )
    assert node["size"] == TEXT_CARD_DEFAULT_SIZE
    assert "aspectRatio" not in node["data"]


def test_音频卡也不吃比例() -> None:
    """★ 音频那一支**比例连看都不看**，而视频是看的（只是尺寸另有硬表）。
    两者别混成一条。
    """
    audio = build_generation_task_node(
        node_id="n1", node_type="audio", model_id="m1", aspect_ratio="16:9"
    )
    assert audio["size"] == AUDIO_CARD_SIZE
    assert "aspectRatio" not in audio["data"]

    video = build_generation_task_node(
        node_id="n2", node_type="video", model_id="m1", aspect_ratio="16:9"
    )
    assert video["size"] == VIDEO_EMPTY_CARD_SIZE
    assert video["data"]["aspectRatio"] == "16:9"


def test_图片卡的默认比例是_1_1() -> None:
    """图片卡默认比例是 `"1:1"`，其它类型不带默认比例。

    Why：方图是"创建提交"里那张卡的默认占位——否则 popover 初始的 1:1 会多出一条
    只加比例、不改变可见卡片的撤销记录。
    """
    node = build_generation_task_node(
        node_id="n1", node_type="image", model_id="m1"
    )
    assert node["data"]["aspectRatio"] == "1:1"


def test_图片卡的尺寸跟着比例走() -> None:
    node = build_generation_task_node(
        node_id="n1", node_type="image", model_id="m1", aspect_ratio="16:9"
    )
    assert node["size"] == {"width": 350, "height": 197}
    assert node["data"]["aspectRatio"] == "16:9"


# ══════════════════════════════════════════════════════════════════
# 5. `empty_size_from_ratio` —— 四条兜底
# ══════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("ratio", [None, "", "auto", "AUTO", "  ", "乱写", 5, True])
def test_比例解不出来就回图片默认方图(ratio: Any) -> None:
    """四级兜底：假值 → `"auto"` → 解析失败 → 尺寸算不出时回默认方图。

    ⚠️ **一处登记的实现边界**：**非字符串**的真值（`5` / `true`）在这里回默认方图，
    而不是当场抛。这是防御性取舍（工程规范第 5 条）——经路由到不了这一格（DTO 先挡）。
    """
    assert empty_size_from_ratio(ratio) == dict(IMAGE_CARD_DEFAULT_SIZE)


def test_比例解得出来就按它算() -> None:
    assert empty_size_from_ratio("16:9") == {"width": 350, "height": 197}
    assert empty_size_from_ratio("1:1") == dict(IMAGE_CARD_DEFAULT_SIZE)


def test_比例算不出尺寸时回默认方图() -> None:
    """`computeNodeSize(...) ?? IMAGE_CARD_DEFAULT_SIZE`——`0` 开头的比例在解析那里就被拒。"""
    assert empty_size_from_ratio("0:9") == dict(IMAGE_CARD_DEFAULT_SIZE)


# ══════════════════════════════════════════════════════════════════
# 6. 构造器的防御（工程规范第 5 / 6 条）
# ══════════════════════════════════════════════════════════════════


@pytest.mark.parametrize("bad", ["", None, 5, ["m1"], False])
def test_model_id_不是非空字符串就拒绝(bad: Any) -> None:
    """构造器自己也判一道：`data.model_id` 是那张卡**唯一的**承重字段
    （`is_reexecutable_generation_node` 的最后一行就是它），空串等于造了一张假卡。
    """
    with pytest.raises((TypeError, ValueError)):
        build_generation_task_node(node_id="n1", node_type="image", model_id=bad)


@pytest.mark.parametrize("bad", ["", None, "placeholder", "table", "group", "sticker", "file"])
def test_类型不在四种里就拒绝(bad: Any) -> None:
    """`placeholder` / `table` / `group` / `sticker` / `file` 都过不了那道闸——
    造它们等于造一张**永远拾不起来**的卡。
    """
    with pytest.raises((TypeError, ValueError)):
        build_generation_task_node(node_id="n1", node_type=bad, model_id="m1")


def test_节点_id_不给就自己生成() -> None:
    """不给节点 id 也要能建，且两次不同（服务端自动生成）。"""
    first = build_generation_task_node(node_type="image", model_id="m1")
    second = build_generation_task_node(node_type="image", model_id="m1")
    assert first["id"] and second["id"]
    assert first["id"] != second["id"]


# ══════════════════════════════════════════════════════════════════
# 7. `backend` / `prompt` 两格（验收路径批 C＋D：把这两个键交给解析链）
# ══════════════════════════════════════════════════════════════════


def test_backend_给了就落进_data() -> None:
    """`data.backend` 是 backend 三级定夺的**第一级**（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node`）。

    Why 落在卡上：写盘裁剪表 `src/canvas/constants.py` 的
    `ASSET_PROJECTED_DATA_KEYS`（共享键表 `src/canvas/asset_projected_data_keys.json`）里
    仍有 `backend`——它只在**节点带资产**时才被剥掉（归属挪去资产行），说明节点数据
    模型本来就有这一格。
    """
    node = build_generation_task_node(
        node_id="n1", node_type="video", model_id="h3_t2v", backend="comfyui"
    )
    assert node["data"]["backend"] == "comfyui"


def test_backend_不给就不写这个键() -> None:
    """可选键：**不给**（键缺席）与"给了个空串"不是一回事。

    空串那一格在下面被拒（它是 JS 假值 ⇒ 会静默落回兜底 backend）。
    """
    node = build_generation_task_node(
        node_id="n1", node_type="video", model_id="h3_t2v"
    )
    assert "backend" not in node["data"]


@pytest.mark.parametrize("bad", ["", "   ", 5, ["comfyui"], True])
def test_backend_不是非空字符串就拒绝(bad: Any) -> None:
    """空串/全空白在 `CanvasGroupExecutor.dispatch_node` 里是**JS 假值** ⇒ 静默落到下一级
    （`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node`：`isinstance(str) and is_truthy(...)`）。

    那正是"写卡的人写了、链上却当没写"这个病——所以在**造卡那一刻**响亮地拒，
    而不是让它跑成一个看不出所以然的 `unsupported-backend`（工程规范第 5 / 6 条）。

    ⚠️ 只收 `ValueError`：构造器的三处入参校验（`_require_node_type` /
    `_require_model_id` / 本条）都抛 `ValueError`。写成 `(TypeError, ValueError)`
    会让"这个参数名根本不存在"（`TypeError`）也算过——本条当场变成一条**假绿**。
    """
    with pytest.raises(ValueError):
        build_generation_task_node(
            node_id="n1", node_type="video", model_id="h3_t2v", backend=bad
        )


def test_prompt_给了就落进_data() -> None:
    """`data.prompt` 是 `dispatch_node` 读提示词的那一格（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node`）。"""
    node = build_generation_task_node(
        node_id="n1", node_type="video", model_id="h3_t2v", prompt="屋顶追逐，实拍质感"
    )
    assert node["data"]["prompt"] == "屋顶追逐，实拍质感"


def test_prompt_不给就不写这个键() -> None:
    node = build_generation_task_node(
        node_id="n1", node_type="video", model_id="h3_t2v"
    )
    assert "prompt" not in node["data"]


@pytest.mark.parametrize("bad", [5, ["p"], True, {"prompt": "x"}])
def test_prompt_不是字符串就拒绝(bad: Any) -> None:
    """`dispatch_node` 对非字符串的 prompt 按**空串**读（`typeof === "string"`，
    `src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node`）——不在这里拦，就是一次静默的"提示词没进去"。

    ⚠️ 同 `backend` 那条：只收 `ValueError`（`TypeError` 会把"参数名不存在"也算过）。
    """
    with pytest.raises(ValueError):
        build_generation_task_node(
            node_id="n1", node_type="video", model_id="h3_t2v", prompt=bad
        )


async def test_落盘之后_backend_与_prompt_都还在(tmp_path: Path) -> None:
    """★ 与头号用例同形、读的是**盘上的字节**：`backend` 仍在裁剪表
    `src/canvas/constants.py` 的 `ASSET_PROJECTED_DATA_KEYS` 里（有 assetId 才剥），
    `prompt` 已按 P-283 停剪（共享键表 `src/canvas/asset_projected_data_keys.json` 的
    `prune=false`）——所以"我写进去了"回答不了"裁剪表放它过去了吗"。
    """
    canvas_path = _canvas_path(tmp_path)
    service = await _service(canvas_path)

    result = await service.create_generation_task_card(
        node_type="video",
        model_id="h3_t2v",
        backend="comfyui",
        prompt="屋顶追逐，实拍质感",
    )

    node = _node_by_id(_read_persisted(canvas_path), result["nodeId"])
    assert node["data"]["backend"] == "comfyui"
    assert node["data"]["prompt"] == "屋顶追逐，实拍质感"


# ══════════════════════════════════════════════════════════════════
# E 族四件批（2026-10-01）· 参考 id 四个桶与 params 落卡
# ══════════════════════════════════════════════════════════════════


async def test_落盘之后_参考_id_与_params_都还在(tmp_path: Path) -> None:
    """与头号用例同一判据（**从盘上读回来**）：`referenceImageIds` 与 `params`
    都不在裁剪表 `src/canvas/constants.py` 的 `ASSET_PROJECTED_DATA_KEYS` 里
    （共享键表 `src/canvas/asset_projected_data_keys.json` 的 `prune=false`），
    卡又没有 `assetId` ⇒ 两格必须原样回来。"""
    canvas_path = _canvas_path(tmp_path)
    service = await _service(canvas_path)

    result = await service.create_generation_task_card(
        node_type="image",
        model_id="h3_t2v",
        reference_ids={"referenceImageIds": ["a-1", "a-2"], "referenceTextIds": ["t-1"]},
        params={"order": "1"},
    )
    node = _node_by_id(_read_persisted(canvas_path), result["nodeId"])

    assert node["data"]["referenceImageIds"] == ["a-1", "a-2"]
    assert node["data"]["referenceTextIds"] == ["t-1"]
    assert node["data"]["params"] == {"order": "1"}


def test_参考_id_空表不写键() -> None:
    """与占位卡那一条同形（`src/canvas/placeholder_lifecycle.py` 的 `add_placeholder`
    可选键写入：非空才写）——空表写进去只是噪声（执行器读空表与缺席同结果）。"""
    node = build_generation_task_node(
        node_type="image",
        model_id="m1",
        reference_ids={"referenceImageIds": [], "referenceVideoIds": None},
    )
    assert "referenceImageIds" not in node["data"]
    assert "referenceVideoIds" not in node["data"]


def test_参考_id_桶名只许那四个() -> None:
    """桶名不是自由文本——写错的桶名（`referenceImages`）执行器**永远读不到**。"""
    with pytest.raises(ValueError):
        build_generation_task_node(
            node_type="image", model_id="m1", reference_ids={"referenceImages": ["a"]}
        )


def test_参考_id_非映射与非法项都拒() -> None:
    """外部输入先校验（工程规范底线第 6 条）：非映射、非数组都当场拒。"""
    with pytest.raises(ValueError):
        build_generation_task_node(
            node_type="image", model_id="m1", reference_ids=["a-1"]
        )
    with pytest.raises(ValueError):
        build_generation_task_node(
            node_type="image", model_id="m1", reference_ids={"referenceImageIds": "a-1"}
        )


def test_params_非对象拒_空对象不写() -> None:
    with pytest.raises(ValueError):
        build_generation_task_node(node_type="image", model_id="m1", params=[1, 2])
    node = build_generation_task_node(node_type="image", model_id="m1", params={})
    assert "params" not in node["data"]


def test_四个桶的键次序按常量表() -> None:
    """次序照 `src/canvas/placeholder_lifecycle.py` 的 `add_placeholder` 那处字面量
    （image → video → audio → text）。"""
    node = build_generation_task_node(
        node_type="video",
        model_id="m1",
        reference_ids={
            "referenceTextIds": ["t"],
            "referenceImageIds": ["i"],
            "referenceAudioIds": ["a"],
        },
    )
    keys = [key for key in node["data"] if key.startswith("reference")]
    assert keys == ["referenceImageIds", "referenceAudioIds", "referenceTextIds"]


def test_同_id_再建一次画布上不会变成两张() -> None:
    """`add_node` 按 id 幂等（`src/canvas/media_node.py` 的 `add_node`）：
    **已在那儿的那个节点说了算**。

    Why 钉这一条（它是本件之外的一格，但会被本件踩到）：路由那层**没有幂等键**——
    重发一次请求就是造第二张卡（有意的：每按一次"加号"就是一张新卡）。
    但同一个 id **不许**在画布上变成两个节点：那样删除举证与详情查询会各看各的。

    Why 断言的是"原样不动"而不是"至少有一个"：`add_node` 对同 id 是**整个不加**
    （不是替换——覆盖会把服务端拥有的状态抹掉）。所以旧的那个必须**一个字节都没变**。
    """
    existing = build_generation_task_node(
        node_id="n-fixed", node_type="image", model_id="m-old"
    )
    canvas = empty_canvas()
    canvas["nodes"] = [existing]

    newcomer = build_generation_task_node(
        node_id="n-fixed", node_type="video", model_id="m-new"
    )
    added = add_node(canvas, newcomer)

    assert added["nodes"] == [existing]
    assert added["nodes"][0]["data"]["model_id"] == "m-old"


# ══════════════════════════════════════════════════════════════════
# H10：`is_empty_generation_task_node` 的三条负分支
# ══════════════════════════════════════════════════════════════════


def _empty_task_node(**overrides: Any) -> dict[str, Any]:
    node: dict[str, Any] = {
        "id": "task-1",
        "type": "image",
        "isEmpty": True,
        "data": {"model_id": "image-flow"},
    }
    node.update(overrides)
    return node


@pytest.mark.parametrize(
    ("label", "node", "expected"),
    [
        ("空生成卡_可复用", _empty_task_node(), True),
        ("类型不符_不可复用", _empty_task_node(type="video"), False),
        ("model_id缺失_不可复用", _empty_task_node(data={}), False),
        ("model_id空白_不可复用", _empty_task_node(data={"model_id": "  "}), False),
        ("有path无assetId_不可复用", _empty_task_node(data={"model_id": "m", "path": "media/x.png"}), False),
        ("顶层assetId_不可复用", _empty_task_node(assetId="asset-1"), False),
        ("data.assetId_不可复用", _empty_task_node(data={"model_id": "m", "assetId": "asset-1"}), False),
    ],
)
def test_空生成卡判据_三负分支逐格(
    label: str, node: dict[str, Any], expected: bool
) -> None:
    """H10：类型不符／model_id 缺失／已有旧资产都不能被当成可复用空卡。

    Why 单列：这三条一旦误判为 True，`replace_node_id` 会覆盖用户已有媒体。
    """
    assert is_empty_generation_task_node(node, "image") is expected, label


# ══════════════════════════════════════════════════════════════════
# E96-Ⅴ-8：`replace_node_id` 指向**已有生成卡**时复用原卡（不是空卡才复用）
# ══════════════════════════════════════════════════════════════════


def _existing_generation_card(node_id: str, **overrides: Any) -> dict[str, Any]:
    """一张已经出过图的生成卡：旧资产引用、位置、尺寸、生成身份与执行痕迹都在。"""
    node: dict[str, Any] = {
        "id": node_id,
        "type": "image",
        "positions": {"workflow": {"x": 240.0, "y": 360.0}},
        "size": {"width": 350, "height": 350},
        "assetId": "asset-old",
        "data": {
            "name": "old.png",
            "path": "media/old.png",
            "description": "旧资产",
            "model": "old-model",
            "model_id": "old-model-id",
            "prompt": "旧提示词",
            "params": {"old": "1"},
            "backend": "comfyui",
            "referenceImageIds": ["ref-old"],
            # 卡面比例是**已有卡的状态**，不是本次请求输入（`/api/generate/*`
            # 的 DTO 没有这一格）——复用时必须原样保留。
            "aspectRatio": "16:9",
            "status": "failed",
            "errorMessage": "上一轮失败",
            "retryPayload": {"kind": "image"},
            "generationTaskReceipt": {"taskId": "old-task"},
        },
    }
    node.update(overrides)
    return node


async def test_已有生成卡_复用原卡且只改输入_旧资产与位置保留(
    tmp_path: Path,
) -> None:
    """E96-Ⅴ-8：非空生成卡也复用它自己——**提交前绝不清旧资产**。

    判据分三组：

    - **原样保留**：`id` / 顶层 `assetId` / `positions` / `size` / `aspectRatio`
      与旧资产投影（`name` / `path` / `description` / `model`）——提交失败时旧图仍可见；
    - **本次请求为准**：`model_id` / `prompt` / `params` 覆盖；
    - **缺席即删**：请求没给的可选输入（这里是 `backend` 与参考 id）与上一轮的
      执行痕迹（`status` / `errorMessage` / `retryPayload` / 回执）全部清掉。

    改坏了怎么红：退回"非空卡就新建下游卡" ⇒ 盘上 2 个节点；提交前清卡 ⇒
    `assetId` / `path` 没了；保留上轮 optional 输入 ⇒ `referenceImageIds` 还在；
    把构造器的新卡默认比例写进 patch ⇒ `aspectRatio` 从 `16:9` 变 `1:1`。
    """
    canvas_path = _canvas_path(tmp_path)
    service = await _service(canvas_path)
    source = _existing_generation_card("card-existing")
    canvas = empty_canvas()
    canvas["nodes"] = [source]
    await service.replace_canvas(canvas=canvas, source="internal")

    result = await service.create_generation_task_card(
        node_type="image",
        model_id="flux3_klein_t2i",
        prompt="本轮提示词",
        params={"order": "2"},
        replace_node_id="card-existing",
    )

    assert result["nodeId"] == "card-existing"
    persisted = _read_persisted(canvas_path)
    assert len(persisted["nodes"]) == 1
    refilled = _node_by_id(persisted, "card-existing")
    # 原样保留：位置/尺寸/旧资产引用
    assert refilled["positions"] == source["positions"]
    assert refilled["size"] == source["size"]
    assert refilled["assetId"] == "asset-old"
    assert refilled["data"]["name"] == "old.png"
    assert refilled["data"]["path"] == "media/old.png"
    # 比例没给 ⇒ 保留卡面原值（构造器的 1:1 只属于新建卡/空卡）
    assert refilled["data"]["aspectRatio"] == "16:9"
    # 本次请求为准
    assert refilled["data"]["model_id"] == "flux3_klein_t2i"
    assert refilled["data"]["prompt"] == "本轮提示词"
    assert refilled["data"]["params"] == {"order": "2"}
    # 缺席即删 + 执行痕迹清掉
    for key in (
        "backend",
        "referenceImageIds",
        "status",
        "errorMessage",
        "retryPayload",
        "generationTaskReceipt",
    ):
        assert key not in refilled["data"], key


async def test_已有生成卡_显式给比例才覆盖(tmp_path: Path) -> None:
    """调用方**显式**给 `aspect_ratio` 时，复用分支才改旧卡比例。

    与上一条合起来才是完整判据：都不测就分不清"永远保留旧值"与"永远用构造器值"
    ——前者会让用户改不了卡面比例，后者就是这次逮到的回归。
    """
    canvas_path = _canvas_path(tmp_path)
    service = await _service(canvas_path)
    canvas = empty_canvas()
    canvas["nodes"] = [_existing_generation_card("card-existing")]
    await service.replace_canvas(canvas=canvas, source="internal")

    result = await service.create_generation_task_card(
        node_type="image",
        model_id="flux3_klein_t2i",
        aspect_ratio="9:16",
        replace_node_id="card-existing",
    )

    assert result["nodeId"] == "card-existing"
    refilled = _node_by_id(_read_persisted(canvas_path), "card-existing")
    assert refilled["data"]["aspectRatio"] == "9:16"


async def test_不可重跑的生成卡_不复用_仍新建下游卡(tmp_path: Path) -> None:
    """源卡不可重跑（`status` 落在五态里）⇒ 不强行执行它，保持"新建下游卡"。

    改坏了怎么红：把"同类型"当成复用判据 ⇒ 会去 `execute_node` 一张在途卡
    （`GroupExecutionBadRequest`），或把请求输入写在它身上。
    """
    canvas_path = _canvas_path(tmp_path)
    service = await _service(canvas_path)
    source = _existing_generation_card(
        "card-loading",
        data={"model_id": "old-model-id", "status": "loading"},
    )
    canvas = empty_canvas()
    canvas["nodes"] = [source]
    await service.replace_canvas(canvas=canvas, source="internal")

    result = await service.create_generation_task_card(
        node_type="image",
        model_id="flux3_klein_t2i",
        replace_node_id="card-loading",
    )

    assert result["nodeId"] != "card-loading"
    persisted = _read_persisted(canvas_path)
    assert len(persisted["nodes"]) == 2
    assert _node_by_id(persisted, "card-loading") == source


async def test_源卡不存在_仍新建下游卡(tmp_path: Path) -> None:
    """`replace_node_id` 指向画布上没有的 id ⇒ 不瞎猜，照旧建一张新卡。"""
    canvas_path = _canvas_path(tmp_path)
    service = await _service(canvas_path)

    result = await service.create_generation_task_card(
        node_type="image",
        model_id="flux3_klein_t2i",
        replace_node_id="card-missing",
    )

    persisted = _read_persisted(canvas_path)
    assert len(persisted["nodes"]) == 1
    assert result["nodeId"] == persisted["nodes"][0]["id"]
    assert result["nodeId"] != "card-missing"
