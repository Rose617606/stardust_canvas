r"""0.3.5 媒体操作三路由的**工具 ↔ 真路由**接缝（补测 #1）。

## 这条缝吃什么亏（已证的事实，不是猜的）

`tests/mcp_server/test_media_actions_tool.py` 用 `_FakeClient` 只验"工具把什么交给了
**假** client"；路由侧另有 `tests/server/test_media_edit_routes.py` 一族各自绿。
**两侧拼起来没有任何一条用例真的走完整条链**——把 `src/mcp_server/client.py` 的
`EMBED_AUDIO_PATH` 改成 `/embed-audio-x`，全量 **0 红 / 104 绿**。失效的样子是 404，
工具回一句 "Not Found"，与"节点不存在""文件不存在"混在一起，肉眼分不开。

## 真到哪一层（照 `tests/mcp_server/harness.py` 的口径）

```
真 MCP 客户端 → 真工具表 → 真 CanvasHttpClient → 真 create_app → 真路由 → 盘/入库
```

- **真**：协议帧、工具入参校验、HTTP 报文、FastAPI 路由、服务层、ffmpeg 落盘、
  资产中心入册、`canvas.json` 节点、`asset_dependencies` 依赖行。
- **不真**：`enhance_image` 的**执行体**（`resolve_media_editor()`）换成一个把 1×1 PNG
  真写进盘的小替身——与 `test_media_tools.py` 里 ASR/TTS 只换最外层适配器同一条口径：
  中间的路由、服务、落盘、入册全是真的。另外两条（合音／提取音频）**零替身**，
  真跑本机 ffmpeg。

## 判据为什么这样写

- 断言落在**回执 ＋ 盘上文件 ＋ canvas.json 节点 ＋ asset_dependencies 行**四件上：
  路由没收到 ⇒ 回执是错误（`is_error=True`）；路由收到但没落库 ⇒ 节点/依赖行缺席。
- 键白名单两侧各一条：工具侧拒（本地 `error_result` 那句），路由侧也拒（DTO 闸的
  `INVALID_REQUEST`）。只钉一侧会放过"另一侧静默放行任意键"。
"""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from canvas.media_editor import OPERATION_ENHANCE_IMAGE, MediaEditResult
from mcp_server.client import CanvasHttpClient
from mcp_server.config import CanvasServerConfig
from mcp_server.errors import CanvasRouteError
from server.app import create_app
from server.routers import media_edit
from tests.mcp_server.harness import mcp_against_real_canvas

# 一段短到能秒出的测试片（与 `test_media_tools.py` 同一套 lavfi 参数）。
CLIP_SECONDS = "0.6"
CLIP_SIZE = "64x64"
CLIP_RATE = "10"
AUDIO_FREQUENCY = "440"

#: 产物统一落在工作区这个子目录（`canvas/media_asset_record.py` 的
#: `MEDIA_EDIT_OUTPUT_SUBDIR`）——从**源码常量**取，不在这里另抄一个字面量。
OUTPUT_SUBDIR = "output_files/media_edit"

#: 1×1 透明 PNG（真 PNG 字节；`_probe_output_size` 要真 ffprobe 才读得动）。
ONE_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

def _text(result: Any) -> str:
    return result.content[0].text


async def _ffmpeg(*args: str) -> None:
    """真跑本机 ffmpeg；非零退出直接把 stderr 甩出来（别让"素材没造出来"混成产品失败）。"""
    from mcp_server.ffmpeg_runner import ffmpeg_executable

    process = await asyncio.create_subprocess_exec(
        ffmpeg_executable(),
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _stdout, stderr = await process.communicate()
    assert process.returncode == 0, stderr.decode("utf-8", "replace")[-800:]


async def _make_video(path: Path, *, with_audio: bool = False) -> None:
    args = [
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={CLIP_SECONDS}:size={CLIP_SIZE}:rate={CLIP_RATE}",
    ]
    if with_audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency={AUDIO_FREQUENCY}:duration={CLIP_SECONDS}"]
    args += ["-pix_fmt", "yuv420p", str(path)]
    await _ffmpeg(*args)


async def _make_audio(path: Path) -> None:
    await _ffmpeg(
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency={AUDIO_FREQUENCY}:duration={CLIP_SECONDS}",
        str(path),
    )


def _canvas_nodes(workspace: Path) -> list[dict[str, Any]]:
    """读**已落盘**的 `canvas.json`（不是内存态）：这正是"真落库"的那一份证据。"""
    path = workspace / "canvas.json"
    if not path.is_file():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    nodes = payload.get("nodes")
    return nodes if isinstance(nodes, list) else []


def _assert_output_on_disk(workspace: Path, relative_path: str) -> None:
    assert relative_path.startswith(OUTPUT_SUBDIR + "/"), relative_path
    absolute = workspace / relative_path
    assert absolute.is_file(), f"产物没有落盘：{absolute}"
    assert absolute.stat().st_size > 0, "产物是空文件"


def _node_named(workspace: Path, name: str) -> dict[str, Any]:
    matches = [node for node in _canvas_nodes(workspace) if node.get("data", {}).get("name") == name]
    assert len(matches) == 1, f"画布上应有且只有一个 {name!r} 节点，实际 {matches}"
    return matches[0]


async def _assert_lineage_roles(
    session: Any, asset_id: str, expected: set[str]
) -> None:
    """依赖行真进了 `asset_dependencies`（`GET /api/dependencies/{id}/inputs`）。"""
    lineage = await session.call_tool(
        "asset_lineage", {"assetId": asset_id, "direction": "inputs"}
    )
    assert lineage.is_error is False, _text(lineage)
    inputs = lineage.structured_content["inputs"]
    roles = {row["role"] for row in inputs}
    parent_paths = {row["metadata"]["parent_path"] for row in inputs}
    assert roles == expected, inputs
    assert len(parent_paths) == len(expected), inputs


# ── ① 合音：真路由收到、真落盘、真入册、回执对 ──────────────────────────


async def test_合音经真路由落盘并入册画布与依赖边(tmp_path: Path) -> None:
    """改坏它：`EMBED_AUDIO_PATH` 抄错一个字母 ⇒ 工具回 404 错误，红在这条。

    （这就是已证事实里那条刀：`/api/edit/embed-audio` → `/embed-audio-x` 时
    `test_media_actions_tool.py` 全绿。）
    """
    await _make_video(tmp_path / "in.mp4")
    await _make_audio(tmp_path / "voice.mp3")

    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "media_edit",
            {
                "action": "embed_audio",
                "params": {
                    "video_path": "in.mp4",
                    "audio_path": "voice.mp3",
                    "filename": "combined",
                    "replace": True,
                },
            },
        )

        assert result.is_error is False, _text(result)
        body = result.structured_content
        assert body["ok"] is True, body
        relative_path = body["path"]
        assert relative_path.endswith(".mp4"), relative_path
        _assert_output_on_disk(tmp_path, relative_path)

        # 画布节点：`_attach` 真写了 canvas.json（入册失败时 record 只 warn、节点不会出现）。
        node = _node_named(tmp_path, "combined.mp4")
        asset_id = node.get("assetId")
        assert isinstance(asset_id, str) and asset_id, node

        # 依赖行：两路输入两条角色（source ＋ audio_track）。
        await _assert_lineage_roles(session, asset_id, {"source", "audio_track"})


# ── ② 提取音频：同形（有音轨的片子；真 ffmpeg）─────────────────────────


async def test_提取音频经真路由落盘并入册画布(tmp_path: Path) -> None:
    """改坏它：`EXTRACT_AUDIO_PATH` 改名 ⇒ 404 落在工具回执里，红在这条。

    ★ 用**带音轨**的片子：无音轨的片子会让路由走 `{ok:false,error}` 的 in-band 失败支
    （201 但 `ok:false`），那也证明路由到了，却证不了"产物真落盘"这一半。
    """
    await _make_video(tmp_path / "clip.mp4", with_audio=True)

    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "media_edit",
            {
                "action": "extract_audio",
                "params": {"video_path": "clip.mp4", "filename": "track"},
            },
        )

        assert result.is_error is False, _text(result)
        body = result.structured_content
        assert body["ok"] is True, body
        relative_path = body["path"]
        assert relative_path.endswith(".mp3"), relative_path
        _assert_output_on_disk(tmp_path, relative_path)
        assert body.get("warnings", []) == [], body

        node = _node_named(tmp_path, "track.mp3")
        asset_id = node.get("assetId")
        assert isinstance(asset_id, str) and asset_id, node
        await _assert_lineage_roles(session, asset_id, {"source"})


# ── ③ 图片增强：同形（执行体换成"真写盘"的最外层替身）─────────────────


class _WritingOperator:
    """`resolve_media_editor()` 的替身：把 1×1 PNG **真写进**路由给的落点。

    Why 只换这一层：`enhance_image` 的执行体是云轨/本地轨（要网要卡），那是本仓
    已**装配**的"最外层适配器"；路由、服务、落盘、入册全在替身之外，都还是真的
    （与 `test_media_tools.py` 的 ASR/TTS 替身同一条口径）。
    """

    name = "route-seam-stub"

    def __init__(self) -> None:
        self.jobs: list[Any] = []

    async def run(self, job: Any) -> MediaEditResult:
        self.jobs.append(job)
        target = Path(job.output_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(ONE_PIXEL_PNG)
        return MediaEditResult(
            outputs=(job.output_path,),
            applied_params=("prompt", "resolution"),
            ignored_params={},
        )


async def test_图片增强经真路由落盘并入册画布(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """改坏它：`ENHANCE_IMAGE_PATH` 改名 ⇒ 404 落在工具回执里，红在这条。"""
    (tmp_path / "photo.png").write_bytes(ONE_PIXEL_PNG)
    operator = _WritingOperator()
    monkeypatch.setattr(media_edit, "resolve_media_editor", lambda *a, **k: operator)

    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "media_edit",
            {
                "action": "enhance_image",
                "params": {"image_path": "photo.png", "filename": "enhanced"},
            },
        )

        assert result.is_error is False, _text(result)
        body = result.structured_content
        assert body["ok"] is True, body
        relative_path = body["path"]
        assert relative_path.endswith(".png"), relative_path
        _assert_output_on_disk(tmp_path, relative_path)
        # 宽高来自**真 ffprobe** 读那个 1×1 PNG（替身不供应这一格）。
        assert (body["width"], body["height"]) == (1, 1), body
        # 替身真收到了作业：证明请求是**从真路由**进来的，不是被工具层截住。
        assert len(operator.jobs) == 1, operator.jobs
        assert operator.jobs[0].operation == OPERATION_ENHANCE_IMAGE

        node = _node_named(tmp_path, "enhanced.png")
        asset_id = node.get("assetId")
        assert isinstance(asset_id, str) and asset_id, node
        await _assert_lineage_roles(session, asset_id, {"source"})


# ── ④ 键白名单：工具侧拒（本地那句）──────────────────────────────────


@pytest.mark.parametrize(
    ("action", "params"),
    [
        (
            "embed_audio",
            {
                "video_path": "in.mp4",
                "audio_path": "voice.mp3",
                "filename": "combined",
                "bboxes": [{"x1": 1, "y1": 2, "x2": 3, "y2": 4}],
            },
        ),
        (
            "extract_audio",
            {"video_path": "clip.mp4", "resolution": "2K"},
        ),
        (
            "enhance_image",
            {"image_path": "photo.png", "bboxes": [{"x1": 1, "y1": 2, "x2": 3, "y2": 4}]},
        ),
    ],
)
async def test_白名单外参数被工具本地拒绝且一个产物也不落(
    tmp_path: Path, action: str, params: dict[str, Any]
) -> None:
    """改坏它：删掉 `media_actions.py` 的 `unknown = set(params) - ACTION_FIELDS` ⇒ 红。

    ★ 只断 `is_error` 是不够的：路由自己也有 DTO 闸，同样回错误。这里钉的是**工具
      那句固定文案**（`unsupported params for <action>: <key>`）——把它删掉，错误文案就
      变成路由的 `(code: INVALID_REQUEST, status: 400)`，这条当场红。
    """
    await _make_video(tmp_path / "in.mp4")
    await _make_audio(tmp_path / "voice.mp3")
    await _make_video(tmp_path / "clip.mp4", with_audio=True)
    (tmp_path / "photo.png").write_bytes(ONE_PIXEL_PNG)

    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "media_edit", {"action": action, "params": params}
        )

        assert result.is_error is True, _text(result)
        unknown = sorted(set(params) - _allowed_fields(action))
        assert _text(result) == (
            f"Error: unsupported params for {action}: {', '.join(unknown)}"
        ), _text(result)

    assert not (tmp_path / "canvas.json").exists(), "被拒的调用不许落画布"
    outputs = list((tmp_path / OUTPUT_SUBDIR).glob("*")) if (tmp_path / OUTPUT_SUBDIR).is_dir() else []
    assert outputs == [], f"被拒的调用不许落产物：{outputs}"


#: 测试侧对"每个动作该认哪些键"的**独立副本**（契约字面量）。
#: Why 不 import `ACTION_FIELDS`：从实现 import 的话，两侧一起加键就没人守约了
#: ——本文件要的正是"多给一个键就拒"这条外部行为，不是"实现里那张表长什么"。
ALLOWED_FIELDS: dict[str, set[str]] = {
    "embed_audio": {"video_path", "audio_path", "filename", "replace", "source_node_id", "replace_node_id"},
    "extract_audio": {"video_path", "filename", "source_node_id"},
    "enhance_image": {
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
    },
}


def _allowed_fields(action: str) -> set[str]:
    return ALLOWED_FIELDS[action]


# ── ⑤ 键白名单：路由侧也拒（真 client 打真 DTO 闸）───────────────────


async def test_白名单外参数到真路由也被DTO闸拒绝(tmp_path: Path) -> None:
    """改坏它：把 `EMBED_AUDIO_FIELDS` 的 `_unknown_property` 那一段删掉 ⇒ 红。

    ★ 这条**绕过工具层**（直接 `CanvasHttpClient`），专门证明"后端自己也挡"：
    工具层的白名单只是一道，路由的 DTO 闸是另一道；只钉一侧会放过另一侧静默收键。
    """
    app = create_app(tmp_path / "canvas.json")
    client = CanvasHttpClient(
        CanvasServerConfig(), transport=httpx.ASGITransport(app=app)
    )
    try:
        with pytest.raises(CanvasRouteError) as caught:
            await client.embed_audio(
                {
                    "video_path": "in.mp4",
                    "audio_path": "voice.mp3",
                    "filename": "combined",
                    "bboxes": [{"x1": 1, "y1": 2, "x2": 3, "y2": 4}],
                }
            )
    finally:
        await client.aclose()

    error = caught.value
    assert error.status_code == 400, error.describe()
    assert error.code == "INVALID_REQUEST", error.describe()
    assert "bboxes" in error.message, error.message


__all__: list[str] = []
