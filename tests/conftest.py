"""会话级哨兵：测试不许把污染落进真机资产中心（审计 #8）。

**Why**：2026-09-22 M6-b/M6-c 复核探针把 `STARDUST_ASSET_CENTER_DIR` 设在测试主循环
而不是操作内，`resolve_root` 回落到真机默认根，把两个 14 字节
`RELVAULT-BYTES` 假图写进了用户的 `~/StardustCanvas/.asset-center/attachments/`。
单测全绿，污染只在真机可见——这类事故没有测试层判据就永远逮不住。

**做法**：会话开始/结束各给「默认资产中心根」的文件面拍一次快照
（路径 + 大小 + mtime_ns；主库按 sha256，因为 SQLite 写入可能不改 mtime 语义）。
有增/删/改就让会话收尾失败并点名文件。

**覆盖边界（明写，别当全覆盖）**：
- `meta/asset-center.sqlite-wal` / `-shm` 是只读开库也会出现的运行时边车，**不在快照内**；
- 只写库内行、不落任何非-meta 文件的污染**抓不到**（已知事故会落 blob，本哨兵抓得住）；
- `STARDUST_ASSET_CENTER_DIR` 显式设置 = 测试明确指定了根，由设置者自己负责——
  本哨兵只管「没设 env ⇒ 回落真机默认根」这条事故路径。
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from canvas.asset_center.paths import default_asset_center_root
from canvas.value_semantics import trim_text

_SQLITE_MAIN_RELATIVE = Path("meta") / "asset-center.sqlite"
# 只读开库也会创建/改写这两个边车，不能拿它们当污染判据
_SQLITE_RUNTIME_RELATIVE = {
    Path("meta") / "asset-center.sqlite-wal",
    Path("meta") / "asset-center.sqlite-shm",
}


def _snapshot(root: Path) -> dict[str, tuple[int, int]]:
    """文件面快照：相对路径 → (大小, 指纹)。

    Why 主库用 sha256 而不是 mtime：SQLite 的写入可以先落在 WAL、主库 mtime
    不变；内容哈希才看得见「库真的被改了」。其余文件用 mtime_ns。
    """
    snapshot: dict[str, tuple[int, int]] = {}
    if not root.is_dir():
        return snapshot
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if relative in _SQLITE_RUNTIME_RELATIVE:
            continue
        stat = path.stat()
        if relative == _SQLITE_MAIN_RELATIVE:
            digest = hashlib.sha256(path.read_bytes()).digest()
            fingerprint = int.from_bytes(digest[:8], "big")
        else:
            fingerprint = stat.st_mtime_ns
        snapshot[str(relative)] = (stat.st_size, fingerprint)
    return snapshot


@pytest.fixture(scope="session", autouse=True)
def guard_real_asset_center_pollution() -> Iterator[None]:
    """会话前后比对真机默认资产中心根；变了就点名失败。"""
    if trim_text(os.environ.get("STARDUST_ASSET_CENTER_DIR") or "") != "":
        yield
        return
    root = Path(default_asset_center_root())
    before = _snapshot(root)
    yield
    after = _snapshot(root)
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = sorted(
        name for name in set(before) & set(after) if before[name] != after[name]
    )
    if added or removed or changed:
        pytest.fail(
            f"会话期间真机资产中心发生了变化（{root}）：新增={added} "
            f"删除={removed} 变更={changed}。最可能是测试污染（测试必须把 "
            f"STARDUST_ASSET_CENTER_DIR 指向 tmp 目录）；若另有真实进程在写，请先关掉再跑。",
            pytrace=False,
        )


# ── P-74：判活 tripwire（三处调用方共用）──────────────────────────────


class _ProcessKillTripwire:
    """`os` 的替身：`kill` 一被调用就记录并抛 `AssertionError`。

    Why 用 tripwire 而不是 grep 源码：grep 只能看"现在写了什么"，看不见运行时
    真的走了哪条分支；这里把判活实现看见的 `os` 换掉，Windows 分支一旦退回
    `os.kill(pid, 0)`（signal 0 == CTRL_C_EVENT），测试当场红。
    """

    def __init__(self, real: Any) -> None:
        self._real = real
        self.kill_calls: list[tuple[int, int]] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)

    def kill(self, pid: int, signal_number: int) -> None:
        self.kill_calls.append((pid, signal_number))
        raise AssertionError(
            "Windows 判活不许调 os.kill(pid, 0)：signal 0 == CTRL_C_EVENT（P-74）"
        )


@pytest.fixture
def os_kill_tripwire(monkeypatch: pytest.MonkeyPatch) -> _ProcessKillTripwire:
    """只换**共享判活模块**（`canvas.process_status`）命名空间里的 `os`。

    Why 不换全局 `os`：`monkeypatch.setattr(os, "kill", …)` 会把本进程里所有
    `os.kill` 一起换掉；这里只让判活实现看见的那一个被换掉。
    """
    from canvas import process_status as process_status_module

    recorder = _ProcessKillTripwire(os)
    monkeypatch.setattr(process_status_module, "os", recorder)
    return recorder
