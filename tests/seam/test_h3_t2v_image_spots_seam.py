r"""h3_t2v 首尾帧落点接缝：引擎参考素材形状 → 真货单注入 → 发活体（P-231 后端）。

## 这条接缝查什么

`image_paths` 从**生成载荷**一路走到**发活体**要跨两跳：

1. `comfyui_engine._reference_params`：把工作区里的图**传远端**，拿回执名当参数值。
   ★ 单件**解包成字符串**（`reference_params[key] = remote_names[0] if len == 1 else list`），
   多件保持列表——这是 `LoadImage.image` 吃单字符串、列表会被 ComfyUI 400 拒的由来；
2. `WorkflowLibrary.inject`：按**真货单** `h3_t2v.manifest.json` 的两个 `index` 落点
   （`load_first_frame.image` ← 第 0 项、`load_last_frame.image` ← 第 1 项）写进提交格式；
   没有这一项就**不写值并摘掉** `140:131`（`MiniMaxH3ImageToVideo`）上指向它的那条静态连线。

本文件钉的是**这两跳合起来**的行为：断言落在 `client.submit()` 真正收到的发活体上，
而不是注入函数的返回值上。

## 已有覆盖（先查账，本文件不重复那一层）

`tests/engines/test_h3_first_last_frame_wiring.py`（提交 `3fe0ed0c`）已经用真库、真货单
钉住**纯注入**那一层：0→首帧 / 1→尾帧、单张（字符串与单元素列表两种形状）、三张响亮失败、
没带图摘两条连线、货单落点与 manifest 的 index 字段一致。本文件**不重写**这些纯注入用例。

它没覆盖的是**拼接处**：`_reference_params` 的「单件解包成字符串 / 多件保持列表」与
货单两个 `index` 落点相遇时，是否仍按列表顺序分流；以及那条**三张图**的拒绝在引擎边界
会被折成什么（`WorkflowLibraryError` → `workflow-unusable` 回表）。两半各有测试，
合起来没有——本文件补这一格。

## 替身边界（只有网络那一头是替身）

- **真件**：`comfyui-workflows/h3_t2v.json`、`comfyui-workflows/h3_t2v.manifest.json`、
  真 `WorkflowLibrary.load/inject`、真 `ComfyUIGenerateEngine.submit_workflow`；
- **替身**：`_ScriptedRemote` 只实现 `upload_image`（回收据名）与 `submit`（回 prompt_id），
  两样都记账。**落点映射一个字节都没 mock**——断言对象就是真注入产出的发活体；
- **零真网**：不监听端口、不碰云端、不要 GPU。

## 不替产品改期望

- 三张图那一格：引擎**先上传**、再由 `inject` 拒绝（引擎不预判货单下标）。本文件断言
  上传真发生过，只为证明拒绝来自注入层、不是引擎提前拦——不是给"先传后拒"背书；
- `image_paths` 是**字符串**时，生产链路在引擎第 1 步就按「参考路径必须是数组」拒绝
  （`reference-paths-unsupported`），走不到 `inject`。库层对字符串的
  「第 0 项收下」语义只在单测里可达（`_select_indexed_item`），本文件把生产可达面钉死。

## 覆盖缺口（明写，别当全覆盖）

- **HTTP 层**：`POST /api/comfyui/workflows/{id}/run` 等路由的载荷折码不在本文件；
  `tests/server/` 已有数组级 `image_paths` 用例。
- **真 ComfyUI 执行**：上传回执的真名字由服务端定（`hub-<uuid>-…`），本文件用摆好的
  回执名；真机是否接受该工作流由 GPU 真跑验，不在接缝网内。
- **GPU 出片**：首尾帧真进 `MiniMaxH3ImageToVideo` 后的产物质量，本文件连一帧都不生成。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from engines.comfyui_client import SubmitResult, UploadedFile
from engines.comfyui_engine import (
    ENGINE_BACKEND,
    ERROR_CODE_REFERENCE_PATHS,
    ERROR_CODE_WORKFLOW_UNUSABLE,
    ComfyUIGenerateEngine,
    WorkflowSubmission,
)
from engines.workflow_library import WorkflowLibrary

# ── 真件坐标与契约字面量 ────────────────────────────────────────────────

_WORKFLOW_DIR: Final = Path(__file__).resolve().parents[2] / "comfyui-workflows"
_WORKFLOW_ID: Final = "h3_t2v"

_FIRST_FRAME_NODE: Final = "load_first_frame"
_LAST_FRAME_NODE: Final = "load_last_frame"
_CONSUMER_NODE: Final = "140:131"
_IMAGE_INPUT: Final = "image"
_FIRST_FRAME_INPUT: Final = "first_frame"
_LAST_FRAME_INPUT: Final = "last_frame"

_MEDIA_TYPE_VIDEO: Final = "video"
_PROMPT_ID: Final = "p-h3-frame-seam"
_RECEIPT_TYPE: Final = "input"
_REFERENCE_DIR: Final = "assets"
_REFERENCE_BYTES: Final = b"\x89PNG-h3-frame-seam"
_UNSET: Final = object()


# ── 替身：只替网络那一头 ────────────────────────────────────────────────


class _ScriptedRemote:
    """假 ComfyUI 远端：`upload_image` 按脚本回名字、`submit` 回一个 prompt_id。

    两个口子都记账：上传的源文件与发活体都留存下来、不做任何加工，供断言直接读**真注入产物**。
    没摆回执的上传、多余的发活各自当场炸——「这一步不该发生」靠它咬。
    """

    def __init__(self, receipt_names: Sequence[str]) -> None:
        self._receipt_names = list(receipt_names)
        self.uploaded: list[tuple[Path, str | None]] = []
        self.submitted: list[dict[str, Any]] = []

    async def upload_image(
        self, path: Path, *, filename: str | None = None
    ) -> UploadedFile:
        index = len(self.uploaded)
        if index >= len(self._receipt_names):
            raise AssertionError(
                f"假远端：只摆了 {len(self._receipt_names)} 份上传回执，"
                f"第 {index + 1} 发没有回执可回"
            )
        self.uploaded.append((path, filename))
        return UploadedFile(
            name=self._receipt_names[index], subfolder="", type=_RECEIPT_TYPE
        )

    async def submit(self, workflow_api: dict[str, Any]) -> SubmitResult:
        self.submitted.append(workflow_api)
        # `node_errors={}` 是 ComfyUI 成功回体的常态，P-232 口径按**非空**判失败。
        return SubmitResult(
            ok=True, prompt_id=_PROMPT_ID, error=None, node_errors={}
        )


# ── 小件 ────────────────────────────────────────────────────────────────


def _write_reference(workspace: Path, filename: str) -> str:
    """在工作区里落一张真图，回**相对路径**（工作区路径是载荷的产地形状）。"""
    path = workspace / _REFERENCE_DIR / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_REFERENCE_BYTES)
    return path.relative_to(workspace).as_posix()


def _payload(image_paths: Any = _UNSET) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "backend": ENGINE_BACKEND,
        "model_id": _WORKFLOW_ID,
    }
    if image_paths is not _UNSET:
        payload["image_paths"] = image_paths
    return payload


def _pristine_api() -> dict[str, Any]:
    """从盘上读出的工作流本体，未做任何改写——用来证明连线**本来在**、占位值**本来是什么**。"""
    path = _WORKFLOW_DIR / f"{_WORKFLOW_ID}.json"
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


async def _submit(
    workspace: Path,
    remote: _ScriptedRemote,
    payload: Mapping[str, Any],
) -> tuple[WorkflowSubmission | None, dict[str, Any] | None]:
    engine = ComfyUIGenerateEngine(
        library=WorkflowLibrary(root=_WORKFLOW_DIR),
        client=remote,  # type: ignore[arg-type] —— 替身只到本文件用到的两个口
        output_root=workspace,
    )
    return await engine.submit_workflow(payload, media_type=_MEDIA_TYPE_VIDEO)


# ── 1. 两张图：第 0 项首帧、第 1 项尾帧（按列表顺序）────────────────────


async def test_两张参考图_引擎回执名按列表顺序进首帧与尾帧(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    first = _write_reference(workspace, "first.png")
    last = _write_reference(workspace, "last.png")
    remote = _ScriptedRemote(["remote-first.png", "remote-last.png"])

    submission, failure = await _submit(
        workspace, remote, _payload([first, last])
    )

    assert failure is None
    assert submission is not None
    assert submission.task_id == _PROMPT_ID
    assert [path.name for path, _ in remote.uploaded] == ["first.png", "last.png"]
    assert len(remote.submitted) == 1

    api = remote.submitted[0]
    assert api[_FIRST_FRAME_NODE]["inputs"][_IMAGE_INPUT] == "remote-first.png"
    assert api[_LAST_FRAME_NODE]["inputs"][_IMAGE_INPUT] == "remote-last.png"
    # 两张都接上：静态连线**不许**被误摘（可选落点只在没有这一项时摘）。
    assert api[_CONSUMER_NODE]["inputs"][_FIRST_FRAME_INPUT] == [_FIRST_FRAME_NODE, 0]
    assert api[_CONSUMER_NODE]["inputs"][_LAST_FRAME_INPUT] == [_LAST_FRAME_NODE, 0]


# ── 2. 一张图：只接首帧，尾帧连线摘掉（引擎单件解包后的形状）───────────


async def test_单张参考图_只写首帧_尾帧连线被摘掉(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    only = _write_reference(workspace, "only.png")
    remote = _ScriptedRemote(["remote-only.png"])

    pristine = _pristine_api()
    # 先证 0：盘上这条连线本来在（否则"摘掉"是空口白话）。
    assert pristine[_CONSUMER_NODE]["inputs"][_LAST_FRAME_INPUT] == [
        _LAST_FRAME_NODE,
        0,
    ]

    submission, failure = await _submit(workspace, remote, _payload([only]))

    assert failure is None
    assert submission is not None
    assert len(remote.uploaded) == 1

    api = remote.submitted[0]
    assert api[_FIRST_FRAME_NODE]["inputs"][_IMAGE_INPUT] == "remote-only.png"
    # 尾帧没有这一项 ⇒ 不写值、摘连线。节点本体留着（孤立节点不参与执行/校验），
    # 它自己的静态占位值也不被改写——只是再也到不了官方节点。
    assert _LAST_FRAME_INPUT not in api[_CONSUMER_NODE]["inputs"]
    assert _LAST_FRAME_NODE in api
    assert (
        api[_LAST_FRAME_NODE]["inputs"][_IMAGE_INPUT]
        == pristine[_LAST_FRAME_NODE]["inputs"][_IMAGE_INPUT]
    )


# ── 3. 三张图：多出来的项没有落点（引擎折成 workflow-unusable）──────────


async def test_三张参考图_多出来的项没有落点_引擎响亮失败(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    paths = [_write_reference(workspace, f"{name}.png") for name in ("a", "b", "c")]
    remote = _ScriptedRemote(["remote-a.png", "remote-b.png", "remote-c.png"])

    submission, failure = await _submit(workspace, remote, _payload(paths))

    assert submission is None
    assert failure is not None
    assert failure["ok"] is False
    assert failure["error_code"] == ERROR_CODE_WORKFLOW_UNUSABLE

    message = failure["error"]
    assert isinstance(message, str)
    # 引擎只加前缀，判词文字不被改写（断言锁同一段措辞，不是"等价"）。
    assert "带了 3 项" in message
    assert "前 2 项的去处" in message
    assert "多出来的 1 项没有落点" in message
    assert _WORKFLOW_ID in message

    # 拒绝发生在**上传之后**：引擎不预判货单下标，三发上传都真发生过；发活一发没发。
    assert len(remote.uploaded) == 3
    assert remote.submitted == []


# ── 4. 没给 image_paths：两条静态连线都摘掉（t2v 不许占位图生效）────────


async def test_没给image_paths_两条静态连线都摘掉_占位图不生效(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    remote = _ScriptedRemote([])
    pristine = _pristine_api()
    assert pristine[_CONSUMER_NODE]["inputs"][_FIRST_FRAME_INPUT] == [
        _FIRST_FRAME_NODE,
        0,
    ]
    assert pristine[_CONSUMER_NODE]["inputs"][_LAST_FRAME_INPUT] == [
        _LAST_FRAME_NODE,
        0,
    ]

    submission, failure = await _submit(workspace, remote, _payload())

    assert failure is None
    assert submission is not None
    assert remote.uploaded == []
    assert len(remote.submitted) == 1

    api = remote.submitted[0]
    assert _FIRST_FRAME_INPUT not in api[_CONSUMER_NODE]["inputs"]
    assert _LAST_FRAME_INPUT not in api[_CONSUMER_NODE]["inputs"]
    # 两个 LoadImage 节点还在，各自的静态值也没被改写（只是不可达）。
    assert _FIRST_FRAME_NODE in api
    assert _LAST_FRAME_NODE in api
    assert (
        api[_FIRST_FRAME_NODE]["inputs"][_IMAGE_INPUT]
        == pristine[_FIRST_FRAME_NODE]["inputs"][_IMAGE_INPUT]
    )
    assert (
        api[_LAST_FRAME_NODE]["inputs"][_IMAGE_INPUT]
        == pristine[_LAST_FRAME_NODE]["inputs"][_IMAGE_INPUT]
    )


# ── 5. 负控：字符串 image_paths 在生产链第 1 步就被拒 ────────────────────


async def test_image_paths是字符串_引擎第1步就拒_不上传不发活(tmp_path: Path) -> None:
    """库层 `_select_indexed_item` 会把字符串当"只有第 0 项"，但生产链路到不了那里
    ——`_reference_params` 先按「参考路径必须是数组」把整张载荷拒掉（形状校验先于
    任何一发上传）。本用例钉的是**生产可达语义**，不是库层单测语义。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    remote = _ScriptedRemote([])

    submission, failure = await _submit(workspace, remote, _payload("a.png"))

    assert submission is None
    assert failure is not None
    assert failure["ok"] is False
    assert failure["error_code"] == ERROR_CODE_REFERENCE_PATHS
    message = failure["error"]
    assert isinstance(message, str)
    assert "必须是路径数组" in message
    assert "str" in message

    # 外部输入先校验再处理：形状不对时上传与发活**一发都没发生**。
    assert remote.uploaded == []
    assert remote.submitted == []
