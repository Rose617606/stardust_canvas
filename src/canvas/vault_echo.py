"""回声抑制：网关**自己**弄出来的 unlink / add，别让文件监听器再当一次外部改动处理。

本模块是这一族的状态与语义：两张表 + 四个方法 + 三个常量。

## 它治的是什么病

文件监听器给"改名"留了一条 5.5 秒宽限（`RENAME_GRACE_MS`）：看见 unlink 后不立刻处理，
等一等是否紧跟一个 add（改名 = 一对 unlink+add）。网关**自己**动手删文件时，这条宽限
纯属多余，而且有害：那 5.5 秒里"数据库行已经同步删掉、盘上的槽也空了"，同路径再来一次
导入 / 入册 / 跟踪，就会撞 SQLite 的唯一约束（同一路径不能在册两次）。

修法是**分道**：API 引发的变更**先把行同步删掉**，同时告诉监听器"接下来那个 unlink 是
我自己的回声，别排进宽限队列"。我们没碰过的路径上那些事件照旧走宽限延迟删除。

## TTL 表（三个常量）

| 常量 | 值 | 用途 |
|---|---|---|
| `RENAME_GRACE_MS` | 5500 | 延迟删除的宽限窗口；本模块不读它，消费者是 `asset_handlers.py` 的 `DeferredDeleteTimers` |
| `EXPECTED_UNLINK_TTL_MS` | 10000 | `expect_unlink` 的默认 TTL |
| `EXPECTED_ADD_TTL_MS` | 10000 | `expect_add` 的默认 TTL |

三个常量的语义：

- 表里存的是**到期时刻**（`now + ttl`），不是剩余时长；
- **消费一次就删**，新鲜过期都删：过期的也删——否则一个陈旧标记会一直压着同名的、
  后来**真正外部**的那次变更；
- 过期消费回 `False`（不抑制）并打一行 debug：含义是"事件比 TTL 晚到，抑制没生效，
  回落宽限延迟删除那条路"；
- 新鲜判据是 **`expiry > now`**（严格大于），清扫判据是 **`expiry <= now`**（含等号）
  ——同一个边界的两个方向；
- **TTL 允许负数**：留给测试构造"已经过期"的条目，免得去拨系统时钟（"过期"那一支
  不 mock 时间也跑得到）；
- 清扫是**机会性**的：没有独立清扫线程，生产者每次动手前先扫一遍（`AssetEventGate`
  的 `expect_add` / `expect_unlink` 与 `file_ops.py` 的删除路径都这么做）。

## 接线面

- **消费者**：`asset_event_gate.py` 的 `EchoGate.should_skip` 调用
  `consume_expected_add` / `consume_expected_unlink`（四处：单事件、改名配对的两侧）；
  `AssetEventGate` 由 `server/entry.py` 接线。
- **生产者**：`expect_unlink` 由 `file_ops.py` 的 `_with_unlink_guard` 在删行之后记录；
  `expect_add` 由 `asset_missing.py` 的 `_expect_add` 在把工作区外文件拷进来之前记录，
  失败路径用 `_burn_expected_add` 消费掉标记。
- 项目资产锚点物化那一族（含它自己的表与清理）**本仓没有对应实现**。
- 关机路径还有一个已知缺口：`boot_reconcile_async` 是 **daemon 线程**，
  `shutdown_workspace()` **不 join** 它，因此对账跑到一半时会先关库。后果未测出；
  同一缺口在 `server/entry.py` 的 `WatcherSubscription.dispose` 附近也有记录。

## 取舍

- **实例级状态**：两张表属于 `EchoSuppression` 实例，**不建进程级单例**。同一个进程里
  可以同时活着多个 app / 工作区；工作区相对路径**不是全局唯一的**（每个工作区都有
  自己的 `photo.png`），共用一张表会让 A 工作区的标记去抑制 B 工作区里同名的文件。
  实例由接线方持有。
- **时钟注入**：构造时收一个 `now_ms_callable`（默认 `_now_ms_default`，与
  `vault_reconcile.py` 共用同一份实现，即毫秒挂钟）。Why：新鲜 / 过期是这一族**唯一**
  的行为分支，注入时钟才能不拨系统时钟把两支都跑到（测试同时用负 TTL 造过期条目）。
- **清扫先取键列表再删**：Python 不允许一边遍历 dict 一边删键；先 `list(...)` 再按
  `expiry <= now` 删，删的是同一批键。
- `reset_volatile_watcher_state` 只清两张表：取消延迟删除定时器那一句在监听侧
  （`asset_handlers.py` 的 `cancel_all_pending_deletions`），锚点物化表本仓没有。
  方法名描述的是"清掉易变的监听状态"，不按"本模块没有 watcher"改名。
- `RENAME_GRACE_MS` 落在本模块：它与两个 TTL 一起构成同一组时间常量。⚠️ **本模块没有
  任何代码读它**——消费者是延迟删除的定时器池（`asset_handlers.py` 的
  `DeferredDeleteTimers`）；保留它是为了让这组常量只有一个出处。
- **键不做规范化也不做校验**：存进去什么串就是什么串，由生产 / 消费两侧保证给同一种
  （工作区相对 POSIX 路径）。两侧给的串不一样 = 抑制不生效，且**没有报错**
  （见用例 `test_键是字节相等_不做规范化`）。
"""

from __future__ import annotations

import logging
from typing import Callable, Final

from .vault_reconcile import _now_ms_default  # noqa: PLC2701 —— 同一族，见模块 docstring「取舍」

logger = logging.getLogger("canvas.vault_echo")

# ── 三个时间常量 ────────────────────────────────

# 延迟删除的宽限窗口（毫秒）：监听器看到 unlink 后等这么久，看是否紧跟一个 add。
# ⚠️ 本模块没有消费者；消费者是 `asset_handlers.py` 的 `DeferredDeleteTimers`。
RENAME_GRACE_MS: Final = 5_500
# `expect_unlink` 的默认 TTL（毫秒）。
EXPECTED_UNLINK_TTL_MS: Final = 10_000
# `expect_add` 的默认 TTL（毫秒）——与上面那个**是两个独立常量**，别合并：
# 两者值相同，但将来只调一侧是允许的。
EXPECTED_ADD_TTL_MS: Final = 10_000


class EchoSuppression:
    """两张"这次改动是我干的"表 + 消费语义。

    表里的值是**到期时刻**（毫秒），键是调用方给的工作区相对 POSIX 路径**原样**
    （不 normalize，见模块 docstring 最后一条）。
    """

    def __init__(self, *, now_ms_callable: Callable[[], int] | None = None) -> None:
        # 默认时钟是毫秒挂钟；注入点见模块 docstring 的「取舍」。
        self._now = now_ms_callable if now_ms_callable is not None else _now_ms_default
        # 两张表：unlink 回声与 add 回声各一张，互不干扰。
        # 值恒为整数（`now + ttl_ms`），所以 `None` 只可能是"这个键不在"。
        self.expected_unlinks: dict[str, int] = {}
        self.expected_adds: dict[str, int] = {}

    def expect_unlink(self, rel_path: str, ttl_ms: int = EXPECTED_UNLINK_TTL_MS) -> None:
        """记一笔"这个 unlink 是我干的"。

        同键重记**覆盖**（不是续期、不是取最大）——幂等性就靠这条：重复记录只刷新
        到期时刻。

        ⚠️ `ttl_ms` 可以是负数（留给测试）：存进去的就是一个**已经过期**的到期时刻，
        消费时回 `False`。
        """
        self.expected_unlinks[rel_path] = self._now() + ttl_ms

    def consume_expected_unlink(self, rel_path: str) -> bool:
        """这次 unlink 是不是我自己的回声？**顺手把条目吃掉**。

        两个方向一致：**没有条目**回 `False`（外面那条路照常走）；**有过期或新鲜**
        都先删掉再判——过期的也要删，否则一个陈旧标记会压着后来真正外部的那次 unlink。
        过期时打一行 debug，说明事件比 TTL 晚到、抑制没有生效。
        """
        expiry = self.expected_unlinks.get(rel_path)
        if expiry is None:
            return False
        del self.expected_unlinks[rel_path]
        fresh = expiry > self._now()
        if not fresh:
            logger.debug(
                "expect_unlink flag for %s expired before the file watcher fired; "
                "falling back to the grace-period deferred-delete path",
                rel_path,
            )
        return fresh

    def expect_add(self, rel_path: str, ttl_ms: int = EXPECTED_ADD_TTL_MS) -> None:
        """`expect_unlink` 的 add 侧对应物。

        用处：把工作区外的文件拷进来之前先记一笔，让随后那个 add 回声被跳过——那一格
        没有占位行，晚到的 add 会走"按路径已存在"的快路（不新建行），界面才不会闪。
        """
        self.expected_adds[rel_path] = self._now() + ttl_ms

    def consume_expected_add(self, rel_path: str) -> bool:
        """这次 add 是不是我自己的回声？**顺手把条目吃掉**。

        与 unlink 侧同一套语义（缺失 → `False`；有则先删再判新鲜度；过期打 debug）。
        过期那一格的 debug 文案把后果写全了：晚到会进入资产记录，并在按路径查询那一格
        无操作掉（行已经被重绑过了）。
        """
        expiry = self.expected_adds.get(rel_path)
        if expiry is None:
            return False
        del self.expected_adds[rel_path]
        fresh = expiry > self._now()
        if not fresh:
            logger.debug(
                "expect_add flag for %s expired before the file watcher fired; the add will enter "
                "asset enrollment and no-op on path lookup (row already rebound)",
                rel_path,
            )
        return fresh

    def sweep_expired_echoes(self) -> None:
        """把过期的条目从两张表里丢掉。

        "两张都空就早退"不写：早退与不早退的结果都是不动，只会多一条测不到的语句。
        两个循环的判据（`expiry <= now`）与遍历顺序保持稳定。
        """
        now = self._now()
        # 先 `list(...)` 再删：Python 不允许边遍历 dict 边删键；删的是同一批满足 `expiry <= now` 的键。
        for rel_path, expiry in list(self.expected_unlinks.items()):
            if expiry <= now:
                del self.expected_unlinks[rel_path]
        for rel_path, expiry in list(self.expected_adds.items()):
            if expiry <= now:
                del self.expected_adds[rel_path]

    def reset_volatile_watcher_state(self) -> None:
        """清掉两张表。

        Why 必须有这个动作：工作区相对路径**不是全局唯一的**（每个工作区都有自己的
        `photo.png`），切工作区时留下的一笔标记会去抑制另一个工作区里同 basename 的
        正常 add / unlink。

        ⚠️ 只清两张表：取消延迟删除定时器由监听侧的 `cancel_all_pending_deletions`
        负责，锚点物化表本仓没有对应实现。方法名说的是"清掉易变的监听状态"，
        不要因为本模块不监听就改名。
        """
        self.expected_unlinks.clear()
        self.expected_adds.clear()


__all__ = [
    "EXPECTED_ADD_TTL_MS",
    "EXPECTED_UNLINK_TTL_MS",
    "RENAME_GRACE_MS",
    "EchoSuppression",
]
