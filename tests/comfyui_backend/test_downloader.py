"""下载器：`.part` 断点、sha256/size 双校验、失败冷却。

行为约定：
- `.part` 断点续传；服务端不支持 Range（非 206）就从头来。
- 下完先按字节数判够不够，再 sha256 全等；不等就删坏包。
- 重试 3 次、退避 `min(2**attempt, 10)`；另加「失败冷却」（冷却期内不再发请求）。

★ 本文件**不发任何真网络请求**：opener 一律注入；唯一的默认路径用例走 `file://` 本地文件。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from comfyui_backend.downloader import DownloadError, download_bundle, verify_file
from comfyui_backend.manifest import Bundle


CONTENT = b"hello-world"
CONTENT_SHA = hashlib.sha256(CONTENT).hexdigest()


def _bundle(**overrides: object) -> Bundle:
    fields: dict[str, object] = {
        "target": "win32-x64-nvidia-cuda12",
        "version": "0.1.11",
        "build_id": "20260926",
        "file": "backend.tar.gz",
        "sha256": CONTENT_SHA,
        "size_bytes": len(CONTENT),
        "installed_bytes": len(CONTENT) * 2,
        "urls": {"domestic": "https://cdn.example.test/backend.tar.gz"},
        "launch_args": (),
        "runtime": "cuda12",
    }
    fields.update(overrides)
    return Bundle(**fields)  # type: ignore[arg-type]


class FakeResponse:
    """urllib 响应的最小同形件：status / read(n) / close()。"""

    def __init__(self, status: int, payload: bytes) -> None:
        self.status = status
        self._payload = payload
        self._position = 0
        self.closed = False

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            chunk = self._payload[self._position :]
        else:
            chunk = self._payload[self._position : self._position + size]
        self._position += len(chunk)
        return chunk

    def close(self) -> None:
        self.closed = True


class RecordingOpener:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, headers: dict[str, str]) -> FakeResponse:
        self.calls.append((url, dict(headers)))
        if not self._responses:
            raise AssertionError("opener 被多调了一次（没准备响应）")
        return self._responses.pop(0)


class FakeClock:
    def __init__(self, start: float = 1_000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _download(tmp_path: Path, opener: RecordingOpener, clock: FakeClock, **kwargs: object):
    bundle_file = kwargs.pop("bundle_file", "backend.tar.gz")
    bundle = _bundle(file=bundle_file)
    params: dict[str, object] = {
        "download_dir": tmp_path,
        "region": "domestic",
        "opener": opener,
        "sleep_impl": clock.sleep,
        "now_impl": clock,
        "max_attempts": 1,
        "cooldown_sec": 30.0,
    }
    params.update(kwargs)
    return download_bundle(bundle, **params)  # type: ignore[arg-type]


# ---------- 双校验纯函数 ----------

def test_校验对的上就通过(tmp_path: Path) -> None:
    path = tmp_path / "ok.bin"
    path.write_bytes(CONTENT)
    verify_file(path, CONTENT_SHA, len(CONTENT))  # 不抛即通过


def test_校验字节数不对报size_mismatch(tmp_path: Path) -> None:
    path = tmp_path / "short.bin"
    path.write_bytes(CONTENT[:-1])
    with pytest.raises(DownloadError) as excinfo:
        verify_file(path, CONTENT_SHA, len(CONTENT))
    assert excinfo.value.code == "size-mismatch"


def test_校验sha不对报sha256_mismatch(tmp_path: Path) -> None:
    path = tmp_path / "bad.bin"
    path.write_bytes(CONTENT)
    with pytest.raises(DownloadError) as excinfo:
        verify_file(path, "0" * 64, len(CONTENT))
    assert excinfo.value.code == "sha256-mismatch"


# ---------- 正常下载 ----------

def test_首次下载落成终态并删part(tmp_path: Path) -> None:
    clock = FakeClock()
    opener = RecordingOpener([FakeResponse(200, CONTENT)])
    result = _download(tmp_path, opener, clock)

    assert result.path == tmp_path / "backend.tar.gz"
    assert result.path.read_bytes() == CONTENT
    assert not (tmp_path / "backend.tar.gz.part").exists()
    assert result.resumed_from == 0
    assert opener.calls[0][1] == {}  # 没有 Range


def test_part已存在时带Range续传(tmp_path: Path) -> None:
    part = tmp_path / "backend.tar.gz.part"
    part.write_bytes(CONTENT[:6])
    opener = RecordingOpener([FakeResponse(206, CONTENT[6:])])
    result = _download(tmp_path, opener, FakeClock())

    assert opener.calls[0][1] == {"Range": "bytes=6-"}
    assert result.resumed_from == 6
    assert result.path.read_bytes() == CONTENT


def test_服务端不认Range时从头来(tmp_path: Path) -> None:
    part = tmp_path / "backend.tar.gz.part"
    part.write_bytes(CONTENT[:6])
    # 服务端回 200 + 整个文件 ⇒ 丢掉 .part 已下部分，从头写
    opener = RecordingOpener([FakeResponse(200, CONTENT)])
    result = _download(tmp_path, opener, FakeClock())

    assert result.resumed_from == 0
    assert result.path.read_bytes() == CONTENT


def test_终态文件已存在且校验通过时跳过下载(tmp_path: Path) -> None:
    final = tmp_path / "backend.tar.gz"
    final.write_bytes(CONTENT)
    opener = RecordingOpener([])
    result = _download(tmp_path, opener, FakeClock())
    assert result.path == final
    assert result.attempts == 0
    assert opener.calls == []


# ---------- 失败分支 ----------

def test_字节数不够时重试用尽报size_mismatch且part留着(tmp_path: Path) -> None:
    opener = RecordingOpener([FakeResponse(200, CONTENT[:5])])
    with pytest.raises(DownloadError) as excinfo:
        _download(tmp_path, opener, FakeClock())
    assert excinfo.value.code == "size-mismatch"
    part = tmp_path / "backend.tar.gz.part"
    assert part.read_bytes() == CONTENT[:5]  # 留着给下一轮续传


def test_字节数超出预期时删掉坏part(tmp_path: Path) -> None:
    opener = RecordingOpener([FakeResponse(200, CONTENT + b"extra")])
    with pytest.raises(DownloadError) as excinfo:
        _download(tmp_path, opener, FakeClock())
    assert excinfo.value.code == "size-mismatch"
    assert not (tmp_path / "backend.tar.gz.part").exists()


def test_sha不匹配删坏part并报sha256_mismatch(tmp_path: Path) -> None:
    wrong_bundle = _bundle(sha256="0" * 64)
    opener = RecordingOpener([FakeResponse(200, CONTENT)])
    clock = FakeClock()
    with pytest.raises(DownloadError) as excinfo:
        download_bundle(
            wrong_bundle,
            download_dir=tmp_path,
            region="domestic",
            opener=opener,
            sleep_impl=clock.sleep,
            now_impl=clock,
            max_attempts=1,
        )
    assert excinfo.value.code == "sha256-mismatch"
    assert not (tmp_path / "backend.tar.gz.part").exists()


def test_不支持的地址协议直接拒绝且不调opener(tmp_path: Path) -> None:
    opener = RecordingOpener([])
    with pytest.raises(DownloadError) as excinfo:
        _download(tmp_path, opener, FakeClock(), url="ftp://cdn.example.test/backend.tar.gz")
    assert excinfo.value.code == "unsupported-url-scheme"
    assert opener.calls == []


@pytest.mark.parametrize("file_name", ["../evil.tar.gz", "sub/dir.tar.gz", "..", ""])
def test_清单文件名越界时拒绝且不落盘(tmp_path: Path, file_name: str) -> None:
    opener = RecordingOpener([])
    with pytest.raises(DownloadError) as excinfo:
        _download(tmp_path, opener, FakeClock(), bundle_file=file_name)
    assert excinfo.value.code == "invalid-file-name"
    assert opener.calls == []
    assert not (tmp_path.parent / "evil.tar.gz").exists()


# ---------- 失败冷却 ----------

def test_失败后冷却期内不再发请求(tmp_path: Path) -> None:
    clock = FakeClock()
    failing = RecordingOpener([FakeResponse(200, CONTENT)])
    wrong_bundle = _bundle(sha256="0" * 64)
    with pytest.raises(DownloadError):
        download_bundle(
            wrong_bundle,
            download_dir=tmp_path,
            region="domestic",
            opener=failing,
            sleep_impl=clock.sleep,
            now_impl=clock,
            max_attempts=1,
            cooldown_sec=30.0,
        )
    assert len(failing.calls) == 1

    # 冷却期内：连 opener 都不该碰
    blocked = RecordingOpener([FakeResponse(200, CONTENT)])
    with pytest.raises(DownloadError) as excinfo:
        download_bundle(
            _bundle(),
            download_dir=tmp_path,
            region="domestic",
            opener=blocked,
            sleep_impl=clock.sleep,
            now_impl=clock,
            max_attempts=1,
            cooldown_sec=30.0,
        )
    assert excinfo.value.code == "cooldown-active"
    assert blocked.calls == []

    # 冷却期过：放行并成功
    clock.now += 31.0
    allowed = RecordingOpener([FakeResponse(200, CONTENT)])
    result = download_bundle(
        _bundle(),
        download_dir=tmp_path,
        region="domestic",
        opener=allowed,
        sleep_impl=clock.sleep,
        now_impl=clock,
        max_attempts=1,
        cooldown_sec=30.0,
    )
    assert result.path.read_bytes() == CONTENT
    assert not (tmp_path / ".download-cooldown.json").exists()


# ---------- file:// 本地包 ----------

def test_本地file地址可直接落盘(tmp_path: Path) -> None:
    source = tmp_path / "source-backend.tar.gz"
    source.write_bytes(CONTENT)
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()

    result = download_bundle(
        _bundle(urls={"domestic": source.as_uri()}),
        download_dir=download_dir,
        region="domestic",
        max_attempts=1,
    )
    assert result.path.read_bytes() == CONTENT
    assert result.path == download_dir / "backend.tar.gz"
