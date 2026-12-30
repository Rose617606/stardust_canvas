"""★ P-172 lane：补齐 ticker/barrier 覆盖（11 站），与既有三例同一套判据。

## 为什么有这一份

P-172 的 14 个站点已全部移出事件循环，但既有三个判据文件里
**ticker 只覆盖 3/14**（A1 `get_by_path`、A7 `os.replace`、A10 `bucket_pcm_int16`）。
ident 只证明"函数在别的线程"，不证明"await 期间事件循环真的在转"——
判据要求 ident＋ticker 双阈值。本文件给其余 11 站各补一条 ticker：

| 站 | 入口 | 被观察的阻塞调用 | 用例 |
|---|---|---|---|
| A2 | `fork_rename_op` | `vault.get_by_path`（同步 SELECT） | `test_fork_rename_get_by_path_…` |
| A3 | `duplicate_op` | `vault.enroll_asset`（长临界区） | `test_duplicate_enroll_asset_…` |
| A4 | `adopt_files_op` | `vault.enroll_asset` | `test_adopt_enroll_asset_…` |
| A5 | `adopt_files_op` | `os.path.realpath` ×2（工作区根） | `test_adopt_workspace_realpath_…` |
| A6 | `buffer_delete` | `Path.mkdir` | `test_buffer_delete_mkdir_…` |
| A8 | `get_video_playback_for_absolute_path` | `os.utime`（缓存命中触摸） | `test_视频流_utime_…` |
| A9 | `generate_video_stream` | `os.rename`（临名→正式名） | `test_视频流_rename_…` |
| B1 | `restore` | `os.replace`（改名回去） | `test_restore_replace_…` |
| B2 | `promote` | `shutil.rmtree` | `test_promote_rmtree_…` |
| B3 | `scan_residuals` | `shutil.rmtree` | `test_scan_residuals_rmtree_…` |
| B4 | `_delete_asset_by_api` | `file_ops._vault_delete_by_path`（SQLite 写） | `test_delete_asset_by_api_vault写_…` |

A1／A7／A10 已由既有文件覆盖，这里**不重复**（也不改那三个文件——它们的
内容保持 pristine）。

## 判据（与既有三例逐项同阈值）

- 把该站实际调用的阻塞函数换成假件：**进入即开窗、sleep 0.06s、返回即关窗**；
- loop 上开 ticker，**只对未关闭的窗口**计 tick（不是全局计时）；
- 每个窗口 `ticks >= 3` 才算 `await` 真的让出了事件循环。直调版本把 loop
  卡满 60ms，该窗口必然是 0 tick。

## 边界（照实说）

假件只咬**标准库/现成缝**（假 vault 的两个方法、`os.path.realpath`、模块级
`Path`、`os.replace`／`shutil.rmtree`／`os.utime`／`os.rename`、
`file_ops._vault_delete_by_path`），不断言产品侧新助手名——开发线怎么合并
`to_thread` 都不影响这里。A5 的两个 realpath 若将来合并成一次 `to_thread`
也合法：判据是"每个在飞窗口都 >= 3 tick"，不钉窗口数。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

import pytest

from canvas import file_ops, undo, video_stream_service
from canvas.ffmpeg_tools import ENV_FFMPEG_PATH
from canvas.undo import META_JSON_NAME, TrashBuffer
from canvas.video_stream_service import (
    MODE_TRANSCODE,
    VideoPlaybackStrategy,
    VideoStream,
)

_TICKER_INTERVAL_SECONDS = 0.01
_SLOW_CALL_SECONDS = 0.06
_MIN_TICKS_DURING_AWAIT = 3

_FAKE_FFMPEG = "fake-ffmpeg-for-tests"


# ── ticker/窗口判据 ────────────────────────────────────────────────


class _WindowRecord:
    """一次慢件调用的在飞窗口：`closed` 之后 ticker 不再计这一格。"""

    __slots__ = ("ticks", "closed")

    def __init__(self) -> None:
        self.ticks = 0
        self.closed = False


class _TickerProbe:
    """loop 上的 ticker ＋ 慢件自己开关的窗口（与既有三例同风格、同阈值）。

    Why 窗口记账而不是全局计时：全局 tick 会把"测试前面那些正常的 await"
    也算进去，直调版本照样能凑够 3 次。只有**慢件在飞期间**由 ticker 攒的
    tick 才是"await 让出了循环"的证据。
    """

    def __init__(self) -> None:
        self.windows: list[_WindowRecord] = []
        self._stopped = threading.Event()
        self._task: asyncio.Task[None] | None = None

    def sleep_only(self) -> None:
        """进入即开窗、sleep 0.06s、返回即关窗（假件本体）。"""
        window = _WindowRecord()
        self.windows.append(window)
        try:
            time.sleep(_SLOW_CALL_SECONDS)
        finally:
            window.closed = True

    def slow(self, call: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """开窗慢段跑完后再转调真身；真身自身不计入窗口。"""
        self.sleep_only()
        return call(*args, **kwargs)

    async def _tick(self) -> None:
        while not self._stopped.is_set():
            await asyncio.sleep(_TICKER_INTERVAL_SECONDS)
            for window in list(self.windows):
                if not window.closed:
                    window.ticks += 1

    async def __aenter__(self) -> _TickerProbe:
        self._task = asyncio.create_task(self._tick())
        await asyncio.sleep(0)  # 让 ticker 先进入第一段 sleep
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        self._stopped.set()
        assert self._task is not None
        await self._task

    def assert_every_window_ticked(self, label: str) -> None:
        assert self.windows, f"{label} 的慢件没被调用——哨兵无牙，这一格不能算过"
        thin = [
            (index + 1, window.ticks)
            for index, window in enumerate(self.windows)
            if window.ticks < _MIN_TICKS_DURING_AWAIT
        ]
        assert not thin, (
            f"{label} 的 {_SLOW_CALL_SECONDS}s 慢件窗口里事件循环只转了 {thin} 次"
            f"（窗口序号, ticks；期望每次 >= {_MIN_TICKS_DURING_AWAIT}）"
            "——await 没有真正让出循环"
        )


# ── 共用替身 ────────────────────────────────────────────────────────


class _EnrolledOutcome:
    """与真 outcome 形状对齐（调用方只读 `kind` 与 `record["id"]`）。"""

    kind = "enrolled"
    record = {"id": "asset-1"}


class _SlowEnrollVault:
    """`enroll_asset` 慢件：入册长临界区换成 60ms 窗口。"""

    def __init__(self, probe: _TickerProbe) -> None:
        self._probe = probe
        self.calls: list[tuple[str, Any]] = []

    def enroll_asset(self, abs_path: str, metadata: Any = None) -> _EnrolledOutcome:
        self.calls.append((abs_path, metadata))
        self._probe.sleep_only()
        return _EnrolledOutcome()


class _RecordingStack:
    """逆操作栈替身：只记 push，不落盘。"""

    def __init__(self) -> None:
        self.pushes: list[Any] = []

    def push(self, workspace_root: str, op: Any) -> None:
        self.pushes.append(op)


class _RecordingTrash:
    """`trash_item` 的最小替身：只记调用，不碰系统回收站。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def trash_item(self, abs_path: str) -> None:
        self.calls.append(abs_path)


def _service() -> TrashBuffer:
    """不绑 workspace / assets：需要的能力守卫两支都跳过。"""
    return TrashBuffer(trash=_RecordingTrash(), workspace=None, assets=None)


def _seed_entry(
    service: TrashBuffer,
    workspace_root: str,
    uuid: str,
    *,
    original_path: str,
    payload: str = "payload",
) -> Path:
    """造一个缓冲条目：`<ws>/.stardust/trash/<uuid>/<file>` ＋ meta。"""
    entry_dir = Path(service.entry_dir_for(workspace_root, uuid))
    entry_dir.mkdir(parents=True, exist_ok=True)
    (entry_dir / "a.txt").write_text(payload, encoding="utf-8")
    (entry_dir / META_JSON_NAME).write_text(
        json.dumps({"originalPath": original_path}), encoding="utf-8"
    )
    return entry_dir


# ══════════════════════════════════════════════════════════════════════
# A2–A4：file_ops 的三处同步调用
# ══════════════════════════════════════════════════════════════════════


async def test_fork_rename_get_by_path_慢件期间事件循环仍在转(
    tmp_path: Path,
) -> None:
    """A2：`fork_rename_op` 的 `vault.get_by_path`（同步 SELECT）。

    行不存在 ⇒ 查完立刻抛，正好只观察这一跳。
    """

    class _SlowMissingVault:
        def __init__(self, probe: _TickerProbe) -> None:
            self._probe = probe
            self.calls: list[str] = []

        def get_by_path(self, rel_path: str) -> None:
            self.calls.append(rel_path)
            self._probe.sleep_only()
            return None

    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    probe = _TickerProbe()
    vault = _SlowMissingVault(probe)

    async with probe:
        with pytest.raises(file_ops.FileOpAssetNotFoundError):
            await file_ops.fork_rename_op(vault, tmp_path, "a.txt", "b.txt")

    assert vault.calls == ["a.txt"], "慢件没被调用——哨兵无牙"
    probe.assert_every_window_ticked("fork_rename_op vault.get_by_path")


async def test_duplicate_enroll_asset_慢件期间事件循环仍在转(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A3：`duplicate_op` 的 `vault.enroll_asset`（哈希＋撞名重试＋全局写锁）。"""
    monkeypatch.setattr(file_ops, "operation_stack", _RecordingStack())
    (tmp_path / "a.png").write_bytes(b"not-really-a-png")
    probe = _TickerProbe()
    vault = _SlowEnrollVault(probe)

    async with probe:
        result = await file_ops.duplicate_op(vault, tmp_path, ["a.png"])

    assert result["duplicated"][0]["id"] == "asset-1"
    assert vault.calls, "慢件没被调用——哨兵无牙"
    probe.assert_every_window_ticked("duplicate_op vault.enroll_asset")


async def test_adopt_enroll_asset_慢件期间事件循环仍在转(tmp_path: Path) -> None:
    """A4：`adopt_files_op` 最后一步的 `vault.enroll_asset`（同目录支）。"""
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "photo.png").write_bytes(b"not-really-a-png")
    probe = _TickerProbe()
    vault = _SlowEnrollVault(probe)

    async with probe:
        result = await file_ops.adopt_files_op(
            vault, tmp_path, ["sub/photo.png"], str(tmp_path), None
        )

    assert result["paths"] == ["sub/photo.png"]
    assert vault.calls, "慢件没被调用——哨兵无牙"
    probe.assert_every_window_ticked("adopt_files_op vault.enroll_asset")


async def test_adopt_workspace_realpath_慢件期间事件循环仍在转(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A5：`adopt_files_op` 里两次 `os.path.realpath(工作区根)`。

    只给**工作区根那一串**开窗（`_probe_adopt_sources` / 目的地子目录的
    realpath 不匹配）；每个窗口都要 >= 3 tick，因此把其中任一次改回直调
    都会让那一格变 0。产品若把两次合并成一次 `to_thread`，窗口数变 1、仍然过。
    """
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "photo.png").write_bytes(b"not-really-a-png")
    workspace_base = os.path.normpath(os.path.abspath(str(tmp_path)))
    original_realpath = os.path.realpath
    probe = _TickerProbe()

    def slow_realpath(path: Any, *args: Any, **kwargs: Any) -> str:
        if str(path) == workspace_base:
            probe.sleep_only()
        return original_realpath(path, *args, **kwargs)

    monkeypatch.setattr(os.path, "realpath", slow_realpath)

    async with probe:
        result = await file_ops.adopt_files_op(
            _SlowEnrollVault(probe),
            tmp_path,
            ["sub/photo.png"],
            str(tmp_path),
            None,
        )

    assert result["paths"] == ["sub/photo.png"]
    probe.assert_every_window_ticked("adopt_files_op os.path.realpath(工作区根)")


# ══════════════════════════════════════════════════════════════════════
# A6：buffer_delete 的 mkdir
# ══════════════════════════════════════════════════════════════════════


async def test_buffer_delete_mkdir_慢件期间事件循环仍在转(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A6：`buffer_delete` 的 `Path(entry_dir).mkdir`（进入缓冲的第一步）。"""
    original_path_class = Path
    probe = _TickerProbe()

    class _SlowMkdirPath:
        def __init__(self, value: Any) -> None:
            self._inner = original_path_class(value)

        def mkdir(self, *args: Any, **kwargs: Any) -> None:
            probe.sleep_only()
            self._inner.mkdir(*args, **kwargs)

        def write_text(self, *args: Any, **kwargs: Any) -> int:
            return self._inner.write_text(*args, **kwargs)

    monkeypatch.setattr(undo, "Path", _SlowMkdirPath)

    service = _service()
    workspace_root = str(tmp_path)
    source = tmp_path / "a.txt"
    source.write_text("payload", encoding="utf-8")

    entry_uuid: str | None = None
    try:
        async with probe:
            entry_uuid = await service.buffer_delete(workspace_root, str(source))

        buffered = Path(service.entry_dir_for(workspace_root, entry_uuid)) / "a.txt"
        assert buffered.read_text(encoding="utf-8") == "payload"
        assert not source.exists()
    finally:
        if entry_uuid is not None:
            pending = service.pending.pop(entry_uuid, None)
            if pending is not None:
                pending.handle.cancel()

    probe.assert_every_window_ticked("buffer_delete Path.mkdir")


# ══════════════════════════════════════════════════════════════════════
# A8–A9：video_stream 的 utime / rename
# ══════════════════════════════════════════════════════════════════════


def _transcode_probe_1080p() -> video_stream_service.MediaProbe:
    """源高 1080 > 请求高 480 ⇒ `select_video_playback_strategy` 走 transcode。"""
    return video_stream_service.MediaProbe(
        has_video=True,
        has_audio=False,
        format=video_stream_service.FormatInfo(
            format_name="mov,mp4,m4a,3gp,3g2,mj2",
            duration=2.0,
            bit_rate=None,
            size=None,
        ),
        video=video_stream_service.VideoStreamInfo(
            codec="h264",
            pixel_format="yuv420p",
            width=1920.0,
            height=1080.0,
            fps=30.0,
            bit_rate=None,
            duration=2.0,
        ),
    )


async def test_视频流_utime_慢件期间事件循环仍在转(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A8：缓存命中的 `os.utime` 触摸（资产中心缓存根那条快路）。"""
    monkeypatch.setenv(ENV_FFMPEG_PATH, _FAKE_FFMPEG)
    workspace = tmp_path / "workspace"
    (workspace / "media").mkdir(parents=True)
    service = VideoStream(workspace)
    source = workspace / "media" / "clip.mp4"
    source.write_bytes(b"source-bytes")
    cache_root = workspace / "asset-center" / ".video-streams"
    cache_root.mkdir(parents=True)

    stat_result = source.stat()
    stream_path = service._stream_path(  # noqa: SLF001 —— 只为预置缓存键
        cache_root,
        str(source),
        stat_result.st_size,
        stat_result.st_mtime * 1000,
        video_stream_service.DEFAULT_MAX_HEIGHT,
        cache_root=cache_root,
    )
    stream_path.write_bytes(b"cached-stream")

    async def transcode_probe(file_path: str) -> video_stream_service.MediaProbe:
        return _transcode_probe_1080p()

    original_utime = os.utime
    probe = _TickerProbe()

    def slow_utime(path: Any, *args: Any, **kwargs: Any) -> None:
        probe.slow(original_utime, path, *args, **kwargs)

    monkeypatch.setattr(video_stream_service, "probe_media_file", transcode_probe)
    monkeypatch.setattr(video_stream_service.os, "utime", slow_utime)

    async with probe:
        result = await service.get_video_playback_for_absolute_path(
            str(source), video_stream_service.DEFAULT_MAX_HEIGHT, cache_root=cache_root
        )

    assert result == stream_path
    probe.assert_every_window_ticked("video os.utime")


async def test_视频流_rename_慢件期间事件循环仍在转(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A9：生成完成后 `os.rename(临时名 → 正式名)`。"""
    monkeypatch.setenv(ENV_FFMPEG_PATH, _FAKE_FFMPEG)
    workspace = tmp_path / "workspace"
    (workspace / "media").mkdir(parents=True)
    service = VideoStream(workspace)
    source = workspace / "media" / "clip.mp4"
    source.write_bytes(b"source-bytes")
    out_path = workspace / "media" / "stream.mp4"

    async def fake_ffmpeg(args: Any, *, timeout_ms: int = 0) -> None:  # noqa: ARG001
        Path(args[-1]).write_bytes(b"stream-bytes")

    original_rename = os.rename
    probe = _TickerProbe()

    def slow_rename(src: Any, dst: Any) -> None:
        probe.slow(original_rename, src, dst)

    monkeypatch.setattr(video_stream_service, "run_ffmpeg", fake_ffmpeg)
    monkeypatch.setattr(video_stream_service.os, "rename", slow_rename)

    async with probe:
        result = await service.generate_video_stream(
            str(source),
            out_path,
            video_stream_service.DEFAULT_MAX_HEIGHT,
            _transcode_probe_1080p(),
            VideoPlaybackStrategy(mode=MODE_TRANSCODE),
        )

    assert result == out_path
    assert out_path.read_bytes() == b"stream-bytes"
    probe.assert_every_window_ticked("video os.rename")


# ══════════════════════════════════════════════════════════════════════
# B1–B3：undo 的 replace / rmtree
# ══════════════════════════════════════════════════════════════════════


async def test_restore_replace_慢件期间事件循环仍在转(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B1：`restore` 的 `os.replace`（缓冲 → 原路径；紧跟 rmtree 同一线程跳）。"""
    original_replace = os.replace
    probe = _TickerProbe()

    def slow_replace(src: Any, dst: Any) -> None:
        probe.slow(original_replace, src, dst)

    monkeypatch.setattr(undo.os, "replace", slow_replace)

    service = _service()
    workspace_root = str(tmp_path)
    original_path = str(tmp_path / "a.txt")
    entry_dir = _seed_entry(
        service, workspace_root, "uuid-restore", original_path=original_path
    )

    async with probe:
        await service.restore(workspace_root, "uuid-restore", original_path)

    assert Path(original_path).read_text(encoding="utf-8") == "payload"
    assert not entry_dir.exists()
    probe.assert_every_window_ticked("restore os.replace")


async def test_promote_rmtree_慢件期间事件循环仍在转(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B2：`promote` 收条目目录的 `shutil.rmtree`（清行成功之后）。"""
    original_rmtree = shutil.rmtree
    probe = _TickerProbe()

    def slow_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
        probe.slow(original_rmtree, path, *args, **kwargs)

    monkeypatch.setattr(undo.shutil, "rmtree", slow_rmtree)

    service = _service()
    workspace_root = str(tmp_path)
    original_path = str(tmp_path / "a.txt")
    entry_dir = _seed_entry(
        service, workspace_root, "uuid-promote", original_path=original_path
    )

    async with probe:
        await service.promote(workspace_root, "uuid-promote")

    assert not entry_dir.exists()
    probe.assert_every_window_ticked("promote shutil.rmtree")


async def test_scan_residuals_rmtree_慢件期间事件循环仍在转(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B3：`scan_residuals` 收条目目录的 `shutil.rmtree`（与 promote 同口径）。"""
    original_rmtree = shutil.rmtree
    probe = _TickerProbe()

    def slow_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
        probe.slow(original_rmtree, path, *args, **kwargs)

    monkeypatch.setattr(undo.shutil, "rmtree", slow_rmtree)

    service = _service()
    workspace_root = str(tmp_path)
    original_path = str(tmp_path / "a.txt")
    entry_dir = _seed_entry(
        service, workspace_root, "uuid-scan", original_path=original_path
    )

    async with probe:
        await service.scan_residuals(workspace_root)

    assert not entry_dir.exists()
    probe.assert_every_window_ticked("scan_residuals shutil.rmtree")


# ══════════════════════════════════════════════════════════════════════
# B4：_delete_asset_by_api 的同步 SQLite 写
# ══════════════════════════════════════════════════════════════════════


async def test_delete_asset_by_api_vault写_慢件期间事件循环仍在转(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B4：`_vault_delete_by_path`（busy_timeout 5s 的同步写）。"""
    calls: list[tuple[Any, str]] = []
    probe = _TickerProbe()

    def slow_delete(vault: Any, rel_path: str) -> None:
        calls.append((vault, rel_path))
        probe.sleep_only()

    monkeypatch.setattr(file_ops, "_vault_delete_by_path", slow_delete)
    monkeypatch.setattr(undo, "_undo_vault", object())

    async with probe:
        await undo._delete_asset_by_api(str(tmp_path), "a.txt")

    assert [rel for _, rel in calls] == ["a.txt"]
    probe.assert_every_window_ticked("_delete_asset_by_api vault 写")
