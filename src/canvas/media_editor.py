r"""图片编辑／超分族的「选轨」缝：在本地轨与云轨之间选一个执行体。

## 缝切在哪一层

本模块不实现编辑能力，只提供三样东西：

- 操作记录表（`OPERATION_SPECS`）：每条操作名、产物媒体类型、输入角色、是否后置、
  本地轨要跑的工作流 id；
- 统一的数据形状（`MediaInput`／`MediaEditJob`／`MediaEditResult`）与错误族；
- 选轨口 `resolve_media_editor`：参数 → env `MEDIA_EDIT_PROVIDER` → 缺省本地轨。

路由 / DTO / 回体 / 状态码 / 错误面属于对外契约；**"挑哪条轨去执行"归本文件**
（一个 Protocol ＋ 两个实现 ＋ 一个选轨口）。

## ★★ 第三个选轨口（**要先问调度者**）

本仓已有两个选轨口：`canvas/asr_transcriber.py` 的 `ASR_PROVIDER` 与
`canvas/tts_synthesizer.py` 的 `TTS_PROVIDER`。本文件**再开第三个**：`MEDIA_EDIT_PROVIDER`。
（★ 引用按「路径 ＋ 符号名」写，不钉行号——那两个文件由另一条链维护。）

- **没并成一个**（三族各自的接口签名、错误族、依赖都不同；并成一个口＝把三族绑在一起，
  改一族要动三族）。本文件要交的正是"一个选轨口"：不开口就没有插头。
  ⇒ **在此显式记录为待裁项**：第三个口是否长期保留，待调度定夺。
- 缺省轨＝`local`：本树不带云凭据，而"可接开源模型"那一半在本机是能真跑的。

## 这一族**新出来**的四格（ASR／TTS 两条轨里没有，本文件必须自己定）

1. **输入有两种承载形态**：文件路径与 **base64 data URI**（`image_data_uri`／
   `mask_data_uri`／`reference_image_data_uri`）。ASR／TTS 两条轨**只吃路径**。
2. **一次请求 N 个产物**：`layer-decompose` 回 `asset_ids[]`／`node_ids[]`／`group_id`
   ——那两条轨全是单路径。
3. **落点因此也有两种形态**：单产物（`output_path`）与多产物（`output_dir`）。
4. **一条操作在云轨内部还有第二把判据**：`redraw` 按**入参 `model`** 分岔
   nano-banana 与 Seedream ⇒ 选轨是**两种粒度**：族级（本文件的 env）＋
   单条入参级（云适配器自己认，见 `canvas/media_editor_cloud.py`）。

## 本文件的边界

- 本文件与两个适配器**只落插头**：不装模型、不连云端、不跑显卡。
- 13 条操作**全在本文件的记录表里**（插头覆盖）；**2 条后置只留位置**——路由不建，
  且两个适配器都会**响亮拒绝**跑它们（`deferred` 那一格）：
  `enhance-video-mediakit`／`erase-subtitle-mediakit`。
- **本地轨的工作流名已全部落盘**：
  `qwen_image_edit`／`qwen_image_outpaint`／`iopaint_erase`／`birefnet_remove_bg`／
  `qwen_image_layered`／`realesrgan_enhance`／`flashvsr_upscale`／`h3_lipsync` 均有
  图 ＋ 货单；图像线另有 `flux3_klein_{t2i,outpaint,redraw,erase,remove_bg}`。
  没录的工作流会让本地轨响亮失败，不假装成功。

## 与 ASR／TTS 两条轨的**分工**（别把它们并成一个口）

| 族 | 接口 | 选轨口的 env |
|---|---|---|
| 语音识别 | `AsrTranscriber.transcribe` | `ASR_PROVIDER` |
| 语音合成／音色 | `TtsSynthesizer`（四方法） | `TTS_PROVIDER` |
| **本族（图片编辑／超分）** | `MediaEditOperator.run` | `MEDIA_EDIT_PROVIDER` |
"""

from __future__ import annotations

import base64
import logging
import os
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Protocol, runtime_checkable

from canvas.media_asset_record import (  # 清洗件与唯一化口径**只此一份**（DRY）
    MAX_DEDUP_SUFFIX,
    sanitize_filename,
    sanitize_filename_preserving_spaces,
)
from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)


# ── 选轨口（env；与 `ASR_PROVIDER`／`TTS_PROVIDER` 同形）────────────────

ENV_MEDIA_EDIT_PROVIDER: Final = "MEDIA_EDIT_PROVIDER"

TRACK_CLOUD: Final = "cloud"
TRACK_LOCAL: Final = "local"

# 缺省轨＝本地：本树不带云凭据（云轨必然失败），而"可接开源模型"那一半在本机
# 是能真跑的。**本文件自定**。
DEFAULT_TRACK: Final = TRACK_LOCAL

VALID_TRACKS: Final[tuple[str, ...]] = (TRACK_LOCAL, TRACK_CLOUD)


# ── 操作名（对外契约；漂一个字符就是两套口径）──────────────────────────
#
# 11 条「要做」（已建路由）＋ 2 条「后置」（插头覆盖、路由不建）。
# `super-resolution` 与 `video-upscale` 两条都已建路由。
# `text-edit`（图片文字编辑）与 `move-object` 同族，绑 `qwen_image_edit`；
# 重绘的 FLUX3 绑定不因此改变。

OPERATION_LIP_SYNC: Final = "lip-sync"
OPERATION_ENHANCE_IMAGE: Final = "enhance-image"
OPERATION_ERASE: Final = "erase"
OPERATION_REDRAW: Final = "redraw"
OPERATION_OUTPAINT: Final = "outpaint"
OPERATION_MOVE_OBJECT: Final = "move-object"
# 图片文字编辑：框出要改的字（可选）＋ 描述改成什么。本文件新增的操作，
# 同类里只有擦除/重绘两族。
OPERATION_TEXT_EDIT: Final = "text-edit"
OPERATION_REMOVE_BACKGROUND: Final = "remove-background"
OPERATION_LAYER_DECOMPOSE: Final = "layer-decompose"

OPERATION_SUPER_RESOLUTION: Final = "super-resolution"
OPERATION_ENHANCE_VIDEO_MEDIAKIT: Final = "enhance-video-mediakit"
OPERATION_VIDEO_UPSCALE: Final = "video-upscale"
OPERATION_ERASE_SUBTITLE_MEDIAKIT: Final = "erase-subtitle-mediakit"

IMPLEMENTED_OPERATIONS: Final[tuple[str, ...]] = (
    OPERATION_LIP_SYNC,
    OPERATION_ENHANCE_IMAGE,
    OPERATION_ERASE,
    OPERATION_REDRAW,
    OPERATION_OUTPAINT,
    OPERATION_MOVE_OBJECT,
    OPERATION_TEXT_EDIT,
    OPERATION_REMOVE_BACKGROUND,
    OPERATION_LAYER_DECOMPOSE,
    # 视频超分两条轨：本地 FlashVSR ／ 云 H3 原生超分。
    OPERATION_SUPER_RESOLUTION,
    OPERATION_VIDEO_UPSCALE,
)

DEFERRED_OPERATIONS: Final[tuple[str, ...]] = (
    OPERATION_ENHANCE_VIDEO_MEDIAKIT,
    OPERATION_ERASE_SUBTITLE_MEDIAKIT,
)

# 擦除没有提示词时的缺省指令：FLUX3 承担全部图像功能。
# Why 缺省句必须存在：`flux3_klein_erase` 是**无框纯指令**版，`pos.text` 在模板里是
# 空串（实读 `comfyui-workflows/flux3_klein_erase.json`），而它**不消费** `bboxes`／
# `bbox` ——没有提示词就等于"没有目标的擦除"。旧 IOPaint 轨按框/蒙版修补、不读提示词，
# 因此该句只对声明 `prompt` 落点的 FLUX3 工作流生效（由本地适配器补，C4.2）。
# IOPaint 的货单把 `prompt` 列为 `ignored_params`——**只有用户真给了提示词时**才如实
# 上屏"没消费"；适配器补的默认句不进 job.params、也不作为 ignored 上屏（真被消费时
# `applied_params` 报 `prompt`）。
DEFAULT_ERASE_PROMPT: Final = (
    "Erase the selected object and reconstruct the area from the surrounding background."
)


# ── 输入角色 ────────────────────────────────────────────────────────────
#
# 角色决定**适配器把它绑到工作流的哪个参数名**（本地轨）／**上传时挂哪个用途**（云轨）：
#   第 1 个某角色 ⇒ 键就是角色名；第 n 个（n≥2）⇒ `<角色>_<n>`。
#   ★ 移物已改成「单图＋位置描述」，当前**没有**哪条操作要两路同角色输入；绑定规则
#   本身仍保留（它是通用约定，测试 `test_两路输入_第二个绑到_source_2` 钉着）。
# ★ 这是本文件自定的绑定约定：工作流的货单（`.manifest.json`）要按它声明参数名。

INPUT_ROLE_SOURCE: Final = "source"
INPUT_ROLE_MASK: Final = "mask"
INPUT_ROLE_REFERENCE: Final = "reference"
INPUT_ROLE_AUDIO: Final = "audio"

VALID_INPUT_ROLES: Final[tuple[str, ...]] = (
    INPUT_ROLE_SOURCE,
    INPUT_ROLE_MASK,
    INPUT_ROLE_REFERENCE,
    INPUT_ROLE_AUDIO,
)

# 第二个及以后的同角色输入，键名后缀（`source` → `source_2` → `source_3`）。
INPUT_KEY_ORDINAL_SEPARATOR: Final = "_"
INPUT_KEY_FIRST_ORDINAL: Final = 1


# ── 媒体类型与落点扩展名 ────────────────────────────────────────────────
#
# ★ 本文件对 `src/engines/` 的引用**只写符号名、不写行号**：那一层由另一条链维护，
# 行号钉上去会漂。
#
# `media_asset_record` 的 `EXT_MAP` 只有 `video`/`audio`，本族产的是**图片**
# （`layer-decompose` 明写 `output_format:"png"`）⇒ 扩展名表由本文件补一份，
# 口径与 ASR 那一族补 `.srt` 的做法一致（`server/routers/media_edit.py` 里
# 为 `.srt` 补扩展名的那条注释）。

MEDIA_TYPE_IMAGE: Final = "image"
MEDIA_TYPE_VIDEO: Final = "video"

MEDIA_TYPE_EXTENSIONS: Final[Mapping[str, str]] = {
    MEDIA_TYPE_IMAGE: ".png",
    MEDIA_TYPE_VIDEO: ".mp4",
}

# 本地轨从 ComfyUI 取货时，产物按**界面组名**分格（`ComfyUIClient` 的
# `OutputFile.category`）——"图片"那一组叫 `images`，不是 `image`。
COMFYUI_IMAGE_CATEGORIES: Final[frozenset[str]] = frozenset({"images"})
COMFYUI_VIDEO_CATEGORIES: Final[frozenset[str]] = frozenset({"videos", "gifs"})

# 本地轨取货只认**产出**：ComfyUI history 的 `outputs` 里，LoadImage／LoadVideo 这类
# 加载节点会把自己的输入文件当 `type="input"` 的条目带回来（`animated: true` 时还
# 会归到 `videos` 组）。不过滤就会把输入预览也算成产物——超分曾因此数到 2 条 video
# 而判「落点只有一个…回了 2 个」必现失败（P-515）。生成引擎
# `engines/comfyui_engine.py` 有同一道过滤（`file.type != "output"`），两条链口径一致。
COMFYUI_OUTPUT_TYPES: Final[frozenset[str]] = frozenset({"output"})


# ── 失败面（与 ASR／TTS 两族同形分格）───────────────────────────────────
#
# ★ 本族「要做」的失败面**与「后置」相反**：
#   - 要做（已建路由）：**全抛** ⇒ 路由层一律出 500（非 `HttpException` 的抛，
#     由全局兜底处理）；
#   - 后置：**全 in-band ⇒ 201 ＋ `{ok:false,…}`**，且三键形状**各异**。
#   ⇒ 本文件只服务前者；后置两条**没有路由**（插头位置在记录表里）。
#   ⚠️ **两份失败面不许合并成一份**。


class MediaEditError(Exception):
    """本族所有失败的基类。路由层按它分格出网。"""


class MediaEditNotConfiguredError(MediaEditError):
    """这一段跑不起来（轨名不认识／云凭据没配／工作流没录）。句子必须能照着做。"""


class MediaEditUnsupportedError(MediaEditError):
    """这条轨做不了这件事（本地轨没有音频上传口／该操作是后置的／操作名不认识）。

    这一格是本文件新增的（既有接口只有云路）——**必须响亮**，不许假装成功。
    """


class MediaEditInvalidInputError(MediaEditError):
    """域内校验失败：句子保持对外契约里的既定措辞。

    例：空框 `SeedreamErase requires at least one valid bbox`、bbox token
    `SeedreamRedraw requires a valid <bbox>x1 y1 x2 y2</bbox> token`。
    ★ 这两句都是**抛**（不是 in-band）⇒ 出网仍是 500：不要因为"是用户输入的问题"
    就改成 400，那会改变对外形状。
    """


# ── 源图读不出来 ───────────────────────────────────────────────────────
#
# 码与文案都是**对外契约**：路由按码出网，前端按码查中文表。文案只写
# "发生了什么＋下一步"，**不带 PIL 异常名、路径或英文异常文本**——那些只进日志。
IMAGE_UNREADABLE_CODE: Final = "IMAGE_UNREADABLE"
IMAGE_UNREADABLE_MESSAGE: Final = (
    "这张图读不出来（文件可能已损坏、已被移动，或不是支持的图片格式）——"
    "换一张图片，或重新导出后再试。"
)


class MediaEditUnreadableImageError(MediaEditInvalidInputError):
    """源图在**读图这一跳**失败（坏文件／改后缀的非图片／读盘失败）。

    Why 单独一类且带 `code`：读图失败时 `PIL.UnidentifiedImageError` 会穿到
    `create_app` 的全局兜底，用户拿到裸 `INTERNAL_ERROR`。路由层按
    基类 `MediaEditError` 已经会出 500 三键；多带一个 `code` 让前端与排障能认出
    这一格，同时不改既有三键体的键集（只在**本类**上追加）。
    """

    code: Final = IMAGE_UNREADABLE_CODE


class MediaEditUpstreamError(MediaEditError):
    """远端服务那一跳失败了：**状态码跟着一起走**（留档用；路由层统一出 500）。

    缺省 502：远端给的答复不能用（同 `TtsUpstreamError` 的缺省口径）。
    """

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        self.status_code = status_code
        super().__init__(message)


# ── 本地轨前置条件错误：运行时／缺模型／缺节点，同一套结构字段 ──────────
# 与 `MediaEditUpstreamError` 不是一回事：那条是"远端回了话但结果不对"（500 三键），
# 这条是"根本没走到远端"（既有接口全走云、没有这一格）⇒ 本文件自定 503 ＋
# `{ok:false, code, message, hint}`；message/hint 里不塞 httpx 异常文本与 URL。

PRECONDITION_CODE_RUNTIME_NOT_RUNNING: Final = "runtime-not-running"
PRECONDITION_CODE_MODEL_MISSING: Final = "model-missing"
PRECONDITION_CODE_NODE_MISSING: Final = "node-missing"
# B2：加速件（BSA）明确不可用时，超分链在出网前拒绝；不是启动期全局拦截。
PRECONDITION_CODE_ACCELERATION_MISSING: Final = "acceleration-missing"
PRECONDITION_STATUS_CODE: Final = 503
PRECONDITION_VALUE_ECHO_LIMIT: Final = 80  # 模型名/节点名只需认出是哪一件

# ── ComfyUI 校验判词 → 三类前置（编辑链与生成链共用）────────────────────
# 判词形状来自 ComfyUI 校验器（`tests/engines/test_comfyui_client.py` 里的判词用例）：
# 缺节点 ⇒ `invalid_prompt` ＋ "Cannot execute because node X does not exist."；
# 缺模型 ⇒ `node_errors[].errors[].type="value_not_in_list"`，details 带 `ckpt_name: 'x' not in`；
# 只认这两种形状，认不出回 `None`（调用方走各自的远端错误，不硬造分类）。
# ★ 两个消费者（编辑链 `canvas/media_editor_local.py`、生成链 `engines/comfyui_engine.py`）
#   共用**这一份**判据——各写一份正是"同一个 ComfyUI 判词、两条链两种分类"的来路。
MISSING_NODE_PATTERN: Final = re.compile(
    r"because node\s+(?P<node>\S+)\s+does not exist", re.IGNORECASE
)
VALUE_NOT_IN_LIST_ERROR_TYPE: Final = "value_not_in_list"
VALUE_NOT_IN_LIST_DETAILS_PATTERN: Final = re.compile(
    r"^\s*(?P<input>[A-Za-z0-9_]+)\s*:\s*'(?P<value>[^']*)'\s+not in\s+"
)
# 模型加载器输入名（原生 + 常用自定义节点）；同时接受"值是模型文件后缀"这一支。
MODEL_INPUT_NAMES: Final[frozenset[str]] = frozenset({
    "ckpt_name", "unet_name", "diffusion_model_name", "vae_name", "clip_name",
    "clip_name1", "clip_name2", "clip_name3", "clip_name4", "lora_name",
    "control_net_name", "style_model_name", "gligen_name", "model_name",
    "upscale_model_name",
})
MODEL_FILE_SUFFIXES: Final[tuple[str, ...]] = (
    ".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".sft",
)


def missing_node_class(error_text: str | None) -> str | None:
    """从 ComfyUI 的 `invalid_prompt` 判词里取出缺的节点类名；认不出回 `None`。"""
    if not isinstance(error_text, str):
        return None
    match = MISSING_NODE_PATTERN.search(error_text)
    return match.group("node") if match is not None else None


def missing_model_name(node_errors: Any) -> str | None:
    """从 `node_errors` 的 `value_not_in_list` 里取出缺的模型名；认不出回 `None`。"""
    if not isinstance(node_errors, Mapping):
        return None
    for node_error in node_errors.values():
        if not isinstance(node_error, Mapping):
            continue
        errors = node_error.get("errors")
        if not isinstance(errors, list):
            continue
        for item in errors:
            if not isinstance(item, Mapping):
                continue
            if item.get("type") != VALUE_NOT_IN_LIST_ERROR_TYPE:
                continue
            details = item.get("details")
            if not isinstance(details, str):
                continue
            match = VALUE_NOT_IN_LIST_DETAILS_PATTERN.match(details)
            if match is None:
                continue
            input_name = match.group("input")
            value = match.group("value")
            if (
                input_name in MODEL_INPUT_NAMES
                or value.lower().endswith(MODEL_FILE_SUFFIXES)
            ):
                return value
    return None


def _precondition_echo(value: str) -> str:
    """远端判词里的名字 → 可安全上屏的短串（只留 basename、去控制字符：不带绝对路径）。"""
    leaf = value.replace("\\", "/").rsplit("/", 1)[-1]
    printable = "".join(character for character in leaf if character.isprintable())
    trimmed = trim_text(printable)
    if not trimmed:
        return "未知"
    return trimmed[:PRECONDITION_VALUE_ECHO_LIMIT]


class MediaEditPreconditionError(MediaEditError):
    """本地轨前置条件没满足（运行时／缺模型／缺节点）：同一套 `code`/`message`/`hint`，503。"""

    def __init__(self, *, code: str, message: str, hint: str) -> None:
        self.code = code
        self.message = message
        self.hint = hint
        self.status_code = PRECONDITION_STATUS_CODE
        super().__init__(message)

    @classmethod
    def runtime_not_running(cls) -> "MediaEditPreconditionError":
        """ComfyUI 连不上——句子里不带底层异常、地址或环境变量名，只给用户做得到的动作。

        Why 不写 `COMFYUI_BASE_URL`：环境变量名对用户没有意义，而且
        「把变量指向云卡」不是用户在界面上做得到的动作；这里只指向「环境」页里
        真实存在的按钮（`RuntimeEnvironmentPanel` 的「启动」/「安装运行环境」）。
        """
        return cls(
            code=PRECONDITION_CODE_RUNTIME_NOT_RUNNING,
            message="本地运行时未启动或不可达",
            hint="请先在「环境」页的「运行环境」里点「启动」（没装过先点「安装运行环境」），启动完成后再试一次。",
        )

    @classmethod
    def model_missing(cls, model_name: str) -> "MediaEditPreconditionError":
        """ComfyUI 校验判词说某个模型文件不在可选集里。"""
        name = _precondition_echo(model_name)
        return cls(
            code=PRECONDITION_CODE_MODEL_MISSING,
            message=f"本地工作流需要的模型没找到：{name}",
            hint=f"模型『{name}』不在当前运行时里：自建 ComfyUI 可放进 models 目录并选对文件名；托管运行时请在『模型包』里安装；或换用已装好的模型后重试。",
        )

    @classmethod
    def acceleration_missing(cls) -> "MediaEditPreconditionError":
        """超分需要 BSA 加速件，但当前运行时明确没有/不可用。

        Why 不放在启动期：普通编辑不依赖 BSA，启动期全局拦截会误伤全部后端；
        只在该作业真正要超分时拒绝，并给出用户做得到的动作。
        """
        return cls(
            code=PRECONDITION_CODE_ACCELERATION_MISSING,
            message="视频超分需要加速件，但当前运行时未安装或不可用",
            hint="请安装包含 BSA 加速件的运行时后再试；其他编辑功能不受影响。",
        )

    @classmethod
    def node_missing(cls, node_class: str) -> "MediaEditPreconditionError":
        """ComfyUI 校验判词说某个节点类没安装。"""
        name = _precondition_echo(node_class)
        return cls(
            code=PRECONDITION_CODE_NODE_MISSING,
            message=f"本地工作流需要的节点没安装：{name}",
            hint=f"该功能需要自定义节点『{name}』，当前运行时未提供；自建 ComfyUI 可安装该节点后重启；托管运行时请先换用其他功能或联系支持。",
        )


def precondition_from_submit(
    error_text: str | None, node_errors: Any
) -> MediaEditPreconditionError | None:
    """发活被拒时的判词 → 三类前置之一；认不出回 `None`。

    两处调用**共用同一判据**：编辑链（`canvas/media_editor_local.py`）与生成链
    （`engines/comfyui_engine.py`）都拿 ComfyUI 的同一份校验回体问这一句——判据只在
    这里定义，两条链才不会对同一句话给出两种分类。
    """
    node_class = missing_node_class(error_text)
    if node_class is not None:
        return MediaEditPreconditionError.node_missing(node_class)
    model_name = missing_model_name(node_errors)
    if model_name is not None:
        return MediaEditPreconditionError.model_missing(model_name)
    return None


# ── 记录表：一条操作长什么样 ────────────────────────────────────────────
#
# `local_workflow` ＝ 这条操作在**开源轨**上要跑的那条工作流 id（`comfyui-workflows/<id>.json`）。
# ★ 工作流 id 由本文件记录；没录的工作流会让本地轨在 `WorkflowLibrary.load` 那一跳
#   响亮失败（`MediaEditNotConfiguredError`）。


@dataclass(frozen=True)
class OperationSpec:
    """一条编辑操作的记录项（本文件自定；每条操作一份）。

    - `inputs`：这条操作**可能出现**的输入角色，**按落位顺序**（实际几路由作业决定：
      `redraw` 的 `mask`／`reference` 是可选的，`lip-sync` 的 `audio` 是必填的）；
    - `media_type`：产物的媒体类型（决定落点扩展名与本地轨取货时挑哪一组）；
    - `deferred`：是不是「后置」那两条（插头覆盖、**没有路由**）；
    - `local_workflow`：开源轨那条工作流的 id（见上面那段）。
    """

    operation: str
    media_type: str
    inputs: tuple[str, ...]
    deferred: bool
    local_workflow: str


OPERATION_SPECS: Final[Mapping[str, OperationSpec]] = {
    spec.operation: spec
    for spec in (
        OperationSpec(
            operation=OPERATION_LIP_SYNC,
            media_type=MEDIA_TYPE_VIDEO,
            inputs=(INPUT_ROLE_SOURCE, INPUT_ROLE_AUDIO),
            deferred=False,
            # ★ local_workflow 用 `h3_lipsync` 而不是 `h3_t2v`（**单开一条**）：
            # `h3_t2v` 是**在跑的能力**，不能因为给它加口型就把它变成「音频必需」
            # （t2v 那条提交本来可以不带音频）；而它本来也没有音频口。
            # 现件 `h3_lipsync` ＝ `h3_t2v` 的完整副本 ＋ `load_audio` ＋
            # `MiniMaxH3AddGuide` 音频锚点（`comfyui-workflows/h3_lipsync.json` 与其货单）。
            # `source`（对口型那路是**视频**——路由的 `LIP_SYNC_FIELDS`
            # （`src/server/routers/media_edit.py`）收 `video_path`）已落且已接线：
            # ① 货单 `comfyui-workflows/h3_lipsync.manifest.json` 的 `params.source`
            #    ＝`{"node": "load_video", "input": "file"}`；
            # ② 图 `comfyui-workflows/h3_lipsync.json`：`LoadVideo`（键 `load_video`）
            #    →`GetVideoComponents`（键 `video_components`，`video: ["load_video", 0]`）
            #    →`MiniMaxH3ReferenceToVideo`（键 `140:131`）的 `ref_videos.ref_video_0`。
            local_workflow="h3_lipsync",
        ),
        OperationSpec(
            operation=OPERATION_ENHANCE_IMAGE,
            media_type=MEDIA_TYPE_IMAGE,
            inputs=(INPUT_ROLE_SOURCE,),
            deferred=False,
            local_workflow="realesrgan_enhance",
        ),
        OperationSpec(
            operation=OPERATION_ERASE,
            media_type=MEDIA_TYPE_IMAGE,
            inputs=(INPUT_ROLE_SOURCE,),
            deferred=False,
            # ★ 用 `flux3_klein_erase`（无框纯指令版）：擦除路由有**可选** `prompt`
            # （缺省 `DEFAULT_ERASE_PROMPT`），由提示词描述目标。
            # 货单把 `bboxes`／`bbox` 声明为 ignored（无框版不消费框），本地适配器
            # 按货单的 `consumes_bbox` 判据**不映射框、也不虚报 bboxes 生效**。
            # 撤法：本行改回 `iopaint_erase`（框→蒙版）；适配器判据按货单走，无需改码。
            local_workflow="flux3_klein_erase",
        ),
        OperationSpec(
            operation=OPERATION_REDRAW,
            media_type=MEDIA_TYPE_IMAGE,
            inputs=(INPUT_ROLE_SOURCE, INPUT_ROLE_MASK, INPUT_ROLE_REFERENCE),
            deferred=False,
            # ★ 用 FLUX3 Klein 无框纯指令版：按提示词整图重渲染。框约束版受
            # ComfyUI API `CreateBoundingBoxes.editor_state` 限制，未跑通 ⇒
            # 本工作流**不消费框**，货单把 `bbox`／`mask` 声明为 ignored，
            # 回体随 `ignored_params` 上屏。
            # 撤法：本行改回 `qwen_image_edit`（框内重绘，走蒙版链）。
            local_workflow="flux3_klein_redraw",
        ),
        OperationSpec(
            operation=OPERATION_OUTPAINT,
            media_type=MEDIA_TYPE_IMAGE,
            inputs=(INPUT_ROLE_SOURCE,),
            deferred=False,
            # ★ 用 `sdxl_inpaint_outpaint`（求稳）：ComfyUI 原生节点链
            # （ImagePadForOutpaint → InpaintModelConditioning → ImageCompositeMasked），
            # 权重走官方 diffusers fp16 四分件（starter `sdxl-inpaint` 包；
            # 不再合成单文件 checkpoint）。货单把
            # `resolution`／`aspect_ratio` 声明为 ignored：输出尺寸/比例＝源图＋
            # 货单扩边量（产品路径由前端 offsets 给；缺省左右各 256px），
            # 不按设置动态扩边。
            # 回退：本行改回 `flux3_klein_outpaint`（文件与货单都保留，未删）。
            local_workflow="sdxl_inpaint_outpaint",
        ),
        OperationSpec(
            operation=OPERATION_MOVE_OBJECT,
            media_type=MEDIA_TYPE_IMAGE,
            # ★ **单图＋位置描述**：旧的两图语义（选区示意图 `params.schematic`
            # ＋ 干净源图）**作废**。撤法＝把这里改回
            # `(INPUT_ROLE_SOURCE, INPUT_ROLE_SOURCE)`、后端 DTO 的
            # `MOVE_OBJECT_IMAGE_COUNT` 改回 2、删 `prompt` 字段、前端恢复 blocked
            # （见 `web/src/edit/mediaEditOps.ts` 移物那一节）。
            inputs=(INPUT_ROLE_SOURCE,),
            deferred=False,
            # ★ 与文字编辑**共用** `qwen_image_edit`：货单绑 `source`／`prompt` 两格，
            # 两条操作正好都吃得下。共用是有意的，测试里逐条钉住（见
            # `tests/canvas/test_media_editor.py` 的本地工作流名那条）。
            local_workflow="qwen_image_edit",
        ),
        OperationSpec(
            operation=OPERATION_TEXT_EDIT,
            media_type=MEDIA_TYPE_IMAGE,
            # ★ 源图 ＋ 蒙版。路由只发源图（＋ 可选 bbox ／ prompt）；
            # 蒙版由本地适配器造：
            #   - 有框 ⇒ `ensure_redraw_mask` 把框转成「框内白／框外黑」；
            #   - 无框 ⇒ 补一张全图白（整图按提示词改，不造假框、不空蒙版）。
            # 与移物**共用** `qwen_image_edit`（货单声明 `source`／`prompt`／`mask`），
            # 与重绘**不共用**（重绘绑 FLUX3 Klein）。
            inputs=(INPUT_ROLE_SOURCE, INPUT_ROLE_MASK),
            deferred=False,
            local_workflow="qwen_image_edit",
        ),
        OperationSpec(
            operation=OPERATION_REMOVE_BACKGROUND,
            media_type=MEDIA_TYPE_IMAGE,
            inputs=(INPUT_ROLE_SOURCE,),
            deferred=False,
            # ★ 用 `flux3_klein_remove_bg`：FLUX3 去背输出**白底 RGB（无 alpha）**，
            # 而旧 BiRefNet 产物带 alpha（且 21.9s vs ≈1.3s）。
            # 前端口径：产物按普通图片入册/显示，不消费 alpha；原图仍在画布上可下载。
            # 若要恢复透明底：本行改回 `birefnet_remove_bg`，或另接第二步抠图。
            local_workflow="flux3_klein_remove_bg",
        ),
        OperationSpec(
            operation=OPERATION_LAYER_DECOMPOSE,
            media_type=MEDIA_TYPE_IMAGE,
            inputs=(INPUT_ROLE_SOURCE,),
            deferred=False,
            local_workflow="qwen_image_layered",
        ),
        OperationSpec(
            operation=OPERATION_SUPER_RESOLUTION,
            media_type=MEDIA_TYPE_VIDEO,
            inputs=(INPUT_ROLE_SOURCE,),
            # 路由已建（本地轨那一条）。
            deferred=False,
            local_workflow="flashvsr_upscale",
        ),
        OperationSpec(
            operation=OPERATION_ENHANCE_VIDEO_MEDIAKIT,
            media_type=MEDIA_TYPE_VIDEO,
            inputs=(INPUT_ROLE_SOURCE,),
            deferred=True,
            local_workflow="comfyui_video_enhance",
        ),
        OperationSpec(
            operation=OPERATION_VIDEO_UPSCALE,
            media_type=MEDIA_TYPE_VIDEO,
            inputs=(INPUT_ROLE_SOURCE,),
            # 路由已建（云轨那一条）。它当前**必然响亮失败**（本树不带云凭据；
            # 且云轨的端点表那一格还没补，见 `server/routers/media_edit.py` 那条口
            # 自己的记录）——失败的形状是 in-band 四键，不是假装成功。
            deferred=False,
            local_workflow="h3_enhancement",
        ),
        OperationSpec(
            operation=OPERATION_ERASE_SUBTITLE_MEDIAKIT,
            media_type=MEDIA_TYPE_VIDEO,
            inputs=(INPUT_ROLE_SOURCE,),
            deferred=True,
            local_workflow="comfyui_erase_subtitle",
        ),
    )
}

VALID_OPERATIONS: Final[tuple[str, ...]] = IMPLEMENTED_OPERATIONS + DEFERRED_OPERATIONS


def operation_spec(operation: str) -> OperationSpec:
    """操作名 → 记录项。不认识 ⇒ `MediaEditUnsupportedError`（**不静默回落**）。"""
    spec = OPERATION_SPECS.get(operation)
    if spec is None:
        raise MediaEditUnsupportedError(
            f"未识别的编辑操作：{operation!r}。可选值：{', '.join(VALID_OPERATIONS)}"
        )
    return spec


def require_runnable_operation(operation: str) -> OperationSpec:
    """记录项 → 检查这条操作**当前跑不跑得了**（后置两条：跑不了，响亮说清）。

    两个适配器进门第一跳都调它——**一条判据只写一遍**（DRY），免得"云轨拒了、
    本地轨悄悄放行"这种两套口径。
    """
    spec = operation_spec(operation)
    if spec.deferred:
        raise MediaEditUnsupportedError(
            f"操作 {operation!r} 是**后置**的（插头已覆盖，路由与本包后端未接）："
            f"当前只留位置，不建路由。要开它：补路由 ＋ 在开源轨录 "
            f"{spec.local_workflow!r} 工作流（或接官方 API 轨）。"
        )
    return spec


# ── 接口的数据形状（本文件自定）──────────────────────────────────────────


@dataclass(frozen=True)
class MediaInput:
    """一路输入。**路径与 data URI 恰有其一**（两种承载本族都有）。

    - `path`：**绝对路径**（调用方已过 `safeResolve` 那一族）；
    - `data_uri`：`data:<mime>;base64,<载荷>`（`image_data_uri` 那一族）。

    ★ 为什么两格都得有、且不许"都给了随便挑一个"：`redraw` **同时**
    收 `image_data_uri` 与 `reference_image_data_uri`（两路都是 data URI），而
    `move-object` 收的是**路径数组**——两种承载在**同一条族**里并存，
    且明文规定"base64 不进持久化记录"⇒ 谁是谁**必须显式**，不能靠猜。
    """

    role: str
    path: str | None = None
    data_uri: str | None = None

    def __post_init__(self) -> None:
        if self.role not in VALID_INPUT_ROLES:
            raise ValueError(
                f"未识别的输入角色：{self.role!r}；可选值：{', '.join(VALID_INPUT_ROLES)}"
            )
        has_path = isinstance(self.path, str) and len(self.path) > 0
        has_uri = isinstance(self.data_uri, str) and len(self.data_uri) > 0
        if has_path == has_uri:
            raise ValueError(
                "一路输入必须**恰好**给出一种承载：path（绝对路径）或 data_uri"
                f"（base64）；实际 path={self.path!r}、data_uri={self.data_uri!r}"
                "——两个都不给＝这路输入没有内容，两个都给＝没有规则说谁赢"
            )


@dataclass(frozen=True)
class MediaEditJob:
    """一次编辑。落点**两种形态恰有其一**：`output_path`（单产物）或 `output_dir`（多产物）。

    - `params`：这条操作的参数表，**键＝对外 DTO 的字段名**（`resolution`／`prompt`／
      `bboxes`…）。★ 这是本文件自定的绑定约定：本地轨把它整表交给工作流库的
      `inject`（`engines/workflow_library.py` 的 `WorkflowLibrary.inject`），
      **货单没声明就抛**——不静默丢参数。
    - `output_dir` 那一支（`layer-decompose`）：产物名由适配器按**后端自己的
      文件名**清洗后落进该目录（按层自己的 `name` 命名）。
    """

    operation: str
    inputs: tuple[MediaInput, ...]
    params: Mapping[str, Any] = field(default_factory=dict)
    output_path: str | None = None
    output_dir: str | None = None

    def __post_init__(self) -> None:
        if self.operation not in OPERATION_SPECS:
            raise ValueError(
                f"未识别的编辑操作：{self.operation!r}；"
                f"可选值：{', '.join(VALID_OPERATIONS)}"
            )
        if not isinstance(self.inputs, tuple) or not self.inputs:
            raise ValueError(f"{self.operation} 至少要有一路输入")
        for item in self.inputs:
            if not isinstance(item, MediaInput):  # 防御性：外部拼的作业表
                raise ValueError(f"inputs 里混进了非 MediaInput 的东西：{item!r}")
        has_single = isinstance(self.output_path, str) and len(self.output_path) > 0
        has_multi = isinstance(self.output_dir, str) and len(self.output_dir) > 0
        if has_single == has_multi:
            raise ValueError(
                "落点必须**恰好**给出一种：output_path（单产物）或 output_dir（多产物）；"
                f"实际 output_path={self.output_path!r}、output_dir={self.output_dir!r}"
            )


@dataclass(frozen=True)
class MediaEditResult:
    """一次编辑的产物：**盘上那些绝对路径**（单产物 1 条，`layer-decompose` 可到 16 条）。

    本文件另加两格——**成功不等于所有参数都生效**，回体必须说真话：

    - `applied_params`：本次**真正被消费**的参数名（适配器注入进工作流、或适配器自己
      消费掉的，如重绘 `bbox` → 蒙版、擦除 `bboxes` 单框 → 该蒙版）；
    - `ignored_params`：**收下但不生效**的参数名 → **用户可读原因**（来自货单的
      `ignored_params`）。路由层把它们原样带进成功体，UI 上屏。
    """

    outputs: tuple[str, ...]
    applied_params: tuple[str, ...] = ()
    ignored_params: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.outputs, tuple) or not self.outputs:
            raise ValueError("一次编辑至少要有一个产物（多产物操作的基线图是必回的）")
        for path in self.outputs:
            if not isinstance(path, str) or not path:
                raise ValueError(f"产物路径必须是非空字符串：{path!r}")
        if not isinstance(self.applied_params, tuple):
            raise ValueError("applied_params 必须是元组（参数名）")
        for name in self.applied_params:
            if not isinstance(name, str) or not name:
                raise ValueError(f"applied_params 里必须是非空字符串：{name!r}")
        if not isinstance(self.ignored_params, Mapping):
            raise ValueError("ignored_params 必须是对象（参数名 → 用户可读原因）")
        for name, reason in self.ignored_params.items():
            if not isinstance(name, str) or not name:
                raise ValueError(f"ignored_params 的键必须是非空字符串：{name!r}")
            # 空白串等于没解释——它要原样上屏给用户看（同货单解析那一格）。
            if not isinstance(reason, str) or trim_text(reason) == "":
                raise ValueError(
                    f"ignored_params[{name!r}] 的原因必须是非空字符串：{reason!r}"
                )


@runtime_checkable
class MediaEditOperator(Protocol):
    """一个"能把一段媒体按某条操作加工成新产物"的执行体。

    ★ 这个接口由本文件定义；签名由**本文件**定，两个实现（云／本地）各一份。
    路由层只认这个接口，不认实现——将来加第三条轨时，路由一个字都不用改。
    """

    name: str

    async def run(self, job: MediaEditJob) -> MediaEditResult:  # pragma: no cover
        ...


# ── 选轨口 ──────────────────────────────────────────────────────────────


def _normalize_track(value: str) -> str:
    """轨名归一：`trim_text` ＋ 小写。**不用裸 `.strip()`**（本仓机械闸
    `tests/canvas/test_bare_strip_call_sites.py` 禁 `src/` 里的无参 strip）。
    """
    return trim_text(value).lower()


def resolve_media_editor(provider: str | None = None) -> MediaEditOperator:
    """选轨口：参数 → env `MEDIA_EDIT_PROVIDER` → 缺省本地轨。

    未知值 ⇒ `MediaEditNotConfiguredError`（**不静默回落**，见模块头）。
    两个实现**懒导入**：两个适配器都要 import 本文件的数据形状，模块级互相 import
    会把环画死（同族做法见 `canvas/asr_transcriber.py` 的选轨口）。
    """
    raw = provider if provider is not None else os.environ.get(ENV_MEDIA_EDIT_PROVIDER, "")
    track = _normalize_track(raw) if raw else DEFAULT_TRACK
    if track == TRACK_LOCAL:
        from canvas.media_editor_local import LocalMediaEditor

        return LocalMediaEditor()
    if track == TRACK_CLOUD:
        from canvas.media_editor_cloud import CloudMediaEditor

        return CloudMediaEditor()
    raise MediaEditNotConfiguredError(
        f"未识别的编辑轨名：{raw!r}（来自 {ENV_MEDIA_EDIT_PROVIDER}）。"
        f"可选值：{TRACK_LOCAL}（开源模型，上显卡走 ComfyUI）／"
        f"{TRACK_CLOUD}（官方 API，走云网关）。"
    )


# ── 输入绑定键（本地轨把输入落到工作流的哪个参数名）────────────────────


def input_binding_keys(inputs: tuple[MediaInput, ...]) -> dict[int, str]:
    """按**位置**算出每路输入绑到工作流的哪个参数名（下标 → 键）。

    规则（**本文件自定**）：第 1 个某角色 ⇒ 角色名本身；第 n 个（n≥2）⇒
    `<角色>_<n>`。例：两路同角色输入 ⇒ `source` 与 `source_2`。

    ★ 为什么用角色而不是"第几路"：角色的语义在路由层就定死了（哪路是原图、哪路是
    蒙版、哪路是参考图），而"第几路"到了工作流那边看不出是什么——工作流作者要照着
    名字摆节点，名字得自解释。
    """
    keys: dict[int, str] = {}
    seen: dict[str, int] = {}
    for index, item in enumerate(inputs):
        seen[item.role] = seen.get(item.role, 0) + 1
        ordinal = seen[item.role]
        keys[index] = (
            item.role
            if ordinal == INPUT_KEY_FIRST_ORDINAL
            else f"{item.role}{INPUT_KEY_ORDINAL_SEPARATOR}{ordinal}"
        )
    return keys


# ── data URI（两种承载中的第二种）───────────────────────────────────────

DATA_URI_PREFIX: Final = "data:"
# ★ **不带逗号**：逗号是"元信息 / 载荷"的**分隔符**（下面 `partition(",")` 那一跳已经
# 吃掉了）⇒ 元信息那一半里留下的是 `;base64`。写成 `";base64,"` 会让**每一个**合法
# data URI 都被判成不合规。
DATA_URI_BASE64_MARKER: Final = ";base64"
DEFAULT_DATA_URI_MIME: Final = "application/octet-stream"


def decode_data_uri(value: str) -> tuple[str, bytes]:
    """`data:<mime>;base64,<载荷>` → `(mime, 字节)`；不合规 ⇒ `MediaEditInvalidInputError`。

    ★ data URI 是**外部输入**（浏览器把它贴在体里发上来）⇒ 先校验再处理：
    形状不对**不猜**、也不当空处理——既有接口走的是"远端回 400"，
    本文件在解码这一跳就响亮失败，别让它变成下游某个看不出原因的空图。

    只认 base64 那一支：本族**六处** data URI 全是 base64 形式。
    非 base64 的百分号编码**不接**（接了就是"两种解码各写一遍"，而且本族没有这一格）。
    """
    if not isinstance(value, str) or not value.startswith(DATA_URI_PREFIX):
        raise MediaEditInvalidInputError(
            f"不是 data URI（要以 {DATA_URI_PREFIX!r} 开头）：{_brief(value)}"
        )
    header, separator, payload = value.partition(",")
    if not separator:
        raise MediaEditInvalidInputError(f"data URI 缺逗号分隔符：{_brief(value)}")
    meta = header[len(DATA_URI_PREFIX) :]
    if not meta.endswith(DATA_URI_BASE64_MARKER):
        raise MediaEditInvalidInputError(
            f"只认 base64 的 data URI（要含 {DATA_URI_BASE64_MARKER!r}）：{_brief(value)}"
        )
    mime = meta[: -len(DATA_URI_BASE64_MARKER)] or DEFAULT_DATA_URI_MIME
    try:
        # `validate=True`：不认的字符当场抛（缺省会把它们静默丢掉，那是"解码出一个
        # 看起来对、其实少了几段字节"的图——最难查的一类）。
        # `binascii.Error` 是 `ValueError` 的子类，这一支都归到域内闸那一格。
        raw = base64.b64decode(payload, validate=True)
    except ValueError as error:
        raise MediaEditInvalidInputError(
            f"data URI 的 base64 载荷解不开：{error}（{_brief(value)}）"
        ) from error
    return mime, raw


def _brief(value: Any) -> str:
    """回显一小段（data URI 是**多 MB** 的串，整串进日志/异常就没人看得见别的了）。"""
    text = value if isinstance(value, str) else repr(value)
    return f"{text[:64]}…（共 {len(text)} 字符）" if len(text) > 64 else repr(text)


# ── 落点分配（单产物那一路由路由层调用；多产物由本地轨调用）────────────
#
# ★ 为什么不复用 `media_asset_record.generate_output_path`：那一件的 `EXT_MAP` 只有
#   `video`/`audio`，图片会落到 `.bin`。同族做法：
#   ASR 那一族为 `.srt` 另写了一版（`server/routers/media_edit.py` 里补扩展名的注释）。
#   本文件把那一版**提成公开件**放在 canvas 层：路由层与本地轨都要它（DRY——两处各写
#   一份就会各自漂，而"唯一化"这一格漂了的表现是**静默覆盖别人的产物**）。

RANDOM_FILENAME_ID_LENGTH: Final = 12


def allocate_output_path(
    directory: str | os.PathLike[str],
    filename: Any,
    extension: str,
    *,
    preserve_spaces: bool = False,
) -> Path:
    """在 `directory` 里分配一个落点（**不建文件**；调用方负责写）。

    两分支与 `media_asset_record` 的 `generate_output_path` 同形：

    - 清洗后有名字 ⇒ `findUniquePath`（`_1`、`_2`… 直到建得出来）；
    - 清洗后为空 ⇒ **随机 12 位**名（那一支不做唯一化——原名就是它的唯一化）。

    `preserve_spaces=True` 用 `sanitize_filename_preserving_spaces`：
    保留用户输入的空格、其余危险字符照删；缺省 `False`。

    ★ "不建文件"是**故意**的：本仓的 ASR 那一族是"先占位再写"（`_unique_srt_path` 用
    `O_CREAT|O_EXCL` 独占建）。本族改由调用方写完落盘——因为本地轨的字节是**流式**
    取回来的（ComfyUI 取货那一跳），独占建一个空文件再填，会在"取货失败"时留下
    一个**看着像产物**的空文件（vault 会以 `file-not-found` 拒掉的那一格，见
    `tests/server/test_media_edit_routes.py` 里那条空产物说明）。唯一化的窗口代价照实记录：
    并发同一名字时两条各算一次，后写的覆盖先写的——与本仓其余落点同一处取舍。
    """
    target_dir = Path(directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    # `preserve_spaces`：对口型等三条连线加工的用户名保留空格；
    # 默认仍走「空白折 -」的 `sanitize_filename`。
    base_name = (
        sanitize_filename_preserving_spaces(filename)
        if preserve_spaces
        else sanitize_filename(filename)
    ) if filename else ""
    # ★ **本文件加的第三格**（`media_asset_record` 也没有）：
    # `sanitize_filename` 只删 `[/\\:*?"<>|\0]`，**不删点**（见 `media_asset_record.py`）
    # ⇒ 名字恰好是 `"."`／`".."`／`"..."` 时，`目录 / 名字` 会**跳出落点目录**
    # （`Path("C:/ws/out") / ".."` 是 `C:/ws`）。而本族的 `filename` 是**体里直接来的
    # 外部输入**（先校验再处理）——两个点就能把产物写到工作区外，
    # 这种洞不许因为"别处也这么写"就放过。
    if not base_name or set(base_name) == {"."}:
        return target_dir / f"{_random_id()}{extension}"
    for index in range(MAX_DEDUP_SUFFIX + 1):
        name = f"{base_name}{extension}" if index == 0 else f"{base_name}_{index}{extension}"
        candidate = target_dir / name
        if not candidate.exists():
            return candidate
    return target_dir / f"{base_name}_{_random_id()}{extension}"


def _random_id() -> str:
    """取 uuid4 的前 12 位（`RANDOM_FILENAME_ID_LENGTH`）。"""
    return str(uuid.uuid4())[:RANDOM_FILENAME_ID_LENGTH]


__all__: list[str] = [
    "COMFYUI_IMAGE_CATEGORIES",
    "COMFYUI_VIDEO_CATEGORIES",
    "DEFAULT_ERASE_PROMPT",
    "DEFAULT_TRACK",
    "DEFERRED_OPERATIONS",
    "ENV_MEDIA_EDIT_PROVIDER",
    "IMPLEMENTED_OPERATIONS",
    "INPUT_ROLE_AUDIO",
    "INPUT_ROLE_MASK",
    "INPUT_ROLE_REFERENCE",
    "INPUT_ROLE_SOURCE",
    "MEDIA_TYPE_EXTENSIONS",
    "MEDIA_TYPE_IMAGE",
    "MEDIA_TYPE_VIDEO",
    "OPERATION_ENHANCE_IMAGE",
    "OPERATION_ENHANCE_VIDEO_MEDIAKIT",
    "OPERATION_ERASE",
    "OPERATION_ERASE_SUBTITLE_MEDIAKIT",
    "OPERATION_VIDEO_UPSCALE",
    "OPERATION_LAYER_DECOMPOSE",
    "OPERATION_LIP_SYNC",
    "OPERATION_MOVE_OBJECT",
    "OPERATION_OUTPAINT",
    "OPERATION_REDRAW",
    "OPERATION_REMOVE_BACKGROUND",
    "OPERATION_SPECS",
    "OPERATION_SUPER_RESOLUTION",
    "OPERATION_TEXT_EDIT",
    "TRACK_CLOUD",
    "TRACK_LOCAL",
    "VALID_INPUT_ROLES",
    "VALID_OPERATIONS",
    "VALID_TRACKS",
    "IMAGE_UNREADABLE_CODE",
    "IMAGE_UNREADABLE_MESSAGE",
    "MediaEditError",
    "MediaEditInvalidInputError",
    "MediaEditUnreadableImageError",
    "MediaEditJob",
    "MediaEditNotConfiguredError",
    "MediaEditOperator",
    "MediaEditPreconditionError",
    "MediaEditResult",
    "MediaEditUnsupportedError",
    "MediaEditUpstreamError",
    "MediaInput",
    "OperationSpec",
    "allocate_output_path",
    "decode_data_uri",
    "input_binding_keys",
    "missing_model_name",
    "missing_node_class",
    "operation_spec",
    "precondition_from_submit",
    "require_runnable_operation",
    "resolve_media_editor",
]
