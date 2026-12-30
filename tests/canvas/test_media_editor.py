"""图片编辑／超分族的「选轨」缝（`src/canvas/media_editor.py`）——本仓自定的执行体选择层。

## 这个文件管什么

一个接口后面挂两种后端：**官方 API**（云轨）与**开源模型**（显卡 ＋ ComfyUI，本地轨）。
两种后端的差异收敛在**执行体**这一层，用一条共用的缝选择：

| 层 | 归谁 | 本文件管不管 |
|---|---|---|
| 路由 / DTO / 回体 / 状态码 / 错误面 | `src/server/routers/media_edit.py` | 不管 |
| 挑哪条轨去执行 | `src/canvas/media_editor.py`（本文件） | 管 |

## 判据（每条都要能指到源码行）

1. 轨名与默认值：`MEDIA_EDIT_PROVIDER`；未知值**响亮失败**，不静默回落
   （静默回落会让"我配错了"表现成"我配的那条没生效"）。
2. 12 条操作**全在操作表里**：10 条「要做」＋ 2 条「后置」（后置的**只留位置**——
   插头覆盖、路由不建）。视频超分的两条已建路由，归入「要做」，
   见 `test_十一条要做_逐字`。
3. 入参两种承载形态：**文件路径**与 **base64 data URI**（ASR／TTS 两条只吃路径）。
4. 落点两种形态：单产物（`output_path`）与多产物（`output_dir`，多产物回 `asset_ids[]`）。
5. 本节只测**缝本身**（形状／闸／操作表／解码件）；两个适配器各自另有测试文件。
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from canvas.media_editor import (
    DEFAULT_TRACK,
    DEFERRED_OPERATIONS,
    ENV_MEDIA_EDIT_PROVIDER,
    IMPLEMENTED_OPERATIONS,
    INPUT_ROLE_AUDIO,
    INPUT_ROLE_MASK,
    INPUT_ROLE_REFERENCE,
    INPUT_ROLE_SOURCE,
    MEDIA_TYPE_EXTENSIONS,
    MEDIA_TYPE_IMAGE,
    MEDIA_TYPE_VIDEO,
    OPERATION_ENHANCE_IMAGE,
    OPERATION_ERASE,
    OPERATION_ERASE_SUBTITLE_MEDIAKIT,
    OPERATION_VIDEO_UPSCALE,
    OPERATION_LAYER_DECOMPOSE,
    OPERATION_LIP_SYNC,
    OPERATION_MOVE_OBJECT,
    OPERATION_OUTPAINT,
    OPERATION_REDRAW,
    OPERATION_REMOVE_BACKGROUND,
    OPERATION_SUPER_RESOLUTION,
    OPERATION_TEXT_EDIT,
    OPERATION_ENHANCE_VIDEO_MEDIAKIT,
    TRACK_CLOUD,
    TRACK_LOCAL,
    VALID_INPUT_ROLES,
    VALID_OPERATIONS,
    VALID_TRACKS,
    MediaEditError,
    MediaEditInvalidInputError,
    MediaEditJob,
    MediaEditNotConfiguredError,
    MediaEditResult,
    MediaEditUnsupportedError,
    MediaEditUpstreamError,
    MediaInput,
    allocate_output_path,
    decode_data_uri,
    operation_spec,
    resolve_media_editor,
)

PNG_DATA_URI = "data:image/png;base64," + base64.b64encode(b"png-bytes").decode("ascii")


def _job(**overrides) -> MediaEditJob:
    fields = {
        "operation": OPERATION_REMOVE_BACKGROUND,
        "inputs": (MediaInput(role=INPUT_ROLE_SOURCE, path="C:/ws/media/a.png"),),
        "output_path": "C:/ws/output_files/media_edit/a.png",
    }
    fields.update(overrides)
    return MediaEditJob(**fields)


# ── 选轨口 ──────────────────────────────────────────────────────────────


def test_轨名与默认值_逐字() -> None:
    """轨名是**对外契约**（env 值、日志、对外输出都写它），必须完全一致，否则就是两套口径。"""
    assert ENV_MEDIA_EDIT_PROVIDER == "MEDIA_EDIT_PROVIDER"
    assert TRACK_CLOUD == "cloud"
    assert TRACK_LOCAL == "local"
    assert DEFAULT_TRACK == TRACK_LOCAL
    assert VALID_TRACKS == (TRACK_LOCAL, TRACK_CLOUD)


def test_默认轨是本地(monkeypatch: pytest.MonkeyPatch) -> None:
    """没配 `MEDIA_EDIT_PROVIDER` ⇒ 本地轨。

    Why 默认本地：本树**不带云凭据**（云轨未配置时必失败），
    而本地轨在本机能真跑。
    """
    monkeypatch.delenv(ENV_MEDIA_EDIT_PROVIDER, raising=False)
    assert resolve_media_editor().name == TRACK_LOCAL


def test_选到云轨与本地轨(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MEDIA_EDIT_PROVIDER, TRACK_CLOUD)
    assert resolve_media_editor().name == TRACK_CLOUD
    monkeypatch.setenv(ENV_MEDIA_EDIT_PROVIDER, TRACK_LOCAL)
    assert resolve_media_editor().name == TRACK_LOCAL


def test_大小写与两端空白按同一个值收(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MEDIA_EDIT_PROVIDER, "  Cloud  ")
    assert resolve_media_editor().name == TRACK_CLOUD


def test_未知轨名_响亮失败(monkeypatch: pytest.MonkeyPatch) -> None:
    """未知值**不许**悄悄回落到默认轨：那句话要带上"配的是什么、能配什么"。"""
    monkeypatch.setenv(ENV_MEDIA_EDIT_PROVIDER, "comfyui")
    with pytest.raises(MediaEditNotConfiguredError) as raised:
        resolve_media_editor()
    message = str(raised.value)
    assert "comfyui" in message
    assert ENV_MEDIA_EDIT_PROVIDER in message
    assert TRACK_CLOUD in message and TRACK_LOCAL in message


def test_显式参数盖过env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MEDIA_EDIT_PROVIDER, TRACK_CLOUD)
    assert resolve_media_editor(TRACK_LOCAL).name == TRACK_LOCAL


def test_两个实现都满足接口() -> None:
    """实例面：`name` 是字符串、`run` 可调用（`Protocol` 是静态的，这里是运行面）。"""
    for name in (TRACK_CLOUD, TRACK_LOCAL):
        editor = resolve_media_editor(name)
        assert isinstance(editor.name, str)
        assert callable(editor.run)


# ── 操作表：11 条要做 ＋ 2 条后置 ──────────────────────────────────────


def test_十一条要做_逐字() -> None:
    """11 条「要做」的路由 slug（它们就是 `POST /api/edit/<slug>` 的尾段）。

    视频超分入口是双轨双路由（API ＋ 自己的卡）：`super-resolution` 与
    `video-upscale` 两条都建了路由，落点在
    `src/server/routers/media_edit.py` 尾部那两条口。

    ★ E96-Ⅶ-18：第 11 条 `text-edit`（图片文字编辑）与 `move-object` 同族——
    单图 ＋ 可选框 ＋ 提示词，绑 `qwen_image_edit`。
    """
    assert IMPLEMENTED_OPERATIONS == (
        "lip-sync",
        "enhance-image",
        "erase",
        "redraw",
        "outpaint",
        "move-object",
        "text-edit",
        "remove-background",
        "layer-decompose",
        "super-resolution",
        "video-upscale",
    )


def test_两条后置_逐字且与要做不重叠() -> None:
    """2 条「后置」：**插头要覆盖、路由暂不建**（12 条操作名单里的最后两条；
    `super-resolution`／`video-upscale` 已归入「要做」，见上一条）。
    """
    assert DEFERRED_OPERATIONS == (
        "enhance-video-mediakit",
        "erase-subtitle-mediakit",
    )
    assert set(IMPLEMENTED_OPERATIONS).isdisjoint(DEFERRED_OPERATIONS)
    assert VALID_OPERATIONS == IMPLEMENTED_OPERATIONS + DEFERRED_OPERATIONS


def test_登记表逐条_输入角色与媒体类型() -> None:
    """每条操作的输入角色**有序**（顺序即上传/落位顺序），逐条对照各操作的输入形状。

    `lip-sync` 是全族**唯一**带 `audio` 角色的一条。
    """
    assert operation_spec(OPERATION_LIP_SYNC).inputs == (
        INPUT_ROLE_SOURCE,
        INPUT_ROLE_AUDIO,
    )
    assert operation_spec(OPERATION_LIP_SYNC).media_type == MEDIA_TYPE_VIDEO
    # 移物是「单图＋位置描述」⇒ 输入角色恰一条 `source`
    # （与 `OPERATION_SPECS` 的定义一致）。
    assert operation_spec(OPERATION_MOVE_OBJECT).inputs == (INPUT_ROLE_SOURCE,)
    assert operation_spec(OPERATION_MOVE_OBJECT).media_type == MEDIA_TYPE_IMAGE
    assert operation_spec(OPERATION_MOVE_OBJECT).local_workflow == "qwen_image_edit"
    for operation in IMPLEMENTED_OPERATIONS:
        spec = operation_spec(operation)
        assert spec.deferred is False
        assert spec.inputs, f"{operation} 一个输入角色都没有"
        assert all(role in VALID_INPUT_ROLES for role in spec.inputs)
        assert spec.media_type in MEDIA_TYPE_EXTENSIONS


def test_后置两条_插头覆盖但未接后端() -> None:
    """后置两条在操作表里**有位置**（插头覆盖），但 `deferred` 为真。

    另两条（视频超分）已建路由，归入 `IMPLEMENTED_OPERATIONS`。
    """
    for operation in DEFERRED_OPERATIONS:
        spec = operation_spec(operation)
        assert spec.deferred is True
        assert spec.local_workflow is not None, "覆盖＝给得出明天要录的那条工作流名"


def test_未知操作_响亮失败() -> None:
    with pytest.raises(MediaEditUnsupportedError) as raised:
        operation_spec("no-such-op")
    assert "no-such-op" in str(raised.value)


def test_本地工作流名_逐条给得出且允许共用() -> None:
    """★ 操作表里每条操作都要给得出本地工作流名；**允许共用**（#35）。

    共用是**有意的**，不是配置漂移：重绘与移物两个绑定钉在这里（#35），
    防止一边改了另一边没改。

    653P 图像线：重绘走 `flux3_klein_redraw`（无框纯指令版）；移物仍走
    `qwen_image_edit`。允许共用的约定本身不变（#35）。

    本用例只钉**约定**（谁是谁），不钉"文件在不在"——那件事由本地适配器的
    "没录就响亮失败"那条用例管（FLUX3 默认映射的真工作流由
    `test_media_editor_local.py` 的 653P 那组用例跑通）。
    """
    assert operation_spec(OPERATION_LIP_SYNC).local_workflow == "h3_lipsync"
    names = {operation_spec(op).local_workflow for op in VALID_OPERATIONS}
    assert None not in names, "12 条都要给得出目标工作流名（后置的也一样）"
    # 653P：重绘默认走 FLUX3 无框纯指令版；移物仍是 Qwen-Image-Edit。
    assert operation_spec(OPERATION_REDRAW).local_workflow == "flux3_klein_redraw"
    assert operation_spec(OPERATION_MOVE_OBJECT).local_workflow == "qwen_image_edit"


def test_E96七18_文字编辑_绑qwen且不动重绘绑定() -> None:
    """E96-Ⅶ-18：新口 `text-edit` 与移物同族，**重绘绑定保持不变**。

    新增口最容易顺手把重绘也改回 `qwen_image_edit`；重绘由 FLUX3 承担图像功能，
    所以两格必须在同一处一起看——新口绑 `qwen_image_edit`，旧口仍是
    `flux3_klein_redraw`。
    """
    spec = operation_spec(OPERATION_TEXT_EDIT)
    assert spec.media_type == MEDIA_TYPE_IMAGE
    assert spec.local_workflow == "qwen_image_edit"
    assert spec.deferred is False
    # 输入角色：源图 ＋ 蒙版（蒙版由适配器从 bbox 造／无框时补全图白）。
    assert spec.inputs == (INPUT_ROLE_SOURCE, INPUT_ROLE_MASK)
    # ★ 重绘绑定不变：仍走 FLUX3。
    assert operation_spec(OPERATION_REDRAW).local_workflow == "flux3_klein_redraw"


def test_653P_图像线默认映射_三条flux3_扩图SDXL() -> None:
    """653P：图像操作的默认本地轨（#35）。

    四条里三条在 FLUX3：重绘 `flux3_klein_redraw`、擦除 `flux3_klein_erase`、
    去背景 `flux3_klein_remove_bg`；扩图按求稳选择走 SDXL 1.0 Inpainting
    （`sdxl_inpaint_outpaint`），旧 `flux3_klein_outpaint` 保留作回退（选路缝可覆盖）。

    判据出处＝`src/canvas/media_editor.py` 的 `OPERATION_SPECS`：四条图像操作各自的
    `local_workflow` 行。

    改坏了怎么红：谁把某条默认映射切回旧工作流（或改错 id）而没同步这条钉子，
    这里当场对不上——切默认要有证据，不该静默漂移。
    """
    assert operation_spec(OPERATION_REDRAW).local_workflow == "flux3_klein_redraw"
    assert operation_spec(OPERATION_OUTPAINT).local_workflow == "sdxl_inpaint_outpaint"
    assert operation_spec(OPERATION_ERASE).local_workflow == "flux3_klein_erase"
    assert operation_spec(OPERATION_REMOVE_BACKGROUND).local_workflow == "flux3_klein_remove_bg"


def test_媒体类型到扩展名() -> None:
    assert MEDIA_TYPE_EXTENSIONS[MEDIA_TYPE_IMAGE] == ".png"
    assert MEDIA_TYPE_EXTENSIONS[MEDIA_TYPE_VIDEO] == ".mp4"


# ── 数据形状的闸 ────────────────────────────────────────────────────────


def test_输入_两种承载形态() -> None:
    """路径与 data URI **恰有其一**：两种承载形态都支持，但一条输入只能给一种。"""
    by_path = MediaInput(role=INPUT_ROLE_SOURCE, path="C:/ws/a.png")
    assert by_path.path == "C:/ws/a.png"
    assert by_path.data_uri is None

    by_uri = MediaInput(role=INPUT_ROLE_SOURCE, data_uri=PNG_DATA_URI)
    assert by_uri.data_uri == PNG_DATA_URI
    assert by_uri.path is None


def test_输入_两个都给或都不给_构造期拒() -> None:
    """★ 两个都不给＝这条输入**没有内容**；两个都给＝**没有规则**说谁赢。

    两种都不许静默挑一个（不许快乐路径）。
    """
    with pytest.raises(ValueError):
        MediaInput(role=INPUT_ROLE_SOURCE)
    with pytest.raises(ValueError):
        MediaInput(role=INPUT_ROLE_SOURCE, path="C:/ws/a.png", data_uri=PNG_DATA_URI)
    with pytest.raises(ValueError):
        MediaInput(role=INPUT_ROLE_SOURCE, path="")
    with pytest.raises(ValueError):
        MediaInput(role="no-such-role", path="C:/ws/a.png")


def test_作业_落点两种形态_恰有其一() -> None:
    """单产物 ⇒ `output_path`；多产物（`layer-decompose`）⇒ `output_dir`。"""
    single = _job()
    assert single.output_path is not None and single.output_dir is None

    multi = MediaEditJob(
        operation=OPERATION_LAYER_DECOMPOSE,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path="C:/ws/a.png"),),
        output_dir="C:/ws/output_files/media_edit",
    )
    assert multi.output_dir is not None and multi.output_path is None

    with pytest.raises(ValueError):
        MediaEditJob(
            operation=OPERATION_LAYER_DECOMPOSE,
            inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path="C:/ws/a.png"),),
        )
    with pytest.raises(ValueError):
        _job(output_dir="C:/ws/output_files/media_edit")


def test_作业_未知操作与空输入_构造期拒() -> None:
    with pytest.raises(ValueError):
        _job(operation="no-such-op")
    with pytest.raises(ValueError):
        _job(inputs=())


def test_作业_缺省参数是空表() -> None:
    assert dict(_job().params) == {}


def test_回体_至少一个产物() -> None:
    assert MediaEditResult(outputs=("C:/ws/a.png",)).outputs == ("C:/ws/a.png",)
    with pytest.raises(ValueError):
        MediaEditResult(outputs=())


def test_回体_生效与被忽略的参数_两格默认空_原因不许空白() -> None:
    """P-53：成功体要说真话——`applied_params` / `ignored_params` 各一格。

    缺省是空（老适配器不用改），但**原因不能空白**：它要直接上屏给用户看。
    """
    plain = MediaEditResult(outputs=("C:/ws/a.png",))
    assert plain.applied_params == ()
    assert dict(plain.ignored_params) == {}

    filled = MediaEditResult(
        outputs=("C:/ws/a.png",),
        applied_params=("bbox",),
        ignored_params={"resolution": "本地轨按源图尺寸擦除，分辨率设置暂不生效"},
    )
    assert filled.applied_params == ("bbox",)
    assert filled.ignored_params["resolution"].startswith("本地轨")

    with pytest.raises(ValueError):
        MediaEditResult(outputs=("C:/ws/a.png",), applied_params=("",))
    with pytest.raises(ValueError):
        MediaEditResult(outputs=("C:/ws/a.png",), ignored_params={"resolution": "   "})


def test_失败族_都是同一族的子类() -> None:
    """路由层按**这一族**分格出网（`MediaEditError` 一个 catch 就够）。"""
    for error_type in (
        MediaEditNotConfiguredError,
        MediaEditUnsupportedError,
        MediaEditInvalidInputError,
        MediaEditUpstreamError,
    ):
        assert issubclass(error_type, MediaEditError)
    upstream = MediaEditUpstreamError("boom", status_code=504)
    assert upstream.status_code == 504
    assert str(upstream) == "boom"
    # 缺省 502：远端给的答复不能用（同 TTS 那一族的缺省）
    assert MediaEditUpstreamError("boom").status_code == 502


# ── 解码件与落点分配 ────────────────────────────────────────────────────


def test_解码_data_uri_逐字() -> None:
    mime, payload = decode_data_uri(PNG_DATA_URI)
    assert mime == "image/png"
    assert payload == b"png-bytes"


def test_解码_data_uri_坏输入响亮失败() -> None:
    """data URI 是**外部输入**（用户从浏览器贴上来的）⇒ 先校验再处理。"""
    for bad in (
        "",
        "not-a-data-uri",
        "data:image/png,plain-not-base64",
        "data:image/png;base64,###not-base64###",
    ):
        with pytest.raises(MediaEditInvalidInputError):
            decode_data_uri(bad)


def test_分配落点_唯一化与随机名(tmp_path: Path) -> None:
    """同名 ⇒ `_1`；清洗后为空 ⇒ 随机 12 位（与 `src/canvas/media_asset_record.py` 的命名规则相同）。"""
    first = allocate_output_path(tmp_path, "shot", ".png")
    assert first.name == "shot.png"
    first.write_bytes(b"x")
    second = allocate_output_path(tmp_path, "shot", ".png")
    assert second.name == "shot_1.png"

    random_named = allocate_output_path(tmp_path, None, ".png")
    assert random_named.suffix == ".png"
    assert len(random_named.stem) == 12


def test_分配落点_清洗掉路径分隔符(tmp_path: Path) -> None:
    """文件名进的是**路径** ⇒ 分隔符必须清掉（别让它跳出落点目录）。"""
    allocated = allocate_output_path(tmp_path, "../../etc/passwd", ".png")
    assert allocated.parent == tmp_path
    assert "/" not in allocated.name and "\\" not in allocated.name


def test_分配落点_保留空格_用于三条连线加工(tmp_path: Path) -> None:
    """P-304：`preserve_spaces=True` ⇒ 空格保留；默认仍折 `-`。

    为什么默认不能改：`sanitize_filename` 是生成/yt-dlp/音色共用的文件名口径；
    只有三条连线加工（concat/embed/lip-sync）显式要保留用户输入的名字原空格。
    """
    spaced = allocate_output_path(
        tmp_path, "我的 拼接片 Abc", ".mp4", preserve_spaces=True
    )
    assert spaced.name == "我的 拼接片 Abc.mp4"
    dashed = allocate_output_path(tmp_path, "我的 拼接片 Abc", ".mp4")
    assert dashed.name == "我的-拼接片-Abc.mp4"


def test_分配落点_纯点名不跳出落点目录(tmp_path: Path) -> None:
    """★ **本仓加的第三格**：`sanitize_filename` 只删 `[/\\\\:*?"<>|\\0]`、**不删点**
    （见 `src/canvas/media_asset_record.py` 的 `UNSAFE_FILENAME_CHARS`）⇒ 名字恰好是
    `..` 时 `目录 / ".."` 会跳出落点目录（Python 的 `Path` 与 Node 的 `path.join`
    在这件事上**同一条**）。

    本族的 `filename` 是**体里直接来的外部输入**⇒ 这一跳必须自己拦。
    """
    for name in (".", "..", "...", " . "):
        allocated = allocate_output_path(tmp_path, name, ".png")
        assert allocated.parent == tmp_path, f"{name!r} 跳出了落点目录"
        assert allocated.name not in (".", "..")
