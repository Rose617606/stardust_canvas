r"""挂起租约 + 心跳 —— 服务层。两条路由的处理器在
`src/server/routers/lease_heartbeat.py`：

| 路由 | 处理器 | 服务 |
|---|---|---|
| `DELETE /api/health/suspend-lease` | `release_suspend_lease_route` | 本模块的模块级租约状态 |
| `POST /api/heartbeat` | `receive_heartbeat_route` | `Heartbeat` |

---

## 一、挂起租约

租约是一个模块级浮点单例 `_lease_until`（Unix 毫秒），不落盘、不进数据库。
三个函数构成一套最小状态机：

- `acquire_suspend_drain_lease(ttl_ms, now=None)`：租约到期时刻 = `now + ttl_ms`；
  默认 TTL 是 `SUSPEND_DRAIN_LEASE_TTL_MS`（20000ms）。
  **是覆盖不是延长**：第二次 acquire 直接改写到期时刻，若 TTL 更小就等于缩短。
- `release_suspend_drain_lease()`：无条件清零，不检查当前有没有租约。
- `is_suspend_draining(now=None)`：判断 `now < _lease_until`。

`now=None` 表示取当前毫秒；传 `0` 是合法的显式时钟，不会被当成“没传”。

### 消费面

本仓库里的调用点：

| 消费者 | 用途 |
|---|---|
| `server/agent_gateway.py` 的 `route_message` | `/ws` 的 `message` 分支：排水期间拒绝消息 |
| `server/routers/health_probe.py` 的 activity 排水分支 | acquire / release |
| `server/routers/lease_heartbeat.py` 的释放路由 | release |

**不装全应用中间件**：对全部写请求统一回 503 的中间件会改变所有路由的语义；
本模块只提供可被单点调用的函数。

---

## 二、心跳

`Heartbeat` 是进程级单例（模块底部的 `heartbeat_service`），
`pending_commands` 因此是全局状态。队列最多 `MAX_PENDING_COMMANDS`（10）条，
满了丢最老的。`receive` 只做两件事：打一条 debug 日志、排空队列；
没有网络、落盘或 SQL。

### `mask_mac_hash` 的判据

掩码规则：空值 → `""`；trim 后 ≤ 6 个码元 → `"***"`；否则首 4 码元 +
`"****"` + 尾 4 码元。三格各有自己的判据，直写 Python 会踩坑：

| 要求 | 判据 | 直写 Python 的偏差 | 本模块落点 |
|---|---|---|---|
| 假值判定 | 空串 / null / undefined / 0 / NaN / false 为假；`[]` / `{}` 为真 | `if not mac_hash` 把 `[]` / `{}` 也当假 | `value_semantics.is_truthy` |
| 去首尾空白 | 去 25 个码位（含 `U+FEFF`，不含 `U+0085`） | `str.strip()` 两个方向都不同 | `value_semantics.trim_text` |
| 长度与切片 | UTF-16 码元（`"😀"` 是 2 个） | `len()` / `s[:4]` 是码点 | `text_units.utf16_length` / `text_units.slice_text` |

`slice(-4)` 是按 UTF-16 码元从尾部取 4 个；在星平面字符上 `s[-4:]` 会少切，
`slice_text` 的 `_clamp_index` 处理了负数端点。

### 属性读与可选链

`command.type` 与 `command?.type` 是两种表达式，因此分成两个函数：

- `command_type_text`：直接读属性。`None` 抛 `TypeError`；标量装箱后读出
  `undefined`（不抛）。
- `optional_command_type_text`：可选链。`None` 回 `"undefined"`。

`None` 同时承载 JS 的 `null` 与 `undefined`；本模块统一按 `undefined` 的文案抛
（`UNDEFINED_COMMAND_TYPE_ERROR_MESSAGE`）。

### 命令队列当前没有生产者

`enqueue_command` 在本仓库没有调用者：唯一可能的填充端是日志上传端点，
而本仓库没有那条路由。因此 `receive` 的非空分支只能靠测试直接操作
`pending_commands` 到达。保留 `enqueue_command` 是因为它是队列的写面，
也让 `receive` 的排空行为有链上的生产者可测。

`tests/lease_heartbeat_test.py` 的 `test_命令队列还没有生产者_已登记` 是这件事的哨兵：
它断言 `src/**/*.py` 中引用 `enqueue_command` 的文件恰好是
`{canvas/lease_heartbeat.py}`。哪天真有生产者接进来，这条会红并打印新的文件集合。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Final, Mapping

from .text_units import slice_text, utf16_length
from .value_semantics import trim_text, is_truthy

logger = logging.getLogger(__name__)

# ── 一、挂起租约 ────────────────────────────────────────────────────────

# 挂起排水租约的默认时长（毫秒）。
SUSPEND_DRAIN_LEASE_TTL_MS: Final = 2e4

# 租约到期时刻（Unix 毫秒）；模块级单例（见模块 docstring）。
# 用 0 而不是 None：0 是"没有租约"的哨兵，`now < 0` 恒假（当前毫秒是正数），
# 所以未 acquire 过时 `is_suspend_draining()` 就是假。
_lease_until: float = 0


def _now_ms() -> float:
    """返回 Unix 毫秒（浮点）。

    只参与与租约到期时刻的 `<` 比较，精度差异不可观测。
    """
    return time.time() * 1000


def acquire_suspend_drain_lease(
    ttl_ms: float = SUSPEND_DRAIN_LEASE_TTL_MS, now: float | None = None
) -> None:
    """把租约到期时刻设为 `now + ttl_ms`。

    ⚠️ **是覆盖不是延长**：写成 `max(existing, now + ttl)` 看起来更“安全”，
    但契约是直接赋值——第二次 acquire 会把前一次的租约**缩短**（若 TTL 更小）。

    `now = None` 表示取当前时钟；**传 0 是合法的显式时钟**，不会被当成“没传”。
    """
    global _lease_until
    clock = now if now is not None else _now_ms()
    _lease_until = clock + ttl_ms


def release_suspend_drain_lease() -> None:
    """无条件清零租约。

    释放路由的主路径：调用方**不检查有没有租约**，没租约时调用也回同一个结果。
    """
    global _lease_until
    _lease_until = 0


def is_suspend_draining(now: float | None = None) -> bool:
    """当前时刻是否仍在排水期：`now < _lease_until`。

    消费者是 `server/agent_gateway.py` 的 `route_message`（`/ws` 的 `message` 分支）。
    放进公开面有两个理由：① 它与 acquire/release 是同一套状态机；
    ② 没有它，release 的效果不可观测——测试只能直接读 `_lease_until`，
    等于绕过被测接口。
    """
    return (_now_ms() if now is None else now) < _lease_until


# ── 二、心跳 ────────────────────────────────────────────────────────────

# 命令队列容量上限。
MAX_PENDING_COMMANDS: Final = 10

# 日志统一走模块级 `logging`；不额外定义 context 名常量——没有消费者的常量就是死代码。


def _js_string_of(value: Any) -> str:
    """把值渲染成日志文本。

    规则：`None` → `"undefined"`，`True`/`False` → `"true"`/`"false"`，其余 `str(value)`。
    日志文案不是线上契约，但“缺键印成什么”是这一格里可观测的东西。

    不做完整的对象/数组字符串化：到达这里的值只有**标量或缺失**
    （DTO 闸保证 7 个字段都是字符串、`timestamp` 是数字）。
    """
    if value is None:
        return "undefined"
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


# `command.type` 在 command 为 None 时抛出的固定文案。
# Why 做成常量：实现与测试共用同一个串；两处各写一份会各自漂。
UNDEFINED_COMMAND_TYPE_ERROR_MESSAGE: Final = (
    "Cannot read properties of undefined (reading 'type')"
)


def command_type_text(command: Any) -> str:
    """读 `command.type` —— 没有可选链，所以 `None` 抛 `TypeError`。

    属性读对**对象**与**映射**是同一件事，两种形状都要认：`Mapping` 走 `[]`，
    其余走 `getattr`。Python 的字典与对象字面量在这条链上同形（都来自 JSON、
    都按属性读）。

    ⚠️ **`None` 抛，不返回 None**：只挡 `None`；标量不抛——JS 对标量读属性会先
    装箱，结果是 `undefined`，这里同样落到 `_js_string_of` 的 `"undefined"`。

    ⚠️ **`None` 同时承载 JS 的 `null` 与 `undefined`**，两者抛的文案不同
    （`…of null (reading 'type')` / `…of undefined (reading 'type')`）。
    本模块统一用 `undefined` 那一句（`UNDEFINED_COMMAND_TYPE_ERROR_MESSAGE`）；
    `null` 的文案没有单独实现。
    """
    if command is None:
        raise TypeError(UNDEFINED_COMMAND_TYPE_ERROR_MESSAGE)
    if isinstance(command, Mapping):
        return _js_string_of(command.get("type"))
    return _js_string_of(getattr(command, "type", None))


def optional_command_type_text(command: Any) -> str:
    """读 `command?.type`——有可选链。

    「有可选链」与「没有」是两种真实分叉：`None?.type` 得 `undefined`（渲染成
    `"undefined"`），`None.type` 抛 `TypeError`。所以是两个函数，不是一个函数
    带开关。
    """
    if command is None:
        return _js_string_of(None)
    return command_type_text(command)


def heartbeat_field_value(payload: Any, name: str) -> Any:
    """读 `payload[name]`；缺键或非映射回 `None`。

    非映射的 payload（例如只有内建字段的数组）一律回 `None`：数组体上的
    `appVersion` 这些具名字段本来就是缺失值。

    Why 是公开名、且住在服务层：**两条边界都要它**——`receive` 的日志要读那 6 个
    字段，DTO 闸的字段校验要读全部 9 个。写两份就是两份会各自漂的读法。
    """
    if isinstance(payload, dict):
        return payload.get(name)
    return None


class Heartbeat:
    """心跳服务：进程级单例。

    `pending_commands` 是**进程级状态**，模块底部的 `heartbeat_service` 就是它。
    改成“每请求新建一个”会让命令队列**永远为空**，那时 `receive` 的非空分支
    就不可达了。

    日志走模块级 `logging`；不注入 logger，也不定义 context 名常量。
    """

    def __init__(self) -> None:
        # 进程级命令队列。
        self.pending_commands: list[Any] = []

    def mask_mac_hash(self, mac_hash: Any) -> str:
        """MAC 地址掩码：空值 → `""`；trim 后 ≤ 6 码元 → `"***"`；否则
        首 4 码元 + `"****"` + 尾 4 码元。

        **两侧各取 4 个 UTF-16 码元，不是 4+3**；`slice_text` 的负数端点按
        “从尾部数”处理。

        三处判据的落点见模块 docstring 那张表（真值判定 / trim / UTF-16 码元）。
        """
        if not is_truthy(mac_hash):
            return ""
        trimmed = trim_text(mac_hash)
        if utf16_length(trimmed) <= 6:
            return "***"
        head = slice_text(trimmed, 0, 4)
        tail = slice_text(trimmed, -4)
        return f"{head}****{tail}"

    def receive(self, payload: Any) -> list[Any]:
        """处理一条心跳：打一条 debug 日志并排空命令队列。

        日志字段：`os` / `arch` / `mac` / `power` / `online` / `v`；缺失值按
        `_js_string_of` 渲染（`None` → `"undefined"`）。

        **只有两件事**：日志 + 排空。**没有出网、没有落盘、没有 SQL**。

        方法保持同步：实现里没有 `await`，调用方不需要 `await`；与 `await` 一个
        立即完成的协程返回值相同。

        排空是“取走并清空”：先 `list(...)` 拷贝、再 `clear()`（次序承重，
        反过来会清掉要返回的东西）。
        """
        logger.debug(
            "[heartbeat] os=%s arch=%s mac=%s power=%s online=%s v=%s",
            _js_string_of(heartbeat_field_value(payload, "os")),
            _js_string_of(heartbeat_field_value(payload, "arch")),
            self.mask_mac_hash(heartbeat_field_value(payload, "macAddress")),
            _js_string_of(heartbeat_field_value(payload, "powerState")),
            _js_string_of(heartbeat_field_value(payload, "onlineStatus")),
            _js_string_of(heartbeat_field_value(payload, "appVersion")),
        )
        commands = list(self.pending_commands)
        self.pending_commands.clear()
        return commands

    def enqueue_command(self, command: Any) -> None:
        """入队一条命令；队列满时丢最老的。

        容量上限是 `MAX_PENDING_COMMANDS`（10）。满时先 `pop(0)` 并打一条 warning
        （`dropped oldest: <type>`），再把新命令追加进队列，最后打 info 日志
        （`Queued command: <type> (pending=<n>)`）。

        ⚠️ **推入在类型读取之前**：类型读取（`command_type_text`）会抛，抛出时
        队列里必须已经有这一条。满队列 + `None` 的次序因此是
        **丢老的 → 推入 → 抛**：warning 已发、队列已换成新的 10 条、
        `Queued command` 那条日志没发。

        ⚠️ 两条日志里的类型读取：`command_type_text`（无可选链，会抛）/
        `optional_command_type_text`（有可选链，不抛）。

        ### 入参行为

        | 入参 | 抛？ | 抛什么 | 入队后长度 | 日志 |
        |---|---|---|---|---|
        | `None` | **抛** | `TypeError: Cannot read properties of undefined (reading 'type')` | **已经 +1** | **不发 `Queued command`** |
        | 标量 / `["a"]` / `{}` / `{"type": None}` | 不抛 | — | +1 | `Queued command: undefined (pending=1)` |
        | `{"type": "upload-logs"}` | 不抛 | — | +1 | `Queued command: upload-logs (pending=1)` |

        `None` 统一按 `undefined` 文案抛（Python 里 `null` 与 `undefined` 合并为
        `None`）。`Queued command` 那条不发，是因为类型读取在 `logger.info(...)`
        调用前求值并先抛；Python 的实参同样先于调用求值。
        """
        queue = self.pending_commands
        if len(queue) >= MAX_PENDING_COMMANDS:
            evicted = queue.pop(0)
            logger.warning(
                "[heartbeat] Pending commands at capacity (%s), dropped oldest: %s",
                MAX_PENDING_COMMANDS,
                optional_command_type_text(evicted),
            )
        # Why 压入必须在读类型之前：下面那句 `command.type` 的读法会抛，
        # 抛出时队列里得已经有这一条；反过来（先读后压）就抹掉了“抛且已入队”的
        # 顺序。
        queue.append(command)
        logger.info(
            "[heartbeat] Queued command: %s (pending=%s)",
            command_type_text(command),
            len(queue),
        )


# 进程内单例；`pending_commands` 因此是全局状态。
heartbeat_service: Final = Heartbeat()


__all__ = [
    "MAX_PENDING_COMMANDS",
    "SUSPEND_DRAIN_LEASE_TTL_MS",
    "UNDEFINED_COMMAND_TYPE_ERROR_MESSAGE",
    "Heartbeat",
    "acquire_suspend_drain_lease",
    "command_type_text",
    "heartbeat_field_value",
    "heartbeat_service",
    "is_suspend_draining",
    "optional_command_type_text",
    "release_suspend_drain_lease",
]
