"""回声抑制那一族：两张表、四个方法、三个常量。

**行为分支只有两个方向**：新鲜（抑制）与过期（不抑制、打一行 debug），所以边界
（`expiry > now` 对 `expiry <= now`）单独占了三条。

三处测试前提，先写在最上面：

1. **时钟一律注入**（`_Clock` 直接读 / 改 `.value`）：被测实现读的是注入的毫秒时钟；
   "过期"这一支用**负 TTL** 造——两种手段这里都用，不拨系统时钟。
2. **唯一不注入时钟的那一条**是 `test_默认时钟_不注入也能用`：它证明默认那支真的读
   系统挂钟，不是"必须注入才转"。
3. 这一族**此刻没有生产者也没有消费者**，所以用例全部直接调四个方法——没有一条需要
   监听器或服务实例在场。
"""

import logging
import time

import pytest

from canvas.vault_echo import (
    EXPECTED_ADD_TTL_MS,
    EXPECTED_UNLINK_TTL_MS,
    RENAME_GRACE_MS,
    EchoSuppression,
)

NOW_MS = 1_700_000_000_000


class _Clock:
    """可读可改的毫秒时钟（`now_ms_callable` 的注入点）。"""

    def __init__(self, now: int = NOW_MS) -> None:
        self.value = now

    def __call__(self) -> int:
        return self.value


def _echo(now: int = NOW_MS) -> tuple[EchoSuppression, _Clock]:
    """一份实例 + 它读的那个钟（改 `clock.value` 就是让时间走）。"""
    clock = _Clock(now)
    return EchoSuppression(now_ms_callable=clock), clock


# ── 三个常量 ────────────────────────────────────────────────


def test_三个常量逐字固定() -> None:
    """`RENAME_GRACE_MS = 5500`、`EXPECTED_UNLINK_TTL_MS = 1e4`、`EXPECTED_ADD_TTL_MS = 1e4`。

    ⚠️ 两个 TTL 是**两个独立常量**（值相同），别合并。
    """
    assert RENAME_GRACE_MS == 5_500
    assert EXPECTED_UNLINK_TTL_MS == 10_000
    assert EXPECTED_ADD_TTL_MS == 10_000


# ── expectUnlink / consumeExpectedUnlink ─────────────────────


def test_标记之后消费_新鲜的回_True_且条目被吃掉() -> None:
    """新鲜 → `True`，**而且条目当场删掉**（第二次消费就不认了）。

    这就是"消费一次"的语义：同一个 unlink 只抑制一次；无论新鲜还是过期，条目都会被
    吃掉——过期的那一笔也一样。
    """
    echo, _ = _echo()

    echo.expect_unlink("a/b.png")

    assert echo.consume_expected_unlink("a/b.png") is True
    assert echo.expected_unlinks == {}
    assert echo.consume_expected_unlink("a/b.png") is False


def test_没有标记的路径_回_False_也不建条目() -> None:
    """没有标记的路径**不抛、不建条目**，直接回 `False`。

    这是"外部改动照常走 Tier 1"那一支：网关没记过这笔，监听器就该按普通事件处理。
    """
    echo, _ = _echo()

    assert echo.consume_expected_unlink("never/seen.png") is False
    assert echo.expected_unlinks == {}


def test_过期标记_回_False_条目照样删_并打那行_debug(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """过期 → `False` + 那行 debug，**条目照样删掉**。

    那行 debug 的含义：事件比 TTL 晚到，于是抑制静默失效、回落 Tier 1 延迟删除那条
    路；频繁出现说明 TTL 该调大。

    ⚠️ "条目照样删"这一半比"回 False"更要紧：陈旧的标记不删，就会一直压着后来
    **真正外部**的那次同名 unlink。
    """
    echo, _ = _echo()
    caplog.set_level(logging.DEBUG, logger="canvas.vault_echo")

    echo.expect_unlink("a/b.png", ttl_ms=-1)

    assert echo.consume_expected_unlink("a/b.png") is False
    assert echo.expected_unlinks == {}
    assert (
        "expect_unlink flag for a/b.png expired before the file watcher fired; "
        "falling back to the grace-period deferred-delete path" in caplog.text
    )


def test_新鲜的那一支不打日志(caplog: pytest.LogCaptureFixture) -> None:
    """debug 只在**过期**那一支打——新鲜时全程安静（快乐路径不刷日志）。"""
    echo, _ = _echo()
    caplog.set_level(logging.DEBUG, logger="canvas.vault_echo")

    echo.expect_unlink("a/b.png")

    assert echo.consume_expected_unlink("a/b.png") is True
    assert caplog.text == ""


def test_到期时刻正好等于当下_不算新鲜() -> None:
    """边界：新鲜判据是**严格大于**（`expiry > now`），所以 `expiry == now` 是**过期**。

    用 `ttl_ms=0` 造出"到期时刻 = 当下"这一格，不要负 TTL（那一格是另一条画像）。
    """
    echo, _ = _echo()

    echo.expect_unlink("a/b.png", ttl_ms=0)

    assert echo.consume_expected_unlink("a/b.png") is False


def test_多出一毫秒就算新鲜_时钟走过一毫秒就过期() -> None:
    """同一个边界的另一侧：`ttl_ms=1` 在**同一毫秒**内是新鲜的；钟走 1ms 之后就不新鲜。

    `RENAME_GRACE_MS = 5500` 的宽限窗口是同一套读法（毫秒整数比较），
    所以这一格的意义是"判据是整数比较，不是 `>=` 也不是四舍五入"。
    """
    echo, clock = _echo()

    echo.expect_unlink("a/b.png", ttl_ms=1)
    assert echo.consume_expected_unlink("a/b.png") is True

    echo.expect_unlink("a/b.png", ttl_ms=1)
    clock.value += 1
    assert echo.consume_expected_unlink("a/b.png") is False


def test_重记同一个键是覆盖_不是续期也不是取最大() -> None:
    """同键再记一次是**覆盖**。

    所以"先记一笔长的、再记一笔短的"落下来是短的——别按"续期 / 取最大值"去实现
    （删除接口的幂等那条正是靠"重记只是刷新 TTL"）。
    """
    echo, _ = _echo()

    echo.expect_unlink("a/b.png", ttl_ms=EXPECTED_UNLINK_TTL_MS)
    echo.expect_unlink("a/b.png", ttl_ms=0)

    assert echo.consume_expected_unlink("a/b.png") is False

    echo.expect_unlink("a/b.png", ttl_ms=-1)
    echo.expect_unlink("a/b.png", ttl_ms=EXPECTED_UNLINK_TTL_MS)

    assert echo.consume_expected_unlink("a/b.png") is True


def test_陈旧标记被吃之后_同名的新标记照常生效() -> None:
    """过期消费不该把这一格永久污染：陈旧的标记永远不会静默压住后来真正外部的同名
    unlink；吃干净之后，新的一笔照常抑制。"""
    echo, _ = _echo()

    echo.expect_unlink("a/b.png", ttl_ms=-1)
    assert echo.consume_expected_unlink("a/b.png") is False

    echo.expect_unlink("a/b.png")
    assert echo.consume_expected_unlink("a/b.png") is True


# ── expectAdd / consumeExpectedAdd ───────────────────────────


@pytest.mark.parametrize(
    ("ttl_ms", "expected"),
    [(EXPECTED_ADD_TTL_MS, True), (-1, False), (0, False), (1, True)],
)
def test_add_侧与_unlink_侧同一套语义(ttl_ms: int, expected: bool) -> None:
    """add 侧与 unlink 侧**语义一致**（缺失 → `False`；有则先删再判新鲜度）。

    `(ttl, 期望)` 四格就是那套语义的四个角：默认 TTL 新鲜 / 负数过期 / 到期时刻等于当下
    （过期）/ 多一毫秒（新鲜）。
    """
    echo, _ = _echo()

    echo.expect_add("a/b.png", ttl_ms=ttl_ms)

    assert echo.consume_expected_add("a/b.png") is expected
    assert echo.expected_adds == {}
    assert echo.consume_expected_add("a/b.png") is False


def test_没有标记的_add_回_False() -> None:
    """外部 add 照常入册（这是"外部改动走 Tier 1"那条注记相反的那一面）。"""
    echo, _ = _echo()

    assert echo.consume_expected_add("never/seen.png") is False


def test_过期的_add_打的是另一句文案(caplog: pytest.LogCaptureFixture) -> None:
    """过期的 add 打的是另一句文案，比 unlink 侧写得更全：它把"晚到会怎样"讲清楚——
    进资产入册、在按路径查询那一格无操作掉（行已经被重绑过）。本用例用整句断言钉住它。"""
    echo, _ = _echo()
    caplog.set_level(logging.DEBUG, logger="canvas.vault_echo")

    echo.expect_add("a/b.png", ttl_ms=-1)

    assert echo.consume_expected_add("a/b.png") is False
    assert (
        "expect_add flag for a/b.png expired before the file watcher fired; the add will enter "
        "asset enrollment and no-op on path lookup (row already rebound)" in caplog.text
    )


def test_两张表互不干扰() -> None:
    """两张表彼此**独立**：add 的标记不该抑制 unlink，反之亦然。"""
    echo, _ = _echo()

    echo.expect_add("a/b.png")
    echo.expect_unlink("a/b.png")

    assert echo.consume_expected_unlink("a/b.png") is True
    # add 那一笔还在（unlink 的消费只吃 unlink 那张表）。
    assert echo.expected_adds == {"a/b.png": NOW_MS + EXPECTED_ADD_TTL_MS}
    assert echo.consume_expected_add("a/b.png") is True


# ── sweepExpiredEchoes ──────────────────────────────────────


def test_清扫_两张表都扫_删过期留未过期() -> None:
    """两个循环各扫一张表，判据是 `expiry <= now`。

    四格：unlink 新鲜 / unlink 过期 / add 新鲜 / add 过期——**只该少掉后两个**。
    """
    echo, _ = _echo()

    echo.expect_unlink("keep-a.png", ttl_ms=EXPECTED_UNLINK_TTL_MS)
    echo.expect_unlink("drop-a.png", ttl_ms=-1)
    echo.expect_add("keep-b.png", ttl_ms=EXPECTED_ADD_TTL_MS)
    echo.expect_add("drop-b.png", ttl_ms=-1)

    echo.sweep_expired_echoes()

    assert echo.expected_unlinks == {"keep-a.png": NOW_MS + EXPECTED_UNLINK_TTL_MS}
    assert echo.expected_adds == {"keep-b.png": NOW_MS + EXPECTED_ADD_TTL_MS}


def test_清扫_到期时刻正好等于当下_也要删() -> None:
    """边界：清扫是 `<= now`（含等号），而消费的新鲜判据是 `> now`——同一个边界的两个方向。

    这一格与 `test_到期时刻正好等于当下_不算新鲜` 是**配对**的：同一条 `ttl_ms=0`
    的条目，先清扫会被丢掉、先消费会被判过期——两条都不抑制。
    """
    echo, _ = _echo()

    echo.expect_unlink("a/b.png", ttl_ms=0)
    echo.expect_add("a/b.png", ttl_ms=0)

    echo.sweep_expired_echoes()

    assert echo.expected_unlinks == {}
    assert echo.expected_adds == {}


def test_清扫_空表不炸_连扫两次也一样() -> None:
    """空表这一格："两张都空就早退"这条优化在这里**不可观测**，
    所以只钉"不炸、无副作用"。"""
    echo, _ = _echo()

    echo.sweep_expired_echoes()
    echo.sweep_expired_echoes()

    assert echo.expected_unlinks == {}
    assert echo.expected_adds == {}


def test_清扫不动新鲜条目的到期时刻() -> None:
    """清扫只删键，不改值——新鲜条目的到期时刻原样留着。"""
    echo, clock = _echo()

    echo.expect_unlink("a/b.png", ttl_ms=EXPECTED_UNLINK_TTL_MS)
    clock.value += EXPECTED_UNLINK_TTL_MS - 1
    echo.sweep_expired_echoes()

    assert echo.expected_unlinks == {"a/b.png": NOW_MS + EXPECTED_UNLINK_TTL_MS}
    assert echo.consume_expected_unlink("a/b.png") is True


# ── resetVolatileWatcherState ───────────────────────────────


def test_reset_两张表都清() -> None:
    """两张表各一句 `clear()`。"""
    echo, _ = _echo()

    echo.expect_unlink("a.png")
    echo.expect_add("b.png")

    echo.reset_volatile_watcher_state()

    assert echo.expected_unlinks == {}
    assert echo.expected_adds == {}


def test_reset_只影响自己这一个实例() -> None:
    """Why 不建进程级单例：工作区相对路径不是全局唯一的，
    共用一张表会让 A 工作区的标记去抑制 B 工作区里同名的那个文件。两份实例必须互不可见。"""
    first, _ = _echo()
    second, _ = _echo()

    first.expect_unlink("photo.png")
    second.expect_unlink("photo.png")

    first.reset_volatile_watcher_state()

    assert first.consume_expected_unlink("photo.png") is False
    assert second.consume_expected_unlink("photo.png") is True


# ── 键的形状（不做规范化）──────────────────────────────────


@pytest.mark.parametrize(
    "other",
    ["./a/b.png", "a\\b.png", "/abs/a/b.png", "A/b.png", "a/b.png "],
)
def test_键是字节相等_不做规范化(other: str) -> None:
    """键是调用方给的串**原样**：不 normalize、不大小写折叠、不认反斜杠、不吃空白。

    所以生产 / 消费两侧必须给同一种串（工作区相对 POSIX 路径），否则抑制不生效
    **而且不会报错**。这一条是接线时的判据。
    """
    echo, _ = _echo()

    echo.expect_unlink("a/b.png")

    assert echo.consume_expected_unlink(other) is False
    # 原来那一笔还在（被消费的是别人，不是它）。
    assert echo.expected_unlinks == {"a/b.png": NOW_MS + EXPECTED_UNLINK_TTL_MS}


# ── 默认时钟（不注入）──────────────────────────────────────────


# 默认钟的**量级下界**：默认钟回的是真实 epoch 毫秒，2020-09-13 之后
# 一定比这个数大。它挡的是"默认钟写成常量 0 / 冻在某一刻"这类坏法（那种钟下
# "写进去再读出来"照样自洽，光看单线程的抑制行为看不出来）。
EPOCH_FLOOR_MS = 1_600_000_000_000


def test_默认时钟_不注入也能用_而且是真的挂钟() -> None:
    """`now_ms_callable` 缺省那支读系统挂钟（`src/canvas/vault_reconcile.py` 的 `_now_ms_default`）。

    两件事一起钉：① 不注入也转得起来（标记 → 立刻消费 → `True`）；② 默认钟回的是**真实
    epoch 毫秒**——看落进表里那个到期时刻的量级（下界见 `EPOCH_FLOOR_MS`，上界给默认 TTL
    留一格）。⚠️ 只断言量级，不断言具体值（它读真实挂钟）。
    """
    echo = EchoSuppression()

    echo.expect_unlink("a/b.png")

    expiry = echo.expected_unlinks["a/b.png"]
    wall_now = int(time.time() * 1000)
    assert expiry > EPOCH_FLOOR_MS
    assert wall_now <= expiry <= wall_now + EXPECTED_UNLINK_TTL_MS

    assert echo.consume_expected_unlink("a/b.png") is True
    assert echo.expected_unlinks == {}
