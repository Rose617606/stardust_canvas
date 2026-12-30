"""编辑插头的**本地轨**（`src/canvas/media_editor_local.py`）——开源模型，上显卡走 ComfyUI。

## 这个文件管什么

路由层／形状／登记表在 `tests/canvas/test_media_editor.py`；本文件只管**本地轨这一半**：

```
工作流库（comfyui-workflows/<id>.json ＋ 货单）→ 上传输入 → 注入参数 → 提交 → 等 → 取货 → 落点
```

★ **零真网、零显卡**：ComfyUI 那一头是 `httpx.MockTransport`（客户端本来就留了 `http`
注入点，`ComfyUIClient` 的 `http` 参数）；工作流库是一份临时目录里的真 JSON
（**不是替身**——货单解析与注入都是真要跑的，那一跳正是本适配器的契约所在）。

## 两条边界：响亮拒绝，不假装能跑

1. **工作流没录**：工作流库里查不到该操作的条目 ⇒ `MediaEditNotConfiguredError`
   （句子要说清缺的是哪条工作流、该录到哪儿）。
2. **音频输入没有上传口**：`ComfyUIClient` 只有 `upload_image`（`/upload/image`），
   参考音频那一格在 **ComfyUI 侧**（`comfyui_engine.py` 的 `audio_paths`）
   ⇒ 本地轨对 `audio` 角色响亮拒绝，并说清要接哪一格。
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from canvas.media_editor import (
    INPUT_ROLE_AUDIO,
    INPUT_ROLE_MASK,
    INPUT_ROLE_REFERENCE,
    INPUT_ROLE_SOURCE,
    MEDIA_TYPE_IMAGE,
    OPERATION_ERASE,
    OPERATION_ENHANCE_IMAGE,
    OPERATION_LIP_SYNC,
    OPERATION_LAYER_DECOMPOSE,
    OPERATION_ENHANCE_VIDEO_MEDIAKIT,
    OPERATION_MOVE_OBJECT,
    OPERATION_REDRAW,
    OPERATION_REMOVE_BACKGROUND,
    OPERATION_SPECS,
    OPERATION_SUPER_RESOLUTION,
    OPERATION_TEXT_EDIT,
    MediaEditJob,
    MediaEditNotConfiguredError,
    MediaEditPreconditionError,
    MediaEditUnreadableImageError,
    MediaEditUnsupportedError,
    MediaEditUpstreamError,
    MediaInput,
    decode_data_uri,
)
from canvas.media_editor_local import (
    BBOX_NORMALIZED_MAX,
    LocalMediaEditor,
    _kontext_center_crop,
    _kontext_target_size,
    _round_half_up,
    _select_outputs,
    _source_image_size,
    ensure_move_object_mask,
    ensure_redraw_mask,
    ensure_text_edit_mask,
)

# 产品默认去背＝`flux3_klein_remove_bg`（`OPERATION_SPECS` 的去背行）⇒ 临时库的
# **载体**也要落在默认 id 下，否则 `_job()` 的去背作业会在"取工作流"那一跳红
# （根因＝夹具缺默认工作流，不是产品坏）。
# 下面这批通用机制用例（上传／注入／错误面／超时）用**仓库里的真 FLUX3 图＋真货单**
# 拷进临时库——不是手搓最小图：真货单的落点（`load_source.image`／`pos.text`）与真图
# 节点同时被这几条链验证；`_job` 的作业参数也按真货单的 `prompt` 落点写。
WORKFLOW_ID = "flux3_klein_remove_bg"
PROMPT_ID = "prompt-0001"
UPLOADED_NAME = "input-0001.png"
PRODUCED_NAME = "birefnet_00001_.png"
PRODUCED_BYTES = b"produced-image-bytes"
PNG_DATA_URI = "data:image/png;base64," + base64.b64encode(b"png-bytes").decode("ascii")
# 通用机制用例给的一条作业参数：真 FLUX3 去背货单把它声明在 `pos.text` 上。
JOB_PROMPT = "测试提示词"
# ComfyUI 校验器的真实缺模型判词（形状同 `tests/engines/test_comfyui_client.py`
# 里 400 带 node_errors 的用例）。
MISSING_MODEL_NODE_ERRORS = {
    "3": {
        "errors": [
            {
                "type": "value_not_in_list",
                "message": "Value not in list",
                "details": "ckpt_name: 'nope.safetensors' not in ['a.safetensors']",
                "extra_info": {"input_name": "ckpt_name"},
            }
        ],
        "class_type": "CheckpointLoaderSimple",
    }
}


# ── 工作流库（真目录 ＋ 真货单）─────────────────────────────────────────


def _write_workflow(
    root: Path,
    workflow_id: str,
    *,
    inputs: dict[str, Any],
    params: dict[str, Any] | None = None,
    ignored: dict[str, str] | None = None,
) -> None:
    """一条最小的提交格式工作流 ＋ 货单（形状照 `workflow_library` 的契约）。"""
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{workflow_id}.json").write_text(
        json.dumps({"9": {"class_type": "LoadImage", "inputs": inputs}}, ensure_ascii=False),
        encoding="utf-8",
    )
    manifest: dict[str, Any] = {"title": workflow_id, "media_type": "image"}
    if params is not None:
        manifest["params"] = params
    if ignored is not None:
        manifest["ignored_params"] = ignored
    (root / f"{workflow_id}.manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )


# ── ComfyUI 替身（MockTransport）───────────────────────────────────────


class _ComfyStub:
    """一条 ComfyUI 的会话脚本：上传／提交／历史／取货四跳，各跳可单独摆坏。"""

    def __init__(
        self,
        *,
        upload_error: BaseException | None = None,
        submit_status: int = 200,
        submit_body: dict[str, Any] | None = None,
        history_body: dict[str, Any] | None = None,
        view_status: int = 200,
    ) -> None:
        self.upload_error = upload_error
        self.submit_status = submit_status
        self.submit_body = submit_body
        self.history_body = history_body
        self.view_status = view_status
        self.requests: list[dict[str, Any]] = []

    def _history(self) -> dict[str, Any]:
        if self.history_body is not None:
            return self.history_body
        return {
            PROMPT_ID: {
                "status": {"completed": True, "status_str": "success"},
                "outputs": {
                    "9": {
                        "images": [
                            {
                                "filename": PRODUCED_NAME,
                                "subfolder": "",
                                "type": "output",
                            }
                        ]
                    }
                },
            }
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body: Any = None
        if request.content:
            try:
                body = json.loads(request.content)
            except ValueError:
                body = request.content[:64].decode("latin-1")
        self.requests.append({"path": path, "query": dict(request.url.params), "body": body})

        if path == "/upload/image":
            if self.upload_error is not None:
                # 传输层异常（`httpx.ReadTimeout` 等）：MockTransport 会把异常直接抛出，
                # 与真网络在 `client.post` 那一跳的表现同形。
                raise self.upload_error
            return httpx.Response(
                200, json={"name": UPLOADED_NAME, "subfolder": "", "type": "input"}
            )
        if path == "/prompt":
            payload = self.submit_body
            if payload is None:
                payload = {"prompt_id": PROMPT_ID}
            return httpx.Response(self.submit_status, json=payload)
        if path.startswith("/history/"):
            return httpx.Response(200, json=self._history())
        if path == "/view":
            return httpx.Response(self.view_status, content=PRODUCED_BYTES)
        raise AssertionError(f"替身没摆这一跳：{path}")

    def paths(self) -> list[str]:
        return [item["path"] for item in self.requests]

    def body_at(self, path: str) -> Any:
        for item in self.requests:
            if item["path"] == path:
                return item["body"]
        raise AssertionError(f"没有这一跳：{path}")


def _copy_repo_workflow(root: Path, workflow_id: str) -> None:
    """把仓库里**真的** `<id>.json ＋ <id>.manifest.json` 拷进临时库（不是替身）。

    Why 拷真件：产品默认去背＝`flux3_klein_remove_bg`，下面这批用例
    走的是产品默认轨；临时库若还是只有旧图，失败面会变成"工作流没录"（夹具事故），
    而不是它们各自要钉的上传／注入／错误面。真货单的落点也顺带被这些链验证。
    """
    root.mkdir(parents=True, exist_ok=True)
    repo = _repo_workflow_root()
    for suffix in (".json", ".manifest.json"):
        (root / f"{workflow_id}{suffix}").write_bytes(
            (repo / f"{workflow_id}{suffix}").read_bytes()
        )


def _editor(tmp_path: Path, stub: _ComfyStub, *, workflow_id: str = WORKFLOW_ID) -> LocalMediaEditor:
    from engines.workflow_library import WorkflowLibrary

    root = tmp_path / "comfyui-workflows"
    if not (root / f"{workflow_id}.json").exists():
        if workflow_id == WORKFLOW_ID:
            # 产品默认 id ⇒ 用仓库真图＋真货单（见 `_copy_repo_workflow` 的 Why）。
            _copy_repo_workflow(root, workflow_id)
        else:
            # 其余 id 是这些用例自己的最小载体（如 `flashvsr_upscale`／`h3_t2v`）。
            _write_workflow(
                root,
                workflow_id,
                inputs={"image": "placeholder.png", "steps": 20},
                # ★ 货单声明的两个参数名：`source`（输入绑定）与 `prompt`（作业参数）。
                params={
                    "source": {"node": "9", "input": "image"},
                    "prompt": {"node": "9", "input": "steps"},
                },
            )
    http = httpx.AsyncClient(transport=httpx.MockTransport(stub.handler))
    return LocalMediaEditor(library=WorkflowLibrary(root), client=_client(http))


def _client(http: httpx.AsyncClient):
    from engines.comfyui_client import ComfyUIClient

    return ComfyUIClient(base_url="http://comfy.test", http=http)


def _pin_redraw_workflow(
    monkeypatch: pytest.MonkeyPatch, workflow_id: str
) -> None:
    """把重绘**显式钉**到一条声明了 `mask` 落点的工作流上——走产品自己留的选路缝。

    Why 需要这一步（653P）：产品默认重绘是 `flux3_klein_redraw`
    （`src/canvas/media_editor.py` 的 `OPERATION_SPECS`）。FLUX3 无框纯指令版的货单
    **不声明 `mask`**（`comfyui-workflows/flux3_klein_redraw.manifest.json` 的
    `ignored_params` 里就有 `"mask"`）⇒ 适配器不再按框生成蒙版，用户自带蒙版也会
    在出网前被拒。下面几条钉的是**适配器的蒙版分支**（`_prepare_job` 的
    `consumes_mask=True`）——它仍活着：产品注释里写明的撤法就是「本行改回
    `qwen_image_edit`（框内重绘，走蒙版链）」。

    覆盖只经 `MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES`（测试/评估专用缝），
    **不动产品默认**；`monkeypatch` 负责用完恢复。
    """
    monkeypatch.setenv(
        _overrides_env_name(),
        json.dumps({OPERATION_REDRAW: workflow_id}),
    )


def _pin_erase_workflow(
    monkeypatch: pytest.MonkeyPatch, workflow_id: str
) -> None:
    """把擦除**显式钉**到一条声明了 `bbox` 落点的工作流上——走产品自己留的选路缝。

    Why 需要这一步（擦除默认切到 FLUX3 全图像版）：
    `flux3_klein_erase`（`src/canvas/media_editor.py` 的 `OPERATION_SPECS`）。
    FLUX3 无框纯指令版的货单**不声明 `bbox` 落点**（`bboxes`／`bbox` 在
    `ignored_params` 里）⇒ 适配器不再把 `bboxes` 映射成 `bbox`、也不报框生效。
    下面两条钉的是**IOPaint 那条老分支**（`_prepare_job` 的 `consumes_bbox=True`：
    单框 → 四落点、多框 → 出网前拒绝），它仍活着——撤法就是「擦除行改回
    `iopaint_erase`」。覆盖只经 `MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES`（测试/评估
    专用缝），**不动产品默认**；`monkeypatch` 负责用完恢复。
    """
    monkeypatch.setenv(
        _overrides_env_name(),
        json.dumps({OPERATION_ERASE: workflow_id}),
    )


def _job(tmp_path: Path, **overrides) -> MediaEditJob:
    # 路径输入的**原件要真在盘上**：上传那一跳是 `ComfyUIClient.upload_image` 里的
    # `path.read_bytes`，
    # 假路径会以 `FileNotFoundError` 漏出来——那不是本适配器的失败面，是夹具没摆现场。
    (tmp_path / "src.png").write_bytes(b"source-bytes")
    fields: dict[str, Any] = {
        "operation": OPERATION_REMOVE_BACKGROUND,
        "inputs": (MediaInput(role=INPUT_ROLE_SOURCE, path=str(tmp_path / "src.png")),),
        "params": {"prompt": JOB_PROMPT},
        "output_path": str(tmp_path / "out" / "result.png"),
    }
    fields.update(overrides)
    return MediaEditJob(**fields)


# ── 两格「没有」：响亮 ──────────────────────────────────────────────────


async def test_工作流没录_响亮失败(tmp_path: Path) -> None:
    """★ 工作流库空着 ⇒ 没录要**说清缺的是哪条工作流、录到哪儿**。"""
    from engines.workflow_library import WorkflowLibrary

    http = httpx.AsyncClient(transport=httpx.MockTransport(_ComfyStub().handler))
    editor = LocalMediaEditor(
        library=WorkflowLibrary(tmp_path / "空的库"), client=_client(http)
    )
    with pytest.raises(MediaEditNotConfiguredError) as raised:
        await editor.run(_job(tmp_path))
    message = str(raised.value)
    assert WORKFLOW_ID in message, "要说清缺的是哪条工作流"
    assert "comfyui-workflows" in message or "空的库" in message


async def test_后置操作_响亮拒绝(tmp_path: Path) -> None:
    """后置那两条插头覆盖、路由不建 ⇒ 本地轨也不许悄悄跑（那是"假装接了"）。

    后置的判据要落在**当前仍然后置**的操作上：`OPERATION_SUPER_RESOLUTION` 已建路由
    （双轨双路由）⇒ 这里用 `OPERATION_ENHANCE_VIDEO_MEDIAKIT`。
    """
    stub = _ComfyStub()
    editor = _editor(tmp_path, stub, workflow_id="flashvsr_upscale")
    with pytest.raises(MediaEditUnsupportedError) as raised:
        await editor.run(
            _job(
                tmp_path,
                operation=OPERATION_ENHANCE_VIDEO_MEDIAKIT,
                output_path=str(tmp_path / "o.mp4"),
            )
        )
    assert "后置" in str(raised.value)
    assert stub.requests == [], "拒绝要在**出网之前**（替身一跳都不该看到）"


async def test_音频输入_本地轨没有上传口_响亮拒绝(tmp_path: Path) -> None:
    """★ 录音上传那一格在 **ComfyUI 侧**（`comfyui_engine.py` 的 `audio_paths`）
    ⇒ 本地轨对 `audio` 角色**响亮拒绝**，并说清要接哪一格（不假装能跑）。"""
    stub = _ComfyStub()
    editor = _editor(tmp_path, stub, workflow_id="h3_t2v")
    with pytest.raises(MediaEditUnsupportedError) as raised:
        await editor.run(
            _job(
                tmp_path,
                operation=OPERATION_LIP_SYNC,
                inputs=(
                    MediaInput(role=INPUT_ROLE_SOURCE, path=str(tmp_path / "v.mp4")),
                    MediaInput(role=INPUT_ROLE_AUDIO, path=str(tmp_path / "a.mp3")),
                ),
                output_path=str(tmp_path / "out.mp4"),
            )
        )
    message = str(raised.value)
    assert "audio" in message or "音频" in message
    assert "engines" in message or "引擎" in message
    assert stub.requests == []


# ── 正常路径 ────────────────────────────────────────────────────────────


async def test_一路图_上传注入提交取货落点(tmp_path: Path) -> None:
    """全链：上传 → 注入（输入绑定 ＋ 作业参数）→ 提交 → 等 → 取货 → 写落点。"""
    stub = _ComfyStub()
    editor = _editor(tmp_path, stub)
    (tmp_path / "src.png").write_bytes(b"source-bytes")

    result = await editor.run(_job(tmp_path))

    assert result.outputs == (str(tmp_path / "out" / "result.png"),)
    assert Path(result.outputs[0]).read_bytes() == PRODUCED_BYTES
    assert stub.paths() == ["/upload/image", "/prompt", f"/history/{PROMPT_ID}", "/view"]

    # 注入：输入那条落到货单声明的落点上（`load_source.image`），且喂的是**上传回执的名字**。
    # 载体是真 FLUX3 去背图＋真货单（不是手搓的 `9.image`）。
    submitted = stub.body_at("/prompt")["prompt"]
    assert submitted["load_source"]["inputs"]["image"] == UPLOADED_NAME
    # 作业参数也落了（`prompt` → 真货单声明的 `raw.value`；B4b-1 起经上采样器进 pos.text）。
    assert submitted["raw"]["inputs"]["value"] == JOB_PROMPT
    assert submitted["pos"]["inputs"]["text"] == ["up", 0]
    # 取货那一跳带的是**产物自己的**三格（不是输入那三格）。
    view = next(item for item in stub.requests if item["path"] == "/view")
    assert view["query"] == {"filename": PRODUCED_NAME, "subfolder": "", "type": "output"}


async def test_两路输入_第二个绑到_source_2(tmp_path: Path) -> None:
    """★ 绑定键规则（**本模块自定**）：第 1 个某角色 ⇒ 角色名；第 n 个 ⇒ `<角色>_<n>`。

    ★ 移物的 `local_workflow` 是 `qwen_image_edit`（单图＋位置描述）；
    本用例测的是**通用绑定规则**，仍用移物当载体，所以假工作流也改挂在这个 id 下。
    """
    from engines.workflow_library import WorkflowLibrary

    root = tmp_path / "comfyui-workflows"
    _write_workflow(
        root,
        "qwen_image_edit",
        # ★ 移物本地轨会**自动补**一路 `mask`（全图白）⇒ 假货单也要有
        # 这个落点，否则注入会按"货单没声明"响亮失败（那正是另一条正确的闸）。
        inputs={"image": "a.png", "image_2": "b.png", "mask": "m.png"},
        params={
            "source": {"node": "9", "input": "image"},
            "source_2": {"node": "9", "input": "image_2"},
            "mask": {"node": "9", "input": "mask"},
        },
    )
    stub = _ComfyStub()
    http = httpx.AsyncClient(transport=httpx.MockTransport(stub.handler))
    editor = LocalMediaEditor(library=WorkflowLibrary(root), client=_client(http))
    # ★ 移物本地轨要读源图尺寸来生成全图蒙版 ⇒ 输入必须是**真图**。
    from PIL import Image

    Image.new("RGB", (8, 8), (200, 0, 0)).save(tmp_path / "a.png")
    Image.new("RGB", (8, 8), (0, 0, 200)).save(tmp_path / "b.png")

    await editor.run(
        MediaEditJob(
            operation="move-object",
            inputs=(
                MediaInput(role=INPUT_ROLE_SOURCE, path=str(tmp_path / "a.png")),
                MediaInput(role=INPUT_ROLE_SOURCE, path=str(tmp_path / "b.png")),
            ),
            output_path=str(tmp_path / "out" / "moved.png"),
        )
    )

    submitted = stub.body_at("/prompt")["prompt"]
    assert submitted["9"]["inputs"]["image"] == UPLOADED_NAME
    assert submitted["9"]["inputs"]["image_2"] == UPLOADED_NAME
    # 移物自动补的全图蒙版也走同一条上传路（第三路）。
    assert submitted["9"]["inputs"]["mask"] == UPLOADED_NAME
    assert stub.paths().count("/upload/image") == 3


async def test_data_uri_先落临时文件再上传(tmp_path: Path) -> None:
    """第二种承载：base64 输入没有盘上原件 ⇒ 适配器先解出来再走上传那一跳。"""
    stub = _ComfyStub()
    editor = _editor(tmp_path, stub)

    result = await editor.run(
        MediaEditJob(
            operation=OPERATION_REMOVE_BACKGROUND,
            inputs=(MediaInput(role=INPUT_ROLE_SOURCE, data_uri=PNG_DATA_URI),),
            output_path=str(tmp_path / "out" / "from-uri.png"),
        )
    )

    assert Path(result.outputs[0]).read_bytes() == PRODUCED_BYTES
    assert stub.paths()[0] == "/upload/image"


async def test_多产物_落进目录并按后端文件名命名(tmp_path: Path) -> None:
    """卡 8 `layer-decompose`：一次回 N 个产物，落点是**目录**（名由后端给）。"""
    from engines.workflow_library import WorkflowLibrary

    root = tmp_path / "comfyui-workflows"
    _write_workflow(
        root,
        "qwen_image_layered",
        inputs={"image": "a.png"},
        params={"source": {"node": "9", "input": "image"}},
    )
    stub = _ComfyStub(
        history_body={
            PROMPT_ID: {
                "status": {"completed": True, "status_str": "success"},
                "outputs": {
                    "9": {
                        "images": [
                            {"filename": "layer_00.png", "subfolder": "", "type": "output"},
                            {"filename": "layer_01.png", "subfolder": "", "type": "output"},
                        ]
                    }
                },
            }
        }
    )
    http = httpx.AsyncClient(transport=httpx.MockTransport(stub.handler))
    editor = LocalMediaEditor(library=WorkflowLibrary(root), client=_client(http))
    (tmp_path / "src.png").write_bytes(b"src")
    out_dir = tmp_path / "out"

    result = await editor.run(
        MediaEditJob(
            operation=OPERATION_LAYER_DECOMPOSE,
            inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(tmp_path / "src.png")),),
            output_dir=str(out_dir),
        )
    )

    assert [Path(path).name for path in result.outputs] == ["layer_00.png", "layer_01.png"]
    assert all(Path(path).parent == out_dir for path in result.outputs)
    assert all(Path(path).read_bytes() == PRODUCED_BYTES for path in result.outputs)


async def test_视频操作_animated产物选得中并取货落点(tmp_path: Path) -> None:
    """P-88：视频操作从 `images + animated:[true]` 里挑得中产物。

    SaveVideo 的 history 把视频塞在 `images` 下、用 `animated` 标注。解析层把它
    映射成 `videos` 组以后，`_select_outputs` 的视频组白名单才选得到；否则
    `_select_outputs` 会回一句"回的却是 ['images']"——那正是 P-88 的 201 `{ok:false}`。

    ★ 走**整条本地轨**（上传 → 注入 → 提交 → 等 → 取货 → 落点），不是只调
    `_select_outputs`：要证明的是"解析层与选择层接得上"。
    """
    video_name = "clip_00001_.webm"
    stub = _ComfyStub(
        history_body={
            PROMPT_ID: {
                "status": {"completed": True, "status_str": "success"},
                "outputs": {
                    "9": {
                        "images": [
                            {"filename": video_name, "subfolder": "", "type": "output"}
                        ],
                        "animated": [True],
                    }
                },
            }
        }
    )
    editor = _editor(tmp_path, stub, workflow_id="flashvsr_upscale")
    target = tmp_path / "out" / "upscaled.webm"

    result = await editor.run(
        _job(
            tmp_path,
            operation=OPERATION_SUPER_RESOLUTION,
            output_path=str(target),
        )
    )

    assert result.outputs == (str(target),)
    assert target.read_bytes() == PRODUCED_BYTES
    view = next(item for item in stub.requests if item["path"] == "/view")
    assert view["query"] == {"filename": video_name, "subfolder": "", "type": "output"}


async def test_P515_load_video输入预览不算产物_超分只剩save_video一条(tmp_path: Path) -> None:
    """P-515：history 的 outputs 同时带 LoadVideo 的输入预览（type=input，animated=true
    → 归 videos 组）与 SaveVideo 的产出（type=output）时，`_select_outputs` 只能认产出。

    真机超分曾因把输入预览也数成 video（2 个产物）而判「落点只有一个…回了 2 个」必现失败。
    """
    video_name = "FlashVSR_00001_.mp4"
    stub = _ComfyStub(
        history_body={
            PROMPT_ID: {
                "status": {"completed": True, "status_str": "success"},
                "outputs": {
                    "load_video": {
                        "images": [
                            {"filename": "media_edit_00.mp4", "subfolder": "", "type": "input"}
                        ],
                        "animated": [True],
                    },
                    "save_video": {
                        "images": [
                            {"filename": video_name, "subfolder": "video", "type": "output"}
                        ],
                        "animated": [True],
                    },
                },
            }
        }
    )
    editor = _editor(tmp_path, stub, workflow_id="flashvsr_upscale")
    target = tmp_path / "out" / "upscaled.mp4"

    result = await editor.run(
        _job(
            tmp_path,
            operation=OPERATION_SUPER_RESOLUTION,
            output_path=str(target),
        )
    )

    assert result.outputs == (str(target),)
    assert target.read_bytes() == PRODUCED_BYTES
    view = next(item for item in stub.requests if item["path"] == "/view")
    assert view["query"] == {"filename": video_name, "subfolder": "video", "type": "output"}


def test_输入预览条目不进选择_只收type_output() -> None:
    """P-515 ③：同组里混了 `type="input"` 的输入预览 ⇒ 只选 `type="output"` 那一条。"""
    from engines.comfyui_client import OutputFile

    preview = OutputFile(
        filename="in.mp4", subfolder="", type="input", node_id="load_video", category="videos"
    )
    produced = OutputFile(
        filename="out.mp4", subfolder="video", type="output", node_id="save_video", category="videos"
    )
    video_spec = OPERATION_SPECS[OPERATION_SUPER_RESOLUTION]

    assert _select_outputs((preview, produced), video_spec) == (produced,)
    with pytest.raises(MediaEditUpstreamError):
        _select_outputs((preview,), video_spec)


def test_动画产物在下游选择里_视频操作选得中_图片操作不误收() -> None:
    """P-88 ④：解析层给出的 `videos` 在下游**两向**都对。

    - 视频操作（`super-resolution`）必须选得中 `images + animated:[true]` 的产物；
    - 图片操作（`remove-background`）**不许**误收它（否则会把视频写进 `.png`）；
    - 反向同理：纯 `images` 只归图片操作、视频操作不许收。
    """
    from engines.comfyui_client import OutputFile

    animated = (
        OutputFile(
            filename="clip.webm",
            subfolder="",
            type="output",
            node_id="9",
            category="videos",
        ),
    )
    still = (
        OutputFile(
            filename="still.png",
            subfolder="",
            type="output",
            node_id="9",
            category="images",
        ),
    )
    video_spec = OPERATION_SPECS[OPERATION_SUPER_RESOLUTION]
    image_spec = OPERATION_SPECS[OPERATION_REMOVE_BACKGROUND]

    assert _select_outputs(animated, video_spec) == animated
    with pytest.raises(MediaEditUpstreamError):
        _select_outputs(animated, image_spec)
    assert _select_outputs(still, image_spec) == still
    with pytest.raises(MediaEditUpstreamError):
        _select_outputs(still, video_spec)


# ── P-87：FlashVSR 默认档（真工作流／真货单，不是临时副本）────────────


def _repo_workflow_root() -> Path:
    return Path(__file__).resolve().parents[2] / "comfyui-workflows"


def _real_workflow_editor(stub: _ComfyStub) -> LocalMediaEditor:
    from engines.workflow_library import WorkflowLibrary

    http = httpx.AsyncClient(transport=httpx.MockTransport(stub.handler))
    return LocalMediaEditor(
        library=WorkflowLibrary(_repo_workflow_root()), client=_client(http)
    )


def test_flashvsr_工作流默认档_是成功枪安全档() -> None:
    """★ 默认档必须是成功枪那一组（576×1024 / scale=2），不是 1536×2688。

    工作流参数 576×1024、scale=2 ⇒ 输出 1152×2048；峰值 29,158 MiB。
    旧默认 1536×2688 在 32GB 卡上必 OOM（P-87：峰值 24.20+6.46 GiB > 31.36）。
    """
    from server.routers.media_edit import (
        SUPER_RESOLUTION_SUCCESS_HEIGHT,
        SUPER_RESOLUTION_SUCCESS_SCALE,
        SUPER_RESOLUTION_SUCCESS_WIDTH,
    )

    workflow = json.loads(
        (_repo_workflow_root() / "flashvsr_upscale.json").read_text(encoding="utf-8")
    )
    sampler = workflow["flashvsr_ksampler"]["inputs"]
    assert (sampler["width"], sampler["height"], sampler["scale"]) == (
        SUPER_RESOLUTION_SUCCESS_WIDTH,
        SUPER_RESOLUTION_SUCCESS_HEIGHT,
        SUPER_RESOLUTION_SUCCESS_SCALE,
    )
    assert (sampler["width"], sampler["height"]) != (1536, 2688), (
        "P-87：1536×2688 是 32GB 卡上必 OOM 的旧默认档，不许回来。"
    )


def test_flashvsr_货单的宽高与倍数声明_指向采样器() -> None:
    """货单声明与工作流默认档对齐：三个名字都落在 `flashvsr_ksampler` 上。"""
    manifest = json.loads(
        (_repo_workflow_root() / "flashvsr_upscale.manifest.json").read_text(
            encoding="utf-8"
        )
    )
    for name in ("width", "height", "scale"):
        assert manifest["params"][name] == {
            "node": "flashvsr_ksampler",
            "input": name,
        }


async def test_flashvsr_提交给ComfyUI的图里采样器不是旧默认档(tmp_path: Path) -> None:
    """★ 走整条本地轨（真工作流 ＋ 真货单 ＋ 替身 ComfyUI），断言**提交图**里的采样器。

    只改 JSON 不改链路的"假绿"过不了这一条：这里读的是 `/prompt` 请求体里真正
    发出去的那份 `prompt`。
    """
    video_name = "FlashVSR_00001_.mp4"
    stub = _ComfyStub(
        history_body={
            PROMPT_ID: {
                "status": {"completed": True, "status_str": "success"},
                "outputs": {
                    "save_video": {
                        "images": [
                            {
                                "filename": video_name,
                                "subfolder": "video",
                                "type": "output",
                            }
                        ],
                        "animated": [True],
                    }
                },
            }
        }
    )
    editor = _real_workflow_editor(stub)
    source = tmp_path / "src.mp4"
    source.write_bytes(b"source-bytes")

    await editor.run(
        MediaEditJob(
            operation=OPERATION_SUPER_RESOLUTION,
            inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(source)),),
            output_path=str(tmp_path / "out" / "upscaled.mp4"),
        )
    )

    submitted = stub.body_at("/prompt")["prompt"]
    sampler = submitted["flashvsr_ksampler"]["inputs"]
    assert (sampler["width"], sampler["height"], sampler["scale"]) == (576, 1024, 2)
    assert (sampler["width"], sampler["height"]) != (1536, 2688)
    assert submitted["load_video"]["inputs"]["file"] == UPLOADED_NAME


async def test_flashvsr_路由映射的宽高真的覆盖默认档(tmp_path: Path) -> None:
    """作业参数里的 width/height/scale 必须落进提交图（映射不被默认档吞掉）。"""
    stub = _ComfyStub(
        history_body={
            PROMPT_ID: {
                "status": {"completed": True, "status_str": "success"},
                "outputs": {
                    "save_video": {
                        "images": [
                            {
                                "filename": "FlashVSR_00002_.mp4",
                                "subfolder": "video",
                                "type": "output",
                            }
                        ],
                        "animated": [True],
                    }
                },
            }
        }
    )
    editor = _real_workflow_editor(stub)
    source = tmp_path / "src.mp4"
    source.write_bytes(b"source-bytes")

    await editor.run(
        MediaEditJob(
            operation=OPERATION_SUPER_RESOLUTION,
            inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(source)),),
            params={"width": 960, "height": 576, "scale": 2},
            output_path=str(tmp_path / "out" / "upscaled.mp4"),
        )
    )

    sampler = stub.body_at("/prompt")["prompt"]["flashvsr_ksampler"]["inputs"]
    assert (sampler["width"], sampler["height"], sampler["scale"]) == (960, 576, 2)


async def test_掩版与参考图_各自绑到自己的角色键(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """每一路输入绑到**自己的角色键**；作业没给的那一路一个指头都不碰。

    产品默认重绘是 `flux3_klein_redraw`——它**不声明 `mask`**，带蒙版的作业在
    出网前就被拒（`MASK_INPUT_UNSUPPORTED_MESSAGE`）。本用例测的是**蒙版分支的
    绑定规则**（该分支仍由撤法 `qwen_image_edit` 使用），所以显式经选路缝钉到
    声明了 `mask` 的那条工作流；"带蒙版被拒"另有一条 653P 用例钉住。
    """
    from engines.workflow_library import WorkflowLibrary

    _pin_redraw_workflow(monkeypatch, "qwen_image_edit")
    root = tmp_path / "comfyui-workflows"
    _write_workflow(
        root,
        "qwen_image_edit",
        inputs={"image": "a.png", "mask": "m.png", "reference": "r-placeholder.png"},
        params={
            "source": {"node": "9", "input": "image"},
            "mask": {"node": "9", "input": "mask"},
            "reference": {"node": "9", "input": "reference"},
        },
    )
    stub = _ComfyStub()
    http = httpx.AsyncClient(transport=httpx.MockTransport(stub.handler))
    editor = LocalMediaEditor(library=WorkflowLibrary(root), client=_client(http))

    await editor.run(
        MediaEditJob(
            operation="redraw",
            inputs=(
                MediaInput(role=INPUT_ROLE_SOURCE, data_uri=PNG_DATA_URI),
                MediaInput(role=INPUT_ROLE_MASK, data_uri=PNG_DATA_URI),
            ),
            output_path=str(tmp_path / "out" / "redrawn.png"),
        )
    )

    submitted = stub.body_at("/prompt")["prompt"]
    assert submitted["9"]["inputs"]["image"] == UPLOADED_NAME
    assert submitted["9"]["inputs"]["mask"] == UPLOADED_NAME
    # 作业没给的那一路：**一个指头都不碰**（保留工作流自己的值）——凭空填一个
    # 上传名等于给工作流塞了一张它没见过的图，而那张图是哪张**没人说得清**。
    assert submitted["9"]["inputs"]["reference"] == "r-placeholder.png"


# ── 失败面 ──────────────────────────────────────────────────────────────


async def test_工作流没声明参数_响亮失败(tmp_path: Path) -> None:
    """作业参数在工作流货单里找不到落点 ⇒ 库会抛（**不许静默丢参数**）⇒ 翻成"没配好"。"""
    from engines.workflow_library import WorkflowLibrary

    root = tmp_path / "comfyui-workflows"
    _write_workflow(
        root,
        WORKFLOW_ID,
        inputs={"image": "a.png"},
        params={"source": {"node": "9", "input": "image"}},
    )
    stub = _ComfyStub()
    http = httpx.AsyncClient(transport=httpx.MockTransport(stub.handler))
    editor = LocalMediaEditor(library=WorkflowLibrary(root), client=_client(http))

    with pytest.raises(MediaEditNotConfiguredError) as raised:
        await editor.run(_job(tmp_path, params={"resolution": "2K"}))
    assert "resolution" in str(raised.value)
    assert stub.paths() == ["/upload/image"], "注入失败要在提交之前拦下"


async def test_提交被拒_响亮失败(tmp_path: Path) -> None:
    stub = _ComfyStub(submit_status=400, submit_body={"error": {"message": "bad node"}})
    editor = _editor(tmp_path, stub)
    with pytest.raises(MediaEditUpstreamError) as raised:
        await editor.run(_job(tmp_path))
    assert "bad node" in str(raised.value)


async def test_跑失败_响亮失败(tmp_path: Path) -> None:
    stub = _ComfyStub(
        history_body={
            PROMPT_ID: {
                "status": {
                    "completed": True,
                    "status_str": "error",
                    "messages": [["execution_error", {"exception_message": "CUDA out of memory"}]],
                },
                "outputs": {},
            }
        }
    )
    editor = _editor(tmp_path, stub)
    with pytest.raises(MediaEditUpstreamError) as raised:
        await editor.run(_job(tmp_path))
    assert "CUDA out of memory" in str(raised.value)


async def test_一个产物都没有_响亮失败(tmp_path: Path) -> None:
    """跑完了却零产物 ⇒ **不许**回一个空目录当成功（规范第 5 条）。"""
    stub = _ComfyStub(
        history_body={
            PROMPT_ID: {
                "status": {"completed": True, "status_str": "success"},
                "outputs": {"9": {"images": []}},
            }
        }
    )
    editor = _editor(tmp_path, stub)
    with pytest.raises(MediaEditUpstreamError):
        await editor.run(_job(tmp_path))


async def test_单产物却回了两个_响亮失败(tmp_path: Path) -> None:
    """落点只有一个、货却回了两份 ⇒ 不许**默默挑一份**（挑错就是静默产错片）。"""
    stub = _ComfyStub(
        history_body={
            PROMPT_ID: {
                "status": {"completed": True, "status_str": "success"},
                "outputs": {
                    "9": {
                        "images": [
                            {"filename": "a.png", "subfolder": "", "type": "output"},
                            {"filename": "b.png", "subfolder": "", "type": "output"},
                        ]
                    }
                },
            }
        }
    )
    editor = _editor(tmp_path, stub)
    with pytest.raises(MediaEditUpstreamError):
        await editor.run(_job(tmp_path))


async def test_媒体类型对不上_响亮失败(tmp_path: Path) -> None:
    """`remove-background` 要的是图，服务端回的是视频 ⇒ 别把视频当图落进 `.png`。"""
    stub = _ComfyStub(
        history_body={
            PROMPT_ID: {
                "status": {"completed": True, "status_str": "success"},
                "outputs": {
                    "9": {
                        "videos": [
                            {"filename": "clip.mp4", "subfolder": "", "type": "output"}
                        ]
                    }
                },
            }
        }
    )
    editor = _editor(tmp_path, stub)
    with pytest.raises(MediaEditUpstreamError):
        await editor.run(_job(tmp_path))


async def test_取货失败_响亮失败(tmp_path: Path) -> None:
    stub = _ComfyStub(view_status=500)
    editor = _editor(tmp_path, stub)
    with pytest.raises(MediaEditUpstreamError):
        await editor.run(_job(tmp_path))


# ── P-43：传输层异常（不是 HTTP 状态错）也必须翻成本族上游错 ────────────
#
# `ComfyUIClient` 的契约是"传输层不包、异常直接穿出"（`upload_image` 只包状态错）。
# ⇒ 本适配器的 `_call` 是路由能看见的最后一层：不在这里翻，`httpx.ReadTimeout`
# 会一路穿到全局兜底，回用户一个裸 `INTERNAL_ERROR`。


async def test_上传读超时_翻成本族上游错(tmp_path: Path) -> None:
    """`/upload/image` 读超时 ⇒ `MediaEditUpstreamError`，且**不继续**走 `/prompt`。"""
    stub = _ComfyStub(upload_error=httpx.ReadTimeout("timed out"))
    editor = _editor(tmp_path, stub)
    with pytest.raises(MediaEditUpstreamError) as raised:
        await editor.run(_job(tmp_path))
    message = str(raised.value)
    assert "传输入" in message
    assert "timed out" in message
    assert stub.paths() == ["/upload/image"], "读超时后不许再提交工作流"


async def test_源文件不存在_翻成本族上游错(tmp_path: Path) -> None:
    """源文件缺盘（`FileNotFoundError` ⊂ `OSError`）同样翻成本族上游错。

    Why 单钉这一支：只修超时的话，"路径给了但盘上没有"仍会裸 500——那是同一类
    传输／IO 失败，用户看到的却换了一张体。
    """
    stub = _ComfyStub()
    editor = _editor(tmp_path, stub)
    job = _job(
        tmp_path,
        inputs=(
            MediaInput(role=INPUT_ROLE_SOURCE, path=str(tmp_path / "missing.png")),
        ),
    )
    with pytest.raises(MediaEditUpstreamError) as raised:
        await editor.run(job)
    message = str(raised.value)
    assert "传输入" in message
    assert isinstance(raised.value.__cause__, FileNotFoundError)
    assert stub.requests == [], "读盘失败在出网之前，替身一跳都不该看到"


# ── P-261：本地运行时未启动 ⇒ 结构化可诊断错误（不把 httpx 异常文本/URL 上屏）──
#
# 判据：ComfyUI 没启动时，若把 httpx 的裸异常文本透给用户，卡面就会显示底层文本。
# 连接类异常在 `_call` 这一层（路由能看见的最后一层）翻成同族前置错误，由路由层
# 输出 `{ok:false, code, message, hint}`（503）——**message/hint 里不带底层异常文本**。


@pytest.mark.parametrize("error_type", [httpx.ConnectError, httpx.ConnectTimeout])
async def test_运行时连不上_翻成结构化运行时可诊断错误(
    tmp_path: Path, error_type: type[Exception]
) -> None:
    """`ConnectError` / `ConnectTimeout` ⇒ `runtime-not-running`，不含 httpx 的底层异常文本与地址。"""
    raw = "[Errno 111] Connection refused"
    stub = _ComfyStub(upload_error=error_type(raw))
    editor = _editor(tmp_path, stub)

    with pytest.raises(MediaEditPreconditionError) as raised:
        await editor.run(_job(tmp_path))

    error = raised.value
    assert error.code == "runtime-not-running"
    assert error.message == "本地运行时未启动或不可达"
    assert "「环境」页" in error.hint
    assert "「启动」" in error.hint
    surfaced = f"{error.message} {error.hint}"
    # P-364：用户面不许出现内部环境变量名／堆栈，也不许带出底层异常文本。
    for leaked in ("httpx", "comfy.test", "Errno", raw, "COMFYUI_BASE_URL", "Traceback"):
        assert leaked not in surfaced
    assert stub.paths() == ["/upload/image"], "连不上之后不许再提交工作流"


async def test_提交被拒_缺模型_翻成结构化缺模型错误(tmp_path: Path) -> None:
    """ComfyUI 的 `value_not_in_list`（`ckpt_name: 'x' not in [...]`）⇒ `model-missing`。

    Why 认 `value_not_in_list` 而不是自己猜文件名：这是 ComfyUI 校验器给的
    `node_errors`（与 `tests/engines/test_comfyui_client.py` 里 400 带
    node_errors 的用例同一形状）。
    """
    node_errors = MISSING_MODEL_NODE_ERRORS
    stub = _ComfyStub(
        submit_status=400,
        submit_body={
            "error": {
                "type": "prompt_outputs_failed_validation",
                "message": "Prompt outputs failed validation",
                "details": "",
            },
            "node_errors": node_errors,
        },
    )
    editor = _editor(tmp_path, stub)

    with pytest.raises(MediaEditPreconditionError) as raised:
        await editor.run(_job(tmp_path))

    error = raised.value
    assert error.code == "model-missing"
    assert "nope.safetensors" in error.message
    assert "模型" in error.hint
    # 两种形态都要有出路：自建 ComfyUI 的 models 目录 ＋ 托管运行时的「模型包」入口。
    assert "models" in error.hint
    assert "模型包" in error.hint
    assert "node_errors" not in error.message


async def test_提交200带node_errors_缺模型_同样结构化(tmp_path: Path) -> None:
    """ComfyUI 的 200 ＋ `prompt_id` ＋ 非空 `node_errors`（P-232 见过的形状）：
    缺模型照样升级成 `model-missing`，不住在"等到超时"里。"""
    node_errors = MISSING_MODEL_NODE_ERRORS
    stub = _ComfyStub(
        submit_status=200,
        submit_body={"prompt_id": PROMPT_ID, "node_errors": node_errors},
    )
    editor = _editor(tmp_path, stub)

    with pytest.raises(MediaEditPreconditionError) as raised:
        await editor.run(_job(tmp_path))

    assert raised.value.code == "model-missing"
    assert "nope.safetensors" in raised.value.message
    assert stub.paths() == ["/upload/image", "/prompt"], "认出缺模型后不许再等出活"


async def test_提交被拒_缺节点_翻成结构化缺节点错误(tmp_path: Path) -> None:
    """ComfyUI 的 `invalid_prompt`（`Cannot execute because node X does not exist.`）
    ⇒ `node-missing`，并把节点类名从服务端返回文本里取出来（不整段转发）。"""
    stub = _ComfyStub(
        submit_status=400,
        submit_body={
            "error": {
                "type": "invalid_prompt",
                "message": "Cannot execute because node FooBarNode does not exist.",
                "details": "",
            }
        },
    )
    editor = _editor(tmp_path, stub)

    with pytest.raises(MediaEditPreconditionError) as raised:
        await editor.run(_job(tmp_path))

    error = raised.value
    assert error.code == "node-missing"
    assert "FooBarNode" in error.message
    assert "FooBarNode" in error.hint
    assert "自建" in error.hint
    assert "托管运行时" in error.hint
    assert "Cannot execute because" not in error.message


# ── 重绘框 → 蒙版（本地轨消费 bbox 的那一步；`qwen_image_edit` 的 load_mask 那一路）──
#
# 背景（差异说明，见 `media_editor_local.py` 的「重绘框 → 蒙版」小节）：云端 Seedream
# 在 prompt 里自带 `<bbox>` 令牌语义；本地轨的 Qwen-Image-Edit 没有框的概念 ⇒ 本地执行体
# 把框渲染成"框内白＝重绘、框外黑＝保留"的蒙版，交给采样层的 SetLatentNoiseMask。


def _redraw_job(tmp_path: Path, bbox: dict[str, int] | None = None) -> MediaEditJob:
    """一张 100×50 的红底源图 ＋ 一个框（默认全图）。"""
    from PIL import Image

    source = Image.new("RGB", (100, 50), (200, 0, 0))
    path = tmp_path / "source.png"
    source.save(path)
    return MediaEditJob(
        operation=OPERATION_REDRAW,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(path)),),
        params={"bbox": bbox if bbox is not None else {"x1": 0, "y1": 0, "x2": 999, "y2": 999}},
        output_path=str(tmp_path / "out.png"),
    )


def _mask_pixels(job: MediaEditJob) -> tuple[tuple[int, int], Any]:
    from io import BytesIO

    from PIL import Image

    masks = [item for item in job.inputs if item.role == INPUT_ROLE_MASK]
    assert len(masks) == 1, f"应恰有一路蒙版，实得 {len(masks)}"
    mime, payload = decode_data_uri(masks[0].data_uri or "")
    assert mime == "image/png"
    with Image.open(BytesIO(payload)) as mask:
        return mask.size, mask.copy()


def test_重绘有框无蒙版_生成蒙版_尺寸与画面链输出相同_框内白框外黑(tmp_path: Path) -> None:
    job = ensure_redraw_mask(_redraw_job(tmp_path, {"x1": 0, "y1": 0, "x2": 499, "y2": 999}))
    size, mask = _mask_pixels(job)
    # 画面链 `FluxKontextImageScale`：100×50（宽高比 2.0）→ (1456, 720)，本轴不裁切
    # （规则见 `media_editor_local.py` 的「尺寸基准对齐」小节）。
    assert size == (1456, 720)
    # x 换算与擦除同一判据：round(499/999*100)=50 ⇒ 50/100*1456=728 ⇒ 左半白、右半黑
    assert mask.getpixel((10, 25)) == (255, 255, 255)
    assert mask.getpixel((1300, 25)) == (0, 0, 0)


def test_蒙版坐标换算_999夹在边界内_全框全白(tmp_path: Path) -> None:
    job = ensure_redraw_mask(_redraw_job(tmp_path))
    size, mask = _mask_pixels(job)
    assert size == (1456, 720)
    assert mask.getpixel((0, 0)) == (255, 255, 255)
    # 999 是「贴到源图边」：源图最后一行/列在放大后对应目标图最后一行/列
    assert mask.getpixel((1455, 719)) == (255, 255, 255)


def test_退化框_响亮抛错_不静默回来一张全黑蒙版(tmp_path: Path) -> None:
    with pytest.raises(MediaEditNotConfiguredError):
        ensure_redraw_mask(_redraw_job(tmp_path, {"x1": 5, "y1": 0, "x2": 5, "y2": 9}))


def test_有框但没有源图_响亮抛错_不静默退回整图重绘(tmp_path: Path) -> None:
    """旧行为：`source is None` 时静默返回原 job ⇒ 本地轨拿不到蒙版 ⇒ 整图重绘。

    这与函数 docstring 的承诺（"框给了却做不出蒙版 ⇒ 抛"）相反；框在、源图不在
    就是"做不出蒙版"的一种，必须与退化框同样响亮。
    """
    job = MediaEditJob(
        operation=OPERATION_REDRAW,
        # 有输入、但**没有 source 那一路**（MediaEditJob 要求至少一路输入）。
        inputs=(MediaInput(role=INPUT_ROLE_REFERENCE, data_uri=PNG_DATA_URI),),
        params={"bbox": {"x1": 0, "y1": 0, "x2": 499, "y2": 999}},
        output_path=str(tmp_path / "out.png"),
    )
    with pytest.raises(MediaEditNotConfiguredError):
        ensure_redraw_mask(job)


def test_框不是对象_响亮抛错_不静默退回整图重绘(tmp_path: Path) -> None:
    """框给了但不是对象（坏输入）也是"做不出蒙版"——同一判据：响亮抛。"""
    job = MediaEditJob(
        operation=OPERATION_REDRAW,
        inputs=_redraw_job(tmp_path).inputs,
        params={"bbox": "not-a-bbox"},
        output_path=str(tmp_path / "out.png"),
    )
    with pytest.raises(MediaEditNotConfiguredError):
        ensure_redraw_mask(job)


def test_非重绘作业_原样返回(tmp_path: Path) -> None:
    job = _redraw_job(tmp_path)
    other = MediaEditJob(
        operation=OPERATION_ENHANCE_VIDEO_MEDIAKIT,
        inputs=job.inputs,
        params={},
        output_path=job.output_path,
    )
    assert ensure_redraw_mask(other) is other


def test_已有蒙版_原样返回_不重复生成(tmp_path: Path) -> None:
    job = _redraw_job(tmp_path)
    with_mask = MediaEditJob(
        operation=job.operation,
        inputs=job.inputs + (MediaInput(role=INPUT_ROLE_MASK, data_uri=PNG_DATA_URI),),
        params=job.params,
        output_path=job.output_path,
    )
    assert ensure_redraw_mask(with_mask) is with_mask


def test_无框_原样返回(tmp_path: Path) -> None:
    job = MediaEditJob(
        operation=OPERATION_REDRAW,
        inputs=_redraw_job(tmp_path).inputs,
        params={},
        output_path=str(tmp_path / "out.png"),
    )
    assert ensure_redraw_mask(job) is job


# ── 移物 → 全图白蒙版（产品红修复）──────────────────────────────────────
#
# 背景：`qwen_image_edit` 的 `load_mask` 是必跑节点；没注入时它用工作流自带的
# `example_mask.png`，而 ComfyUI 的 `input/` 里没有这个文件 ⇒ `/prompt` 回 400
# `Prompt outputs failed validation`。移物没有框可画（不像重绘有 bbox 可转蒙版）
# ⇒ 本地轨补一张**全图白**（源图同尺寸）：白＝整幅参与去噪，正是移物要的语义。


def _move_object_job(tmp_path: Path) -> MediaEditJob:
    """一张 100×50 的红底源图 ＋ 位置描述（移物只发 source ＋ prompt）。"""
    from PIL import Image

    source = Image.new("RGB", (100, 50), (200, 0, 0))
    path = tmp_path / "move-source.png"
    source.save(path)
    return MediaEditJob(
        operation=OPERATION_MOVE_OBJECT,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(path)),),
        params={"resolution": "2K", "prompt": "把画面里的红方块移到右上角"},
        output_path=str(tmp_path / "moved.png"),
    )


def test_移物无蒙版_补全图白蒙版_与源图同尺寸(tmp_path: Path) -> None:
    job = ensure_move_object_mask(_move_object_job(tmp_path))
    size, mask = _mask_pixels(job)
    assert size == (100, 50), "全图蒙版要与源图同尺寸"
    assert mask.convert("L").getextrema() == (255, 255), "整张蒙版必须全白（白=整幅去噪）"
    # 抽样四角＋中心：防止 getextrema 被单点坏像素骗过。
    for xy in ((0, 0), (99, 0), (0, 49), (99, 49), (50, 25)):
        assert mask.getpixel(xy) == (255, 255, 255), xy


def test_移物已有蒙版_原样返回_不重复生成(tmp_path: Path) -> None:
    job = _move_object_job(tmp_path)
    with_mask = MediaEditJob(
        operation=job.operation,
        inputs=job.inputs + (MediaInput(role=INPUT_ROLE_MASK, data_uri=PNG_DATA_URI),),
        params=job.params,
        output_path=job.output_path,
    )
    assert ensure_move_object_mask(with_mask) is with_mask


def test_移物没有源图_响亮抛错_不静默退回无蒙版(tmp_path: Path) -> None:
    job = MediaEditJob(
        operation=OPERATION_MOVE_OBJECT,
        # 有输入、但**没有 source 那一路**（MediaEditJob 要求至少一路输入）。
        inputs=(MediaInput(role=INPUT_ROLE_REFERENCE, data_uri=PNG_DATA_URI),),
        params={"resolution": "2K", "prompt": "移动"},
        output_path=str(tmp_path / "out.png"),
    )
    with pytest.raises(MediaEditNotConfiguredError):
        ensure_move_object_mask(job)


def test_非移物作业_原样返回_重绘仍用原蒙版(tmp_path: Path) -> None:
    """重绘的蒙版**只**由 `ensure_redraw_mask` 的框生成，不被全图白顶掉。"""
    redraw = _redraw_job(tmp_path)
    assert ensure_move_object_mask(redraw) is redraw


async def test_移物本地轨_上传全图蒙版并喂给load_mask(tmp_path: Path) -> None:
    """真工作流（`qwen_image_edit`）下：移物必须上传**两路**（源图＋白蒙版），
    且 `load_mask` 拿到的是上传回执名，不是工作流自带的 `example_mask.png`。

    Why 这条用例直接对着真文件跑：真机失败就发生在「工作流文件里的
    `load_mask` 没被注入」这一格——用临时假工作流测不到它。
    """
    from PIL import Image

    stub = _ComfyStub()
    editor = _real_workflow_editor(stub)
    source = tmp_path / "move-source.png"
    Image.new("RGB", (100, 50), (200, 0, 0)).save(source)

    await editor.run(
        MediaEditJob(
            operation=OPERATION_MOVE_OBJECT,
            inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(source)),),
            params={"resolution": "2K", "prompt": "把画面里的红方块移到右上角"},
            output_path=str(tmp_path / "out" / "moved.png"),
        )
    )

    submitted = stub.body_at("/prompt")["prompt"]
    assert submitted["load_source"]["inputs"]["image"] == UPLOADED_NAME
    assert submitted["load_mask"]["inputs"]["image"] == UPLOADED_NAME, (
        "蒙版没注入 ⇒ load_mask 会拿 example_mask.png（6006 上不存在 ⇒ 400）"
    )
    assert submitted["pos"]["inputs"]["prompt"] == "把画面里的红方块移到右上角"
    assert stub.paths().count("/upload/image") == 2, "源图＋全图蒙版各传一次"


async def test_移物分辨率_变成真实最长边_默认二K不再被忽略(
    tmp_path: Path,
) -> None:
    """1K/2K/4K 分别落到 1024/2048/4096；三处图像消费者都走缩放后的图。"""
    for resolution, largest_size in (("1K", 1024), ("2K", 2048), ("4K", 4096)):
        stub = _ComfyStub()
        editor = _real_workflow_editor(stub)
        job = _move_object_job(tmp_path)
        job = MediaEditJob(
            operation=job.operation,
            inputs=job.inputs,
            params={**job.params, "resolution": resolution},
            output_path=job.output_path,
        )

        result = await editor.run(job)

        submitted = stub.body_at("/prompt")["prompt"]
        assert submitted["output_scale"]["inputs"]["largest_size"] == largest_size
        assert submitted["output_scale"]["inputs"]["image"] == ["image_scale", 0]
        for node_id, input_name in (("pos", "image1"), ("neg", "image1"), ("vae_encode", "pixels")):
            assert submitted[node_id]["inputs"][input_name] == ["output_scale", 0]
        assert "resolution" in result.applied_params
        assert "resolution" not in result.ignored_params


async def test_图片超分_缺省四倍_目标尺寸可选且单边按比例(
    tmp_path: Path,
) -> None:
    """RealESRGAN 后接目标尺寸：100×50 源图缺省 400×200；只给宽 512 ⇒ 512×256。"""
    cases = (
        ({}, 400, 200, ()),
        ({"target_width": 512}, 512, 256, ("target_width",)),
        ({"target_width": 640, "target_height": 480}, 640, 480, ("target_width", "target_height")),
    )
    for targets, width, height, applied in cases:
        stub = _ComfyStub()
        editor = _real_workflow_editor(stub)
        source = tmp_path / "enhance-source.png"
        from PIL import Image

        Image.new("RGB", (100, 50), (20, 40, 60)).save(source)
        result = await editor.run(
            MediaEditJob(
                operation=OPERATION_ENHANCE_IMAGE,
                inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(source)),),
                params={"tool_version": "professional", **targets},
                output_path=str(tmp_path / "out" / "enhanced.png"),
            )
        )

        submitted = stub.body_at("/prompt")["prompt"]
        assert submitted["resize"]["inputs"]["width"] == width
        assert submitted["resize"]["inputs"]["height"] == height
        assert submitted["resize"]["inputs"]["image"] == ["upscale", 0]
        assert submitted["save"]["inputs"]["images"] == ["resize", 0]
        for name in applied:
            assert name in result.applied_params
            assert name not in result.ignored_params


async def test_图片超分_缺省四倍超上限_等比夹取不破比例(tmp_path: Path) -> None:
    """P-449：2736×1536 ×4 = 10944×6144 超过 `ImageScale` 的 INT 上限 8192。

    stock ComfyUI 的 `ImageScale` 会把超限的宽**静默钳到 8192**（高不动）⇒
    实出 8192×6144，比例从 2736:1536 变成 4:3——货单"输出比例跟随源图"成了假话。
    派生默认值必须两维乘**同一个**因子缩进上限，允许 1px 取整误差。
    """
    from PIL import Image

    stub = _ComfyStub()
    editor = _real_workflow_editor(stub)
    source = tmp_path / "oversize-source.png"
    Image.new("RGB", (2736, 1536), (20, 40, 60)).save(source)

    await editor.run(
        MediaEditJob(
            operation=OPERATION_ENHANCE_IMAGE,
            inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(source)),),
            params={"tool_version": "professional"},
            output_path=str(tmp_path / "out" / "enhanced.png"),
        )
    )

    submitted = stub.body_at("/prompt")["prompt"]
    width = submitted["resize"]["inputs"]["width"]
    height = submitted["resize"]["inputs"]["height"]
    assert width <= 8192 and height <= 8192, (
        f"派生默认 {width}×{height} 超过 ImageScale 上限 8192——真实执行会被静默钳宽"
    )
    assert max(width, height) == 8192, "长边应正好顶到上限（等比夹取不额外缩小）"
    assert abs(height - round(width * 1536 / 2736)) <= 1, (
        f"夹取后比例漂了：{width}×{height} 宽高比 {width / height:.6f} ≠ "
        f"源图 {2736 / 1536:.6f}"
    )


async def test_图片超分_缺省四倍小图_不误夹(tmp_path: Path) -> None:
    """512×512 ×4 = 2048×2048 在上限内 ⇒ 一个像素都不许动（防夹取逻辑误伤小图）。"""
    from PIL import Image

    stub = _ComfyStub()
    editor = _real_workflow_editor(stub)
    source = tmp_path / "small-source.png"
    Image.new("RGB", (512, 512), (20, 40, 60)).save(source)

    await editor.run(
        MediaEditJob(
            operation=OPERATION_ENHANCE_IMAGE,
            inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(source)),),
            params={"tool_version": "professional"},
            output_path=str(tmp_path / "out" / "enhanced.png"),
        )
    )

    submitted = stub.body_at("/prompt")["prompt"]
    assert submitted["resize"]["inputs"]["width"] == 2048
    assert submitted["resize"]["inputs"]["height"] == 2048


async def test_图片超分_显式目标尺寸超上限_原样不夹(tmp_path: Path) -> None:
    """用户显式给 `target_width/height` 时**不夹**：他要多大就交多大。

    Why 单列：夹取只属于「缺省派生」这一格；把显式值也夹掉等于偷偷改用户输入。
    """
    from PIL import Image

    stub = _ComfyStub()
    editor = _real_workflow_editor(stub)
    source = tmp_path / "explicit-source.png"
    Image.new("RGB", (100, 50), (20, 40, 60)).save(source)

    await editor.run(
        MediaEditJob(
            operation=OPERATION_ENHANCE_IMAGE,
            inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(source)),),
            params={
                "tool_version": "professional",
                "target_width": 10944,
                "target_height": 6144,
            },
            output_path=str(tmp_path / "out" / "enhanced.png"),
        )
    )

    submitted = stub.body_at("/prompt")["prompt"]
    assert submitted["resize"]["inputs"]["width"] == 10944
    assert submitted["resize"]["inputs"]["height"] == 6144


def test_四舍五入_半进位_与前端Math_round同口径() -> None:
    """P-449：夹取里的 0.5 必须**向上**（前端 `Math.round` 口径）。

    Why 钉死：Python 内置 `round` 是银行家舍入——`round(2.5) == 2`；后端与前端
    各自实现同一夹取公式时，1px 分叉会让"界面显示的尺寸 ≠ 后端提交的尺寸"。
    """
    assert _round_half_up(2.5) == 3
    assert _round_half_up(3.5) == 4
    assert _round_half_up(2.4999) == 2
    assert _round_half_up(8192.0) == 8192


# ── E96-Ⅶ-18：文字编辑（text-edit）的双分支 ────────────────────────────
#
# 口径（B 案）：
# - 有 bbox ⇒ 框转蒙版（框内白＝可改，框外黑＝保留），与重绘同一判据；
# - 无 bbox ⇒ 不造假框、不空蒙版：补一张**全图白**（整图按提示词改），
#   与移物同一语义；
# - 工作流必须真声明 `mask` 落点：不声明就出网前响亮拒绝（不绕过重绘那条守卫）。


def _text_edit_job(tmp_path: Path, **params: Any) -> MediaEditJob:
    """一张 100×50 的红底源图 ＋ 文字编辑参数（默认只给 prompt＝整图分支）。"""
    from PIL import Image

    source = Image.new("RGB", (100, 50), (200, 0, 0))
    path = tmp_path / "text-source.png"
    source.save(path)
    return MediaEditJob(
        operation=OPERATION_TEXT_EDIT,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(path)),),
        params={"prompt": "把画面里的英文改成中文", **params},
        output_path=str(tmp_path / "text-edited.png"),
    )


def test_文字编辑_有框无蒙版_框转蒙版_框内白框外黑(tmp_path: Path) -> None:
    """有框分支走 `ensure_redraw_mask` 的同一判据：坐标对齐画面链输出。"""
    job = ensure_text_edit_mask(
        _text_edit_job(tmp_path, bbox={"x1": 0, "y1": 0, "x2": 499, "y2": 999})
    )
    size, mask = _mask_pixels(job)
    # 100×50 源图 → 画面链预置尺寸 (1456, 720)，左半白右半黑。
    assert size == (1456, 720)
    assert mask.getpixel((10, 25)) == (255, 255, 255)
    assert mask.getpixel((1300, 25)) == (0, 0, 0)


def test_文字编辑_无框_补全图白蒙版_不造假框(tmp_path: Path) -> None:
    """无框分支：整图可改（全白＝没有禁区），且**不往 params 里加 bbox**。

    为什么钉"不造假框"：假一个全图框会让下游以为用户框过；而这张蒙版的语义
    （整图参与去噪）恰好就是"按提示词改整张图"。
    """
    job = ensure_text_edit_mask(_text_edit_job(tmp_path))
    size, mask = _mask_pixels(job)
    assert size == (100, 50), "全图蒙版要与源图同尺寸"
    assert mask.convert("L").getextrema() == (255, 255), "整张蒙版必须全白"
    assert "bbox" not in job.params, "无框分支不许伪造一个框"


def test_文字编辑_已有蒙版_原样返回_不重复生成(tmp_path: Path) -> None:
    job = _text_edit_job(tmp_path)
    with_mask = MediaEditJob(
        operation=job.operation,
        inputs=job.inputs + (MediaInput(role=INPUT_ROLE_MASK, data_uri=PNG_DATA_URI),),
        params=job.params,
        output_path=job.output_path,
    )
    assert ensure_text_edit_mask(with_mask) is with_mask


def test_文字编辑_退化框_响亮抛错_不静默回整图(tmp_path: Path) -> None:
    """给了框却做不出蒙版 ⇒ 抛（与重绘同一条：不许静默退回整图重绘）。"""
    with pytest.raises(MediaEditNotConfiguredError):
        ensure_text_edit_mask(
            _text_edit_job(tmp_path, bbox={"x1": 5, "y1": 0, "x2": 5, "y2": 9})
        )


def test_非文字编辑_原样返回(tmp_path: Path) -> None:
    redraw = _redraw_job(tmp_path)
    assert ensure_text_edit_mask(redraw) is redraw


async def test_文字编辑本地轨_有框_上传蒙版并喂给load_mask(tmp_path: Path) -> None:
    """真工作流下：源图＋框蒙版各上传一次，蒙版注入 `load_mask`，提示词进 `pos.prompt`。"""
    stub = _ComfyStub()
    editor = _real_workflow_editor(stub)
    job = _text_edit_job(
        tmp_path, bbox={"x1": 0, "y1": 0, "x2": 499, "y2": 999}
    )

    result = await editor.run(job)

    submitted = stub.body_at("/prompt")["prompt"]
    assert submitted["load_source"]["inputs"]["image"] == UPLOADED_NAME
    assert submitted["load_mask"]["inputs"]["image"] == UPLOADED_NAME
    assert submitted["pos"]["inputs"]["prompt"] == "把画面里的英文改成中文"
    assert stub.paths().count("/upload/image") == 2
    # 框已被适配器消费成蒙版 ⇒ 不写死端节点、且回体报 bbox 生效。
    assert submitted["sink_bbox"]["inputs"]["values.a"] == {
        "x1": 0,
        "y1": 0,
        "x2": 0,
        "y2": 0,
    }
    assert "bbox" in result.applied_params
    assert "bbox" not in result.ignored_params


async def test_文字编辑本地轨_无框_上传全图白蒙版_走整图提示词(tmp_path: Path) -> None:
    """无框分支：不传 bbox，仍补全图白蒙版（否则 `load_mask` 用不存在的示例图 400）。"""
    stub = _ComfyStub()
    editor = _real_workflow_editor(stub)
    job = _text_edit_job(tmp_path)

    result = await editor.run(job)

    submitted = stub.body_at("/prompt")["prompt"]
    assert submitted["load_source"]["inputs"]["image"] == UPLOADED_NAME
    assert submitted["load_mask"]["inputs"]["image"] == UPLOADED_NAME
    assert submitted["pos"]["inputs"]["prompt"] == "把画面里的英文改成中文"
    # 源图 ＋ 适配器合成的全图白蒙版各传一次（全白＝整幅参与去噪）。
    assert stub.paths().count("/upload/image") == 2
    # bbox 从未进过作业：死端节点保持原值；回体不报框生效。
    assert submitted["sink_bbox"]["inputs"]["values.a"] == {
        "x1": 0,
        "y1": 0,
        "x2": 0,
        "y2": 0,
    }
    assert "bbox" not in result.applied_params
    assert result.applied_params == ("prompt",)


async def test_文字编辑_绑到不声明mask的工作流_出网前响亮拒绝且零请求(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 守卫不被新口绕过：工作流货单不声明 `mask` ⇒ `MediaEditUnsupportedError`。

    现场：把 text-edit 经测试选路缝绑到一条**没有 mask 落点**的工作流（同 FLUX3
    无框纯指令版的货单形状）。带框（或带蒙版）的作业必须在**出网之前**被拒：
    蒙版没有去处，注入必失败；"传上去但没人用"正是本族要根除的静默。
    """
    from canvas.media_editor_local import MASK_INPUT_UNSUPPORTED_MESSAGE
    from engines.workflow_library import WorkflowLibrary

    root = tmp_path / "comfyui-workflows"
    _write_workflow(
        root,
        "text_edit_no_mask",
        inputs={"image": "a.png", "text": ""},
        params={
            "source": {"node": "9", "input": "image"},
            "prompt": {"node": "9", "input": "text"},
        },
    )
    monkeypatch.setenv(
        _overrides_env_name(),
        json.dumps({OPERATION_TEXT_EDIT: "text_edit_no_mask"}),
    )
    stub = _ComfyStub()
    http = httpx.AsyncClient(transport=httpx.MockTransport(stub.handler))
    editor = LocalMediaEditor(library=WorkflowLibrary(root), client=_client(http))
    job = _text_edit_job(tmp_path, bbox={"x1": 0, "y1": 0, "x2": 499, "y2": 999})

    with pytest.raises(MediaEditUnsupportedError) as raised:
        await editor.run(job)

    assert str(raised.value) == MASK_INPUT_UNSUPPORTED_MESSAGE
    assert stub.requests == [], "拒绝要在出网之前：零上传、零提交"


# ── P-489：文字编辑＋框选 → 文字被遮挡（E99）────────────────────────────
#
# 现场：2048×1104 产物里「START TREK」的 S 左侧被一条**竖直矩形**切掉；同一张图
# **不框选**（全图白蒙版）就正常。
# 代码层与全图路径唯一的结构差：全图蒙版整张白、**没有边界**；框蒙版是**贴着
# bbox 的硬边矩形**——笔画越过边界的那一截留在蒙版外（不参与生成），成品上就是
# 一条直边把字切断。修法：文字编辑的框蒙版四边各外扩一圈（源图长边 2%，下限
# 8px），给越界笔画留出可生成的地方；重绘与全图路径不动。
#
# 契约在这里**独立写一遍**（不从实现 import 常量）：外扩量
# `max(8, round(0.02 × 源图长边))` 源图像素；外扩后再按画面链（FluxKontext
# 裁切缩放）映射到目标坐标。

TEXT_EDIT_MASK_PADDING_RATIO = 0.02
TEXT_EDIT_MASK_PADDING_MIN_PX = 8


def _text_edit_padding_px(size: tuple[int, int]) -> int:
    """文字编辑框蒙版的外扩量（源图像素）：长边 2%，小图保底 8px。

    四舍五入用 0.5 向上（与仓内 `_round_half_up` 同一口径）；不用 Python 的
    `round`——它是银行家舍入，换一组尺寸就会与实现分叉。
    """
    return max(
        TEXT_EDIT_MASK_PADDING_MIN_PX,
        int(TEXT_EDIT_MASK_PADDING_RATIO * max(size) + 0.5),
    )


def _assert_white_rect(actual: tuple[int, int, int, int], expected: tuple[int, int, int, int]) -> None:
    drift = tuple(a - e for a, e in zip(actual, expected))
    assert all(abs(offset) <= 1 for offset in drift), (
        f"蒙版白块与契约差超过 1px：mask={actual} 期望={expected} 差={drift}"
    )


def test_文字编辑_框蒙版四边外扩_框外笔画不被硬边切掉(tmp_path: Path) -> None:
    """P-489 红测：白块必须比用户框四边都大一圈（否则越界笔画被直边切断）。

    1000×500 源图 → 画面链预置尺寸 (1456, 720)，上下各裁 3px（规则见下方
    「蒙版与画面同坐标系」小节；目标尺寸与裁切偏移**硬编码**，实现改坏时本用例
    必须红）。框 {200,200,600,800} → 源图像素 (200,100,601,400)；外扩
    `max(8, round(0.02×1000)) = 20`px ⇒ (180,80,621,420)；映射到目标坐标：
    x=round(v×1456/1000)、y=round((v−3)×720/494) ⇒ (262, 112, 904, 608)。
    """
    from PIL import Image

    size = (1000, 500)
    target_size = (1456, 720)
    bbox = {"x1": 200, "y1": 200, "x2": 600, "y2": 800}
    source_path = tmp_path / "text-pad-source.png"
    Image.new("RGB", size, (200, 0, 0)).save(source_path)
    job = MediaEditJob(
        operation=OPERATION_TEXT_EDIT,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(source_path)),),
        params={"prompt": "把画面里的英文改成中文", "bbox": bbox},
        output_path=str(tmp_path / "text-padded.png"),
    )

    # 外扩契约：长边 1000 的 2% ＝ 20px（不是 8px 保底档）。
    assert _text_edit_padding_px(size) == 20

    mask_size, mask = _mask_pixels(ensure_text_edit_mask(job))
    assert mask_size == target_size
    _assert_white_rect(_white_bbox(mask), (262, 112, 904, 608))

    # 反证：不外扩（旧口径）的白块是 (291,141,875,579) —— 四边都更小，
    # 越界笔画就落在蒙版外、被直边切断（E99 记录里的 S）。
    unpadded = (291, 141, 875, 579)
    actual = _white_bbox(mask)
    assert actual[0] < unpadded[0], "左边必须越出用户框（给左越界笔画留地方）"
    assert actual[1] < unpadded[1], "上边必须越出用户框"
    assert actual[2] > unpadded[2], "右边必须越出用户框"
    assert actual[3] > unpadded[3], "下边必须越出用户框"


def test_文字编辑_框蒙版外扩_贴边框钳在源图内_不绕回(tmp_path: Path) -> None:
    """框贴着图边时外扩要**钳住**：白块从 (0,0) 起，不许绕到另一侧。

    100×50 源图、框 {0,0,300,300} → 源图像素 (0,0,30,15)；外扩 8px ⇒ (0,0,38,23)；
    映射（目标 1456×720，本轴不裁）⇒ (0, 0, 553, 331)。
    """
    from PIL import Image

    size = (100, 50)
    target_size = (1456, 720)
    bbox = {"x1": 0, "y1": 0, "x2": 300, "y2": 300}
    source_path = tmp_path / "text-edge-source.png"
    Image.new("RGB", size, (200, 0, 0)).save(source_path)
    job = MediaEditJob(
        operation=OPERATION_TEXT_EDIT,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(source_path)),),
        params={"prompt": "改成中文", "bbox": bbox},
        output_path=str(tmp_path / "text-edge.png"),
    )

    # 外扩契约：长边 100 的 2% ＝ 2px，被 8px 保底下限抬起。
    assert _text_edit_padding_px(size) == 8

    mask_size, mask = _mask_pixels(ensure_text_edit_mask(job))
    assert mask_size == target_size
    actual = _white_bbox(mask)
    assert actual[0] <= 1 and actual[1] <= 1, f"贴边框必须钳在 (0,0)：实得 {actual}"
    _assert_white_rect(actual, (0, 0, 553, 331))


def test_重绘_框蒙版不随文字编辑外扩_2026_10_17口径不变(tmp_path: Path) -> None:
    """P-489 边界：外扩只归文字编辑；重绘仍按 bbox 直接画蒙版。

    100×50 源图、框 {200,200,600,800} → 源图像素 (20,10,60,40)；映射到
    (1456, 720) ⇒ (291, 144, 874, 576)。
    """
    bbox = {"x1": 200, "y1": 200, "x2": 600, "y2": 800}
    job = _redraw_job(tmp_path, bbox)

    mask_size, mask = _mask_pixels(ensure_redraw_mask(job))
    assert mask_size == (1456, 720)
    _assert_white_rect(_white_bbox(mask), (291, 144, 874, 576))


# ── 蒙版与画面同坐标系 ────────────────────────────────────────────────
#
# 画面链 `FluxKontextImageScale`：先按目标宽高比中心裁切，再 lanczos 缩放到预置尺寸。
# 蒙版链 `ImageToMask → SetLatentNoiseMask → prepare_mask`：整帧 interpolate，不裁切。
# 两条链坐标系不同 ⇒ 框会偏几像素。下面用例钉的是**偏移量**本身；
#   改前读数：横图 P 差 y −4／+7；竖图 Q 差 x −6／+3（`content − mask`，单位＝目标图像素）。
#
# 目标尺寸与裁切偏移**硬编码**自 ComfyUI 的节点实现：
#   `comfy_extras/nodes_flux.py` 的 `PREFERRED_KONTEXT_RESOLUTIONS` /
#   `FluxKontextImageScale.execute`；`comfy/utils.py` 的 `common_upscale(crop="center")`。
# 不从被测实现 import 这两条规则，避免同义反复：实现改坏时这里必须红。

_AlignmentCase = tuple[
    str,
    tuple[int, int],
    dict[str, int],
    tuple[int, int],
    tuple[int, int],
    tuple[int, int, int, int],
]

_ALIGNMENT_CASES: tuple[_AlignmentCase, ...] = (
    # (名字, 源图尺寸, bbox(归一化), 目标尺寸, 裁切偏移, 改前 content−mask 四边偏移)
    (
        "横图 P（裁上下）",
        (1440, 900),
        {"x1": 300, "y1": 364, "x2": 700, "y2": 737},
        (1328, 800),
        (0, 16),
        (0, -4, 0, 7),
    ),
    (
        "竖图 Q（裁左右）",
        (900, 1440),
        {"x1": 296, "y1": 300, "x2": 600, "y2": 700},
        (800, 1328),
        (16, 0),
        (-6, 0, 3, 0),
    ),
)


def _source_box(size: tuple[int, int], bbox: dict[str, int]) -> tuple[int, int, int, int]:
    """归一化框 → 源图像素框（与 `_scale_bbox_coordinate` 同一判据，独立写一遍作对照）。"""

    def one(key: str, length: int) -> int:
        return max(0, min(length - 1, round(bbox[key] / BBOX_NORMALIZED_MAX * length)))

    return one("x1", size[0]), one("y1", size[1]), one("x2", size[0]), one("y2", size[1])


def _white_bbox(image: Any) -> tuple[int, int, int, int]:
    """白色区域的外接矩形（含端点；PIL 的 `getbbox` 返回半开区间）。"""
    binary = image.convert("L").point([0] * 128 + [255] * 128)
    left, upper, right, lower = binary.getbbox() or (0, 0, 0, 0)
    return left, upper, right - 1, lower - 1


def _white_rect_image(size: tuple[int, int], box: tuple[int, int, int, int]) -> Any:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", size, (0, 0, 0))
    ImageDraw.Draw(image).rectangle(box, fill=(255, 255, 255))
    return image


def _content_rect(
    size: tuple[int, int],
    box: tuple[int, int, int, int],
    target_size: tuple[int, int],
    crop_offset: tuple[int, int],
) -> tuple[int, int, int, int]:
    """画面链：同一个白框先中心裁切、再 lanczos 缩放到目标尺寸后的外接矩形。"""
    from PIL import Image

    x_offset, y_offset = crop_offset
    cropped = _white_rect_image(size, box).crop(
        (x_offset, y_offset, size[0] - x_offset, size[1] - y_offset)
    )
    return _white_bbox(cropped.resize(target_size, Image.Resampling.LANCZOS))


def _old_mask_rect(
    size: tuple[int, int],
    box: tuple[int, int, int, int],
    target_size: tuple[int, int],
) -> tuple[int, int, int, int]:
    """旧蒙版链：蒙版按源图尺寸画；`prepare_mask` 把整帧 bilinear 到潜空间（不裁切）。"""
    from PIL import Image

    return _white_bbox(
        _white_rect_image(size, box).resize(target_size, Image.Resampling.BILINEAR)
    )


@pytest.mark.parametrize(
    ("name", "size", "bbox", "target_size", "crop_offset", "old_offsets"),
    _ALIGNMENT_CASES,
)
def test_同一个框走蒙版链与画面链_矩形重合(
    name: str,
    size: tuple[int, int],
    bbox: dict[str, int],
    target_size: tuple[int, int],
    crop_offset: tuple[int, int],
    old_offsets: tuple[int, int, int, int],
    tmp_path: Path,
) -> None:
    """★ 本次修的那个量：框在蒙版里与在画面里的落点必须重合（≤1 像素）。

    改前这条会红：蒙版按源图尺寸画、整帧 interpolate，与画面的裁切缩放不同坐标系。
    """
    from PIL import Image

    source_path = tmp_path / f"source_{name}.png"
    Image.new("RGB", size, (200, 0, 0)).save(source_path)
    job = MediaEditJob(
        operation=OPERATION_REDRAW,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(source_path)),),
        params={"bbox": bbox},
        output_path=str(tmp_path / f"out_{name}.png"),
    )
    fixed = ensure_redraw_mask(job)
    mask_size, mask = _mask_pixels(fixed)
    assert mask_size == target_size, (
        f"{name}：蒙版该画在画面链的输出坐标系，实得 {mask_size} != {target_size}"
    )

    mask_rect = _white_bbox(mask)
    box = _source_box(size, bbox)
    content_rect = _content_rect(size, box, target_size, crop_offset)
    drift = tuple(mask - content for mask, content in zip(mask_rect, content_rect))
    assert all(abs(offset) <= 1 for offset in drift), (
        f"{name} 蒙版与画面错位超 1 像素：mask={mask_rect} content={content_rect} 差={drift}"
    )

    # 同一组框的改前读数（旧链整帧 interpolate）：必须完整重现，证明这条用例测的
    # 就是被修的那个偏移量，而不是换了一组数据。
    old_rect = _old_mask_rect(size, box, target_size)
    old_drift = tuple(content - old for content, old in zip(content_rect, old_rect))
    assert old_drift == old_offsets, (
        f"{name} 改前读数对不上：content−old_mask={old_drift}，登记值={old_offsets}"
    )


@pytest.mark.parametrize(
    ("size", "expected_target", "expected_crop"),
    (
        ((1440, 900), (1328, 800), (0, 16)),
        ((900, 1440), (800, 1328), (16, 0)),
        ((1024, 1024), (1024, 1024), (0, 0)),
        ((100, 50), (1456, 720), (0, 0)),
    ),
)
def test_kontext目标尺寸与中心裁切_逐字对齐远端节点(
    size: tuple[int, int], expected_target: tuple[int, int], expected_crop: tuple[int, int]
) -> None:
    """这两条规则**复制**自 ComfyUI 的节点实现（两处规则的唯一来源见 `media_editor_local.py`）。

    改坏了怎么红：有人改了预置表/裁切公式（或 ComfyUI 上游变了），目标尺寸或裁切
    偏移当场对不上——蒙版会再次和画面错位。
    """
    target_width, target_height = _kontext_target_size(*size)
    assert (target_width, target_height) == expected_target
    assert _kontext_center_crop(size[0], size[1], target_width, target_height) == expected_crop


def test_蒙版链保持_load_mask直连mask_to_mask() -> None:
    """前提：工作流一字不动 ⇒ 已提交的蒙版链与结构测试继续成立。

    ★ 同时钉住**货单绑定**——移物（以及重绘）靠 `source`／`mask`／
    `prompt` 三条绑定把输入送进这张图；货单漂一个字，本地轨就会重新拿不到蒙版
    （真机表现＝`Prompt outputs failed validation`）。
    """
    workflow_root = Path(__file__).resolve().parents[2] / "comfyui-workflows"
    workflow = json.loads((workflow_root / "qwen_image_edit.json").read_text(encoding="utf-8"))
    assert workflow["mask_to_mask"]["inputs"]["image"] == ["load_mask", 0]
    assert workflow["latent_mask"]["inputs"]["mask"] == ["mask_to_mask", 0]
    assert workflow["sampler"]["inputs"]["latent_image"] == ["latent_mask", 0]
    assert workflow["load_mask"]["class_type"] == "LoadImage"

    manifest = json.loads(
        (workflow_root / "qwen_image_edit.manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["params"]["source"] == {"node": "load_source", "input": "image"}
    assert manifest["params"]["mask"] == {"node": "load_mask", "input": "image"}
    assert manifest["params"]["prompt"] == {"node": "pos", "input": "prompt"}


# ── P-53：死参数说真话 ＋ 适配器过滤 ─────────────────────────────────
#
# 判据（e1 已拍板）：货单把真消费的参数留在 `params`、把不生效的搬进
# `ignored_params`（名字 → 用户可读原因）；本地适配器按货单分流：
# 真参数注入、被忽略的参数**不注入**并随回体上屏。


def _write_custom_workflow(
    root: Path,
    workflow_id: str,
    *,
    api: dict[str, Any],
    params: dict[str, Any],
    ignored: dict[str, str],
) -> None:
    """一条自定义提交格式图 ＋ 货单（P-53 的几张现场各有自己的节点形）。"""
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{workflow_id}.json").write_text(
        json.dumps(api, ensure_ascii=False), encoding="utf-8"
    )
    (root / f"{workflow_id}.manifest.json").write_text(
        json.dumps(
            {
                "title": workflow_id,
                "media_type": "image",
                "params": params,
                "ignored_params": ignored,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _custom_editor(root: Path, stub: _ComfyStub) -> LocalMediaEditor:
    from engines.workflow_library import WorkflowLibrary

    http = httpx.AsyncClient(transport=httpx.MockTransport(stub.handler))
    return LocalMediaEditor(library=WorkflowLibrary(root), client=_client(http))


_ENHANCE_API: dict[str, Any] = {
    "load_source": {"class_type": "LoadImage", "inputs": {"image": "example.png"}},
    "upscale": {
        "class_type": "ImageUpscaleWithModel",
        "inputs": {"image": ["load_source", 0]},
    },
    "save": {"class_type": "SaveImage", "inputs": {"images": ["upscale", 0]}},
    "sink_tool_version": {
        "class_type": "PrimitiveStringMultiline",
        "inputs": {"value": "professional"},
    },
    "sink_multiple": {"class_type": "PrimitiveFloat", "inputs": {"value": 0.0}},
}

_ENHANCE_IGNORED: dict[str, str] = {
    "tool_version": "本地轨固定使用 RealESRGAN ×4，画质档位仅云端轨生效",
    "multiple": "本地轨固定 ×4 放大，倍数设置仅云端轨生效",
}

_ERASE_API: dict[str, Any] = {
    "load_source": {"class_type": "LoadImage", "inputs": {"image": "example.png"}},
    "bbox_x1": {"class_type": "ComfyMathExpression", "inputs": {"values.a": {}}},
    "bbox_y1": {"class_type": "ComfyMathExpression", "inputs": {"values.a": {}}},
    "bbox_x2": {"class_type": "ComfyMathExpression", "inputs": {"values.a": {}}},
    "bbox_y2": {"class_type": "ComfyMathExpression", "inputs": {"values.a": {}}},
    "save": {"class_type": "SaveImage", "inputs": {"images": ["load_source", 0]}},
}

_ERASE_PARAMS: dict[str, Any] = {
    "source": {"node": "load_source", "input": "image"},
    "bbox": {
        "spots": [
            {"node": "bbox_x1", "input": "values.a"},
            {"node": "bbox_y1", "input": "values.a"},
            {"node": "bbox_x2", "input": "values.a"},
            {"node": "bbox_y2", "input": "values.a"},
        ]
    },
}

_ERASE_IGNORED: dict[str, str] = {
    "resolution": "本地轨按源图尺寸擦除，分辨率设置暂不生效",
    "aspect_ratio": "本地轨输出比例跟随源图，比例设置暂不生效",
}

_REDRAW_API: dict[str, Any] = {
    "load_source": {"class_type": "LoadImage", "inputs": {"image": "example.png"}},
    "load_mask": {"class_type": "LoadImage", "inputs": {"image": "example_mask.png"}},
    "mask_to_mask": {
        "class_type": "ImageToMask",
        "inputs": {"image": ["load_mask", 0], "channel": "red"},
    },
    "save": {"class_type": "SaveImage", "inputs": {"images": ["mask_to_mask", 0]}},
    "sink_bbox": {
        "class_type": "ComfyMathExpression",
        "inputs": {"values.a": {"x1": 0, "y1": 0, "x2": 0, "y2": 0}},
    },
    "sink_reference": {
        "class_type": "PrimitiveStringMultiline",
        "inputs": {"value": ""},
    },
}

_REDRAW_PARAMS: dict[str, Any] = {
    "source": {"node": "load_source", "input": "image"},
    "mask": {"node": "load_mask", "input": "image"},
}

_REDRAW_IGNORED: dict[str, str] = {
    "bbox": "框已在本地轨转成蒙版，不再写入工作流",
    "reference": "本地轨暂不支持参考图，请去掉该输入或切云轨",
}


async def test_超分带tool_version_被忽略_不写死端_sink(tmp_path: Path) -> None:
    """`tool_version` 是货单声明的**死参数**（落点指向不可达 `sink_*`）。

    本地轨必须：①收下不报错；②**不注入**（提交图里 sink 值保持工作流自带值）；
    ③回体 `ignored_params` 带上它和原因（上屏用）。
    """
    root = tmp_path / "comfyui-workflows"
    _write_custom_workflow(
        root,
        "realesrgan_enhance",
        api=_ENHANCE_API,
        params={"source": {"node": "load_source", "input": "image"}},
        ignored=_ENHANCE_IGNORED,
    )
    stub = _ComfyStub()
    editor = _custom_editor(root, stub)
    (tmp_path / "src.png").write_bytes(b"source-bytes")

    result = await editor.run(
        MediaEditJob(
            operation=OPERATION_ENHANCE_IMAGE,
            inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(tmp_path / "src.png")),),
            params={"tool_version": "max", "multiple": 2},
            output_path=str(tmp_path / "out" / "hd.png"),
        )
    )

    submitted = stub.body_at("/prompt")["prompt"]
    assert submitted["sink_tool_version"]["inputs"]["value"] == "professional", (
        "死参数的占位值不该被改写——写进去等于对用户谎称生效"
    )
    assert submitted["sink_multiple"]["inputs"]["value"] == 0.0
    assert result.ignored_params == _ENHANCE_IGNORED
    assert result.applied_params == ()


async def test_擦除单框_映射成bbox_四个落点都拿到框(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`bboxes` 单框 ⇒ 适配器映射成 `bbox`，四个落点各拿一份（本地轨一次 1 框）。

    ★ 产品默认擦除是 `flux3_klein_erase`
    （无框纯指令版，不声明 `bbox` 落点）⇒ 默认轨下框**不进提交图**、只如实 ignored。
    本用例钉的是**IOPaint 老分支**（适配器的 `bboxes→bbox` 四落点映射，撤法＝把
    `OPERATION_SPECS` 的擦除行改回 `iopaint_erase`），所以经选路缝显式钉回去；
    新默认下的"框不注入＋如实 ignored"由 `test_media_edit_p46_real_manifest_seam.py`
    与 `test_media_editor_flux3_all_image.py` 各自钉住。
    """
    _pin_erase_workflow(monkeypatch, "iopaint_erase")
    root = tmp_path / "comfyui-workflows"
    _write_custom_workflow(
        root,
        "iopaint_erase",
        api=_ERASE_API,
        params=_ERASE_PARAMS,
        ignored=_ERASE_IGNORED,
    )
    stub = _ComfyStub()
    editor = _custom_editor(root, stub)
    (tmp_path / "src.png").write_bytes(b"source-bytes")
    box = {"x1": 10, "y1": 20, "x2": 30, "y2": 40}

    result = await editor.run(
        MediaEditJob(
            operation=OPERATION_ERASE,
            inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(tmp_path / "src.png")),),
            params={"bboxes": [box], "resolution": "2K"},
            output_path=str(tmp_path / "out" / "erased.png"),
        )
    )

    submitted = stub.body_at("/prompt")["prompt"]
    for node_id in ("bbox_x1", "bbox_y1", "bbox_x2", "bbox_y2"):
        assert submitted[node_id]["inputs"]["values.a"] == box, node_id
    assert "bboxes" in result.applied_params, "用户给的 bboxes 被消费了，要在回体里报生效"
    assert result.ignored_params == {"resolution": _ERASE_IGNORED["resolution"]}


async def test_擦除多框_本地轨明确失败_不是201假成功(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """本地工作流一次只吃 1 个框：多框必须**响亮失败**，且一个请求都不发。

    ★ 产品默认擦除是
    `flux3_klein_erase`——无框纯指令版不消费框，多框**不拒**、随货单
    `ignored_params` 上屏（有意行为，`test_media_editor_flux3_all_image.py` 有专门用例）。本用例钉的是
    **IOPaint 老分支**的多框闸（撤法＝擦除行改回 `iopaint_erase`），所以经选路缝
    显式钉回去；否则"一个请求都不发"这条判据会被新默认的"多框照收"顶掉。
    """
    _pin_erase_workflow(monkeypatch, "iopaint_erase")
    root = tmp_path / "comfyui-workflows"
    _write_custom_workflow(
        root,
        "iopaint_erase",
        api=_ERASE_API,
        params=_ERASE_PARAMS,
        ignored=_ERASE_IGNORED,
    )
    stub = _ComfyStub()
    editor = _custom_editor(root, stub)
    (tmp_path / "src.png").write_bytes(b"source-bytes")
    box = {"x1": 10, "y1": 20, "x2": 30, "y2": 40}

    with pytest.raises(MediaEditUnsupportedError) as raised:
        await editor.run(
            MediaEditJob(
                operation=OPERATION_ERASE,
                inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(tmp_path / "src.png")),),
                params={"bboxes": [box, dict(box, x1=50)], "resolution": "2K"},
                output_path=str(tmp_path / "out" / "erased.png"),
            )
        )
    message = str(raised.value)
    assert "1 个框" in message
    assert "云轨" in message
    assert stub.requests == [], "拒绝要在出网之前"


async def test_重绘带框无蒙版_框进蒙版_不写sink_bbox_回体applied含bbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """重绘的 `bbox` 由适配器消费成蒙版：不注入、不碰 `sink_bbox`，回体报生效。

    ★ 产品默认（`flux3_klein_redraw`）**不声明
    `mask`** ⇒ 它**不按框生成蒙版**、`bbox` 只随货单 `ignored_params` 上屏
    （"框不进蒙版"另有一条 653P 用例钉住）。本用例钉的是适配器的**蒙版分支**
    （`consumes_mask=True`，撤法 `qwen_image_edit` 仍走它）⇒ 显式经选路缝钉回去。
    """
    _pin_redraw_workflow(monkeypatch, "qwen_image_edit")
    root = tmp_path / "comfyui-workflows"
    _write_custom_workflow(
        root,
        "qwen_image_edit",
        api=_REDRAW_API,
        params=_REDRAW_PARAMS,
        ignored=_REDRAW_IGNORED,
    )
    stub = _ComfyStub()
    editor = _custom_editor(root, stub)
    job = _redraw_job(tmp_path, {"x1": 0, "y1": 0, "x2": 499, "y2": 999})

    result = await editor.run(job)

    submitted = stub.body_at("/prompt")["prompt"]
    assert submitted["sink_bbox"]["inputs"]["values.a"] == {
        "x1": 0,
        "y1": 0,
        "x2": 0,
        "y2": 0,
    }, "重绘框已改走蒙版链，sink_bbox 是死端，不许再写"
    assert stub.paths().count("/upload/image") == 2, "源图 ＋ 适配器合成的蒙版各传一次"
    assert "bbox" in result.applied_params
    assert "bbox" not in result.ignored_params


async def test_重绘带参考图_本地轨响亮拒绝(tmp_path: Path) -> None:
    """`reference` 输入本地轨做不了——明确说「去掉该输入或切云轨」，且不出网。"""
    root = tmp_path / "comfyui-workflows"
    _write_custom_workflow(
        root,
        "qwen_image_edit",
        api=_REDRAW_API,
        params=_REDRAW_PARAMS,
        ignored=_REDRAW_IGNORED,
    )
    stub = _ComfyStub()
    editor = _custom_editor(root, stub)
    job = _redraw_job(tmp_path)

    with pytest.raises(MediaEditUnsupportedError) as raised:
        await editor.run(
            MediaEditJob(
                operation=OPERATION_REDRAW,
                inputs=job.inputs
                + (MediaInput(role=INPUT_ROLE_REFERENCE, data_uri=PNG_DATA_URI),),
                params=job.params,
                output_path=job.output_path,
            )
        )
    message = str(raised.value)
    assert "参考图" in message
    assert "云轨" in message
    assert stub.requests == []


async def test_重绘自带蒙版_框没被消费_如实报ignored且原因按本次实情(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """用户给了蒙版 ⇒ 框不参与任何一步：不许谎称"已转成蒙版"，要按本次实情说。

    ★ 产品默认（`flux3_klein_redraw`）下
    **带蒙版的作业在出网前就被拒**（`MASK_INPUT_UNSUPPORTED_MESSAGE`），到不了这条
    "原因改写"分支。那一条仍活着——它服务的是 `consumes_mask=True` 的工作流
    （撤法 `qwen_image_edit`）⇒ 本用例显式经选路缝钉回去，另有一条 653P 用例钉
    "带蒙版被拒、零请求"。
    """
    from canvas.media_editor_local import REDRAW_BBOX_WITH_MASK_IGNORED_REASON

    _pin_redraw_workflow(monkeypatch, "qwen_image_edit")
    root = tmp_path / "comfyui-workflows"
    _write_custom_workflow(
        root,
        "qwen_image_edit",
        api=_REDRAW_API,
        params=_REDRAW_PARAMS,
        ignored=_REDRAW_IGNORED,
    )
    stub = _ComfyStub()
    editor = _custom_editor(root, stub)
    job = _redraw_job(tmp_path)
    with_mask = MediaEditJob(
        operation=job.operation,
        inputs=job.inputs + (MediaInput(role=INPUT_ROLE_MASK, data_uri=PNG_DATA_URI),),
        params=job.params,
        output_path=job.output_path,
    )

    result = await editor.run(with_mask)

    assert "bbox" not in result.applied_params
    assert result.ignored_params["bbox"] == REDRAW_BBOX_WITH_MASK_IGNORED_REASON


# ── FLUX3 Klein（653P）：重绘默认＝无框纯指令版 ──────────────────────
#
# 判据全部来自**产品真件**（不是临时副本）：
# - `src/canvas/media_editor.py` 的 `OPERATION_SPECS`：重绘那行的
#   `local_workflow="flux3_klein_redraw"`；
# - `comfyui-workflows/flux3_klein_redraw.manifest.json`：`params` 只有
#   `source`／`image_paths`／`prompt`／`seed`；`bbox`／`mask`／`aspect_ratio` 在
#   `ignored_params`（"FLUX3 无框纯指令版不消费…"）；
# - `src/canvas/media_editor_local.py` 的 `_workflow_declares_param(workflow, "mask")`
#   ⇒ False ⇒ `_prepare_job(..., consumes_mask=False)`：**不按框生成蒙版**；
#   用户自带蒙版 ⇒ 出网前 `MediaEditUnsupportedError`（`MASK_INPUT_UNSUPPORTED_MESSAGE`）。
#
# 边界（不在本组断言之外当缺陷）：输出 latent 固定 1248×1248（B4a 官方空潜空间
# 管线）；`model_sampling` 宽高仍跟随源图（残余，真机看 shift）；
# `bbox` 令牌 FLUX3 不消费；权重不入包（gated 下载）。


async def test_653P_重绘默认flux3_只传源图_提示词注入_框与比例如实ignored(
    tmp_path: Path,
) -> None:
    """重绘默认走真工作流 `flux3_klein_redraw`：源图只传一次、提示词进 `raw.value`
    （B4b-1 起经上采样器进 `pos.text`）、`bbox`／`aspect_ratio` **不注入死端**且原因随回体上屏。"""
    stub = _ComfyStub()
    editor = _real_workflow_editor(stub)
    job = _redraw_job(tmp_path, {"x1": 10, "y1": 20, "x2": 30, "y2": 40})
    prompt = "把红底换成晚霞，保留原来的构图"
    job_with_prompt = MediaEditJob(
        operation=job.operation,
        inputs=job.inputs,
        params={**job.params, "prompt": prompt, "aspect_ratio": "16:9"},
        output_path=job.output_path,
    )

    result = await editor.run(job_with_prompt)

    submitted = stub.body_at("/prompt")["prompt"]
    assert submitted["load_source"]["inputs"]["image"] == UPLOADED_NAME, (
        "重绘只该把源图传上去——无框版不合成蒙版，第二张上传就是多传"
    )
    assert submitted["raw"]["inputs"]["value"] == prompt, (
        "提示词要真的落进上采样器的用户请求输入口（raw.value）"
    )
    assert submitted["pos"]["inputs"]["text"] == ["up", 0], (
        "正向编码要接上采样器输出，不许被注入写成字面量"
    )
    assert stub.paths().count("/upload/image") == 1, "源图恰传一次（不生成、也不传蒙版）"
    # 死端节点保持原值：写进去＝对用户谎称"框/比例生效了"。
    assert submitted["sink_bbox"]["inputs"]["value"] == ""
    assert submitted["sink_aspect_ratio"]["inputs"]["value"] == 0.0
    assert submitted["sink_mask"]["inputs"]["value"] == ""
    assert result.applied_params == ("prompt",)
    assert set(result.ignored_params) == {"bbox", "aspect_ratio"}
    assert "不消费框选区域" in result.ignored_params["bbox"]
    assert "固定输出 1248×1248（官方管线）" in result.ignored_params["aspect_ratio"]
    assert "该参数不生效" in result.ignored_params["aspect_ratio"]


async def test_653P_重绘默认flux3_带蒙版_出网前拒绝且零请求(
    tmp_path: Path,
) -> None:
    """FLUX3 无框版货单**不声明 `mask` 落点** ⇒ 用户带蒙版必须**出网前**响亮拒绝。

    为什么不是"收下不用"：那张蒙版没有去处，注入必失败；而"传上去但没人用"正是本族
    要根除的静默（用户会以为自己的选区生效了）。
    """
    from canvas.media_editor_local import MASK_INPUT_UNSUPPORTED_MESSAGE

    stub = _ComfyStub()
    editor = _real_workflow_editor(stub)
    job = _redraw_job(tmp_path)
    with_mask = MediaEditJob(
        operation=job.operation,
        inputs=job.inputs
        + (MediaInput(role=INPUT_ROLE_MASK, data_uri=PNG_DATA_URI),),
        params=job.params,
        output_path=job.output_path,
    )

    with pytest.raises(MediaEditUnsupportedError) as raised:
        await editor.run(with_mask)

    assert str(raised.value) == MASK_INPUT_UNSUPPORTED_MESSAGE
    assert stub.requests == [], "拒绝要在出网之前：零上传、零提交"


# ── P-488：透明源图 → 送模型前按显示口径合白底（E99）────────────────────
#
# 现场：分层产物 `Qwen-image-layers_00002_.png` 是 RGBA、背景 alpha=0（RGB=0）。
# ComfyUI 的 `LoadImage` 经 `InputImpl.VideoFromFile` 只取 RGB（alpha 单独
# 进 MASK），而 `flux3_klein_redraw` 的工作流**不消费 MASK** ⇒ alpha=0 的区域按
# RGB 0,0,0 当纯黑喂给模型，成品就是黑底；显示端是卡片 `<img class="bg-background">`
# （#f7f5f4 近白）⇒ 用户看到白底、模型收到黑底。判据：**送模型的那张 PNG** 透明区
# 必须是白（与显示同口径），不许再是 alpha=0 的黑。


def _transparent_png_data_uri() -> str:
    """4×4 RGBA：左上角一颗不透明红点，其余全透明（RGB=0, alpha=0，同 E99 输入）。"""
    from io import BytesIO

    from PIL import Image

    image = Image.new("RGBA", (4, 4), (0, 0, 0, 0))
    image.putpixel((0, 0), (200, 0, 0, 255))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


async def test_P488_重绘透明源图_送模型前合白底_透明区不变黑(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from io import BytesIO

    from PIL import Image

    from engines.comfyui_client import ComfyUIClient, UploadedFile

    uploaded: list[bytes] = []

    async def capture_upload(self, path, *, filename=None):
        uploaded.append(Path(path).read_bytes())
        return UploadedFile(name=UPLOADED_NAME, subfolder="", type="input")

    # 只截"上传那一刻的字节"：要验的正是**送进 ComfyUI 的那张图**。
    monkeypatch.setattr(ComfyUIClient, "upload_image", capture_upload)

    editor = _real_workflow_editor(_ComfyStub())
    await editor.run(
        MediaEditJob(
            operation=OPERATION_REDRAW,
            inputs=(
                MediaInput(role=INPUT_ROLE_SOURCE, data_uri=_transparent_png_data_uri()),
            ),
            params={
                "bbox": {"x1": 0, "y1": 0, "x2": 999, "y2": 999},
                "prompt": "飞船缩小一倍",
            },
            output_path=str(tmp_path / "out.png"),
        )
    )

    assert len(uploaded) == 1, "重绘源图恰传一次"
    with Image.open(BytesIO(uploaded[0])) as sent:
        assert sent.mode == "RGB", (
            "送模型的图不许再带 alpha——ComfyUI 会丢掉 alpha、把 alpha=0 的 RGB 当实色"
        )
        assert sent.getpixel((0, 0)) == (200, 0, 0), "不透明像素不许被改"
        assert sent.getpixel((3, 3)) == (255, 255, 255), (
            "透明区必须按显示口径合成白底（P-488：不许再被拍成黑底）"
        )


async def test_P488_重绘不透明源图_上传字节一个不改(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """没有透明通道的源图**不许被重编码**——这一步只修透明，不碰正常图。"""
    from io import BytesIO

    from PIL import Image

    from engines.comfyui_client import ComfyUIClient, UploadedFile

    buffer = BytesIO()
    Image.new("RGB", (3, 3), (12, 34, 56)).save(buffer, format="PNG")
    original = buffer.getvalue()
    data_uri = "data:image/png;base64," + base64.b64encode(original).decode("ascii")
    uploaded: list[bytes] = []

    async def capture_upload(self, path, *, filename=None):
        uploaded.append(Path(path).read_bytes())
        return UploadedFile(name=UPLOADED_NAME, subfolder="", type="input")

    monkeypatch.setattr(ComfyUIClient, "upload_image", capture_upload)

    editor = _real_workflow_editor(_ComfyStub())
    await editor.run(
        MediaEditJob(
            operation=OPERATION_REDRAW,
            inputs=(MediaInput(role=INPUT_ROLE_SOURCE, data_uri=data_uri),),
            params={"bbox": {"x1": 0, "y1": 0, "x2": 999, "y2": 999}, "prompt": "加点星光"},
            output_path=str(tmp_path / "out.png"),
        )
    )

    assert uploaded == [original], "不透明源图必须原样上传（不重编码、不改字节）"


def test_653P_工作流清单_含flux3_klein_t2i且可加载() -> None:
    """真目录列清单时 `flux3_klein_t2i` 必须在，且货单声明了它**真消费**的两格。

    `WorkflowLibrary.list_workflows` 的不变式是"列出来的每一条都 `load()` 得动"
    （见其 docstring）——所以这条同时证明新落盘的 5 条 API JSON 过得了格式闸
    （不是界面格式）。t2i 是这张盘上**唯一**真消费 `aspect_ratio` 的 FLUX3 条目，
    单独钉住它，防"清单里有名字、货单却是空壳"。
    """
    from engines.workflow_library import WorkflowLibrary

    summaries = WorkflowLibrary(_repo_workflow_root()).list_workflows()
    by_id = {item.workflow_id: item for item in summaries}
    assert "flux3_klein_t2i" in by_id
    t2i = by_id["flux3_klein_t2i"]
    assert t2i.media_type == MEDIA_TYPE_IMAGE
    assert t2i.display_name != "flux3_klein_t2i", "货单 title 要给得出显示名"

    manifest = json.loads(
        (_repo_workflow_root() / "flux3_klein_t2i.manifest.json").read_text(encoding="utf-8")
    )
    assert set(manifest["params"]) >= {"prompt", "aspect_ratio", "megapixels", "seed"}
    assert "resolution" in manifest["ignored_params"], (
        "t2i 不认单个 resolution 串——它必须留在 ignored_params 里如实上屏"
    )


# ── 测试/评估用的本地工作流选路缝（FLUX3 阶段 B）──────────────────────
#
# ★ 产品默认映射（`OPERATION_SPECS[*].local_workflow`）已把**重绘**切到
# `flux3_klein_redraw`（见 `media_editor.py` 的 `OPERATION_SPECS`）。
# 本缝继续保留：其余操作/新工作流仍可在同一份代码上做对照评估（上面那组"钉回
# `qwen_image_edit`"的用例也走它）。
# 阶段 B 要能在同一份代码上评估新工作流 ⇒ 只开一条 env 缝，缺省完全照旧。
# 非法配置必须**响亮失败**：静默回退默认＝"我明明设了覆盖，跑的却是旧工作流"。
#
# `resolve_local_workflow` 是**纯函数**（`environ` 可注入），所以前五条不走环境变量；
# 最后一条集成级用 `monkeypatch.setenv` 证 `_load_workflow` 真的走这条缝。


def _overrides_env_name() -> str:
    from canvas.media_editor_local import ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES

    return ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES


def _resolve_seam():
    from canvas.media_editor_local import resolve_local_workflow

    return resolve_local_workflow


def _erase_spec():
    from canvas.media_editor import OPERATION_SPECS

    return OPERATION_SPECS[OPERATION_ERASE]


def test_选路缝_缺省用产品默认() -> None:
    """不设 env（或空串）⇒ 一个字符都不改：返回 `OperationSpec.local_workflow`。"""
    resolve = _resolve_seam()
    spec = _erase_spec()
    assert resolve(spec, environ={}) == spec.local_workflow
    assert resolve(spec, environ={_overrides_env_name(): ""}) == spec.local_workflow


def test_选路缝_有效覆盖() -> None:
    resolve = _resolve_seam()
    spec = _erase_spec()
    environ = {
        _overrides_env_name(): json.dumps(
            {OPERATION_ERASE: "flux3_klein_eraser"}
        )
    }
    assert resolve(spec, environ=environ) == "flux3_klein_eraser"


def test_选路缝_非法JSON_响亮失败() -> None:
    resolve = _resolve_seam()
    with pytest.raises(MediaEditNotConfiguredError) as raised:
        resolve(_erase_spec(), environ={_overrides_env_name(): "{"})
    message = str(raised.value)
    assert _overrides_env_name() in message, "要说清是哪一格 env"
    assert "JSON" in message, "要说清错在哪"
    assert OPERATION_ERASE in message, "要给出正确的形状示例/可选值"


def test_选路缝_未知操作名_响亮失败() -> None:
    resolve = _resolve_seam()
    environ = {_overrides_env_name(): json.dumps({"no-such-op": "whatever"})}
    with pytest.raises(MediaEditNotConfiguredError) as raised:
        resolve(_erase_spec(), environ=environ)
    message = str(raised.value)
    assert _overrides_env_name() in message
    assert "no-such-op" in message
    assert OPERATION_ERASE in message, "要给出可选值，能照着改"


@pytest.mark.parametrize("workflow_id", ("", 123, None))
def test_选路缝_值不是非空字符串_响亮失败(workflow_id: object) -> None:
    resolve = _resolve_seam()
    environ = {
        _overrides_env_name(): json.dumps({OPERATION_ERASE: workflow_id})
    }
    with pytest.raises(MediaEditNotConfiguredError) as raised:
        resolve(_erase_spec(), environ=environ)
    message = str(raised.value)
    assert _overrides_env_name() in message
    assert OPERATION_ERASE in message
    assert "字符串" in message


class _RecordingLibrary:
    """假工作流库：只记 `load()` 收到的 id（集成级证 `_load_workflow` 真走缝）。"""

    root = "/fake/workflows"

    def __init__(self) -> None:
        self.loaded: list[str] = []

    def load(self, workflow_id: str) -> Any:
        self.loaded.append(workflow_id)
        return {"workflow_id": workflow_id}


def test_加载工作流_走测试缝_用覆盖id并告警(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """★ 判据是假库 `load()` 收到的 id——不是"函数返回了什么"。

    有效覆盖还必须留一行 warning（写明操作名与 id，声明产品默认未变）。
    """
    from canvas.media_editor_local import LocalMediaEditor

    library = _RecordingLibrary()
    editor = LocalMediaEditor(library=library)
    monkeypatch.setenv(
        _overrides_env_name(),
        json.dumps({OPERATION_ERASE: "flux3_klein_eraser"}),
    )
    caplog.set_level("WARNING")

    workflow = editor._load_workflow(_erase_spec())

    assert library.loaded == ["flux3_klein_eraser"], "加载的必须是覆盖后的 id"
    assert workflow == {"workflow_id": "flux3_klein_eraser"}
    warnings = [
        record.getMessage() for record in caplog.records if record.levelno >= 30
    ]
    assert any(
        "测试覆盖" in line
        and OPERATION_ERASE in line
        and "flux3_klein_eraser" in line
        and "产品默认未变" in line
        for line in warnings
    ), f"有效覆盖要留一行 warning，实得 {warnings!r}"


# ── P2/P3：坏配置的形状要响亮，且不许把 env 内容带上屏 ─────────────────
#
# 起因（e1 对 4d1c3099 的复核）：四类坏配置：
# - 重复键默认"后者胜出"＝静默，本缝不收；
# - 深层嵌套抛裸 `RecursionError`，到路由成了无码 500；
# - 非对象分支把整段 raw env 回显进 `user_message`——环境变量可能含凭据；
# - 路径穿越值没有判据（实际由 `WorkflowLibrary.load` 的文件名闸拒绝）。


def test_选路缝_纯空白_按未设处理() -> None:
    """纯空白与空串同一格（判据 `trim_text`：含 BOM 也算空白）——不许当成 JSON 报错。"""
    resolve = _resolve_seam()
    spec = _erase_spec()
    for raw in ("   ", "\t\r\n", "﻿", " \t﻿\n"):
        assert resolve(spec, environ={_overrides_env_name(): raw}) == spec.local_workflow


def test_选路缝_非对象_响亮失败且不回显整段raw() -> None:
    """非对象 = 配置写错。句子只许带**截断**引文：raw 可能混着凭据/长文本。"""
    secret = "SECRET-" + "A" * 400
    raw = json.dumps(secret)
    with pytest.raises(MediaEditNotConfiguredError) as raised:
        _resolve_seam()(_erase_spec(), environ={_overrides_env_name(): raw})
    message = str(raised.value)
    assert _overrides_env_name() in message, "要说清是哪一格 env"
    assert "str" in message, "要报实际类型"
    assert secret not in message, "raw env 不许整段进 HTTP 500 文案"
    assert "A" * 400 not in message, "截断上限要生效"


def test_选路缝_env值不是字符串_响亮失败且不回显值() -> None:
    """`Mapping` 的类型注解挡不住运行时的坏值（测试注入点）——同样不许回显。"""
    value: Any = object()
    with pytest.raises(MediaEditNotConfiguredError) as raised:
        _resolve_seam()(_erase_spec(), environ={_overrides_env_name(): value})
    message = str(raised.value)
    assert _overrides_env_name() in message
    assert "object" in message, "要报实际类型"
    assert repr(value) not in message, "非字符串 env 值同样不许回显"


def test_选路缝_重复键_响亮失败() -> None:
    """JSON 重复键默认让后者静默覆盖前者——本缝必须拒（`object_pairs_hook`）。"""
    raw = '{"%s": "first", "%s": "second"}' % (
        OPERATION_ERASE,
        OPERATION_ERASE,
    )
    with pytest.raises(MediaEditNotConfiguredError) as raised:
        _resolve_seam()(_erase_spec(), environ={_overrides_env_name(): raw})
    message = str(raised.value)
    assert _overrides_env_name() in message, "要说清是哪一格 env"
    assert OPERATION_ERASE in message, "要说清哪个键重复"
    assert "重复" in message
    assert "first" not in message and "second" not in message, "重复键分支只报名字，不回显值"


def test_选路缝_深层嵌套_响亮失败() -> None:
    """约 10 万层嵌套：json 解析器抛 `RecursionError`，必须归一成本族配置错。

    改坏它：删掉 `except RecursionError` ⇒ 裸 `RecursionError` 漏到路由，
    用户收到无码 500（本句就是要拦的那种）。
    """
    depth = 100_000
    raw = "[" * depth + "]" * depth
    with pytest.raises(MediaEditNotConfiguredError) as raised:
        _resolve_seam()(_erase_spec(), environ={_overrides_env_name(): raw})
    message = str(raised.value)
    assert _overrides_env_name() in message, "要说清是哪一格 env"
    assert "嵌套" in message, "要说清错因是嵌套过深"
    assert raw not in message, "这么长的 raw 自然不许回显"


@pytest.mark.parametrize(
    ("workflow_id", "expected_fragment"),
    (
        ("../outside_workflow", "路径分隔符"),
        (r"..\outside_workflow", "路径分隔符"),
        ("C:outside_workflow", "路径分隔符"),
        ("..", "不能是"),
        (".", "不能是"),
    ),
)
def test_选路缝_路径穿越值_真库拒绝(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    workflow_id: str,
    expected_fragment: str,
) -> None:
    """路径穿越值必须**拒绝**，判据按 `WorkflowLibrary.load` 的真实行为写。

    目录外真摆一条合法工作流：若 id 没被挡，`root / "../outside_workflow.json"`
    会命中它并**成功返回**——所以"抛 `MediaEditNotConfiguredError`"同时证明
    没有读到工作流目录以外的文件。拒绝原因由库的文件名闸给（分隔符／盘符／`.`／`..`），
    本缝把它原句包进"取不到"的配置错里。
    """
    from engines.workflow_library import WorkflowLibrary

    root = tmp_path / "comfyui-workflows"
    root.mkdir()
    (tmp_path / "outside_workflow.json").write_text(
        json.dumps({"9": {"class_type": "LoadImage", "inputs": {"image": "x.png"}}}),
        encoding="utf-8",
    )
    editor = LocalMediaEditor(library=WorkflowLibrary(root))
    monkeypatch.setenv(
        _overrides_env_name(), json.dumps({OPERATION_ERASE: workflow_id})
    )
    with pytest.raises(MediaEditNotConfiguredError) as raised:
        editor._load_workflow(_erase_spec())
    message = str(raised.value)
    assert repr(workflow_id) in message, "要说清是哪个 id"
    assert "取不到" in message
    assert expected_fragment in message, "判据要能对上库的真实拒绝原因"


# ── P-395：坏源图 → 领域错误（不许把 PIL 异常放出去）─────────────────────


def test_P395_坏文件路径_抛领域错误且码稳定(tmp_path: Path) -> None:
    """P-395：盘上是坏文件/改后缀的非图片。

    判据：`_source_image_size` 是本轨唯一读图口，它必须把 PIL 的
    `UnidentifiedImageError` 翻成 `MediaEditUnreadableImageError`；码稳定为
    `IMAGE_UNREADABLE`，且用户面文案不含 PIL 异常名。
    """
    bad_image = tmp_path / "photo.png"
    bad_image.write_bytes(b"this is not an image")

    with pytest.raises(MediaEditUnreadableImageError) as raised:
        _source_image_size(
            MediaInput(role=INPUT_ROLE_SOURCE, path=str(bad_image))
        )

    assert raised.value.code == "IMAGE_UNREADABLE"
    assert "这张图读不出来" in str(raised.value)
    assert "Unidentified" not in str(raised.value)
    assert "cannot identify image file" not in str(raised.value)
