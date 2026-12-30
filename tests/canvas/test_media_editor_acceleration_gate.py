"""超分前置码：BSA 状态明确不可用时，出网前抛 503 四键体。"""

from __future__ import annotations

from pathlib import Path

import pytest

from canvas.media_editor import (
    INPUT_ROLE_SOURCE,
    OPERATION_REMOVE_BACKGROUND,
    OPERATION_SUPER_RESOLUTION,
    PRECONDITION_CODE_ACCELERATION_MISSING,
    MediaEditJob,
    MediaEditPreconditionError,
    MediaInput,
)
from canvas.media_editor_local import LocalMediaEditor
from comfyui_backend.acceleration_check import AccelerationStatus


def _video_job(tmp_path: Path) -> MediaEditJob:
    source = tmp_path / "src.mp4"
    source.write_bytes(b"source-bytes")
    return MediaEditJob(
        operation=OPERATION_SUPER_RESOLUTION,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(source)),),
        output_path=str(tmp_path / "out" / "upscaled.mp4"),
    )


async def test_bsa明确不可用时超分在出网前拒绝(tmp_path: Path) -> None:
    editor = LocalMediaEditor(
        acceleration_status=lambda: AccelerationStatus(
            bsa=False, sage=True, triton=True, detail="bsa missing"
        )
    )

    with pytest.raises(MediaEditPreconditionError) as raised:
        await editor.run(_video_job(tmp_path))

    assert raised.value.code == PRECONDITION_CODE_ACCELERATION_MISSING
    assert raised.value.status_code == 503
    assert raised.value.hint


def test_前置码经路由映射为503四键体() -> None:
    """路由已有 `_precondition_error_response`；新错误码必须进同一四键体，不另造形状。"""
    import json

    from server.routers.media_edit import _precondition_error_response

    response = _precondition_error_response(
        MediaEditPreconditionError.acceleration_missing()
    )
    assert response is not None
    assert response.status_code == 503
    body = json.loads(response.body)
    assert body == {
        "ok": False,
        "code": PRECONDITION_CODE_ACCELERATION_MISSING,
        "message": "视频超分需要加速件，但当前运行时未安装或不可用",
        "hint": "请安装包含 BSA 加速件的运行时后再试；其他编辑功能不受影响。",
    }


async def test_默认读取状态文件_bsa_false_出网前拒绝(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """K8 牙：不注入 lambda，走真实 `_default_acceleration_status` 的读文件路径。"""
    import json

    data_dir = tmp_path / "data"
    status_dir = data_dir / "comfyui" / "backend"
    status_dir.mkdir(parents=True)
    (status_dir / "acceleration-status.json").write_text(
        json.dumps(
            {"bsa": False, "sage": True, "triton": True, "detail": "bsa missing"},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("STARDUST_DATA_DIR", str(data_dir))
    called: list[str] = []
    monkeypatch.setattr(
        LocalMediaEditor,
        "_comfy_client",
        lambda self: called.append("client") or (_ for _ in ()).throw(
            AssertionError("超分前置拒绝后不许建 Comfy 客户端")
        ),
    )

    editor = LocalMediaEditor()  # 默认 provider，不注入 acceleration_status
    with pytest.raises(MediaEditPreconditionError) as raised:
        await editor.run(_video_job(tmp_path))

    assert raised.value.code == PRECONDITION_CODE_ACCELERATION_MISSING
    assert called == []


async def test_默认状态读取经to_thread不在主线程(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """规则1：默认 provider 的 read_text 不许占事件循环线程；injected 也走同一跳。"""
    import threading

    from comfyui_backend.acceleration_check import AccelerationStatus

    seen: list[threading.Thread] = []

    def _fake_read(_root: Path) -> AccelerationStatus:
        seen.append(threading.current_thread())
        return AccelerationStatus(bsa=False, sage=True, triton=True, detail="bsa missing")

    monkeypatch.setenv("STARDUST_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(
        "comfyui_backend.acceleration_check.read_acceleration_status", _fake_read
    )

    editor = LocalMediaEditor()
    with pytest.raises(MediaEditPreconditionError) as raised:
        await editor.run(_video_job(tmp_path))

    assert raised.value.code == PRECONDITION_CODE_ACCELERATION_MISSING
    assert seen, "默认状态 provider 没有被调用"
    assert seen[0] is not threading.main_thread(), "状态读取仍在主线程"


def test_状态文件缺失返回None(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from canvas.media_editor_local import _default_acceleration_status

    monkeypatch.setenv("STARDUST_DATA_DIR", str(tmp_path / "empty"))
    assert _default_acceleration_status() is None


def test_状态文件坏JSON返回None(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from canvas.media_editor_local import _default_acceleration_status

    data_dir = tmp_path / "data"
    status_dir = data_dir / "comfyui" / "backend"
    status_dir.mkdir(parents=True)
    (status_dir / "acceleration-status.json").write_text("{not-json", encoding="utf-8")
    monkeypatch.setenv("STARDUST_DATA_DIR", str(data_dir))
    assert _default_acceleration_status() is None


async def test_普通编辑不被bsa_false误伤(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    data_dir = tmp_path / "data"
    status_dir = data_dir / "comfyui" / "backend"
    status_dir.mkdir(parents=True)
    (status_dir / "acceleration-status.json").write_text(
        json.dumps({"bsa": False, "sage": True, "triton": True, "detail": "bsa"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("STARDUST_DATA_DIR", str(data_dir))
    source = tmp_path / "src.png"
    source.write_bytes(b"source")
    job = MediaEditJob(
        operation=OPERATION_REMOVE_BACKGROUND,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(source)),),
        output_path=str(tmp_path / "out" / "result.png"),
    )

    from canvas.media_editor import MediaEditNotConfiguredError

    with pytest.raises(MediaEditNotConfiguredError):
        await LocalMediaEditor().run(job)
