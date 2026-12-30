"""图片编辑族 8 条路由的 HTTP 契约 —— `src/server/routers/media_edit.py` 末尾追加段。

| 路由常量 | 卡 | 字段表（`src/server/routers/media_edit.py`） |
|---|---|---|
| `LIP_SYNC_ROUTE` | 卡 1 | `LIP_SYNC_FIELDS` |
| `ENHANCE_IMAGE_ROUTE` | 卡 2 | `ENHANCE_IMAGE_FIELDS` |
| `ERASE_ROUTE` | 卡 3 | `ERASE_FIELDS` |
| `REDRAW_ROUTE` | 卡 4 | `REDRAW_FIELDS` |
| `OUTPAINT_ROUTE` | 卡 5 | `OUTPAINT_FIELDS` |
| `MOVE_OBJECT_ROUTE` | 卡 6 | `MOVE_OBJECT_FIELDS` |
| `REMOVE_BACKGROUND_ROUTE` | 卡 7 | `REMOVE_BACKGROUND_FIELDS` |
| `LAYER_DECOMPOSE_ROUTE` | 卡 8 | `LAYER_DECOMPOSE_FIELDS` |

## 本文件守的分水岭：8 条的失败面**不是一份**（状态码都是 500）

本文件只覆盖这 8 条的失败面；别的编辑条的失败面不在这里。

★ 这 8 条**再分两种**：

| 卡 | 条 | 失败体 |
|---|---|---|
| 1 | `lip-sync` | **裸抛**（未映射的异常直接 rethrow）⇒ 落**框架兜底** |
| 2–7 | 图片编辑六条 | `_image_edit` 的**三键** `{ok:false,error,user_message}` @500 |
| 8 | `layer-decompose` | `fail_placeholder` 后 rethrow（裸抛）⇒ 落框架兜底 |

⚠️ **兜底体形状**：`create_app` 挂了全局 `exception_handler(Exception)`
（`src/server/app.py`），兜底体 = `{"code":"INTERNAL_ERROR","message":<异常原句>}`。
**不许**给它现编一个别的形状。

## 断言口径

1. 字段表在 `src/server/routers/media_edit.py` 的 `*_FIELDS` 常量；多条约束同时
   不满足时，**后注册的先报**——如必填检查先于类型检查；
2. **不算手算**：执行体一律**替身**（`resolve_media_editor` 被换掉，零真网、零显卡）；
   ffprobe 也是替身（产物宽高那一格要它给数）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.media_asset_record import (
    ASSET_ROLE_AUDIO_TRACK,
    ASSET_ROLE_SOURCE,
    MEDIA_EDIT_OUTPUT_SUBDIR,
)
from canvas.media_editor import (
    INPUT_ROLE_AUDIO,
    INPUT_ROLE_MASK,
    INPUT_ROLE_REFERENCE,
    INPUT_ROLE_SOURCE,
    MediaEditInvalidInputError,
    MediaEditNotConfiguredError,
    MediaEditPreconditionError,
    MediaEditResult,
    MediaEditUnsupportedError,
    MediaEditUpstreamError,
)
from canvas.vault import Vault
from server import app as server_app
from server.app import create_app
from server.routers import media_edit
from server.routers.media_edit import (
    ASR_MEDIAKIT_ROUTE,
    ASR_ROUTE,
    ASR_WHISPER_ROUTE,
    CONCATENATE_ROUTE,
    EMBED_AUDIO_ROUTE,
    ENHANCE_IMAGE_ROUTE,
    ERASE_ROUTE,
    EXTRACT_AUDIO_ROUTE,
    LAYER_DECOMPOSE_ROUTE,
    LIP_SYNC_ROUTE,
    MOVE_OBJECT_ROUTE,
    OUTPAINT_ROUTE,
    REDRAW_ROUTE,
    REMOVE_BACKGROUND_ROUTE,
    TEXT_EDIT_ROUTE,
    INVALID_REQUEST_CODE,
    PATH_TRAVERSAL_CODE,
)

JSON_CONTENT_TYPE = "application/json"

SOURCE_NODE_ID = "src-node"
IMAGE = "media/photo.png"
IMAGE_B = "media/clean.png"
VIDEO = "media/clip.mp4"
AUDIO = "media/voice.mp3"

PNG_DATA_URI = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

PROBED_WIDTH = 1280
PROBED_HEIGHT = 720


# ── 执行体替身（零真网、零显卡）─────────────────────────────────────────


class _FakeOperator:
    """`resolve_media_editor()` 的替身：记下作业、按脚本成或败、把产物**真写进盘**。

    Why 产物要真写：登记三件里入册那一跳对**盘上不存在的文件**会拒（`file-not-found`），
    那一格就永远测不到。
    """

    name = "fake"

    def __init__(
        self,
        *,
        error: BaseException | None = None,
        outputs: tuple[str, ...] | None = None,
        layers: int = 0,
        write: bool = True,
        applied_params: tuple[str, ...] = (),
        ignored_params: dict[str, str] | None = None,
    ) -> None:
        self.error = error
        self.outputs = outputs
        self.layers = layers
        self.write = write
        self.applied_params = applied_params
        self.ignored_params = {} if ignored_params is None else ignored_params
        self.jobs: list[Any] = []

    async def run(self, job: Any) -> MediaEditResult:
        self.jobs.append(job)
        if self.error is not None:
            raise self.error
        if self.outputs is not None:
            paths = self.outputs
        elif job.output_path is not None:
            paths = (job.output_path,)
        else:
            paths = tuple(
                str(Path(job.output_dir) / f"layer_{index:02d}.png")
                for index in range(self.layers or 2)
            )
        if self.write:
            for path in paths:
                target = Path(path)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"produced-bytes")
        return MediaEditResult(
            outputs=paths,
            applied_params=self.applied_params,
            ignored_params=self.ignored_params,
        )


def _install(monkeypatch, operator: _FakeOperator) -> _FakeOperator:
    monkeypatch.setattr(media_edit, "resolve_media_editor", lambda *a, **k: operator)
    return operator


class _FakeProbe:
    """ffprobe 替身：只服务宽高那一格（成功体 `{ok,path,width,height}` 要它）。"""

    def __init__(self, *, width: int = PROBED_WIDTH, height: int = PROBED_HEIGHT) -> None:
        self.width = width
        self.height = height
        self.calls: list[list[str]] = []

    async def __call__(self, args, *, timeout_ms=None, abort_event=None):
        from canvas.ffmpeg_tools import ToolResult

        self.calls.append([str(a) for a in args])
        body = json.dumps(
            {
                "streams": [{"codec_type": "video", "width": self.width, "height": self.height}],
                "format": {},
            }
        )
        return ToolResult(executable="ffprobe", stdout=body, stderr="", returncode=0)


def _install_probe(monkeypatch) -> _FakeProbe:
    probe = _FakeProbe()
    monkeypatch.setattr(media_edit, "run_ffprobe", probe)
    return probe


# ── 工作区与 app ────────────────────────────────────────────────────────


class _Scene:
    def __init__(self, workspace: Path, app: Any, vault: Vault) -> None:
        self.workspace = workspace
        self.app = app
        self.vault = vault

    @property
    def client(self) -> TestClient:
        return TestClient(self.app)

    def post(self, route: str, payload: Any) -> Any:
        with self.client as client:
            return client.post(route, json=payload)

    def post_raw(self, route: str, payload: Any) -> Any:
        """同上，但**不把服务端异常再抛回测试进程**——卡 1／卡 8 的「裸抛 ⇒ 框架兜底」那一格用它。

        Why 非它不可：`raise_server_exceptions=True`（缺省）时测试进程拿到的是异常本身，
        看不到框架**真回给客户端**的那个体；而那正是这一格要核的东西。
        """
        with TestClient(self.app, raise_server_exceptions=False) as client:
            return client.post(route, json=payload)

    def store(self) -> Any:
        return self.app.state.canvas_service.vault_store

    def canvas(self) -> dict[str, Any]:
        return json.loads((self.workspace / "canvas.json").read_text(encoding="utf-8"))

    def rows(self, sql: str, parameters: tuple[Any, ...] = ()) -> list[Any]:
        return self.store()._connection.execute(sql, parameters).fetchall()


@pytest.fixture
def scene(tmp_path: Path) -> _Scene:
    """真工作区：先开库（`Vault`）→ 摆画布（带一个真源节点）→ 再开 app。

    顺序承重（同 `tests/server/test_media_edit_routes.py` 的 `scene` fixture 那份现场约束）：
    源节点必须带真 `assetId`，否则冷加载的 node-id 迁移会把它改名。

    源节点带 `data.path`：E96-Ⅴ-9 起，data URI 那几类编辑的**血缘行**从源卡的
    `data.path` 补——不给这一格，那条分支就永远测不到。
    """
    return _build_scene(
        tmp_path,
        {
            "id": SOURCE_NODE_ID,
            "type": "image",
            "positions": {"workflow": {"x": 0, "y": 0}},
            "data": {"path": IMAGE},
        },
    )


# 一张"生成出来的"图片卡：生成身份四族（model_id / 提示词 / 参数 / 四个参考 id 桶）
# ＋ 比例，外加会被资产投影覆盖的旧资产三格（name/path/description）。
GENERATION_SOURCE_DATA: dict[str, Any] = {
    "name": "photo.png",
    "path": IMAGE,
    "description": "旧资产描述",
    "model_id": "seedream-5-pro",
    "prompt": "把天空换成晚霞",
    "params": {"resolution": "2K"},
    "referenceImageIds": ["ref-image-1"],
    "referenceVideoIds": ["ref-video-1"],
    "referenceAudioIds": ["ref-audio-1"],
    "referenceTextIds": ["ref-text-1"],
    "aspectRatio": "16:9",
}

GENERATION_SOURCE_SIZE: dict[str, int] = {"width": 420, "height": 260}


@pytest.fixture
def generation_scene(tmp_path: Path) -> _Scene:
    """同 `scene`，但源卡带**生成身份**与 `size`——原地回填不许把它们洗掉。"""
    return _build_scene(
        tmp_path,
        {
            "id": SOURCE_NODE_ID,
            "type": "image",
            "positions": {"workflow": {"x": 0, "y": 0}},
            "size": dict(GENERATION_SOURCE_SIZE),
            "data": dict(GENERATION_SOURCE_DATA),
        },
    )


def _build_scene(tmp_path: Path, source_node: dict[str, Any]) -> _Scene:
    workspace = tmp_path / "ws"
    (workspace / "media").mkdir(parents=True)
    for name in ("photo.png", "clean.png", "clip.mp4", "voice.mp3"):
        (workspace / "media" / name).write_bytes(b"media-bytes")

    vault = Vault(workspace)
    source_row = vault.enroll_asset(str(workspace / "media" / "photo.png")).record
    assert source_row is not None

    node = {**source_node, "assetId": source_row["id"]}
    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            {
                "version": 1,
                "mode": "workflow",
                "nodes": [node],
                "edges": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    app = create_app(canvas_path)
    app.include_router(media_edit.router)
    return _Scene(workspace, app, vault)


def _rel(scene: _Scene, name: str) -> str:
    return f"{MEDIA_EDIT_OUTPUT_SUBDIR}/{name}"


def _placeholders(scene: _Scene) -> list[dict[str, Any]]:
    """画布上**占位卡**那一族（判据＝`data.status`）。

    Why 不能拿"节点总数"当判据：登记那一跳自己也会动画布——六类 1→1 编辑在源卡
    存在时**原地回填**（E96-Ⅴ-9），无源卡/非六类（抽音/图层/拼接）时才另建节点
    （`MediaAssetRecorder._attach`）。"占位卡清掉了"是另一件事，混在同一个判据里会永远红。
    """
    return [
        node
        for node in scene.canvas()["nodes"]
        if isinstance(node.get("data"), dict) and "status" in node["data"]
    ]


# ── 路径常量 ────────────────────────────────────────────────────────────


def test_八条路径写死() -> None:
    """八条路径各断言一次常量值（`LIP_SYNC_ROUTE` 等八个）。

    Why 非写不可：其余用例都用常量发请求，常量本身多一段、少一段它们**全绿**。
    """
    assert LIP_SYNC_ROUTE == "/api/edit/lip-sync"
    assert ENHANCE_IMAGE_ROUTE == "/api/edit/enhance-image"
    assert ERASE_ROUTE == "/api/edit/erase"
    assert REDRAW_ROUTE == "/api/edit/redraw"
    assert OUTPAINT_ROUTE == "/api/edit/outpaint"
    assert MOVE_OBJECT_ROUTE == "/api/edit/move-object"
    # ★ E96-Ⅶ-18（2026-11-05）：新增的 text-edit 产品口。
    assert TEXT_EDIT_ROUTE == "/api/edit/text-edit"
    assert REMOVE_BACKGROUND_ROUTE == "/api/edit/remove-background"
    assert LAYER_DECOMPOSE_ROUTE == "/api/edit/layer-decompose"


# ── 卡 1 · lip-sync ────────────────────────────────────────────────────


def test_lipsync_成功_201_两条依赖边(scene: _Scene, monkeypatch) -> None:
    """回体 `{ok,path}`；依赖两条**带两种角色**：
    `video_path` → `Source`／`AudioTrack`——本文件里唯一一条。"""
    operator = _install(monkeypatch, _FakeOperator())

    response = scene.post(
        LIP_SYNC_ROUTE,
        {
            "video_path": VIDEO,
            "audio_path": AUDIO,
            "filename": "synced",
            "source_node_id": SOURCE_NODE_ID,
        },
    )

    assert response.status_code == 201
    assert response.headers["content-type"] == JSON_CONTENT_TYPE
    assert response.json() == {"ok": True, "path": _rel(scene, "synced.mp4")}
    assert (scene.workspace / _rel(scene, "synced.mp4")).exists()

    job = operator.jobs[0]
    assert job.operation == "lip-sync"
    assert [(item.role, Path(item.path or "").name) for item in job.inputs] == [
        (INPUT_ROLE_SOURCE, "clip.mp4"),
        (INPUT_ROLE_AUDIO, "voice.mp3"),
    ]
    rows = scene.rows("SELECT role, input_index FROM asset_dependencies ORDER BY input_index")
    assert rows == [(ASSET_ROLE_SOURCE, 0), (ASSET_ROLE_AUDIO_TRACK, 1)]


def test_lipsync_prompt_可选_透传进作业参数(scene: _Scene, monkeypatch) -> None:
    """★ P-318 产品补强：`prompt` 是新增的可选字段（字段表 `LIP_SYNC_FIELDS`）。

    两处都要咬住：①字段表放行（`prompt` 不被多带键闸拦成 400）；②服务层真把它
    塞进 `MediaEditJob.params`——只断言 201 抓不到"收了但丢了"。
    """
    operator = _install(monkeypatch, _FakeOperator())
    response = scene.post(
        LIP_SYNC_ROUTE,
        {
            "video_path": VIDEO,
            "audio_path": AUDIO,
            "filename": "synced-prompt",
            "prompt": "让口型对上这句台词",
        },
    )

    assert response.status_code == 201
    assert operator.jobs[0].params == {"prompt": "让口型对上这句台词"}


def test_lipsync_不带prompt_旧形状_params仍为空(scene: _Scene, monkeypatch) -> None:
    """旧调用形状不变：不给 `prompt` ⇒ `params` 仍是空表（不凭空多一格）。"""
    operator = _install(monkeypatch, _FakeOperator())
    response = scene.post(
        LIP_SYNC_ROUTE,
        {"video_path": VIDEO, "audio_path": AUDIO, "filename": "synced"},
    )

    assert response.status_code == 201
    assert operator.jobs[0].params == {}


def test_lipsync_prompt_非字符串_400(scene: _Scene, monkeypatch) -> None:
    """可选 ≠ 不校验：给了就必须是字符串（可选闸只放行缺席，不放行错型）。

    ★ 断言那句是**专门挑的**：字段表若没加 `prompt`，这句会变成
    `property prompt should not exist`（多带键闸）——两种坏法分开咬。
    """
    _install(monkeypatch, _FakeOperator())
    response = scene.post(
        LIP_SYNC_ROUTE,
        {"video_path": VIDEO, "audio_path": AUDIO, "filename": "x", "prompt": 5},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "prompt must be a string",
    }


@pytest.mark.parametrize(
    "prompt",
    ["", "   ", "\t\n　", None],
    ids=["空串", "半角空白", "混合空白", "null"],
)
def test_lipsync_prompt_空白_不报错且不进作业参数(
    scene: _Scene, monkeypatch, prompt: Any
) -> None:
    """空白＝没给（与擦除那条同一口径）：放行、**不写 params**。"""
    operator = _install(monkeypatch, _FakeOperator())
    response = scene.post(
        LIP_SYNC_ROUTE,
        {"video_path": VIDEO, "audio_path": AUDIO, "filename": "x", "prompt": prompt},
    )

    assert response.status_code == 201
    assert operator.jobs[0].params == {}


def test_lipsync_缺键与多带键_400(scene: _Scene, monkeypatch) -> None:
    _install(monkeypatch, _FakeOperator())
    missing = scene.post(LIP_SYNC_ROUTE, {"video_path": VIDEO, "audio_path": AUDIO})
    assert missing.status_code == 400
    assert missing.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "filename should not be empty",
    }
    extra = scene.post(
        LIP_SYNC_ROUTE,
        {"video_path": VIDEO, "audio_path": AUDIO, "filename": "x", "bbox": {}},
    )
    assert extra.status_code == 400
    assert "bbox" in extra.json()["message"]


def test_lipsync_越界路径_400(scene: _Scene, monkeypatch) -> None:
    _install(monkeypatch, _FakeOperator())
    response = scene.post(
        LIP_SYNC_ROUTE,
        {"video_path": "../outside.mp4", "audio_path": AUDIO, "filename": "x"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == PATH_TRAVERSAL_CODE


def test_lipsync_没配_裸抛_落框架兜底(scene: _Scene, monkeypatch) -> None:
    """★ 卡 1 的失败面是**裸抛**：未映射的异常直接 rethrow
    ⇒ 落**框架兜底**，**不是**手写的 `{code,message}`。

    ★ 这一格连"没配"也一样裸抛——不为"没配"另开一份体
    （开一份＝又把失败面抹平成一份）。

    ⚠️ 兜底体形状：`create_app` 挂了全局 `exception_handler(Exception)`
    （`src/server/app.py`），兜底体 =
    `{"code":"INTERNAL_ERROR","message":<异常原句>}`（复用 `error_response` 出口）。
    失败面的语义位置：依然 500 + 通用兜底码，不是专属码/4xx。本用例钉这个形状。
    """
    _install(
        monkeypatch,
        _FakeOperator(error=MediaEditNotConfiguredError("本地轨的工作流 'h3_t2v' 取不到")),
    )
    response = scene.post_raw(
        LIP_SYNC_ROUTE,
        {"video_path": VIDEO, "audio_path": AUDIO, "filename": "x"},
    )
    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR", "兜底码必须是通用码，不许是专属码（那=另开失败面）"
    assert "h3_t2v" in body["message"], "message 带异常原句，排障不失真"


def test_lipsync_本地轨缺能力_500_云限结构体(scene: _Scene, monkeypatch) -> None:
    """本地轨拒绝（缺能力）：500＋专用 code＋用户中文；工程内部原因只进日志、不上网。

    与「没配」那一格分开咬：`MediaEditNotConfiguredError` 仍是通用 `INTERNAL_ERROR`；
    只有 `MediaEditUnsupportedError` 走 `LIP_SYNC_CLOUD_ONLY`——前端只按这个 code
    显示固定句，任意 500 不许冒充云限。
    """
    _install(
        monkeypatch,
        _FakeOperator(error=MediaEditUnsupportedError("内部拒绝原因不应上屏")),
    )
    response = scene.post_raw(
        LIP_SYNC_ROUTE,
        {"video_path": VIDEO, "audio_path": AUDIO, "filename": "synced-cloud-only"},
    )

    assert response.status_code == 500
    assert response.headers["content-type"] == JSON_CONTENT_TYPE
    assert response.json() == {
        "code": "LIP_SYNC_CLOUD_ONLY",
        "message": "对口型需要云端版本",
    }
    assert "内部拒绝原因不应上屏" not in response.text
    assert "retryable" not in response.json()


# ── 卡 2 · enhance-image ───────────────────────────────────────────────


def test_enhance_image_成功_201_宽高回体(scene: _Scene, monkeypatch) -> None:
    """回体 `{ok,path,width,height}`；`filename` 在本条**可选**（与多数条不同）。"""
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)

    response = scene.post(
        ENHANCE_IMAGE_ROUTE,
        {
            "image_path": IMAGE,
            "filename": "hd",
            "tool_version": "max",
            "multiple": 2,
            "target_width": 1920,
            "target_height": 1080,
            "source_node_id": SOURCE_NODE_ID,
        },
    )

    assert response.status_code == 201
    assert response.json() == {
        "ok": True,
        "path": _rel(scene, "hd.png"),
        "width": PROBED_WIDTH,
        "height": PROBED_HEIGHT,
        # P-53：成功体必须自报「哪些参数真生效／哪些被忽略（带原因）」。
        "applied_params": [],
        "ignored_params": {},
    }
    assert operator.jobs[0].params["tool_version"] == "max"
    assert operator.jobs[0].params["target_width"] == 1920
    # ★ 没给的可选格**不许**带着 `None` 下去：工作流库的 `inject` 对每个键都要找落点，
    # 找不到就抛（不静默丢）⇒ 带 `None` 等于逼每条工作流为每个 DTO 字段声明落点，
    # 而可选格的语义是"**有才带**"。
    assert operator.jobs[0].params["multiple"] == 2
    assert "aspect_ratio" not in operator.jobs[0].params
    assert "placeholder_id" not in operator.jobs[0].params


def test_enhance_image_回体带上真生效与被忽略的参数(scene: _Scene, monkeypatch) -> None:
    """P-53：成功体不只回路径——`applied_params` 与 `ignored_params`（带原因）必须出网。

    Why 这条单独钉：适配器算得再准，只要 `_image_edit` 不把它们塞回体，用户就永远
    看不到「哪些设置没生效」（死参数静默的最后一跳）。
    """
    _install(
        monkeypatch,
        _FakeOperator(
            applied_params=("target_width",),
            ignored_params={"tool_version": "本地轨固定使用 RealESRGAN ×4，画质档位仅云端轨生效"},
        ),
    )
    _install_probe(monkeypatch)

    response = scene.post(
        ENHANCE_IMAGE_ROUTE,
        {"image_path": IMAGE, "filename": "hd", "tool_version": "max"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["applied_params"] == ["target_width"]
    assert body["ignored_params"] == {
        "tool_version": "本地轨固定使用 RealESRGAN ×4，画质档位仅云端轨生效"
    }


def test_enhance_image_值域与类型_400(scene: _Scene, monkeypatch) -> None:
    """`tool_version` 有值域表（`ENHANCE_IMAGE_TOOL_VERSIONS`）、`multiple` 是
    「必须为正数」、`target_width/height` 是「正整数」
    （先报正数那条，再报整数那条）——**报错次序＝校验注册的反序**。"""
    _install(monkeypatch, _FakeOperator())
    bad_version = scene.post(
        ENHANCE_IMAGE_ROUTE, {"image_path": IMAGE, "tool_version": "ultra"}
    )
    assert bad_version.status_code == 400
    assert bad_version.json()["message"] == (
        "tool_version must be one of the following values: standard, professional, max"
    )

    negative = scene.post(ENHANCE_IMAGE_ROUTE, {"image_path": IMAGE, "multiple": -1})
    assert negative.json()["message"] == "multiple must be a positive number"

    fractional = scene.post(
        ENHANCE_IMAGE_ROUTE, {"image_path": IMAGE, "target_width": 1.5}
    )
    assert fractional.json()["message"] == "target_width must be an integer number"

    not_a_number = scene.post(
        ENHANCE_IMAGE_ROUTE, {"image_path": IMAGE, "target_height": "1080"}
    )
    assert not_a_number.json()["message"] == "target_height must be a positive number"

    bad_bool = scene.post(
        ENHANCE_IMAGE_ROUTE, {"image_path": IMAGE, "skip_canvas_node": 1}
    )
    assert bad_bool.json()["message"] == "skip_canvas_node must be a boolean value"


def test_enhance_image_占位卡_建与清(scene: _Scene, monkeypatch) -> None:
    """有 `source_node_id` ⇒ 先建占位卡（`_media_edit_add_placeholder`），
    登记成功 ⇒ 清掉（`_asr_cleanup_placeholder`）。"""
    _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)

    response = scene.post(
        ENHANCE_IMAGE_ROUTE,
        {"image_path": IMAGE, "filename": "hd", "source_node_id": SOURCE_NODE_ID},
    )

    assert response.status_code == 201
    assert _placeholders(scene) == [], "成功之后占位卡该被清掉"


def test_enhance_image_跳过画布节点_不建占位卡(scene: _Scene, monkeypatch) -> None:
    """`skip_canvas_node: true` ⇒ 建占位卡那一跳**不建**占位卡。

    ⚠️ 该开关只**管住占位卡**，不关资产登记 ⇒ 产物节点照旧会建。
    **这一格是缺口，不是"已完成"**。
    """
    _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)

    response = scene.post(
        ENHANCE_IMAGE_ROUTE,
        {
            "image_path": IMAGE,
            "filename": "hd",
            "source_node_id": SOURCE_NODE_ID,
            "skip_canvas_node": True,
        },
    )

    assert response.status_code == 201
    assert _placeholders(scene) == [], "skip_canvas_node 为真 ⇒ 一张占位卡都不该建"
    # 缺口照实钉在此处（不是"期望行为"）：产物节点**照样**建了一个——
    # 该开关没有管住资产登记那一跳。
    assert len(scene.canvas()["nodes"]) == 2


def test_enhance_image_上游失败_500_图片编辑三键(scene: _Scene, monkeypatch) -> None:
    """★ 卡 2–7 的失败体＝`_image_edit` 的**三键**
    `{ok:false,error,user_message}` @500。

    - `error` ＝ `` f"{label} failed: {agentMsg}" ``（label 逐卡不同，本例＝`Image enhance`）；
    - `user_message` ＝ **异常原句本身**（本例＝`上游不认这张图`）。
    """
    _install(
        monkeypatch,
        _FakeOperator(error=MediaEditUpstreamError("上游不认这张图", status_code=502)),
    )
    response = scene.post(ENHANCE_IMAGE_ROUTE, {"image_path": IMAGE, "filename": "x"})
    assert response.status_code == 500
    assert response.json() == {
        "ok": False,
        "error": "Image enhance failed: 上游不认这张图",
        "user_message": "上游不认这张图",
    }


# ── 卡 3 · erase ────────────────────────────────────────────────


def test_erase_image_成功_201(scene: _Scene, monkeypatch) -> None:
    """`image_data_uri` 是**必填**、`resolution` 必填且有值域（1K/2K/4K）。"""
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)

    response = scene.post(
        ERASE_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "bboxes": [{"x1": 10, "y1": 20, "x2": 30, "y2": 40}],
            "resolution": "2K",
            "filename": "erased",
        },
    )

    assert response.status_code == 201
    assert response.json() == {
        "ok": True,
        "path": _rel(scene, "erased.png"),
        "width": PROBED_WIDTH,
        "height": PROBED_HEIGHT,
        "applied_params": [],
        "ignored_params": {},
    }
    job = operator.jobs[0]
    assert job.operation == "erase"
    assert job.inputs[0].data_uri == PNG_DATA_URI
    assert job.params["bboxes"] == [{"x1": 10, "y1": 20, "x2": 30, "y2": 40}]


def test_erase_image_空框_无prompt_500_固定那句(scene: _Scene, monkeypatch) -> None:
    """框的过滤规则：`x1>=x2 || y1>=y2` 的框被滤掉（`_resolve_erase_boxes`），
    滤空且没有提示词 ⇒ 抛 `SeedreamErase requires at least one valid bbox`。

    ★ P-294（2026-11-06）：域内闸只对「无框纯文字」放行（`prompt` 非空）；空 prompt
    仍是这句 500。这句是**抛**（服务层），出网是 500＋**图片编辑三键**——**不是**
    400（别因为"是用户输入的问题"就自作主张改状态码），也**不是**通用句
    （真句原样进体）。
    """
    operator = _install(monkeypatch, _FakeOperator())
    response = scene.post(
        ERASE_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "bboxes": [{"x1": 30, "y1": 40, "x2": 30, "y2": 20}],
            "resolution": "2K",
        },
    )
    assert response.status_code == 500
    assert response.json() == {
        "ok": False,
        "error": "Image erase failed: SeedreamErase requires at least one valid bbox",
        "user_message": "SeedreamErase requires at least one valid bbox",
    }
    assert operator.jobs == [], "一个有效框都没有且没有文字 ⇒ 连执行体都不该碰"


def test_erase_image_无框_有prompt_201_无框参数(scene: _Scene, monkeypatch) -> None:
    """P-294：无框纯文字擦除——`prompt` 非空时放行，作业不带 bboxes/bbox。

    Why 放行：产品默认本地轨是 `flux3_klein_erase`（无框纯指令版），货单不消费
    `bboxes`／`bbox`，只吃 `prompt`（`comfyui-workflows/flux3_klein_erase.manifest.json`）。
    """
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    response = scene.post(
        ERASE_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "prompt": "擦掉画面左侧的行人",
            "resolution": "2K",
            "filename": "erased",
        },
    )

    assert response.status_code == 201, response.text
    job = operator.jobs[0]
    assert job.operation == "erase"
    assert job.params["prompt"] == "擦掉画面左侧的行人"
    assert "bboxes" not in job.params
    assert "bbox" not in job.params


def test_erase_image_千分整数与上限_400(scene: _Scene, monkeypatch) -> None:
    """`NORMALIZED_BBOX_FIELDS` 四格是「千分整数 0–999」；
    `bboxes` 有「至少 1 条、最多 32 条」两条约束。
    ★ 报哪句照校验注册反序：**上限在最前**（`_check_bbox_list`）。"""
    _install(monkeypatch, _FakeOperator())
    too_big = scene.post(
        ERASE_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "bboxes": [{"x1": 1000, "y1": 0, "x2": 5, "y2": 5}],
            "resolution": "2K",
        },
    )
    assert too_big.json()["message"] == "x1 must not be greater than 999"

    negative = scene.post(
        ERASE_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "bboxes": [{"x1": -1, "y1": 0, "x2": 5, "y2": 5}],
            "resolution": "2K",
        },
    )
    assert negative.json()["message"] == "x1 must not be less than 0"

    fractional = scene.post(
        ERASE_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "bboxes": [{"x1": 1.5, "y1": 0, "x2": 5, "y2": 5}],
            "resolution": "2K",
        },
    )
    assert fractional.json()["message"] == "x1 must be an integer number"

    # 空数组：上限那一条**过得了**（0 ≤ 32）⇒ 报的是下限那句。
    # ★ 次序是"两条都报，先报先注册的那条"——校验注册序是
    # 上限 → 下限 → 数组类型。
    empty = scene.post(
        ERASE_ROUTE,
        {"image_data_uri": PNG_DATA_URI, "bboxes": [], "resolution": "2K"},
    )
    assert empty.json()["message"] == "bboxes must contain at least 1 elements"

    too_many = scene.post(
        ERASE_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "bboxes": [{"x1": 0, "y1": 0, "x2": 1, "y2": 1}] * 33,
            "resolution": "2K",
        },
    )
    assert too_many.json()["message"] == "bboxes must contain no more than 32 elements"

    not_an_object = scene.post(
        ERASE_ROUTE,
        {"image_data_uri": PNG_DATA_URI, "bbox": "10,20,30,40", "resolution": "2K"},
    )
    assert not_an_object.json()["message"] == "nested property bbox must be either object or array"


def test_erase_image_必填与值域_400(scene: _Scene, monkeypatch) -> None:
    _install(monkeypatch, _FakeOperator())
    missing_uri = scene.post(ERASE_ROUTE, {"resolution": "2K"})
    assert missing_uri.json()["message"] == "image_data_uri should not be empty"

    missing_resolution = scene.post(ERASE_ROUTE, {"image_data_uri": PNG_DATA_URI})
    assert missing_resolution.json()["message"] == "resolution must be one of the following values: 1K, 2K, 4K"

    wrong_type = scene.post(
        ERASE_ROUTE, {"image_data_uri": 5, "resolution": "2K"}
    )
    assert wrong_type.json()["message"] == "image_data_uri must be a string"


def test_erase_image_单框也能用(scene: _Scene, monkeypatch) -> None:
    """`bboxes` 非空用 `bboxes`，否则单框 `bbox` 也折算成一条——
    **单框那一支要能走通**（不是只有 `bboxes` 才算数）。"""
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    response = scene.post(
        ERASE_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4},
            "resolution": "1K",
            "filename": "one",
        },
    )
    assert response.status_code == 201
    assert operator.jobs[0].params["bbox"] == {"x1": 1, "y1": 2, "x2": 3, "y2": 4}


# ── P-395 · 坏图：源图解码失败不许漏到全局兜底 ─────────────────────────

# `b64("not an image")`——合法 base64、但**不是**任何图片格式的字节。
BAD_IMAGE_DATA_URI = "data:image/png;base64,bm90IGFuIGltYWdl"
IMAGE_UNREADABLE_MESSAGE_EXPECTED = (
    "这张图读不出来（文件可能已损坏、已被移动，或不是支持的图片格式）——"
    "换一张图片，或重新导出后再试。"
)


class _StaticDimensionWorkflow:
    """只被 `_workflow_declares_param` 读 `manifest.params`：让 `run()` 走进读图那一跳。"""

    def __init__(self) -> None:
        from types import SimpleNamespace

        self.manifest = SimpleNamespace(
            params={"width": {"node": "x", "input": "width"}, "height": {"node": "x", "input": "height"}}
        )


class _StaticDimensionLibrary:
    root = "<test-only>"

    def load(self, workflow_id: str) -> _StaticDimensionWorkflow:
        return _StaticDimensionWorkflow()


def test_坏图_源图解不开_回结构化中文而不是裸INTERNAL_ERROR(
    scene: _Scene, monkeypatch, caplog
) -> None:
    """P-395：伪造图片字节 ⇒ `PIL.UnidentifiedImageError` **不许穿到全局兜底**。

    判据（缺一即红）：
    ① 体里有稳定码 `IMAGE_UNREADABLE`（**不是** `INTERNAL_ERROR`）；
    ② 用户面是中文可执行句，不带 PIL 异常名/英文异常名；
    ③ 日志留下 traceback（`exc_info` 非空）。
    """
    import logging

    from canvas.media_editor_local import LocalMediaEditor

    caplog.set_level(logging.ERROR)
    # 真适配器：不注入替身执行体——这一格要的正是真实 `_source_image_size` 的读图路径。
    _install(monkeypatch, LocalMediaEditor(library=_StaticDimensionLibrary()))

    response = scene.post_raw(
        ERASE_ROUTE,
        {
            "image_data_uri": BAD_IMAGE_DATA_URI,
            "bboxes": [{"x1": 1, "y1": 2, "x2": 3, "y2": 4}],
            "resolution": "2K",
            "filename": "bad-image",
        },
    )

    body = response.json()
    assert response.status_code == 500
    # ① 稳定码（当前实现会漏成 INTERNAL_ERROR）
    assert body.get("code") == "IMAGE_UNREADABLE"
    assert "INTERNAL_ERROR" not in str(body)
    # ② 中文可执行句，英文/PIL 异常名不上屏
    assert body.get("user_message") == IMAGE_UNREADABLE_MESSAGE_EXPECTED
    assert "Unidentified" not in str(body)
    assert "cannot identify image file" not in str(body)
    # ③ 本层日志带 traceback
    unreadable_logs = [
        record for record in caplog.records if "源图" in record.getMessage()
    ]
    assert unreadable_logs, "读图失败必须在本层留下日志"
    assert any(record.exc_info is not None for record in unreadable_logs), (
        "日志必须带 traceback（exc_info）"
    )


# ── 卡 4 · redraw ───────────────────────────────────────────────


def test_redraw_成功_201_两路输入各归各的角色(scene: _Scene, monkeypatch) -> None:
    """`mask_data_uri`／`reference_image_data_uri` 可选——
    给了才进作业，且角色各不相同（本地轨按角色绑参数名）。"""
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    response = scene.post(
        REDRAW_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4},
            "mask_data_uri": PNG_DATA_URI,
            "reference_image_data_uri": PNG_DATA_URI,
            "resolution": "2K",
            "prompt": "把天空换成晚霞 <bbox>1 2 3 4</bbox>",
            "filename": "redrawn",
        },
    )
    assert response.status_code == 201
    assert [item.role for item in operator.jobs[0].inputs] == [
        INPUT_ROLE_SOURCE,
        INPUT_ROLE_MASK,
        INPUT_ROLE_REFERENCE,
    ]


def test_redraw_没给可选输入_就不进作业(scene: _Scene, monkeypatch) -> None:
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    response = scene.post(
        REDRAW_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4},
            "resolution": "2K",
            "prompt": "换个背景",
            "filename": "redrawn",
        },
    )
    assert response.status_code == 201
    assert [item.role for item in operator.jobs[0].inputs] == [INPUT_ROLE_SOURCE]


def test_redraw_seedream支_要bbox令牌_否则500(scene: _Scene, monkeypatch) -> None:
    """Seedream 支的 prompt 必须含合法 `<bbox>x1 y1 x2 y2</bbox>`
    令牌，否则抛 `SeedreamRedraw requires a valid <bbox>x1 y1 x2 y2</bbox> token`。

    ★ 这一格**只在 `model == "seedream_5_pro"` 时**才管（nano 支不看 prompt）。
    """
    operator = _install(monkeypatch, _FakeOperator())
    bad = scene.post(
        REDRAW_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4},
            "model": "seedream_5_pro",
            "resolution": "2K",
            "prompt": "没有令牌",
            "filename": "x",
        },
    )
    assert bad.status_code == 500
    # ★ label 随 model 分岔：Seedream 支＝`Image redraw`，
    # nano 支＝`Image redraw`——这一格在下面那条参数化用例里全扫一遍。
    assert bad.json() == {
        "ok": False,
        "error": "Image redraw failed: SeedreamRedraw requires a valid <bbox>x1 y1 x2 y2</bbox> token",
        "user_message": "SeedreamRedraw requires a valid <bbox>x1 y1 x2 y2</bbox> token",
    }

    nano = scene.post(
        REDRAW_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4},
            "model": "nano_banana",
            "resolution": "2K",
            "prompt": "没有令牌",
            "filename": "nano",
        },
    )
    assert nano.status_code == 201, "nano 支不看 prompt 里的令牌"


def test_redraw_bbox必填与模型值域_400(scene: _Scene, monkeypatch) -> None:
    _install(monkeypatch, _FakeOperator())
    missing_bbox = scene.post(
        REDRAW_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "resolution": "2K",
            "prompt": "x",
            "filename": "x",
        },
    )
    assert missing_bbox.status_code == 400
    # 必填的嵌套对象：值为 undefined ⇒ 那几条属性校验**轮不到**，先报嵌套那句
    assert missing_bbox.json()["message"] == "nested property bbox must be either object or array"

    bad_model = scene.post(
        REDRAW_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4},
            "model": "midjourney",
            "resolution": "2K",
            "prompt": "x",
            "filename": "x",
        },
    )
    assert bad_model.json()["message"] == (
        "model must be one of the following values: nano_banana, seedream_5_pro"
    )

    empty_prompt = scene.post(
        REDRAW_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4},
            "resolution": "2K",
            "prompt": "",
            "filename": "x",
        },
    )
    assert empty_prompt.json()["message"] == "prompt should not be empty"


# ── 卡 5 · outpaint ─────────────────────────────────────────────


def test_outpaint_成功_201(scene: _Scene, monkeypatch) -> None:
    """全族**唯一**一条 `aspect_ratio` 必填的（无「可选」闸）。"""
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    response = scene.post(
        OUTPAINT_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "resolution": "4K",
            "aspect_ratio": 1.5,
            "filename": "wide",
        },
    )
    assert response.status_code == 201
    assert response.json()["path"] == _rel(scene, "wide.png")
    assert operator.jobs[0].params["aspect_ratio"] == 1.5


def test_outpaint_比例必填且必须是数_400(scene: _Scene, monkeypatch) -> None:
    _install(monkeypatch, _FakeOperator())
    missing = scene.post(
        OUTPAINT_ROUTE, {"image_data_uri": PNG_DATA_URI, "resolution": "2K"}
    )
    assert missing.json()["message"] == (
        "aspect_ratio must be a number conforming to the specified constraints"
    )
    as_string = scene.post(
        OUTPAINT_ROUTE,
        {"image_data_uri": PNG_DATA_URI, "resolution": "2K", "aspect_ratio": "1.5"},
    )
    assert as_string.json()["message"] == (
        "aspect_ratio must be a number conforming to the specified constraints"
    )


def test_outpaint_prompt_可选_透传进作业参数(scene: _Scene, monkeypatch) -> None:
    """★ P-318 产品补强：`prompt` 是新增的可选字段（字段表 `OUTPAINT_FIELDS`）。

    两处都要咬住：①字段表放行；②服务层真把它塞进 `MediaEditJob.params`，
    且既有两格（`resolution`／`aspect_ratio`）**位置与值都没变**。
    """
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    response = scene.post(
        OUTPAINT_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "resolution": "2K",
            "aspect_ratio": 1.5,
            "filename": "wide-prompt",
            "prompt": "补出天空和远山",
        },
    )

    assert response.status_code == 201
    assert operator.jobs[0].params == {
        "resolution": "2K",
        "aspect_ratio": 1.5,
        "prompt": "补出天空和远山",
    }


def test_outpaint_不带prompt_旧params逐字不变(scene: _Scene, monkeypatch) -> None:
    """旧调用形状不变：不给 `prompt` ⇒ `params` 里一格都不许多。"""
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    response = scene.post(
        OUTPAINT_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "resolution": "2K",
            "aspect_ratio": 1.5,
            "filename": "wide",
        },
    )

    assert response.status_code == 201
    assert operator.jobs[0].params == {"resolution": "2K", "aspect_ratio": 1.5}


def test_outpaint_prompt_非字符串_400(scene: _Scene, monkeypatch) -> None:
    """可选 ≠ 不校验：给了就必须是字符串（可选闸只放行缺席，不放行错型）。"""
    _install(monkeypatch, _FakeOperator())
    response = scene.post(
        OUTPAINT_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "resolution": "2K",
            "aspect_ratio": 1.5,
            "prompt": 5,
        },
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "prompt must be a string",
    }


@pytest.mark.parametrize(
    "prompt",
    ["", "   ", "\t\n　", None],
    ids=["空串", "半角空白", "混合空白", "null"],
)
def test_outpaint_prompt_空白_不报错且不进作业参数(
    scene: _Scene, monkeypatch, prompt: Any
) -> None:
    """空白＝没给（与擦除那条同一口径）：放行、**不写 params**。"""
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    response = scene.post(
        OUTPAINT_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "resolution": "2K",
            "aspect_ratio": 1.5,
            "prompt": prompt,
        },
    )

    assert response.status_code == 201
    assert operator.jobs[0].params == {"resolution": "2K", "aspect_ratio": 1.5}


# ── 卡 6 · move-object ──────────────────────────────────────────


def test_move_object_成功_201_单图加位置描述(scene: _Scene, monkeypatch) -> None:
    """★ 2026-10-19 定稿：`image_paths` **恰 1 条源图** ＋ `prompt` 位置描述。

    两图语义（选区示意图＋干净源图）作废——用户裁定改「文字描述位置＋单图」。
    撤法：`MOVE_OBJECT_IMAGE_COUNT` 改回 2、去掉 `prompt` 字段、前端恢复 blocked
    （见 `web/src/edit/mediaEditOps.ts` 移物那一节）。

    依赖边只记**可持久化**的来源（`data:`／`http` 前缀的滤掉：多 MB base64
    不许进资产行）。
    """
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    response = scene.post(
        MOVE_OBJECT_ROUTE,
        {
            "image_paths": [IMAGE],
            "prompt": "把画面里的红方块移到右上角",
            "resolution": "2K",
            "filename": "moved",
            "source_node_id": SOURCE_NODE_ID,
        },
    )
    assert response.status_code == 201
    job = operator.jobs[0]
    assert [Path(item.path or "").name for item in job.inputs] == ["photo.png"]
    assert job.params == {
        "resolution": "2K",
        "prompt": "把画面里的红方块移到右上角",
    }
    rows = scene.rows("SELECT role, input_index FROM asset_dependencies ORDER BY input_index")
    assert rows == [(ASSET_ROLE_SOURCE, 0)]


def test_move_object_条数与prompt不对_400(scene: _Scene, monkeypatch) -> None:
    """DTO 两道闸：`image_paths` 恰 1 条；`prompt` 必填非空且 ≤500。"""
    _install(monkeypatch, _FakeOperator())
    # 0 条：上限校验过得了（0 ≤ 1）⇒ 报下限那句（次序见上一条用例）。
    zero = scene.post(
        MOVE_OBJECT_ROUTE,
        {"image_paths": [], "prompt": "移动", "resolution": "2K"},
    )
    assert zero.json()["message"] == "image_paths must contain at least 1 elements"
    two = scene.post(
        MOVE_OBJECT_ROUTE,
        {"image_paths": [IMAGE, IMAGE_B], "prompt": "移动", "resolution": "2K"},
    )
    assert two.json()["message"] == "image_paths must contain no more than 1 elements"
    not_strings = scene.post(
        MOVE_OBJECT_ROUTE,
        {"image_paths": [5], "prompt": "移动", "resolution": "2K"},
    )
    assert not_strings.json()["message"] == "each value in image_paths must be a string"

    missing_prompt = scene.post(
        MOVE_OBJECT_ROUTE, {"image_paths": [IMAGE], "resolution": "2K"}
    )
    assert missing_prompt.json()["message"] == "prompt should not be empty"
    empty_prompt = scene.post(
        MOVE_OBJECT_ROUTE,
        {"image_paths": [IMAGE], "prompt": "", "resolution": "2K"},
    )
    assert empty_prompt.json()["message"] == "prompt should not be empty"
    whitespace_prompt = scene.post(
        MOVE_OBJECT_ROUTE,
        {"image_paths": [IMAGE], "prompt": "   ", "resolution": "2K"},
    )
    assert whitespace_prompt.json()["message"] == "prompt should not be empty"
    too_long = scene.post(
        MOVE_OBJECT_ROUTE,
        {"image_paths": [IMAGE], "prompt": "长" * 501, "resolution": "2K"},
    )
    assert too_long.json()["message"] == (
        "prompt must be shorter than or equal to 500 characters"
    )
    # 500 边界放行（上限是 ≤500）——后面会撞到别的格（这里 res=2K、图在盘）⇒ 201。
    _install_probe(monkeypatch)
    boundary = scene.post(
        MOVE_OBJECT_ROUTE,
        {"image_paths": [IMAGE], "prompt": "长" * 500, "resolution": "2K"},
    )
    assert boundary.status_code == 201


# ── E96-Ⅶ-18 · text-edit（图片文字编辑，我方新增）─────────────────────
#
# 口径（用户 2026-11-05 拍板 B 案）：源图（data URI）＋ **可选** bbox ＋ **必填**
# prompt；复用 `_image_edit`（六类 1→1 的落地：成功回源卡、补血缘、失败不覆盖）。
# 蒙版不在路由造——本地适配器从 bbox 造（无框补全图白）。


def _text_edit_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "image_data_uri": PNG_DATA_URI,
        "prompt": "把包装上的英文改成中文",
        "filename": "text-edited",
        "source_node_id": SOURCE_NODE_ID,
    }
    payload.update(overrides)
    return payload


def test_text_edit_有框_成功_201_框与提示词进作业并回源卡(
    scene: _Scene, monkeypatch
) -> None:
    """有框分支：bbox 原样进作业（本地轨转蒙版）；产物填回**同一张**源卡。"""
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    source_asset = scene.vault.get_by_path(IMAGE)
    assert source_asset is not None
    bbox = {"x1": 10, "y1": 20, "x2": 30, "y2": 40}

    response = scene.post(TEXT_EDIT_ROUTE, _text_edit_payload(bbox=bbox))

    assert response.status_code == 201
    job = operator.jobs[0]
    assert job.operation == "text-edit"
    assert [item.role for item in job.inputs] == [INPUT_ROLE_SOURCE]
    assert job.inputs[0].data_uri == PNG_DATA_URI
    assert job.params == {"prompt": "把包装上的英文改成中文", "bbox": bbox}
    # E96-Ⅴ-9：1→1 编辑产物回源卡（同一 node id），血缘从源卡 data.path 补一行。
    canvas = scene.canvas()
    assert [node["id"] for node in canvas["nodes"]] == [SOURCE_NODE_ID]
    filled = canvas["nodes"][0]
    assert filled["assetId"] != source_asset["id"]
    assert filled["data"]["path"] == _rel(scene, "text-edited.png")
    assert canvas["edges"] == []
    assert scene.rows(
        "SELECT d.parent_id, a.path, d.role, d.input_index "
        "FROM asset_dependencies AS d LEFT JOIN assets AS a ON a.id = d.parent_id"
    ) == [(source_asset["id"], IMAGE, ASSET_ROLE_SOURCE, 0)]


def test_text_edit_无框_成功_201_作业里没有bbox(scene: _Scene, monkeypatch) -> None:
    """无框分支：只走整图提示词——**不造假框**（params 里连 `bbox` 键都不出现）。"""
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)

    response = scene.post(TEXT_EDIT_ROUTE, _text_edit_payload())

    assert response.status_code == 201
    job = operator.jobs[0]
    assert job.operation == "text-edit"
    assert job.params == {"prompt": "把包装上的英文改成中文"}
    assert "bbox" not in job.params


def test_text_edit_提示词必填_框可缺省(scene: _Scene, monkeypatch) -> None:
    """DTO 闸：prompt 必填非空（trim 后非空）；bbox 是可选的嵌套对象。"""
    _install(monkeypatch, _FakeOperator())
    missing = scene.post(
        TEXT_EDIT_ROUTE, {"image_data_uri": PNG_DATA_URI, "filename": "x"}
    )
    assert missing.status_code == 400
    assert missing.json()["message"] == "prompt should not be empty"
    for prompt in ("", "   "):
        response = scene.post(
            TEXT_EDIT_ROUTE,
            {"image_data_uri": PNG_DATA_URI, "prompt": prompt, "filename": "x"},
        )
        assert response.status_code == 400
        assert response.json()["message"] == "prompt should not be empty"
    not_string = scene.post(
        TEXT_EDIT_ROUTE,
        {"image_data_uri": PNG_DATA_URI, "prompt": 5, "filename": "x"},
    )
    assert not_string.status_code == 400
    assert not_string.json()["message"] == "prompt must be a string"
    bad_bbox = scene.post(
        TEXT_EDIT_ROUTE,
        _text_edit_payload(bbox={"x1": 0, "y1": 0, "x2": 1000, "y2": 10}),
    )
    assert bad_bbox.status_code == 400
    assert "x2 must not be greater than 999" in bad_bbox.json()["message"]
    unknown = scene.post(TEXT_EDIT_ROUTE, _text_edit_payload(mask_data_uri=PNG_DATA_URI))
    assert unknown.status_code == 400
    assert "mask_data_uri should not exist" in unknown.json()["message"]


def test_text_edit_失败面_仍是图片编辑三键500(scene: _Scene, monkeypatch) -> None:
    """复用 `_image_edit` ⇒ 失败面与六类同形（`{ok,error,user_message}` @500）。"""
    _install(
        monkeypatch,
        _FakeOperator(error=MediaEditUpstreamError("上游不认", status_code=502)),
    )
    response = scene.post(TEXT_EDIT_ROUTE, _text_edit_payload())
    assert response.status_code == 500
    assert response.json() == {
        "ok": False,
        "error": "Text Edit failed: 上游不认",
        "user_message": "上游不认",
    }


# ── 卡 7 · remove-background ───────────────────────────────────────────


def test_remove_background_成功_201_全族最小(scene: _Scene, monkeypatch) -> None:
    """3 键＋单后端＋单产物——**插头的最小样板条**。"""
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    response = scene.post(
        REMOVE_BACKGROUND_ROUTE, {"image_path": IMAGE, "filename": "cutout"}
    )
    assert response.status_code == 201
    assert response.json() == {
        "ok": True,
        "path": _rel(scene, "cutout.png"),
        "width": PROBED_WIDTH,
        "height": PROBED_HEIGHT,
        "applied_params": [],
        "ignored_params": {},
    }
    assert operator.jobs[0].operation == "remove-background"


def test_remove_background_缺键_400(scene: _Scene, monkeypatch) -> None:
    _install(monkeypatch, _FakeOperator())
    response = scene.post(REMOVE_BACKGROUND_ROUTE, {})
    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "image_path should not be empty",
    }


def test_remove_background_域内闸_也走500(scene: _Scene, monkeypatch) -> None:
    """域内闸（服务层抛出的错误）也是**抛 ⇒ 500＋图片编辑三键**，不是 400。

    ★ 卡 7 的 label 与众不同：`Image remove background`。
    """
    _install(monkeypatch, _FakeOperator(error=MediaEditInvalidInputError("域内闸说不行")))
    response = scene.post(REMOVE_BACKGROUND_ROUTE, {"image_path": IMAGE, "filename": "x"})
    assert response.status_code == 500
    assert response.json() == {
        "ok": False,
        "error": "Image remove background failed: 域内闸说不行",
        "user_message": "域内闸说不行",
    }


@pytest.mark.parametrize(
    ("error", "expected_code"),
    [
        (MediaEditPreconditionError.runtime_not_running(), "runtime-not-running"),
        (MediaEditPreconditionError.model_missing("nope.safetensors"), "model-missing"),
        (MediaEditPreconditionError.node_missing("FooBarNode"), "node-missing"),
    ],
)
def test_remove_background_三类前置_503_同一套结构字段(
    scene: _Scene, monkeypatch, error: MediaEditPreconditionError, expected_code: str
) -> None:
    """P-261：运行时未启动／缺模型／缺节点 ⇒ **同一套四键体**（503），不落图片编辑三键。

    ★ 四键＝`{ok:false, code, message, hint}`：前端只认结构字段，不解析自由文本。
    ★ 体里**不许**出现底层异常细节（httpx／URL）；message/hint 由错误对象自带。
    """
    _install(monkeypatch, _FakeOperator(error=error))
    response = scene.post(REMOVE_BACKGROUND_ROUTE, {"image_path": IMAGE, "filename": "x"})

    assert response.status_code == 503
    body = response.json()
    assert set(body) == {"ok", "code", "message", "hint"}
    assert body["ok"] is False
    assert body["code"] == expected_code
    assert body["message"]
    assert body["hint"]
    serialized = json.dumps(body, ensure_ascii=False)
    for leaked in ("httpx", "http://", "https://", "Errno", "COMFYUI_BASE_URL", "Traceback"):
        assert leaked not in serialized


def test_layer_decompose_运行时未启动_503_同一套结构字段(scene: _Scene, monkeypatch) -> None:
    """卡 8 的主失败面是**裸抛**（框架兜底 500）；前置失败这一族走结构化的 503。

    Why 只加这一支、不动其余：只有"本地运行时没启动"这类**新状态**用新体——
    其余失败照旧落框架兜底，不许借机重写。
    """
    _install(
        monkeypatch,
        _FakeOperator(error=MediaEditPreconditionError.runtime_not_running()),
    )
    response = scene.post_raw(
        LAYER_DECOMPOSE_ROUTE,
        {
            "image_path": IMAGE,
            "prompt": "拆图层",
            "filename": "layers",
            "source_node_id": SOURCE_NODE_ID,
        },
    )
    assert response.status_code == 503
    body = response.json()
    assert body["code"] == "runtime-not-running"
    assert body["message"] == "本地运行时未启动或不可达"
    assert "「环境」页" in body["hint"]
    assert "「启动」" in body["hint"]
    assert "COMFYUI_BASE_URL" not in json.dumps(body, ensure_ascii=False)
    assert [node["data"]["status"] for node in _placeholders(scene)] == ["error"], (
        "占位卡仍要在 rethrow 之前被翻成错误态（原 catch 不许删）"
    )


# ── 卡 2–7：失败体逐卡三键（label 各不相同）────────────────────────────


@pytest.mark.parametrize(
    ("route", "payload", "label"),
    [
        (ENHANCE_IMAGE_ROUTE, {"image_path": IMAGE}, "Image enhance"),
        (
            ERASE_ROUTE,
            {
                "image_data_uri": PNG_DATA_URI,
                "bboxes": [{"x1": 1, "y1": 2, "x2": 3, "y2": 4}],
                "resolution": "2K",
            },
            "Image erase",
        ),
        (
            REDRAW_ROUTE,
            {
                "image_data_uri": PNG_DATA_URI,
                "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4},
                "model": "nano_banana",
                "resolution": "2K",
                "prompt": "x",
            },
            "Image redraw",
        ),
        (
            REDRAW_ROUTE,
            {
                "image_data_uri": PNG_DATA_URI,
                "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4},
                "model": "seedream_5_pro",
                "resolution": "2K",
                "prompt": "x <bbox>1 2 3 4</bbox>",
            },
            "Image redraw",
        ),
        (
            OUTPAINT_ROUTE,
            {"image_data_uri": PNG_DATA_URI, "resolution": "2K", "aspect_ratio": 1.0},
            "Image outpaint",
        ),
        (
            MOVE_OBJECT_ROUTE,
            {"image_paths": [IMAGE], "prompt": "移动", "resolution": "2K"},
            "Image move-object",
        ),
        (
            REMOVE_BACKGROUND_ROUTE,
            {"image_path": IMAGE},
            "Image remove background",
        ),
    ],
    ids=["卡2", "卡3", "卡4-nano", "卡4-seedream", "卡5", "卡6", "卡7"],
)
def test_图片编辑六条_失败体逐卡三键标签(scene: _Scene, monkeypatch, route, payload, label) -> None:
    """卡 2–7 失败体＝**同一种三键、逐卡各的 label**。

    ★ 为什么要逐卡扫：`label` 是体里的一格（`error` 的前缀），错一条就有一条的
    前缀对不上——而"三键"这个形状本身，六条**恰好相同**。
    """
    _install(
        monkeypatch,
        _FakeOperator(error=MediaEditUpstreamError("上游不认", status_code=502)),
    )
    response = scene.post(route, payload)
    assert response.status_code == 500
    assert response.json() == {
        "ok": False,
        "error": f"{label} failed: 上游不认",
        "user_message": "上游不认",
    }


def test_图片编辑_跑失败_占位卡翻错态(scene: _Scene, monkeypatch) -> None:
    """★ B3（2026-10-10 夜）：**跑失败那支也要把占位卡翻成失败态**。

    失败路径要做三件事：①把占位卡翻成 `error` 态（`fail_placeholder` 的 patch 键＝
    `status`／`errorMessage`，见 `src/canvas/placeholder_lifecycle.py` 的
    `fail_placeholder`）；②翻错失败只记 warn、不改变出网体；③**照样抛**出三键 500。

    ⇒ 两条判据一起钉：①出网体**一字不变**（上一条用例那种三键）；②盘上那张占位卡
    **不许停在 `generating`**——要进 `error` 态且 `errorMessage` 就是那句错误信息。

    ⚠️ B3 之前的现状：`_image_edit` 的 `_run_media_edit` **裸调无 try**
    ⇒ 清/翻错两扇门都到不了，卡永远 `generating`。
    """
    _install(
        monkeypatch,
        _FakeOperator(
            error=MediaEditNotConfiguredError("本地轨的工作流 'birefnet_remove_bg' 取不到")
        ),
    )

    response = scene.post(
        REMOVE_BACKGROUND_ROUTE,
        {"image_path": IMAGE, "source_node_id": SOURCE_NODE_ID, "filename": "remove-bg-src"},
    )

    # ① 出网体：与成功/其它失败同一套三键（不受补丁影响）。
    assert response.status_code == 500
    assert response.json() == {
        "ok": False,
        "error": "Image remove background failed: 本地轨的工作流 'birefnet_remove_bg' 取不到",
        "user_message": "本地轨的工作流 'birefnet_remove_bg' 取不到",
    }
    # ② 盘上那张占位卡：翻成 error，且带着那句错误信息——**不许停在 generating**。
    placeholders = _placeholders(scene)
    assert [node["data"]["status"] for node in placeholders] == ["error"], (
        "跑失败之后占位卡必须翻成 error 态（failPlaceholder）"
    )
    assert "birefnet_remove_bg" in str(placeholders[0]["data"].get("errorMessage", ""))


# ── 占位卡清扫开关：逐口对齐（裁定 #6②）─────────────────────────────
#
# `add_placeholder` 的 `skip_placeholder_sweep` 是**逐口给的**：
#   - enhance／remove-bg＝`True`（「每一次失败都留着可见」）；
#   - erase／redraw（两条 model 支）／outpaint／move-object／text-edit＝假值（扫旧红卡）；
#   - 卡 8 `layer-decompose` 不走 `_image_edit`，直接传 `skip_placeholder_sweep=True`。
# 值为假 ⇒ `add_placeholder` 建新卡时扫同源同 prompt 的旧红卡
# （`src/canvas/placeholder_lifecycle.py` 的 `find_stale_error_placeholders`）
# ——语义＝**重试不积红卡**；
# 值为真 ⇒ 不扫（「每一次失败都留着可见」）。


@pytest.mark.parametrize(
    ("route", "payload"),
    [
        (
            ERASE_ROUTE,
            {
                "image_data_uri": PNG_DATA_URI,
                "bboxes": [{"x1": 1, "y1": 2, "x2": 3, "y2": 4}],
                "resolution": "2K",
                "source_node_id": SOURCE_NODE_ID,
                "filename": "erase-retry",
            },
        ),
        (
            REDRAW_ROUTE,
            {
                "image_data_uri": PNG_DATA_URI,
                "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4},
                "model": "nano_banana",
                "resolution": "2K",
                "prompt": "重画",
                "source_node_id": SOURCE_NODE_ID,
                "filename": "redraw-retry",
            },
        ),
        (
            OUTPAINT_ROUTE,
            {
                "image_data_uri": PNG_DATA_URI,
                "resolution": "2K",
                "aspect_ratio": 1.0,
                "source_node_id": SOURCE_NODE_ID,
                "filename": "outpaint-retry",
            },
        ),
        (
            MOVE_OBJECT_ROUTE,
            {
                "image_paths": [IMAGE],
                "prompt": "移动",
                "resolution": "2K",
                "source_node_id": SOURCE_NODE_ID,
                "filename": "move-retry",
            },
        ),
    ],
    ids=["卡3-erase", "卡4-redraw", "卡5-outpaint", "卡6-move-object"],
)
def test_擦除一类_失败重试_旧红卡被扫掉(
    scene: _Scene, monkeypatch, route: str, payload: dict
) -> None:
    """卡 3–6：**失败重试不许积红卡**——旧卡（同源同 prompt）建新卡时被扫掉。

    期望值＝这几条传假值（不传）：`add_placeholder` 走 `find_stale_error_placeholders`
    那支（`src/canvas/placeholder_lifecycle.py`），把上一张已失败的卡连同它的
    derivation 边一起删，新卡与清扫**同一次画布写**落盘（`service.replace_canvas`）。

    ⚠️ 钉的是**最终盘面**：重试跑完只剩**一张**占位卡（新的那张，`error` 态），
    第一张的 id 必须从画布上消失——若 `_image_edit` 恒传
    `skip_sweep=True`（裁定 #6② 登记项），重试只会越积越多。
    """
    _install(
        monkeypatch,
        _FakeOperator(error=MediaEditNotConfiguredError("本地轨的工作流取不到")),
    )

    assert scene.post(route, payload).status_code == 500
    first_cards = _placeholders(scene)
    assert [node["data"]["status"] for node in first_cards] == ["error"]
    first_id = first_cards[0]["id"]

    assert scene.post(route, payload).status_code == 500
    placeholders = _placeholders(scene)
    assert [node["data"]["status"] for node in placeholders] == ["error"], (
        "重试之后只该剩新那张占位卡（旧红卡被扫）——这一格不跳扫"
    )
    assert placeholders[0]["id"] != first_id, "旧红卡的 id 必须从画布上消失"


@pytest.mark.parametrize(
    ("route", "payload", "poster"),
    [
        (
            ENHANCE_IMAGE_ROUTE,
            {
                "image_path": IMAGE,
                "source_node_id": SOURCE_NODE_ID,
                "filename": "hd-retry",
            },
            "post",
        ),
        (
            REMOVE_BACKGROUND_ROUTE,
            {
                "image_path": IMAGE,
                "source_node_id": SOURCE_NODE_ID,
                "filename": "cutout-retry",
            },
            "post",
        ),
        (
            LAYER_DECOMPOSE_ROUTE,
            {
                "image_path": IMAGE,
                "prompt": "拆图层",
                "source_node_id": SOURCE_NODE_ID,
                "filename": "layers-retry",
            },
            "post_raw",  # 卡 8 失败面＝裸抛（框架兜底），得用 post_raw 才看得到回体
        ),
    ],
    ids=["卡2-enhance", "卡7-remove-bg", "卡8-layer-decompose"],
)
def test_清扫开关_true_的三口_失败重试_旧红卡留着(
    scene: _Scene, monkeypatch, route: str, payload: dict, poster: str
) -> None:
    """卡 2／卡 7／卡 8：**失败重试旧红卡留着**（每一次失败都可见——有意的设计）。

    期望值＝enhance／remove-bg 传 `True`、卡 8 直传 `skip_placeholder_sweep=True`
    ⇒ 建新卡那一跳不扫旧红卡。

    Why 要这条钉：光把「erase 一类」改对**不够**——改过头（整族都不跳扫）会把
    enhance/remove-bg 的既有行为抹掉。这条对着上一条（清扫口）成对站岗。
    """
    _install(
        monkeypatch,
        _FakeOperator(error=MediaEditNotConfiguredError("本地轨的工作流取不到")),
    )
    send = getattr(scene, poster)

    assert send(route, payload).status_code == 500
    assert send(route, payload).status_code == 500
    placeholders = _placeholders(scene)
    assert [node["data"]["status"] for node in placeholders] == ["error", "error"], (
        "这一格 skipPlaceholderSweep 为 true ⇒ 两次失败各留一张，不许被扫"
    )


# ── 卡 8 · layer-decompose ─────────────────────────────────────────────


def test_layer_decompose_成功_201_多产物加建组(scene: _Scene, monkeypatch) -> None:
    """回体 `{ok, asset_ids, node_ids, group_id}`——
    **全族唯一**一条一次请求 N 个产物 ＋ 多一跳建组。"""
    operator = _install(monkeypatch, _FakeOperator(layers=3))

    response = scene.post(
        LAYER_DECOMPOSE_ROUTE,
        {
            "image_path": IMAGE,
            "prompt": "拆图层",
            "filename": "layers",
            "source_node_id": SOURCE_NODE_ID,
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is True
    assert len(body["asset_ids"]) == 3
    assert len(body["node_ids"]) == 3
    assert body["group_id"], "三个图层要能框成一个组"
    assert operator.jobs[0].output_dir is not None
    assert operator.jobs[0].output_path is None
    assert operator.jobs[0].params["prompt"] == "拆图层"
    # 负向哨兵（E96-Ⅴ-9）：1→N 不收回源卡——源卡的 assetId 仍是原资产，图层另落新卡。
    source_asset = scene.vault.get_by_path(IMAGE)
    assert source_asset is not None
    source_node = next(
        node for node in scene.canvas()["nodes"] if node["id"] == SOURCE_NODE_ID
    )
    assert source_node["assetId"] == source_asset["id"]


def test_layer_decompose_每个产物都登记源图片依赖(scene: _Scene, monkeypatch) -> None:
    """改坏它：N 个图层只入册不写 dependencies，agent 就无法从任一图层追回去源图。"""
    _install(monkeypatch, _FakeOperator(layers=3))

    response = scene.post(
        LAYER_DECOMPOSE_ROUTE,
        {"image_path": IMAGE, "prompt": "拆图层", "source_node_id": SOURCE_NODE_ID},
    )

    assert response.status_code == 201
    rows = scene.rows(
        "SELECT d.child_id, a.path, d.role, d.input_index "
        "FROM asset_dependencies AS d LEFT JOIN assets AS a ON a.id = d.parent_id "
        "ORDER BY d.child_id"
    )
    assert len(rows) == 3
    assert len({row[0] for row in rows}) == 3
    assert all(
        row[1] == IMAGE and row[2] == ASSET_ROLE_SOURCE and row[3] == 0
        for row in rows
    )


def test_layer_decompose_四键与多带键_400(scene: _Scene, monkeypatch) -> None:
    _install(monkeypatch, _FakeOperator())
    missing = scene.post(LAYER_DECOMPOSE_ROUTE, {"prompt": "x"})
    assert missing.json()["message"] == "image_path should not be empty"
    extra = scene.post(
        LAYER_DECOMPOSE_ROUTE, {"image_path": IMAGE, "prompt": "拆图层", "resolution": "2K"}
    )
    assert "resolution" in extra.json()["message"]


def test_layer_decompose_最长边_进作业参数(scene: _Scene, monkeypatch) -> None:
    """★ P-314：`largest_size` 是**可调那条**的真旋钮（640 太小 ⇒ 补画区发虚）。

    判据落点＝执行体收到的作业参数（真到达工作流注入口的那一格），不是只看回体。
    缺省不带 ⇒ 工作流文件现值 640 照旧（下面那条反向用例钉住）。
    """
    operator = _install(monkeypatch, _FakeOperator(layers=2))
    response = scene.post(
        LAYER_DECOMPOSE_ROUTE,
        {
            "image_path": IMAGE,
            "prompt": "拆图层",
            "largest_size": 1024,
            "source_node_id": SOURCE_NODE_ID,
        },
    )
    assert response.status_code == 201
    assert operator.jobs[0].params == {"prompt": "拆图层", "largest_size": 1024}


def test_layer_decompose_最长边_整数值浮点_归一成整数(scene: _Scene, monkeypatch) -> None:
    """`1024.0` 按值判整（`is_integer` 放行）⇒ 往下必须归一成 int，
    否则服务层 `isinstance(value, int)` 会把它当"没给"静默丢掉。"""
    operator = _install(monkeypatch, _FakeOperator(layers=2))
    response = scene.post(
        LAYER_DECOMPOSE_ROUTE, {"image_path": IMAGE, "prompt": "拆图层", "largest_size": 1024.0}
    )
    assert response.status_code == 201
    value = operator.jobs[0].params["largest_size"]
    assert value == 1024
    assert isinstance(value, int) and not isinstance(value, bool)


def test_layer_decompose_不带最长边_作业参数里没有这一格(scene: _Scene, monkeypatch) -> None:
    """反向：不传就不写进作业——交给货单默认（640），不凭空补一个用户没给的值。"""
    operator = _install(monkeypatch, _FakeOperator(layers=2))
    response = scene.post(LAYER_DECOMPOSE_ROUTE, {"image_path": IMAGE, "prompt": "拆图层"})
    assert response.status_code == 201
    assert "largest_size" not in operator.jobs[0].params


@pytest.mark.parametrize("bad", [0, -1, 1.5, "1024", 16385])
def test_layer_decompose_最长边坏值_400(
    scene: _Scene, monkeypatch, bad: object
) -> None:
    _install(monkeypatch, _FakeOperator())
    response = scene.post(
        LAYER_DECOMPOSE_ROUTE, {"image_path": IMAGE, "prompt": "拆图层", "largest_size": bad}
    )
    assert response.status_code == 400
    assert "largest_size" in response.json()["message"]


# ── P-372（2026-10-29）：图层数 ─────────────────────────────────────────
#
# 判据落点同最长边那条：**执行体收到的作业参数**（真到达工作流注入口的那一格），
# 不是只看回体。工作流文件现值 2 ⇒ 不带就不写进作业、不凭空补用户没给的值。


def test_layer_decompose_图层数_进作业参数(scene: _Scene, monkeypatch) -> None:
    operator = _install(monkeypatch, _FakeOperator(layers=3))
    response = scene.post(
        LAYER_DECOMPOSE_ROUTE,
        {
            "image_path": IMAGE,
            "prompt": "拆图层",
            "layers": 3,
            "source_node_id": SOURCE_NODE_ID,
        },
    )
    assert response.status_code == 201
    assert operator.jobs[0].params == {"prompt": "拆图层", "layers": 3}


def test_layer_decompose_不带图层数_作业参数里没有这一格(scene: _Scene, monkeypatch) -> None:
    """反向：不传 ⇒ 交给货单／工作流文件现值（2），作业参数里不许出现这一格。"""
    operator = _install(monkeypatch, _FakeOperator(layers=2))
    response = scene.post(LAYER_DECOMPOSE_ROUTE, {"image_path": IMAGE, "prompt": "拆图层"})
    assert response.status_code == 201
    assert "layers" not in operator.jobs[0].params


def test_layer_decompose_图层数_整数值浮点_归一成整数(scene: _Scene, monkeypatch) -> None:
    """`4.0` 按值判整、算整数 ⇒ 往下必须归一成 int，否则服务层 `isinstance(int)`
    会把它当"没给"静默丢掉（同最长边那条的 Why）。"""
    operator = _install(monkeypatch, _FakeOperator(layers=4))
    response = scene.post(
        LAYER_DECOMPOSE_ROUTE, {"image_path": IMAGE, "prompt": "拆图层", "layers": 4.0}
    )
    assert response.status_code == 201
    value = operator.jobs[0].params["layers"]
    assert value == 4
    assert isinstance(value, int) and not isinstance(value, bool)


@pytest.mark.parametrize(
    ("bad", "fragment"),
    [
        (0, "must not be less than 2"),
        (1, "must not be less than 2"),
        (-1, "must not be less than 2"),
        (1.5, "must be an integer number"),
        ("3", "must be an integer number"),
        (16385, "must not be greater than 16384"),
    ],
)
def test_layer_decompose_图层数坏值_400(
    scene: _Scene, monkeypatch, bad: object, fragment: str
) -> None:
    """坏值判序：整数 → 下限 → 上限（与 `largest_size` 同款、消息逐档对上）。

    消息片段是判据的一部分：只断言"400 且含 layers"的话，**多带键**那条闸也会
    让本测变绿（它同样回一句带 `layers` 的 400）——那就测不到值域校验。
    """
    _install(monkeypatch, _FakeOperator())
    response = scene.post(
        LAYER_DECOMPOSE_ROUTE, {"image_path": IMAGE, "prompt": "拆图层", "layers": bad}
    )
    assert response.status_code == 400
    message = response.json()["message"]
    assert "layers" in message
    assert fragment in message, f"这条坏值的判词不对：{message!r}"


def test_layer_decompose_失败_裸抛落框架兜底_占位卡翻错态(scene: _Scene, monkeypatch) -> None:
    """★ 卡 8 的失败面＝**裸抛**：catch 里 `fail_placeholder` 之后 **rethrow**
    ——出网落**框架兜底**（同卡 1），**不是**图片编辑三键。

    ⚠️ 兜底体形状是结构化 JSON（`{"code":"INTERNAL_ERROR",...}`，
    理由见卡 1 那条的 docstring）。
    这里同时钉住"翻错态那一跳**照样发生**"——裸抛不是把 catch 整段删掉。
    """
    _install(
        monkeypatch,
        _FakeOperator(error=MediaEditUpstreamError("图层拆不动", status_code=502)),
    )
    response = scene.post_raw(
        LAYER_DECOMPOSE_ROUTE,
        {
            "image_path": IMAGE,
            "prompt": "拆图层",
            "filename": "layers",
            "source_node_id": SOURCE_NODE_ID,
        },
    )
    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert [node["data"]["status"] for node in _placeholders(scene)] == ["error"], (
        "占位卡要在 rethrow 之前被翻成错误态"
    )


# ── 全族：多带键与执行体挑选 ───────────────────────────────────────────


def test_多带键_八条都拦(scene: _Scene, monkeypatch) -> None:
    """多带键那一半：**八条各自的白名单**都要拦下不认识的键。"""
    _install(monkeypatch, _FakeOperator())
    cases = [
        (LIP_SYNC_ROUTE, {"video_path": VIDEO, "audio_path": AUDIO, "filename": "x"}),
        (ENHANCE_IMAGE_ROUTE, {"image_path": IMAGE}),
        (ERASE_ROUTE, {"image_data_uri": PNG_DATA_URI, "resolution": "2K"}),
        (
            REDRAW_ROUTE,
            {
                "image_data_uri": PNG_DATA_URI,
                "bbox": {"x1": 1, "y1": 2, "x2": 3, "y2": 4},
                "resolution": "2K",
                "prompt": "x",
            },
        ),
        (
            OUTPAINT_ROUTE,
            {"image_data_uri": PNG_DATA_URI, "resolution": "2K", "aspect_ratio": 1.0},
        ),
        (
            MOVE_OBJECT_ROUTE,
            {"image_paths": [IMAGE], "prompt": "移动", "resolution": "2K"},
        ),
        (REMOVE_BACKGROUND_ROUTE, {"image_path": IMAGE}),
        (LAYER_DECOMPOSE_ROUTE, {"image_path": IMAGE, "prompt": "拆图层"}),
    ]
    for route, payload in cases:
        payload = dict(payload, 没这个键="x")
        response = scene.post(route, payload)
        assert response.status_code == 400, route
        assert "没这个键" in response.json()["message"], route


def test_执行体从选轨口来(scene: _Scene, monkeypatch) -> None:
    """八条都过 `resolve_media_editor()`（**不是**各自 new 一个实现）——
    换成替身之后八条都应改走替身（本用例抽两条验，别把"某一条自己开了口"漏掉）。"""
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    scene.post(REMOVE_BACKGROUND_ROUTE, {"image_path": IMAGE, "filename": "a"})
    scene.post(
        ERASE_ROUTE,
        {
            "image_data_uri": PNG_DATA_URI,
            "bboxes": [{"x1": 1, "y1": 2, "x2": 3, "y2": 4}],
            "resolution": "2K",
            "filename": "b",
        },
    )
    assert [job.operation for job in operator.jobs] == ["remove-background", "erase"]


# ── 请求体上限：读闸 ↔ 挂载表（单一事实源）────────────────────────────
#
# 上限**只有一处定义**：`src/server/app.py` 的 `_body_parser_mounts`。
# 四条 `/api/edit/` 图片编辑路由是 **256MB**；没被任何专用挂载认领的路径，
# 落全局默认 100KB。
#
# 本族读闸（`src/server/routers/media_edit.py` 的 `_read_payload`）**必须读
# 同一张表**——两边各写一个数，下一轮必漂（四条声明 256MB、
# 读闸却按模块自己写的 100KB 收，>100KB 的体在读到域层之前就被 413 挡死）。

# 四条声明值（`_body_parser_mounts` 里登记的上限）。
IMAGE_EDIT_DECLARED_LIMIT_BYTES = 256 * 1024 * 1024
# 全局默认（没有专用挂载的路径落这一档）。
GLOBAL_JSON_DEFAULT_LIMIT_BYTES = 100 * 1024
# 413 的体（`server.app` 的 `_payload_too_large`，头闸与读闸共用一份）。
PAYLOAD_TOO_LARGE_CODE = "PAYLOAD_TOO_LARGE"

# 体量落在**两个数之间**（> 100KB、< 256MB）——这一格原来被 413 挡死。
BETWEEN_LIMITS_PADDING = "A" * 200_000
BIG_IMAGE_DATA_URI = f"data:image/png;base64,{BETWEEN_LIMITS_PADDING}"

# ★ 在挂载表里的四条（`_body_parser_mounts` 同一个 `for` 循环挂的同一条 parser）。
IN_TABLE_ROUTES: tuple[str, ...] = (
    ERASE_ROUTE,
    REDRAW_ROUTE,
    OUTPAINT_ROUTE,
    MOVE_OBJECT_ROUTE,
)

# 本模块**不在**挂载表里的那些条（不命中任何挂载行 ⇒ 落全局默认 100KB）。
OUT_OF_TABLE_ROUTES: tuple[str, ...] = (
    CONCATENATE_ROUTE,
    EMBED_AUDIO_ROUTE,
    EXTRACT_AUDIO_ROUTE,
    ASR_ROUTE,
    ASR_MEDIAKIT_ROUTE,
    ASR_WHISPER_ROUTE,
    LIP_SYNC_ROUTE,
    ENHANCE_IMAGE_ROUTE,
    REMOVE_BACKGROUND_ROUTE,
    LAYER_DECOMPOSE_ROUTE,
)

# 四条各一枪：体 >100KB（**同一个形状**原样保留，只把体撑过那道闸）。
IN_TABLE_BIG_BODY_SHOTS: tuple[tuple[str, dict[str, Any]], ...] = (
    (
        ERASE_ROUTE,
        {"image_data_uri": BIG_IMAGE_DATA_URI, "resolution": "2K"},
    ),
    (
        REDRAW_ROUTE,
        {"image_data_uri": BIG_IMAGE_DATA_URI, "resolution": "2K"},
    ),
    (
        OUTPAINT_ROUTE,
        {
            "image_data_uri": BIG_IMAGE_DATA_URI,
            "resolution": "2K",
            "aspect_ratio": 1.0,
        },
    ),
    (
        MOVE_OBJECT_ROUTE,
        {
            "image_paths": [IMAGE],
            "prompt": "移动",
            "resolution": "2K",
            "source_node_id": BETWEEN_LIMITS_PADDING,
        },
    ),
)


def test_读闸上限一律从挂载表推_本模块不许再写第二份数() -> None:
    """★ 单一事实源：本模块每一条的读闸上限 == `server.app` 那张挂载表的查表值。

    两边各写一个数 ⇒ 下一轮必漂（`media_edit.py` 原来自己写死 `JSON_BODY_LIMIT_BYTES
    = 102_400`，而表里四条 `/api/edit/` 图片编辑路由是 256MB——两头谁也不知道对方改了）。
    判据刻意**不引用实现里的任何常量**：期望值固定在表外——256MB 与 100KB。
    """
    for route in IN_TABLE_ROUTES:
        assert (
            media_edit._payload_limit_bytes(route, JSON_CONTENT_TYPE)
            == IMAGE_EDIT_DECLARED_LIMIT_BYTES
        ), route
        # 本条与头闸同源（不是各查各表）。
        assert media_edit._payload_limit_bytes(
            route, JSON_CONTENT_TYPE
        ) == server_app._effective_parser_limit(route, JSON_CONTENT_TYPE), route
    for route in OUT_OF_TABLE_ROUTES:
        assert (
            media_edit._payload_limit_bytes(route, JSON_CONTENT_TYPE)
            == GLOBAL_JSON_DEFAULT_LIMIT_BYTES
        ), route


@pytest.mark.parametrize(("route", "payload"), IN_TABLE_BIG_BODY_SHOTS)
def test_四条图片编辑_体过100KB_不被413(
    scene: _Scene, monkeypatch, route: str, payload: dict[str, Any]
) -> None:
    """>100KB 的体送到四条图片编辑路由上，**不许**再回 413。

    判据只钉"没被体量闸挡下"这一件事：体既然读进来了，后面 DTO／域层回什么（400／500）
    都是**下一条**的事——两条分开钉，红了才知道漂的是哪一头。
    """
    _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    response = scene.post(route, payload)
    assert response.status_code != 413, route
    assert response.json().get("code") != PAYLOAD_TOO_LARGE_CODE, route


def test_擦除_大图体整份送到域层(scene: _Scene, monkeypatch) -> None:
    """加强那一枪：**整份**体（不是截断的）真读进了内存、走到域层。

    判据＝替身作业里那个 `data_uri` 与送出去的**完全相等**且长度就是那一份
    （`> 100KB` 且 `< 256MB`）——"没 413"还可能是别的闸放行了；这一枪钉的是
    "读进来了、而且一个字节都没少"。
    """
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    response = scene.post(
        ERASE_ROUTE,
        {
            "image_data_uri": BIG_IMAGE_DATA_URI,
            "bboxes": [{"x1": 10, "y1": 20, "x2": 30, "y2": 40}],
            "resolution": "2K",
            "filename": "erased",
        },
    )
    assert response.status_code == 201
    delivered = operator.jobs[0].inputs[0].data_uri
    assert delivered == BIG_IMAGE_DATA_URI
    assert GLOBAL_JSON_DEFAULT_LIMIT_BYTES < len(delivered) < IMAGE_EDIT_DECLARED_LIMIT_BYTES


def test_表外的条_分块超100KB_读闸仍413(scene: _Scene) -> None:
    """闸**没被整个拆掉**：表外那条（`extract-audio`）读闸上限仍是全局默认 100KB。

    ★ 用**分块**送（`content=iter([...])`，不带 `content-length`）：头闸对"缺头"这一格
    按设计放行（`app.py` 的 `_declared_body_size_exceeds_limit`），拦它的必须是**读闸**
    ——这一枪才钉得到读闸自己。判据用**它自己会有的 400**当反证：若闸失效，体读进来后
    回的是 `property extra should not exist` 那句 400，与 413 分得开。
    """
    oversized = json.dumps(
        {"video_path": "media/clip.mp4", "extra": BETWEEN_LIMITS_PADDING}
    ).encode("utf-8")
    with TestClient(scene.app, raise_server_exceptions=False) as client:
        response = client.post(
            EXTRACT_AUDIO_ROUTE,
            content=iter([oversized]),
            headers={"content-type": JSON_CONTENT_TYPE},
        )
    assert response.status_code == 413
    assert response.json() == {"code": PAYLOAD_TOO_LARGE_CODE}


# ── E96-Ⅴ-9：六类 1→1 图片编辑收回源卡（2026-11-04）────────────────────
#
# 口径：擦除／去背景／超分／重绘／扩图／移物 的产物填回**同一张**源卡（同一 node id）；
# 抽音（1→2）／图层拆分（1→N）／拼接（N→1）不走 `_image_edit`，仍落新卡。


def _erase_payload() -> dict[str, Any]:
    return {
        "image_data_uri": PNG_DATA_URI,
        "bboxes": [{"x1": 10, "y1": 20, "x2": 30, "y2": 40}],
        "resolution": "2K",
        "filename": "erased",
        "source_node_id": SOURCE_NODE_ID,
    }


def test_erase_image_原地回填源卡并补血缘(scene: _Scene, monkeypatch) -> None:
    """data URI 那一类：产物填回**同一个 node id**，血缘从源卡 `data.path` 补一行。

    改坏它会红在哪：落新卡 ⇒ 画布上多一张孤卡（这里只剩一张卡的判据就红）；
    不补血缘 ⇒ `asset_dependencies` 一行都没有（源是 data URI，调用方传的依赖是空表）。
    """
    _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    source_asset = scene.vault.get_by_path(IMAGE)
    assert source_asset is not None

    response = scene.post(ERASE_ROUTE, _erase_payload())

    assert response.status_code == 201
    canvas = scene.canvas()
    assert [node["id"] for node in canvas["nodes"]] == [SOURCE_NODE_ID]
    filled = canvas["nodes"][0]
    assert filled["assetId"] != source_asset["id"]
    assert filled["data"]["path"] == _rel(scene, "erased.png")
    assert scene.vault.get(filled["assetId"])["path"] == _rel(scene, "erased.png")
    assert canvas["edges"] == [], "原地回填整块短路，不补派生边"
    assert scene.rows(
        "SELECT d.parent_id, a.path, d.role, d.input_index "
        "FROM asset_dependencies AS d LEFT JOIN assets AS a ON a.id = d.parent_id"
    ) == [(source_asset["id"], IMAGE, ASSET_ROLE_SOURCE, 0)]


def test_remove_background_原地回填源卡_血缘不重复(scene: _Scene, monkeypatch) -> None:
    """走 `image_path` 的那一类：同样原地回填；血缘**只有**调用方那一条，不再补源卡。

    去背景已经带 `{parent_path: image_path, input_index: 0}` ⇒ 若这里再补一条，
    依赖行会变成两条（父子同一路径）——正是"不要重复加"要守的那一格。
    """
    _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    source_asset = scene.vault.get_by_path(IMAGE)
    assert source_asset is not None

    response = scene.post(
        REMOVE_BACKGROUND_ROUTE,
        {"image_path": IMAGE, "filename": "cutout", "source_node_id": SOURCE_NODE_ID},
    )

    assert response.status_code == 201
    canvas = scene.canvas()
    assert [node["id"] for node in canvas["nodes"]] == [SOURCE_NODE_ID]
    filled = canvas["nodes"][0]
    assert filled["data"]["path"] == _rel(scene, "cutout.png")
    assert scene.rows(
        "SELECT d.parent_id, a.path, d.role, d.input_index "
        "FROM asset_dependencies AS d LEFT JOIN assets AS a ON a.id = d.parent_id"
    ) == [(source_asset["id"], IMAGE, ASSET_ROLE_SOURCE, 0)]


def test_erase_image_失败_源卡与登记都不动(scene: _Scene, monkeypatch) -> None:
    """★ 失败安全：编辑跑失败 ⇒ 源卡 `assetId` / `data.path` 不变、不登记、不补血缘。

    失败面照常（三键 500＋占位卡翻 error）——"不覆盖源卡"是这一枪的主角：
    如果实现把回填写在了跑之前，这里会看到源卡被换掉或 data 变了。
    """
    _install(
        monkeypatch,
        _FakeOperator(error=MediaEditUpstreamError("上游不认", status_code=502)),
    )
    before = scene.canvas()["nodes"][0]

    response = scene.post(ERASE_ROUTE, _erase_payload())

    assert response.status_code == 500
    canvas = scene.canvas()
    source = next(node for node in canvas["nodes"] if node["id"] == SOURCE_NODE_ID)
    assert source["assetId"] == before["assetId"]
    assert source["data"] == before["data"]
    # 占位卡照旧翻 error（既有行为），但产物卡一张都不许有。
    assert [node["data"]["status"] for node in _placeholders(scene)] == ["error"]
    assert all(
        node.get("data", {}).get("path") != _rel(scene, "erased.png")
        for node in canvas["nodes"]
    )
    assert scene.vault.get_by_path(_rel(scene, "erased.png")) is None
    assert scene.rows("SELECT parent_id, role, input_index FROM asset_dependencies") == []


def test_erase_image_原地回填_生成身份与尺寸保住_旧资产字段不回流(
    generation_scene: _Scene, monkeypatch
) -> None:
    """★ 填一张**非空**生成卡：身份键与 `size` 必须活着，旧 `name`/`path` 不许回流。

    Why 单独一枪：`build_media_node` 的 replace 支**整块替换 data**。不带
    `node_extra_data` ⇒ `model_id/prompt/params/参考 id/aspectRatio` 全没了，
    这张卡从此不能再生成；错把旧 `name`/`path` 带进去 ⇒ 新卡指回旧图。
    `size_override` 缺位 ⇒ 新资产量不出宽高，`size` 键会被摘掉。
    """
    _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)

    response = generation_scene.post(ERASE_ROUTE, _erase_payload())

    assert response.status_code == 201
    canvas = generation_scene.canvas()
    assert [node["id"] for node in canvas["nodes"]] == [SOURCE_NODE_ID]
    filled = canvas["nodes"][0]
    data = filled["data"]
    assert data["model_id"] == GENERATION_SOURCE_DATA["model_id"]
    assert data["prompt"] == GENERATION_SOURCE_DATA["prompt"]
    assert data["params"] == GENERATION_SOURCE_DATA["params"]
    for key in (
        "referenceImageIds",
        "referenceVideoIds",
        "referenceAudioIds",
        "referenceTextIds",
    ):
        assert data[key] == GENERATION_SOURCE_DATA[key]
    assert data["aspectRatio"] == "16:9"
    # 旧资产三格：name/path 是资产投影，必须换成新资产的值（description 无投影值）。
    assert data["name"] == "erased.png"
    assert data["path"] == _rel(generation_scene, "erased.png")
    assert "description" not in data
    assert filled["size"] == GENERATION_SOURCE_SIZE
