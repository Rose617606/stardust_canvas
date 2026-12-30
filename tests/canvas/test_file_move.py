"""`canvas.file_move.move_into_place` 的搬移契约。

为什么单独立一份：这件是**两个调用方共用的搬移件**（语音隔离 P2 ＋ yt-dlp 入册 P4），
两份实现在这里收敛成一份，并带**有界退避**。它管的是"失败怎么处置"这条最容易被
误读的路径：吞错会把真故障伪装成成功，少退一次会让"下到了却回失败"留在用户
面前。所以单独钉死。

同盘走 `os.replace`，跨盘（`EXDEV`）回退拷贝；瞬时占用按有界退避重试，
退避用尽或非瞬时错误则直接抛出。
完整处置规则见 `canvas/file_move.py` 模块头。
"""

import errno
import os
import threading
import time
from pathlib import Path

import pytest

from canvas import durable_write, file_move
from canvas.constants import FILE_OPERATION_RETRY_DELAYS_MS
from canvas.file_move import move_into_place


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """把退避睡眠记下来、不真睡——否则每条用例都要真的把退避挨个睡完（同 `test_durable_write`）。"""
    slept: list[float] = []
    monkeypatch.setattr(durable_write.time, "sleep", slept.append)
    return slept


@pytest.fixture
def flaky_replace(monkeypatch: pytest.MonkeyPatch):
    """可编程的 `os.replace` 替身：按给定序列失败，用尽后走真的替换（同 `test_durable_write`）。"""

    def _make(errors: list[BaseException]):
        real_replace = os.replace
        remaining = list(errors)

        def _fake(source: object, destination: object) -> None:
            if remaining:
                raise remaining.pop(0)
            real_replace(source, destination)

        monkeypatch.setattr(durable_write.os, "replace", _fake)

    return _make


def _source(tmp_path: Path, name: str = "src") -> Path:
    path = tmp_path / name
    path.write_text(name, encoding="utf-8")
    return path


# ── 有界退避（瞬时占用逐档重试，非瞬时直接抛）────────────────────────


def test_瞬时占用会重试_退避间隔沿用同族(
    tmp_path: Path, no_sleep: list[float], flaky_replace
):
    """一次 EBUSY → 睡第一档退避再来一次 → 成功；目标有内容、源已删净。"""
    source = _source(tmp_path)
    flaky_replace([OSError(errno.EBUSY, "transient")])

    move_into_place(source, tmp_path / "dst")

    assert (tmp_path / "dst").read_text(encoding="utf-8") == "src"
    assert not source.exists()
    assert no_sleep == [FILE_OPERATION_RETRY_DELAYS_MS[0] / 1000]


def test_三类瞬时错误都会重试(
    tmp_path: Path, no_sleep: list[float], flaky_replace
):
    """EBUSY / EPERM / EACCES 三类都退——这三类在 Windows 上大多是"别人暂时占着"。"""
    for name in ("EBUSY", "EPERM", "EACCES"):
        no_sleep.clear()
        source = _source(tmp_path, f"src-{name}")
        flaky_replace([OSError(getattr(errno, name), "transient")])

        move_into_place(source, tmp_path / f"dst-{name}")

        assert (tmp_path / f"dst-{name}").read_text(encoding="utf-8") == f"src-{name}"
        assert no_sleep == [FILE_OPERATION_RETRY_DELAYS_MS[0] / 1000], name


def test_重试用尽后抛最后一次错误_不退化成拷贝(
    tmp_path: Path, no_sleep: list[float], flaky_replace
):
    """五个回合都没成 ⇒ 抛（**不是**转头去 copy）——占用不是"换了个卷"，退路只有 EXDEV 那条。

    递进：非 `EXDEV` 的 `OSError` 语义是"写不进去"，用拷贝硬闯等于把真故障伪装成成功。
    """
    attempts = len(FILE_OPERATION_RETRY_DELAYS_MS) + 1
    source = _source(tmp_path)
    flaky_replace([OSError(errno.EACCES, "always busy") for _ in range(attempts)])

    with pytest.raises(OSError) as caught:
        move_into_place(source, tmp_path / "dst")

    assert caught.value.errno == errno.EACCES
    assert no_sleep == [delay / 1000 for delay in FILE_OPERATION_RETRY_DELAYS_MS]
    assert not (tmp_path / "dst").exists()
    assert source.exists(), "没搬成就不能动源件"


def test_非瞬时错误立刻抛_不重试不睡眠(
    tmp_path: Path, no_sleep: list[float], flaky_replace
):
    """ENOSPC（磁盘满）重试一万次还是满的——不许为它白等退避。"""
    flaky_replace([OSError(errno.ENOSPC, "disk full")])

    with pytest.raises(OSError) as caught:
        move_into_place(_source(tmp_path), tmp_path / "dst")

    assert caught.value.errno == errno.ENOSPC
    assert no_sleep == []


# ── 跨盘回退（P2 主缺陷的防护）────────────────────────────────────────


def test_跨盘仍走拷贝回退_且不为它浪费退避(
    tmp_path: Path, no_sleep: list[float], flaky_replace
):
    """`EXDEV` 一出现就回退拷贝——**不重试**：换个卷重试一万次也还是换个卷。"""
    source = _source(tmp_path)
    flaky_replace([OSError(errno.EXDEV, "cross-device")])

    move_into_place(source, tmp_path / "dst")

    assert (tmp_path / "dst").read_text(encoding="utf-8") == "src"
    assert not source.exists(), "拷贝成功后源要删净（否则盘上留两份）"
    assert no_sleep == [], "跨卷不是瞬时故障，一次都不该睡"


# ── 快乐路径不许退化 ────────────────────────────────────────────────


def test_同盘一次成功时不睡眠(tmp_path: Path, no_sleep: list[float]):
    """无故障时行为不变：原子替换、零睡眠。"""
    source = _source(tmp_path)

    move_into_place(source, tmp_path / "dst")

    assert (tmp_path / "dst").read_text(encoding="utf-8") == "src"
    assert not source.exists()
    assert no_sleep == []


def test_同盘替换会覆盖目标处的占位件(tmp_path: Path, no_sleep: list[float]):
    """`generate_output_path` 抢名时落的 0 字节占位件，被原子替换直接覆盖（不是"目标已存在"就失败）。"""
    source = _source(tmp_path)
    (tmp_path / "dst").write_bytes(b"")

    move_into_place(source, tmp_path / "dst")

    assert (tmp_path / "dst").read_text(encoding="utf-8") == "src"
    assert no_sleep == []


# ── 并发搬移（U4：真两线程、先证区间重叠、末态无半截）──────────────


def _overlap_replace_barrier(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[int, int]]:
    """把 `rename_with_retry` 包成"两个线程在替换前会合"的版本，回传重叠区间。"""
    barrier = threading.Barrier(2, timeout=5)
    real_replace = file_move.rename_with_retry
    spans: list[tuple[int, int]] = []

    def _overlap(source: object, target: object) -> None:
        # Why 先记开始再等栅栏：两个区间必须包住同一段等待，才能证明两次替换
        # 在时间上真有交集，而不是测试线程先后各跑了一遍。
        # Why perf_counter_ns 而非 monotonic：Windows 的 3.12 `time.monotonic()`
        # 走 GetTickCount64（分辨率 15.625ms），两次快速替换常落在同一刻度上，
        # 会把"真重叠"误判成"没有交集"；perf_counter_ns 走 QPC（100ns）。
        started = time.perf_counter_ns()
        barrier.wait()
        try:
            real_replace(source, target)
        finally:
            spans.append((started, time.perf_counter_ns()))

    monkeypatch.setattr(file_move, "rename_with_retry", _overlap)
    return spans


def _run_moves_concurrently(
    moves: list[tuple[Path, Path]],
) -> list[Exception]:
    errors: list[Exception] = []

    def _move(source: Path, target: Path) -> None:
        try:
            file_move.move_into_place(source, target)
        except Exception as error:
            errors.append(error)

    threads = [
        threading.Thread(target=_move, args=(source, target)) for source, target in moves
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    return errors


def test_同名文件并发搬到不同目标_两份内容各归各_无半截(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """两个同名文件同时搬到不同目录：目标各拿各的字节，源目录不留残件。"""
    left_dir = tmp_path / "left"
    right_dir = tmp_path / "right"
    left_dir.mkdir()
    right_dir.mkdir()
    left_source = left_dir / "same.txt"
    right_source = right_dir / "same.txt"
    left_source.write_text("left-content", encoding="utf-8")
    right_source.write_text("right-content", encoding="utf-8")
    left_target = tmp_path / "out-left" / "same.txt"
    right_target = tmp_path / "out-right" / "same.txt"
    left_target.parent.mkdir()
    right_target.parent.mkdir()

    spans = _overlap_replace_barrier(monkeypatch)
    errors = _run_moves_concurrently(
        [(left_source, left_target), (right_source, right_target)]
    )

    assert not errors, errors
    assert left_target.read_text(encoding="utf-8") == "left-content"
    assert right_target.read_text(encoding="utf-8") == "right-content"
    assert list(left_dir.iterdir()) == []
    assert list(right_dir.iterdir()) == []
    assert [path.name for path in left_target.parent.iterdir()] == ["same.txt"]
    assert [path.name for path in right_target.parent.iterdir()] == ["same.txt"]
    assert len(spans) == 2
    assert max(start for start, _ in spans) < min(
        end for _, end in spans
    ), f"两次搬移在时间上没有交集: {spans}"


def test_并发搬同一目标_末态是完整的一份_不是半截(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """两个不同文件同时搬向同一路径：末态必须完整等于其中一份，不能是拼接/半截。"""
    left_source = tmp_path / "a" / "same.txt"
    right_source = tmp_path / "b" / "same.txt"
    left_source.parent.mkdir()
    right_source.parent.mkdir()
    left_source.write_text("left-content", encoding="utf-8")
    right_source.write_text("right-content", encoding="utf-8")
    target = tmp_path / "dst" / "same.txt"
    target.parent.mkdir()

    spans = _overlap_replace_barrier(monkeypatch)
    errors = _run_moves_concurrently(
        [(left_source, target), (right_source, target)]
    )

    assert not errors, errors
    final_bytes = target.read_bytes()
    assert final_bytes in (b"left-content", b"right-content")
    assert target.stat().st_size == len(final_bytes)
    assert [path.name for path in target.parent.iterdir()] == ["same.txt"]
    assert not left_source.exists()
    assert not right_source.exists()
    assert len(spans) == 2
    assert max(start for start, _ in spans) < min(
        end for _, end in spans
    ), f"两次搬移在时间上没有交集: {spans}"
