r"""素材导入（自造面）。

本地路径只允许当前项目内文件，避免把 agent 变成任意本机文件读取口；
URL 复用网关既有 SSRF 门。两路都走批量入册路由，逐项失败明确进回执。
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.errors import CanvasResponseShapeError
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.binding import bind_client

ASSET_IMPORT_TOOL_NAME: Final = "asset_import"
MAX_IMPORT_ITEMS_PER_CHANNEL: Final = 20
MIN_IMPORT_ITEMS_PER_CHANNEL: Final = 1
MIN_IMPORT_STRING_LENGTH: Final = 1

ASSET_IMPORT_DESCRIPTION: Final = (
    "Import assets into the current project. Provide `paths` for absolute local file "
    "paths inside the current project directory, `urls` for public HTTP(S) media URLs, "
    "or both. Each channel accepts at most 20 items per call. Local paths outside the "
    "current project are rejected before any file is imported. URL downloads use the "
    "gateway's SSRF protections. The receipt contains every imported asset and every "
    "per-item error; use each returned asset `path` with canvas media-node creation."
)

ASSET_IMPORT_INPUT_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "paths": {
            "type": "array",
            "minItems": MIN_IMPORT_ITEMS_PER_CHANNEL,
            "maxItems": MAX_IMPORT_ITEMS_PER_CHANNEL,
            "items": {"type": "string", "minLength": MIN_IMPORT_STRING_LENGTH},
            "description": "当前项目内的本地文件绝对路径。",
        },
        "urls": {
            "type": "array",
            "minItems": MIN_IMPORT_ITEMS_PER_CHANNEL,
            "maxItems": MAX_IMPORT_ITEMS_PER_CHANNEL,
            "items": {"type": "string", "minLength": MIN_IMPORT_STRING_LENGTH},
            "description": "供下载并入册的公开 HTTP(S) 媒体 URL。",
        },
    },
}


def _string_list_argument(arguments: Mapping[str, Any], key: str) -> list[str] | None:
    value = arguments.get(key, [])
    if not isinstance(value, list) or any(
        not isinstance(entry, str) or not entry.strip() for entry in value
    ):
        return None
    if len(value) > MAX_IMPORT_ITEMS_PER_CHANNEL:
        return None
    return list(value)


def _normalize_project_paths(paths: list[str], workspace_dir: str) -> list[str]:
    """解析符号链接后再比项目根；任一越界则整批不导入，避免半批副作用。"""
    root = Path(workspace_dir).resolve()
    normalized: list[str] = []
    for raw_path in paths:
        candidate = Path(raw_path)
        if not candidate.is_absolute():
            raise ValueError("local import paths must be absolute and inside the current project")
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root):
            raise ValueError("local import paths must stay inside the current project")
        normalized.append(str(resolved))
    return normalized


def _merge_batch_receipt(
    payload: Mapping[str, Any],
    *,
    context: str,
    imported: list[Any],
    errors: list[Any],
) -> None:
    batch_imported = payload.get("imported")
    batch_errors = payload.get("errors", [])
    if not isinstance(batch_imported, list) or not isinstance(batch_errors, list):
        raise CanvasResponseShapeError(
            context=context, detail="expected imported and errors to be arrays"
        )
    imported.extend(batch_imported)
    errors.extend(batch_errors)


async def asset_import(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    paths = _string_list_argument(arguments, "paths")
    urls = _string_list_argument(arguments, "urls")
    if paths is None or urls is None:
        return error_result("paths and urls must be string arrays with at most 20 items")
    if not paths and not urls:
        return error_result("provide at least one local path or URL to import")

    imported: list[Any] = []
    errors: list[Any] = []
    if paths:
        workspace_dir = await client.get_workspace_dir()
        try:
            normalized_paths = await asyncio.to_thread(
                _normalize_project_paths, paths, workspace_dir
            )
        except (OSError, ValueError) as error:
            return error_result(str(error))
        local_receipt = await client.import_external(normalized_paths)
        _merge_batch_receipt(
            local_receipt,
            context="POST /api/files/import-external",
            imported=imported,
            errors=errors,
        )
    if urls:
        url_receipt = await client.import_urls(urls)
        _merge_batch_receipt(
            url_receipt,
            context="POST /api/files/import-url",
            imported=imported,
            errors=errors,
        )

    return structured_result(
        {
            # 批量路由的 ok 只表示请求跑完；这里另算资产级结果，失败不得报全成功。
            "ok": bool(imported) and not errors,
            "importedCount": len(imported),
            "errorCount": len(errors),
            "imported": imported,
            "errors": errors,
        }
    )


def register_asset_import_tool(registry: ToolRegistry, client: CanvasHttpClient) -> None:
    registry.register(
        ToolSpec(
            name=ASSET_IMPORT_TOOL_NAME,
            description=ASSET_IMPORT_DESCRIPTION,
            input_schema=ASSET_IMPORT_INPUT_SCHEMA,
            # 下载与复制入册都改变项目资产；确认门照旧用现有 MRTR，不另开旁路。
            requires_confirmation=True,
        ),
        bind_client(client, asset_import),
    )


__all__ = [
    "ASSET_IMPORT_DESCRIPTION",
    "ASSET_IMPORT_INPUT_SCHEMA",
    "ASSET_IMPORT_TOOL_NAME",
    "asset_import",
    "register_asset_import_tool",
]
