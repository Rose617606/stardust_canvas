"""模型包续传起步 seam：进度预置（P-173）与首请求超时后重试（P-174）。

## 出处

2026-10-23 下载链路集成验证记录 **第 3 节** 缺陷清单（真机链路：单件
`qwen_image_vae.safetensors`，`.part` 断点 30,146,560 B）：

- **D1 / P-173**：续传起步阶段 `operation.bytesDone` 不预置已有 `.part` 字节。
  真跑一次：重启续传后盘上已有 30,146,560 B（11.88%），operation 进度却从 0 报起，
  直到第一块响应字节落盘才追平（持续 66.4 s）。
- **D2 / P-174**：首请求 60 s 超时偏紧。真跑一遍：第一请求 `URLError`，第二次自动重试
  带 `Range` → 206 成功；本次把这条重试路径钉成用例（**当前真跑一遍就是绿的**，
  见下方「P-174 口径」）。

## P-173 怎么造「续传起步」

`tests/comfyui_backend/test_model_pack_cancel_seam.py` 的同一路子：**真下载器**
（`download_model_file`）＋ 假 opener，观察层只做「记录 ＋ 放行」，不替换被测逻辑。
盘上预置 1,000 B 的 `.part`；假 opener 在**请求已发出、响应字节尚未到达**时读一次
`manager.status()["operation"]["bytesDone"]`——这正是真机里 60 s 「0%」窗口的同形。
期望：这一刻 `bytesDone` 已经 ≥ 已有 `.part` 字节数（续传起步就该从断点报起）。

## P-173 修复（xfail 已摘）

产品 `model_pack.py` 在续传起步预置 `operation.bytes_done`（`file://` 排除），
`tests/...test_model_pack_resume_progress.py` 的 P-173 用例随之**摘掉
`xfail(strict=True)` 转普通用例**——摘标记即"转绿"的证据；若它再变红，说明预置
逻辑回退。

## P-174 口径（先跑一遍，别把绿写成红）

探针跑出来（同一件 1,000 B `.part`）：第一次 opener 抛 `URLError`
（`urllib.error.URLError` 是 `OSError` 子类，被 `download_model_file` 的 OSError
分支收口为可重试 `download-failed`），第二次请求头 `Range: bytes=1000-`、状态 206、
补满到目标大小、无 `.part` 残留、进度从未回落到 0。

⇒ **重试路径本身当前已经成立**，所以本测试不为它挂 `xfail(strict=True)`
（strict xfail 在用例变绿时会 XPASS 判红，那是假账）。本测试把这条路径钉成常驻
回归用例。P-174 的真缺陷是**首请求 60 s 超时预算**（环境相关、发生在
`_default_opener` 的 `timeout=` 上），在单测层不可观测——不写「断言常量值」那种
假红；是否调参由**项目决策**定，不擅自调参。
"""

from __future__ import annotations

import json
import threading
import urllib.error
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pytest

from comfyui_backend.model_pack import (
    MODEL_STATE_INSTALLED,
    ModelPackFile,
    ModelPackManager,
    download_model_file,
)

PART_BYTES = 1_000
TOTAL_BYTES = 10_000
# 前后两段字节不同：最终内容比对能证明「已有分片没被重下覆盖」。
CONTENT = b"A" * PART_BYTES + b"B" * (TOTAL_BYTES - PART_BYTES)
MODEL_NAME = "local.safetensors"
TARGET_SUBDIR = "vae"
MODEL_URL = "https://example.invalid/local.safetensors"
LICENSE = "Apache-2.0"
OPERATION_ID = "op-resume-progress"

# 事件闸的等待上限：宁可让用例在断言上红，也不把 worker 永久挂死。
GATE_TIMEOUT_SEC = 5.0
WAIT_TIMEOUT_SEC = 5.0


def _no_sleep(_seconds: float) -> None:
    """重试退避在单测里立即返回，不真的睡 2 s/4 s。"""


class _FakeResponse:
    """最小响应面：只实现 `_fetch_to_part` 用到的 status/read/close。"""

    def __init__(self, status: int, payload: bytes) -> None:
        self.status = status
        self._payload = payload
        self._position = 0

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            size = len(self._payload) - self._position
        chunk = self._payload[self._position : self._position + size]
        self._position += len(chunk)
        return chunk

    def close(self) -> None:
        return None


def _write_manifest(tmp_path: Path) -> Path:
    payload = {
        "schemaVersion": 1,
        "packs": [
            {
                "id": "image",
                "kind": "image",
                "label": "图像",
                "files": [
                    {
                        "file": MODEL_NAME,
                        "url": MODEL_URL,
                        "sizeBytes": TOTAL_BYTES,
                        "targetSubdir": TARGET_SUBDIR,
                        "license": LICENSE,
                    }
                ],
            }
        ],
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _spec() -> ModelPackFile:
    return ModelPackFile(
        file=MODEL_NAME,
        url=MODEL_URL,
        size_bytes=TOTAL_BYTES,
        target_subdir=TARGET_SUBDIR,
        license=LICENSE,
    )


def _seed_part(target: Path) -> Path:
    part = target.with_name(f"{target.name}.part")
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(CONTENT[:PART_BYTES])
    return part


def test_p173_续传起步时operation的bytesDone应预置已有part字节(
    tmp_path: Path,
) -> None:
    """第一请求在飞（响应字节未到）时，`bytesDone` 就该 ≥ 已有 `.part` 字节数。"""
    models_root = tmp_path / "models"
    target = models_root / TARGET_SUBDIR / MODEL_NAME
    part = _seed_part(target)

    request_seen = threading.Event()
    release = threading.Event()
    observations: list[dict[str, Any]] = []

    def opener(url: str, headers: Mapping[str, str]) -> _FakeResponse:
        # 请求已发出、响应字节尚未到达：与真机续传首请求的 0% 窗口同形。
        snapshot = manager.status()
        operation = snapshot["operation"]
        observations.append(
            {
                "url": url,
                "headers": dict(headers),
                "bytesDone": operation["bytesDone"],
                "bytesTotal": operation["bytesTotal"],
            }
        )
        request_seen.set()
        # 超时也放行：断言红不该变成 worker 挂死。
        release.wait(timeout=GATE_TIMEOUT_SEC)
        return _FakeResponse(206, CONTENT[PART_BYTES:])

    def download_impl(
        model_file: ModelPackFile,
        destination: str | Path,
        *,
        progress: Callable[[int], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Path:
        # 真下载器：分块续传、Range、`.part` 提交都走产品实现，这里只换传输端。
        return download_model_file(
            model_file,
            destination,
            opener=opener,
            progress=progress,
            cancel_event=cancel_event,
            sleep_impl=_no_sleep,
        )

    manager = ModelPackManager(
        _write_manifest(tmp_path),
        models_root=models_root,
        download_impl=download_impl,
        operation_id_factory=lambda: OPERATION_ID,
    )

    try:
        manager.install()
        assert request_seen.wait(GATE_TIMEOUT_SEC), "假 opener 未被调用"
    finally:
        release.set()

    final = manager.wait(WAIT_TIMEOUT_SEC)
    manager.shutdown()

    # 先钉住「harness 与产品其余部分都成立」，失败才只会落在进度预置这一条上。
    assert final["state"] == MODEL_STATE_INSTALLED
    assert target.read_bytes() == CONTENT
    assert not part.exists()
    assert len(observations) == 1
    # 真机同形：续传首请求就带 Range，且是从 `.part` 末尾起算，不是从 0。
    assert observations[0]["headers"].get("Range") == f"bytes={PART_BYTES}-"

    # P-173 断言：续传一开始（响应字节未到）bytesDone 就应 ≥ 已有 `.part` 字节数。
    assert observations[0]["bytesDone"] >= PART_BYTES, (
        "续传起步 progress 未预置已有 .part 字节："
        f"bytesDone={observations[0]['bytesDone']}，盘上已有 {PART_BYTES} B"
    )


def test_p174_首请求URLError后重试仍按Range续传且不从头下(
    tmp_path: Path,
) -> None:
    """首请求超时抛 `URLError`：第二请求必须带 `Range`、拿 206、不从 0 重下。"""
    destination = tmp_path / "models" / TARGET_SUBDIR / MODEL_NAME
    part = _seed_part(destination)

    calls: list[dict[str, Any]] = []

    def opener(url: str, headers: Mapping[str, str]) -> _FakeResponse:
        # 记录每次请求发出时盘上分片的真实字节数（失败请求不得毁掉已有分片）。
        calls.append({"headers": dict(headers), "partBytes": part.stat().st_size})
        if len(calls) == 1:
            # 真机记录 D2：首请求等待约 60 s 未拿到响应头，urlopen 抛 URLError。
            raise urllib.error.URLError("timed out")
        return _FakeResponse(206, CONTENT[PART_BYTES:])

    progress: list[int] = []
    result = download_model_file(
        _spec(),
        destination,
        opener=opener,
        max_attempts=3,
        sleep_impl=_no_sleep,
        progress=progress.append,
    )

    assert len(calls) == 2, "首请求超时后应自动重试一次"
    # 第一请求本来就带 Range（真机同样如此）；失败后分片按原值保留。
    assert calls[0]["headers"].get("Range") == f"bytes={PART_BYTES}-"
    assert calls[0]["partBytes"] == PART_BYTES
    # 第二请求不从 0 开始：Range 起点仍是已有 `.part` 的末尾。
    assert calls[1]["headers"].get("Range") == f"bytes={PART_BYTES}-"
    assert calls[1]["partBytes"] == PART_BYTES

    assert result == destination
    assert destination.read_bytes() == CONTENT  # 已有前缀 A 未被覆盖，后缀 B 补满
    assert not part.exists(), "提交后不应残留 `.part`"
    # 进度全程没有回落到 0（「不从头重下」的进度面证据）。
    assert progress, "下载过程没有任何进度回调"
    assert min(progress) >= PART_BYTES
