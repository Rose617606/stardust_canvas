"""媒体操作（自造面）。

只接真实后端的合音、提取音频、图片增强、图层拆分、扩图、区域擦除、视频超分、
人声频带分离与单图位置移物；动作和参数均走白名单，
不把任意 JSON 透传给媒体路由。真实编辑进入既有确认门。
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Final

from mcp import types

from mcp_server.client import CanvasHttpClient
from mcp_server.registry import ToolRegistry, ToolSpec, error_result, structured_result
from mcp_server.tools.arguments import required_text
from mcp_server.tools.binding import bind_client

MEDIA_EDIT_TOOL_NAME: Final = "media_edit"
MOVE_OBJECT_IMAGE_COUNT: Final = 1
MEDIA_EDIT_ACTIONS: Final = (
    "embed_audio",
    "extract_audio",
    "enhance_image",
    "layer_decompose",
    "outpaint",
    "erase",
    "super_resolution",
    "voice_isolation",
    "move_object",
)
ACTION_FIELDS: Final[Mapping[str, frozenset[str]]] = {
    "embed_audio": frozenset(
        {"video_path", "audio_path", "filename", "replace", "source_node_id", "replace_node_id"}
    ),
    "extract_audio": frozenset({"video_path", "filename", "source_node_id"}),
    "layer_decompose": frozenset(
        {"image_path", "prompt", "largest_size", "layers", "source_node_id", "filename"}
    ),
    "outpaint": frozenset(
        {
            "image_path",
            "resolution",
            "aspect_ratio",
            "offset_left",
            "offset_top",
            "offset_right",
            "offset_bottom",
            "prompt",
            "source_node_id",
            "filename",
        }
    ),
    "erase": frozenset(
        {
            "image_path",
            "resolution",
            "bboxes",
            "bbox",
            "prompt",
            "aspect_ratio",
            "source_node_id",
            "filename",
        }
    ),
    "super_resolution": frozenset(
        {"video_path", "resolution", "filename", "source_node_id"}
    ),
    "voice_isolation": frozenset(
        {"audio_path", "filename", "language", "source_node_id"}
    ),
    "move_object": frozenset(
        {"image_paths", "prompt", "resolution", "source_node_id", "filename"}
    ),
    "enhance_image": frozenset(
        {
            "image_path",
            "source_node_id",
            "filename",
            "tool_version",
            "multiple",
            "target_width",
            "target_height",
            "placeholder_id",
            "skip_canvas_node",
            "aspect_ratio",
        }
    ),
}
REQUIRED_FIELDS: Final[Mapping[str, tuple[str, ...]]] = {
    "embed_audio": ("video_path", "audio_path", "filename"),
    "extract_audio": ("video_path",),
    "enhance_image": ("image_path",),
    "layer_decompose": ("image_path", "prompt"),
    "outpaint": ("image_path", "resolution"),
    "erase": ("image_path", "resolution"),
    "super_resolution": ("video_path", "resolution", "filename"),
    "voice_isolation": ("audio_path", "filename"),
    "move_object": ("prompt", "resolution"),
}

MEDIA_EDIT_DESCRIPTION: Final = (
    "Run a real media edit: `embed_audio` combines a video and audio track, "
    "`extract_audio` extracts audio from a video, `enhance_image` enhances an "
    "image, and `layer_decompose` splits an image into a grouped set of layer assets. "
    "`outpaint` expands a workspace image using its project-relative image_path. "
    "`erase` removes one or more bbox-selected regions from a workspace image. "
    "`super_resolution` upscales a workspace video through the real FlashVSR route. "
    "`voice_isolation` produces the existing ffmpeg band-limited voice approximation; "
    "it is not algorithmic source separation. `move_object` repositions an object "
    "in one workspace image using a text instruction. Provide `params` using the action's fields. "
    "embed_audio requires video_path, audio_path, and filename; extract_audio "
    "requires video_path; enhance_image requires image_path; layer_decompose "
    "requires image_path and a non-empty prompt; outpaint requires image_path, "
    "resolution, and numeric aspect_ratio; erase requires image_path, resolution, "
    "and at least one bbox or bboxes entry; super_resolution requires video_path, "
    "resolution, and filename; voice_isolation requires audio_path and filename; "
    "move_object requires exactly one image_paths entry, prompt, and resolution. "
    "Optional scale, size, layer-count, outpaint-offset, replacement, and source-node "
    "fields are forwarded only when whitelisted. "
    "Unsupported actions or parameter names are rejected. Results and warnings are "
    "returned from the real route, including failures; no other media operation is implied."
)

MEDIA_EDIT_INPUT_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": list(MEDIA_EDIT_ACTIONS),
            "description": "要执行的真实媒体操作。",
        },
        "params": {
            "type": "object",
            "description": "该操作专属的字段；分发前会校验必需的输入路径。",
        },
    },
    "required": ["action", "params"],
}


async def media_edit(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> types.CallToolResult:
    action = arguments.get("action")
    if action not in MEDIA_EDIT_ACTIONS:
        return error_result(f"unsupported media edit action: {action!r}")
    params = arguments.get("params")
    if not isinstance(params, Mapping):
        return error_result("params must be an object")
    unknown = sorted(set(params) - ACTION_FIELDS[action])
    if unknown:
        return error_result(f"unsupported params for {action}: {', '.join(unknown)}")
    missing = [key for key in REQUIRED_FIELDS[action] if required_text(params, key) is None]
    if missing:
        return error_result(f"missing required params for {action}: {', '.join(missing)}")
    if action == "outpaint":
        aspect_ratio = params.get("aspect_ratio")
        if (
            isinstance(aspect_ratio, bool)
            or not isinstance(aspect_ratio, (int, float))
            or not math.isfinite(aspect_ratio)
        ):
            return error_result("missing or invalid required params for outpaint: aspect_ratio")
    if action == "erase":
        has_multiple_boxes = isinstance(params.get("bboxes"), list) and bool(params["bboxes"])
        has_single_box = isinstance(params.get("bbox"), Mapping) and bool(params["bbox"])
        if not has_multiple_boxes and not has_single_box:
            return error_result("missing required params for erase: bbox or non-empty bboxes")
    if action == "move_object":
        image_paths = params.get("image_paths")
        if (
            not isinstance(image_paths, list)
            or len(image_paths) != MOVE_OBJECT_IMAGE_COUNT
            or required_text({"image_path": image_paths[0]}, "image_path") is None
        ):
            return error_result("move_object requires exactly one non-empty image_paths entry")

    body = dict(params)
    if action == "embed_audio":
        result = await client.embed_audio(body)
    elif action == "extract_audio":
        result = await client.extract_audio(body)
    elif action == "enhance_image":
        result = await client.enhance_image(body)
    elif action == "layer_decompose":
        result = await client.layer_decompose(body)
    elif action == "outpaint":
        result = await client.outpaint(body)
    elif action == "erase":
        result = await client.erase(body)
    elif action == "super_resolution":
        result = await client.super_resolution(body)
    elif action == "voice_isolation":
        result = await client.voice_isolation(body)
    else:
        result = await client.move_object(body)
    return structured_result(result)


def register_media_edit_action_tool(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    registry.register(
        ToolSpec(
            name=MEDIA_EDIT_TOOL_NAME,
            description=MEDIA_EDIT_DESCRIPTION,
            input_schema=MEDIA_EDIT_INPUT_SCHEMA,
            requires_confirmation=True,
        ),
        bind_client(client, media_edit),
    )


__all__ = [
    "MEDIA_EDIT_DESCRIPTION",
    "MEDIA_EDIT_INPUT_SCHEMA",
    "MEDIA_EDIT_TOOL_NAME",
    "media_edit",
    "register_media_edit_action_tool",
]
