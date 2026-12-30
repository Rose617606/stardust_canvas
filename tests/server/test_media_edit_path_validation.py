"""P-141 红测：媒体编辑的输入路径必须**先校验再读帧**，坏输入回 400 ＋ 中文人话。

## 问题（真机 B59 J4）

拼接视频表单里填**带引号的绝对路径**（`"C:/B59/fixtures/a.mp4"`）：

- `resolve_input_path` 走 `WorkspacePaths.safe_resolve`，只做**词法越界**判断；
  带引号的串不是绝对路径（首字符是 `"`）⇒ 被当成工作区下的字面文件名
  `<工作区>/"C:/B59/fixtures/a.mp4"`；
- 文件当然不存在，ffmpeg 打不开；`_map_error` 落到最后那格 ⇒ **500 ＋ 通用句**
  `Internal server error`（真句只进日志）。

## 期望（P-141 修法②）

读帧前做存在性/格式校验，回 **400 ＋ 细码 `PATH_INVALID` ＋ 中文人话**；
安全判据不放松（`../` 越界仍是 `PATH_TRAVERSAL`，见
`test_media_edit_routes.py::test_拼接_路径越界_400`）。

## 本文件只写测试

用既有 `test_media_edit_routes.py` 的真工作区夹具与 ffmpeg 替身（不新造服务）；
本条只补一个"现实里 ffmpeg 打不开不存在输入"的失败脚本，让当前行为如实落到
500 那一格。

另两条一起钉住校验的**两侧**：

- **不带引号但不存在的工作区相对路径**（`media/missing.mp4`）同样应 400 人话——
  不是只有"带引号"这一个特例会坏；
- **合法路径对照**（`media/a.mp4` ＋ `media/b.mp4`）必须照常成功——防止修复
  把一切都按非法拒掉。

★ `PATH_INVALID` 目前产品尚未定义：本测试先按契约钉字符串，**开发实现时需定义
同名常量并让路由引用它**（届时测试可改为从产品模块导入，判据不变）。
"""

from __future__ import annotations

import re

import pytest

from canvas.ffmpeg_tools import FfmpegFailedError
from server.routers.media_edit import (
    CONCATENATE_ROUTE,
    EMBED_AUDIO_ROUTE,
    EXTRACT_AUDIO_ROUTE,
)
from tests.server.test_media_edit_routes import (
    AUDIO,
    VIDEO_A,
    VIDEO_B,
    _FakeTools,
    _Scene,
    _install,
    _probe_stdout,
    scene,
)

# 真机实景：绝对路径**带引号**（用户从资源管理器复制路径时常见）。
QUOTED_ABSOLUTE_PATH = '"C:/B59/fixtures/a.mp4"'

# 同族的另一种坏输入：不带引号、也在工作区内，但文件根本不存在。
MISSING_RELATIVE_PATH = "media/missing.mp4"
MISSING_AUDIO_PATH = "media/missing.mp3"

# P-141 修法②要求的细码（当前产品尚未定义；本测试把它当契约钉住——
# 开发实现时需定义同名常量并由路由引用，届时测试可改为从产品模块导入）。
PATH_INVALID_CODE = "PATH_INVALID"

# 用户可见消息必须是中文人话——至少含一个汉字。
CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def test_拼接_带引号的绝对路径_400_PATH_INVALID_人话(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """带引号的绝对路径 ⇒ 400 ＋ `PATH_INVALID` ＋ 中文消息，且**不碰媒体工具**。

    当前红点：请求一路走到 ffmpeg，失败后回 500 ＋ `Internal server error`。
    """
    # 现实里 ffmpeg 对这一路的失败文案（真机日志同形）；替身只复现"失败"这个事实，
    # 响应面仍由产品代码决定。
    tools = _install(
        monkeypatch,
        _FakeTools(
            ffmpeg_fail_on={
                1: FfmpegFailedError(
                    "ffmpeg",
                    1,
                    f"Impossible to open '{QUOTED_ABSOLUTE_PATH}'",
                )
            }
        ),
    )
    tools.probes = {"a.mp4": _probe_stdout(), "b.mp4": _probe_stdout()}

    response = scene.post(
        CONCATENATE_ROUTE,
        {"video_paths": [QUOTED_ABSOLUTE_PATH, VIDEO_B]},
    )

    assert response.status_code == 400, (
        "路径非法应在读帧前按 400 回（细码 PATH_INVALID），"
        f"当前 {response.status_code}：{response.json()!r}"
    )
    body = response.json()
    assert body.get("code") == PATH_INVALID_CODE, body
    message = body.get("message")
    assert isinstance(message, str) and CJK_RE.search(message), (
        f"用户可见消息必须是中文人话：{message!r}"
    )
    # 真句只进日志，不许漏到用户面前。
    assert "Impossible to open" not in message
    assert "Path traversal detected" not in message
    # 校验先于读帧：一处媒体工具都不该被调到。
    assert tools.probe_calls == []
    assert tools.ffmpeg_calls == []


def test_拼接_不带引号但不存在的工作区相对路径_400_PATH_INVALID_人话(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """不带引号、也在工作区内，但文件不存在 ⇒ 同样 400 人话，不是 500。

    这一格证明修复不是"只认带引号"的特例：任何读帧前就能判定的坏路径都该前置
    拦下。当前红点：探不到文件 → 零值信息 → ffmpeg 打不开 → 500 通用句。
    """
    tools = _install(
        monkeypatch,
        _FakeTools(
            ffmpeg_fail_on={
                1: FfmpegFailedError(
                    "ffmpeg",
                    1,
                    f"Impossible to open '{MISSING_RELATIVE_PATH}'",
                )
            }
        ),
    )
    tools.probes = {"a.mp4": _probe_stdout(), "b.mp4": _probe_stdout()}

    response = scene.post(
        CONCATENATE_ROUTE,
        {"video_paths": [MISSING_RELATIVE_PATH, VIDEO_B]},
    )

    assert response.status_code == 400, (
        "不存在的相对路径应在读帧前按 400 回（细码 PATH_INVALID），"
        f"当前 {response.status_code}：{response.json()!r}"
    )
    body = response.json()
    assert body.get("code") == PATH_INVALID_CODE, body
    message = body.get("message")
    assert isinstance(message, str) and CJK_RE.search(message), (
        f"用户可见消息必须是中文人话：{message!r}"
    )
    assert "Impossible to open" not in message
    assert tools.probe_calls == []
    assert tools.ffmpeg_calls == []


def test_拼接_合法路径对照_不因路径校验变红(
    scene: _Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    """合法路径必须照常 201——防止"把一切都按非法拒掉"的过度修复。

    对照条**当前就绿**：它守的是修复后的行为，不是红点。
    """
    tools = _install(monkeypatch, _FakeTools())
    tools.probes = {"a.mp4": _probe_stdout(), "b.mp4": _probe_stdout()}

    response = scene.post(CONCATENATE_ROUTE, {"video_paths": [VIDEO_A, VIDEO_B]})

    assert response.status_code == 201, (
        f"合法路径被误拒：{response.status_code} {response.json()!r}"
    )
    assert response.json().get("ok") is True
    assert response.json().get("code") != PATH_INVALID_CODE


@pytest.mark.parametrize(
    "route,payload,label",
    [
        (
            EMBED_AUDIO_ROUTE,
            {
                "video_path": MISSING_RELATIVE_PATH,
                "audio_path": AUDIO,
                "filename": "bad-video",
            },
            "嵌音-视频路径",
        ),
        (
            EMBED_AUDIO_ROUTE,
            {
                "video_path": VIDEO_A,
                "audio_path": MISSING_AUDIO_PATH,
                "filename": "bad-audio",
            },
            "嵌音-音频路径",
        ),
        (
            EXTRACT_AUDIO_ROUTE,
            {"video_path": MISSING_RELATIVE_PATH},
            "抽音-视频路径",
        ),
    ],
    ids=["嵌音视频", "嵌音音频", "抽音视频"],
)
def test_嵌入与抽音_坏路径_400_PATH_INVALID_人话(
    scene: _Scene,
    monkeypatch: pytest.MonkeyPatch,
    route: str,
    payload: dict[str, str],
    label: str,
) -> None:
    """同族两条路由的坏路径也必须**共享**同一套前置校验。

    产品若只在拼接那一条加校验、没抽成共用件，这几条会红——这正是本条要钉的
    "校验在路由族层面共享"，而不是某一支的局部补丁。
    """
    tools = _install(
        monkeypatch,
        _FakeTools(
            ffmpeg_fail_on={
                1: FfmpegFailedError("ffmpeg", 1, "Impossible to open missing input")
            }
        ),
    )
    tools.probes = {"a.mp4": _probe_stdout()}

    response = scene.post(route, payload)

    assert response.status_code == 400, (
        f"{label}: 坏路径应在读帧前按 400 回（细码 PATH_INVALID），"
        f"当前 {response.status_code}：{response.json()!r}"
    )
    body = response.json()
    assert body.get("code") == PATH_INVALID_CODE, body
    message = body.get("message")
    assert isinstance(message, str) and CJK_RE.search(message), (
        f"{label}: 用户可见消息必须是中文人话：{message!r}"
    )
    assert "Impossible to open" not in message
    assert tools.probe_calls == []
    assert tools.ffmpeg_calls == []
