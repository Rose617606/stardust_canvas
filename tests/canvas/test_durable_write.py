"""耐久落盘两件能力的行为契约：瞬时错误重试与"目标必须不存在"的耐久复制。

除主流程（写临时文件 → fsync → 替换 → 目录 fsync）外，另有两处判据需要钉住：

1. **替换时的瞬时错误重试**（`rename_with_retry`）——这是整条
   保存路上**唯一一个在 Windows 上真会丢保存**的地方。
2. **"目标必须不存在"的耐久复制**（`create_durable_copy_file`）——
   备份是"生成新的恢复点"，覆盖掉一份已有的恢复点就是把退路烧了。

本文件钉住这两件能力的行为契约。
"""

import errno
import os
from pathlib import Path

import pytest

from canvas import durable_write
from canvas.constants import (
    BACKUP_TEMP_PREFIXES,
    DURABLE_COPY_FILE_MODE,
    FILE_OPERATION_RETRY_DELAYS_MS,
)
from canvas.durable_write import (
    assert_file_does_not_exist,
    create_durable_copy_file,
    rename_with_retry,
    replace_durably,
)


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """把退避睡眠替换成记录调用、不真睡，用例无须真实等待退避总时长。"""
    slept: list[float] = []
    monkeypatch.setattr(durable_write.time, "sleep", slept.append)
    return slept


@pytest.fixture
def flaky_replace(monkeypatch: pytest.MonkeyPatch):
    """可编程的 os.replace 替身：按给定的错误序列失败，最后真的替换。"""

    def _make(errors: list[BaseException]):
        real_replace = os.replace
        remaining = list(errors)

        def _fake(source: object, destination: object) -> None:
            if remaining:
                raise remaining.pop(0)
            real_replace(source, destination)

        monkeypatch.setattr(durable_write.os, "replace", _fake)

    return _make


# ── rename_with_retry ────────────────────────────────────────────────


def test_替换一次成功时不睡眠(tmp_path: Path, no_sleep: list[float]):
    source = tmp_path / "a"
    source.write_text("x", encoding="utf-8")
    rename_with_retry(source, tmp_path / "b")
    assert (tmp_path / "b").read_text(encoding="utf-8") == "x"
    assert no_sleep == []


def test_三类瞬时错误都会重试_退避间隔固定(
    tmp_path: Path, no_sleep: list[float], flaky_replace
):
    # Why 这三类（EBUSY / EPERM / EACCES）在 Windows 上大多是"别人暂时占着"，
    # 等一会儿就好；退避间隔见 `FILE_OPERATION_RETRY_DELAYS_MS`（毫秒）。
    for name in ("EBUSY", "EPERM", "EACCES"):
        slept: list[float] = []
        no_sleep.clear()
        source = tmp_path / f"src-{name}"
        source.write_text(name, encoding="utf-8")
        flaky_replace([OSError(getattr(errno, name), "transient")])
        rename_with_retry(source, tmp_path / f"dst-{name}")
        assert (tmp_path / f"dst-{name}").read_text(encoding="utf-8") == name, name
        slept = list(no_sleep)
        assert slept == [FILE_OPERATION_RETRY_DELAYS_MS[0] / 1000], name


def test_非瞬时错误立刻抛_不重试(tmp_path: Path, no_sleep: list[float], flaky_replace):
    # Why 必须区分：ENOSPC（磁盘满）重试一万次也还是满的，重试只会把失败拖长。
    flaky_replace([OSError(errno.ENOSPC, "disk full")])
    with pytest.raises(OSError) as caught:
        rename_with_retry(tmp_path / "missing", tmp_path / "dst")
    assert caught.value.errno == errno.ENOSPC
    assert no_sleep == []


def test_重试次数用尽后抛最后一次错误(tmp_path: Path, no_sleep: list[float], flaky_replace):
    # 每个退避间隔对应一次重试，加上首次尝试即总尝试次数。
    attempts = len(FILE_OPERATION_RETRY_DELAYS_MS) + 1
    flaky_replace([OSError(errno.EBUSY, "always busy") for _ in range(attempts)])
    with pytest.raises(OSError):
        rename_with_retry(tmp_path / "a", tmp_path / "b")
    assert no_sleep == [delay / 1000 for delay in FILE_OPERATION_RETRY_DELAYS_MS]


# ── assert_file_does_not_exist ───────────────────────────────────────


def test_目标不存在时放行(tmp_path: Path):
    assert_file_does_not_exist(tmp_path / "nope")


def test_目标存在时抛_FileExistsError(tmp_path: Path):
    # Why 用 lstat 而不是 exists：符号链接**断掉之后** exists() 是假，lstat 仍然看得到
    # 那个链接本身。备份要防的正是"目标位置上有个看着像备份的东西"。
    target = tmp_path / "there"
    target.write_text("x", encoding="utf-8")
    with pytest.raises(FileExistsError):
        assert_file_does_not_exist(target)


# ── create_durable_copy_file ─────────────────────────────────────────


def test_复制内容逐字节一致且落成非临时文件(tmp_path: Path):
    source = tmp_path / "src.bin"
    payload = bytes(range(256)) * 4096  # 1 MiB，跨过 1 MiB 的流式分块边界
    source.write_bytes(payload)
    destination = tmp_path / "out" / "copy.bin"
    create_durable_copy_file(source, destination)
    assert destination.read_bytes() == payload
    assert [p.name for p in destination.parent.iterdir()] == ["copy.bin"]


def test_复制用的是独占创建的临时文件_前缀固定(tmp_path: Path, monkeypatch):
    # Why 前缀：将来按前缀清扫陈旧临时文件的那把扫帚认的就是 BACKUP_TEMP_PREFIXES
    # （STALE_BACKUP_TEMP_AGE_MS）。前缀挪到名字中间就扫不到了。
    # Why 独占创建：临时路径被预置成文件或符号链接时，`O_EXCL` 直接 EEXIST 失败，
    # 根本写不进去——这份保护正是 `O_EXCL` 给的。
    seen: list[str] = []
    real_open = os.open

    def _recording(path: object, flags: int, mode: int = 0o777) -> int:
        seen.append(str(path))
        assert flags & os.O_EXCL, "临时文件必须独占创建"
        assert mode == DURABLE_COPY_FILE_MODE
        return real_open(path, flags, mode)

    monkeypatch.setattr(durable_write.os, "open", _recording)
    source = tmp_path / "src"
    source.write_text("x", encoding="utf-8")
    create_durable_copy_file(source, tmp_path / "dst")
    assert len(seen) == 1
    assert Path(seen[0]).name.startswith(BACKUP_TEMP_PREFIXES[0])


def test_目标已存在时拒绝且不碰它(tmp_path: Path):
    source = tmp_path / "src"
    source.write_text("新的", encoding="utf-8")
    destination = tmp_path / "dst"
    destination.write_text("原有的", encoding="utf-8")
    with pytest.raises(FileExistsError):
        create_durable_copy_file(source, destination)
    assert destination.read_text(encoding="utf-8") == "原有的"


def test_失败时不留下任何临时文件(tmp_path: Path, monkeypatch):
    source = tmp_path / "src"
    source.write_text("x", encoding="utf-8")

    def _fail(source_path: object, destination_path: object) -> None:
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(durable_write, "rename_with_retry", _fail)
    with pytest.raises(OSError):
        create_durable_copy_file(source, tmp_path / "dst")
    assert list(tmp_path.iterdir()) == [source]


def test_源文件读不到时也不留临时文件(tmp_path: Path):
    with pytest.raises(OSError):
        create_durable_copy_file(tmp_path / "missing-src", tmp_path / "dst")
    assert list(tmp_path.iterdir()) == []


def test_replace_durably_ENOSPC_目标文件不变_无临时件(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ENOSPC 是非瞬时错：不重试、不覆盖目标、临时件必须收掉。"""
    target = tmp_path / "target.bin"
    target.write_bytes(b"OLD-CONTENT")

    def _fail_replace(source: object, destination: object) -> None:
        del source, destination
        raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(durable_write.os, "replace", _fail_replace)

    with pytest.raises(OSError) as caught:
        replace_durably(target, lambda handle: handle.write(b"NEW-CONTENT"), tmp_name="target.tmp")

    assert caught.value.errno == errno.ENOSPC
    assert target.read_bytes() == b"OLD-CONTENT"
    assert list(tmp_path.iterdir()) == [target], "失败后不许留下 .tmp 临时件"

