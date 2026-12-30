"""起点：造一张「生成任务卡」——能被那道类型闸拾起、落盘之后 `model_id` 还在。（任务 9 第 1 段）

## 这一件为什么存在（一句话）

本仓画布上**今天没有任何办法"开一个生成任务"**：画布空空，点「跑这一组」什么也不会
发生——`isReexecutableGenerationNode` 那条链什么都缺不了，**就缺一个能被它拾起来的
节点**（`group_execution.is_reexecutable_generation_node`）。本模块造
那个节点。

## ★ 验收就一句：**造一张卡、落盘、再从盘上读回来 —— `data.model_id` 还在不在**

（P-283/P-286）之后，`model_id` / `prompt` / `params` 是**节点自有**的键：
本版没有资产库 meta 层，写盘时不许裁（共享键表
`src/canvas/asset_projected_data_keys.json` 的 `prune=false`；判据仍在
`prune.py` 的 `_prune_node_data`，生效点 `service._persist_pipeline` 第 ② 步）。所以：

- 卡上构造器仍不写 `assetId`——新卡没有资产行；且 `validate.py` 对 `assetId` 走的是
  "**缺键放行；键在就必须是 `str`，`null` 不满足**"，写 `None` 会抛
  `CanvasInvalidSaveRejectedError`（409）。这与裁剪表无关，是形状契约；
- 判据必须**从盘上读回来**（`tests/canvas/test_generation_task_card.py` 的头号用例）。
  读内存里那个对象只能证明"我写进去了什么"，回答不了"裁剪表放它过去了吗"；
- 反面牙改用仍属资产投影的 `backend`：节点带 `assetId` 时它必须被裁（见同文件
  第 2 节），防将来有人把整张表删空。

## 形状

建卡形状：`{id, type, positions:{[mode]:…}, data, …size, …isEmpty}`。

⚠️ **`isEmpty` 是节点顶层的键，不是 `data.isEmpty`**：`validate.py` 判的也是顶层（`isinstance(v, bool)`）。

## 三处刻意不同

1. **位置键用画布自己的 `mode`，不是写死的 `workflow`**。`mode` 就是**当前画布的模式**。
   写侧 `canonicalize_positions` 会把**非法 mode 键整个丢掉**（静默），写死 `workflow`
   的结果是在自由画布上新建的卡读回来 `positions: {}`，前端 `toNode`
   那句 `positions[mode] ?? {x:0,y:0}` 就把它摆到原点。
   （⚠️ 这与 `media_node.build_media_node` 写死 `workflow` **不是**同一件事：
   那一条是**资产路径**，用的是 `CanvasMode.Workflow` 那个字面量。）
2. **节点 id 由服务端生成，调用方不能指定**。服务端这一侧让调用方指定 id 等于给了它
   一个覆盖别人节点的机会（`add_node` 对同 id 是**整个不加**，撞上就静默丢一张卡）。
3. **入参在构造器里先校验**（类型、非空 `model_id`、位置两个有限数）。多这一道是为了
   让"造一张拾不起来的卡"在**造之前**就被挡住，而不是造完之后静默躺在那儿。

## "没做成"的定义（写死在注释里，省得下一轮各自解释）

**造出来的卡落盘之后 `model_id` 没了、或者过不了那道闸（`is_reexecutable_generation_node`），
这一件就是没做成。** 不许说"基本可用"、不许说"就这一格特殊"——那张卡的全部意义就是
被那条链拾起来，拾不起来等于没造。
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any, Final

from .constants import EMPTY_CANVAS_MODE
from .models import CanvasNode
from .node_size import (
    TEXT_CARD_DEFAULT_SIZE,
    VIDEO_EMPTY_CARD_SIZE,
    default_node_size_for_type,
    empty_size_from_ratio,
)
from .position_canonical import VALID_CANVAS_MODES
from .value_semantics import trim_text, is_truthy

# 造得出来的四种类型。**与那道闸放行的集合是同一个集合**
# （`group_execution._REEECUTABLE_NODE_TYPES`）——两边将来各自漂开，
# 造出来的卡就会有一半是拾不起来的。
GENERATION_TASK_NODE_TYPES: Final = ("image", "video", "audio", "text")

# 不给位置时的兜底点 `{x: 100, y: 100}`。
DEFAULT_CARD_POSITION: Final = {"x": 100, "y": 100}

# 图片卡的默认比例。理由：方图是"创建提交"里那张卡的默认占位——否则 popover
# 初始按 1:1 取尺寸会多出一条只加比例、不改可见卡片的撤销记录。
IMAGE_DEFAULT_ASPECT_RATIO: Final = "1:1"


class GenerationTaskNodeNotCreatedError(RuntimeError):
    """写完之后**在权威文件里找不到刚建的这张卡**。

    Why 是 500 不是 404：这不是"调用方找错了东西"，是服务端那句"我写好了"**说错了**。
    报 404 会让调用方去改一个没写错的入参（与 `TextNodeNotCreatedError` 同一条理由）。
    """

    def __init__(self, node_id: str) -> None:
        super().__init__(f"generation task node not found after creation: id={node_id}")
        self.node_id = node_id


def is_generation_task_node_type(value: Any) -> bool:
    """这一格类型造不造得出来（＝那道闸放不放行的那四种）。

    Why 提成公开判据、由**路由与构造器共用**：两处各写一份判据，
    将来就会有一边收了四种、另一边收五种——而多发的那一种会一路走到
    `is_reexecutable_generation_node` 才被拒，报出的地方离出错的地方十万八千里。
    """
    return isinstance(value, str) and value in GENERATION_TASK_NODE_TYPES


def is_non_empty_text(value: Any) -> bool:
    """**非空**（且不是全空白）的字符串 —— `model_id` 与 `backend` 共用的同一个判据。

    判据：是字符串，且按 JS 的 `trim` 规则去掉首尾空白后不为空——**全空白不算有值**，
    因为那是拿一个看不见的值去换一次生成。

    ⚠️ `trim_text` 而不是 Python 的 `strip()`：JS 的 `trim` 认 U+FEFF（BOM）、不认
    U+001C-001F 与 U+0085（见 `node_size` 那张对照表）。差一格就是「该拒的收了」。

    Why 提成**共用**谓词而不是每格各写一份：这两格在链上是同一种承重——
    空串在 `dispatch_node` 里都是 JS 假值（`model_id` 那一格直接读不出 backend，
    `backend` 那一格静默落到下一级，`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node`）。
    """
    return isinstance(value, str) and trim_text(value) != ""


def is_generation_task_model_id(value: Any) -> bool:
    """`model_id` 合不合法：**非空字符串**（判据见 `is_non_empty_text`）。"""
    return is_non_empty_text(value)


def is_empty_generation_task_node(value: Any, node_type: Any = None) -> bool:
    """这张节点能不能被一次新生成复用：同媒体类型的**空生成卡**。

    Why 同时要求顶层 `isEmpty`、非空 `model_id` 与无任何旧资产：空卡可以原地长出自己的
    第一份产物；已有 `path/assetId` 的媒体卡必须保留，不能因为 `replace_node_id`
    指向它就把旧内容覆盖掉（E96 的“保留源、只去掉中间空卡”边界）。
    """
    if not isinstance(value, Mapping) or value.get("isEmpty") is not True:
        return False
    if node_type is not None and value.get("type") != node_type:
        return False
    data = value.get("data")
    if not isinstance(data, Mapping) or not is_generation_task_model_id(data.get("model_id")):
        return False
    return not any(
        is_truthy(candidate)
        for candidate in (value.get("assetId"), data.get("assetId"), data.get("path"))
    )


def is_generation_task_backend(value: Any) -> bool:
    """`backend` 合不合法：**非空字符串**（与 `model_id` 同一个判据）。

    读侧那一级判的是 JS 真值（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node`）：空串/全空白会**静默**
    落到 `resolve_backend` 那一级——写卡的人以为自己指定了后端，链上却当没写。
    """
    return is_non_empty_text(value)


def _require_node_type(node_type: Any) -> str:
    """类型必须在四种里，否则响亮地拒绝。"""
    if not is_generation_task_node_type(node_type):
        raise ValueError(
            f"generation task node type must be one of "
            f"{GENERATION_TASK_NODE_TYPES}, got {node_type!r}"
        )
    return node_type


def _require_model_id(model_id: Any) -> str:
    """`model_id` 必须是非空字符串（判据见 `is_generation_task_model_id`）。"""
    if not is_generation_task_model_id(model_id):
        raise ValueError(
            f"generation task model_id must be a non-empty string, got {model_id!r}"
        )
    return model_id


def _require_optional_backend(backend: Any) -> str | None:
    """`backend` 可选；**给了就必须是非空字符串**（`None` ＝ 没给）。

    Why 空串也拒、而不是"空串按没给处理"：读侧那一级判的是 JS 真值
    （`group_execution.py` 的 `CanvasGroupExecutor.dispatch_node` 里那句
    `is_truthy(data_backend)`），空串会**静默**落到 `resolve_backend`
    那一级——写卡的人以为自己指定了后端，链上却当没写。
    """
    if backend is None:
        return None
    if not is_generation_task_backend(backend):
        raise ValueError(
            f"generation task backend must be a non-empty string, got {backend!r}"
        )
    return backend


def _require_optional_prompt(prompt: Any) -> str | None:
    """`prompt` 可选；**给了就必须是字符串**（`None` ＝ 没给；**空串收下**）。

    Why 不要求非空：读侧早就把空串的语义定死了——`dispatch_node` 对非空字符串以外的
    一律按 `""` 读（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node`），而空串在 image / audio 上原样带、
    在 video 上省略（同文件 `CanvasGroupExecutor._run_generator_inner`，三种处置本就不同，别统一）。
    在这一层再加一条"非空"，就是给同一条链装两套不一样的判据。
    Why 非字符串仍然要拦：读侧只认字符串，会把 `5` / `["x"]` 也读成 `""`
    ——与上一条同样静默。
    """
    if prompt is None:
        return None
    if not isinstance(prompt, str):
        raise ValueError(f"generation task prompt must be a string, got {prompt!r}")
    return prompt


def _require_node_id(node_id: Any) -> str:
    if not isinstance(node_id, str) or node_id == "":
        raise ValueError(f"generation task node id must be a non-empty string, got {node_id!r}")
    return node_id


def _require_mode(mode: Any) -> str:
    """`positions` 的键只能是两个合法 mode 之一，否则**退回默认 mode**。

    Why 不抛：`mode` 来自**画布文件自己**（不是本仓入参）——一个手改坏的文件不该让
    建卡整条挂掉。退回默认的结果是"卡建出来了，位置按 workflow 记"，
    而写死的坏 mode 会被 `canonicalize_positions` 静默丢掉（`positions: {}`），
    那是**同一格里更坏的一种**：卡还在，位置没了，还没有一句日志。
    """
    if isinstance(mode, str) and mode in VALID_CANVAS_MODES:
        return mode
    return EMPTY_CANVAS_MODE


# 参考素材那四个键（**数据键名常量**，不是桶名）：执行器读的就是这四个
# （`src/canvas/group_execution.py` 的 `CanvasGroupExecutor._reference_paths`），占位卡那一条写进去的也是它们
# （`placeholder_lifecycle.py` 的 `add_placeholder` 的 `placeholder_data` 构造）。次序照那一处的字面量。
REFERENCE_ID_DATA_KEYS: Final = (
    "referenceImageIds",
    "referenceVideoIds",
    "referenceAudioIds",
    "referenceTextIds",
)

# 复用空卡时以本次请求为准的可选输入：本次没给就抹掉旧值，不能静默套用上轮参数。
GENERATION_TASK_REQUEST_DATA_KEYS: Final = (
    "backend",
    "prompt",
    "params",
    *REFERENCE_ID_DATA_KEYS,
)
# 原地回填只清执行痕迹、保留生成输入与用户命名；不迁移旧资产隐藏版本那一层。
GENERATION_TASK_TRANSIENT_DATA_KEYS: Final = (
    "status",
    "errorMessage",
    "errorReason",
    "retryPayload",
    "generationTaskReceipt",
    "estimatedRemainingWaitMinutes",
    "cloudTraceId",
    "cloudTaskId",
    "providerTaskId",
    "generationAttemptId",
)


def _require_reference_ids(reference_ids: Any) -> dict[str, list[str]]:
    """参考素材 id 那一格：`None` ＝ 没给；给了就必须是「四个数据键 → 字符串数组」。

    Why 只收这四个键、且**只写非空表**：与占位卡那一条同形
    （`placeholder_lifecycle.py` 的 `add_placeholder` 可选键写入：`isinstance(value, list) and value` 才写）——
    空表写进去会多出一堆 `referenceImageIds: []`，而执行器读它那一跳
    （`read_string_array`）对空表与缺席同结果，多写的只是噪声。
    """
    if reference_ids is None:
        return {}
    if not isinstance(reference_ids, Mapping):
        raise ValueError(
            f"generation task reference_ids must be a mapping, got {reference_ids!r}"
        )
    resolved: dict[str, list[str]] = {}
    for key, value in reference_ids.items():
        if key not in REFERENCE_ID_DATA_KEYS:
            raise ValueError(
                f"generation task reference id key must be one of "
                f"{REFERENCE_ID_DATA_KEYS}, got {key!r}"
            )
        if value is None:
            continue
        if not isinstance(value, (list, tuple)):
            raise ValueError(
                f"generation task {key} must be a list of asset ids, got {value!r}"
            )
        cleaned = [item for item in value if isinstance(item, str) and item != ""]
        if cleaned:
            resolved[key] = cleaned
    return resolved


def build_generation_task_node(
    *,
    node_type: Any,
    model_id: Any,
    node_id: Any = None,
    position: Any = None,
    mode: Any = EMPTY_CANVAS_MODE,
    aspect_ratio: Any = None,
    backend: Any = None,
    prompt: Any = None,
    params: Any = None,
    reference_ids: Any = None,
) -> CanvasNode:
    """造一张**空着的**生成任务卡（还没跑、也没有资产）。

    键次序固定为 **id / type / positions / data / size / isEmpty**——建卡路径上
    `size` 与 `isEmpty` 两者恒在。

    `aspect_ratio` 是**可选的覆盖值**：给了字符串就用它；没给时图片落方图 `"1:1"`、
    其它类型没有比例（渲染器"上次用过参数"那一跳本仓没有，等价于没有值）。

    三处**别扭行为，钉住而不是"修好"**：

    1. **文本卡完全不看比例**（文本那一支不经过媒体尺寸计算）⇒ 传了也不生效，
       尺寸恒为 **400×600**（用户定案；本仓有意取 400×600）。
    2. **音频卡也不看比例**（尺寸走 `default_node_size_for_type("audio")`）⇒
       传了也不生效，尺寸恒为 350×150。
    3. **图片卡"没给比例"与"给了空串"落到同一个尺寸**（都是方图）**但数据不同**：
       没给 → `data.aspectRatio = "1:1"`；空串 → `data` 里没有比例键（JS 真值判）。
       两格别合并。

    `backend` / `prompt` 是**可选的两格数据**（验收路径批接通写侧）：

    - 判据、`None` 与空串怎么分，见 `_require_optional_backend` / `_require_optional_prompt`；
    - 为什么落在**卡**上：这两格都是 `dispatch_node` 本来就按**节点数据**读的
      （`group_execution.py` 的 `CanvasGroupExecutor.dispatch_node` 读 `data.prompt`、
      同一件里读 `data.backend` 当 backend 三级定夺的第一级）
      ——缺的只是"写卡的人没写"。P-283/P-286 之后 `prompt` 已停剪（节点自有）；
      `backend` 仍在共享键表 `asset_projected_data_keys.json` 里，有 assetId 时会被裁。
    """
    resolved_type = _require_node_type(node_type)
    resolved_model_id = _require_model_id(model_id)
    resolved_backend = _require_optional_backend(backend)
    resolved_prompt = _require_optional_prompt(prompt)
    resolved_reference_ids = _require_reference_ids(reference_ids)
    if params is None:
        resolved_params: dict[str, Any] | None = None
    else:
        if not isinstance(params, Mapping):
            raise ValueError(
                f"generation task params must be an object, got {params!r}"
            )
        resolved_params = dict(params) if len(params) > 0 else None
    resolved_node_id = (
        str(uuid.uuid4()) if node_id is None else _require_node_id(node_id)
    )
    resolved_position = position if position is not None else dict(DEFAULT_CARD_POSITION)

    # ── data：`model_id` 恒在，`backend` / `prompt` / `aspectRatio` 按入参 ──
    # ★ 两格都是**读侧本来就在读**的键（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_node` 读 prompt、
    # 读 backend 第一级）——本文件接的是**写侧**那一头（验收路径批）。P-283/P-286 之后 `prompt` 是节点自有（共享键表
    # `asset_projected_data_keys.json` 的 `prune=false`），`backend` 仍属资产投影。
    data: dict[str, Any] = {"model_id": resolved_model_id}
    if resolved_backend is not None:
        data["backend"] = resolved_backend
    if resolved_prompt is not None:
        data["prompt"] = resolved_prompt
    # 参考素材与参数（E 族四件批）：执行器读的四个 id 桶（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor._reference_paths`）
    # 与 `data.params`（同文件 `read_string_record`）——两处都是**读侧本来就在读**
    # 的键，这里接的是写侧那一头（与 backend/prompt 同一批的理由）。
    for key in REFERENCE_ID_DATA_KEYS:
        value = resolved_reference_ids.get(key)
        if value:
            data[key] = value
    if resolved_params is not None:
        data["params"] = resolved_params
    if resolved_type == "text":
        # 文本那一支不碰比例（见 docstring 第 1 条）。
        size = dict(TEXT_CARD_DEFAULT_SIZE)
    elif resolved_type == "audio":
        # 音频那一支给尺寸、不给比例（见 docstring 第 2 条）。
        # `default_node_size_for_type("audio")` 就是 AUDIO_CARD_SIZE——用这个调用
        # 而不是直接引常量，是为了让"这一支走的是类型默认表"看得见。
        size = default_node_size_for_type(resolved_type)
    else:
        ratio = (
            aspect_ratio
            if isinstance(aspect_ratio, str)
            else (IMAGE_DEFAULT_ASPECT_RATIO if resolved_type == "image" else None)
        )
        # 视频的尺寸是硬表、比例只记在 data 里；图片的尺寸跟着比例算。
        size = (
            dict(VIDEO_EMPTY_CARD_SIZE)
            if resolved_type == "video"
            else empty_size_from_ratio(ratio)
        )
        # **JS 真值判**：空串与 None 都不写键（见 docstring 第 3 条）。
        if is_truthy(ratio):
            data["aspectRatio"] = ratio

    return {
        "id": resolved_node_id,
        "type": resolved_type,
        "positions": {_require_mode(mode): resolved_position},
        "data": data,
        "size": size,
        # 顶层的显式哨兵：**这张卡是空的，还没开始生成**。
        # 它不是本仓或前端算出来的——建卡那一刻就写死为真，与有没有资产无关。
        "isEmpty": True,
    }


__all__ = [
    "DEFAULT_CARD_POSITION",
    "GENERATION_TASK_NODE_TYPES",
    "IMAGE_DEFAULT_ASPECT_RATIO",
    "REFERENCE_ID_DATA_KEYS",
    "GenerationTaskNodeNotCreatedError",
    "build_generation_task_node",
    "is_generation_task_backend",
    "is_generation_task_model_id",
    "is_generation_task_node_type",
    "is_non_empty_text",
]
