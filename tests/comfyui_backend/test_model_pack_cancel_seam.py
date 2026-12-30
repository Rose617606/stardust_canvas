"""模型包取消 seam：真下载器 ＋ 真 `cancel_event`（不 mock 被测逻辑）。

## 为什么另起一件

`tests/comfyui_backend/test_model_pack.py` 的取消用例
注入的假下载器**只收 `progress`**。于是 `ModelPackManager._supports_keyword` 判定
`_download_accepts_cancel = False`，manager 走「老假件」分支——取消最多在**文件边界**
生效。真下载器 `download_model_file` 的块间中断路径（`_copy_file_url` 的
`cancel_event` 检查、`.part` 清理、`os.replace` 提交）测试覆盖为零。

## 这条测试怎么做到「真」

- 不用假下载器：`_RealDownloaderProbe.__call__` 直接调 `download_model_file`，
  真正的分块读写、断点、`.part` 清理与终态提交全部在真实现里跑；
- 观察层只做两件事：记录 worker 传进来的 `cancel_event`；把 progress 转给块间闸。
  闸让 worker 在**第一块写完后**停住，主线程此时调用 `manager.cancel()` 再放行——
  这样取消发生在真下载循环的块间，而不是文件边界；
- 文件源是 `tmp_path` 下的本机 `file://` 分块读取：不联网、不下 86.5GB。

## 契约出处

`src/comfyui_backend/model_pack.py` 的 `ModelPackManager.cancel` /
`_cancel_locked` / `_run_install` 与 `download_model_file` 的 docstring：
取消收口为 `phase=cancelled` / `state=cancelled`，错误体 `code=cancelled`、
`retryable=False`；只清当前 `.part`，已提交的终态文件不删。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from comfyui_backend.constants import DOWNLOAD_CHUNK_SIZE
from comfyui_backend.model_pack import (
    MODEL_PHASE_CANCELLED,
    MODEL_STATE_CANCELLED,
    ModelPackFile,
    ModelPackManager,
    download_model_file,
)

CANCELLED_CODE = "cancelled"
CANCELLED_MESSAGE = "下载已取消"
GATE_TIMEOUT_SEC = 5.0
SECTION_TIMEOUT_SEC = 5.0
OPERATION_ID = "op-cancel-seam"
PACK_ID = "image"
PACK_KIND = "image"
PACK_LABEL = "图像"
LICENSE = "Apache-2.0"


def _write_source(tmp_path: Path, name: str, content: bytes) -> Path:
    source_dir = tmp_path / "sources"
    source_dir.mkdir(parents=True, exist_ok=True)
    path = source_dir / name
    path.write_bytes(content)
    return path


def _file_entry(
    name: str,
    source: Path,
    size_bytes: int,
    target_subdir: str,
) -> dict[str, Any]:
    return {
        "file": name,
        "url": source.as_uri(),
        "sizeBytes": size_bytes,
        "targetSubdir": target_subdir,
        "license": LICENSE,
    }


def _write_manifest(tmp_path: Path, files: list[dict[str, Any]]) -> Path:
    payload = {
        "schemaVersion": 1,
        "packs": [
            {
                "id": PACK_ID,
                "kind": PACK_KIND,
                "label": PACK_LABEL,
                "files": files,
            }
        ],
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class _ChunkGate:
    """块间闸：worker 报到目标文件的目标字节数后停住，等主线程取消并放行。

    Why 闸放在 progress 回调：manager 不暴露下载实现内部的钩子；注入的观察器只做
    「观察 ＋ 阻塞」，取消判据仍由真下载循环检查 `cancel_event` 得出。
    """

    def __init__(self, trigger_file: str, trigger_bytes: int) -> None:
        self._trigger_file = trigger_file
        self._trigger_bytes = trigger_bytes
        self.reached = threading.Event()
        self.release = threading.Event()
        self.observations: list[tuple[str, int]] = []
        self._blocked = False

    def observe(self, file_name: str, written: int) -> None:
        self.observations.append((file_name, written))
        if (
            self._blocked
            or file_name != self._trigger_file
            or written < self._trigger_bytes
        ):
            return
        self._blocked = True
        self.reached.set()
        # 超时也放行：宁可让用例在断言上红，也不把 worker 永久挂死。
        self.release.wait(timeout=GATE_TIMEOUT_SEC)


class _RealDownloaderProbe:
    """真下载器 ＋ 观察层：记录 worker 传入的 `cancel_event`，progress 转给块间闸。

    Why 不替换 `download_model_file`：分块读写、`.part` 清理、终态 `os.replace`
    与取消判据都是被测逻辑，必须在真实现里跑；这里只记录参数与中转回调。
    """

    def __init__(self, gate: _ChunkGate | None = None) -> None:
        self._gate = gate
        self.cancel_events: dict[str, threading.Event | None] = {}

    def __call__(
        self,
        model_file: ModelPackFile,
        destination: str | Path,
        *,
        progress: Callable[[int], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Path:
        self.cancel_events[model_file.file] = cancel_event

        def observed(written: int) -> None:
            if progress is not None:
                progress(written)
            if self._gate is not None:
                self._gate.observe(model_file.file, written)

        return download_model_file(
            model_file,
            destination,
            progress=observed,
            cancel_event=cancel_event,
        )


def _manager(
    tmp_path: Path,
    files: list[dict[str, Any]],
    download_impl: _RealDownloaderProbe,
    *,
    models_root: Path,
) -> ModelPackManager:
    return ModelPackManager(
        _write_manifest(tmp_path, files),
        models_root=models_root,
        download_impl=download_impl,
        operation_id_factory=lambda: OPERATION_ID,
    )


def _run_to_cancel(
    manager: ModelPackManager,
    gate: _ChunkGate,
) -> tuple[str, dict[str, Any]]:
    """启动 install，等 worker 停到块间，置取消并放行；返回 (operationId, 终态快照)。"""
    operation_id = manager.install()
    try:
        assert gate.reached.wait(GATE_TIMEOUT_SEC), "worker 没有下载到目标文件的块间"
        assert manager.cancel() == operation_id
    finally:
        gate.release.set()
    snapshot = manager.wait(SECTION_TIMEOUT_SEC)
    return operation_id, snapshot


def test_真下载器在块间收到cancel_event且只清当前part保留已提交文件(
    tmp_path: Path,
) -> None:
    """第一件提交完成后取消第二件：真下载循环停在块间，已提交文件字节不动。"""
    first_name = "first.safetensors"
    second_name = "second.safetensors"
    first_content = b"first-file" * 10  # 100 B < 一个块：第一个文件一次读完即提交
    second_content = b"B" * (DOWNLOAD_CHUNK_SIZE * 4)
    first_source = _write_source(tmp_path, "first.bin", first_content)
    second_source = _write_source(tmp_path, "second.bin", second_content)

    gate = _ChunkGate(second_name, DOWNLOAD_CHUNK_SIZE)
    probe = _RealDownloaderProbe(gate)
    models_root = tmp_path / "models"
    manager = _manager(
        tmp_path,
        [
            _file_entry(
                first_name, first_source, len(first_content), "diffusion_models"
            ),
            _file_entry(second_name, second_source, len(second_content), "loras"),
        ],
        probe,
        models_root=models_root,
    )

    first_target = models_root / "diffusion_models" / first_name
    second_target = models_root / "loras" / second_name
    second_part = second_target.with_name(f"{second_name}.part")

    _, snapshot = _run_to_cancel(manager, gate)
    manager.shutdown()

    # ① worker 收到的就是 manager 置位的那个真 Event（不是只收 progress 的老假件路径）
    assert set(probe.cancel_events) == {first_name, second_name}
    second_event = probe.cancel_events[second_name]
    assert isinstance(second_event, threading.Event)
    assert second_event.is_set(), "worker 的下载调用没有收到已置位的 cancel_event"

    # ② 取消确实停在块间：第二个文件只报了一块，没有被下完
    second_observations = [
        written for name, written in gate.observations if name == second_name
    ]
    assert second_observations == [DOWNLOAD_CHUNK_SIZE]

    # ③ 收口形状按真后端字段断言
    assert snapshot["state"] == MODEL_STATE_CANCELLED
    operation = snapshot["operation"]
    assert operation is not None
    assert operation["phase"] == MODEL_PHASE_CANCELLED
    assert operation["finishedAt"] is not None
    assert operation["currentFile"] == f"loras/{second_name}"
    assert operation["bytesDone"] < operation["bytesTotal"]
    error = operation["error"]
    assert error is not None
    assert error["code"] == CANCELLED_CODE
    assert error["message"] == CANCELLED_MESSAGE
    assert error["retryable"] is False
    assert error["phase"] == MODEL_PHASE_CANCELLED

    # ④ 已提交的完整文件保留；当前操作的目标与 `.part` 都不落盘
    assert first_target.read_bytes() == first_content
    assert not second_target.exists()
    assert not second_part.exists()


def test_取消只清当前操作的part_不动已装文件与别的part(tmp_path: Path) -> None:
    """预置已装文件与无关 `.part`：取消只清当前文件的分片，其余保持不动。"""
    installed_name = "installed.safetensors"
    current_name = "current.safetensors"
    untouched_name = "untouched.safetensors"
    installed_content = b"I" * 64
    current_content = b"C" * (DOWNLOAD_CHUNK_SIZE * 2)
    untouched_content = b"U" * 32
    stale_part_content = b"stale-part-bytes"

    installed_source = _write_source(tmp_path, "installed.bin", installed_content)
    current_source = _write_source(tmp_path, "current.bin", current_content)
    untouched_source = _write_source(tmp_path, "untouched.bin", untouched_content)

    models_root = tmp_path / "models"
    installed_target = models_root / "vae" / installed_name
    installed_target.parent.mkdir(parents=True, exist_ok=True)
    installed_target.write_bytes(installed_content)
    untouched_target = models_root / "vae" / untouched_name
    untouched_part = untouched_target.with_name(f"{untouched_name}.part")
    untouched_part.write_bytes(stale_part_content)

    gate = _ChunkGate(current_name, DOWNLOAD_CHUNK_SIZE)
    probe = _RealDownloaderProbe(gate)
    manager = _manager(
        tmp_path,
        [
            _file_entry(
                installed_name, installed_source, len(installed_content), "vae"
            ),
            _file_entry(current_name, current_source, len(current_content), "loras"),
            _file_entry(
                untouched_name, untouched_source, len(untouched_content), "vae"
            ),
        ],
        probe,
        models_root=models_root,
    )

    current_target = models_root / "loras" / current_name
    current_part = current_target.with_name(f"{current_name}.part")

    _, snapshot = _run_to_cancel(manager, gate)
    manager.shutdown()

    assert snapshot["state"] == MODEL_STATE_CANCELLED
    assert probe.cancel_events[current_name] is not None

    # 已装文件字节不变：取消不碰任何终态模型文件
    assert installed_target.read_bytes() == installed_content
    # 只清当前操作的 `.part`
    assert not current_target.exists()
    assert not current_part.exists()
    # 无关 `.part` 不被误删（内容也不变），且未被误当成本次下载
    assert untouched_part.is_file()
    assert untouched_part.read_bytes() == stale_part_content
    assert not untouched_target.exists()

    # 状态快照按磁盘事实回报：已装仍是已装，无关分片只算 partialBytes
    files = {
        item["file"]: item for item in snapshot["packs"][0]["files"]
    }
    assert files[installed_name]["installed"] is True
    assert files[untouched_name]["partialBytes"] == len(stale_part_content)
