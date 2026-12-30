r"""编辑插头的**本地轨**适配器——**开源模型，上显卡走 ComfyUI**（**本仓自定**）。

## 本地这一半曾缺失

既有 12 条编辑路由**全走云**（见 `canvas/media_editor.py` 模块头那张表），"本地"那一半
原本没有实现。本文件就是"可接开源模型"那一半：

```
工作流库（comfyui-workflows/<id>.json ＋ 货单）→ 上传输入 → 注入参数 → 提交 → 等 → 取货 → 落点
```

## 形状借谁（每一格都能指到既有件，别自创）

| 借的这一格 | 既有件 |
|---|---|
| "跟一台自托管服务说话"（惰性客户端 ＋ `http` 注入点 ＋ `aclose` 只关自建的） | `src/engines/comfyui_client.py` 的 `ComfyUIClient`（本文件直接用它的客户端，不另写 HTTP） |
| "工作流从库里按 id 取、参数走货单落点注入" | `src/engines/workflow_library.py` 的 `WorkflowLibrary.load`／`.inject` |
| "换引擎只改 worker，适配器与路由不动" | `canvas/asr_local.py`／`canvas/tts_local.py` 两条同族 |

★ 本文件**不写任何 HTTP**：客户端与工作流库都是既有件（`engines/` 那一层），
本文件**一行都不碰**它们（那是另一条链的现场，这是本文件的硬边界）。
★ 同理：本文件对 `src/engines/` 的引用**只写符号名、不写行号**——那一层正在被改，
行号钉上去当场就漂（动工时跑过：`comfyui_client.py` 的行号已经移过一轮）。

## 输入怎么落进工作流（**本仓自定的绑定约定**，记录）

一路输入 → 一个**参数名**：第 1 个某角色 ⇒ 角色名本身；第 n 个（n≥2）⇒ `<角色>_<n>`
（判据就在 `canvas/media_editor.py` 的 `input_binding_keys`，本文件只调它）。
例：两路同角色输入 ⇒ `source` 与 `source_2`（通用约定；今天没有哪条操作用它——
卡 6 移物已改成单图＋位置描述，见 `OPERATION_SPECS`）。

⇒ **明天挂卡时**，工作流的 `.manifest.json` 要按这些名字声明参数（落点指向那个
`LoadImage` 之类的输入），货单没声明 ⇒ 工作流库当场抛（不静默丢参数）⇒ 本文件翻成
`MediaEditNotConfiguredError`。

上传用的**文件名**由本文件生成（`media_edit_<两位序号><扩展名>`），**不用原件名**：
`upload_image` 对非 ASCII 文件名是**拒绝**的（坑②，`ComfyUIClient.upload_image` 的行为：
`黑金高级` → 乱码），而本仓的中文素材名是常态 ⇒ 与其让"名字带中文"变成一次 500，
不如起一个确定的 ASCII 名（服务端按我给的存取，工作流按这个名字引用）。

## 上传走**图片口**（`/upload/image`）

`ComfyUIClient` 只有 `upload_image` 这一条上传路。本族的
`source`／`mask`／`reference` 三路都是图，走它没有问题。

★ **`audio` 角色这一格本轨做不了**：参考音频要的是**另一条上传路**（或引擎侧的
`audio_paths` 通路，`src/engines/comfyui_engine.py` 的 `REFERENCE_PATH_KEYS` 一族）——那一格在
**引擎侧**，而引擎是**另一条链正在改的现场** ⇒ 本包按边界**不碰**，这一格
**响亮拒绝**（`MediaEditUnsupportedError`），并把它记成"明天那条的
第一个接口需求"。**不假装能跑**。

## 已知能力缺口（P-53 只"报 ignored"，**没有解决**）

下列参数在本地轨**不生效**，货单已把它们列进 `ignored_params`（原因随回体上屏）。
本文件的边界是"说真话"，不是"把这些设置接上"：

- `resolution` / `aspect_ratio`（重绘／扩图／擦除）、超分的 `target_width` /
  `target_height` / `multiple` / `tool_version`、重绘的 `model`：本地工作流没有
  消费它们的节点（输出尺寸由源图或客户端合成图决定，模型固定单模型）。
- **后续两条路二选一**：①映射到真实节点（在工作流里加尺寸/模型节点并接线，让落点
  从 Save* 可达）；②撤掉 UI 字段（前端不再发这些设置，免得用户在界面上白调）。
  在那之前，UI 只显示"本次未生效 + 原因"。
  ★ 不许把它们当"已解决"——只把落点搬回 `params` 会让用户重新以为改了其实没改。

## 失败面

- 工作流没录／货单没声明参数 ⇒ `MediaEditNotConfiguredError`（句子要说清缺哪条、录到哪儿）；
- 后置操作／音频输入／参考图输入／擦除多框（仅声明 `bbox` 落点的 IOPaint 轨；
  FLUX3 无框擦除不消费框，多框随货单 `ignored_params` 上屏） ⇒ `MediaEditUnsupportedError`
  （**在出网之前**拦下）；
- 上游那一跳（提交被拒／跑失败／零产物／产物数对不上／取货失败）⇒ `MediaEditUpstreamError`。
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import os
import shutil
import tempfile
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path
from typing import Any, Callable, Final, Mapping

import httpx
from PIL import Image, ImageDraw

from canvas.media_editor import (
    COMFYUI_IMAGE_CATEGORIES,
    COMFYUI_OUTPUT_TYPES,
    COMFYUI_VIDEO_CATEGORIES,
    DEFAULT_ERASE_PROMPT,
    IMAGE_UNREADABLE_MESSAGE,
    INPUT_ROLE_AUDIO,
    INPUT_ROLE_MASK,
    INPUT_ROLE_REFERENCE,
    INPUT_ROLE_SOURCE,
    OPERATION_ERASE,
    OPERATION_MOVE_OBJECT,
    OPERATION_OUTPAINT,
    OPERATION_REDRAW,
    OPERATION_SPECS,
    OPERATION_SUPER_RESOLUTION,
    OPERATION_TEXT_EDIT,
    VALID_OPERATIONS,
    MEDIA_TYPE_EXTENSIONS,
    MEDIA_TYPE_IMAGE,
    TRACK_LOCAL,
    MediaEditInvalidInputError,
    MediaEditJob,
    MediaEditNotConfiguredError,
    MediaEditPreconditionError,
    MediaEditResult,
    MediaEditUnreadableImageError,
    MediaEditUnsupportedError,
    MediaEditUpstreamError,
    MediaInput,
    OperationSpec,
    allocate_output_path,
    decode_data_uri,
    input_binding_keys,
    precondition_from_submit,
    require_runnable_operation,
)
from canvas.value_semantics import trim_text
from engines.image_transparency import (
    TRANSPARENT_BACKGROUND_RGB,
    TransparentImageUnreadableError,
    flatten_transparent_image_to_white,
)
from engines.workflow_library import apply_random_seed

logger = logging.getLogger(__name__)


# 三个 env 都**不是本文件读的**：工作流库读 `COMFYUI_WORKFLOW_DIR`
# （`workflow_library.WORKFLOW_DIR_ENV_VAR`）并在它缺席时回落到 `STARDUST_DATA_DIR`
# 派生的 `comfyui-workflows`（P-198）、客户端读 `COMFYUI_BASE_URL`
# （`comfyui_client.BASE_URL_ENV_VAR`）。本文件只记录它们，好让排障时一处看全。
ENV_COMFYUI_WORKFLOW_DIR: Final = "COMFYUI_WORKFLOW_DIR"
ENV_STARDUST_DATA_DIR: Final = "STARDUST_DATA_DIR"
ENV_COMFYUI_BASE_URL: Final = "COMFYUI_BASE_URL"

# ★ 测试/评估专用选路缝（FLUX3 阶段 B）。**产品默认不依赖它**：
# 只有本地轨在执行时取工作流的那一刻看它；未设/空串＝照 `OperationSpec.local_workflow`。
# 653P 起产品默认已把重绘切到 `flux3_klein_redraw`，此后按用户
# 总拍板又把擦除／扩图／去背切到对应 FLUX3 工作流（见 OPERATION_SPECS）；
# 本缝继续保留，供其余操作/新工作流在**同一份代码**上做对照评估。
# 值＝JSON 对象：键＝已知操作名（`OPERATION_SPECS` 的键），值＝工作流 id。
ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES: Final = "MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES"

# 临时目录前缀（同族 `asr_local` 的 `stardust-asr-`）。
MEDIA_EDIT_TMP_PREFIX: Final = "stardust-media-edit-"

# 上传文件名（**本仓自定**，见模块头"上传用的文件名"）。
UPLOAD_NAME_PREFIX: Final = "media_edit_"
UPLOAD_NAME_ORDINAL_DIGITS: Final = 2

# data URI 解出来的字节没有原始文件名 ⇒ 扩展名只能从 mime 反推（认不出就 `.bin`，
# 与 `media_asset_record.DEFAULT_EXTENSION` 同一格口径）。
MIME_EXTENSIONS: Final = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
DEFAULT_UPLOAD_EXTENSION: Final = ".bin"

# ── P-488：重绘透明源图的合底口径 ───────────────────────────────────────
#
# 显示端是卡片 `<img class="bg-background">`（`web/src/theme.css` 的 `--background`
# ＝近白 `#f7f5f4`）⇒ 用户看到的是"白底"。处理端必须用**同一口径**：透明区合白底。
# Why 用纯白而不是直接取 `#f7f5f4`：后端图像处理不该依赖前端主题 token（主题换色会
# 静默改模型输入）；用户口径就是"白底"，纯白是这条口径最稳的锚。
#
# ★ 实现已抽到 `engines/image_transparency.py`（生成口的 `image_paths`
# 参考图共用同一把尺）；这里留别名只为既有调用方/测试不漂。
REDRAW_TRANSPARENT_BACKGROUND_RGB: Final = TRANSPARENT_BACKGROUND_RGB

# 移物既有的 resolution 档 → `output_scale.largest_size`。只在这一个操作翻译：
# Qwen 重绘仍按货单把 resolution 列为 ignored，不能借同一张图静默开通另一种语义。
MOVE_OBJECT_RESOLUTION_LONGEST_EDGE: Final = {"1K": 1024, "2K": 2048, "4K": 4096}
# RealESRGAN 型号自带的固定倍率；目标尺寸未给时用它保持旧输出，不另造默认值。
REALESRGAN_DEFAULT_SCALE: Final = 4
# stock ComfyUI `ImageScale` 的 width/height 是 INT；stock 节点上限 8192，超过会被
# **静默钳到 8192**（不是报错）。P-449 实况：2736×1536 ×4＝10944×6144 实出
# 8192×6144——比例被改，与货单"输出比例跟随源图"的文案冲突。
# TODO(P-449)：vendored ComfyUI 的实值在 3.6GB 运行时 tar 内不可读，先按 stock 8192；
# 真机核对若不同，只改这里（派生夹取与测试都吃这个常量）。
REALESRGAN_MAX_OUTPUT_SIDE: Final = 8192

# ── 擦除的潜空间尺寸（E96-Ⅵ-12）──────────────────────────────────────
#
# Why 不能只信货单：桌面壳首启把随包工作流复制进 `<STARDUST_DATA_DIR>\comfyui-workflows`
# 时是「存在即跳过」（`packaging/README.md` 的「首启」一节）——老安装升级后货单仍是
# 早期格式（早期 manifest 没有 width／height 落点）。只按货单注入，用户机器
# 会一直出 512×512 方图。⇒ 本文件按**节点类名**找尺寸消费点，货单新旧都能覆盖。
#
# 上限 2048：与图片超分「2K＝长边 2048」、移物 `output_scale.largest_size` 同一口径。
# Why 要有上限：4K 长边在 FLUX3 里是约 6.7 万 token 的注意力序列，显存与耗时都不可控
# （E96-Ⅵ-15 的 10944×6144 已是同类事故）。
ERASE_LATENT_MAX_LONG_EDGE: Final = 2048
# Why 取 16 的倍数（不是 8）：`EmptyFlux2LatentImage` 的 width／height 在节点 schema
# 里就是 `min=16, step=16`，且潜空间按 `// 16` 建；`ModelSamplingFlux` 那一侧是
# step=8。两个落点同写一个值 ⇒ 取更严的 16（实读 ComfyUI 的
# `comfy_extras/nodes_flux.py` 与 `nodes_model_advanced.py`）。
ERASE_LATENT_SIZE_MULTIPLE: Final = 16
# 极小图也至少给一格非零潜空间，避免 0 维。
ERASE_LATENT_MIN_EDGE: Final = 16
# 尺寸消费点＝这两类节点（节点 id 不钉死：货单/模板换 id 时仍能找到）。
ERASE_SIZE_NODE_CLASS_TYPES: Final = frozenset(
    {"EmptyFlux2LatentImage", "ModelSamplingFlux"}
)
# 派生尺寸生效时替换货单里的旧原因（旧货单写的是"模板固定 512×512"）。
ERASE_RESOLUTION_IGNORED_REASON: Final = (
    f"FLUX3 本地轨输出尺寸跟随源图比例（长边上限 {ERASE_LATENT_MAX_LONG_EDGE}、"
    f"按 {ERASE_LATENT_SIZE_MULTIPLE} 取整），resolution 档位设置不生效"
)
ERASE_ASPECT_RATIO_IGNORED_REASON: Final = (
    "FLUX3 本地轨输出宽高比跟随源图比例，aspect_ratio 设置不生效"
)

# 等出活最多多久：与 `comfyui_client` 的缺省**同一个数**（`poll_timeout_seconds=3600`）。
# 本文件不另给一个数——给了就是两套口径。
LOCAL_WAIT_TIMEOUT_SECONDS: Final = 3600.0

# P-486：`queue_is_idle` 只读探活的超时。Why 只有 3 秒：它是运行期占位卡回收的
# **否决票**，探不到就当"队列不可知"、不回收；绝不许把一次用户编辑卡在网络等待上。
QUEUE_PROBE_TIMEOUT_SECONDS: Final = 3.0

AUDIO_INPUT_UNSUPPORTED_MESSAGE: Final = (
    "本地轨还没有音频输入的上传口：`ComfyUIClient` 只有 `upload_image`（/upload/image），"
    "参考音频要走**引擎侧**那条通路（src/engines/comfyui_engine.py 的 audio_paths）。"
    "那一格属于 `src/engines/`——本包按边界不碰它。要开这一格：给引擎补音频上传口"
    "（或让工作流按路径吃音频），再把这里换成那条路。"
)

# P-53：`reference` 角色在本轨**没有任何消费点**（货单里也是 ignored）。
# Why 响亮拒绝而不是"传上去但没人用"：那会让用户以为参考图生效了——正是本文件要根除的
# 那类静默。句子要给出两条出路（去掉输入／切云轨）。
REFERENCE_INPUT_UNSUPPORTED_MESSAGE: Final = (
    "本地轨暂不支持参考图输入（reference）：本地工作流没有消费它的节点。"
    "请去掉该输入，或切云轨（MEDIA_EDIT_PROVIDER=cloud）。"
)

# 一台 ComfyUI editor 一次只装得下 1 个框（`iopaint_erase` 的蒙版链只有一个矩形）。
# Why 多框不许"挑第一个"：挑了哪个没有任何说法，用户看到的是"擦了一个我没选的框"。
ERASE_MULTI_BOX_UNSUPPORTED_MESSAGE: Final = (
    "本地轨一次只支持 1 个框（收到 {count} 个）——请只保留一个框，"
    "或切云轨（MEDIA_EDIT_PROVIDER=cloud）。"
)

# 重绘时用户**自带蒙版**：框不再参与任何一步。货单里那句"框已转成蒙版"在这一格
# 不成立（蒙版是用户给的）⇒ 按本次实情改写原因，别让上屏文案说谎。
REDRAW_BBOX_WITH_MASK_IGNORED_REASON: Final = (
    "已提供蒙版：本地轨按你的蒙版重绘，框本身不再写入工作流"
)

# ★ 653P：工作流**不声明** `mask` 落点时（FLUX3 无框纯指令版），
# 适配器不能再按框生成蒙版——那张蒙版没有去处，注入会响亮失败；而"传上去但没人用"
# 又正是本文件要根除的静默。⇒ 在出网之前拦住，句子给出三条出路。
MASK_INPUT_UNSUPPORTED_MESSAGE: Final = (
    "这条本地工作流不声明 mask 落点（FLUX3 无框纯指令版不消费蒙版）——"
    "蒙版会被丢掉，所以这里响亮拒绝。请去掉蒙版、用提示词描述要改的区域，"
    "或切回支持蒙版的工作流。"
)

# 缺蒙版时从 `bbox` 生成「框内白／框外黑」的那两条操作（同一个生成器、同一把尺）。
# Why 不做成"任何操作都给框转蒙版"：擦除/扩图/去背的框语义各有别的去处，
# 替它们猜一张蒙版会把"框没被消费"说成"框生效了"（P-53 的静默）。只收明确走
# 蒙版链的两条：重绘与文字编辑。
MASK_FROM_BBOX_OPERATIONS: Final[frozenset[str]] = frozenset(
    {OPERATION_REDRAW, OPERATION_TEXT_EDIT}
)


@dataclass(frozen=True)
class _InjectionOutcome:
    """注入的结果：真正提交的图 ＋ 回体要说的两句真话（P-53）。

    - `applied_params`：调用方给的参数里**真被消费**的那些（含适配器自己消费的，
      如重绘框转蒙版）；
    - `ignored_params`：货单声明**不生效**的参数 → 用户可读原因。它们不进提交图。
    """

    api: dict[str, Any]
    applied_params: tuple[str, ...]
    ignored_params: dict[str, str]


# ── 测试/评估用的工作流选路缝（FLUX3 阶段 B）──────────────────────────

# 配置错误上屏前，值最多带这么多字符。
# Why 要有上限：`MediaEditNotConfiguredError` 的句子会被路由原样放进 HTTP 500 的
# `user_message`，而 env 里可能混着凭据或超长文本。排障只需要看出"是哪种值/前缀"，
# 不需要把整段配置抄进出网体（复核发现）。
CONFIG_VALUE_ECHO_LIMIT: Final = 120


def _describe_config_value(value: Any) -> str:
    """配置值的**安全引文**：`repr` 后截断到 `CONFIG_VALUE_ECHO_LIMIT`。

    非字符串（外部注入点给的坏类型）与长 raw 都走这一条——统一只带前缀，不整段回显。
    """
    try:
        rendered = repr(value)
    except Exception:  # noqa: BLE001 —— 坏对象的 __repr__ 不许把报错路径也弄崩
        return f"<{type(value).__name__} 的 repr 失败>"
    if len(rendered) <= CONFIG_VALUE_ECHO_LIMIT:
        return rendered
    return f"{rendered[:CONFIG_VALUE_ECHO_LIMIT]}…（共 {len(rendered)} 字符）"


def _object_pairs_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """`json.loads` 的 `object_pairs_hook`：**重复键直接拒**。

    Why 不能接受默认行为：`json.loads` 对重复键"后者胜出"且**不报错**——配置里
    同一操作写了两条时，跑的是哪条全凭书写顺序，正是本缝最不许发生的静默。
    嵌套对象同样过这道钩子（重复键不论在哪一层都不收）。
    """
    seen: set[str] = set()
    duplicates: list[str] = []
    for key, _value in pairs:
        if key in seen and key not in duplicates:
            duplicates.append(key)
        seen.add(key)
    if duplicates:
        names = "、".join(_describe_config_value(key) for key in duplicates)
        raise MediaEditNotConfiguredError(
            f"{ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES} 里有重复键：{names}。"
            "JSON 解析默认让后者静默覆盖前者——本缝不接受这种含糊配置："
            "删掉重复键，或把它合并成一个值。"
        )
    return dict(pairs)


def resolve_local_workflow(
    spec: OperationSpec, environ: Mapping[str, str] | None = None
) -> str:
    """本地轨这次加载哪个工作流 id：测试覆盖 env → 产品默认。

    `MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES` 只给**测试/评估**用（许可证边界：产品
    默认映射与 UI 不切）。缺省或空串 ⇒ 原样返回 `spec.local_workflow`。

    非法配置（解析失败／重复键／嵌套过深／不是对象／未知操作名／值不是非空字符串）
    **一律响亮失败**：静默回退默认会让"我明明设了覆盖，跑的却是旧工作流"成为最难查
    的那类静默。校验是**整表**的——某一格写错时，哪怕当前这条操作没被覆盖，也当场红。

    `environ` 可注入（缺省 `os.environ`）：单测因此不必动进程环境。
    """
    source = os.environ if environ is None else environ
    raw = source.get(ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES)
    if raw is None:
        return spec.local_workflow
    if not isinstance(raw, str):
        # ★ 只报类型，不回显值：这句会进 HTTP 500 的 `user_message`（见常量注释）。
        raise MediaEditNotConfiguredError(
            f"{ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES} 必须是字符串"
            f"（一个 JSON 对象的文本），实际是 {type(raw).__name__}。"
        )
    if trim_text(raw) == "":
        return spec.local_workflow
    overrides = _parse_local_workflow_overrides(raw)
    return overrides.get(spec.operation, spec.local_workflow)


def _parse_local_workflow_overrides(raw: str) -> dict[str, str]:
    """解析并**整表校验**覆盖配置；任何一格不对都抛 `MediaEditNotConfiguredError`。

    句子必须带三样东西：env 名、哪一格不对、怎么改——排障时不用回读源码。
    失败面里的值**只带截断引文**（`_describe_config_value`），不整段回显 raw env。
    """
    try:
        # ★ `object_pairs_hook` 是"重复键必须拒"的落点：默认解析器会静默让后者胜出。
        parsed = json.loads(raw, object_pairs_hook=_object_pairs_without_duplicates)
    except RecursionError as error:
        # 深层嵌套（如 10 万层数组）在 json 解析器里抛 `RecursionError`（RuntimeError 一支，
        # 不是 ValueError）。不收住就会漏到路由，变成没有 code 的裸 500——归一成本族配置错。
        raise MediaEditNotConfiguredError(
            f"{ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES} 嵌套太深，JSON 解析器已放弃"
            "（RecursionError）。它要是一个**扁平**对象：键＝已知操作名"
            f"（如 {OPERATION_ERASE!r}），值＝工作流 id；别把对象/数组层层套进去。"
        ) from error
    except ValueError as error:
        raise MediaEditNotConfiguredError(
            f"{ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES} 不是合法 JSON：{error}。"
            "它要是一个 JSON 对象：键＝已知操作名（如 "
            f"{OPERATION_ERASE!r}），值＝工作流 id；"
            f'例如 {{"{OPERATION_ERASE}": "flux3_klein_eraser"}}。'
            "只给测试/评估用；不设它就按产品默认路由。"
        ) from error
    if not isinstance(parsed, dict):
        raise MediaEditNotConfiguredError(
            f"{ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES} 必须是 JSON 对象"
            f"（键＝操作名，值＝工作流 id），实际是 {type(parsed).__name__}："
            f"{_describe_config_value(parsed)}。"
        )
    overrides: dict[str, str] = {}
    for operation, workflow_id in parsed.items():
        if operation not in OPERATION_SPECS:
            raise MediaEditNotConfiguredError(
                f"{ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES} 里的键 {operation!r} "
                "不是已知操作名。"
                f"可选值：{', '.join(VALID_OPERATIONS)}。"
                "改成登记表里的 operation，或删掉这一格。"
            )
        if not isinstance(workflow_id, str) or trim_text(workflow_id) == "":
            raise MediaEditNotConfiguredError(
                f"{ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES} 里 {operation!r} 的值"
                "必须是**非空字符串**（工作流 id），"
                f"实际是 {_describe_config_value(workflow_id)}。"
                f'例如 {{"{operation}": "flux3_klein_eraser"}}。'
            )
        overrides[operation] = workflow_id
    return overrides


def _default_acceleration_status() -> Any | None:
    """读安装器落下的加速件状态；路径解析失败/状态坏文件一律回 None（不挡普通编辑）。

    只有``状态明确为 bsa=False``时才拒绝超分；未知（None）保持老行为，避免开发态
    没装托管运行时被误杀。坏状态文件记 warning，不静默吞。
    """
    try:
        from comfyui_backend.acceleration_check import (
            AccelerationCheckError,
            read_acceleration_status,
        )
        from comfyui_backend.constants import BACKEND_SUBDIR
        from comfyui_backend.runtime_paths import (
            RuntimePathError,
            resolve_runtime_paths,
        )

        paths = resolve_runtime_paths(env=os.environ, home_dir=Path.home())
        return read_acceleration_status(paths.install_root / BACKEND_SUBDIR)
    except RuntimePathError:
        return None
    except AccelerationCheckError:
        logger.warning("media edit: acceleration status unreadable", exc_info=True)
        return None
    except Exception:  # noqa: BLE001 - 探针失败不得挡普通编辑
        logger.warning("media edit: acceleration status probe failed", exc_info=True)
        return None


class LocalMediaEditor:
    """本地轨：工作流库取条目 → 传输入 → 注入 → 提交 → 等 → 取货 → 落点（见模块头）。"""

    name: Final = TRACK_LOCAL

    def __init__(
        self,
        *,
        library: Any | None = None,
        client: Any | None = None,
        acceleration_status: Callable[[], Any | None] | None = None,
    ) -> None:
        """`library` / `client` 是**注入点**（测试塞临时目录的库 ＋ `MockTransport` 的客户端）。

        两个都缺省惰性建：不跑一次编辑就不该去读工作流目录、更不该建 HTTP 客户端
        （同 `comfyui_client._client` 的惰性理由——建客户端要付一次 SSL 上下文）。
        `acceleration_status` 只给超分前置码用；缺省读安装器状态文件。
        """
        self._library = library
        self._client = client
        self._acceleration_status = acceleration_status or _default_acceleration_status

    # ── 惰性依赖 ────────────────────────────────────────────────────────

    def _workflow_library(self) -> Any:
        if self._library is None:
            from engines.workflow_library import WorkflowLibrary

            self._library = WorkflowLibrary()
        return self._library

    def _comfy_client(self) -> Any:
        if self._client is None:
            from engines.comfyui_client import ComfyUIClient

            self._client = ComfyUIClient()
        return self._client

    async def queue_is_idle(self) -> bool | None:
        """P-486：`GET /queue` 只读探活——`queue_running` 与 `queue_pending` **都空**
        才回 `True`；探不到（网络/形状/超时）回 `None`。

        用途：运行期回收无主占位卡时当**否决票**（`True` 才继续；`False`/`None` 都
        不回收）。Why 只读不排程：本客户端模块的既有边界（`comfyui_client` 模块头：
        "不做队列编排"），这里也一个字节不写。Why 失败回 `None` 而不是 `False`：
        调用方两种都按"不回收"处理，但日志能分开（探针坏了 vs 队列真忙）。
        """
        from engines.comfyui_client import ComfyUIClient, ENDPOINT_QUEUE

        # 探用**一次性**客户端（不碰 `self._comfy_client()` 的长驻实例）：探完就关，
        # 不留 httpx 连接；与编辑作业那一条客户端互不影响。
        client = ComfyUIClient()
        try:
            # `_client()` / `_url()` 是 ComfyUIClient 的既有内部口（本仓多处在用）；
            # 探活复用同一套基址解析，别在这里再拼一次 URL。
            response = await client._client().get(
                client._url(ENDPOINT_QUEUE), timeout=QUEUE_PROBE_TIMEOUT_SECONDS
            )
            response.raise_for_status()
            payload = response.json()
        except Exception:  # noqa: BLE001 —— 探针失败 = fail-closed，不挡任何编辑
            logger.warning("media edit: ComfyUI queue probe failed", exc_info=True)
            return None
        finally:
            await client.aclose()
        if not isinstance(payload, Mapping):
            return None
        running = payload.get("queue_running")
        pending = payload.get("queue_pending")
        if not isinstance(running, list) or not isinstance(pending, list):
            return None
        return len(running) == 0 and len(pending) == 0

    # ── 主干 ────────────────────────────────────────────────────────────

    async def run(self, job: MediaEditJob) -> MediaEditResult:
        spec = require_runnable_operation(job.operation)
        _reject_audio_inputs(job)
        _reject_reference_inputs(job)
        # B2：超分依赖 BSA；状态明确不可用时在**出网前**拒绝（不误伤其他编辑）。
        # 状态默认从磁盘读（read_text）；必须挪出事件循环——injected provider 也同路。
        if job.operation == OPERATION_SUPER_RESOLUTION:
            acceleration = await asyncio.to_thread(self._acceleration_status)
            if acceleration is not None and not acceleration.bsa:
                raise MediaEditPreconditionError.acceleration_missing()
        # ★ 653P：重绘要先知道**工作流吃不吃蒙版**——FLUX3 无框纯指令版不吃，
        # 按框生成蒙版会得到一张没有去处的输入（注入必失败），也会把"框选生效了"
        # 这个假象带上屏。
        # ★ 擦除同理要先知道**工作流吃不吃框**——`flux3_klein_erase`
        # 不声明框落点，适配器若仍把 `bboxes` 映射成 `bbox` 并报"生效"，
        # 回体就是假话（框其实被货单 ignored 掉了）。两条都提前读工作流；
        # 代价（记录）：擦除的"多框"闸从"读工作流之前"挪到之后——工作流没录时
        # 先报配置错（那是部署事故，排障顺序更靠前）；其余操作的次序不变。
        # ★ E96-Ⅶ-18：文字编辑同理——它整条命脉在蒙版链上，必须先知道货单
        # 有没有 `mask` 落点（没有 ⇒ `_prepare_job` 出网前拒绝）。
        workflow = (
            self._load_workflow(spec)
            if job.operation
            in (OPERATION_REDRAW, OPERATION_ERASE, OPERATION_TEXT_EDIT)
            else None
        )
        # ★ 适配器级的"收下并消费"：重绘框 → 蒙版、擦除多框 → 单框映射。
        # 这一步必须在**出网之前**（多框要在这里响亮拒绝，别先传图再失败）。
        job, adapter_applied, adapter_introduced, ignored_overrides = await asyncio.to_thread(
            _prepare_job,
            job,
            consumes_mask=(
                workflow is not None and _workflow_declares_param(workflow, "mask")
            ),
            consumes_bbox=(
                workflow is not None and _workflow_declares_param(workflow, "bbox")
            ),
        )
        if workflow is None:
            workflow = self._load_workflow(spec)

        tmp_dir = await asyncio.to_thread(tempfile.mkdtemp, f"{MEDIA_EDIT_TMP_PREFIX}local-")
        try:
            source_dimensions: tuple[int, int] | None = None
            # ★ E96-Ⅵ-12：擦除的尺寸消费点不能只看货单。老安装的
            # `<STARDUST_DATA_DIR>\comfyui-workflows` 是「存在即跳过」的旧副本，货单里
            # 没有 width／height 落点；按类名找到 FLUX 尺寸节点后照样要读源图尺寸。
            declares_source_sized_param = any(
                _workflow_declares_param(workflow, name)
                for name in ("width", "height", "target_width", "target_height")
            )
            uses_erase_size_nodes = (
                job.operation == OPERATION_ERASE
                and bool(_erase_size_spots(workflow))
            )
            if spec.media_type == MEDIA_TYPE_IMAGE and (
                declares_source_sized_param or uses_erase_size_nodes
            ):
                source = next(
                    (item for item in job.inputs if item.role == INPUT_ROLE_SOURCE), None
                )
                if source is not None:
                    # PIL 读图是同步 I/O，挪出事件循环；只在真需要尺寸落点时读。
                    source_dimensions = await asyncio.to_thread(_source_image_size, source)
            bindings = await self._upload_inputs(job, tmp_dir)
            outcome = self._inject(
                workflow,
                job,
                bindings,
                adapter_applied=adapter_applied,
                adapter_introduced=adapter_introduced,
                ignored_overrides=ignored_overrides,
                source_dimensions=source_dimensions,
            )
            outputs = await self._generate(outcome.api)
            return await self._publish(
                job,
                spec,
                outputs,
                applied_params=outcome.applied_params,
                ignored_params=outcome.ignored_params,
            )
        finally:
            await asyncio.to_thread(shutil.rmtree, tmp_dir, True)

    # ── 三步：取工作流 / 传输入 / 注入 ──────────────────────────────────

    def _load_workflow(self, spec: OperationSpec) -> Any:
        """按记录表里的工作流 id 取条目；取不到 ⇒ **说清缺哪条、录到哪儿**。

        先过测试/评估选路缝（`resolve_local_workflow`）：缺省时它原样返回
        `spec.local_workflow`（产品默认不受影响）；有效覆盖时打一行 warning。
        ★ 选路异常在 `try` **之外**——配置错误要原样上抛，别被下面的兜底
        改写成"取不到工作流"（那会把"env 写错了"指成"工作流没录"）。
        """
        workflow_id = resolve_local_workflow(spec)
        if workflow_id != spec.local_workflow:
            logger.warning(
                "测试覆盖：%s → %s（仅测试/评估；产品默认未变）",
                spec.operation,
                workflow_id,
            )
        library = self._workflow_library()
        try:
            return library.load(workflow_id)
        except Exception as error:  # noqa: BLE001 —— 库的错全族一个基类，但读盘那几格
            # 还会漏 `WorkflowLibraryError` 之外的（库自己把 OSError/JSON 都收了，
            # 这里是**防御性**的兜底：翻成同一句能照着做的话，别漏裸异常）。
            logger.error("本地轨取工作流失败：%s（%s）", workflow_id, error)
            raise MediaEditNotConfiguredError(
                f"本地轨的工作流 {workflow_id!r} 取不到：{error}。"
                f"工作流库目录＝{getattr(library, 'root', '?')}"
                f"（env {ENV_COMFYUI_WORKFLOW_DIR}，或 {ENV_STARDUST_DATA_DIR}/comfyui-workflows）；"
                f"这条操作要的 <id>.json ＋ <id>.manifest.json 要落在那个目录下。"
            ) from error

    async def _upload_inputs(self, job: MediaEditJob, tmp_dir: str) -> dict[str, str]:
        """每路输入 → 一个**上传回执里的名字**（键＝绑定参数名，见模块头那套规则）。

        ★ 顺序：**先上传、后注入**（不是反过来）——绑定值就是上传回执里的那个名字，
        注入得等它回来。
        """
        client = self._comfy_client()
        keys = input_binding_keys(job.inputs)
        bindings: dict[str, str] = {}
        for index, item in enumerate(job.inputs):
            local_path = await self._materialize(item, tmp_dir, index)
            # ★ P-488：重绘源图带透明背景 ⇒ 送模型前按显示口径合白底。
            # ComfyUI 的 `LoadImage` 只取 RGB、把 alpha 单独出 MASK，而
            # `flux3_klein_redraw` 不消费 MASK ⇒ alpha=0 的 RGB 0,0,0 会被当纯黑。
            if job.operation == OPERATION_REDRAW and item.role == INPUT_ROLE_SOURCE:
                local_path = await asyncio.to_thread(
                    _flatten_redraw_source_transparency, local_path, tmp_dir, index
                )
            receipt = await _call(
                client.upload_image(
                    local_path, filename=_upload_filename(item, index, local_path)
                ),
                f"传输入（{keys[index]}）",
            )
            bindings[keys[index]] = receipt.name
        return bindings

    async def _materialize(self, item: MediaInput, tmp_dir: str, index: int) -> Path:
        """路径输入直接用；data URI 输入先解成临时文件（第二种承载）。"""
        if item.path is not None:
            return Path(item.path)
        # 解**一次**（第一版这里解了两遍：一遍取 mime、一遍取字节——多解一遍在大图
        # 上是白付一次 base64 解码，而且两遍分头调 decode 就多一次"两处各判一次"）。
        mime, payload = decode_data_uri(item.data_uri or "")
        extension = MIME_EXTENSIONS.get(mime, DEFAULT_UPLOAD_EXTENSION)
        target = Path(tmp_dir) / f"decoded_{index:0{UPLOAD_NAME_ORDINAL_DIGITS}d}{extension}"
        await asyncio.to_thread(target.write_bytes, payload)
        return target

    def _inject(
        self,
        workflow: Any,
        job: MediaEditJob,
        bindings: dict[str, str],
        *,
        adapter_applied: tuple[str, ...] = (),
        adapter_introduced: frozenset[str] = frozenset(),
        ignored_overrides: Mapping[str, str] | None = None,
        source_dimensions: tuple[int, int] | None = None,
    ) -> _InjectionOutcome:
        """把**输入绑定 ＋ 作业参数**一起注入；库没找到落点 ⇒ 翻成"没配好"。

        ## P-53：货单说真话以后，这里要分三路

        1. **真声明**（`manifest.params`）⇒ 注入，并记进 `applied_params`；
        2. **声明忽略**（`manifest.ignored_params`）⇒ **不注入**，原因记进
           `ignored_params`（随回体上屏）；
        3. 两边都没有 ⇒ 照旧交给 `inject` 响亮失败（不静默丢）。

        `adapter_applied` 是适配器**自己消费掉**的参数名（重绘框转蒙版）；它们不进
        注入表，但要在回体里报"生效"。`adapter_introduced` 是适配器**造出来**的参数名
        （擦除 `bboxes` → `bbox`）：它们照常注入，但不冒充用户给的名字。
        """
        manifest = getattr(workflow, "manifest", None)
        declared: Mapping[str, Any] = {} if manifest is None else manifest.params
        ignored_reasons: Mapping[str, str] = (
            {}
            if manifest is None
            else getattr(manifest, "ignored_params", None) or {}
        )
        params: dict[str, Any] = dict(bindings)
        applied: list[str] = list(adapter_applied)
        ignored: dict[str, str] = {}
        overrides: Mapping[str, str] = (
            {} if ignored_overrides is None else ignored_overrides
        )
        derived_param_names: set[str] = set()
        derived_width_height: tuple[int, int] | None = None
        if source_dimensions is not None:
            # 源图尺寸只是派生缺省：不写进 applied_params，避免冒充用户输入；
            # 同名作业参数在下面的循环里仍可显式覆盖它。
            derived_width_height = (
                _erase_latent_dimensions(source_dimensions)
                if job.operation == OPERATION_ERASE
                else source_dimensions
            )
            if derived_width_height is not None:
                for name, value in (
                    ("width", derived_width_height[0]),
                    ("height", derived_width_height[1]),
                ):
                    if name in declared and name not in params:
                        params[name] = value
                        derived_param_names.add(name)
                # ★ 老货单（0.3.4 随包的 manifest）没有 width／height 落点：
                # 按类名找到尺寸节点，用键约定 `<节点 id>.<输入名>` 注入。
                # Why 不依赖货单：首启复制是「存在即跳过」，升级不会替换用户数据目录
                # 里的旧货单——只修仓库货单，用户机器仍会出 512×512。
                if job.operation == OPERATION_ERASE:
                    covered_spots = _declared_size_spot_keys(declared)
                    for node_id, input_name in _erase_size_spots(workflow):
                        if (node_id, input_name) in covered_spots:
                            continue
                        spot_key = f"{node_id}.{input_name}"
                        params[spot_key] = (
                            derived_width_height[0]
                            if input_name == "width"
                            else derived_width_height[1]
                        )
                        derived_param_names.add(spot_key)
            if "target_width" in declared or "target_height" in declared:
                source_width, source_height = source_dimensions
                # P-449：缺省派生 ×4 必须等比夹到 ImageScale 上限内；显式目标不夹。
                default_width, default_height = _realesrgan_default_size(
                    source_width, source_height
                )
                target_width = job.params.get("target_width")
                target_height = job.params.get("target_height")
                width_given = (
                    isinstance(target_width, (int, float))
                    and not isinstance(target_width, bool)
                    and target_width > 0
                )
                height_given = (
                    isinstance(target_height, (int, float))
                    and not isinstance(target_height, bool)
                    and target_height > 0
                )
                # 缺省仍是源图×4；只给一边时按源图比例补另一边，避免无意拉伸。
                if "target_width" in declared:
                    params["target_width"] = (
                        max(1, round(target_height * source_width / source_height))
                        if height_given and not width_given
                        else default_width
                    )
                    derived_param_names.add("target_width")
                if "target_height" in declared:
                    params["target_height"] = (
                        max(1, round(target_width * source_height / source_width))
                        if width_given and not height_given
                        else default_height
                    )
                    derived_param_names.add("target_height")
        for name, value in job.params.items():
            if name in params and name not in derived_param_names:
                # 同一格被输入绑定与作业参数同时占住 ⇒ **响亮**（静默地让后写的赢，
                # 表现是"我给的参数没生效"，而那正是本仓最不许发生的一类静默）。
                raise MediaEditNotConfiguredError(
                    f"参数名 {name!r} 同时是输入绑定与作业参数——两者只许占一格；"
                    "改作业参数名，或改输入角色（绑定名＝角色名，见 media_editor.py）。"
                )
            if name in adapter_applied:
                # 适配器已消费（如重绘框已转成蒙版）：没有可注入的落点，也不该有。
                continue
            if (
                name == "prompt"
                and job.operation == OPERATION_ERASE
                and not (isinstance(value, str) and trim_text(value) != "")
            ):
                # ★ C4.2：空白/非字符串不算用户输入（服务层已按"没给"处理）——
                # 这个值本身不进 applied/ignored；FLUX3 要的默认句在循环后补。
                continue
            if (
                name == "resolution"
                and job.operation == OPERATION_MOVE_OBJECT
                and "largest_size" in declared
            ):
                longest_edge = MOVE_OBJECT_RESOLUTION_LONGEST_EDGE.get(value)
                if longest_edge is None:
                    raise MediaEditNotConfiguredError(
                        "移物的 resolution 只认 1K / 2K / 4K，"
                        f"实际是 {value!r}——它要映射到 output_scale.largest_size，"
                        "不认识就注入会让分辨率悄悄失效。"
                    )
                params["largest_size"] = longest_edge
                applied.append(name)
                continue
            if name in declared:
                params[name] = value
                if name not in adapter_introduced:
                    applied.append(name)
            elif name in ignored_reasons:
                # ★ 收下、说清"不生效"——绝不注入到死端节点上假装生效。
                ignored[name] = overrides.get(name, ignored_reasons[name])
            else:
                # 货单两边都没声明：交给 inject 按键约定找落点／响亮失败（老口径）。
                params[name] = value
                if name not in adapter_introduced:
                    applied.append(name)
        # ★ C4.2：擦除的用户提示词缺席/空白时，默认句由**适配器**补，
        # 且只补给货单真声明 `prompt` 的工作流（FLUX3 无框版）。
        # Why 补在 job.params 循环**之外**：
        # ① IOPaint 的货单把 prompt 列在 ignored 里 ⇒ 这里不补 ⇒ 回体不会出现
        #    "用户没给过提示词、却被说成没生效"的假 ignored（C4.2 的漂移）；
        # ② 默认句确实被消费（落到 `raw.value`，经上采样器进 `pos.text`）⇒
        #    `applied_params` 如实报 prompt
        #    生效（P46 口径）；但它绝不作为 `ignored_params.prompt` 上屏。
        existing_prompt = params.get("prompt")
        if (
            job.operation == OPERATION_ERASE
            and "prompt" in declared
            and not (isinstance(existing_prompt, str) and trim_text(existing_prompt) != "")
        ):
            params["prompt"] = DEFAULT_ERASE_PROMPT
            # ★ C4.2：默认句虽不是用户显式输入，但它**真被消费**（落到 `pos.text`）
            # ⇒ `applied_params` 如实报它生效（P46 口径：未给 prompt 时 applied＝
            # `["prompt"]`，`raw.value`＝默认句，经上采样器进 `pos.text`）。它**不会**
            # 进 `ignored_params`：
            # IOPaint 的货单不声明 prompt ⇒ 这里不补默认句 ⇒ 回体没有那条假 ignored。
            if "prompt" not in applied:
                applied.append("prompt")
        # ★ E96-Ⅵ-12：派生尺寸真的生效时，旧货单那句"模板固定 512×512"必须改口，
        # 否则回体与提交体各说各的（图是 1600×896，却告诉用户尺寸固定 512×512）。
        if job.operation == OPERATION_ERASE and derived_width_height is not None:
            for name, reason in (
                ("resolution", ERASE_RESOLUTION_IGNORED_REASON),
                ("aspect_ratio", ERASE_ASPECT_RATIO_IGNORED_REASON),
            ):
                if name in ignored:
                    ignored[name] = reason
        # P-361：本地编辑轨也走同一套种子语义（货单声明 `randomize_seed` 才生效）。
        # 与生成引擎同一个函数——两条入口不许各判各的，否则同一份工作流在卡上和
        # 编辑对话框里行为漂开（用户只会看到"有时换、有时不换"）。
        applied_seed = apply_random_seed(workflow, params)
        if applied_seed is not None:
            seed_name, seed = applied_seed
            logger.info(
                "[media-edit-local] %s 未显式给种子，本次提交换随机 %s=%s",
                workflow.workflow_id,
                seed_name,
                seed,
            )
        try:
            api = self._workflow_library().inject(workflow, params)
        except Exception as error:  # noqa: BLE001 —— 同 `_load_workflow` 的兜底口径
            logger.error(
                "本地轨注入失败（工作流 %s，参数 %s）：%s",
                workflow.workflow_id,
                sorted(params),
                error,
            )
            raise MediaEditNotConfiguredError(
                f"工作流 {workflow.workflow_id!r} 装不下这些参数：{error}"
            ) from error
        return _InjectionOutcome(
            api=api,
            applied_params=tuple(applied),
            ignored_params=ignored,
        )

    # ── 出活与取货 ──────────────────────────────────────────────────────

    async def _generate(self, api: dict[str, Any]) -> tuple[Any, ...]:
        client = self._comfy_client()
        submitted = await _call(client.submit(api), "提交工作流")
        if not submitted.ok or not submitted.prompt_id:
            # P-261：缺模型/缺节点也是"前置没满足"——先按 ComfyUI 校验判词分类，
            # 认不出才落原来的上游错（不把 `Prompt outputs failed validation` 这种
            # 只有壳的句子当唯一信息）。
            _raise_precondition_if_matched(submitted)
            raise MediaEditUpstreamError(
                f"本地轨提交被拒：{submitted.error or '服务端没给 prompt_id'}"
            )
        if submitted.node_errors:
            # ComfyUI 的 200 支也可能带 `node_errors`（P-232 产品口径：单输出工作流下
            # 这就是失败）。只在认得出是缺模型/缺节点时升级；其余校验判词维持原行为。
            _raise_precondition_if_matched(submitted)
        polled = await _call(client.wait(submitted.prompt_id), "等工作流出活")
        if polled.state.value != "done":
            raise MediaEditUpstreamError(
                f"本地轨出活失败：{polled.error or '服务端判了失败但没给错因'}"
            )
        if not polled.outputs:
            raise MediaEditUpstreamError(
                f"本地轨出活了但**一个产物都没有**（prompt_id={submitted.prompt_id}）"
                "——工作流的输出节点没接对，或它只写了日志。"
            )
        return polled.outputs

    async def _publish(
        self,
        job: MediaEditJob,
        spec: OperationSpec,
        outputs: tuple[Any, ...],
        *,
        applied_params: tuple[str, ...] = (),
        ignored_params: Mapping[str, str] | None = None,
    ) -> MediaEditResult:
        """产物 → 落点。单产物落 `output_path`；多产物落 `output_dir`（名由后端给）。"""
        client = self._comfy_client()
        selected = _select_outputs(outputs, spec)
        ignored: dict[str, str] = {} if ignored_params is None else dict(ignored_params)
        if job.output_path is not None:
            if len(selected) != 1:
                raise MediaEditUpstreamError(
                    f"{job.operation} 的落点只有一个（{job.output_path}），"
                    f"但工作流回了 {len(selected)} 个 {spec.media_type} 产物——"
                    "不许默默挑一份（挑错就是静默产错片）。"
                )
            payload = await _call(client.download(selected[0]), "取货")
            # P-485：灰边成品**在写盘之前**拦下（不落一个字节）。
            await asyncio.to_thread(_reject_unfilled_outpaint, job, payload)
            target = Path(job.output_path)
            await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
            await asyncio.to_thread(target.write_bytes, payload)
            return MediaEditResult(
                outputs=(job.output_path,),
                applied_params=applied_params,
                ignored_params=ignored,
            )

        landing_dir = Path(job.output_dir or "")
        written: list[str] = []
        for output in selected:
            payload = await _call(client.download(output), "取货")
            # P-485：多产物分支同一条判据（今天扩图只走单产物，防御性保持一致）。
            await asyncio.to_thread(_reject_unfilled_outpaint, job, payload)
            name = Path(output.filename)
            target = allocate_output_path(
                landing_dir,
                name.stem,
                name.suffix or _default_extension(spec),
            )
            await asyncio.to_thread(target.write_bytes, payload)
            written.append(str(target))
        return MediaEditResult(
            outputs=tuple(written),
            applied_params=applied_params,
            ignored_params=ignored,
        )


# ── 自由件 ──────────────────────────────────────────────────────────────


# ── P-488：重绘透明源图 → 送模型前按显示口径合白底（真机现场）──
#
# 现场：分层产物 `Qwen-image-layers_00002_.png` 是 `Format32bppArgb`，背景
# alpha=0（RGB 也是 0）。ComfyUI 的 `LoadImage` 经 `InputImpl.VideoFromFile`
# 只取 RGB（alpha 单独出 MASK），而 `flux3_klein_redraw` 的工作流**不消费 MASK**
# ⇒ alpha=0 的区域按 RGB 0,0,0 当纯黑喂给模型，成品四角 R0 G3 B2；而卡片显示
# `<img class="bg-background">`（#f7f5f4 近白）⇒ 用户看到白底、模型收到黑底。
#
# 口径（用户定界「透明的就是透明的 不要改」＋「显示出来就是白底的」）：**显示与
# 处理必须同一合成口径**。本仓 FLUX3 本地轨是 RGB 模型，输出 PNG 本来就没有 alpha
# （E99 实读 24bpp），全链保 alpha 不可行 ⇒ 在**送模型前**把透明区合成到显示口径的
# 白底上。Why 在这一跳：丢 alpha 发生在 ComfyUI 读图，而这里能覆盖路由与直调两个
# 入口；前端 `loadSourceAsPngBlob` 的 canvas 默认保 alpha，不是丢 alpha 的地方。
#
# Why 只做重绘：P-488 的用户定界是「只是重绘有这样的问题」；擦除等其他路径的透明
# 输入风险同族但该格明确没有跑过，本文件不扩面。
#
# 失败面：真 PNG 读不出来 ⇒ 响亮报错（坏图送上去只会换回黑底成品，用户看不出真因）；
# 非 PNG 且读不出来 ⇒ 记警告后原样上传（不把正常格式挡在门外）。不带 alpha 或全
# 不透明 ⇒ **源文件一个字节不改**（这一步只修透明）。


def _flatten_redraw_source_transparency(source: Path, tmp_dir: str, index: int) -> Path:
    """把重绘源图的透明区合到白底；不需要处理时返回**原路径**。

    薄包装：实现住在 `engines/image_transparency.py`（生成口的参考图共用同一把尺）。
    这里只做错误面翻译——`TransparentImageUnreadableError` → 编辑轨既有的
    `MediaEditUnreadableImageError(IMAGE_UNREADABLE_MESSAGE)`（路由按稳定码上屏）。
    """
    try:
        return flatten_transparent_image_to_white(source, tmp_dir, index)
    except TransparentImageUnreadableError as error:
        raise MediaEditUnreadableImageError(IMAGE_UNREADABLE_MESSAGE) from error


# ── 重绘框 → 蒙版（本地轨消费 bbox 的那一步）────────────────────────────
#
# ★ 为什么在这一层做、不在路由层做：
#   云端 Seedream 认 prompt 里的 `<bbox>` 令牌；
#   本地轨是 Qwen-Image-Edit，**模型没有框的概念**（只吃图＋提示词）。
#   ★ 653P：FLUX3 无框纯指令版**不声明 mask 落点** ⇒ `_prepare_job`
#   不生成蒙版，框由货单 `ignored_params` 上屏；下面这条蒙版链只对声明了 mask 的
#   工作流（如 `qwen_image_edit`）生效。
#   ⇒ 本地轨用 ComfyUI 采样层遮罩实现同一用户可见效果：框内白＝重绘、框外黑＝保留
#     （`qwen_image_edit.json` 的 `load_mask → mask_to_mask → latent_mask → KSampler`）。
#   放在本地执行体里，是因为**只有这条轨需要它**：路由层不知道轨，云端轨也不该多收一路输入。
#   位置换算与擦除那条**同一个公式**：`round(归一值/999*尺寸)`（`iopaint_erase.json` 的 bbox_x1..y2）。
#
# ★ 尺寸基准对齐（修「蒙版与画面错位 4–7 像素」）：
#   画面走 `FluxKontextImageScale`——**先中心裁切、再缩放到预置尺寸**；
#   蒙版链走 `SetLatentNoiseMask → prepare_mask`——**整帧 interpolate、不裁切**。
#   两边尺寸基准不同 ⇒ 框会偏几像素（跑出来横图 y −4/+7、竖图 x −6/+3）。
#   ⇒ 本函数不再按**源图尺寸**画蒙版，而是把框映射到画面链的**输出尺寸基准**
#     （裁切偏移之后的 target 尺寸）；`ImageToMask` 拿到的蒙版与潜空间同一基准。
#
# ★ 两处真相记录（**选乙、不选甲**的理由）：
#   甲＝在工作流里给蒙版也挂一个 `FluxKontextImageScale`（`load_mask` 后插入）。
#   不选甲，因为：
#   1) 它会把 `mask_to_mask` 的直接上游从 `load_mask` 改成缩放节点，动到已提交的
#      蒙版链（`load_mask → mask_to_mask → latent_mask → KSampler`）
#      以及钉住这条链的结构测试；
#   2) 蒙版若与源图尺寸不一致，缩放节点会按**蒙版自己的**宽高比挑目标尺寸，
#      与画面链挑出的未必相同——"同一变换"只在尺寸相同时成立，反而更隐蔽。
#   ⇒ 乙把变换提前到生成蒙版时做完，工作流与链形一字不动。
#   代价：下面的预置尺寸表与裁切规则与 ComfyUI 保持一致；ComfyUI 升级若改表/改裁切，
#      本文件必须同步（对齐数值由 `tests/canvas/test_media_editor_local.py` 的
#      横图／竖图两条钉住）。
#
# 依据（读 ComfyUI 源码树得到）：
# - `comfy_extras/nodes_flux.py` 的
#   `PREFERRED_KONTEXT_RESOLUTIONS` 与 `FluxKontextImageScale.execute`：
#   17 组 (宽, 高)；目标＝`min((abs(aspect_ratio - w/h), w, h) ...)`，并列时取更小的 w；
# - `comfy/utils.py` 的 `common_upscale(..., crop="center")`：
#   先按目标宽高比中心裁切，再 lanczos 精确缩放到目标尺寸。
#
# 已知边界（本次未改，记录）：ComfyUI 的 `LoadImage.load_image` 会先做
# `ImageOps.exif_transpose`；本函数只按 PIL 原始尺寸算。源图带 EXIF 旋转标记时
# 两边看到的宽高不同 ⇒ 仍会错位（与本次修的"裁切 vs 不裁切"是两回事）。

BBOX_NORMALIZED_MAX: Final = 999

# 全图蒙版的颜色（`ImageToMask` 取红通道：白=1=参与去噪）。用常量而不是裸元组，
# 免得"移物这次全白、下次谁改成浅灰"这种静默漂移。
FULL_IMAGE_MASK_COLOR: Final = (255, 255, 255)

# 与 ComfyUI 的 `PREFERRED_KONTEXT_RESOLUTIONS` 同一组数值（依据见上）。
KONTEXT_PREFERRED_RESOLUTIONS: Final[tuple[tuple[int, int], ...]] = (
    (672, 1568),
    (688, 1504),
    (720, 1456),
    (752, 1392),
    (800, 1328),
    (832, 1248),
    (880, 1184),
    (944, 1104),
    (1024, 1024),
    (1104, 944),
    (1184, 880),
    (1248, 832),
    (1328, 800),
    (1392, 752),
    (1456, 720),
    (1504, 688),
    (1568, 672),
)


def _kontext_target_size(source_width: int, source_height: int) -> tuple[int, int]:
    """与 `FluxKontextImageScale.execute` 同规则：按宽高比挑最接近的预置尺寸。

    并列时 `min` 按元组 `(差值, 宽, 高)` 继续比较 ⇒ 取更小的宽（再更小的高）——
    与 ComfyUI 的 `min(...)` 同一行为，别改成"第一个命中"。
    """
    aspect_ratio = source_width / source_height
    _, target_width, target_height = min(
        (abs(aspect_ratio - candidate_width / candidate_height), candidate_width, candidate_height)
        for candidate_width, candidate_height in KONTEXT_PREFERRED_RESOLUTIONS
    )
    return target_width, target_height


def _kontext_center_crop(
    source_width: int, source_height: int, target_width: int, target_height: int
) -> tuple[int, int]:
    """与 `common_upscale(crop="center")` 同规则：先裁后缩，返回左右／上下各裁掉多少像素。"""
    source_aspect = source_width / source_height
    target_aspect = target_width / target_height
    x_offset = 0
    y_offset = 0
    if source_aspect > target_aspect:
        x_offset = round((source_width - source_width * (target_aspect / source_aspect)) / 2)
    elif source_aspect < target_aspect:
        y_offset = round((source_height - source_height * (source_aspect / target_aspect)) / 2)
    return x_offset, y_offset


def _map_axis_to_target(
    coordinate: int,
    crop_offset: int,
    cropped_size: int,
    target_size: int,
    source_size: int,
) -> int:
    """源图像素位置 → 画面链输出位置（减裁切偏移、按裁后尺寸缩放），夹在界内。

    `_scale_bbox_coordinate` 把 999 夹到 `source_size-1`；这个值代表"贴到源图边"，
    映射后也贴目标图边——否则放大倍数大时（如测试里 100→1456）会留下十几像素黑边。
    """
    if coordinate >= source_size - 1:
        return target_size - 1
    scaled = (coordinate - crop_offset) * target_size / cropped_size
    return max(0, min(target_size - 1, round(scaled)))


def ensure_redraw_mask(
    job: MediaEditJob,
    *,
    bbox_padding_ratio: float = 0.0,
    bbox_padding_min_px: int = 0,
) -> MediaEditJob:
    """重绘／文字编辑作业缺蒙版时，从 `bbox` 与源图生成一张；其余作业原样返回。

    `bbox_padding_ratio`／`bbox_padding_min_px`（P-489）：源图像素的外扩契约，转给
    `_render_bbox_mask_data_uri`。缺省 0 ＝ 重绘旧口径；只有 `ensure_text_edit_mask`
    传非零值（见该函数）。

    ★ 不静默跳过：框给了却做不出蒙版 ⇒ **抛**（本地轨拿到没有蒙版的重绘作业，
    表现就是"整图按提示词重画"，那正是要修的那种静默失败）。

    三种"做不出"各自响亮：
    - 框不是对象（坏输入）⇒ 抛；
    - 框在、源图不在（没有 source 那一路）⇒ 抛；
    - 框退化（换算后 x1>=x2 或 y1>=y2）⇒ 抛（见 `_render_bbox_mask_data_uri`）。
    **没给框**时原样返回：那是"非框重绘"的合法形态，不是失败。

    蒙版画在**画面链的输出尺寸基准**（`FluxKontextImageScale` 裁切缩放之后），
    与 `SetLatentNoiseMask → prepare_mask` 的整帧插值对齐——理由见上方「尺寸基准对齐」。

    ★ E96-Ⅶ-18：`text-edit` 复用同一条"框 → 蒙版"链（用户拍板 B 案：
    mask 由本函数从 bbox 造）。无框的 text-edit 不在这里补——那一条由
    `ensure_text_edit_mask` 交给全图白蒙版（整图按提示词改），语义与这里不同。
    """
    if job.operation not in MASK_FROM_BBOX_OPERATIONS:
        return job
    if any(item.role == INPUT_ROLE_MASK for item in job.inputs):
        return job
    bbox = job.params.get("bbox")
    source = next((item for item in job.inputs if item.role == INPUT_ROLE_SOURCE), None)
    if bbox is None:
        # 没给框 ⇒ 不是"框重绘"作业，不需要蒙版（与"给了框但做不出"区分开）。
        return job
    subject = _mask_subject(job.operation)
    if not isinstance(bbox, Mapping):
        raise MediaEditNotConfiguredError(
            f"{subject}框不是对象（bbox={bbox!r}）。"
            "本地轨必须拿到蒙版才能只改框内；这一步不许静默跳过。"
        )
    if source is None:
        raise MediaEditNotConfiguredError(
            f"{subject}作业给了框，但没有源图（source 那一路缺失）。"
            "本地轨必须拿到源图才能把框渲染成蒙版；这一步不许静默跳过。"
        )
    try:
        data_uri = _render_bbox_mask_data_uri(
            source,
            bbox,
            padding_ratio=bbox_padding_ratio,
            padding_min_px=bbox_padding_min_px,
        )
    except Exception as error:  # noqa: BLE001 —— 兜底翻成一句能照着查的话
        raise MediaEditNotConfiguredError(
            f"{subject}框转蒙版失败（bbox={bbox!r}）：{error}。"
            "本地轨必须拿到蒙版才能只改框内；这一步不许静默跳过。"
        ) from error
    return replace(job, inputs=job.inputs + (MediaInput(role=INPUT_ROLE_MASK, data_uri=data_uri),))


def _mask_subject(operation: str) -> str:
    """蒙版错误句里的操作名（只给"框 → 蒙版"这两条口用；采用产品上的叫法）。"""
    return "文字编辑" if operation == OPERATION_TEXT_EDIT else "重绘"


def _workflow_declares_param(workflow: Any, name: str) -> bool:
    """这条工作流的货单有没有把 `name` 声明成**真消费**的参数。

    Why 只看 `manifest.params`、不看 `ignored_params`：后者是"收下但不生效"，
    它恰恰说明工作流**不消费**这个名字（FLUX3 无框版的 `mask`／`bbox` 就在那一栏）。
    ★ 没货单 ⇒ `False`：没有声明就是没有落点知识，宁可让下游按老口径响亮失败，
    也不替它猜一个"应该能收"。
    """
    manifest = getattr(workflow, "manifest", None)
    params = {} if manifest is None else (getattr(manifest, "params", None) or {})
    return isinstance(params, Mapping) and name in params


def _round_to_size_multiple(value: float) -> int:
    """按 `ERASE_LATENT_SIZE_MULTIPLE` 取最近的倍数（四舍五入，不是截断）。

    Why 不用 floor：本来就正好是倍数的边会被削掉一格（1080 → 1072），白丢分辨率；
    取最近最多只偏半格，比例误差更小。
    """
    multiple = ERASE_LATENT_SIZE_MULTIPLE
    return max(ERASE_LATENT_MIN_EDGE, int(round(value / multiple)) * multiple)


def _erase_latent_dimensions(source_size: tuple[int, int]) -> tuple[int, int] | None:
    """源图尺寸 → 擦除潜空间尺寸：保持宽高比、长边封顶、两边取 16 的倍数。

    规则（三条一起看才能复现）：
    1. 长边不超过 `ERASE_LATENT_MAX_LONG_EDGE`（源图更大就按比例缩）；
    2. 长边取 16 的最近倍数；
    3. 短边由**取整后的长边**按原比例反算，再取 16 的倍数。
       Why 不各自独立取整：短边单独取整会把误差放大到另一边；从长边反算能把
       宽高比误差压到最小（例 1600×900 → 1600×896，比例误差约 0.45%）。

    源图宽高非法（非正整数）⇒ `None`，调用方按"量不到尺寸"处理（保留模板兜底）。
    """
    width, height = source_size
    if width <= 0 or height <= 0:
        return None
    long_edge = max(width, height)
    short_edge = min(width, height)
    scale = min(1.0, ERASE_LATENT_MAX_LONG_EDGE / long_edge)
    target_long = _round_to_size_multiple(long_edge * scale)
    target_short = _round_to_size_multiple(target_long * short_edge / long_edge)
    if width >= height:
        return target_long, target_short
    return target_short, target_long


def _round_half_up(value: float) -> int:
    """四舍五入（0.5 向上），与前端 `Math.round` 同一口径。

    Why 不用内置舍入：Python 的 `round` 是银行家舍入（0.5 取偶）——P-449 的
    夹取尺寸由后端与前端各算一遍（`_realesrgan_default_size` 与
    `computeImageSuperResolutionSourceX4`），同一公式必须同一种舍入，否则
    "界面写 8192×4599、后端发 8192×4600"这类漂移迟早出现。
    """
    return math.floor(value + 0.5)


def _realesrgan_default_size(source_width: int, source_height: int) -> tuple[int, int]:
    """RealESRGAN 缺省输出尺寸：源图 ×4；长边超限时两维乘**同一个**因子等比夹取。

    Why 必须夹（P-449）：stock ComfyUI 的 `ImageScale` 收到超限的宽会**静默钳宽**
    （高不动）——2736×1536 ×4 派生出 10944×6144，实出 8192×6144，比例从
    2736:1536 变成 4:3；而货单对用户写的是"输出比例跟随源图"。
    两维同因子缩放后长边四舍五入到 `REALESRGAN_MAX_OUTPUT_SIDE`，比例误差只剩
    1px 取整。

    ★ 只服务**缺省派生**这一格：用户显式 `target_width/height` 原样下发，
    不经过本函数（显式值被夹掉＝偷偷改用户输入）。
    """
    width = source_width * REALESRGAN_DEFAULT_SCALE
    height = source_height * REALESRGAN_DEFAULT_SCALE
    longest_edge = max(width, height)
    if longest_edge <= REALESRGAN_MAX_OUTPUT_SIDE:
        return width, height
    scale = REALESRGAN_MAX_OUTPUT_SIDE / longest_edge
    return (
        max(1, _round_half_up(width * scale)),
        max(1, _round_half_up(height * scale)),
    )


def _erase_size_spots(workflow: Any) -> tuple[tuple[str, str], ...]:
    """工作流里真正消费 width／height 的落点：`(节点 id, 输入名)`。

    只认 `ERASE_SIZE_NODE_CLASS_TYPES` 这两类节点，且节点**必须已有**该输入
    （往不存在的输入上写值＝静默丢参）。节点 id 用工作流自己的，不在代码里钉死。

    ★ 只收**字面量整数**那一格：若 width／height 当前是一条连线（`[节点, 输出]`），
    覆盖它等于偷偷改工作流结构（那条连线本来就在驱动尺寸）——跳过，留给工作流自己。
    """
    api = getattr(workflow, "api", None)
    if not isinstance(api, Mapping):
        return ()
    spots: list[tuple[str, str]] = []
    for node_id, node in api.items():
        if not isinstance(node, Mapping):
            continue
        if node.get("class_type") not in ERASE_SIZE_NODE_CLASS_TYPES:
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, Mapping):
            continue
        for input_name in ("width", "height"):
            current = inputs.get(input_name)
            if isinstance(current, bool) or not isinstance(current, int):
                continue
            spots.append((str(node_id), input_name))
    return tuple(spots)


def _declared_size_spot_keys(
    declared: Mapping[str, Any],
) -> frozenset[tuple[str, str]]:
    """货单为 width／height **已经声明**的落点集合（`(节点 id, 输入名)`）。

    Why 要按落点比、不能只按参数名比：货单可能只声明了 `latent.width` 而漏了
    `model_sampling.width`；只看名字会跳过补写，两个节点的尺寸就分叉了
    （尺寸分叉＝提交图自相矛盾，ComfyUI 会按其中一个走，另一方静默失真）。
    """
    keys: set[tuple[str, str]] = set()
    for name in ("width", "height"):
        spec = declared.get(name)
        for spot in getattr(spec, "spots", None) or ():
            node_id = getattr(spot, "node_id", None)
            input_name = getattr(spot, "input_name", None)
            if isinstance(node_id, str) and isinstance(input_name, str):
                keys.add((node_id, input_name))
    return frozenset(keys)


def _prepare_job(
    job: MediaEditJob,
    *,
    consumes_mask: bool = True,
    consumes_bbox: bool = True,
) -> tuple[MediaEditJob, tuple[str, ...], frozenset[str], dict[str, str]]:
    """适配器级归一：把"用户给的名字"变成"工作流吃得下的名字"（P-53）。

    `consumes_mask`（653P）：工作流的货单是否声明了 `mask` 落点。缺省 `True`
    保持老行为（直接调用本函数的测试/老工作流不受影响）；FLUX3 无框纯指令版为
    `False`——此时**不按框生成蒙版**，`bbox` 留给货单的 `ignored_params` 上屏。

    `consumes_bbox`：工作流的货单是否声明了 `bbox` 落点。缺省 `True`
    保持 IOPaint 那条老路（`bboxes` 单框 → `bbox` 四落点）；FLUX3 无框擦除为
    `False`——此时**不做映射、也不把 `bboxes` 报成生效**：框原样留在 params 里，
    由货单 `ignored_params` 如实上屏（真实被消费的是 `prompt`）。

    返回 `(作业, 回体要报的生效名, 适配器造出来的参数名, 本次的忽略原因覆盖)`：

    - **重绘**：没蒙版、有框 ⇒ 生成蒙版，框**不再进注入表**（货单里它也是 ignored）；
      此时 `bbox` 是"适配器自己消费掉的参数"，要在回体 `applied_params` 里报生效。
      若用户本来就给了蒙版，框不参与任何一步 ⇒ 留在 params 里按货单的 ignored 处理，
      但原因改写成本次实情（"按你的蒙版重绘"）——不说假话。
    - **擦除**：货单声明框落点（IOPaint）时，`bboxes` 单框 ⇒ 映射成 `bbox`
      （工作流四个落点吃这一个框）；多框 ⇒ **响亮拒绝**（本地轨一次 1 框）。
      货单不声明 `bbox`（FLUX3 无框版）时，框由货单 ignored 上屏，不再映射。
    - **移物**：没有框可画（体里只有 source＋prompt）⇒ 补一张**全图白**蒙版喂给
      `qwen_image_edit` 的 `load_mask`（否则它会用不存在的 `example_mask.png`，
      校验阶段 400；见 `ensure_move_object_mask` 的 Why）。
    - **文字编辑**（E96-Ⅶ-18）：有框 ⇒ 与重绘同一条"框 → 蒙版"链；无框 ⇒ 全图白
      （整图按提示词改）。工作流不声明 `mask` 落点 ⇒ **出网前响亮拒绝**
      （守卫与重绘同一条，不许新口绕过）。
    - 其余作业原样返回。

    ★ 这一跳必须在**出网之前**跑：多框/坏框不该先传图再失败。
    """
    if job.operation == OPERATION_REDRAW:
        had_mask = any(item.role == INPUT_ROLE_MASK for item in job.inputs)
        if not consumes_mask:
            # FLUX3 无框纯指令版：蒙版没有落点 ⇒ 不生成、也不许悄悄丢掉用户给的。
            # `bbox` 原样留在 params 里，由货单的 ignored_params 说"框不生效"。
            if had_mask:
                raise MediaEditUnsupportedError(MASK_INPUT_UNSUPPORTED_MESSAGE)
            return job, (), frozenset(), {}
        prepared = ensure_redraw_mask(job)
        if not had_mask and prepared is not job and "bbox" in job.params:
            params = {name: value for name, value in prepared.params.items() if name != "bbox"}
            return replace(prepared, params=params), ("bbox",), frozenset(), {}
        if had_mask and "bbox" in job.params:
            return (
                prepared,
                (),
                frozenset(),
                {"bbox": REDRAW_BBOX_WITH_MASK_IGNORED_REASON},
            )
        return prepared, (), frozenset(), {}

    if job.operation == OPERATION_ERASE:
        if not consumes_bbox:
            # ★ FLUX3 无框擦除：货单没声明 bbox 落点 ⇒ 框不参与任何一步。
            # Why 不在这里删参数：`_inject` 按货单的 `ignored_params` 把它连同原因
            # 带进回体（「FLUX3 无框纯指令版不消费框选区域…」），删了就等于静默吞掉；
            # 也不能报 `bboxes` 生效——那会把"框被忽略"说成"框生效了"。
            return job, (), frozenset(), {}
        boxes = job.params.get("bboxes")
        if boxes is None:
            return job, (), frozenset(), {}
        if not isinstance(boxes, (list, tuple)):
            raise MediaEditNotConfiguredError(
                f"擦除框表（bboxes）必须是数组，实际是 {type(boxes).__name__}：{boxes!r}"
            )
        if len(boxes) != 1:
            raise MediaEditUnsupportedError(
                ERASE_MULTI_BOX_UNSUPPORTED_MESSAGE.format(count=len(boxes))
            )
        params = {name: value for name, value in job.params.items() if name != "bboxes"}
        params["bbox"] = boxes[0]
        return replace(job, params=params), ("bboxes",), frozenset({"bbox"}), {}

    if job.operation == OPERATION_TEXT_EDIT:
        # ★ E96-Ⅶ-18：文字编辑**整条命脉在蒙版链上**（有框＝框内可改；无框＝整图可改）。
        # 货单不声明 `mask` 落点 ⇒ 蒙版没有去处（注入必失败），且"传上去但没人用"
        # 正是本族要根除的静默 ⇒ 出网前拒绝，与重绘那条守卫**同一条**。
        if not consumes_mask:
            raise MediaEditUnsupportedError(MASK_INPUT_UNSUPPORTED_MESSAGE)
        had_mask = any(item.role == INPUT_ROLE_MASK for item in job.inputs)
        prepared = ensure_text_edit_mask(job)
        if not had_mask and prepared is not job and "bbox" in job.params:
            # 框被适配器消费成蒙版：从注入表里摘掉（货单里它本来就是 ignored），
            # 但回体要如实报 `bbox` 生效——那就是用户框选起作用的地方。
            params = {name: value for name, value in prepared.params.items() if name != "bbox"}
            return replace(prepared, params=params), ("bbox",), frozenset(), {}
        if had_mask and "bbox" in job.params:
            return (
                prepared,
                (),
                frozenset(),
                {"bbox": REDRAW_BBOX_WITH_MASK_IGNORED_REASON},
            )
        # 无框分支：蒙版是适配器自己造的输入 ⇒ 不报 applied、不报 ignored。
        return prepared, (), frozenset(), {}

    if job.operation == OPERATION_MOVE_OBJECT:
        # 蒙版是适配器**自己造**的输入（不是用户给的参数）⇒ 三个回体格子都不变：
        # 不报 applied（用户没给 mask）、不报 ignored、不覆盖原因。
        return ensure_move_object_mask(job), (), frozenset(), {}

    return job, (), frozenset(), {}


def _source_image_size(source: MediaInput) -> tuple[int, int]:
    """源图的原始宽高（路径与 data URI 两种承载都在这一处解，别各写一遍）。

    ★ P-395：**这里是本轨唯一的读图口**。PIL 的解码异常
    （`UnidentifiedImageError` / `DecompressionBombError`）、读盘 `OSError`
    以及解码插件可能抛的任何异常，必须在这一层翻成
    `MediaEditUnreadableImageError`——不翻就会穿到 `create_app` 的全局兜底，
    用户拿到裸 `INTERNAL_ERROR`（P-43 同族）。P-43 的教训是"逐点点名拦会一直漏"，
    所以这里用**这一层兜住**：只要失败发生在"打开源图"这一格，一律翻成本族错误；
    三个调用点（run／框蒙版／全图蒙版）自动一起覆盖。

    `decode_data_uri` 自己抛的 `MediaEditInvalidInputError` **原样放行**：
    那是"data URI 形状不对"，这句话比"图读不出来"更准，且它已是本族错误。
    """
    try:
        if source.path is not None:
            with Image.open(source.path) as image:
                return image.size
        _mime, payload = decode_data_uri(source.data_uri or "")
        with Image.open(BytesIO(payload)) as image:
            return image.size
    except MediaEditInvalidInputError:
        raise
    except FileNotFoundError as error:
        # 单列一格只为日志说准真因；上屏文案仍是同一句"这张图读不出来"。
        logger.error("源图文件不存在：%s", source.path, exc_info=True)
        raise MediaEditUnreadableImageError(IMAGE_UNREADABLE_MESSAGE) from error
    except Exception as error:  # noqa: BLE001 —— 读图口要兜住第三方解码栈的任意异常
        logger.error(
            "源图读不出来（%s）：%s",
            type(error).__name__,
            _source_image_label(source),
            exc_info=True,
        )
        raise MediaEditUnreadableImageError(IMAGE_UNREADABLE_MESSAGE) from error


def _source_image_label(source: MediaInput) -> str:
    """日志里的源图标识：路径原样（日志是内部面），data URI 只说"data URI"——
    多 MB 的 base64 整串进日志会把上下文全挤掉。"""
    return source.path if source.path is not None else "data URI"


# ── P-489：文字编辑的框蒙版要在 bbox 外套一圈────────────────
#
# 现场（真机跑出来）：2048×1104 的产物里「START TREK」的 S 左侧被一条**竖直矩形**
# 切掉；同一张图不框选（全图白蒙版）就正常。框选路径与全图路径唯一的结构差是
# **蒙版边界**：全图蒙版整张白、没有边；框蒙版是贴着 bbox 的硬边矩形——笔画越过
# bbox 的那一截落在蒙版外（噪声遮罩 0＝保留原图），成品上就是一条直边把字切断。
# ⇒ 文字编辑的框蒙版四边各外扩一圈（源图像素、按源图长边取比例），给笔画的出框、
#   斜体/发光和重绘时的轻微位移留出可生成的地方。外扩**只归文字编辑**
#   （`ensure_text_edit_mask` 传参）；重绘缺省 0，早先的「框内白/框外黑」
#   口径一字不变。
#
# Why 按**源图长边**取比例、不按 bbox 自身：要留的是字形的出框量（斜体、发光、
# 重绘时的轻微位移），它随图幅走；按 bbox 走会让小框得到小得可怜的保护。
# ★ 跑出来的产物上目测的切口宽约 30–40px / 2048（≈1.5–2%）⇒ 2% 覆盖同一量级；
#   下限 8px 只为小图（数十像素）也不至于零余量。（切幅是目测估计：没有源图与
#   用户框的原始数据，只能按 S 的字形宽度反推。）
TEXT_EDIT_MASK_PADDING_RATIO: Final = 0.02
TEXT_EDIT_MASK_PADDING_MIN_PX: Final = 8


def _render_bbox_mask_data_uri(
    source: MediaInput,
    bbox: Mapping[str, Any],
    *,
    padding_ratio: float = 0.0,
    padding_min_px: int = 0,
) -> str:
    """框内白、框外黑，**画在画面链的输出尺寸基准**（`ImageToMask` 取红通道 ⇒ 白=1=重绘）。

    输出尺寸＝`FluxKontextImageScale` 会选的目标尺寸，框先经同一套中心裁切＋缩放映射；
    两条链因此落在同一尺寸基准（理由与依据见上方「尺寸基准对齐」「两处真相记录」）。

    `padding_ratio`／`padding_min_px`（P-489）：把框在**源图像素**里四边各外扩
    `max(min, round(ratio × 源图长边))`（钳在源图内），再走同一套映射。缺省 0
    ＝ 重绘旧口径；文字编辑由 `ensure_text_edit_mask` 传入外扩契约。外扩量在这里
    算（本函数已经读过一次源图尺寸），不再为了外扩多读一遍图。
    """
    width, height = _source_image_size(source)
    padding_px = (
        0
        if padding_ratio <= 0
        else max(padding_min_px, _round_half_up(padding_ratio * max(width, height)))
    )
    target_width, target_height = _kontext_target_size(width, height)
    x_offset, y_offset = _kontext_center_crop(width, height, target_width, target_height)
    cropped_width = width - 2 * x_offset
    cropped_height = height - 2 * y_offset
    source_x1 = _scale_bbox_coordinate(bbox, "x1", width)
    source_y1 = _scale_bbox_coordinate(bbox, "y1", height)
    source_x2 = _scale_bbox_coordinate(bbox, "x2", width)
    source_y2 = _scale_bbox_coordinate(bbox, "y2", height)
    if source_x1 >= source_x2 or source_y1 >= source_y2:
        # Why 外扩**之前**先判退化：外扩是给有效框留笔画余量，不许把一个换不出
        # 像素的框"救活"成一次貌似成功的编辑（原行为＝响亮抛，见既有用例）。
        raise ValueError(
            "退化框（源图像素）："
            f"source=({source_x1}, {source_y1}, {source_x2}, {source_y2})，"
            f"源图 {width}x{height}（要求 x1<x2 且 y1<y2）"
        )
    if padding_px > 0:
        # Why 先钳再映射：贴边的框外扩后不能绕到图另一侧（会得到一个整幅白蒙版）。
        source_x1 = max(0, source_x1 - padding_px)
        source_y1 = max(0, source_y1 - padding_px)
        source_x2 = min(width - 1, source_x2 + padding_px)
        source_y2 = min(height - 1, source_y2 + padding_px)
    x1 = _map_axis_to_target(source_x1, x_offset, cropped_width, target_width, width)
    y1 = _map_axis_to_target(source_y1, y_offset, cropped_height, target_height, height)
    x2 = _map_axis_to_target(source_x2, x_offset, cropped_width, target_width, width)
    y2 = _map_axis_to_target(source_y2, y_offset, cropped_height, target_height, height)
    if x1 >= x2 or y1 >= y2:
        raise ValueError(
            "退化框（按画面链裁切缩放后）："
            f"source=({source_x1}, {source_y1}, {source_x2}, {source_y2}) "
            f"target=({x1}, {y1}, {x2}, {y2})，"
            f"源图 {width}x{height} → 目标 {target_width}x{target_height} "
            f"裁切=({x_offset}, {y_offset})（要求 x1<x2 且 y1<y2）"
        )
    canvas = Image.new("RGB", (target_width, target_height), (0, 0, 0))
    ImageDraw.Draw(canvas).rectangle([x1, y1, x2, y2], fill=(255, 255, 255))
    buffer = BytesIO()
    canvas.save(buffer, "PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def _render_full_image_mask_data_uri(source: MediaInput) -> str:
    """全图白蒙版（**源图同尺寸**）：白＝整幅参与去噪。

    Why 用源图尺寸而不是画面链的 target 尺寸：这张蒙版是**全一色**的，任何尺寸
    插值之后仍是全白；按源图尺寸出图最省一次位置换算，也让"同尺寸"这件事在
    测试里可直接断言。重绘那张框蒙版才必须走 target 尺寸基准（见上一个函数）。
    """
    width, height = _source_image_size(source)
    canvas = Image.new("RGB", (width, height), FULL_IMAGE_MASK_COLOR)
    buffer = BytesIO()
    canvas.save(buffer, "PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def _append_full_image_mask(job: MediaEditJob, *, subject: str) -> MediaEditJob:
    """给作业补一张**全图白蒙版**（源图同尺寸）；缺源图 ⇒ 响亮抛。

    语义：白＝整幅参与去噪（"没有禁区"），正是"按提示词改整张图"要的东西。
    移物与无框的文字编辑共用这一格——两处各写一份就是"同一个全白蒙版、两套错误句"。
    """
    if any(item.role == INPUT_ROLE_MASK for item in job.inputs):
        return job
    source = next((item for item in job.inputs if item.role == INPUT_ROLE_SOURCE), None)
    if source is None:
        raise MediaEditNotConfiguredError(
            f"{subject}作业没有源图（source 那一路缺失）——本地轨必须拿到源图才能生成"
            "全图蒙版；这一步不许静默跳过。"
        )
    try:
        data_uri = _render_full_image_mask_data_uri(source)
    except Exception as error:  # noqa: BLE001 —— 兜底翻成一句能照着查的话
        raise MediaEditNotConfiguredError(
            f"{subject}全图蒙版生成失败：{error}。本地轨必须拿到蒙版才能跑 "
            "qwen_image_edit；这一步不许静默跳过。"
        ) from error
    return replace(
        job,
        inputs=job.inputs + (MediaInput(role=INPUT_ROLE_MASK, data_uri=data_uri),),
    )


def ensure_move_object_mask(job: MediaEditJob) -> MediaEditJob:
    """移物作业补一张**全图白蒙版**；其余作业原样返回。

    Why 必须补（真机产品曾红）：`qwen_image_edit.json` 的 `load_mask` 是
    **必跑节点**（`load_mask → mask_to_mask → latent_mask → KSampler`）。移物只发
    `source ＋ prompt`，没人注入 `mask` 时工作流用它自带的 `example_mask.png`；
    而 ComfyUI 的 `input/` 里没有这个文件 ⇒ `/prompt` 在**校验阶段**就回 400
    `Prompt outputs failed validation`。

    为什么不拆一条无 mask 的工作流（甲 vs 乙，选乙）：
    - 甲（拆图）＝多一份工作流要同步维护，且 `OPERATION_SPECS` 要再指一条 id；
      两条链的模型/采样/LoRA 一改就得改两处，正是本仓最怕的"两处真相"。
    - 乙（补白 mask）＝**工作流一字不动**（已提交的蒙版链与结构测试继续
      成立），只复用现有 `mask` 上传路径；全白在语义上就是"没有禁区"，与移物
      "按描述改整图"完全一致。
    ⇒ 选乙。重绘仍由 `ensure_redraw_mask` 生成**框内白/框外黑**，不会被这里顶掉
      （本函数只认 `OPERATION_MOVE_OBJECT`）。
    """
    if job.operation != OPERATION_MOVE_OBJECT:
        return job
    return _append_full_image_mask(job, subject="移物")


def ensure_text_edit_mask(job: MediaEditJob) -> MediaEditJob:
    """文字编辑作业补蒙版：有框走框内白/框外黑，无框补全图白；其余作业原样返回。

    ★ E96-Ⅶ-18（按 B 案）：
    - **有 bbox**：交给 `ensure_redraw_mask`——同一套"框 → 蒙版"的换算（框在画面链
      输出尺寸基准里换算，窄框退化照样响亮抛）；
    - **无 bbox**：不造假框、也不空蒙版——补一张全图白（整图按提示词改）。
      空/黑蒙版会把"整图可改"变成"哪都不能改"，那才是真正的误伤。
    - 用户自带蒙版：原样返回（不覆盖）。

    ★ P-489：有框那一支把框**四边外扩**一圈再转蒙版（口径见
    `TEXT_EDIT_MASK_PADDING_RATIO` 的 Why）——全图路径没有蒙版边界、不会切字；
    框路径若把蒙版贴着 bbox 硬切，越过边界的笔画就被直边切断（跑出来的产物的 S）。
    """
    if job.operation != OPERATION_TEXT_EDIT:
        return job
    if any(item.role == INPUT_ROLE_MASK for item in job.inputs):
        return job
    if job.params.get("bbox") is not None:
        # 源图缺失时不传外扩，交给 `ensure_redraw_mask` 原有那句"没有源图"响亮报错。
        return ensure_redraw_mask(
            job,
            bbox_padding_ratio=TEXT_EDIT_MASK_PADDING_RATIO,
            bbox_padding_min_px=TEXT_EDIT_MASK_PADDING_MIN_PX,
        )
    return _append_full_image_mask(job, subject="文字编辑")


def _scale_bbox_coordinate(bbox: Mapping[str, Any], key: str, size: int) -> int:
    """`round(归一值/999*尺寸)`，夹在 `[0, size-1]`（999 会换算到 `size`，差一格到界外）。"""
    value = bbox.get(key)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"bbox.{key} 不是数字：{value!r}")
    return max(0, min(size - 1, round(value / BBOX_NORMALIZED_MAX * size)))


def _reject_audio_inputs(job: MediaEditJob) -> None:
    """音频输入这一格本地轨做不了（见模块头）——**出网之前**就拦下。"""
    if any(item.role == INPUT_ROLE_AUDIO for item in job.inputs):
        raise MediaEditUnsupportedError(AUDIO_INPUT_UNSUPPORTED_MESSAGE)


def _reject_reference_inputs(job: MediaEditJob) -> None:
    """参考图这一格本地轨没有消费点（P-53）——**出网之前**拦下，并给出两条出路。"""
    if any(item.role == INPUT_ROLE_REFERENCE for item in job.inputs):
        raise MediaEditUnsupportedError(REFERENCE_INPUT_UNSUPPORTED_MESSAGE)


def _upload_filename(item: MediaInput, index: int, local_path: Path) -> str:
    """上传用的 ASCII 名（**不用原件名**，见模块头那段 Why）。"""
    suffix = local_path.suffix if local_path.suffix.isascii() else ""
    return f"{UPLOAD_NAME_PREFIX}{index:0{UPLOAD_NAME_ORDINAL_DIGITS}d}{suffix}"


def _default_extension(spec: OperationSpec) -> str:
    return MEDIA_TYPE_EXTENSIONS.get(spec.media_type, ".bin")


def _select_outputs(outputs: tuple[Any, ...], spec: OperationSpec) -> tuple[Any, ...]:
    """按**媒体类型**挑产物（卡 8 会同时回多张；图与视频别混）。

    `category` 是**界面组名**（`images`/`videos`/`gifs`/`audio`，同 `comfyui_client`
    `OutputFile.category` 那段注释）——不是 `image`/`video` 那两个词。

    ★ 只收 `type == "output"`（`COMFYUI_OUTPUT_TYPES`）：ComfyUI history 的
    `outputs` 里，LoadVideo／LoadImage 这类加载节点会把自己的输入文件当
    `type="input"` 的条目带回来（`animated: true` 时还归 `videos` 组）；不过滤会把
    输入预览数成产物——超分曾因此数到 2 条 video → `_publish` 判「落点只有一个…回了
    2 个」必现失败（P-515）。生成引擎有同一道过滤，两条链口径一致。
    """
    wanted = (
        COMFYUI_IMAGE_CATEGORIES
        if spec.media_type == MEDIA_TYPE_IMAGE
        else COMFYUI_VIDEO_CATEGORIES
    )
    selected = tuple(
        item
        for item in outputs
        if item.category in wanted and getattr(item, "type", None) in COMFYUI_OUTPUT_TYPES
    )
    if not selected:
        categories = sorted({str(getattr(item, "category", "?")) for item in outputs})
        raise MediaEditUpstreamError(
            f"{spec.operation} 要的是 {spec.media_type} 产物，工作流回的却是 {categories}"
            "——把工作流的输出节点改成对的媒体类型，别把视频写进 .png。"
        )
    return selected


# ── P-485：扩图「灰底未回填」兜底──────────────────────────
#
# 现场（真机跑出来）：扩图产物 2224×1304，上/下两条边是 `ImagePadForOutpaint`
# 的 `* 0.5` 灰（实读 R≈120–134、均匀无内容）。工作流里
# `ImageCompositeMasked(destination=decode, source=load_source)` 无条件把原图
# 贴回解码图、`SaveImage` 无条件落盘 ⇒ 模型没把扩区画出来时，成品仍带灰边，
# 路由照旧 201 把它放进画布（用户反馈：「为何给我一个带灰边的扩图 那就是失败了」）。
#
# 本层守的判据（用户定下的口径）：**请求了扩边的方向，成品那一条边不许
# 还是扩图灰底**。判据只认「均匀中性灰」——真生成出来的夜空/星野亮度在灰带
# 之外（暗），不会误判。已知代价：模型若恰好在边上生成一片**平坦中性灰**的
# 天空/雾，会被当成失败（宁可拦下重试，也不把灰边成品交给用户）。
OUTPAINT_PAD_GRAY_LUMA_MIN: Final = 96.0
OUTPAINT_PAD_GRAY_LUMA_MAX: Final = 176.0
OUTPAINT_PAD_GRAY_MAX_CHANNEL_SPREAD: Final = 16
OUTPAINT_PAD_GRAY_MIN_FRACTION: Final = 0.95
OUTPAINT_PAD_GRAY_SAMPLE_STRIDE: Final = 2
# 只看扩边**最靠画布外边**的一窄条：模型可能只把扩边的内侧画出来（跑出来的现场
# 上下边各有 2/23px 被生成内容顶进来），整条边按比例判会漏；而画布最外边那一
# 窄条没有被贴回的源图影响——没画出来时它一定还是 0.5 灰底。
OUTPAINT_PAD_GRAY_EDGE_PX: Final = 16
OUTPAINT_SIDE_LABELS: Final = {
    "left": "左",
    "top": "上",
    "right": "右",
    "bottom": "下",
}


def _outpaint_requested_offsets(params: Mapping[str, Any]) -> dict[str, int] | None:
    """作业参数 → 四条边的扩边量；**旧调用形状（没给 offsets）回 `None`**。

    路由已做「全有或全无、整数、≥0、8 的倍数」四道校验（`_check_outpaint_offsets`）；
    这里只做防御性读法：任何一格不是 ≥0 整数就**放弃这一道兜底**（不误报，也不
    替路由补校验）。全 0 ⇒ 没有请求扩边，同样回 `None`。
    """
    offsets: dict[str, int] = {}
    for side, name in (
        ("left", "offset_left"),
        ("top", "offset_top"),
        ("right", "offset_right"),
        ("bottom", "offset_bottom"),
    ):
        value = params.get(name)
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return None
        offsets[side] = value
    return offsets if any(offsets.values()) else None


def _outpaint_edge_boxes(
    width: int, height: int, offsets: Mapping[str, int]
) -> dict[str, tuple[int, int, int, int]]:
    """四条扩边各自的**外缘检查区**（最靠画布外边的一窄条，去掉四角）。

    Why 去掉角：角同时属于相邻两条边。一条边被画出来时，角可能落在另一条边的
    灰带里；独占区只取「这条边自己」的那一段，避免 A 边的内容把 B 边的灰带
    冲淡到判据阈值以下而漏判。

    Why 只看外缘、不看整条边：模型可能只把扩边的**内侧**画出来（跑出来的现场：
    上/下边分别有 2/23px 被生成内容顶进来），整条边按比例判会漏；画布最外边
    那一窄条没有被贴回的源图影响，没画出来时一定还是 0.5 灰底。
    """
    left = offsets["left"]
    top = offsets["top"]
    right = offsets["right"]
    bottom = offsets["bottom"]
    edge = OUTPAINT_PAD_GRAY_EDGE_PX
    boxes: dict[str, tuple[int, int, int, int]] = {}
    if top > 0:
        boxes["top"] = (left, 0, width - right, min(top, edge))
    if bottom > 0:
        boxes["bottom"] = (left, height - min(bottom, edge), width - right, height)
    if left > 0:
        boxes["left"] = (0, top, min(left, edge), height - bottom)
    if right > 0:
        boxes["right"] = (width - min(right, edge), top, width, height - bottom)
    return boxes


def _band_is_unfilled_pad_gray(image: Image.Image, box: tuple[int, int, int, int]) -> bool:
    """这条边是不是「扩图灰底」：采样点绝大多数都是中性灰、亮度在灰带里。"""
    band = image.crop(box)
    width, height = band.size
    if width <= 0 or height <= 0:
        return False
    pixels = band.load()
    stride = OUTPAINT_PAD_GRAY_SAMPLE_STRIDE
    total = 0
    neutral_gray = 0
    for y in range(0, height, stride):
        for x in range(0, width, stride):
            red, green, blue = pixels[x, y]
            total += 1
            if (
                max(red, green, blue) - min(red, green, blue)
                <= OUTPAINT_PAD_GRAY_MAX_CHANNEL_SPREAD
                and OUTPAINT_PAD_GRAY_LUMA_MIN
                <= (red + green + blue) / 3
                <= OUTPAINT_PAD_GRAY_LUMA_MAX
            ):
                neutral_gray += 1
    return total > 0 and neutral_gray / total >= OUTPAINT_PAD_GRAY_MIN_FRACTION


def _reject_unfilled_outpaint(job: MediaEditJob, payload: bytes) -> None:
    """P-485：扩图成品若有边仍是灰底 ⇒ 抛错（**调用方在写盘之前调**）。

    Why 放在适配器而不是工作流里：工作流只用 ComfyUI 原生节点，没有「图是不是空的」
    这种判据节点；而「失败不许产出灰边成品」是产品口径，落点就在本层（产物落盘前
    唯一的拦截点）。
    """
    if job.operation != OPERATION_OUTPAINT:
        return
    offsets = _outpaint_requested_offsets(job.params)
    if offsets is None:
        return
    try:
        with Image.open(BytesIO(payload)) as image:
            rgb = image.convert("RGB")
    except Exception as error:  # noqa: BLE001 —— 第三方解码栈的任意异常
        logger.error(
            "扩图产物读不出来（%s）：%s",
            type(error).__name__,
            job.output_path,
            exc_info=True,
        )
        raise MediaEditUpstreamError(
            "扩图失败：工作流回的产物读不出来（不是有效图片），本次不产出成品。"
        ) from error

    width, height = rgb.size
    if (
        width <= offsets["left"] + offsets["right"]
        or height <= offsets["top"] + offsets["bottom"]
    ):
        logger.error(
            "扩图产物尺寸与扩边量不符（%s×%s，扩边 %s，落点 %s）",
            width,
            height,
            offsets,
            job.output_path,
        )
        raise MediaEditUpstreamError(
            f"扩图失败：产物尺寸 {width}×{height} 与请求的扩边量对不上"
            "（没有可回贴的源区），本次不产出成品。"
        )

    unfilled = tuple(
        side
        for side, box in _outpaint_edge_boxes(width, height, offsets).items()
        if _band_is_unfilled_pad_gray(rgb, box)
    )
    if not unfilled:
        return
    details = "、".join(
        f"{OUTPAINT_SIDE_LABELS[side]}{offsets[side]}px" for side in unfilled
    )
    logger.error(
        "扩图产物未回填（%s）：%s 仍是扩图灰底，产物丢弃",
        job.output_path,
        details,
    )
    raise MediaEditUpstreamError(
        "扩图失败：模型没有在扩出的边里生成内容"
        f"（{details} 仍是空白灰底），本次不产出成品。"
        "请重试；仍然如此请把扩图框调小后再试。"
    )


# ── P-261：ComfyUI 前置错误分类（运行时／缺模型／缺节点）────────────────
# ★ P-267：判词解析搬去 `canvas/media_editor.py`（生成链与编辑链**共用一份**），
#   本模块只保留"认出之后抛哪一类错"。判词形状与出处见那边的常量注释。


def _precondition_from_submit(result: Any) -> MediaEditPreconditionError | None:
    """发活被拒时先认三类前置；认不出回 `None`（调用方照旧出上游错）。"""
    return precondition_from_submit(
        getattr(result, "error", None), getattr(result, "node_errors", None)
    )


def _raise_precondition_if_matched(submitted: Any) -> None:
    """认得出前置就**抛**（两处发活失败分支共用，免得抄两份日志+raise）。"""
    precondition = _precondition_from_submit(submitted)
    if precondition is not None:
        logger.error(
            "本地轨前置条件未满足（%s）：%s", precondition.code, precondition.message
        )
        raise precondition


async def _call(awaitable: Any, context: str) -> Any:
    """把 `engines/` 那一族的错翻成本族的 `MediaEditUpstreamError`（**带状态码**）。

    `ComfyUIFilenameError` 是"本仓给的值不对"（它同时是 `ValueError`）⇒ 归到**没配好**
    那一格：它的成因是这条链上的名字不合规，不是上游坏了（照
    `ComfyUIFilenameError` 那段注释的分法）。

    ★ P-261：连接类异常（连不上／连接超时／代理失败）先于通用传输错拦下，翻成
    `MediaEditPreconditionError.runtime_not_running()`——**message/hint 里不带 httpx
    原始文本、URL 或凭据**；路由层据它出 503 四键体。
    """
    from engines.comfyui_client import ComfyUIClientError, ComfyUIFilenameError

    try:
        return await awaitable
    except ComfyUIFilenameError as error:
        logger.error("本地轨 %s：上传文件名不合规（%s）", context, error)
        raise MediaEditNotConfiguredError(f"本地轨 {context}：{error}") from error
    except ComfyUIClientError as error:
        status = getattr(error, "status_code", 502)
        logger.error("本地轨 %s 失败（%s）：%s", context, status, error)
        raise MediaEditUpstreamError(f"本地轨 {context} 失败：{error}", status_code=status) from error
    except (
        httpx.ConnectError,
        httpx.ConnectTimeout,
        httpx.ProxyError,
        ConnectionError,
    ) as error:
        # 只留异常**类型**进日志：`str(ConnectError)` 虽通常不带 URL，但底层库升级
        # 后可能带上；出网体更是一个字都不抄（见 `MediaEditPreconditionError`）。
        logger.error(
            "本地轨 %s：本地运行时不可达（%s）", context, type(error).__name__
        )
        raise MediaEditPreconditionError.runtime_not_running() from error
    except (httpx.HTTPError, OSError) as error:
        # Why 在这一层收传输／读盘异常：`ComfyUIClient` 的契约是"传输层原样穿出"
        # （`upload_image` 只包 HTTP 状态错）——本适配器是路由能看见的最后一层，
        # 不在这里翻，`httpx.ReadTimeout`／`FileNotFoundError` 会漏到 `create_app`
        # 的全局兜底，用户收到裸 `INTERNAL_ERROR`（P-43）。
        # `str(error) or type(error).__name__`：超时异常允许空消息，别让上屏句子
        # 只剩一个冒号。`status_code` 只进日志（路由层按既定口径固定 500）。
        detail = str(error) or type(error).__name__
        status = getattr(error, "status_code", 502)
        logger.error("本地轨 %s 失败（%s）：%s", context, status, detail)
        raise MediaEditUpstreamError(
            f"本地轨 {context} 失败：{detail}", status_code=status
        ) from error


__all__: list[str] = [
    "DEFAULT_UPLOAD_EXTENSION",
    "ENV_COMFYUI_BASE_URL",
    "ENV_COMFYUI_WORKFLOW_DIR",
    "ENV_STARDUST_DATA_DIR",
    "ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES",
    "LocalMediaEditor",
    "MEDIA_EDIT_TMP_PREFIX",
    "MIME_EXTENSIONS",
    "UPLOAD_NAME_PREFIX",
    "resolve_local_workflow",
]
