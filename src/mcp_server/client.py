r"""画布网关的异步客户端 —— 工具面到路由面的**唯一**接缝。

## 一张表：每个工具打哪条路由

> 说明：本表按**族**分两节（类 1 那张在上面，类 6 / 类 4 在下面）；后来再补
> 一节（类 5 / 类 2 / 类 3 / 类 8）。路由见各方法 docstring。

| 工具 | 路由 | 方法 | 本仓落点 |
|---|---|---|---|
| `canvas_list_nodes` | `/api/canvas/nodes` | GET | `server/app.py` 的 `@app.get("/api/canvas/nodes")`（此后用符号名形态） |
| `canvas_get_node` | `/api/canvas/nodes/detail` | POST | `server/app.py` 的 `node_details` |
| `canvas_grep_text` | 同上（取全文，本地 grep） | POST | `server/app.py` 的 `node_details` |
| `canvas_read_text` | 同上（取全文，本地开窗） | POST | `server/app.py` 的 `node_details` |
| `canvas_apply_text_edits` | `/api/canvas/text-node/apply-edits` | POST | `src/server/app.py` 的 `apply_edits_route` |
| `canvas_group_nodes` | `/api/canvas/group` | POST | `src/server/app.py` 的 `group_route` |
| `canvas_group_recent_outputs` | `/api/canvas/group-recent-outputs` | POST | `routers/small_routes.py` 的 `group_recent_outputs_route` |
| `canvas_write_node`（text） | `/api/canvas/text-node` | POST | `src/server/app.py` 的 `text_node_route` |
| `canvas_write_node`（table） | `/api/canvas/table-node` | POST | `server/app.py` 的 `table_node_route` |
| `canvas_write_node`（media，URL） | `/api/files/import-url` → `/api/canvas/media-node` | POST | `routers/upload_import.py` 的 `import_url_route` → `server/app.py` 的 `media_node_route` |
| `canvas_ungroup_node` | `/api/canvas/ungroup` | POST | `src/server/app.py` 的 `ungroup_route` |
| `list_comfyui_template` / `list_comfyui_workflow` | `/api/comfyui/workflows` | GET | `routers/comfyui_workflows.py` 的 `list_workflows_route` |
| `get_comfyui_workflow`（workflow_id 支） | `/api/comfyui/workflows/{workflow_id}` | GET | `routers/comfyui_workflows.py` 的 `get_workflow_route` |
| `get_comfyui_workflow`（source_node_id 支） | `/api/comfyui/node-workflows/{source_node_id}` | GET | `routers/comfyui_workflows.py` 的 `get_node_workflow_route` |
| `get_comfyui_workflow`（include_graph） | `/api/comfyui/workflows/{workflow_id}/export` | GET | `routers/comfyui_workflows.py` 的 `export_workflow_route` |
| `get_comfyui_workflow`（include_parameters） | `/api/comfyui/workflows/draft-parameters` | POST | `routers/workflow_draft_params.py` 的 `draft_parameters_route` |
| `run_comfyui_workflow` | `/api/comfyui/workflows/{workflow_id}/run` | POST | `routers/workflow_run.py` 的 `run_workflow_route` |
| `get_comfyui_run_status` | `/api/comfyui/runs/{run_id}/status` | GET | `routers/comfyui_workflows.py` 的 `run_status_route` |
| `edit_comfyui_workflow` | `/api/comfyui/workflows/edit` | POST | `routers/comfyui_workflows.py` 的 `edit_workflow_route` |
| `save_comfyui_workflow` | `/api/comfyui/workflows/save-node-workflow` | POST | `routers/comfyui_workflows.py` 的 `save_node_workflow_route` |
| `save_comfyui_run_as_workflow` | `/api/comfyui/runs/{run_id}/save-workflow` | POST | `routers/comfyui_workflows.py` 的 `save_run_workflow_route` |
| `add_comfyui_workflow` / `open_comfyui` | `/api/comfyui/workflows/{workflow_id}/open` | POST | `routers/comfyui_workflows.py` 的 `open_workflow_route` |
| `generate_image` | `/api/generate/image/submit` | POST | `routers/generation.py` 的 `generate_image_submit_route` |
| `generate_video` | `/api/generate/video/submit` | POST | `routers/generation.py` 的 `generate_video_submit_route` |
| `generate_audio_speech` | `/api/generate/speech`（同步口）＋ `/api/speech/voices` | POST／GET | `routers/generation.py` 的 `GENERATE_SPEECH_PATH` ／ `routers/voice_isolation.py` 的 `speech_voices_route` |
| `list_capabilities` | `/api/models` ＋ `/api/models/speech` ＋ `/api/v1/models/concurrency/limits` | GET | `routers/model_catalog.py` 的 `models_route` ／ `speech_models_route` ／ `concurrency_limits_route` |
| `get_model_concurrency` | `/api/v1/models/concurrency/limits` ＋ `/api/v1/models/concurrency/usage` | GET／POST | `routers/model_catalog.py` 的 `concurrency_limits_route` ／ `concurrency_usage_route` |
| `audio_meta` | **无路由**：本地 ffprobe（`audio_probe.py`） | — | 本仓同样在工具进程内跑 ffprobe |
| 生成任务轮询（`generate_image`/`generate_video` 的第二段） | `/api/generate/tasks/{task_id}/query` | GET | `routers/generation_task_query.py` 的 `generation_task_query_route` |
| `generation_record` | `/api/generate/tasks/{task_id}/record` | GET | `routers/generation_task_query.py` 的 `generation_record_route` |
| `merge_videos` | `/api/edit/concatenate-videos` | POST | `routers/media_edit.py` 的 `concatenate_videos_route` |
| `image_remove_background` | `/api/edit/remove-background` | POST | `routers/media_edit.py` 的 `remove_background_route` |
| `media_transcribe`（lyrics） | `/api/edit/asr` | POST | `routers/media_edit.py` 的 `asr_route` |
| `media_transcribe`（subtitle） | `/api/edit/asr-mediakit` ／ `/api/edit/asr-whisper` | POST | `routers/media_edit.py` 的 `asr_media_kit_route` ／ `asr_whisper_route` |
| `voice_prepare`（search_catalog） | `/api/speech/voices` | GET | `routers/voice_isolation.py` 的 `speech_voices_route` |
| `voice_prepare`（clone ／ design） | `/api/speech/voice_clone` ／ `/api/speech/voice_design` | POST | `routers/voice_isolation.py` 的 `voice_clone_route` ／ `voice_design_route` |
| `asset_center_search` | `/api/asset-center/search` | GET | `src/server/routers/asset_center.py` 的 `search` |
| `asset_center_use_entity` | `/api/asset-center/entities/{id}/materialize` | POST | `src/server/routers/asset_center.py` 的 `materialize` |
| `memory`（list ／ search） | `/api/memory` ／ `/api/memory/search` | GET | `routers/memory.py` 的 `list_memories` ／ `search_memories` |
| `memory`（read ／ write ／ delete） | `/api/memory` ／ `/api/memory/{scope}/{name}` | GET／POST／DELETE | `routers/memory.py` 的 `read_memory` ／ `write_memory` ／ `delete_memory` |
| `web_media`（yt-dlp 族） | `/api/web-media/yt-dlp` | POST | `src/canvas/misc_ops.py` 的 `WEB_MEDIA_PATH` |
| `web_media`（直链图片那一支） | `/api/files/import-url` ＋ `/api/canvas/media-node` | POST | `routers/upload_import.py` 的 `import_url_route` ／ `server/app.py` 的 `media_node_route` |
| `ffmpeg` 产物入册 | `/api/files/import-external` | POST | `routers/upload_import.py` 的 `import_external_route` |
| `ffmpeg` 画布回写（替换那一半） | `/api/canvas/media-node` ＋ `/api/canvas/nodes/delete` | POST | `server/app.py` 的 `media_node_route` ／ `delete_nodes_route` |
| `ffmpeg`（本机执行） | **无路由**：工具进程内跑 `ffmpeg`（`ffmpeg_runner.py`） | — | 既有决策：「MCP 自持、不做 HTTP 版」 |
| `select_image_recipe` ／ `subtitle_format` | **无路由、无对应实现**：可读失败（见各自工具模块头） | — | 本仓无配方库/知识库、无 v2 字幕样式系统 |

**路由是唯一的写入口**（本次硬约束）：服务端在路由那一层持锁、走写者栅栏
（`internal_writer`），绕过它直写 `canvas.json` 就是绕过全部并发保护。

## 错误怎么走

非 2xx → 解 `{code, message}` → 抛 `CanvasRouteError`（**不在这里拼给 agent 的文案**，
那是 `registry.py` 的活——一个地方拼，工具们同一种形状）。
连不上/超时 → `CanvasServerUnreachableError`。

## 传输层可注入（测试用）

`transport` 参数收一个 `httpx.AsyncBaseTransport`：用例直接挂
`httpx.ASGITransport(app=create_app(...))`，于是"工具 → 路由 → 画布模块"这条链
**在进程内真跑一遍**（不起真端口，也不是 mock）。生产不传，走真网络。
"""

from __future__ import annotations

import base64
from collections.abc import Mapping
from typing import Any, Final
from urllib.parse import quote

import httpx

from mcp_server.config import (
    DEFAULT_CONNECT_TIMEOUT_SECONDS,
    SESSION_ID_HEADER,
    CanvasServerConfig,
)
from mcp_server.errors import (
    CanvasResponseShapeError,
    CanvasRouteError,
    CanvasServerUnreachableError,
    parse_error_details,
)

# 路由路径常量。**写在一处**：路径是接缝的名字，散落九处就会各漂各的。
NODES_PATH: Final = "/api/canvas/nodes"
NODES_DETAIL_PATH: Final = "/api/canvas/nodes/detail"
TEXT_NODE_PATH: Final = "/api/canvas/text-node"
TABLE_NODE_PATH: Final = "/api/canvas/table-node"
MEDIA_NODE_PATH: Final = "/api/canvas/media-node"
IMPORT_URL_PATH: Final = "/api/files/import-url"
PROJECT_ASSETS_PATH: Final = "/api/files"
PROJECT_ASSET_EDIT_PATHS: Final[Mapping[str, str]] = {
    "move": "/api/files/move",
    "duplicate": "/api/files/duplicate",
    "delete": "/api/files/delete",
}
GROUP_PATH: Final = "/api/canvas/group"
UNGROUP_PATH: Final = "/api/canvas/ungroup"
GROUP_RECENT_OUTPUTS_PATH: Final = "/api/canvas/group-recent-outputs"
APPLY_EDITS_PATH: Final = "/api/canvas/text-node/apply-edits"

# 项目总控与整份画布保存。版本头与 `server/app.py` 的线上契约同名；
# 客户端不反向 import 应用装配，避免把 FastAPI 服务依赖带进独立 MCP 进程。
CANVAS_PATH: Final = "/api/canvas"
CANVAS_WORKFLOWS_PATH: Final = "/api/canvas/workflows"
PROJECTS_PATH: Final = "/api/projects"
PROJECTS_SWITCH_PATH: Final = "/api/projects/switch"
PROJECT_ARCHIVE_EXPORT_PATH: Final = "/api/projects/archive/export-zip"
PROJECT_ARCHIVE_IMPORT_PATH: Final = "/api/projects/archive/import-zip"
CANVAS_VERSION_HEADER: Final = "x-stardust-canvas-version"
CANVAS_BASE_VERSION_HEADER: Final = "x-stardust-canvas-base-version"
DEPENDENCY_LINEAGE_PATH: Final = "/api/dependencies/{asset_id}/{direction}"

# 详情路由一次最多几个 id。schema 上限：一次最多 50 个 id；
# 本仓路由没有这条上限（`GetNodeDetailsDto` 只有 `@ArrayMinSize(1)`），
# 所以这道闸由 MCP 这层把——见画布读工具的 `_batch_ids`。
NODE_DETAILS_MAX_IDS: Final = 50

# ── 类 6（ComfyUI）与类 4（生成与能力发现）的路由 ──────────────────
#
# 路径与占位符**照本仓路由的注册形态**写（`{workflow_id}` 那种）；拼路径的那一段
# 在 `_path()`（URL 编码见它的 Why）。

COMFYUI_WORKFLOWS_PATH: Final = "/api/comfyui/workflows"
COMFYUI_WORKFLOW_DETAIL_PATH: Final = COMFYUI_WORKFLOWS_PATH + "/{workflow_id}"
COMFYUI_WORKFLOW_EXPORT_PATH: Final = COMFYUI_WORKFLOW_DETAIL_PATH + "/export"
COMFYUI_WORKFLOW_METADATA_PATH: Final = COMFYUI_WORKFLOW_DETAIL_PATH + "/metadata"
COMFYUI_AGENT_ACCESS_PATH: Final = COMFYUI_WORKFLOW_DETAIL_PATH + "/agent-access"
COMFYUI_NODE_WORKFLOWS_PATH: Final = "/api/comfyui/node-workflows/{source_node_id}"
COMFYUI_WORKFLOW_OPEN_PATH: Final = COMFYUI_WORKFLOW_DETAIL_PATH + "/open"
COMFYUI_WORKFLOW_RUN_PATH: Final = COMFYUI_WORKFLOW_DETAIL_PATH + "/run"
COMFYUI_WORKFLOWS_EDIT_PATH: Final = COMFYUI_WORKFLOWS_PATH + "/edit"
COMFYUI_WORKFLOWS_PREFLIGHT_PATH: Final = COMFYUI_WORKFLOWS_PATH + "/preflight"
COMFYUI_WORKFLOWS_SAVE_NODE_PATH: Final = COMFYUI_WORKFLOWS_PATH + "/save-node-workflow"
COMFYUI_WORKFLOWS_DRAFT_PARAMETERS_PATH: Final = COMFYUI_WORKFLOWS_PATH + "/draft-parameters"
COMFYUI_RUN_STATUS_PATH: Final = "/api/comfyui/runs/{run_id}/status"
COMFYUI_RUN_SAVE_WORKFLOW_PATH: Final = "/api/comfyui/runs/{run_id}/save-workflow"

GENERATE_IMAGE_SUBMIT_PATH: Final = "/api/generate/image/submit"
GENERATE_VIDEO_SUBMIT_PATH: Final = "/api/generate/video/submit"
GENERATE_SPEECH_PATH: Final = "/api/generate/speech"
SPEECH_VOICES_PATH: Final = "/api/speech/voices"
GENERATION_TASK_QUERY_PATH: Final = "/api/generate/tasks/{task_id}/query"
GENERATION_RECORD_PATH: Final = "/api/generate/tasks/{task_id}/record"
GENERATION_HISTORY_PATH: Final = "/api/generate/tasks/{task_id}/history"

MODELS_PATH: Final = "/api/models"
SPEECH_MODELS_PATH: Final = "/api/models/speech"
MODEL_DIRECTORIES_PATH: Final = "/api/runtime/models/directories"
MODEL_PACK_STATUS_PATH: Final = "/api/runtime/models/status"
MODEL_PACK_INSTALL_PATH: Final = "/api/runtime/models/install"
MODEL_PACK_CANCEL_PATH: Final = "/api/runtime/models/cancel"
COMFYUI_RUNTIME_STATUS_PATH: Final = "/api/runtime/comfyui/status"
COMFYUI_RUNTIME_ACTION_PATHS: Final[Mapping[str, str]] = {
    "install": "/api/runtime/comfyui/install",
    "start": "/api/runtime/comfyui/start",
    "stop": "/api/runtime/comfyui/stop",
}
RUNTIME_ACTION_HEADER: Final = "X-Stardust-Runtime-Action"
RUNTIME_ACTION_VALUE: Final = "1"
CONCURRENCY_LIMITS_PATH: Final = "/api/v1/models/concurrency/limits"
CONCURRENCY_USAGE_PATH: Final = "/api/v1/models/concurrency/usage"

# ── 类 5 / 类 2 / 类 3 / 类 8 的路由 ──────────────────────────────

CONCATENATE_VIDEOS_PATH: Final = "/api/edit/concatenate-videos"
EMBED_AUDIO_PATH: Final = "/api/edit/embed-audio"
EXTRACT_AUDIO_PATH: Final = "/api/edit/extract-audio"
ENHANCE_IMAGE_PATH: Final = "/api/edit/enhance-image"
LAYER_DECOMPOSE_PATH: Final = "/api/edit/layer-decompose"
SUPER_RESOLUTION_PATH: Final = "/api/edit/super-resolution"
OUTPAINT_PATH: Final = "/api/edit/outpaint"
ERASE_PATH: Final = "/api/edit/erase"
MOVE_OBJECT_PATH: Final = "/api/edit/move-object"
WORKSPACE_FILES_PREFIX: Final = "/files/"
REMOVE_BACKGROUND_PATH: Final = "/api/edit/remove-background"
VOICE_ISOLATION_PATH: Final = "/api/speech/voice_isolation"
ASR_PATH: Final = "/api/edit/asr"
ASR_MEDIAKIT_PATH: Final = "/api/edit/asr-mediakit"
ASR_WHISPER_PATH: Final = "/api/edit/asr-whisper"

VOICE_CLONE_PATH: Final = "/api/speech/voice_clone"
VOICE_DESIGN_PATH: Final = "/api/speech/voice_design"

ASSET_CENTER_SEARCH_PATH: Final = "/api/asset-center/search"
ASSET_CENTER_MATERIALIZE_PATH: Final = "/api/asset-center/entities/{entity_id}/materialize"

MEMORY_PATH: Final = "/api/memory"
MEMORY_SEARCH_PATH: Final = "/api/memory/search"
MEMORY_ENTRY_PATH: Final = "/api/memory/{scope}/{name}"

IMPORT_EXTERNAL_PATH: Final = "/api/files/import-external"
WORKSPACE_PATH: Final = "/api/workspace"
NODES_DELETE_PATH: Final = "/api/canvas/nodes/delete"
WEB_MEDIA_PATH: Final = "/api/web-media/yt-dlp"


def _path(template: str, **values: str) -> str:
    """把 `{name}` 占位符换成**URL 编码后**的值。

    Why 编码而不是直接拼：路由变量是**外部输入**（agent 给的 workflow_id 可以是
    任何字符串，含 `/`、`?`、`#`）。不编码时 `a/b` 会变成两段路径（打到别的路由上，
    答一个与入参无关的 404），而 `a#b` 会把 `#` 之后整段当 fragment 丢掉——两种都是
    "客户端以为问的是 X、服务端答的是 Y"。路由那边本来就该拒这类 id（库层有
    `PATH_SEPARATOR_CHARS` 的闸），编好码送过去才轮得到它拒。
    """
    return template.format(**{key: quote(value, safe="") for key, value in values.items()})


class CanvasHttpClient:
    """画布网关的异步客户端。一个实例复用一条连接池（stdio 服务器全程一个）。"""

    def __init__(
        self,
        config: CanvasServerConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        """`client` 给了就整体接管（用例注入用）；否则按 `config` + `transport` 建一个。

        Why 允许注入整个 client 而不仅是 transport：ASGI 直挂要的正是"一个不带
        真实网络的 AsyncClient"，用它比每次现造省一层包装，也让用例能断言调用次数。
        """
        self._config = config
        if client is not None:
            self._client = client
            self._owns_client = False
            return
        self._client = httpx.AsyncClient(
            base_url=config.base_url,
            transport=transport,
            timeout=httpx.Timeout(
                config.timeout_seconds,
                connect=DEFAULT_CONNECT_TIMEOUT_SECONDS,
            ),
            # ⚠️ **显式给 `trust_env`**，不吃 httpx 那个 `True` 的缺省：缺省会把请求
            # 交给**系统代理**（Windows 注册表那份），于是连本机网关也绕道一个第三方
            # 代理进程，而且"连不上"会被代理编成 503。本机核对与完整理由见
            # `config.py` 模块 docstring 那一段（缺省直连；要代理显式开）。
            trust_env=config.trust_env,
        )
        self._owns_client = True

    @property
    def base_url(self) -> str:
        """给错误文案用的基址。"""
        return self._config.base_url

    @property
    def trust_env(self) -> bool:
        """这条连接认不认系统代理（读的是 httpx 客户端上的**实际值**，不是配置的副本）。

        Why 读实际值：这一格的意义就是"配置有没有真的落到连接上"——回读配置本身
        永远等于配置，测不出接线断了。
        """
        return bool(self._client.trust_env)

    async def aclose(self) -> None:
        """关连接池（只关自己建的；注入进来的由注入方负责）。"""
        if self._owns_client:
            await self._client.aclose()

    # ── 请求内核 ─────────────────────────────────────────────────

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        extra_headers: dict[str, str] | None = None,
    ) -> Any:
        """发一次请求，回解好的 JSON；非 2xx 抛 `CanvasRouteError`。

        Why `params` 逐个剔掉 `None`：路由的 DTO 对 `?limit=` 这种"给了但空"是 400
        （`_query_integer` 解不出来），而 `None` 在 httpx 里会被序列化成空串——
        于是"没给"变成"给了一个空值"，一次本该 200 的调用回 400。
        """
        response = await self._request_response(
            method,
            path,
            params=params,
            json_body=json_body,
            extra_headers=extra_headers,
        )
        return _decode_json(response)

    async def _request_response(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """发请求、统一拒非 2xx，并保留成功响应头（画布版本凭证要从这里取）。"""
        response = await self._send(
            method,
            path,
            params=params,
            json_body=json_body,
            extra_headers=extra_headers,
        )
        if not httpx.codes.OK <= response.status_code < httpx.codes.MULTIPLE_CHOICES:
            details = parse_error_details(response.status_code, response.text)
            raise CanvasRouteError(
                status_code=response.status_code,
                code=details.code,
                message=details.message,
                retryable=details.retryable,
                upstream_status=details.upstream_status,
                upstream_code=details.upstream_code,
            )
        return response

    async def _send(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """发一次请求、回**原始响应**（不判状态码）。

        Why 单列这一层：`/api/generate/tasks/{id}/query` 那条路由把 **404 当作一种
        正常答复**（"查无此任务"，`generation_task_query.py` 的 `not_found_body`）——走 `_request`
        会被抛成路由错误，而工具要的正是那一份体（它自己分格）。**只放开这一条口**：
        其余每条调用仍走 `_request`（非 2xx 一律拒）。
        """
        cleaned = (
            {key: value for key, value in params.items() if value is not None}
            if params is not None
            else None
        )
        try:
            return await self._client.request(
                method,
                path,
                params=cleaned,
                json=json_body,
                headers=extra_headers,
            )
        except httpx.HTTPError as error:
            # 连不上 / 超时 / 协议错：与"服务器拒绝了我"分开（见 errors.py 的 Why）。
            raise CanvasServerUnreachableError(
                base_url=self.base_url, detail=f"{type(error).__name__}: {error}"
            ) from error

    # ── 读面 ────────────────────────────────────────────────────

    async def list_nodes(
        self,
        *,
        node_type: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> dict[str, Any]:
        """`GET /api/canvas/nodes` → `{count, nodes}`。"""
        payload = await self._request(
            "GET",
            NODES_PATH,
            params={"type": node_type, "limit": limit, "offset": offset},
        )
        return _expect_object(payload, "GET /api/canvas/nodes")

    async def get_node_details(self, node_ids: list[str]) -> dict[str, Any]:
        """`POST /api/canvas/nodes/detail` → `{nodes, missing?}`（成功回 201）。

        ⚠️ 这条路由回的是**未经 LLM 裁剪**的完整详情（`textContent` 是全文本，
        没有 4000 字符的内联上限）——4000 字符上限在 **MCP 这一层**实现
        （`node_views.py`），本包照原位实现。
        """
        payload = await self._request(
            "POST", NODES_DETAIL_PATH, json_body={"nodeIds": list(node_ids)}
        )
        return _expect_object(payload, "POST /api/canvas/nodes/detail")

    async def list_project_assets(
        self, type_filter: str | None = None, sort: str | None = None
    ) -> dict[str, Any]:
        """`GET /api/files` → 当前项目文件与目录清单。"""
        payload = await self._request(
            "GET", PROJECT_ASSETS_PATH, params={"type": type_filter, "sort": sort}
        )
        return _expect_object(payload, "GET /api/files")

    async def edit_project_assets(
        self, action: str, paths: list[str], target: str | None = None
    ) -> dict[str, Any]:
        """移动、复制或删除项目文件；路由与 vault／trash 语义由服务端保证。"""
        route_path = PROJECT_ASSET_EDIT_PATHS.get(action)
        if route_path is None:
            raise ValueError(f"unsupported project asset action: {action!r}")
        body: dict[str, Any] = {"paths": list(paths)}
        if action == "move":
            if not isinstance(target, str) or not target.strip():
                raise ValueError("target is required for project asset move")
            body["target"] = target
        elif target is not None:
            raise ValueError(f"target is not accepted for project asset {action}")
        payload = await self._request("POST", route_path, json_body=body)
        return _expect_object(payload, f"POST {route_path}")

    # ── 写面 ────────────────────────────────────────────────────

    async def write_text_node(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/canvas/text-node`（建或改，201）。"""
        payload = await self._request("POST", TEXT_NODE_PATH, json_body=body)
        return _expect_object(payload, "POST /api/canvas/text-node")

    async def write_table_node(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/canvas/table-node`（建或整份换，201）。"""
        payload = await self._request("POST", TABLE_NODE_PATH, json_body=body)
        return _expect_object(payload, "POST /api/canvas/table-node")

    async def write_media_node(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/canvas/media-node`（201）。"""
        payload = await self._request("POST", MEDIA_NODE_PATH, json_body=body)
        return _expect_object(payload, "POST /api/canvas/media-node")

    async def import_urls(self, urls: list[str]) -> dict[str, Any]:
        """`POST /api/files/import-url`：一次批量发送，保留全部 imported/errors。"""
        payload = await self._request(
            "POST", IMPORT_URL_PATH, json_body={"urls": list(urls)}
        )
        return _expect_object(payload, "POST /api/files/import-url")

    async def import_url(self, url: str) -> dict[str, Any]:
        """`POST /api/files/import-url` → 取 `imported[0]`（201）。

        `kind=media` 且 `assetPath` 是 http(s) 时先走这条路：下载入 vault，
        再拿**落盘后的相对路径**去建节点。
        失败时把 `errors[0].error` 当异常文本抛
        （消息形如 `导入 URL 失败：<url>（<err>）`）。
        """
        decoded = await self.import_urls([url])
        imported = decoded.get("imported")
        if isinstance(imported, list) and imported and isinstance(imported[0], dict):
            first = imported[0]
            path = first.get("path")
            if isinstance(path, str) and path != "":
                return first
        detail = _first_import_error(decoded) or "imported[] was empty"
        raise CanvasResponseShapeError(
            context=f"POST {IMPORT_URL_PATH}",
            detail=f"导入 URL 失败：{url}（{detail}）",
        )

    async def apply_text_edits(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/canvas/text-node/apply-edits`（201；**冲突也是 201**，在响应体里）。"""
        payload = await self._request("POST", APPLY_EDITS_PATH, json_body=body)
        return _expect_object(payload, "POST /api/canvas/text-node/apply-edits")

    async def group_nodes(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/canvas/group`（201）。"""
        payload = await self._request("POST", GROUP_PATH, json_body=body)
        return _expect_object(payload, "POST /api/canvas/group")

    async def ungroup_node(self, group_id: str) -> dict[str, Any]:
        """`POST /api/canvas/ungroup`（201；组不存在/不是组回 `removed:false`，不是 404）。"""
        payload = await self._request(
            "POST", UNGROUP_PATH, json_body={"groupId": group_id}
        )
        return _expect_object(payload, "POST /api/canvas/ungroup")

    async def group_recent_outputs(self, label: str | None) -> dict[str, Any]:
        """`POST /api/canvas/group-recent-outputs`（201）。

        会话 id 从**请求头** `x-session-id` 走（`routers/small_routes.py` 的 `SESSION_ID_HEADER`）。
        没配 `STARDUST_CANVAS_SESSION_ID` 就**不发这个头**——缺头时路由按
        `recent_outputs.py` 模块头那张表处置，不是我们要替它编一个会话。
        """
        headers = (
            {SESSION_ID_HEADER: self._config.session_id}
            if self._config.session_id is not None
            else None
        )
        # `label` 缺席时**不写这个键**：DTO 闸对未知字段是 400，而 `label: null`
        # 与"没给"在本仓路由那里是同一支（`if "label" in payload` 才判），
        # 但少发一个键更贴近"没给"的语义。
        body: dict[str, Any] = {} if label is None else {"label": label}
        payload = await self._request(
            "POST",
            GROUP_RECENT_OUTPUTS_PATH,
            json_body=body,
            extra_headers=headers,
        )
        return _expect_object(payload, "POST /api/canvas/group-recent-outputs")

    # ── 类 6 · ComfyUI ─────────────────────────────────────────

    async def list_workflows(self, *, agent_only: str | None = None) -> dict[str, Any]:
        """`GET /api/comfyui/workflows` → `{workflows: [{七个键}]}`（200）。

        `agent_only` 只有字面 `"true"` 才过滤；本包不主动发它
        （工具本身不按名单过滤——名单门是别的口的事）。
        """
        payload = await self._request(
            "GET", COMFYUI_WORKFLOWS_PATH, params={"agent_only": agent_only}
        )
        return _expect_object(payload, "GET /api/comfyui/workflows")

    async def list_generation_workflows(self) -> dict[str, Any]:
        """`GET /api/canvas/workflows` → 可开卡的 `{workflowId, displayName, mediaType}` 清单。"""
        payload = await self._request("GET", CANVAS_WORKFLOWS_PATH)
        return _expect_object(payload, "GET /api/canvas/workflows")

    async def get_workflow(self, workflow_id: str) -> dict[str, Any]:
        """`GET /api/comfyui/workflows/{workflow_id}` → 与清单条同名同形的七个键（200）。"""
        payload = await self._request(
            "GET", _path(COMFYUI_WORKFLOW_DETAIL_PATH, workflow_id=workflow_id)
        )
        return _expect_object(payload, "GET /api/comfyui/workflows/{workflow_id}")

    async def delete_workflow(self, workflow_id: str) -> dict[str, Any]:
        """`DELETE /api/comfyui/workflows/{workflow_id}` → 删除与引用清理回执。"""
        payload = await self._request(
            "DELETE", _path(COMFYUI_WORKFLOW_DETAIL_PATH, workflow_id=workflow_id)
        )
        return _expect_object(payload, "DELETE /api/comfyui/workflows/{workflow_id}")

    async def edit_workflow_metadata(
        self, workflow_id: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        """`PATCH .../metadata` → 更新显示名或简介后的工作流详情。"""
        payload = await self._request(
            "PATCH",
            _path(COMFYUI_WORKFLOW_METADATA_PATH, workflow_id=workflow_id),
            json_body=body,
        )
        return _expect_object(payload, "PATCH /api/comfyui/workflows/{workflow_id}/metadata")

    async def edit_workflow_agent_access(
        self, workflow_id: str, enabled: bool
    ) -> dict[str, Any]:
        """`PATCH .../agent-access` → 更新 agent 可用状态。"""
        payload = await self._request(
            "PATCH",
            _path(COMFYUI_AGENT_ACCESS_PATH, workflow_id=workflow_id),
            json_body={"enabled": enabled},
        )
        return _expect_object(payload, "PATCH /api/comfyui/workflows/{workflow_id}/agent-access")

    async def preflight_workflow(
        self,
        workflow_id: str,
        *,
        input_values: list[dict[str, Any]] | None = None,
        repair_operations: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """`POST /api/comfyui/workflows/preflight`：执行前检查，不提交生成。"""
        body: dict[str, Any] = {"workflow_id": workflow_id}
        if repair_operations is not None:
            body["repair_operations"] = repair_operations
        if input_values is not None:
            body["input_values"] = input_values
        payload = await self._request(
            "POST", COMFYUI_WORKFLOWS_PREFLIGHT_PATH, json_body=body
        )
        return _expect_object(payload, "POST /api/comfyui/workflows/preflight")

    async def export_workflow(self, workflow_id: str) -> Any:
        """`GET /api/comfyui/workflows/{workflow_id}/export` → 提交格式本体（200）。

        ★ 这条路由是本仓自造的（工具面之外）：用它填
        `get_comfyui_workflow(include_graph=true)` 的 `graph` 那一格——本仓运行库
        里只有**提交格式**，所以填的是提交格式本体。
        体是 JSON 对象，但本方法**不**假定是对象（`_decode_json` 只要求能解开）。
        """
        return await self._request(
            "GET", _path(COMFYUI_WORKFLOW_EXPORT_PATH, workflow_id=workflow_id)
        )

    async def get_node_workflow(self, source_node_id: str) -> dict[str, Any]:
        """`GET /api/comfyui/node-workflows/{source_node_id}` → 画布节点那条工作流的详情（200）。"""
        payload = await self._request(
            "GET", _path(COMFYUI_NODE_WORKFLOWS_PATH, source_node_id=source_node_id)
        )
        return _expect_object(payload, "GET /api/comfyui/node-workflows/{source_node_id}")

    async def open_workflow(self, workflow_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/comfyui/workflows/{workflow_id}/open` → 造节点那条（200，**体里带 status**）。

        ⚠️ 这条路由**不抛 404**：工作流不在时它也回 200，体里是
        `{status: "workflow_not_found", workflow_id, error}`（同形状）——所以调用方
        必须看 `status`，不能只看状态码。
        """
        payload = await self._request(
            "POST", _path(COMFYUI_WORKFLOW_OPEN_PATH, workflow_id=workflow_id), json_body=body
        )
        return _expect_object(payload, "POST /api/comfyui/workflows/{workflow_id}/open")

    async def run_workflow(self, workflow_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/comfyui/workflows/{workflow_id}/run` → `{ok: true, task_id}`（200）。

        本仓是**提交即回**（长尾在服务端后台）；进度走 `get_run_status`／`query_task`。
        """
        payload = await self._request(
            "POST", _path(COMFYUI_WORKFLOW_RUN_PATH, workflow_id=workflow_id), json_body=body
        )
        return _expect_object(payload, "POST /api/comfyui/workflows/{workflow_id}/run")

    async def get_run_status(
        self, run_id: str, *, after_revision: int | None = None, wait_ms: int | None = None
    ) -> dict[str, Any]:
        """`GET /api/comfyui/runs/{run_id}/status` → 批级进度体（200；查无是 404）。

        `after_revision` / `wait_ms` 两个 query 按路由校验的要求发，但本仓那条口
        **恒即回、不阻塞**（长轮询已记录为降级）——真正等的是工具那一层的循环。
        """
        payload = await self._request(
            "GET",
            _path(COMFYUI_RUN_STATUS_PATH, run_id=run_id),
            params={"after_revision": after_revision, "wait_ms": wait_ms},
        )
        return _expect_object(payload, "GET /api/comfyui/runs/{run_id}/status")

    async def edit_workflow(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/comfyui/workflows/edit` → `{saved, workflow_id, source_sha256, …}`（200）。"""
        payload = await self._request("POST", COMFYUI_WORKFLOWS_EDIT_PATH, json_body=body)
        return _expect_object(payload, "POST /api/comfyui/workflows/edit")

    async def save_node_workflow(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/comfyui/workflows/save-node-workflow` → `{saved, mode, workflow_id, …}`（200）。"""
        payload = await self._request(
            "POST", COMFYUI_WORKFLOWS_SAVE_NODE_PATH, json_body=body
        )
        return _expect_object(payload, "POST /api/comfyui/workflows/save-node-workflow")

    async def save_run_workflow(self, run_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/comfyui/runs/{run_id}/save-workflow` → `{saved, mode, workflow_id, …}`（200）。"""
        payload = await self._request(
            "POST", _path(COMFYUI_RUN_SAVE_WORKFLOW_PATH, run_id=run_id), json_body=body
        )
        return _expect_object(payload, "POST /api/comfyui/runs/{run_id}/save-workflow")

    async def get_draft_parameters(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/comfyui/workflows/draft-parameters` → 可调旋钮清单（200）。"""
        payload = await self._request(
            "POST", COMFYUI_WORKFLOWS_DRAFT_PARAMETERS_PATH, json_body=body
        )
        return _expect_object(payload, "POST /api/comfyui/workflows/draft-parameters")

    # ── 类 4 · 生成与能力发现 ──────────────────────────────────

    async def submit_image(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/generate/image/submit` → `{ok, task_id, status, media_type}`（201）。"""
        payload = await self._request("POST", GENERATE_IMAGE_SUBMIT_PATH, json_body=body)
        return _expect_object(payload, "POST /api/generate/image/submit")

    async def submit_video(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/generate/video/submit` → 同图片那四键（201）。"""
        payload = await self._request("POST", GENERATE_VIDEO_SUBMIT_PATH, json_body=body)
        return _expect_object(payload, "POST /api/generate/video/submit")

    async def generate_speech(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/generate/speech`（**同步口**）→ `{ok, path, duration, subtitle_path?}`（201）。

        ★ Why 走同步口而不是 `/submit`：`submit` 回的那个 `task_id` 是**本地生成**的，
        而 A4 查询口看不到 TTS 任务（`src/server/routers/generation.py` 的 `GENERATE_SPEECH_SUBMIT_PATH` 上方残留记录写了这一条）
        ——工具拿不到结果。同步口回的体**正是**工具的出参形状（`{ok, path,
        duration, subtitle_path?}`），所以选它。
        """
        payload = await self._request("POST", GENERATE_SPEECH_PATH, json_body=body)
        return _expect_object(payload, "POST /api/generate/speech")

    async def list_voices(self) -> list[Any]:
        """`GET /api/speech/voices` → **裸数组**（原样透传的云条目，200）。"""
        payload = await self._request("GET", SPEECH_VOICES_PATH)
        return _expect_list(payload, "GET /api/speech/voices")

    async def list_models(self) -> dict[str, Any]:
        """`GET /api/models` → `{imageModels, videoModels, audioModels, textModels, defaultTextModelId}`。

        ★ A 号路由回的是**裸数组**（`/api/models/image` 一族）；这里用的是 `catalog_body()`
        那一份五键对象（`model_catalog.py` 的 `catalog_body`）——`list_capabilities` 要的正是这四张表。
        """
        payload = await self._request("GET", MODELS_PATH)
        return _expect_object(payload, "GET /api/models")

    async def list_speech_models(self) -> list[Any]:
        """`GET /api/models/speech` → 裸数组（语音三条）。"""
        payload = await self._request("GET", SPEECH_MODELS_PATH)
        return _expect_list(payload, "GET /api/models/speech")

    async def get_model_directories(self) -> dict[str, Any]:
        """`GET /api/runtime/models/directories` → 只读目录快照。"""
        payload = await self._request("GET", MODEL_DIRECTORIES_PATH)
        return _expect_object(payload, "GET /api/runtime/models/directories")

    async def edit_model_directory(self, action: str, path: str) -> dict[str, Any]:
        """带运行时动作头添加或移除一条目录记录，返回写后新快照。"""
        payload = await self._request(
            "POST",
            MODEL_DIRECTORIES_PATH,
            json_body={"action": action, "path": path},
            extra_headers={RUNTIME_ACTION_HEADER: RUNTIME_ACTION_VALUE},
        )
        return _expect_object(payload, "POST /api/runtime/models/directories")

    async def get_model_pack_status(self) -> dict[str, Any]:
        """`GET /api/runtime/models/status` → 模型包与当前操作只读快照。"""
        payload = await self._request("GET", MODEL_PACK_STATUS_PATH)
        return _expect_object(payload, "GET /api/runtime/models/status")

    async def install_model_packs(self, packs: list[str] | None = None) -> dict[str, Any]:
        """按清单安装缺件；`None` 发送空对象，由后端选择全清单。"""
        body = {} if packs is None else {"packs": list(packs)}
        payload = await self._request(
            "POST",
            MODEL_PACK_INSTALL_PATH,
            json_body=body,
            extra_headers={RUNTIME_ACTION_HEADER: RUNTIME_ACTION_VALUE},
        )
        return _expect_object(payload, "POST /api/runtime/models/install")

    async def cancel_model_pack_install(self) -> dict[str, Any]:
        """取消当前模型包安装；空对象不能夹带 packs。"""
        payload = await self._request(
            "POST",
            MODEL_PACK_CANCEL_PATH,
            json_body={},
            extra_headers={RUNTIME_ACTION_HEADER: RUNTIME_ACTION_VALUE},
        )
        return _expect_object(payload, "POST /api/runtime/models/cancel")

    async def get_comfyui_runtime_status(self) -> dict[str, Any]:
        """`GET /api/runtime/comfyui/status` → 安装与运行状态只读快照。"""
        payload = await self._request("GET", COMFYUI_RUNTIME_STATUS_PATH)
        return _expect_object(payload, "GET /api/runtime/comfyui/status")

    async def edit_comfyui_runtime(self, action: str) -> dict[str, Any]:
        """按白名单安装、启动或停止 ComfyUI 运行时。"""
        route_path = COMFYUI_RUNTIME_ACTION_PATHS.get(action)
        if route_path is None:
            raise ValueError(f"unsupported ComfyUI runtime action: {action!r}")
        payload = await self._request(
            "POST",
            route_path,
            json_body={},
            extra_headers={RUNTIME_ACTION_HEADER: RUNTIME_ACTION_VALUE},
        )
        return _expect_object(payload, f"POST {route_path}")

    async def concurrency_limits(self) -> dict[str, Any]:
        """`GET /api/v1/models/concurrency/limits` → `{items: [{model, total_concurrency}]}`（200）。"""
        payload = await self._request("GET", CONCURRENCY_LIMITS_PATH)
        return _expect_object(payload, "GET /api/v1/models/concurrency/limits")

    async def concurrency_usage(self, models: list[str]) -> dict[str, Any]:
        """`POST /api/v1/models/concurrency/usage` → `{items: [{model, used_concurrency}]}`（201）。"""
        payload = await self._request(
            "POST", CONCURRENCY_USAGE_PATH, json_body={"models": list(models)}
        )
        return _expect_object(payload, "POST /api/v1/models/concurrency/usage")

    async def query_task(self, task_id: str) -> tuple[int, Any]:
        """`GET /api/generate/tasks/{task_id}/query` → `(状态码, 体)`（**404/409 也是答复**）。

        Why 不抛：这条口把"查无此任务"表达成 **404 ＋ 一份有结构的体**
        （`generation_task_query.py` 的 `not_found_body`），而工具要按它分格
        （"还在跑" / "成了" / "查无"），所以状态码与体一起回。**非 2xx 的体解不开时**
        回 `None`（不静默编一个空对象）。
        """
        response = await self._send(
            "GET", _path(GENERATION_TASK_QUERY_PATH, task_id=task_id)
        )
        try:
            payload = response.json()
        except ValueError:
            payload = None
        return response.status_code, payload

    async def get_generation_record(self, task_id: str) -> dict[str, Any]:
        """`GET /api/generate/tasks/{task_id}/record` → 在途账本记录。"""
        payload = await self._request(
            "GET", _path(GENERATION_RECORD_PATH, task_id=task_id)
        )
        return _expect_object(payload, "GET /api/generate/tasks/{task_id}/record")

    async def get_generation_history(self, task_id: str) -> dict[str, Any]:
        """`GET /api/generate/tasks/{task_id}/history` → 终态历史记录。"""
        payload = await self._request(
            "GET", _path(GENERATION_HISTORY_PATH, task_id=task_id)
        )
        return _expect_object(payload, "GET /api/generate/tasks/{task_id}/history")

    # ── 类 5 · 媒体与语音编辑 ──────────────────────────────────

    async def concatenate_videos(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/edit/concatenate-videos` → `{ok: true, path}`（201）。

        命令在**服务端写死**——工具只递交结构化参数，
        这就是"固化通道"。
        """
        payload = await self._request("POST", CONCATENATE_VIDEOS_PATH, json_body=body)
        return _expect_object(payload, "POST /api/edit/concatenate-videos")

    async def embed_audio(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/edit/embed-audio` → 合音结果（201）。"""
        payload = await self._request("POST", EMBED_AUDIO_PATH, json_body=body)
        return _expect_object(payload, "POST /api/edit/embed-audio")

    async def extract_audio(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/edit/extract-audio` → 提取结果与 warnings（201）。"""
        payload = await self._request("POST", EXTRACT_AUDIO_PATH, json_body=body)
        return _expect_object(payload, "POST /api/edit/extract-audio")

    async def enhance_image(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/edit/enhance-image` → 图片增强结果（201）。"""
        payload = await self._request("POST", ENHANCE_IMAGE_PATH, json_body=body)
        return _expect_object(payload, "POST /api/edit/enhance-image")

    async def layer_decompose(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/edit/layer-decompose` → 多图层产物与建组回执（201）。"""
        payload = await self._request("POST", LAYER_DECOMPOSE_PATH, json_body=body)
        return _expect_object(payload, "POST /api/edit/layer-decompose")

    async def super_resolution(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/edit/super-resolution` → FlashVSR 视频超分结果。"""
        payload = await self._request("POST", SUPER_RESOLUTION_PATH, json_body=body)
        return _expect_object(payload, "POST /api/edit/super-resolution")

    async def voice_isolation(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/speech/voice_isolation` → ffmpeg 频带近似人声轨。"""
        payload = await self._request("POST", VOICE_ISOLATION_PATH, json_body=body)
        return _expect_object(payload, "POST /api/speech/voice_isolation")

    async def move_object(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/edit/move-object` → 单图位置移物结果。"""
        payload = await self._request("POST", MOVE_OBJECT_PATH, json_body=body)
        return _expect_object(payload, "POST /api/edit/move-object")

    async def outpaint(self, body: dict[str, Any]) -> dict[str, Any]:
        """项目图片路径 → data URI → `POST /api/edit/outpaint`。"""
        return await self._workspace_image_edit(body, OUTPAINT_PATH)

    async def erase(self, body: dict[str, Any]) -> dict[str, Any]:
        """项目图片路径 → data URI → `POST /api/edit/erase`。"""
        return await self._workspace_image_edit(body, ERASE_PATH)

    async def _workspace_image_edit(
        self, body: Mapping[str, Any], route_path: str
    ) -> dict[str, Any]:
        """共用的两跳图片编辑；读取只走安全文件口，不直接碰本机文件。"""
        request_body = dict(body)
        image_path = request_body.pop("image_path", None)
        if not isinstance(image_path, str) or not image_path.strip():
            raise ValueError("image_path must be a non-empty workspace-relative path")
        request_body["image_data_uri"] = await self._read_workspace_image_data_uri(image_path)
        payload = await self._request("POST", route_path, json_body=request_body)
        return _expect_object(payload, f"POST {route_path}")

    async def _read_workspace_image_data_uri(self, image_path: str) -> str:
        # quote 保留目录分隔但编码 ?、#、空格与非 ASCII，避免文件名被当成 URL 结构。
        path = f"{WORKSPACE_FILES_PREFIX}{quote(image_path, safe='/')}"
        response = await self._request_response("GET", path)
        content_type = (
            response.headers.get("content-type", "").partition(";")[0].strip().lower()
        )
        if not content_type.startswith("image/") or not response.content:
            raise CanvasResponseShapeError(
                context=f"GET {path}",
                detail="expected an image with non-empty content",
            )
        encoded = base64.b64encode(response.content).decode("ascii")
        return f"data:{content_type};base64,{encoded}"

    async def remove_background(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/edit/remove-background` → `{ok, path}`（201；失败也可能是 **200**）。

        ⚠️ 这一条的成功体**不是字典**的口径要看路由：`_image_edit_error_response`
        那一族里失败是 in-band（`{ok:false, …}`）——所以调用方必须看 `ok`，不能只看状态码。
        """
        payload = await self._request(
            "POST", REMOVE_BACKGROUND_PATH, json_body=body
        )
        return _expect_object(payload, "POST /api/edit/remove-background")

    async def asr(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/edit/asr`（**同步口**）→ `{ok, text, segments[], provider?}`（201）。

        ★ 这一条**不落盘、不记录**（`src/server/routers/media_edit.py` 的 `_resolve_allow_absolute` 自己写着）——产物就是
        回体本身，`media_transcribe(mode="lyrics")` 正是拿它自己拼歌词文本。
        """
        payload = await self._request("POST", ASR_PATH, json_body=body)
        return _expect_object(payload, "POST /api/edit/asr")

    async def asr_mediakit(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/edit/asr-mediakit` → `{ok:true, path, duration?}` / `{ok:false, …}`（201）。

        ★ **成功与失败都是 201**（in-band，`src/server/routers/media_edit.py` 的 `asr_media_kit` 那一条）——调用方
        按 `ok` 分格。
        """
        payload = await self._request("POST", ASR_MEDIAKIT_PATH, json_body=body)
        return _expect_object(payload, "POST /api/edit/asr-mediakit")

    async def asr_whisper(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/edit/asr-whisper` → 与 mediakit 同形（201 ＋ in-band）。"""
        payload = await self._request("POST", ASR_WHISPER_PATH, json_body=body)
        return _expect_object(payload, "POST /api/edit/asr-whisper")

    async def clone_voice(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/speech/voice_clone` → `{voice_id, demo_audio?, input_sensitive_type?}`（201）。"""
        payload = await self._request("POST", VOICE_CLONE_PATH, json_body=body)
        return _expect_object(payload, "POST /api/speech/voice_clone")

    async def design_voice(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/speech/voice_design` → `{voice_id, trial_audio_url}`（201）。"""
        payload = await self._request("POST", VOICE_DESIGN_PATH, json_body=body)
        return _expect_object(payload, "POST /api/speech/voice_design")

    # ── 类 2 · 资产中心 ───────────────────────────────────────

    async def search_entities(
        self, *, q: str, entity_type: str | None = None, limit: int | None = None
    ) -> dict[str, Any]:
        """`GET /api/asset-center/search` → `{entities: [...]}`（200）。

        三个 query 的参数名照路由（`q` / `type` / `limit`，`src/server/routers/asset_center.py` 的 `search`）——
        注意路由那条 DTO 是**必填 `q`**（`controller_search` 那句 `q is required` 回 400）。
        """
        payload = await self._request(
            "GET",
            ASSET_CENTER_SEARCH_PATH,
            params={"q": q, "type": entity_type, "limit": limit},
        )
        return _expect_object(payload, "GET /api/asset-center/search")

    async def materialize_entity(
        self, entity_id: str, workspace_path: str
    ) -> dict[str, Any]:
        """`POST /api/asset-center/entities/{id}/materialize` → 实体全文（201）。

        `workspacePath` **必须是绝对路径**（控制器那句闸，`src/server/routers/asset_center.py` 的 `controller_append_attachment_from_workspace`）——
        相对路径在大小写不敏感的系统上会静默命中错的 ref 行，路由拒得对。
        """
        payload = await self._request(
            "POST",
            _path(ASSET_CENTER_MATERIALIZE_PATH, entity_id=entity_id),
            json_body={"workspacePath": workspace_path},
        )
        return _expect_object(
            payload, "POST /api/asset-center/entities/{entity_id}/materialize"
        )

    # ── 类 8 · 记忆 ───────────────────────────────────────────

    async def list_memories(self, *, scope: str | None = None) -> dict[str, Any]:
        """`GET /api/memory` → `{entries}`（200）。`scope` 缺省时路由按 `all` 解。"""
        payload = await self._request("GET", MEMORY_PATH, params={"scope": scope})
        return _expect_object(payload, "GET /api/memory")

    async def search_memories(
        self, *, query: str, scope: str | None = None, memory_type: str | None = None
    ) -> dict[str, Any]:
        """`GET /api/memory/search` → `{entries}`（每项多 `match_in`，200）。"""
        payload = await self._request(
            "GET",
            MEMORY_SEARCH_PATH,
            params={"q": query, "scope": scope, "type": memory_type},
        )
        return _expect_object(payload, "GET /api/memory/search")

    async def read_memory(self, scope: str, name: str) -> dict[str, Any]:
        """`GET /api/memory/{scope}/{name}` → `{frontmatter, body, path}`（200）。

        查无那条是 **404 ＋ `{code:"MEMORY_NOT_FOUND", message}`**（本仓约定补的码，
        `src/server/routers/memory.py` 的 `read_memory`）——`_request` 抛成
        `CanvasRouteError`，工具再统一翻成 `Error: <message>`。
        """
        payload = await self._request(
            "GET", _path(MEMORY_ENTRY_PATH, scope=scope, name=name)
        )
        return _expect_object(payload, "GET /api/memory/{scope}/{name}")

    async def write_memory(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/memory` → `{path, created}`（**200**）。"""
        payload = await self._request("POST", MEMORY_PATH, json_body=body)
        return _expect_object(payload, "POST /api/memory")

    async def delete_memory(self, scope: str, name: str) -> dict[str, Any]:
        """`DELETE /api/memory/{scope}/{name}` → `{deleted}`（200；**删不到也是 200**）。"""
        payload = await self._request(
            "DELETE", _path(MEMORY_ENTRY_PATH, scope=scope, name=name)
        )
        return _expect_object(payload, "DELETE /api/memory/{scope}/{name}")

    # ── 类 3 · `web_media` ────────────────────────────────────

    async def web_media(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /api/web-media/yt-dlp` → `{ok, type, metadata?|assets?|error?}`（**201**）。

        ★ **失败也是 201**（`{ok:false, type, error}`，`src/canvas/misc_ops.py` 的 `WebMedia.execute`
        自己写的：`execute` 把一切收进 `catch` 再回体）——调用方按 `ok` 分格。
        """
        payload = await self._request("POST", WEB_MEDIA_PATH, json_body=body)
        return _expect_object(payload, "POST /api/web-media/yt-dlp")

    # ── 画布写面的两条补充口（ffmpeg 产物流用）──────────────────

    async def import_external(self, paths: list[str]) -> dict[str, Any]:
        """`POST /api/files/import-external` → `{ok, imported: [{id, path, type}], errors?}`（201）。

        这一条是"把一个**本机绝对路径**记录进 vault"的唯一口（本仓
        `canvas/files_import.py` 的 `import_external`）——
        `ffmpeg` 工具 NORMAL 模式的产物从不入册到入册就走它。
        """
        payload = await self._request(
            "POST", IMPORT_EXTERNAL_PATH, json_body={"paths": list(paths)}
        )
        return _expect_object(payload, "POST /api/files/import-external")

    async def get_workspace_dir(self) -> str:
        """`GET /api/workspace` → `{dir}`，取 `dir`（工作区根，200）。

        `media_transcribe` 用它把路由回的**工作区相对路径**拼成绝对路径，好在工具进程里
        读那份刚写出的 SRT（就在工具进程里读，不走路由）——
        注意不能走 `/api/files/content`：那条口对 `.stardust/**` 是 403（SRT 的中间落点正好
        在 `.stardust/subtitle-intermediates/` 下，`src/server/routers/media_edit.py` 的 `SUBTITLE_INTERMEDIATES_SUBDIR`）。
        """
        payload = await self._request("GET", WORKSPACE_PATH)
        decoded = _expect_object(payload, "GET /api/workspace")
        directory = decoded.get("dir")
        if not isinstance(directory, str) or directory == "":
            raise CanvasResponseShapeError(
                context="GET /api/workspace", detail="the route answered without a dir"
            )
        return directory

    # ── 项目总控 ─────────────────────────────────────────

    async def list_projects(self) -> dict[str, Any]:
        """`GET /api/projects` → `{root, current, projects}`。"""
        payload = await self._request("GET", PROJECTS_PATH)
        return _expect_object(payload, "GET /api/projects")

    async def create_project(self, name: str) -> dict[str, Any]:
        """`POST /api/projects`：只创建，不隐式切换（201）。"""
        payload = await self._request("POST", PROJECTS_PATH, json_body={"name": name})
        return _expect_object(payload, "POST /api/projects")

    async def switch_project(self, directory: str) -> dict[str, Any]:
        """`POST /api/projects/switch`：路径边界与忙闸由路由执行。"""
        payload = await self._request(
            "POST", PROJECTS_SWITCH_PATH, json_body={"dir": directory}
        )
        return _expect_object(payload, "POST /api/projects/switch")

    async def export_project_archive(self, dest_path: str | None = None) -> dict[str, Any]:
        """导出当前项目 ZIP；`None` 由服务端在工作区同级命名。"""
        body = {} if dest_path is None else {"destPath": dest_path}
        payload = await self._request("POST", PROJECT_ARCHIVE_EXPORT_PATH, json_body=body)
        return _expect_object(payload, "POST /api/projects/archive/export-zip")

    async def import_project_archive(
        self, zip_path: str, dest_dir: str | None = None
    ) -> dict[str, Any]:
        """解包项目 ZIP 但不自动切换当前项目。"""
        body: dict[str, Any] = {"zipPath": zip_path}
        if dest_dir is not None:
            body["destDir"] = dest_dir
        payload = await self._request("POST", PROJECT_ARCHIVE_IMPORT_PATH, json_body=body)
        return _expect_object(payload, "POST /api/projects/archive/import-zip")

    async def read_canvas_snapshot(self) -> tuple[dict[str, Any], str]:
        """读当前画布及其 CAS 版本；两个值必须来自同一次响应。"""
        response = await self._request_response("GET", CANVAS_PATH)
        canvas = _expect_object(_decode_json(response), "GET /api/canvas")
        version = _required_response_header(response, CANVAS_VERSION_HEADER, "GET /api/canvas")
        return canvas, version

    async def save_canvas(
        self,
        canvas: dict[str, Any],
        base_version: str,
        *,
        deletion_intent: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """带 base-version 保存指定草稿；删除时同时提交真实删除举证。"""
        body = dict(canvas)
        if deletion_intent is not None:
            body["deletionIntent"] = dict(deletion_intent)
        save_response = await self._request_response(
            "POST",
            CANVAS_PATH,
            json_body=body,
            extra_headers={CANVAS_BASE_VERSION_HEADER: base_version},
        )
        saved = _expect_object(_decode_json(save_response), "POST /api/canvas")
        if saved.get("ok") is not True:
            raise CanvasResponseShapeError(
                context="POST /api/canvas", detail="the save route did not answer ok:true"
            )
        version = _required_response_header(
            save_response, CANVAS_VERSION_HEADER, "POST /api/canvas"
        )
        return {**saved, "baseVersion": base_version, "version": version}

    async def save_current_canvas(self) -> dict[str, Any]:
        """读出当前画布与版本，再带 base-version 整份写回，返回真实保存回执。"""
        canvas, base_version = await self.read_canvas_snapshot()
        return await self.save_canvas(canvas, base_version)

    async def get_asset_lineage(
        self, asset_id: str, direction: str, *, depth: int | None = None
    ) -> dict[str, Any]:
        """`GET /api/dependencies/{assetId}/{direction}`：只读现有依赖图。"""
        path = _path(DEPENDENCY_LINEAGE_PATH, asset_id=asset_id, direction=direction)
        payload = await self._request("GET", path, params={"depth": depth})
        return _expect_object(payload, "GET /api/dependencies/{asset_id}/{direction}")

    async def delete_nodes(self, node_ids: list[str]) -> dict[str, Any]:
        """`POST /api/canvas/nodes/delete` → 删摆放的结果（201；**只删摆放不删资产**）。

        用它做 `ffmpeg` 的"原位替换"那一半（建新节点 → 删旧节点）；画布面**没有**
        真正的节点替换口。
        """
        payload = await self._request(
            "POST", NODES_DELETE_PATH, json_body={"nodeIds": list(node_ids)}
        )
        return _expect_object(payload, "POST /api/canvas/nodes/delete")


def _decode_json(response: httpx.Response) -> Any:
    """解 2xx 的 JSON body；解不出来**抛**（不静默回空对象）。

    2xx 却不是 JSON = 对面不是本仓的网关（反代、静态站、另一个服务占了 8001）。
    静默回 `{}` 会让工具拿着空数据继续跑，错误在很远的地方才爆。
    """
    try:
        return response.json()
    except ValueError as error:
        raise CanvasResponseShapeError(
            context=str(response.request.url.path),
            detail=f"2xx response was not JSON: {error}",
        ) from error


def _required_response_header(
    response: httpx.Response, header: str, context: str
) -> str:
    """版本凭证缺失是契约破裂，不能拿空串继续写或伪报保存成功。"""
    value = response.headers.get(header)
    if value is None or not value.strip():
        raise CanvasResponseShapeError(
            context=context, detail=f"the route answered without {header}"
        )
    return value


def _expect_object(payload: Any, context: str) -> dict[str, Any]:
    """响应体必须是对象（契约破裂 → `CanvasResponseShapeError`）。"""
    if not isinstance(payload, dict):
        raise CanvasResponseShapeError(
            context=context,
            detail=f"expected a JSON object, got {type(payload).__name__}",
        )
    return payload


def _expect_list(payload: Any, context: str) -> list[Any]:
    """响应体必须是**裸数组**（`/api/speech/voices`、`/api/models/speech` 两条的契约）。"""
    if not isinstance(payload, list):
        raise CanvasResponseShapeError(
            context=context,
            detail=f"expected a JSON array, got {type(payload).__name__}",
        )
    return payload


def _first_import_error(decoded: dict[str, Any]) -> str | None:
    """`import-url` 响应里的第一条 `errors[].error`（没有就回 `None`）。"""
    errors = decoded.get("errors")
    if not isinstance(errors, list) or not errors:
        return None
    first = errors[0]
    if isinstance(first, dict):
        message = first.get("error")
        if isinstance(message, str) and message != "":
            return message
    return None


__all__ = [
    "APPLY_EDITS_PATH",
    "ASSET_CENTER_MATERIALIZE_PATH",
    "ASSET_CENTER_SEARCH_PATH",
    "ASR_MEDIAKIT_PATH",
    "ASR_PATH",
    "ASR_WHISPER_PATH",
    "COMFYUI_NODE_WORKFLOWS_PATH",
    "COMFYUI_RUN_SAVE_WORKFLOW_PATH",
    "COMFYUI_RUN_STATUS_PATH",
    "COMFYUI_WORKFLOWS_DRAFT_PARAMETERS_PATH",
    "COMFYUI_WORKFLOWS_EDIT_PATH",
    "COMFYUI_WORKFLOWS_PATH",
    "COMFYUI_WORKFLOWS_SAVE_NODE_PATH",
    "COMFYUI_WORKFLOW_DETAIL_PATH",
    "COMFYUI_WORKFLOW_EXPORT_PATH",
    "COMFYUI_WORKFLOW_OPEN_PATH",
    "COMFYUI_WORKFLOW_RUN_PATH",
    "CONCATENATE_VIDEOS_PATH",
    "CONCURRENCY_LIMITS_PATH",
    "CONCURRENCY_USAGE_PATH",
    "CanvasHttpClient",
    "WORKSPACE_PATH",
    "GENERATE_IMAGE_SUBMIT_PATH",
    "GENERATE_SPEECH_PATH",
    "GENERATE_VIDEO_SUBMIT_PATH",
    "GENERATION_TASK_QUERY_PATH",
    "GROUP_PATH",
    "GROUP_RECENT_OUTPUTS_PATH",
    "IMPORT_EXTERNAL_PATH",
    "IMPORT_URL_PATH",
    "MEDIA_NODE_PATH",
    "MEMORY_ENTRY_PATH",
    "MEMORY_PATH",
    "MEMORY_SEARCH_PATH",
    "MODELS_PATH",
    "NODE_DETAILS_MAX_IDS",
    "NODES_DELETE_PATH",
    "NODES_DETAIL_PATH",
    "NODES_PATH",
    "REMOVE_BACKGROUND_PATH",
    "SPEECH_MODELS_PATH",
    "SPEECH_VOICES_PATH",
    "TABLE_NODE_PATH",
    "TEXT_NODE_PATH",
    "UNGROUP_PATH",
    "VOICE_CLONE_PATH",
    "VOICE_DESIGN_PATH",
    "WEB_MEDIA_PATH",
]
