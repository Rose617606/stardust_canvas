r"""工作流 → ComfyUI 前端 —— 工作流编辑进入 ComfyUI 前端界面进行修改。

## 这条口做什么（只做三件、不冒充第四件）

1. **探活 ComfyUI**：复用环境自检那份探针（`server.environment_report.probe_comfyui`，
   `GET /system_stats`，2 秒），与其它探活同一条判据；
2. 可达时回一个**安全的打开地址**：
   - 只回**回环**（`127.0.0.1` / `localhost` / `::1`）的 `scheme://host[:port]`；
   - URL 里的 path / query / fragment / userinfo **一律剪掉**——用户配置的外部/云卡地址
     按 P-364 继续不吐给前端（这一档回 `status:"external"`，`url` 不出现）；
3. 不可达 ⇒ **409** `{code:"COMFYUI_NOT_RUNNING", message, retryable:true}`：前端据此
   显示「ComfyUI 未运行」＋启动/自检入口，**不开死链**。

## 为什么不把工作流写进 ComfyUI 的 workflow 目录（核对）

本机库存的是**提交格式**（API 格式，`{"<节点id>": {class_type, inputs}}`）；ComfyUI 的
`user/default/workflows` 目录存的是**界面格式**（`nodes[]` / `links[]`）。核对（ComfyUI 0.42，
真机）：通过 `/userdata/workflows/<name>.json` 写进去的文件**会出现在工作流列表**里，但点开
它时前端报 `TypeError: e is not iterable`（`ComfyApp.loadGraphData` 按界面格式解 API 格式）
⇒ **不能把破文件塞进用户的列表**。`?workflow=<名>` 也核对不加载 API 格式。
所以本口只负责「安全地打开 ComfyUI」；前端在打开后提示用**导出**文件拖入加载（ComfyUI 前端
对拖入的 API 格式走 `loadApiJson`）。

## 形状与失败面

| 情况 | 出口 |
|---|---|
| 正常、回环实例 | **200** `{status:"opened", workflow_id, url, format:"api"}` |
| 可达但外部实例（不回环） | **200** `{status:"external", workflow_id, format:"api"}`（**无 url**） |
| ComfyUI 没起/探活失败 | **409** `{code:"COMFYUI_NOT_RUNNING", message, retryable:true}` |
| 工作流不在库 | **404** `{code:"WORKFLOW_NOT_FOUND", message:"工作流不存在"}`（与 A1 同码同文） |
| 库层/盘面异常 | **500** `{code:"INTERNAL_ERROR", message}`（记日志，不静默） |
"""

from __future__ import annotations

import asyncio
import logging
from typing import Final
from urllib.parse import urlsplit

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from engines.workflow_library import WorkflowLibrary
from server.environment_report import probe_comfyui

logger = logging.getLogger(__name__)

router = APIRouter()

# ── 路径与码 ────────────────────────────────────────────────────────────

OPEN_IN_COMFYUI_PATH: Final = "/api/comfyui/workflows/{workflow_id}/open-in-comfyui"
LIST_PARAM_KEYS_PATH: Final = "/api/comfyui/workflows/param-keys"
WORKFLOW_NOT_FOUND_CODE: Final = "WORKFLOW_NOT_FOUND"
WORKFLOW_NOT_FOUND_MESSAGE: Final = "工作流不存在"
COMFYUI_NOT_RUNNING_CODE: Final = "COMFYUI_NOT_RUNNING"
COMFYUI_NOT_RUNNING_MESSAGE: Final = "ComfyUI is not running"
INTERNAL_ERROR_CODE: Final = "INTERNAL_ERROR"
STATUS_OPENED: Final = "opened"
STATUS_EXTERNAL: Final = "external"
FORMAT_API: Final = "api"
RETRYABLE_TRUE: Final = True
LOOPBACK_HOSTS: Final = frozenset({"127.0.0.1", "localhost", "::1"})
HTTP_SCHEMES: Final = frozenset({"http", "https"})


def safe_loopback_url(base_url: str) -> str | None:
    """基址 → **只含 scheme+host[:port]** 的回环 URL；不是回环/解析不了 ⇒ `None`（不猜）。"""
    try:
        parts = urlsplit(base_url)
        host = (parts.hostname or "").lower()
        if parts.scheme not in HTTP_SCHEMES or host not in LOOPBACK_HOSTS:
            return None
        port = parts.port
    except ValueError:
        return None
    host_text = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{host_text}" if port is None else f"{parts.scheme}://{host_text}:{port}"


def _json(status: int, body: dict[str, object]) -> JSONResponse:
    return JSONResponse(status_code=status, content=body)


@router.post(OPEN_IN_COMFYUI_PATH)
async def open_in_comfyui(workflow_id: str) -> JSONResponse:
    if workflow_id.strip() == "":
        return _json(
            400,
            {"code": "INVALID_WORKFLOW_ID", "message": "workflow_id must not be blank"},
        )

    # 防御：id 来自外部。先确认它在库里，再探活——库里没有的 id 不该泄露"实例活没活"。
    try:
        library = WorkflowLibrary()
        summaries = await asyncio.to_thread(library.list_workflows)
    except Exception as error:  # noqa: BLE001 —— 库层异常统一 500，不静默
        logger.error("打开 ComfyUI：读取工作流库失败（%s）", error, stack_info=True)
        return _json(500, {"code": INTERNAL_ERROR_CODE, "message": "读取工作流库失败"})

    if not any(item.workflow_id == workflow_id for item in summaries):
        return _json(
            404, {"code": WORKFLOW_NOT_FOUND_CODE, "message": WORKFLOW_NOT_FOUND_MESSAGE}
        )

    try:
        probe = await asyncio.to_thread(probe_comfyui)
    except Exception as error:  # noqa: BLE001 —— 探针自身不该抛；兜底仍不静默
        logger.error("打开 ComfyUI：探活异常（%s）", error, stack_info=True)
        return _json(500, {"code": INTERNAL_ERROR_CODE, "message": "ComfyUI 探活异常"})

    if not probe.ok:
        return _json(
            409,
            {
                "code": COMFYUI_NOT_RUNNING_CODE,
                "message": probe.error or COMFYUI_NOT_RUNNING_MESSAGE,
                "retryable": RETRYABLE_TRUE,
            },
        )

    url = safe_loopback_url(probe.base_url)
    if url is None:
        # 外部实例：不把地址交给前端（P-364）；前端只提示"在你自己的浏览器打开"。
        return _json(
            200,
            {
                "status": STATUS_EXTERNAL,
                "workflow_id": workflow_id,
                "format": FORMAT_API,
            },
        )
    return _json(
        200,
        {
            "status": STATUS_OPENED,
            "workflow_id": workflow_id,
            "url": url,
            "format": FORMAT_API,
        },
    )

@router.get(LIST_PARAM_KEYS_PATH)
async def list_workflow_param_keys() -> JSONResponse:
    """每条工作流**货单**声明的参数名（`<id>.manifest.json` 的 `params` 键）。

    Why 单独一条批量口：清单行是七键的冻结契约（`id/name/title/source/node_count/
    node_types/agent_enabled`），不能往里加第八键；卡片只需要"哪些参数是货单真有的"，
    一次批量取回，避免 N 次单条请求。

    返回 `{workflows: [{id, params: string[]}]}`；货单缺失 ⇒ `params: []`（**不编**）。
    """
    try:
        library = WorkflowLibrary()
        summaries = await asyncio.to_thread(library.list_workflows)
        rows: list[dict[str, object]] = []
        for summary in summaries:
            workflow = await asyncio.to_thread(library.load, summary.workflow_id)
            manifest = workflow.manifest
            rows.append(
                {
                    "id": summary.workflow_id,
                    "params": list(manifest.params.keys()) if manifest is not None else [],
                }
            )
    except Exception as error:  # noqa: BLE001 —— 库层异常统一 500，不静默
        logger.error("工作流参数名：读取工作流库失败（%s）", error, stack_info=True)
        return _json(500, {"code": INTERNAL_ERROR_CODE, "message": "读取工作流库失败"})
    return _json(200, {"workflows": rows})
