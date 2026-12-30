r"""模型目录路由：目录、图片/视频/语音列表与并发读写口。

## 路由

| 路径 | 方法与状态 | 响应体 |
|---|---|---|
| `GET /api/models` | 200 | 5 键对象：`imageModels` / `videoModels` / `audioModels` / `textModels` / `defaultTextModelId` |
| `GET /api/v1/models/config` | 200 | 与 `/api/models` 同体 |
| `GET /api/models/image` | 200 | 图片条目裸数组 |
| `GET /api/models/video` | 200 | 视频条目裸数组 |
| `GET /api/mention-models` | 200 | 提及面板条目裸数组（九键） |
| `GET /api/models/speech` | 200 | 语音后端条目裸数组 |
| `GET /api/v1/models/concurrency/limits` | 200 | `{items:[{model,total_concurrency}]}` |
| `POST /api/v1/models/concurrency/usage` | 201 | `{items:[{model,used_concurrency}]}` |

## 数据源

媒体目录的图片、视频、音频、文本四张表都是本仓的本地静态名册；目录口直接把这四张表
投影成客户端需要的形状，不再经过云端目录。语音口从音频表里按后端名派生，只保留
TTS 系后端（`minimax_tts` / `seedaudio`）以及带 `audioExtension` 的 `minimax_v3` 条目。

## 目录口的两组形状

- 图片/视频/提及三组走「区域可见 → 去区域字段」的本地投影；图片额外按显示序排序，
  提及口再按 `hideInModelPicker` 过滤。
- 目录口按客户端条目形状输出：键集与键序固定；值为 `None` 的键按“缺席”处理
  （`drop_undefined_keys`），不落成 `null`；`description` / `visibility` / `icon_url`
  在没有内容时出空串，`hot` 出 `False`。
- 本仓没有区域概念，因此统一使用单区域 `domestic`；不合并促销，也不输出
  `promotion` 键。

## 并发口

`limits` 的 `total_concurrency` 取本链的层内并发上限；`usage` 从生成账本的队列表
统计 `queued + running`，请求里未出现的模型按 0 回。两者都只读，不另建账本。
本仓没有云端计价名映射，`usage` 按请求中的模型名原样匹配队列表记录。

## 接线

模块不依赖工作区/服务实例，除 `usage` 需要 `app.state` 上的生成账本
（`canvas_group_executor.generate_engine.ledger`）外，其余路由只读本地名册。
`app.include_router(router)` 即可挂载。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import JSONResponse

from canvas.constants import MAX_REQUEST_BODY_BYTES
from canvas.group_execution import MAX_LAYER_CONCURRENCY
from canvas.model_registries import (
    AUDIO_MODELS,
    IMAGE_MODELS,
    TEXT_MODELS,
    VIDEO_MODELS,
)
from canvas.placeholder_lifecycle import (
    IMAGE_MODEL_DISPLAY_ORDER,
    MODEL_DISPLAY_ORDER_DEFAULT,
    is_visible_in_region,
    strip_region,
)
from canvas.value_semantics import trim_text, is_truthy
from engines.generation_ledger import GenerationLedger
from server.http_errors import error_response

logger = logging.getLogger(__name__)

router = APIRouter()

# 路由路径常量；APIRouter 挂载时会自行补前导斜杠。
MODELS_PATH: Final = "/api/models"
MODELS_CONFIG_PATH: Final = "/api/v1/models/config"
IMAGE_MODELS_PATH: Final = "/api/models/image"
VIDEO_MODELS_PATH: Final = "/api/models/video"
MENTION_MODELS_PATH: Final = "/api/mention-models"

# 单区域口径（理由见模块 docstring“目录口的两组形状”）。
SINGLE_REGION: Final = "domestic"

# 目录响应的五个键及其顺序是客户端契约，不能随源表顺序变化。
CATALOG_ENTRY_KEYS: Final = (
    "imageModels",
    "videoModels",
    "audioModels",
    "textModels",
    "defaultTextModelId",
)

# 提及口的池顺序：图片 → 视频 → 音频；不含文本。
MENTION_POOLS: Final = (
    ("image", IMAGE_MODELS),
    ("video", VIDEO_MODELS),
    ("audio", AUDIO_MODELS),
)

# 并发路由路径常量。
CONCURRENCY_LIMITS_PATH: Final = "/api/v1/models/concurrency/limits"
CONCURRENCY_USAGE_PATH: Final = "/api/v1/models/concurrency/usage"

# 本仓的“链上限”＝层内并发上限。层与层串行、层内 worker-pool，所以系统同时最多
# MAX_LAYER_CONCURRENCY 个生成在飞。这里直接引用该常量，避免再写一份数字。
LOCAL_TOTAL_CONCURRENCY: Final = MAX_LAYER_CONCURRENCY

# 并发口统计三张媒体表；文本表不在并发面上。
CONCURRENCY_MEDIA_TABLES: Final = (IMAGE_MODELS, VIDEO_MODELS, AUDIO_MODELS)

# ── 目录口媒体条目的键集与键序（客户端契约）──
#
# 目录响应按固定键序拼装；JSON 对象键序是契约的一部分（与 http_errors.py 同一理由），
# 因此这里显式列出，不依赖源表字段顺序。
CLOUD_MEDIA_ENTRY_KEY_ORDER: Final = (
    "id",
    "name",
    "backend",
    "model_name",
    "pricingId",
    "max_refs",
    "max_video_refs",
    "max_audio_refs",
    "max_file_refs",
    "referenceFileExtensions",
    "max_video_audio_refs",
    "videoExtension",
    "audioExtension",
    "referenceMediaLimits",
    "hideInModelPicker",
    "hiddenParamsByImageMode",
    "imageMode",
    "params",
    "promptRequired",
    "supportsLastFrameOnly",
    "cloudStatusPolling",
    "paramConstraints",
    "promptLabel",
    "promptMaxLength",
    "region",
    "subtitle",
    "promotion",
    "inputMediaLimits",
    "type",
    "display_name",
    "description",
    "tool_names",
    "visibility",
    "icon_url",
    "series_id",
    "hot",
    "mention_name",
)

# 文本条目只出这九个键；本地表多出的 model_name / backend 不进入目录响应。
CLOUD_TEXT_ENTRY_KEY_ORDER: Final = (
    "id",
    "name",
    "provider",
    "params",
    "promptMaxLength",
    "supportsVideo",
    "supportsAudio",
    "region",
    "subtitle",
)

# 三格没有内容时输出空串：description / visibility / icon_url。
CLOUD_ENTRY_EMPTY_STRING_KEYS: Final = ("description", "visibility", "icon_url")

# 布尔默认值：hot 缺省为 False。
CLOUD_ENTRY_DEFAULT_BOOL_KEYS: Final = (("hot", False),)


def drop_undefined_keys(entry: Mapping[str, Any]) -> dict[str, Any]:
    """
    剔掉值为 `None` 的键，模拟 JSON 序列化时 `undefined` 键整体消失的语义。

        本地名册由机器抽取，缺值会落成 `None`；若原样输出就会多出 `null` 键。这里统一
        按缺席处理。只剔 `None`：`False` / `0` / `""` 都要保留；键序不变。
    """
    return {key: value for key, value in entry.items() if value is not None}


def first_defined(*values: Any) -> Any:
    """依次返回第一个非 `None` 的值；`""` / `0` / `False` 都算有效值，不跳过。"""
    for value in values:
        if value is not None:
            return value
    return None


# ── A 组：本地表 → 出网数组（三个薄壳）──────────────────────────────


def region_visible_entries(
    table: Sequence[Mapping[str, Any]], region: str
) -> list[dict[str, Any]]:
    """
    按区域可见性过滤，去掉区域字段，并把缺值键按缺席处理。

        非 Mapping 的条目跳过并留痕：名册是机器生成的，脏条目不应让整条口 500，
        也不应被静默忽略。
    """
    visible: list[dict[str, Any]] = []
    for entry in table:
        if not isinstance(entry, Mapping):
            logger.warning(
                "名册里有一条不是对象的条目（%r）——按不可见处置，跳过", type(entry).__name__
            )
            continue
        if is_visible_in_region(entry, region):
            visible.append(drop_undefined_keys(strip_region(entry)))
    return visible


def sort_image_models_for_display(
    models: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """按显示顺序稳定排序：显式顺序表里的条目排前，其余保持原序。"""
    return sorted(
        models,
        key=lambda entry: IMAGE_MODEL_DISPLAY_ORDER.get(
            entry.get("id"), MODEL_DISPLAY_ORDER_DEFAULT
        ),
    )


def image_models_for_region(
    table: Sequence[Mapping[str, Any]], region: str
) -> list[dict[str, Any]]:
    """图片目录：过滤可见条目 → 去区域字段 → 按显示顺序排序。"""
    return sort_image_models_for_display(region_visible_entries(table, region))


def is_visible_in_model_picker(entry: Mapping[str, Any]) -> bool:
    """`hideInModelPicker` 不为 `True` 即视为可见；只有提及口使用它。"""
    return entry.get("hideInModelPicker") is not True


def to_mention_entry(entry: Mapping[str, Any], media_type: str) -> dict[str, Any]:
    """
    把一条媒体表条目拼成提及口九键条目。

        九键顺序固定；缺省字段按 `id` 回退；`description` / `icon_url` / `visibility`
        没有内容时输出空串；取到 `None` 的键按缺席处理。
    """
    return drop_undefined_keys(
        {
            "id": entry.get("id"),
            "type": media_type,
            "display_name": entry.get("name"),
            "model_name": first_defined(entry.get("model_name"), entry.get("id")),
            "mention_name": first_defined(
                entry.get("publicToken"), entry.get("model_name"), entry.get("id")
            ),
            "description": "",
            "icon_url": "",
            "visibility": "",
            "series_id": first_defined(entry.get("seriesId"), entry.get("id")),
        }
    )


def mention_entries(
    pools: Sequence[tuple[str, Sequence[Mapping[str, Any]]]], region: str
) -> list[dict[str, Any]]:
    """
    按图片 → 视频 → 音频的池顺序汇总提及条目；各池保持原序、不排序。

        两道过滤：区域可见性 + `hideInModelPicker`；不合并促销。
    """
    result: list[dict[str, Any]] = []
    for media_type, table in pools:
        for entry in table:
            if not isinstance(entry, Mapping):
                logger.warning(
                    "名册的 %s 池里有一条不是对象的条目（%r）——跳过",
                    media_type,
                    type(entry).__name__,
                )
                continue
            if not is_visible_in_region(entry, region):
                continue
            if not is_visible_in_model_picker(entry):
                continue
            result.append(to_mention_entry(entry, media_type))
    return result


# ── B 组：本地四表 → 目录口条目形状 ────────────────────────────────


def cloud_media_entry(entry: Mapping[str, Any], media_type: str) -> dict[str, Any]:
    """
    把一条本地媒体条目投影成目录口的媒体条目形状。

        键序由 `CLOUD_MEDIA_ENTRY_KEY_ORDER` 固定；`type` / `display_name` /
        `model_name` / `mention_name` / `series_id` 由本地字段派生；没有内容的
        `description` / `visibility` / `icon_url` 出空串，`hot` 出 `False`；其余本地有的
        键原样带出，缺值键在最后按缺席处理。
    """
    derived: dict[str, Any] = {
        "type": media_type,
        "display_name": entry.get("name"),
        "model_name": first_defined(entry.get("model_name"), entry.get("id")),
        "series_id": first_defined(entry.get("seriesId"), entry.get("id")),
        "mention_name": first_defined(
            entry.get("publicToken"), entry.get("model_name"), entry.get("id")
        ),
    }
    for key in CLOUD_ENTRY_EMPTY_STRING_KEYS:
        derived[key] = ""
    for key, default in CLOUD_ENTRY_DEFAULT_BOOL_KEYS:
        derived[key] = default

    result: dict[str, Any] = {}
    for key in CLOUD_MEDIA_ENTRY_KEY_ORDER:
        if key in derived:
            result[key] = derived[key]
        elif key in entry:
            result[key] = entry[key]
    return drop_undefined_keys(result)


def cloud_text_entry(entry: Mapping[str, Any]) -> dict[str, Any]:
    """
    把一条本地文本条目投影成目录口的文本条目形状。

        只输出 `CLOUD_TEXT_ENTRY_KEY_ORDER` 列出的九个键；本地多出的
        `model_name` / `backend` 不进入响应。
    """
    return drop_undefined_keys(
        {key: entry[key] for key in CLOUD_TEXT_ENTRY_KEY_ORDER if key in entry}
    )


def default_text_model_id(text_models: Sequence[Mapping[str, Any]]) -> str:
    """文本表的默认模型 id：取首项 `id`，空表回空串。"""
    if not text_models:
        return ""
    first_id = text_models[0].get("id")
    return first_id if isinstance(first_id, str) else ""


def catalog_body(
    *,
    image_models: Sequence[Mapping[str, Any]] = IMAGE_MODELS,
    video_models: Sequence[Mapping[str, Any]] = VIDEO_MODELS,
    audio_models: Sequence[Mapping[str, Any]] = AUDIO_MODELS,
    text_models: Sequence[Mapping[str, Any]] = TEXT_MODELS,
) -> dict[str, Any]:
    """
    目录口的 5 键响应体：按固定键序投影四张本地表。

        不做区域过滤、不排序；区域作用域不在本仓这一层。
    """
    return {
        "imageModels": [cloud_media_entry(entry, "image") for entry in image_models],
        "videoModels": [cloud_media_entry(entry, "video") for entry in video_models],
        "audioModels": [cloud_media_entry(entry, "audio") for entry in audio_models],
        "textModels": [cloud_text_entry(entry) for entry in text_models],
        "defaultTextModelId": default_text_model_id(text_models),
    }


# ── 语音目录：从音频表派生 ──────────────────────────────────────────
#
# 语音口从 AUDIO_MODELS 过滤保留 TTS 系条目；与图片/视频口有两处结构差异：
# 1. 不做 stripRegion、不过区域过滤，条目原样出网（seriesId 保留）；
# 2. 不排序。
# 派生表每次请求现算；表是模块级常量、运行期不改，因此结果稳定。
# 促销不合并，promotion 键不出，与其余目录口同口径。

# 语音路由路径；APIRouter 挂载时自行补前导斜杠。
SPEECH_MODELS_PATH: Final = "/api/models/speech"

# 语音谓词使用的后端名。
SPEECH_MODEL_BACKENDS: Final = ("minimax_tts", "seedaudio")
SPEECH_EXTENSION_BACKEND: Final = "minimax_v3"


def is_speech_model(entry: Mapping[str, Any]) -> bool:
    """
    语音口保留的后端：`minimax_tts`、`seedaudio`，以及带 `audioExtension`
        的 `minimax_v3`。`&&` 的优先级高于 `||`；`audioExtension` 按 JS 真值判断。
    """
    backend = entry.get("backend")
    if backend in SPEECH_MODEL_BACKENDS:
        return True
    return backend == SPEECH_EXTENSION_BACKEND and is_truthy(entry.get("audioExtension"))


def derived_audio_entries(
    table: Sequence[Mapping[str, Any]],
    keep: Callable[[Mapping[str, Any]], bool],
) -> list[dict[str, Any]]:
    """
    从音频表按谓词派生条目；不 strip 区域字段、不排序。

        非 Mapping 条目跳过并留痕；出网前按缺席规则剔除 `None` 键。
    """
    entries: list[dict[str, Any]] = []
    for entry in table:
        if not isinstance(entry, Mapping):
            logger.warning(
                "名册的音频池里有一条不是对象的条目（%r）——派生表按不可见处置，跳过",
                type(entry).__name__,
            )
            continue
        if keep(entry):
            entries.append(drop_undefined_keys(entry))
    return entries


def speech_model_entries(
    table: Sequence[Mapping[str, Any]] = AUDIO_MODELS,
) -> list[dict[str, Any]]:
    """语音目录的响应体：从音频表派生出的语音后端条目。"""
    return derived_audio_entries(table, is_speech_model)


# ── 路由 ────────────────────────────────────────────────────────────


def _entry_response(body: Any) -> Response:
    """200 ＋ `body`（裸数组或对象）。异常统一走本边界约定的 `{code, message}` 500。

    Why 显式包 `JSONResponse` 而不是直接 return：状态码与体一起在这一处钉住，
    与本仓其它路由的错误路径同一个出口形状（`error_response`）；裸数组也不经过
    FastAPI 的响应模型推断（`response_model=None`，与 `health_probe.py` 同一条）。
    """
    return JSONResponse(status_code=200, content=body)


@router.get(MODELS_PATH, response_model=None)
async def models_route() -> Response:
    """`GET /api/models`：返回 5 键目录对象；数据源是本地四张名册表。"""
    try:
        return _entry_response(catalog_body())
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="api/models")


@router.get(MODELS_CONFIG_PATH, response_model=None)
async def models_config_route() -> Response:
    """`GET /api/v1/models/config`：与 `/api/models` 同体的目录口。"""
    try:
        return _entry_response(catalog_body())
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="api/v1/models/config")


@router.get(IMAGE_MODELS_PATH, response_model=None)
async def image_models_route() -> Response:
    """`GET /api/models/image`：图片条目裸数组；单区域口径、不合并促销。"""
    try:
        return _entry_response(
            image_models_for_region(IMAGE_MODELS, SINGLE_REGION)
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="api/models/image")


@router.get(VIDEO_MODELS_PATH, response_model=None)
async def video_models_route() -> Response:
    """`GET /api/models/video`：视频条目裸数组；与图片口同构，但不做显示排序。"""
    try:
        return _entry_response(
            region_visible_entries(VIDEO_MODELS, SINGLE_REGION)
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="api/models/video")


@router.get(MENTION_MODELS_PATH, response_model=None)
async def mention_models_route() -> Response:
    """`GET /api/mention-models`：提及面板条目裸数组；九键条目。"""
    try:
        return _entry_response(
            mention_entries(MENTION_POOLS, SINGLE_REGION)
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="api/mention-models")


@router.get(SPEECH_MODELS_PATH, response_model=None)
async def speech_models_route() -> Response:
    """`GET /api/models/speech`：语音后端条目裸数组；不合并促销。"""
    try:
        return _entry_response(speech_model_entries())
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="api/models/speech")


# ── E-07 · GET api/v1/models/concurrency/limits（200）────────────────


def concurrency_limit_items() -> list[dict[str, Any]]:
    """
    生成并发上限条目：`{model, total_concurrency}`。

        `model` 取目录条目 id；上限取本链层内并发常量。按单区域口径取媒体三表；
        没有字符串 id 的条目跳过并留痕。本仓没有计价名映射，名字原样输出。
    """
    items: list[dict[str, Any]] = []
    for table in CONCURRENCY_MEDIA_TABLES:
        for entry in region_visible_entries(table, SINGLE_REGION):
            model = entry.get("id")
            if not isinstance(model, str):
                # 名字不是字符串的条目跳过并留痕，不往响应里塞 null
                # （禁止静默失败，工程规范第 7 条）。
                logger.warning(
                    "名册里有一条没有字符串 id 的条目（%r）——并发口按不可用跳过",
                    type(model).__name__,
                )
                continue
            items.append(
                {"model": model, "total_concurrency": LOCAL_TOTAL_CONCURRENCY}
            )
    return items


@router.get(CONCURRENCY_LIMITS_PATH, response_model=None)
async def concurrency_limits_route() -> Response:
    """
    `GET /api/v1/models/concurrency/limits`：返回 200 与上限条目。

        数据源是本地名册 + 本链上限；云端不可用的情况在本仓不产生。
    """
    try:
        return _entry_response({"items": concurrency_limit_items()})
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="api/v1/models/concurrency/limits")


# ── E-08 · POST api/v1/models/concurrency/usage（201）────────────────


class ModelConcurrencyNotWiredError(RuntimeError):
    """这台 app 上没有生成账本（`app.state.canvas_group_executor.generate_engine.ledger`）。"""


def _ledger(request: Request) -> GenerationLedger:
    """生成账本＝引擎上那一个（与 `generation_queue.py` / `generation_metrics.py`
    同一处挂点、同一把判据）。

    Why 不另建一份：`GenerationLedger` 揣着"读-改-写"的进程内锁与两个根——另建一份
    就是第二个写入方，两个实例各写各的锁，等于把第 1 层并发串行化撤掉
    （`generation_ledger.py` 模块头）。
    """
    engine = getattr(
        getattr(request.app.state, "canvas_group_executor", None), "generate_engine", None
    )
    ledger = getattr(engine, "ledger", None)
    if not isinstance(ledger, GenerationLedger):
        raise ModelConcurrencyNotWiredError(
            "这台 app 上没有接上生成账本（app.state.canvas_group_executor.generate_engine"
            " 不是 GenerationLedger）——并发占用读的就是队列表，不能另建一份"
            "（另建就是第二个写入方，与引擎那份各写各的锁）"
        )
    return ledger


def normalize_model_list(models: Any) -> list[str]:
    """规范化模型名列表：JS 风格 trim、跳空、去重；非字符串元素直接抛错。"""
    seen: set[str] = set()
    out: list[str] = []
    for raw in models:
        if not isinstance(raw, str):
            raise TypeError(
                "模型名必须是字符串（`normalizeModelList` 里那句 `raw.trim()`）"
            )
        model = trim_text(raw)
        if not model or model in seen:
            continue
        seen.add(model)
        out.append(model)
    return out


def used_concurrency_by_model(
    records: Sequence[Mapping[str, Any]], models: Sequence[str]
) -> list[dict[str, Any]]:
    """
    按请求中的模型名回填占用数：`{model, used_concurrency}`。

        计数 = 队列记录里的 `queued + running`；未出现的模型回 0。本仓没有计价名映射，
        按名字原样匹配。
    """
    counts: dict[str, int] = {}
    for record in records:
        name = record.get("model")
        if isinstance(name, str):
            counts[name] = counts.get(name, 0) + 1
    return [
        {"model": model, "used_concurrency": counts.get(model, 0)} for model in models
    ]


@router.post(CONCURRENCY_USAGE_PATH, status_code=status.HTTP_201_CREATED)
async def concurrency_usage_route(request: Request) -> Any:
    """
    `POST /api/v1/models/concurrency/usage`：返回 201 与占用条目。

        body 宽收未知键；`models` 不是数组时按空表。非对象/数组的标量体在解析层拒绝 400，
        空体按空对象处理。
    """
    payload, failure = await _json_body(request)
    if failure is not None:
        return failure
    raw_models = payload.get("models") if isinstance(payload, Mapping) else None
    try:
        models = normalize_model_list(raw_models if isinstance(raw_models, list) else [])
        records = await _ledger(request).read_queue_records()
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        return error_response(error, context="api/v1/models/concurrency/usage")
    return {"items": used_concurrency_by_model(records, models)}


# ── E-08 的 body 读取（与 E-09/E-10/E-11 同一份实现）───────────────
#
# 同名 `_read_body_within_limit` 本仓共 6 份：`server/app.py`、
# `server/routers/generation.py`、`generation_queue.py`、`text_versions.py`、
# `file_writes.py` 与本文件。各自保留一份的理由相同：导入会成环，把 body 读取
# 提到共享模块仍是账上欠账。这里同样逐块累计、空体回 `{}`、解析失败回 400，
# 并额外拒绝标量体。

PAYLOAD_TOO_LARGE_CODE: Final = "PAYLOAD_TOO_LARGE"
INVALID_JSON_CODE: Final = "INVALID_JSON"

# 标量体拒绝文案：客户端解析器的原始报错不直接复用，统一用本边界自己这句。
STRICT_BODY_MESSAGE: Final = "request body must be a JSON object"


async def _read_body_within_limit(request: Request) -> bytes | None:
    """读完整 body；超过上限回 `None`（调用方回 413）。"""
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_REQUEST_BODY_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _payload_too_large() -> JSONResponse:
    return JSONResponse(status_code=413, content={"code": PAYLOAD_TOO_LARGE_CODE})


def _invalid_json(detail: str) -> JSONResponse:
    return JSONResponse(
        status_code=400, content={"code": INVALID_JSON_CODE, "message": detail}
    )


async def _json_body(request: Request) -> tuple[Any, JSONResponse | None]:
    """
    读取并解析 JSON body；失败时返回 `(None, 响应)`。

        标量体（`null` / 数字 / 字符串 / 布尔）在解析层拒绝 400；空体回 `{}`。
    """
    raw = await _read_body_within_limit(request)
    if raw is None:
        return None, _payload_too_large()
    if not raw:
        return {}, None
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as error:
        return None, _invalid_json(str(error))
    if not isinstance(payload, (dict, list)):
        logger.warning(
            "E-08：请求体是标量（%r）——解析层拒绝，不许当「没给 models」照跑",
            payload,
        )
        return None, _invalid_json(STRICT_BODY_MESSAGE)
    return payload, None


__all__ = [
    "CATALOG_ENTRY_KEYS",
    "CLOUD_ENTRY_DEFAULT_BOOL_KEYS",
    "CLOUD_ENTRY_EMPTY_STRING_KEYS",
    "CLOUD_MEDIA_ENTRY_KEY_ORDER",
    "CLOUD_TEXT_ENTRY_KEY_ORDER",
    "CONCURRENCY_LIMITS_PATH",
    "CONCURRENCY_MEDIA_TABLES",
    "CONCURRENCY_USAGE_PATH",
    "IMAGE_MODELS_PATH",
    "LOCAL_TOTAL_CONCURRENCY",
    "ModelConcurrencyNotWiredError",
    "concurrency_limit_items",
    "normalize_model_list",
    "used_concurrency_by_model",
    "MENTION_MODELS_PATH",
    "MENTION_POOLS",
    "MODELS_CONFIG_PATH",
    "MODELS_PATH",
    "SINGLE_REGION",
    "SPEECH_EXTENSION_BACKEND",
    "SPEECH_MODEL_BACKENDS",
    "SPEECH_MODELS_PATH",
    "VIDEO_MODELS_PATH",
    "catalog_body",
    "cloud_media_entry",
    "cloud_text_entry",
    "default_text_model_id",
    "derived_audio_entries",
    "drop_undefined_keys",
    "first_defined",
    "image_models_for_region",
    "is_speech_model",
    "is_visible_in_model_picker",
    "mention_entries",
    "region_visible_entries",
    "router",
    "sort_image_models_for_display",
    "speech_model_entries",
    "to_mention_entry",
]
