r"""编辑插头的**云轨**适配器——**官方 API，经云网关**（**本模块自定接口**）。

## 这条轨落了什么、没落什么

| 落了 | 没落（「连云端」那条） |
|---|---|
| **端点表**：12 条各打哪个云端点、哪个供应商、哪个模型名 | **真 POST**：上传 → 提交 → 轮询 → 下载四跳 |
| **凭据闸**：两个键缺哪个都响亮失败，句子能照着做 | 各家回体的解析（v2 族的提交/轮询两件未逐行读） |
| **第二套判据**：卡 4 按入参 `model` 在云轨内部再分岔 | `activeGenerations` 那一族"活动任务恢复"（本仓没有对应实现） |

⇒ 凭据**齐**时本适配器**照样响亮失败**（`MediaEditUnsupportedError`），句子里带上是哪个端点。
**这不是"半成品"，是如实记录**：本轮的硬边界是**不连云端**，所以不存在"能跑但没验过"
的一格——那种格子比没有更坏。

★ 本模块**没有 HTTP 客户端**（对比 `canvas/asr_cloud.py` / `canvas/media_editor_local.py`）：
一个有客户端却不发请求的适配器，只会诱使下一个人"顺手把它接上"而没人记得它没验过。

## 端点表出处

端点串来自随包配置的兜底值（配置缺位时生效的那一份）。上传口另一条：
`/api/v1/files/upload`。

⚠️ **卡 10／12 那两个 MediaKit 端点不在配置表里**（没有随包配置可继承）⇒
本模块自定常量名（见 `DEFERRED_VIDEO_ENDPOINTS`）。这两条是**后置**的，本轮没有路由。

## 凭据

两个键与 ASR 云轨**同一套**（`canvas/asr_cloud.py` 的同名环境常量）——同一个云网关、
同一份凭据，别为这一族另起两个名字（那会让"配了一份、另一族不认"变成排查现场）。
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from canvas.media_editor import (
    OPERATION_ENHANCE_IMAGE,
    OPERATION_ERASE,
    OPERATION_VIDEO_UPSCALE,
    OPERATION_LAYER_DECOMPOSE,
    OPERATION_LIP_SYNC,
    OPERATION_MOVE_OBJECT,
    OPERATION_OUTPAINT,
    OPERATION_REDRAW,
    OPERATION_REMOVE_BACKGROUND,
    OPERATION_SUPER_RESOLUTION,
    TRACK_CLOUD,
    VALID_OPERATIONS,
    MediaEditJob,
    MediaEditNotConfiguredError,
    MediaEditResult,
    MediaEditUnsupportedError,
    require_runnable_operation,
)
from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)


# ── 凭据（与 ASR 云轨同一套键，`canvas/asr_cloud.py` 的云网关环境常量）──────────

ENV_MEDIA_EDIT_CLOUD_BASE_URL: Final = "MINIMAX_CLOUD_BASE_URL"
ENV_MEDIA_EDIT_CLOUD_API_KEY: Final = "MINIMAX_API_KEY"

# 上传口全族**同一条**。
CLOUD_UPLOAD_PATH: Final = "/api/v1/files/upload"


# ── 供应商与模型名 ──────────────────────────────────────────────────────

VENDOR_KLING: Final = "kling"
VENDOR_VOLC_MEDIAKIT: Final = "volc_mediakit"
VENDOR_SEEDREAM: Final = "seedream"
VENDOR_CLOUD_IMAGE: Final = "nano_banana"
VENDOR_JIMENG: Final = "jimeng"
VENDOR_MINIMAX_V3: Final = "minimax_v3"
VENDOR_CLOUD_TOOL: Final = "cloud_tool"

# 卡 4 那两颗模型名。
REDRAW_MODEL_CLOUD_IMAGE: Final = "nano_banana"
REDRAW_MODEL_SEEDREAM: Final = "seedream_5_pro"

# 卡 3／4 Seedream 那支的模型名。
SEEDREAM_IMAGE_MODEL: Final = "doubao-seedream-5-0-pro-260628"
# 卡 4 nano 那支的模型名。
CLOUD_IMAGE_MODEL: Final = "nano_banana_2"
# 卡 8 的模型名。
SEEDREAM_LAYER_MODEL: Final = "seedream-5-layer-decompose"


@dataclass(frozen=True)
class CloudEndpoint:
    """一条操作在云轨上要打的端点（**提交**那一跳 ＋ 有轮询时的**查询**那一跳）。

    `query_path` 里的 `{task_id}` 是占位符；`None` ＝ 这条**没有查询跳**
    （卡 8 是同步 POST，一次调用带约 900 秒超时）。
    """

    operation: str
    vendor: str
    submit_path: str
    query_path: str | None
    model: str | None = None


# 一条操作可能有**多个**端点（卡 4 按入参 `model` 分岔）——表的值是**有序**的，
# 第 0 条是缺省那条（严格不等语义：只有 model 恰好是 seedream_5_pro 才走另一个）。
_CLOUD_ENDPOINTS: Final[Mapping[str, tuple[CloudEndpoint, ...]]] = {
    OPERATION_LIP_SYNC: (
        CloudEndpoint(
            operation=OPERATION_LIP_SYNC,
            vendor=VENDOR_KLING,
            submit_path="/api/v1/video/kling/lip-sync",
            query_path="/api/v1/video/kling/lip-sync/{task_id}",
        ),
    ),
    OPERATION_ENHANCE_IMAGE: (
        CloudEndpoint(
            operation=OPERATION_ENHANCE_IMAGE,
            vendor=VENDOR_VOLC_MEDIAKIT,
            submit_path="/api/v2/image/enhance/generate",
            query_path="/api/v2/image/enhance/tasks",
        ),
    ),
    OPERATION_ERASE: (
        CloudEndpoint(
            operation=OPERATION_ERASE,
            vendor=VENDOR_SEEDREAM,
            submit_path="/api/v2/image/seedream/generate",
            query_path="/api/v2/image/seedream/tasks",
            model=SEEDREAM_IMAGE_MODEL,
        ),
    ),
    OPERATION_REDRAW: (
        # ★ 缺省那条＝nano-banana
        CloudEndpoint(
            operation=OPERATION_REDRAW,
            vendor=VENDOR_CLOUD_IMAGE,
            submit_path="/api/v1/image/nano_banana/generate",
            query_path=None,  # nano 编辑是同步长口
            model=CLOUD_IMAGE_MODEL,
        ),
        CloudEndpoint(
            operation=OPERATION_REDRAW,
            vendor=VENDOR_SEEDREAM,
            submit_path="/api/v2/image/seedream/generate",
            query_path="/api/v2/image/seedream/tasks",
            model=SEEDREAM_IMAGE_MODEL,
        ),
    ),
    OPERATION_OUTPAINT: (
        CloudEndpoint(
            operation=OPERATION_OUTPAINT,
            vendor=VENDOR_CLOUD_IMAGE,
            submit_path="/api/v1/image/nano_banana/generate",
            query_path=None,
            model=CLOUD_IMAGE_MODEL,
        ),
    ),
    OPERATION_MOVE_OBJECT: (
        CloudEndpoint(
            operation=OPERATION_MOVE_OBJECT,
            vendor=VENDOR_CLOUD_IMAGE,
            submit_path="/api/v1/image/nano_banana/generate",
            query_path=None,
            model=CLOUD_IMAGE_MODEL,
        ),
    ),
    OPERATION_REMOVE_BACKGROUND: (
        CloudEndpoint(
            operation=OPERATION_REMOVE_BACKGROUND,
            vendor=VENDOR_JIMENG,
            submit_path="/api/v2/image/remove-background/generate",
            query_path="/api/v2/image/remove-background/tasks",
        ),
    ),
    OPERATION_LAYER_DECOMPOSE: (
        CloudEndpoint(
            operation=OPERATION_LAYER_DECOMPOSE,
            vendor=VENDOR_SEEDREAM,
            submit_path="/api/v1/image/seedream/layer-decompose",
            # ★ **同步 POST**：一次长超时的 POST（约 900 秒），
            # 没有第二条查询端点。
            query_path=None,
            model=SEEDREAM_LAYER_MODEL,
        ),
    ),
    OPERATION_SUPER_RESOLUTION: (
        CloudEndpoint(
            operation=OPERATION_SUPER_RESOLUTION,
            vendor=VENDOR_CLOUD_TOOL,
            submit_path="/api/v1/tool/super-resolution/generate",
            query_path="/api/v1/tool/super-resolution/tasks",
        ),
    ),
    OPERATION_VIDEO_UPSCALE: (
        CloudEndpoint(
            operation=OPERATION_VIDEO_UPSCALE,
            vendor=VENDOR_MINIMAX_V3,
            submit_path="/api/v1/video/minimax-v3/enhancement/generate",
            query_path="/api/v1/video/minimax-v3/tasks",
        ),
    ),
}

# ★ 两个 MediaKit 视频端点**不在**随包配置表里（配置块零命中）
# ⇒ 常量名**本仓自定**，记录。这两条是**后置**的，本轮没有路由。
DEFERRED_VIDEO_ENDPOINTS: Final[Mapping[str, CloudEndpoint]] = {
    "enhance-video-mediakit": CloudEndpoint(
        operation="enhance-video-mediakit",
        vendor=VENDOR_VOLC_MEDIAKIT,
        submit_path="/api/v1/video/mediakit/generate",
        query_path="/api/v1/video/mediakit/tasks/{task_id}",
    ),
    "erase-subtitle-mediakit": CloudEndpoint(
        operation="erase-subtitle-mediakit",
        vendor=VENDOR_VOLC_MEDIAKIT,
        submit_path="/api/v1/video/mediakit/erase-subtitle/generate",
        query_path="/api/v1/video/mediakit/erase-subtitle/tasks/{task_id}",
    ),
}


def cloud_endpoints(operation: str) -> tuple[CloudEndpoint, ...]:
    """一条操作的候选端点（**有序**：第 0 条是缺省那条）。不认识 ⇒ 响亮失败。"""
    endpoints = _CLOUD_ENDPOINTS.get(operation)
    if endpoints is None:
        raise MediaEditUnsupportedError(
            f"未识别的编辑操作：{operation!r}。可选值：{', '.join(VALID_OPERATIONS)}"
        )
    return endpoints


def select_cloud_endpoint(operation: str, model: Any = None) -> CloudEndpoint:
    """选端点：`model` **恰好**等于 `"seedream_5_pro"` ⇒ Seedream，其余（含没给）⇒ 缺省那条。

    ★ 判据：只有 model 恰好等于 seedream_5_pro 才走 Seedream，
    其余（含没给）⇒ 缺省 nano 支。严格不等 ⇒ `None`／空串／拼错的名字**全走缺省那条**，
    不是报错。这一格是行为契约（改判据＝改行为），但**DTO 层已经把值域锁死**
    （`REDRAW_MODELS` 白名单），所以"拼错也放行"到不了这里——两道闸各守各的。
    """
    endpoints = cloud_endpoints(operation)
    for endpoint in endpoints:
        if endpoint.model == SEEDREAM_IMAGE_MODEL and model == REDRAW_MODEL_SEEDREAM:
            return endpoint
    return endpoints[0]


class CloudMediaEditor:
    """云轨：**端点表 ＋ 凭据闸**（真调用是「连云端」那条，见模块头那张表）。"""

    # 轨名用同族常量（本地轨那件同样写 `TRACK_LOCAL`）——两处口径一致，禁裸字面量。
    name: Final = TRACK_CLOUD

    def __init__(self, *, base_url: str | None = None, api_key: str | None = None) -> None:
        self._explicit_base_url = base_url
        self._explicit_api_key = api_key

    @property
    def base_url(self) -> str:
        """云网关基址（三级：参数 → env → 抛）。末尾斜杠一并剪掉。"""
        for value, origin in (
            (self._explicit_base_url, "参数 base_url"),
            (
                os.environ.get(ENV_MEDIA_EDIT_CLOUD_BASE_URL),
                f"环境变量 {ENV_MEDIA_EDIT_CLOUD_BASE_URL}",
            ),
        ):
            if value is None:
                continue
            if not trim_text(value):
                logger.warning("%s 是空串/纯空白，按「没配」处理，继续往下找", origin)
                continue
            return value.rstrip("/")
        raise MediaEditNotConfiguredError(self._missing_credentials_message())

    @property
    def api_key(self) -> str:
        for value, origin in (
            (self._explicit_api_key, "参数 api_key"),
            (
                os.environ.get(ENV_MEDIA_EDIT_CLOUD_API_KEY),
                f"环境变量 {ENV_MEDIA_EDIT_CLOUD_API_KEY}",
            ),
        ):
            if value is None:
                continue
            if not trim_text(value):
                logger.warning("%s 是空串/纯空白，按「没配」处理，继续往下找", origin)
                continue
            return value
        raise MediaEditNotConfiguredError(self._missing_credentials_message())

    def _missing_credentials_message(self) -> str:
        """句子要**说清改哪个变量**（两个都写上——缺哪个都可能是现场）。"""
        return (
            f"云端编辑未配置：请设置 {ENV_MEDIA_EDIT_CLOUD_BASE_URL}（云网关地址）"
            f"与 {ENV_MEDIA_EDIT_CLOUD_API_KEY}（凭据）。"
            f"（与 ASR／TTS 两族**同一套键**——同一个云网关。）"
        )

    async def run(self, job: MediaEditJob) -> MediaEditResult:
        spec = require_runnable_operation(job.operation)
        endpoint = select_cloud_endpoint(job.operation, job.params.get("model"))
        # 凭据闸在**出网之前**（本模块本轮也不出网）：缺凭据与"这一跳没接"是**两句不同的话**，
        # 先报哪一句取决于哪一件先发生——先查凭据（它是配置事故，排障顺序更靠前）。
        self.base_url
        self.api_key
        raise MediaEditUnsupportedError(self._not_wired_message(spec.operation, endpoint))

    def _not_wired_message(self, operation: str, endpoint: CloudEndpoint) -> str:
        """如实记录：端点已定、真调用未接（**不许**让人以为它跑过）。"""
        query = endpoint.query_path or "（无查询跳：同步 POST）"
        return (
            f"云轨的 {operation!r} 这一跳**还没接**：端点已登记——"
            f"{endpoint.vendor} 提交 {endpoint.submit_path}、查询 {query}"
            f"（模型 {endpoint.model or '—'}）。"
            "本模块只落插头（端点表 ＋ 凭据闸）；真调用属于「连云端」那条——"
            "在那之前本适配器**不出网**，也不回一个假产物。"
        )


__all__: list[str] = [
    "CLOUD_UPLOAD_PATH",
    "CloudEndpoint",
    "CloudMediaEditor",
    "DEFERRED_VIDEO_ENDPOINTS",
    "ENV_MEDIA_EDIT_CLOUD_API_KEY",
    "ENV_MEDIA_EDIT_CLOUD_BASE_URL",
    "CLOUD_IMAGE_MODEL",
    "REDRAW_MODEL_CLOUD_IMAGE",
    "REDRAW_MODEL_SEEDREAM",
    "SEEDREAM_IMAGE_MODEL",
    "SEEDREAM_LAYER_MODEL",
    "cloud_endpoints",
    "select_cloud_endpoint",
]
