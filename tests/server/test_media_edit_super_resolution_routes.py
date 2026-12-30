"""视频超分两条轨的路由 —— `src/server/routers/media_edit.py`。

两条路由的契约面（入参校验、DTO、失败体）：

| 本侧路由 | 卡 | 入参校验 | DTO | 失败体 |
|---|---|---|---|---|
| `POST /api/edit/super-resolution` | 卡 9 | `video_path`／`resolution`／`filename` 三格必填非空；多带键 400 | `SuperResolutionDto` | in-band 201 ＋ `{ok:false,error}`（**两键**） |
| `POST /api/edit/video-upscale` | 卡 11 | `video_path`／`provider_task_id`／`filename` 三格必填非空；`resolution` 仅收 `2K`、可缺省 | `VideoUpscaleDto` | in-band 201 ＋ `{ok:false,error,error_code,user_message}`（**四键**） |

## ★★ 这个文件守的分水岭：这两条的失败面**不是 500**

同族 8 条「要做」是**全抛 ⇒ 500**（见 `test_media_edit_image_routes.py`）；
这两条是「后置四条」那一族的**前两条**，失败面**全 in-band ⇒ 201 ＋ `{ok:false,…}`**，
且**键数逐处不同**（卡 9＝2／卡 11＝4）。⇒ 拿那 8 条的 500 去套这两条就是抄错了形状。

## 期望值的来源

1. **字段校验的消息序**：同一格同时不满足「非空」与「类型」时先报「非空」——
   两个 DTO 的必填格都按「先非空、后类型」的顺序回消息；本用例据此断言消息里出现
   "缺哪一格"；
2. **不算手算**：执行体一律**替身**（`resolve_media_editor` 被换掉，零真网、零显卡、
   零模型）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.media_asset_record import ASSET_ROLE_SOURCE, MEDIA_EDIT_OUTPUT_SUBDIR
from canvas.media_editor import (
    INPUT_ROLE_SOURCE,
    MEDIA_TYPE_VIDEO,
    MediaEditNotConfiguredError,
    MediaEditResult,
    MediaEditUpstreamError,
    OPERATION_VIDEO_UPSCALE,
    OPERATION_SUPER_RESOLUTION,
)
from canvas.vault import Vault
from server.app import create_app
from server.routers import media_edit
from server.routers.media_edit import (
    VIDEO_UPSCALE_ROUTE,
    INVALID_REQUEST_CODE,
    SUPER_RESOLUTION_2K_LONG_EDGE,
    SUPER_RESOLUTION_DEFAULT_TARGET,
    SUPER_RESOLUTION_ROUTE,
    SUPER_RESOLUTION_SUCCESS_HEIGHT,
    SUPER_RESOLUTION_SUCCESS_SCALE,
    SUPER_RESOLUTION_SUCCESS_WIDTH,
    SUPER_RESOLUTION_TARGET_SHORT_EDGE,
    _super_resolution_target_edges,
    _super_resolution_target_params,
)

JSON_CONTENT_TYPE = "application/json"

SOURCE_NODE_ID = "src-node"
VIDEO = "media/clip.mp4"


# ── 执行体替身（零真网、零显卡）─────────────────────────────────────────


class _FakeOperator:
    """`resolve_media_editor()` 的替身：记下作业、按脚本成或败、把产物**真写进盘**。

    Why 产物要真写：入册那一跳对**盘上不存在的文件**会拒（`file-not-found`），
    那一格就永远测不到。
    """

    name = "fake"

    def __init__(self, *, error: BaseException | None = None, write: bool = True) -> None:
        self.error = error
        self.write = write
        self.jobs: list[Any] = []

    async def run(self, job: Any) -> MediaEditResult:
        self.jobs.append(job)
        if self.error is not None:
            raise self.error
        paths = (str(job.output_path),)
        if self.write:
            target = Path(paths[0])
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"super-resolved-bytes")
        return MediaEditResult(outputs=paths)


def _install(monkeypatch, operator: _FakeOperator) -> _FakeOperator:
    monkeypatch.setattr(media_edit, "resolve_media_editor", lambda *a, **k: operator)
    return operator


# ── ffprobe 替身（路由测试零真探针）───────────────────────────────────


@pytest.fixture(autouse=True)
def _probe_media_returns_zero(monkeypatch) -> None:
    """缺省把源尺寸探针摆成"算不出"（零值）——单测不跑真 ffprobe。

    个别用例再用 `_install_probe()` 覆盖成具体尺寸。零值是 `probe_media` 自己的
    **失败形态**（ffprobe 不在／文件坏／解析不了 ⇒ 它回零值、不抛），所以这条
    缺省同时覆盖"算不出源尺寸"那一支。
    """

    async def _zero(_path: str) -> dict[str, Any]:
        return {"width": 0, "height": 0, "hasAudio": False, "duration": 0.0}

    monkeypatch.setattr(media_edit, "probe_media", _zero)


def _install_probe(monkeypatch, width: Any, height: Any) -> None:
    async def _probe(_path: str) -> dict[str, Any]:
        return {"width": width, "height": height, "hasAudio": False, "duration": 0.0}

    monkeypatch.setattr(media_edit, "probe_media", _probe)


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

    def store(self) -> Any:
        return self.app.state.canvas_service.vault_store

    def canvas(self) -> dict[str, Any]:
        return json.loads((self.workspace / "canvas.json").read_text(encoding="utf-8"))

    def rows(self, sql: str, parameters: tuple[Any, ...] = ()) -> list[Any]:
        return self.store()._connection.execute(sql, parameters).fetchall()


@pytest.fixture
def scene(tmp_path: Path) -> _Scene:
    """真工作区：先开库（`Vault`）→ 摆画布（带一个真源节点）→ 再开 app。

    顺序承重（同 `test_media_edit_image_routes.py` 那份现场约束）：源节点必须带真
    `assetId`，否则冷加载的 node-id 迁移会把它改名。
    """
    workspace = tmp_path / "ws"
    (workspace / "media").mkdir(parents=True)
    (workspace / "media" / "clip.mp4").write_bytes(b"media-bytes")

    vault = Vault(workspace)
    source_row = vault.enroll_asset(str(workspace / "media" / "clip.mp4")).record
    assert source_row is not None

    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            {
                "version": 1,
                "mode": "workflow",
                "nodes": [
                    {
                        "id": SOURCE_NODE_ID,
                        "type": "video",
                        "positions": {"workflow": {"x": 0, "y": 0}},
                        "data": {},
                        "assetId": source_row["id"],
                    }
                ],
                "edges": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    app = create_app(canvas_path)
    app.include_router(media_edit.router)
    return _Scene(workspace, app, vault)


def _rel(scene: _Scene, name: str) -> Path:
    return scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR / name


# ══════════════════════════════════════════════════════════════════════
# 一、本地轨（卡 9 `POST /api/edit/super-resolution`）
# ══════════════════════════════════════════════════════════════════════


def test_本地轨_成功体是两键_且作业落到视频媒体类型(scene: _Scene, monkeypatch) -> None:
    operator = _install(monkeypatch, _FakeOperator())
    response = scene.post(
        SUPER_RESOLUTION_ROUTE,
        {
            "video_path": VIDEO,
            "resolution": "2K",
            "filename": "sr-src-node",
            "source_node_id": SOURCE_NODE_ID,
        },
    )
    assert response.status_code == 201
    body = response.json()
    # ★ 本地轨的成功体**恰两键**（`{ok:true, path}`）——
    # 别拿香蕉族那张四键（`{ok,path,width,height}`）套上来。
    assert set(body) == {"ok", "path"}
    assert body["ok"] is True
    assert body["path"].startswith(f"{MEDIA_EDIT_OUTPUT_SUBDIR}/")

    assert len(operator.jobs) == 1
    job = operator.jobs[0]
    assert job.operation == OPERATION_SUPER_RESOLUTION
    assert job.inputs[0].role == INPUT_ROLE_SOURCE
    assert job.params == {}, (
        "★ 本用例的源尺寸探针缺省回零值（算不出）⇒ 不递 width/height/scale，"
        "工作流自己的安全默认档（576×1024/scale=2，成功枪）原样生效——这是 P-87 的兜底支。"
        "能算出源尺寸时由下面的映射用例钉住。"
    )
    assert job.output_path is not None and job.output_path.endswith(".mp4")


def test_本地轨_产物入册且挂上来源依赖(scene: _Scene, monkeypatch) -> None:
    _install(monkeypatch, _FakeOperator())
    response = scene.post(
        SUPER_RESOLUTION_ROUTE,
        {"video_path": VIDEO, "resolution": "2K", "filename": "sr-src-node"},
    )
    assert response.status_code == 201
    relative = response.json()["path"]
    rows = scene.rows("SELECT path FROM assets WHERE path = ?", (relative,))
    assert rows, "产物必须入册（卡 9 那一跳是 `tryRecordAsset`）"


def test_本地轨_多带一个键就被挡(scene: _Scene, monkeypatch) -> None:
    _install(monkeypatch, _FakeOperator())
    response = scene.post(
        SUPER_RESOLUTION_ROUTE,
        {
            "video_path": VIDEO,
            "resolution": "2K",
            "filename": "sr-x",
            # 云轨那格独有（卡 11 的 DTO）——发到卡 9 这条口上就是多带的键。
            "provider_task_id": "pt-1",
        },
    )
    assert response.status_code == 400
    assert response.json()["code"] == INVALID_REQUEST_CODE


@pytest.mark.parametrize(
    ("payload", "missing"),
    [
        ({"resolution": "2K", "filename": "sr-x"}, "video_path"),
        ({"video_path": VIDEO, "filename": "sr-x"}, "resolution"),
        ({"video_path": VIDEO, "resolution": "2K"}, "filename"),
    ],
)
def test_本地轨_三格必填缺一就挡(scene: _Scene, monkeypatch, payload, missing) -> None:
    _install(monkeypatch, _FakeOperator())
    response = scene.post(SUPER_RESOLUTION_ROUTE, payload)
    assert response.status_code == 400
    assert response.json()["code"] == INVALID_REQUEST_CODE
    assert missing in response.json()["message"]


def test_本地轨_空串也不放行(scene: _Scene, monkeypatch) -> None:
    """`@IsNotEmpty` 挡的是**空串**，不是"键在不在"——空串与缺键同样被挡。"""
    _install(monkeypatch, _FakeOperator())
    response = scene.post(
        SUPER_RESOLUTION_ROUTE,
        {"video_path": "", "resolution": "2K", "filename": "sr-x"},
    )
    assert response.status_code == 400
    assert response.json()["code"] == INVALID_REQUEST_CODE


def test_本地轨_失败是_in_band_两键(scene: _Scene, monkeypatch) -> None:
    """★★ 分水岭：这一条**不抛 500**，是 201 ＋ `{ok:false,error}`（**恰两键**）。

    失败面把原因拼成
    ``Super resolution failed: ${msg}`` 后**整句当回体返回**。
    """
    _install(monkeypatch, _FakeOperator(error=MediaEditUpstreamError("上游回 503")))
    response = scene.post(
        SUPER_RESOLUTION_ROUTE,
        {"video_path": VIDEO, "resolution": "2K", "filename": "sr-x"},
    )
    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"ok", "error"}
    assert body["ok"] is False
    assert body["error"] == "Super resolution failed: 上游回 503"


def test_本地轨_没配也响亮(scene: _Scene, monkeypatch) -> None:
    """本地轨的"没配"（工作流没录／显卡没起）同样走 in-band，**句子里带原因**。"""
    _install(
        monkeypatch,
        _FakeOperator(error=MediaEditNotConfiguredError("工作流库里没有 flashvsr_upscale")),
    )
    response = scene.post(
        SUPER_RESOLUTION_ROUTE,
        {"video_path": VIDEO, "resolution": "2K", "filename": "sr-x"},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is False
    assert "flashvsr_upscale" in body["error"], "缺哪条工作流要说清（不静默失败）"


def test_本地轨_非本族异常也折进_in_band(scene: _Scene, monkeypatch) -> None:
    """★★ 失败面收的是**一切**非 HTTP 异常，不只是本族错误。

    路由 catch 的语义：`HttpException` 照常抛出（由框架回错误体），其余异常
    一律折进 in-band 两键体（`{"ok": false, "error": "Super resolution failed: …"}`）。

    ★ 真机现场逮到的那一格：本地轨的
    `httpx.ConnectError` 没被适配器翻成本族错误（`_call` 只翻 `ComfyUIClientError`
    那一族）⇒ 窄收 `MediaEditError` 会让它漏成 500 `{code:"INTERNAL_ERROR"}`，
    而卡 9 的契约面是 **201 ＋ 两键体**。⇒ 断言一个**裸 `RuntimeError`** 也折进来。
    """
    _install(monkeypatch, _FakeOperator(error=RuntimeError("All connection attempts failed")))
    response = scene.post(
        SUPER_RESOLUTION_ROUTE,
        {"video_path": VIDEO, "resolution": "2K", "filename": "sr-x"},
    )
    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"ok", "error"}
    assert body["error"] == "Super resolution failed: All connection attempts failed"


# ── P-87a：`resolution=1080p` 的路由映射（默认目标；成功枪校准）────────
#
# 配方出处（E 盘，成功枪 12/13）：`E:\H3云端卡备份\测试产物-20261014\12-超分-1080p-复跑\说明.md`
#   - 工作流参数 `576×1024 / scale=2` ⇒ 输出 `1152×2048`；
#   - 源片实体 `768×1376`，峰值显存 29,158 MiB（卡 32,607 MiB），同参复跑输出一致。
# ⇒ 本侧把这四格写成常量，并把 **1152×2048 的像素数**当硬上限（32GB 卡的已验证预算）。
#
# 选档口径（UX 标准：全幅、最接近源比例的 64 倍数对）：
# 工作流的 `width/height` 是**先中心裁切、再放大**的输入尺寸，参数比例与源片不同就会裁边。
# 规则：先筛「达标＋预算内」，在达标候选里取归一化比例误差最小（同误差取面积最大）；
# 1080p 达标只看输出短边≥1080（P-94，长边不强制）；2K 还要长边≥2048。
# 2K 预算内无候选 ⇒ 回 1080p 最佳（不许降到低分辨率误差档）。
# 金值：640×360 ⇒ 1024×576（输出 2048×1152）；360×640 ⇒ 576×1024（输出 1152×2048）；
# 4:3 源（640×480／800×600／320×240）⇒ 768×576（输出 1536×1152）；
# 1920×1200 ⇒ 896×576（输出 1792×1152；候选表见对应用例）。
# 早期实现给 16:9 源 960×576（5:3）、4:3 源 1792×1280（★ 7:5，不是 4:3；
# 相对 4:3 源裁约 4.76%）。


def test_本地轨_默认目标常量是1080p_成功枪常量对齐() -> None:
    """★ 默认目标是 **1080p**（不是 2K）；成功枪那组数字钉死成常量。"""
    assert SUPER_RESOLUTION_DEFAULT_TARGET == "1080p"
    assert (SUPER_RESOLUTION_SUCCESS_WIDTH, SUPER_RESOLUTION_SUCCESS_HEIGHT) == (576, 1024)
    assert SUPER_RESOLUTION_SUCCESS_SCALE == 2
    assert SUPER_RESOLUTION_SUCCESS_WIDTH * SUPER_RESOLUTION_SUCCESS_SCALE == 1152
    assert SUPER_RESOLUTION_SUCCESS_HEIGHT * SUPER_RESOLUTION_SUCCESS_SCALE == 2048


def test_超分目标边_1080p只给短边_2K才带长边() -> None:
    """P-94：1080p 达标只看输出短边 ⇒ 长边回 `None`；2K 才带长边 2048。

    ★ 钉住 `SUPER_RESOLUTION_1080P_LONG_EDGE` 已删除：若有人把 1920 加回来并参与
    门控，本用例红。大小写不敏感；不认识的档仍回 `None`。
    """
    assert _super_resolution_target_edges("1080p") == (
        SUPER_RESOLUTION_TARGET_SHORT_EDGE,
        None,
    )
    assert _super_resolution_target_edges("1080P") == (
        SUPER_RESOLUTION_TARGET_SHORT_EDGE,
        None,
    )
    assert _super_resolution_target_edges("2K") == (
        SUPER_RESOLUTION_TARGET_SHORT_EDGE,
        SUPER_RESOLUTION_2K_LONG_EDGE,
    )
    assert _super_resolution_target_edges("2k") == (
        SUPER_RESOLUTION_TARGET_SHORT_EDGE,
        SUPER_RESOLUTION_2K_LONG_EDGE,
    )
    assert _super_resolution_target_edges("4K") is None
    assert _super_resolution_target_edges(None) is None


def test_超分目标映射_成功枪源尺寸给出成功枪参数() -> None:
    """按源片宽高映射：576×1024 的源 ⇒ 工作流参数仍是 576×1024 / scale=2。

    这正是成功枪那一档（输出 1152×2048），也是 E 盘记录里的"源 576×1024"。
    """
    mapped = _super_resolution_target_params(
        resolution="1080p", source_width=576, source_height=1024
    )
    assert mapped == {
        "width": SUPER_RESOLUTION_SUCCESS_WIDTH,
        "height": SUPER_RESOLUTION_SUCCESS_HEIGHT,
        "scale": SUPER_RESOLUTION_SUCCESS_SCALE,
    }


def test_超分目标映射_大源片按成功枪像素预算封顶() -> None:
    """768×1376（成功枪的源片实体）⇒ 576×1024 / scale=2（输出 1152×2048）。

    比例 24:43 在预算内没有同比例的 64 倍数对；按面积归一化的比例误差（等价于比较
    `|源高/height - 源宽/width|`）最小、且能到 1080p 的档就是 576×1024。
    ★ 不能拿未归一化的 `|w*源高 - h*源宽|` 直接跨档比——那会偏向小尺寸，
    选出 320×576（比例更偏且到不了 1080p）。
    """
    mapped = _super_resolution_target_params(
        resolution="1080p", source_width=768, source_height=1376
    )
    assert mapped == {"width": 576, "height": 1024, "scale": 2}


def test_超分目标映射_横屏源片取最接近源比例的64倍数对() -> None:
    """640×360（16:9）⇒ 1024×576 / scale=2（输出 2048×1152，全幅不裁）。

    按 UX 标准（全幅、最接近源比例的 64 倍数对）：
    预算内能表达 16:9 的 64 倍数对恰好是 1024×576（参数面积＝预算上限 589,824）。
    早期实现给 960×576（5:3）：工作流会先中心裁到 5:3，左右各裁掉一条边。
    """
    mapped = _super_resolution_target_params(
        resolution="1080p", source_width=640, source_height=360
    )
    assert mapped == {"width": 1024, "height": 576, "scale": 2}


def test_超分目标映射_竖屏源片取最接近源比例的64倍数对() -> None:
    """360×640（9:16）⇒ 576×1024 / scale=2（输出 1152×2048，全幅不裁）。

    竖屏 9:16 的同比例 64 倍数对同样是预算上限档；早期实现给 576×960（3:5），会裁边。
    """
    mapped = _super_resolution_target_params(
        resolution="1080p", source_width=360, source_height=640
    )
    assert mapped == {"width": 576, "height": 1024, "scale": 2}


@pytest.mark.parametrize(
    ("source_width", "source_height"),
    [
        (800, 600),
        (320, 240),
        (640, 480),
    ],
)
def test_超分目标映射_4比3源片取768x576全幅(
    source_width: int, source_height: int
) -> None:
    """4:3 源（800×600／320×240／640×480）⇒ 768×576 / scale=2（输出 1536×1152）。

    预算内同比例的 64 倍数对有三档（256×192／512×384／768×576）；前两档输出短边
    384／768 <1080，**不达标**；768×576 输出短边 1152≥1080（P-94 只看短边）且
    比例误差 0 ⇒ 选中。早期实现给 896×640（输出 1792×1280＝**7:5**，不是 4:3），
    相对 4:3 源裁掉约 4.76%。
    """
    mapped = _super_resolution_target_params(
        resolution="1080p", source_width=source_width, source_height=source_height
    )
    assert mapped == {"width": 768, "height": 576, "scale": 2}


def test_超分目标映射_16比10源取达标候选里比例最接近的档() -> None:
    """1920×1200（16:10）⇒ 896×576 / scale=2（输出 1792×1152，短边 1152 达标）。

    达标＋预算内的候选里归一化比例误差（`|w*源高-h*源宽| / (w*h)`）：
      832×576 → 0.2244；896×576 → **0.0595**；960×576 → 0.0833；1024×576 → 0.2083
    ⇒ 取最小者 896×576。同比例的 512×320（输出 1024×640）短边只有 640，不达标。
    ★ 牙：把判据改回"误差优先"会取 512×320，本用例红。
    """
    mapped = _super_resolution_target_params(
        resolution="1080p", source_width=1920, source_height=1200
    )
    assert mapped == {"width": 896, "height": 576, "scale": 2}


def test_超分目标映射_2K无候选时回1080p最佳() -> None:
    """4:3 源 800×600 在 2K（长边≥2048）下预算内无候选 ⇒ 回 1080p 最佳 768×576。

    4:3 的 2K 档要参数长边≥1024、同比例高度 768 ⇒ 面积 786,432 > 预算 589,824；
    按 64 倍数生成的高度候选（704／768／832）全部超预算 ⇒ 2K 无候选。
    ★ 覆盖说明：本输入（800×600）下 `best_1080` 与 `best_ratio` 同值（都是 768×576），
    所以**这一输入**不能单独观测兜底分支；分支的独立牙见下方 1280×1024（5:4）用例。
    """
    mapped = _super_resolution_target_params(
        resolution="2K", source_width=800, source_height=600
    )
    assert mapped == {"width": 768, "height": 576, "scale": 2}


def test_超分目标映射_2K兜底独立可观测_5比4源() -> None:
    """1280×1024（5:4）在 2K 下无预算内候选 ⇒ 回 1080p 最佳 704×576。

    2K 候选只从源比例邻域生成：704×576 输出长边 1408<2048；16:9 的 1024×576
    不在 5:4 的候选邻域 ⇒ `best_2k` 为空。
    1080p 最佳＝704×576（输出 1408×1152，短边 1152 达标）；
    全预算比例最优＝精确 5:4 的 640×512（输出 1280×1024，短边 1024 不达标）。
    ★ 单变异牙：只把兜底的 `best_1080` 改成 `best_ratio` ⇒ 回 640×512，本用例红。
    """
    mapped = _super_resolution_target_params(
        resolution="2K", source_width=1280, source_height=1024
    )
    assert mapped == {"width": 704, "height": 576, "scale": 2}


def test_超分目标映射_2K横屏也落在同比例预算上限() -> None:
    """2K 640×360 也落 1024×576（16:9 的同比例档已是预算上限，2K 长边 2048 恰好满足）。"""
    mapped = _super_resolution_target_params(
        resolution="2K", source_width=640, source_height=360
    )
    assert mapped == {"width": 1024, "height": 576, "scale": 2}


def test_超分目标映射_同误差取面积最大_方形源保768x768() -> None:
    """1024×1024 方形源 ⇒ 768×768 / scale=2（输出 1536×1536，短边 1536 达标）。

    同比例的 64 倍数对都是误差 0、都达标、都在预算内：
      576×576 → 输出 1152×1152，面积 331,776
      640×640 → 输出 1280×1280，面积 409,600
      704×704 → 输出 1408×1408，面积 495,616
      768×768 → 输出 1536×1536，面积 589,824（预算上限）
    ★ tie-break＝**同误差取面积最大** ⇒ 768×768。
    变异牙：把 tie-break 改成"面积最小" ⇒ 回 576×576，本用例红。
    """
    mapped = _super_resolution_target_params(
        resolution="1080p", source_width=1024, source_height=1024
    )
    assert mapped == {"width": 768, "height": 768, "scale": 2}


@pytest.mark.parametrize(
    ("resolution", "source_width", "source_height"),
    [
        (None, 576, 1024),
        ("", 576, 1024),
        ("4K", 576, 1024),
        ("1080p", 0, 0),
        ("1080p", -576, 1024),
        ("1080p", True, 1024),
        ("1080p", float("nan"), 1024),
        ("1080p", float("inf"), 1024),
    ],
)
def test_超分目标映射_算不出或不认识就回空表(
    resolution: Any, source_width: Any, source_height: Any
) -> None:
    """空表 ⇒ 不往作业参数里塞 width/height/scale ⇒ 工作流安全默认档生效。"""
    assert (
        _super_resolution_target_params(
            resolution=resolution,
            source_width=source_width,
            source_height=source_height,
        )
        == {}
    )


def test_超分目标映射_探针给的浮点尺寸也收() -> None:
    """`probe_media` 的宽高是 `parseNumeric` 出来的 float（如 576.0）——不许因此掉兜底。"""
    assert _super_resolution_target_params(
        resolution="1080p", source_width=576.0, source_height=1024.0
    ) == {"width": 576, "height": 1024, "scale": 2}


def test_本地轨_1080p_把映射结果递进作业参数(scene: _Scene, monkeypatch) -> None:
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch, 576, 1024)
    response = scene.post(
        SUPER_RESOLUTION_ROUTE,
        {"video_path": VIDEO, "resolution": "1080p", "filename": "sr-1080p"},
    )
    assert response.status_code == 201
    assert len(operator.jobs) == 1
    assert dict(operator.jobs[0].params) == {
        "width": 576,
        "height": 1024,
        "scale": 2,
    }


def test_本地轨_2K仍是显式选项_但不是默认(scene: _Scene, monkeypatch) -> None:
    """2K 是显式选项、请求被接受，但不是默认：640×360 的两档现在都落 1024×576。

    1080p 的 2048×1152 输出已满足短边≥1080（P-94）；2K 也到预算上限 2048×1152。
    本用例只钉"2K 请求被接受且走同一映射"，不再声称 960×576／1024×576 两档分开。
    """
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch, 640, 360)
    response = scene.post(
        SUPER_RESOLUTION_ROUTE,
        {"video_path": VIDEO, "resolution": "2K", "filename": "sr-2k"},
    )
    assert response.status_code == 201
    assert dict(operator.jobs[0].params) == {
        "width": 1024,
        "height": 576,
        "scale": 2,
    }


def test_本地轨_算不出源尺寸就回工作流默认(scene: _Scene, monkeypatch) -> None:
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch, 0, 0)
    response = scene.post(
        SUPER_RESOLUTION_ROUTE,
        {"video_path": VIDEO, "resolution": "1080p", "filename": "sr-nosize"},
    )
    assert response.status_code == 201
    assert operator.jobs[0].params == {}


def test_本地轨_不认识的resolution就回工作流默认(scene: _Scene, monkeypatch) -> None:
    operator = _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch, 576, 1024)
    response = scene.post(
        SUPER_RESOLUTION_ROUTE,
        {"video_path": VIDEO, "resolution": "4K", "filename": "sr-4k"},
    )
    assert response.status_code == 201
    assert operator.jobs[0].params == {}


async def test_本地轨_无resolution_不猜参数(scene: _Scene, monkeypatch) -> None:
    """服务层直接调用（DTO 之外）没有 resolution ⇒ 一个尺寸参数都不递。"""
    operator = _install(monkeypatch, _FakeOperator())
    await media_edit.super_resolution(
        scene.app.state.canvas_service,
        video_path=VIDEO,
        filename="sr-none",
        source_node_id=None,
    )
    assert operator.jobs[0].params == {}


# ══════════════════════════════════════════════════════════════════════
# 二、云轨（卡 11 `POST /api/edit/video-upscale`）
# ══════════════════════════════════════════════════════════════════════


def test_云轨_五格体逐格照_DTO(scene: _Scene, monkeypatch) -> None:
    """五格全给 ⇒ 不因"多带键"被挡（`provider_task_id` 是本口**独有的必填格**）。"""
    _install(monkeypatch, _FakeOperator())
    response = scene.post(
        VIDEO_UPSCALE_ROUTE,
        {
            "video_path": VIDEO,
            "provider_task_id": "pt-abc",
            "resolution": "2K",
            "filename": "sr-src-node",
            "source_node_id": SOURCE_NODE_ID,
        },
    )
    assert response.status_code == 201


def test_云轨_provider_task_id_必填非空(scene: _Scene, monkeypatch) -> None:
    _install(monkeypatch, _FakeOperator())
    for payload in (
        {"video_path": VIDEO, "resolution": "2K", "filename": "sr-x"},
        {"video_path": VIDEO, "provider_task_id": "", "resolution": "2K", "filename": "sr-x"},
    ):
        response = scene.post(VIDEO_UPSCALE_ROUTE, payload)
        assert response.status_code == 400
        assert response.json()["code"] == INVALID_REQUEST_CODE
        assert "provider_task_id" in response.json()["message"]


def test_云轨_resolution_取值域恰一枚(scene: _Scene, monkeypatch) -> None:
    """`@IsIn(["2K"])`——别串（含 `4K`）在这一格被挡；**不给**也放行（`@IsOptional`）。"""
    _install(monkeypatch, _FakeOperator())
    bad = scene.post(
        VIDEO_UPSCALE_ROUTE,
        {
            "video_path": VIDEO,
            "provider_task_id": "pt-abc",
            "resolution": "4K",
            "filename": "sr-x",
        },
    )
    assert bad.status_code == 400
    assert "resolution" in bad.json()["message"]
    # 不给那一格 ⇒ 可选格放行（`@IsOptional`），请求以 201 通过
    ok = scene.post(
        VIDEO_UPSCALE_ROUTE,
        {"video_path": VIDEO, "provider_task_id": "pt-abc", "filename": "sr-x"},
    )
    assert ok.status_code == 201


def test_云轨_没配凭据_响亮拒绝(scene: _Scene, monkeypatch) -> None:
    """★★ 与 asr 云轨同一判据：**缺 key ⇒ 响亮拒绝**，错误格写清改哪个变量。

    失败体是**四键**（201 也照回）：
    `{ok:false, error, error_code:"backend_error", user_message}`，`error` 前缀固定为
    ``Video upscale failed: ${agentMsg}``。
    """
    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
    monkeypatch.delenv("MINIMAX_CLOUD_BASE_URL", raising=False)
    # ★ 就算把选轨口拨到本地轨，这一条也不许悄悄落到本地——它打的就是云轨那一条路由。
    monkeypatch.setenv("MEDIA_EDIT_PROVIDER", "local")
    response = scene.post(
        VIDEO_UPSCALE_ROUTE,
        {"video_path": VIDEO, "provider_task_id": "pt-abc", "filename": "sr-x"},
    )
    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"ok", "error", "error_code", "user_message"}
    assert body["ok"] is False
    assert body["error_code"] == "backend_error"
    assert body["error"].startswith("Video upscale failed: ")
    assert "MINIMAX_API_KEY" in body["user_message"], "句子要说清改哪个变量（能照着做）"
    # 一个假产物都不许回（不假装跑过）
    assert not list((scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR).glob("*"))


def test_云轨_不并进本地轨的作业队列(scene: _Scene, monkeypatch) -> None:
    """云轨那一条**不许**落到本地轨替身上（选轨口是按路由定的，不是按 env 定的）。

    替身**按轨分岔**：`local` 给假执行体、其余走真函数——这样"这一发到底找的是哪条轨"
    才真被量出来（朴素的"全局换掉"会把两种情形抹平）。
    """
    import os

    local_operator = _FakeOperator()
    real_resolver = media_edit.resolve_media_editor

    def track_aware(provider: Any = None) -> Any:
        track = provider if provider is not None else os.environ.get("MEDIA_EDIT_PROVIDER", "")
        return local_operator if track == "local" else real_resolver(provider)

    monkeypatch.setattr(media_edit, "resolve_media_editor", track_aware)
    monkeypatch.setenv("MEDIA_EDIT_PROVIDER", "local")
    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
    monkeypatch.delenv("MINIMAX_CLOUD_BASE_URL", raising=False)
    response = scene.post(
        VIDEO_UPSCALE_ROUTE,
        {"video_path": VIDEO, "provider_task_id": "pt-abc", "filename": "sr-x"},
    )
    assert local_operator.jobs == [], "云轨那条路由**不许**悄悄换到本地轨（静默换后端）"
    # 结果仍是云轨那一句响亮拒绝（不是本地轨的产物）
    assert response.json()["ok"] is False
    assert response.json()["error"].startswith("Video upscale failed: ")


def test_两条口都登记在_VALID_OPERATIONS_里(scene: _Scene) -> None:
    """后置那两条**已经进 IMPLEMENTED**（不改这一格，`require_runnable_operation` 当场拒）。

    本用例不碰 app，直接把判据拿来看——它服务的是"路由能落地"这件事的前提。
    """
    from canvas.media_editor import (
        IMPLEMENTED_OPERATIONS,
        DEFERRED_OPERATIONS,
        require_runnable_operation,
    )

    for operation in (OPERATION_SUPER_RESOLUTION, OPERATION_VIDEO_UPSCALE):
        assert operation in IMPLEMENTED_OPERATIONS
        assert operation not in DEFERRED_OPERATIONS
        spec = require_runnable_operation(operation)
        assert spec.media_type == MEDIA_TYPE_VIDEO
