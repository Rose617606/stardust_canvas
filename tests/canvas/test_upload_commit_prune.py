"""`canvas.upload_commit.prune_abandoned_staged_uploads` 的孤儿清剪契约。

Why 单独立一份：启动期这条清剪对 `os.scandir` 返回的 `DirEntry` 用了
`with file_entry:` —— `DirEntry` 不是上下文管理器，Python 3.14 上第一个条目就抛
`TypeError`，被 `server.entry.boot_workspace` 的 `_warn_only` 吞成一条 warning：
**>7 天的孤儿暂存件永远不清、持续堆盘**。回归钉两件事：旧世代的文件与世代目录
都被删；7 天内的在途世代保留（排除"把整棵暂存树都清了"这种过度清剪）。

这里只测函数本体；真机启动链路（`entry.main` → `boot_workspace`）的同一判据由
接缝测试 `tests/seam/test_fault_process_kill.py` 守。
"""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

from canvas.upload_commit import (
    UPLOAD_STAGING_DIR,
    prune_abandoned_staged_uploads,
)

# 判断用的年龄比保留期（7 天）多一整天——不贴着 cutoff 边界打，避免时钟粒度误判。
_STALE_AGE_SECONDS = 8 * 24 * 60 * 60


def _make_generation(staging_root: Path, *, age_seconds: int) -> tuple[Path, Path]:
    """造一个 `<uuid>/upload.bin` 暂存世代，并把文件 mtime 拨到 `age_seconds` 前。"""
    generation_dir = staging_root / str(uuid.uuid4())
    generation_dir.mkdir(parents=True)
    file_path = generation_dir / "upload.bin"
    file_path.write_bytes(b"payload")
    epoch = time.time() - age_seconds
    os.utime(file_path, (epoch, epoch))
    return generation_dir, file_path


def test_旧孤儿世代被清剪_新鲜世代保留(tmp_path: Path) -> None:
    """旧世代：文件删除且世代目录收掉；新鲜世代：文件与目录都保留。"""
    workspace = tmp_path / "workspace"
    staging_root = workspace / UPLOAD_STAGING_DIR
    stale_dir, stale_file = _make_generation(staging_root, age_seconds=_STALE_AGE_SECONDS)
    fresh_dir, fresh_file = _make_generation(staging_root, age_seconds=0)

    prune_abandoned_staged_uploads(str(workspace))

    assert not stale_file.exists(), ">7 天的孤儿暂存文件仍在盘上——清剪没有生效"
    assert not stale_dir.exists(), "清空后的孤儿世代目录仍在盘上"
    assert fresh_file.exists(), "7 天内的在途暂存文件被误删（误伤）"
    assert fresh_dir.exists(), "7 天内的在途世代目录被误删（误伤）"
