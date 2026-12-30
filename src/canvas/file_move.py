"""把一份**已存在**的文件搬进落点：同盘走 `os.replace`（原子），跨盘回退 copy ＋ 删源。

## 为什么要有共用件

这是同一件处置的**第二个**调用方：

1. 语音隔离搬移（P2；**现调本文件**，调用点 `server/routers/voice_isolation.py` 的 `isolate_voice`）
   ——`mkdtemp` 落在**系统盘**、工作区在本仓那只盘，
   Windows 上 `os.replace` 跨盘必败（`[WinError 17]`＝`errno 18` `EXDEV`）；
2. yt-dlp 入册尾段（P4，`canvas/misc_ops.py` 的 `WebMedia.download`）——
   staging 在**服务进程 cwd** 下（`<cwd>/.stardust/tmp/…`），落点在工作区，
   cwd 与工作区**可以**不同盘。

第二份出现 ⇒ 抽到这里（工程规范 #4：重复超三行必须抽取）。
★ **收敛已完成（yt-dlp 第二批）**：P2 那份（`voice_isolation.py` 的
`_move_output_into_place`）已改成 import 本文件，连同只服务它的 `_error_code` 与
`import errno` 一并删除——**两个调用方现在都走这里**。

## 语义（与 P2 修法一致）

- **先试 `rename_with_retry`**（＝`os.replace` ＋ 瞬时占用有界退避，见下节）：
  同盘时它是 rename(2)/MoveFileExW(MOVEFILE_REPLACE_EXISTING) 语义——**原子**、
  且目标处的占位件（`generate_output_path` 抢名时落的 0 字节件）会被直接覆盖。
- **只在 `EXDEV`（跨卷）时回退** `shutil.copy2` ＋ 删源：跨卷没有原子 rename 可用，
  崩溃最多留半截产物（**不是原子的**，P2 已记录）。
- **其它 `OSError` 一律原样抛**：那是"写不进去"（占用、权限、磁盘满），
  不是"换了个卷"——吞掉它会把真故障伪装成成功。

## ★ 差异记录：瞬时占用有界退避

**加了什么**：`os.replace` 碰到 `EBUSY`／`EPERM`／`EACCES` 这三类时，按
[80, 200, 500, 1000]ms 退避重试（最多五次尝试）。这三类在 Windows 上大多是
"杀毒／索引器／另一个进程正拿着句柄"——**等一会儿就好**。退避表与错误码表
**不另立**，直接复用 `durable_write.rename_with_retry` 与
`constants.TRANSIENT_FILE_OPERATION_ERROR_CODES`（工程规范 #4：同一件事只有一处定义）。

**为什么加**：同盘的 `rename` 那条路径本身**不重试**——不加退避的话，
一次瞬时占用就是一次用户可见的失败（用户要自己重做一遍）。

**由来**：P4（yt-dlp 入册）真机第二发**命中过一次**瞬时 `[WinError 5]`，
`{ok:false}` 回到前端、重跑即过——实证见
早期验证记录（`real4-transient-winerror5.txt`）。当时记录为可裁项，
调度方定案：**加**。

**边界（只做这一格）**：① 只退那三类错误码，`ENOSPC`／路径非法等**立刻抛**；
② `EXDEV` **不进退避**——换个卷重试一万次还是换个卷，直接回退拷贝；
③ 重试用尽后**原样抛**，**不**退化成拷贝（占用不是"换了个卷"）；
④ 跨卷回退里的 `copy2`／`unlink` 这一步**没有**退避（那条路径也没有），不扩大改动面。

**撤法**：把 `rename_with_retry(source, target)` 换回 `os.replace(source, target)`，
并删掉 `tests/canvas/test_file_move.py` 里那三条退避用例即可——其余语义不变。

Why 不直接 `shutil.move`：它在 Windows 上会因 `os.rename` 撞上已存在的目标而**当场
走 copy 那条路**——把同盘的原子性也一起丢了（P2 那份实现的 Why，本文件模块头已承接下来）。

同类处置见 `archive_bundler._move_into_place`（`rename` ＋ `EXDEV` 回退）、
`asset_center/materializer.py` 的 `wire_workspace`（逐条目硬链接撞 `EXDEV` 改拷贝）。
"""

from __future__ import annotations

import errno
import os
import shutil
from typing import Any

from canvas.durable_write import rename_with_retry

__all__: list[str] = ["move_into_place"]


def _is_cross_device(error: OSError) -> bool:
    """跨卷判据：Python 侧统一落在 `errno.EXDEV`。

    Windows 上 `MoveFileExW` 的 `ERROR_NOT_SAME_DEVICE`（winerror 17）被解释器映射成
    `errno 18`——P2 的真跨盘 fixture（C: → D:）真跑走的就是这一格。
    非整数的 `errno`（构造出来的怪 `OSError`）按"不是跨卷"处置：宁可原样抛。
    """
    return error.errno == errno.EXDEV


def move_into_place(source: Any, target: Any) -> None:
    """同盘重命名（`fs.rename` 语义）的对应物 ＋ 有界退避 ＋ 跨卷回退。

    调用方在 `async def` 里时**必须**经 `asyncio.to_thread`——**这之后这条更要紧**：
    函数不只是同步 I/O，退避那几格里还会 `time.sleep` 最多 1.78 秒，
    直接在事件循环上跑就是整站冻住 1.78 秒（仓库规矩 #1）。
    """
    try:
        rename_with_retry(source, target)
        return
    except OSError as error:
        if not _is_cross_device(error):
            raise
    shutil.copy2(source, target)
    os.unlink(source)
