r"""`wipeAll`——资产中心清根支（`?wipe=disk` 的执行体，D-5 本文件新建）。

**为什么在独立文件而不进 `bundle.py`**：那份文件的模块头与
`__init__.py`／`service.py` 三处都明写「`wipeAll` 不建——唯一消费方
`POST internal/reset`」；用户定案判做（若做 `internal/reset`，
`wipeAll` 随之补上）——本文件就是那一补。改 `bundle.py` 不在本文件允许清单里 ⇒
新文件、复用它的公开面（`resolve_root` / `reset`）。

## 语义

1. **env 闸**：`STARDUST_RESET_ALLOW_WIPE !== "1"` ⇒ 先 warn、再 400
   `{code:"invalid_request", message:"Asset-center disk wipe is disabled. …"}`——
   闸是防误触的唯一护栏：没有开关的误调用（比如生产环境里的一次 stray 调用）
   吃 400，而不是清掉用户的库。
2. **先关库再删**：`reset()` 放掉 sqlite 句柄，Windows 上文件占用是删根的头号
   死因。
3. **`rm -rf` ＋ force**：`{recursive: true, force: true}`——force = 目标不在盘上
   **不算错**；其余失败（占用/权限）原样冒，路由层翻 500。
4. **射程＝根内**（`.video-streams` 在内、缩略图缓存不在）；工作区侧 junction
   （`<ws>/.stardust/materialized-entities/<eid>/`）在根外，悬空但无害、下次
   `materialize()` 自愈。
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
from typing import Any, Final

from canvas.asset_center.error_envelope import BadRequestError

logger = logging.getLogger(__name__)

ENV_STARDUST_RESET_ALLOW_WIPE: Final = "STARDUST_RESET_ALLOW_WIPE"

# `BadRequestError` 的载荷（httpStatus 由信封补）。
WIPE_DISABLED_PAYLOAD: Final[dict[str, str]] = {
    "code": "invalid_request",
    "message": (
        "Asset-center disk wipe is disabled. Set STARDUST_RESET_ALLOW_WIPE=1 to "
        "enable (dev/test only)."
    ),
}


async def wipe_all(bundle_service: Any) -> None:
    """`wipeAll`：闸 → 关库 → rm 根 → warn。

    失败（rm 非 ENOENT 错）原样冒——路由层按非 Http 异常翻 500 信封。
    """
    if os.environ.get(ENV_STARDUST_RESET_ALLOW_WIPE) != "1":
        # 先 warn 再抛（次序有意如此：拒绝也要先留痕）。
        logger.warning('wipeAll refused: STARDUST_RESET_ALLOW_WIPE is not "1"')
        raise BadRequestError(dict(WIPE_DISABLED_PAYLOAD))
    root_path = bundle_service.resolve_root()
    # Why 先 reset：sqlite 句柄不放，Windows 上根目录必然删不干净。
    bundle_service.reset()
    try:
        await asyncio.to_thread(shutil.rmtree, root_path)
    except FileNotFoundError:
        # `force: true` 的那一格：目标不在盘上按成功办。
        pass
    logger.warning("wipeAll: removed asset-center root %s", root_path)


__all__: list[str] = [
    "ENV_STARDUST_RESET_ALLOW_WIPE",
    "WIPE_DISABLED_PAYLOAD",
    "wipe_all",
]
