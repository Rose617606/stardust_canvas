"""编辑插头的**云轨**（`src/canvas/media_editor_cloud.py`）——官方 API，经云网关。

## 这个文件管什么（★ 与本地轨**故意不同**的一份边界）

本文件的边界是**「不连云端」**——所以测的是云轨**当前真正落了的东西**：

1. **端点表**：12 条各走哪个云端点、哪个供应商、哪个模型名（**精确到字符**）；
2. **凭据闸**：缺 `MINIMAX_CLOUD_BASE_URL` / `MINIMAX_API_KEY` ⇒ 响亮失败，句子能照着做；
3. **后置四条**：与本地轨同一条判据（`require_runnable_operation`）⇒ 响亮拒绝；
4. **卡 4 的第二层选路**：`redraw` 按**入参 `model`** 在云轨内部再分岔一次
   （`model` 不等于 `seedream_5_pro` ⇒ nano-banana，等于 ⇒ Seedream）。

★ **本文件不测、本包也没有**：真去 POST 那些端点。**云调用属于连云端那条**，
本文件没有 HTTP 客户端可测——把它写成"测一个假客户端"就是拿测试冒充已接通。
"""

from __future__ import annotations

import pytest

from canvas.media_editor import (
    ENV_MEDIA_EDIT_PROVIDER,  # noqa: F401 —— 只作对照：云轨是它的一条取值
    INPUT_ROLE_SOURCE,
    OPERATION_ENHANCE_IMAGE,
    OPERATION_ENHANCE_VIDEO_MEDIAKIT,
    OPERATION_ERASE,
    OPERATION_LAYER_DECOMPOSE,
    OPERATION_LIP_SYNC,
    OPERATION_MOVE_OBJECT,
    OPERATION_OUTPAINT,
    OPERATION_REDRAW,
    OPERATION_REMOVE_BACKGROUND,
    OPERATION_SUPER_RESOLUTION,
    MediaEditJob,
    MediaEditNotConfiguredError,
    MediaEditUnsupportedError,
    MediaInput,
)
from canvas.media_editor_cloud import (
    CLOUD_UPLOAD_PATH,
    ENV_MEDIA_EDIT_CLOUD_API_KEY,
    ENV_MEDIA_EDIT_CLOUD_BASE_URL,
    REDRAW_MODEL_CLOUD_IMAGE,
    REDRAW_MODEL_SEEDREAM,
    CloudMediaEditor,
    select_cloud_endpoint,
)

BASE_URL = "https://cloud.example.test/"
API_KEY = "sk-test-key"


def _job(operation: str, **overrides) -> MediaEditJob:
    fields = {
        "operation": operation,
        "inputs": (MediaInput(role=INPUT_ROLE_SOURCE, path="C:/ws/media/a.png"),),
        "output_path": "C:/ws/output_files/media_edit/out.png",
    }
    fields.update(overrides)
    return MediaEditJob(**fields)


def _configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MEDIA_EDIT_CLOUD_BASE_URL, BASE_URL)
    monkeypatch.setenv(ENV_MEDIA_EDIT_CLOUD_API_KEY, API_KEY)


# ── 端点表（精确到字符，进的是真出网 URL）───────────────────────────────


def test_端点表逐条_逐字() -> None:
    """云端点的**精确字面**＝云端提交路径：这些串进的是**真出网**的 URL。

    ★ 为什么必须精确到字符：漂一个字母不是"看起来不对"，而是**打到一个不存在的
    端点上**，而那一刻的错误信息与"网络不通"难以区分。
    """
    expected = {
        OPERATION_LIP_SYNC: "/api/v1/video/kling/lip-sync",
        OPERATION_ENHANCE_IMAGE: "/api/v2/image/enhance/generate",
        OPERATION_ERASE: "/api/v2/image/seedream/generate",
        OPERATION_OUTPAINT: "/api/v1/image/nano_banana/generate",
        OPERATION_MOVE_OBJECT: "/api/v1/image/nano_banana/generate",
        OPERATION_REMOVE_BACKGROUND: "/api/v2/image/remove-background/generate",
        OPERATION_LAYER_DECOMPOSE: "/api/v1/image/seedream/layer-decompose",
        OPERATION_SUPER_RESOLUTION: "/api/v1/tool/super-resolution/generate",
    }
    for operation, path in expected.items():
        assert select_cloud_endpoint(operation).submit_path == path, operation


def test_有轮询的那几条_查询端点逐字() -> None:
    """卡 1／2／3／7 是"提交 ＋ 轮询"两跳；卡 8 是**一条同步 POST**（没有查询端点）。"""
    queries = {
        OPERATION_LIP_SYNC: "/api/v1/video/kling/lip-sync/{task_id}",
        OPERATION_ENHANCE_IMAGE: "/api/v2/image/enhance/tasks",
        OPERATION_ERASE: "/api/v2/image/seedream/tasks",
        OPERATION_REMOVE_BACKGROUND: "/api/v2/image/remove-background/tasks",
        OPERATION_SUPER_RESOLUTION: "/api/v1/tool/super-resolution/tasks",
    }
    for operation, path in queries.items():
        assert select_cloud_endpoint(operation).query_path == path, operation
    assert select_cloud_endpoint(OPERATION_LAYER_DECOMPOSE).query_path is None, (
        "卡 8 是同步 POST（一次调用带超时），没有第二条查询端点"
    )


def test_模型名逐字() -> None:
    """三条模型名**精确字面**：卡 3／4 `doubao-seedream-5-0-pro-260628`、
    卡 4 nano `nano_banana_2`、卡 8 `seedream-5-layer-decompose`——名字即云端实际收的模型标识。
    """
    assert select_cloud_endpoint(OPERATION_ERASE).model == "doubao-seedream-5-0-pro-260628"
    assert select_cloud_endpoint(OPERATION_LAYER_DECOMPOSE).model == "seedream-5-layer-decompose"
    nano = select_cloud_endpoint(OPERATION_REDRAW, REDRAW_MODEL_CLOUD_IMAGE)
    assert nano.model == "nano_banana_2"


def test_上传端点是共用那一跳() -> None:
    """上传口全族**同一条**：云端文件上传口 `/api/v1/files/upload`（拼在基址之后）。"""
    assert CLOUD_UPLOAD_PATH == "/api/v1/files/upload"


# ── 卡 4 的第二层选路：`model` 入参在**云轨内部**再分岔一次 ─────────────


def test_redraw按入参model分岔() -> None:
    """`model` 不等于 `"seedream_5_pro"` ⇒ nano-banana；等于 ⇒ Seedream。

    ⇒ 选轨是**两种粒度**：族级（`MEDIA_EDIT_PROVIDER` 那份 env）＋ 单条入参级（这里）。
    """
    assert REDRAW_MODEL_SEEDREAM == "seedream_5_pro"
    assert REDRAW_MODEL_CLOUD_IMAGE == "nano_banana"

    nano = select_cloud_endpoint(OPERATION_REDRAW, REDRAW_MODEL_CLOUD_IMAGE)
    seedream = select_cloud_endpoint(OPERATION_REDRAW, REDRAW_MODEL_SEEDREAM)
    assert nano.vendor != seedream.vendor
    assert nano.submit_path == "/api/v1/image/nano_banana/generate"
    assert seedream.submit_path == "/api/v2/image/seedream/generate"

    # 缺省（没给 model）走 nano —— 判据只有一条：`model != "seedream_5_pro"`：
    # 只有"恰好等于"才走 Seedream，其余（含 undefined）全走 nano。
    for default in (None, "", "nano_banana", "seedream_5_pro_typo"):
        assert select_cloud_endpoint(OPERATION_REDRAW, default).vendor == nano.vendor


def test_模型名不认识_响亮失败() -> None:
    """不认识的操作名 ⇒ 响亮（别回落成"随便挑一条"）。"""
    with pytest.raises(MediaEditUnsupportedError):
        select_cloud_endpoint("no-such-op")


# ── 凭据闸 ──────────────────────────────────────────────────────────────


async def test_凭据缺_响亮失败(monkeypatch: pytest.MonkeyPatch) -> None:
    """两个键缺哪个都要**说清改哪个变量**（本仓不带云凭据 ⇒ 这是缺省情形）。"""
    for missing in (ENV_MEDIA_EDIT_CLOUD_BASE_URL, ENV_MEDIA_EDIT_CLOUD_API_KEY):
        monkeypatch.setenv(ENV_MEDIA_EDIT_CLOUD_BASE_URL, BASE_URL)
        monkeypatch.setenv(ENV_MEDIA_EDIT_CLOUD_API_KEY, API_KEY)
        monkeypatch.delenv(missing, raising=False)
        with pytest.raises(MediaEditNotConfiguredError) as raised:
            await CloudMediaEditor().run(_job(OPERATION_REMOVE_BACKGROUND))
        message = str(raised.value)
        assert missing in message
        assert ENV_MEDIA_EDIT_CLOUD_BASE_URL in message
        assert ENV_MEDIA_EDIT_CLOUD_API_KEY in message


async def test_空白凭据按没配处理(monkeypatch: pytest.MonkeyPatch) -> None:
    """空串／纯空白＝"配了但没填"，按没配往下走（同 `comfyui_client._resolve_base_url`）。"""
    _configured(monkeypatch)
    monkeypatch.setenv(ENV_MEDIA_EDIT_CLOUD_API_KEY, "   ")
    with pytest.raises(MediaEditNotConfiguredError):
        await CloudMediaEditor().run(_job(OPERATION_REMOVE_BACKGROUND))


async def test_构造参数盖过env(monkeypatch: pytest.MonkeyPatch) -> None:
    """显式传进来的凭据优先——本用例只证**它过了凭据闸**（过了就走到"未接"那一格）。"""
    monkeypatch.delenv(ENV_MEDIA_EDIT_CLOUD_BASE_URL, raising=False)
    monkeypatch.delenv(ENV_MEDIA_EDIT_CLOUD_API_KEY, raising=False)
    editor = CloudMediaEditor(base_url=BASE_URL, api_key=API_KEY)
    with pytest.raises(MediaEditUnsupportedError):
        await editor.run(_job(OPERATION_REMOVE_BACKGROUND))


# ── 当前真实状态：插头在、真调用没接 ────────────────────────────────────


async def test_凭据齐_真调用今晚未接_响亮失败(monkeypatch: pytest.MonkeyPatch) -> None:
    """★ **本包最要紧的一条行为判据**：云轨当前落的是**插头**（端点表 ＋ 凭据闸），
    真 POST 未接——所以凭据齐时也必须**响亮失败**，不许假装跑过。

    句子里要能一眼看到：这条操作要打哪个端点。
    """
    _configured(monkeypatch)
    with pytest.raises(MediaEditUnsupportedError) as raised:
        await CloudMediaEditor().run(_job(OPERATION_REMOVE_BACKGROUND))
    message = str(raised.value)
    assert "/api/v2/image/remove-background/generate" in message
    assert "云" in message


async def test_后置操作_响亮拒绝(monkeypatch: pytest.MonkeyPatch) -> None:
    """后置那两条与本地轨**同一条判据**（`require_runnable_operation`）——一条判据只写一遍。

    ★ 例子选 `OPERATION_ENHANCE_VIDEO_MEDIAKIT` 而非 `OPERATION_SUPER_RESOLUTION`：
    后者已建了路由（双轨双路由），前者没有，仍是**后置**的
    那一条——所以本用例拿它证「后置 ⇒ 响亮拒绝」。
    """
    _configured(monkeypatch)
    with pytest.raises(MediaEditUnsupportedError) as raised:
        await CloudMediaEditor().run(
            _job(OPERATION_ENHANCE_VIDEO_MEDIAKIT, output_path="C:/ws/out.mp4")
        )
    assert "后置" in str(raised.value)


def test_基址末尾斜杠剪掉() -> None:
    """`https://host/` 拼端点会出 `//api`（同 `asr_cloud._normalize_base_url`）。"""
    editor = CloudMediaEditor(base_url=BASE_URL, api_key=API_KEY)
    assert editor.base_url == "https://cloud.example.test"
