"""托管 ComfyUI 后端包的下载器（首启托管 MVP 第 2 件）。

## 这一件回答什么

「把清单里那个 GB 级 tar.gz 拉到本地，断了能续，拉完能证明是清单承诺的那一份。」

## 语义约束

- `.part` 断点：先看已有字节数，带 `Range: bytes=<n>-`；
  服务端回非 206 就从头来。
- 双校验：先字节数、再 sha256；sha 不等删掉坏包。
- 重试 3 次、退避 `min(2**attempt, 10)`。
- `file://` 本地包直接拷。
- **失败冷却**（本仓新增）：失败落盘一个带时间戳的冷却文件；
  冷却期内直接拒绝，不再发请求——避免用户连点把 CDN 打成重试风暴。

## 防御边界

- 清单是外部输入：`bundle.file` 必须是**裸文件名**（拒绝 `..`、路径分隔符），
  否则 GB 级下载会落到安装根之外。
- 只放行 http/https/file 三种协议；`ftp://`、`data:` 之类直接拒绝。
- 下载目录只建在调用方给的路径下。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import threading
import time
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

from .constants import (
    DOWNLOAD_CHUNK_SIZE,
    DOWNLOAD_COOLDOWN_FILENAME,
    DOWNLOAD_FAILURE_COOLDOWN_SEC,
    DOWNLOAD_MAX_ATTEMPTS,
    DOWNLOAD_REQUEST_TIMEOUT_SEC,
    DOWNLOAD_RETRY_BACKOFF_BASE_SEC,
    DOWNLOAD_RETRY_BACKOFF_MAX_SEC,
    SUPPORTED_DOWNLOAD_SCHEMES,
)
from .manifest import Bundle

logger = logging.getLogger(__name__)

_HASH_CHUNK_SIZE: Final = 1024 * 1024
_COOLDOWN_REASON_MAX_CHARS: Final = 500


def _unique_temporary_path(target: Path) -> Path:
    """同目录原子写的临时名：pid ＋ 线程 id ＋ uuid，每次调用唯一。

    Why 不能只用 pid：同一进程内两个线程写同一目标会撞同一个临时文件
    （后到的 `write_text`／`os.replace` 当场失败，P-120 同族）。后缀保留
    `.tmp`，现有「无残留」断言（`*.tmp`）照旧盖得住。
    本模块是 comfyui_backend 的最底层（installer / manager / model_paths 都
    依赖它），故唯一名生成器落在这里供包内共用。
    """
    return target.with_name(
        f"{target.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex}.tmp"
    )


class DownloadError(Exception):
    """下载失败；`code` 是稳定判据。"""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or code
        super().__init__(self.message)


@dataclass(frozen=True)
class DownloadResult:
    path: Path
    resumed_from: int
    attempts: int
    already_present: bool = False


# `opener(url, headers) -> response`；response 只需这三格（urllib 同形）。
class ResponseLike(Protocol):
    status: int

    def read(self, size: int = -1) -> bytes: ...

    def close(self) -> None: ...


Opener = Callable[[str, Mapping[str, str]], ResponseLike]


def _sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_file(path: str | Path, expected_sha256: str, expected_size_bytes: int) -> None:
    """双校验：字节数 + sha256。任何一项不符都抛 `DownloadError`。"""
    target = Path(path)
    if not target.is_file():
        raise DownloadError("missing-file", f"文件不存在：{target}")

    actual_size = target.stat().st_size
    if expected_size_bytes > 0 and actual_size != expected_size_bytes:
        raise DownloadError(
            "size-mismatch",
            f"字节数不符：期望 {expected_size_bytes}，实际 {actual_size}（{target.name}）",
        )

    actual_sha256 = _sha256_of(target)
    if actual_sha256.lower() != expected_sha256.strip().lower():
        raise DownloadError(
            "sha256-mismatch",
            f"sha256 不匹配：期望 {expected_sha256[:12]}…，实际 {actual_sha256[:12]}…",
        )


# ---------- 失败冷却 ----------

def _cooldown_path(download_dir: Path) -> Path:
    return download_dir / DOWNLOAD_COOLDOWN_FILENAME


def _read_failed_at(path: Path) -> float | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get("failedAt")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _cooldown_remaining(path: Path, now: float, cooldown_sec: float) -> float:
    failed_at = _read_failed_at(path)
    if failed_at is None:
        return 0.0
    elapsed = now - failed_at
    # 时钟回拨时按「刚失败」处理：宁可按满额冷却，也不放行风暴重试。
    if elapsed < 0:
        return cooldown_sec
    remaining = cooldown_sec - elapsed
    return remaining if remaining > 0 else 0.0


def _record_failure(path: Path, now: float, reason: str) -> None:
    payload = {"failedAt": now, "reason": reason[:_COOLDOWN_REASON_MAX_CHARS]}
    temporary = _unique_temporary_path(path)
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        os.replace(temporary, path)
    except OSError as exc:
        logger.warning("写下载冷却文件失败（不影响本次报错）：%s", exc)
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _clear_failure(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("清理下载冷却文件失败：%s", exc)


# ---------- 路径与 URL ----------

def _validate_file_name(file_name: str) -> str:
    """清单里的文件名必须是裸文件名：不许 `..`、不许路径分隔符。"""
    if (
        not isinstance(file_name, str)
        or file_name.strip() == ""
        or file_name in (".", "..")
        or "/" in file_name
        or "\\" in file_name
        or Path(file_name).name != file_name
    ):
        raise DownloadError("invalid-file-name", f"清单文件名非法：{file_name!r}")
    return file_name


def _resolve_url(bundle: Bundle, region: str, url: str | None) -> str:
    download_url = url if url else bundle.urls.get(region, "")
    if not isinstance(download_url, str) or download_url.strip() == "":
        raise DownloadError(
            "region-unavailable", f"当前清单未提供 {region} 区域的后端下载地址"
        )
    scheme = urllib.parse.urlsplit(download_url).scheme.lower()
    if scheme not in SUPPORTED_DOWNLOAD_SCHEMES:
        raise DownloadError(
            "unsupported-url-scheme", f"不支持的下载协议：{scheme or '（空）'}"
        )
    return download_url


# ---------- 传输 ----------

def _default_opener(url: str, headers: Mapping[str, str]) -> ResponseLike:
    request = urllib.request.Request(url, headers=dict(headers))
    return urllib.request.urlopen(request, timeout=DOWNLOAD_REQUEST_TIMEOUT_SEC)


def _fetch_to_part(url: str, part: Path, opener: Opener) -> int:
    """把 URL 拉到 `.part`，返回「保留了多少既有字节」。

    服务端不认 Range（返回非 206）时整段重下——返回 0，调用方据此报 resumed_from。
    """
    offset = part.stat().st_size if part.is_file() else 0
    headers: dict[str, str] = {"Range": f"bytes={offset}-"} if offset > 0 else {}
    response = opener(url, headers)
    try:
        status = int(response.status)
        if offset > 0 and status != 206:
            offset = 0
        mode = "ab" if offset > 0 else "wb"
        with part.open(mode) as handle:
            while True:
                chunk = response.read(DOWNLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                handle.write(chunk)
    finally:
        response.close()
    return offset


def _copy_file_url(url: str, part: Path) -> None:
    parsed = urllib.parse.urlsplit(url)
    path_text = urllib.request.url2pathname(urllib.parse.unquote(parsed.path))
    if parsed.netloc and parsed.netloc not in ("", "localhost"):
        path_text = f"//{parsed.netloc}{path_text}"
    shutil.copyfile(path_text, part)


def _prepare_part(part: Path, expected_size: int) -> int:
    """清理明显坏掉的 `.part`，返回可续传的字节数。"""
    if not part.is_file():
        return 0
    size = part.stat().st_size
    if expected_size > 0 and size > expected_size:
        part.unlink(missing_ok=True)
        return 0
    return size


def _check_part(part: Path, bundle: Bundle) -> DownloadError | None:
    """校验 `.part`；返回 None 表示可提交，否则返回本次错误。"""
    if not part.is_file():
        return DownloadError("size-mismatch", "分片文件不存在")

    size = part.stat().st_size
    if bundle.size_bytes > 0 and size < bundle.size_bytes:
        # 保留分片，下一轮从断点续传。
        return DownloadError(
            "size-mismatch", f"下载不完整：{size}/{bundle.size_bytes} 字节"
        )
    if bundle.size_bytes > 0 and size > bundle.size_bytes:
        part.unlink(missing_ok=True)
        return DownloadError(
            "size-mismatch", f"下载字节数超出预期：{size}>{bundle.size_bytes}"
        )

    try:
        verify_file(part, bundle.sha256, bundle.size_bytes)
    except DownloadError as exc:
        # 内容坏了，续传没有意义：删掉，下一轮从头下。
        part.unlink(missing_ok=True)
        return exc
    return None


# ---------- 对外入口 ----------

def download_bundle(
    bundle: Bundle,
    download_dir: str | Path,
    *,
    region: str = "domestic",
    url: str | None = None,
    opener: Opener | None = None,
    sleep_impl: Callable[[float], None] = time.sleep,
    now_impl: Callable[[], float] = time.time,
    max_attempts: int = DOWNLOAD_MAX_ATTEMPTS,
    cooldown_sec: float = DOWNLOAD_FAILURE_COOLDOWN_SEC,
) -> DownloadResult:
    """下载并双校验一个后端包，返回 `.part` 已改名为终态的路径。"""
    if max_attempts < 1:
        raise ValueError("max_attempts 必须 >= 1")
    file_name = _validate_file_name(bundle.file)
    download_url = _resolve_url(bundle, region, url)

    root = Path(download_dir)
    root.mkdir(parents=True, exist_ok=True)
    final_path = root / file_name
    part_path = root / f"{file_name}.part"
    cooldown_path = _cooldown_path(root)

    if final_path.is_file():
        try:
            verify_file(final_path, bundle.sha256, bundle.size_bytes)
        except DownloadError as exc:
            logger.warning("已有包校验失败，删除后重下：%s", exc)
            final_path.unlink(missing_ok=True)
        else:
            _clear_failure(cooldown_path)
            return DownloadResult(final_path, resumed_from=0, attempts=0, already_present=True)

    remaining = _cooldown_remaining(cooldown_path, float(now_impl()), cooldown_sec)
    if remaining > 0:
        raise DownloadError(
            "cooldown-active", f"上次下载失败，冷却中（还剩 {remaining:.0f}s）"
        )

    scheme = urllib.parse.urlsplit(download_url).scheme.lower()
    fetch = opener or _default_opener
    last_error = DownloadError("download-failed", "下载未开始")

    for attempt in range(1, max_attempts + 1):
        resumed_from = _prepare_part(part_path, bundle.size_bytes)
        try:
            if not (bundle.size_bytes > 0 and resumed_from == bundle.size_bytes):
                if scheme == "file":
                    _copy_file_url(download_url, part_path)
                    resumed_from = 0
                else:
                    resumed_from = _fetch_to_part(download_url, part_path, fetch)
        except OSError as exc:
            last_error = DownloadError("download-failed", f"下载中断：{exc}")
        else:
            check_error = _check_part(part_path, bundle)
            if check_error is None:
                os.replace(part_path, final_path)
                _clear_failure(cooldown_path)
                return DownloadResult(
                    final_path, resumed_from=resumed_from, attempts=attempt
                )
            last_error = check_error

        logger.warning("第 %s/%s 次下载失败（%s）：%s", attempt, max_attempts, last_error.code, last_error.message)
        if attempt < max_attempts:
            sleep_impl(
                min(
                    DOWNLOAD_RETRY_BACKOFF_BASE_SEC**attempt,
                    DOWNLOAD_RETRY_BACKOFF_MAX_SEC,
                )
            )

    _record_failure(cooldown_path, float(now_impl()), last_error.message)
    raise last_error


__all__ = [
    "DownloadError",
    "DownloadResult",
    "download_bundle",
    "verify_file",
]
