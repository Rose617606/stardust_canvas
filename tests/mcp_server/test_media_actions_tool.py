r"""0.3.5 第一批媒体操作：合音、提取音频、图片增强的薄接线。"""

from __future__ import annotations

from typing import Any

import pytest


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def embed_audio(self, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("embed_audio", body))
        return {"ok": True, "path": "videos/combined.mp4"}

    async def extract_audio(self, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("extract_audio", body))
        return {"ok": True, "path": "audio/extracted.mp3", "warnings": ["已保留原视频"]}

    async def enhance_image(self, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("enhance_image", body))
        return {"ok": True, "path": "images/enhanced.png"}

    async def layer_decompose(self, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("layer_decompose", body))
        return {
            "ok": True,
            "asset_ids": ["asset-1", "asset-2"],
            "node_ids": ["node-1", "node-2"],
            "group_id": "group-1",
        }

    async def outpaint(self, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("outpaint", body))
        return {"ok": True, "path": "images/outpainted.png"}

    async def erase(self, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("erase", body))
        return {"ok": True, "path": "images/erased.png"}

    async def super_resolution(self, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("super_resolution", body))
        return {"ok": True, "path": "videos/upscaled.mp4"}

    async def voice_isolation(self, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("voice_isolation", body))
        return {"ok": True, "path": "audio/voice-band.mp3"}

    async def move_object(self, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("move_object", body))
        return {"ok": True, "path": "images/moved.png"}


async def test合音把视频音频与替换参数送真路由() -> None:
    from mcp_server.tools.media_actions import media_edit

    client = _FakeClient()
    result = await media_edit(
        client,  # type: ignore[arg-type]
        {
            "action": "embed_audio",
            "params": {
                "video_path": "videos/in.mp4",
                "audio_path": "audio/voice.mp3",
                "filename": "combined",
                "replace": True,
                "replace_node_id": "n1",
            },
        },
    )

    assert result.is_error is not True
    assert result.structured_content["path"] == "videos/combined.mp4"
    assert client.calls == [
        (
            "embed_audio",
            {
                "video_path": "videos/in.mp4",
                "audio_path": "audio/voice.mp3",
                "filename": "combined",
                "replace": True,
                "replace_node_id": "n1",
            },
        )
    ]


async def test提取音频保留警告回执() -> None:
    from mcp_server.tools.media_actions import media_edit

    client = _FakeClient()
    result = await media_edit(
        client,  # type: ignore[arg-type]
        {"action": "extract_audio", "params": {"video_path": "videos/in.mp4"}},
    )

    assert result.structured_content["path"] == "audio/extracted.mp3"
    assert result.structured_content["warnings"] == ["已保留原视频"]
    assert client.calls == [("extract_audio", {"video_path": "videos/in.mp4"})]


async def test图片增强转发尺寸与倍率() -> None:
    from mcp_server.tools.media_actions import media_edit

    client = _FakeClient()
    result = await media_edit(
        client,  # type: ignore[arg-type]
        {
            "action": "enhance_image",
            "params": {
                "image_path": "images/in.png",
                "target_width": 2048,
                "target_height": 1024,
                "multiple": 2,
            },
        },
    )

    assert result.structured_content["path"] == "images/enhanced.png"
    assert client.calls == [
        (
            "enhance_image",
            {
                "image_path": "images/in.png",
                "target_width": 2048,
                "target_height": 1024,
                "multiple": 2,
            },
        )
    ]


async def test图层拆分转发指令档位并保留多产物回执() -> None:
    from mcp_server.tools.media_actions import media_edit

    client = _FakeClient()
    result = await media_edit(
        client,  # type: ignore[arg-type]
        {
            "action": "layer_decompose",
            "params": {
                "image_path": "images/in.png",
                "prompt": "拆出人物与背景",
                "largest_size": 1024,
                "layers": 2,
                "source_node_id": "node-source",
            },
        },
    )

    assert result.is_error is not True
    assert result.structured_content["asset_ids"] == ["asset-1", "asset-2"]
    assert result.structured_content["group_id"] == "group-1"
    assert client.calls == [
        (
            "layer_decompose",
            {
                "image_path": "images/in.png",
                "prompt": "拆出人物与背景",
                "largest_size": 1024,
                "layers": 2,
                "source_node_id": "node-source",
            },
        )
    ]


async def test扩图转发项目路径比例与扩边参数() -> None:
    from mcp_server.tools.media_actions import media_edit

    client = _FakeClient()
    result = await media_edit(
        client,  # type: ignore[arg-type]
        {
            "action": "outpaint",
            "params": {
                "image_path": "images/in.png",
                "resolution": "2K",
                "aspect_ratio": 1.5,
                "offset_left": 128,
                "offset_right": 128,
                "prompt": "补出两侧山林",
                "source_node_id": "node-source",
            },
        },
    )

    assert result.is_error is not True
    assert result.structured_content["path"] == "images/outpainted.png"
    assert client.calls == [
        (
            "outpaint",
            {
                "image_path": "images/in.png",
                "resolution": "2K",
                "aspect_ratio": 1.5,
                "offset_left": 128,
                "offset_right": 128,
                "prompt": "补出两侧山林",
                "source_node_id": "node-source",
            },
        )
    ]


async def test擦除转发项目路径与多个区域() -> None:
    from mcp_server.tools.media_actions import media_edit

    client = _FakeClient()
    result = await media_edit(
        client,  # type: ignore[arg-type]
        {
            "action": "erase",
            "params": {
                "image_path": "images/in.png",
                "resolution": "2K",
                "bboxes": [
                    {"x1": 10, "y1": 20, "x2": 100, "y2": 120},
                    {"x1": 200, "y1": 220, "x2": 300, "y2": 320},
                ],
                "prompt": "擦掉两名路人",
                "source_node_id": "node-source",
            },
        },
    )

    assert result.is_error is not True
    assert result.structured_content["path"] == "images/erased.png"
    assert client.calls == [
        (
            "erase",
            {
                "image_path": "images/in.png",
                "resolution": "2K",
                "bboxes": [
                    {"x1": 10, "y1": 20, "x2": 100, "y2": 120},
                    {"x1": 200, "y1": 220, "x2": 300, "y2": 320},
                ],
                "prompt": "擦掉两名路人",
                "source_node_id": "node-source",
            },
        )
    ]


async def test视频超分转发档位与输出名() -> None:
    from mcp_server.tools.media_actions import media_edit

    client = _FakeClient()
    result = await media_edit(
        client,  # type: ignore[arg-type]
        {
            "action": "super_resolution",
            "params": {
                "video_path": "videos/in.mp4",
                "resolution": "1080p",
                "filename": "upscaled",
                "source_node_id": "node-source",
            },
        },
    )

    assert result.is_error is not True
    assert result.structured_content["path"] == "videos/upscaled.mp4"
    assert client.calls == [
        (
            "super_resolution",
            {
                "video_path": "videos/in.mp4",
                "resolution": "1080p",
                "filename": "upscaled",
                "source_node_id": "node-source",
            },
        )
    ]


async def test人声频带分离转发输出名与来源节点() -> None:
    from mcp_server.tools.media_actions import media_edit

    client = _FakeClient()
    result = await media_edit(
        client,  # type: ignore[arg-type]
        {
            "action": "voice_isolation",
            "params": {
                "audio_path": "audio/in.mp3",
                "filename": "voice-band",
                "language": "zh",
                "source_node_id": "node-source",
            },
        },
    )

    assert result.is_error is not True
    assert result.structured_content["path"] == "audio/voice-band.mp3"
    assert client.calls == [
        (
            "voice_isolation",
            {
                "audio_path": "audio/in.mp3",
                "filename": "voice-band",
                "language": "zh",
                "source_node_id": "node-source",
            },
        )
    ]


async def test移物转发单图与位置描述() -> None:
    from mcp_server.tools.media_actions import media_edit

    client = _FakeClient()
    result = await media_edit(
        client,  # type: ignore[arg-type]
        {
            "action": "move_object",
            "params": {
                "image_paths": ["images/in.png"],
                "prompt": "把人物移到画面左侧",
                "resolution": "2K",
                "source_node_id": "node-source",
            },
        },
    )

    assert result.is_error is not True
    assert result.structured_content["path"] == "images/moved.png"
    assert client.calls == [
        (
            "move_object",
            {
                "image_paths": ["images/in.png"],
                "prompt": "把人物移到画面左侧",
                "resolution": "2K",
                "source_node_id": "node-source",
            },
        )
    ]


@pytest.mark.parametrize(
    ("action", "params"),
    [
        ("embed_audio", {"video_path": "videos/in.mp4"}),
        ("extract_audio", {}),
        ("enhance_image", {}),
        ("layer_decompose", {"prompt": "拆出人物与背景"}),
        ("layer_decompose", {"image_path": "images/in.png"}),
        ("layer_decompose", {"image_path": "images/in.png", "prompt": "   "}),
        ("outpaint", {"resolution": "2K", "aspect_ratio": 1.5}),
        ("outpaint", {"image_path": "images/in.png", "aspect_ratio": 1.5}),
        ("outpaint", {"image_path": "images/in.png", "resolution": "2K"}),
        (
            "outpaint",
            {"image_path": "images/in.png", "resolution": "2K", "aspect_ratio": "wide"},
        ),
        ("erase", {"image_path": "images/in.png", "resolution": "2K"}),
        ("erase", {"image_path": "images/in.png", "resolution": "2K", "bboxes": []}),
        ("erase", {"image_path": "images/in.png", "resolution": "2K", "bbox": {}}),
        ("erase", {"resolution": "2K", "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4}}),
        ("erase", {"image_path": "images/in.png", "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4}}),
        ("super_resolution", {"resolution": "1080p", "filename": "upscaled"}),
        ("super_resolution", {"video_path": "videos/in.mp4", "filename": "upscaled"}),
        ("super_resolution", {"video_path": "videos/in.mp4", "resolution": "1080p"}),
        ("voice_isolation", {"filename": "voice-band"}),
        ("voice_isolation", {"audio_path": "audio/in.mp3"}),
        ("move_object", {"prompt": "移到左侧", "resolution": "2K"}),
        ("move_object", {"image_paths": [], "prompt": "移到左侧", "resolution": "2K"}),
        (
            "move_object",
            {
                "image_paths": ["images/a.png", "images/b.png"],
                "prompt": "移到左侧",
                "resolution": "2K",
            },
        ),
        ("move_object", {"image_paths": ["images/a.png"], "resolution": "2K"}),
        ("move_object", {"image_paths": ["images/a.png"], "prompt": "移到左侧"}),
    ],
)
async def test缺必需输入时本地拒绝而不发路由(action: str, params: dict[str, Any]) -> None:
    from mcp_server.tools.media_actions import media_edit

    client = _FakeClient()
    result = await media_edit(client, {"action": action, "params": params})  # type: ignore[arg-type]

    assert result.is_error is True
    assert client.calls == []


async def test未知动作不允许透传任意路由() -> None:
    from mcp_server.tools.media_actions import media_edit

    client = _FakeClient()
    result = await media_edit(client, {"action": "delete_everything", "params": {}})  # type: ignore[arg-type]

    assert result.is_error is True
    assert client.calls == []


__all__: list[str] = []
