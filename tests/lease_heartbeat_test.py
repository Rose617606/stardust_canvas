r"""M10-b · 挂起租约 + 心跳
（`src/canvas/lease_heartbeat.py` + `src/server/routers/lease_heartbeat.py`）。

## 这个文件钉什么

DTO 消息是 DTO 校验器（配 DTO 转换器）管道的输出：按**完整消息数组**
逐例钉死（不是只比首条），次序错了也红。服务层的 `maskMacHash`、命令队列、
以及租约的边界各自按格钉死；常量段里的每个字面量都在下面某条断言里有对应格。

## 期望值的**次序**为什么是"倒着的"

`appVersion` 的源文件装饰器序是 `@IsString` → `@IsNotEmpty`，可管道里**先**报
`should not be empty`、**后**报 `must be a string`。成因：TypeScript 编译后
`_ts_decorate` 倒着应用装饰器（`for (var i = decorators.length - 1; i >= 0; i--)`），
DTO 校验器按元数据登记序执行。**按源文件次序直写 = 消息发错。**

`EMPTY_BODY_MESSAGES` 是 `{}` 的**整组** 17 条消息：字段序 = 装饰器块次序，
字段内部 = 执行序（源装饰器序的倒序）。9 个字段里，五个
`IsNotEmpty+IsString` 各产 2 条、`macAddress` 产 2 条、两个 `IsIn+IsString` 各产
2 条、`timestamp` 产 1 条（10 + 2 + 4 + 1 = 17）。`len(EMPTY_BODY_MESSAGES)` 那个数
从常量本身来，不另写一个数。

## 这一层管什么、不管什么

- **管**：两条路由的线上形状（状态码、体、键在不在）、DTO 闸的每一格、
  `maskMacHash` 的每一格、队列的排空与容量、租约的边界。
- **不管**：`app.py` 的接线（本包不许碰它，注册由「接线包」做）。本文件的 `client`
  夹具自己 `include_router`，所以它管**路由体**；接线的判别格在
  `tests/server/test_app_router_wiring.py` 那一族。
- **夹具是裸 `FastAPI()`**，不是 `create_app`：这两条**不碰 `app.state`、不碰工作区、
  不碰盘**（不许打会建真目录的路）。
"""

from __future__ import annotations

import ast
import logging
from pathlib import Path
from typing import Any, Final, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas.lease_heartbeat import (
    MAX_PENDING_COMMANDS,
    SUSPEND_DRAIN_LEASE_TTL_MS,
    UNDEFINED_COMMAND_TYPE_ERROR_MESSAGE,
    Heartbeat,
    acquire_suspend_drain_lease,
    command_type_text,
    heartbeat_field_value,
    heartbeat_service,
    is_suspend_draining,
    optional_command_type_text,
    release_suspend_drain_lease,
)
from server.routers.lease_heartbeat import (
    HEARTBEAT_MAX_BODY_BYTES,
    HEARTBEAT_PATH,
    HEARTBEAT_STATUS_CODE,
    INVALID_JSON_CODE,
    INVALID_REQUEST_CODE,
    MAC_ADDRESS_MAX_LENGTH,
    ONLINE_STATUSES,
    POWER_STATES,
    SUSPEND_LEASE_PATH,
    SUSPEND_LEASE_STATUS_CODE,
    heartbeat_dto_message,
    heartbeat_dto_messages,
    router as lease_heartbeat_router,
)

# ══════════════════════════════════════════════════════════════════════
# 常量（下面的用例逐格钉这些值）
# ══════════════════════════════════════════════════════════════════════

# 一个**完全合规**的体（管道原样放行，`ok:true`）。
VALID_BODY: dict[str, Any] = {
    "appVersion": "1.2.3",
    "os": "win32",
    "arch": "x64",
    "macAddress": "AA:BB:CC:DD:EE:FF",
    "releaseChannel": "stable",
    "releaseRegion": "cn",
    "powerState": "active",
    "onlineStatus": "online",
    "timestamp": 1737000000000,
}


def _valid(**overrides: Any) -> dict[str, Any]:
    """`VALID_BODY` 的一份改了几个字段的拷贝（测试表用，别在别处改 `VALID_BODY`）。"""
    return {**VALID_BODY, **overrides}


# 两个心形用的都是 `chr()` 拼的常量，**不写字面量**：`U+FE0F`（变体选择符）
# 不可见，写进去就读不出「到底是一个码点还是两个」——而下面那几个用例钉的
# **正是那个码点数**（`HEART_WITH_VS` 是 2 个码点、2 个码元、1 个视觉字；
# `HEART_PLAIN` 是 1 个码点）。
HEART_WITH_VS: Final = chr(0x2764) + chr(0xFE0F)
HEART_PLAIN: Final = chr(0x2665)


# `{}` 的**整组**消息（**17 条**）。字段序 = 装饰器块次序，
# 字段内部 = 执行序（源装饰器序的倒序）。
EMPTY_BODY_MESSAGES: tuple[str, ...] = (
    "appVersion should not be empty",
    "appVersion must be a string",
    "os should not be empty",
    "os must be a string",
    "arch should not be empty",
    "arch must be a string",
    "macAddress must be shorter than or equal to 64 characters",
    "macAddress must be a string",
    "releaseChannel should not be empty",
    "releaseChannel must be a string",
    "releaseRegion should not be empty",
    "releaseRegion must be a string",
    "powerState must be one of the following values: active, suspended, locked",
    "powerState must be a string",
    "onlineStatus must be one of the following values: online, offline",
    "onlineStatus must be a string",
    "timestamp must be a number conforming to the specified constraints",
)

# 掩码表：`maskMacHash(输入)` → 输出。**14 例**（`<MISSING>` = `undefined`）。
MAC_MASK_CASES: tuple[tuple[Any, str], ...] = (
    (None, ""),                    # undefined → 空（`!macHash` 为真）
    ("", ""),                      # 空串 → 空
    (" ", "***"),                  # trim → "" → 长度 0 ≤ 6
    ("abc", "***"),
    ("abcdef", "***"),             # **6 算 ≤ 6**
    ("abcdefg", "abcd****defg"),   # **7 才算长**：4 + "****" + 后 4
    ("AA:BB:CC:DD:EE:FF", "AA:B****E:FF"),
    ("  AA:BB:CC:DD:EE:FF  ", "AA:B****E:FF"),  # 先 trim 再切
    ("\ufeffAABBCC", "***"),       # BOM（U+FEFF）被 JS trim 掉 → 6 → "***"
    ("\u0085AABBCC", "\u0085AAB****BBCC"),  # U+0085 **不在** JS 的 trim 集里
    ("\U0001f600\U0001f600\U0001f600", "***"),            # 3 emoji = 6 码元
    ("\U0001f600\U0001f600\U0001f600\U0001f600", "\U0001f600\U0001f600****\U0001f600\U0001f600"),
    ("abcdef\U0001f600", "abcd****ef\U0001f600"),         # 4 + 4 **码元**
    ("AA:BB:CC:DD:EE:F", "AA:B****EE:F"),
)

# `isSuspendDraining` 表：(ttl, acquire 时钟, 查询时钟, 期望)。
# `None` 的 ttl/时钟 = 不 acquire / 用默认实参。
LEASE_CASES: tuple[tuple[float | None, float, float, bool], ...] = (
    (None, 0, 0, False),            # 从没 acquire 过：leaseUntil = 0，0 < 0 为假
    (None, 0, 1e15, False),         # 同上（大时钟也假）
    (20000, 1000, 999, True),
    (20000, 1000, 1000, True),
    (20000, 1000, 20999, True),
    (20000, 1000, 21000, False),    # **严格小于**：正好到期那一刻已经不算
    (500, 1000, 1499, True),        # 后一次 acquire 把前一次**缩短**了
    (500, 1000, 1500, False),
    (999999, 1000, 500000, True),   # 也可以变长
    (0, 5000, 4999, True),          # ttl = 0：`now < 5000`，4999 真
    (0, 5000, 5000, False),
)

# 「首条消息」表：(标签, 体, 期望的首条消息 / None 表示放行)。
# **每一条都是实测得数**，不是推的。
FIRST_MESSAGE_CASES: tuple[tuple[str, Any, str | None], ...] = (
    ("干净体", VALID_BODY, None),
    ("空体", {}, "appVersion should not be empty"),
    ("未知键", _valid(foo=1), "property foo should not exist"),
    ("未知键 + 全字段缺失", {"foo": 1}, "property foo should not exist"),
    ("未知键排在字段消息之前", _valid(zzz=1, powerState="bogus", onlineStatus="bogus"),
     "property zzz should not exist"),
    ("下标样的未知键", _valid(**{"0": 1}), "property 0 should not exist"),
    ("嵌套对象也是未知键", _valid(meta={"x": 1}), "property meta should not exist"),
    ("未知键带 null 值", _valid(foo=None), "property foo should not exist"),
    ("powerState 不在名单里", _valid(powerState="bogus"),
     "powerState must be one of the following values: active, suspended, locked"),
    ("powerState 大小写敏感", _valid(powerState="ACTIVE"),
     "powerState must be one of the following values: active, suspended, locked"),
    ("powerState 空串", _valid(powerState=""),
     "powerState must be one of the following values: active, suspended, locked"),
    ("powerState null", _valid(powerState=None),
     "powerState must be one of the following values: active, suspended, locked"),
    ("onlineStatus 不在名单里", _valid(onlineStatus="bogus"),
     "onlineStatus must be one of the following values: online, offline"),
    ("timestamp 是字符串", _valid(timestamp="1"),
     "timestamp must be a number conforming to the specified constraints"),
    ("timestamp 是布尔", _valid(timestamp=True),
     "timestamp must be a number conforming to the specified constraints"),
    ("timestamp 是 null", _valid(timestamp=None),
     "timestamp must be a number conforming to the specified constraints"),
    # ⚠️ **这一格必须用 312 位的那个字面量**：`1` 后面 **311 个 0**（10**311）。
    # `int("1" * 300)` 是另一个数（300 个 1，≈1.1e299），在双精度范围内、闸会放行，
    # 写成它这条用例就失去判别力。**期望值要连着它的输入一起钉**。
    ("timestamp 是 10**311（超过双精度上限 ⇒ JS 拿到 Infinity）",
     _valid(timestamp=int("1" + "0" * 311)),
     "timestamp must be a number conforming to the specified constraints"),
    ("timestamp 是小数（合法）", _valid(timestamp=1.5), None),
    ("macAddress 65 个 ASCII", _valid(macAddress="a" * 65),
     "macAddress must be shorter than or equal to 64 characters"),
    ("macAddress 正好 64 个（合法）", _valid(macAddress="a" * 64), None),
    ("macAddress 空串（**没有** IsNotEmpty，合法）", _valid(macAddress=""), None),
    ("macAddress 缺键", {k: v for k, v in VALID_BODY.items() if k != "macAddress"},
     "macAddress must be shorter than or equal to 64 characters"),
    ("macAddress 是数字", _valid(macAddress=123),
     "macAddress must be shorter than or equal to 64 characters"),
    ("macAddress null", _valid(macAddress=None),
     "macAddress must be shorter than or equal to 64 characters"),
    ("macAddress 是 33 个 emoji（65 码元 / 66 个码点 / 33 个视觉字）", _valid(macAddress="\U0001f600" * 33), None),
    ("macAddress 是 65 个 emoji", _valid(macAddress="\U0001f600" * 65),
     "macAddress must be shorter than or equal to 64 characters"),
    ("macAddress 是 64 个 U+2764 U+FE0F（128 码元 / 64 个视觉字）", _valid(macAddress=HEART_WITH_VS * 64), None),
    ("macAddress 是 65 个 U+2764 U+FE0F", _valid(macAddress=HEART_WITH_VS * 65),
     "macAddress must be shorter than or equal to 64 characters"),
    ("macAddress 是 64 个 U+2665（无变体选择符）", _valid(macAddress=HEART_PLAIN * 64), None),
    ("macAddress 是 65 个 U+2665", _valid(macAddress=HEART_PLAIN * 65),
     "macAddress must be shorter than or equal to 64 characters"),
    ("appVersion 空串", _valid(appVersion=""), "appVersion should not be empty"),
    ("appVersion 是 null", _valid(appVersion=None), "appVersion should not be empty"),
    ("appVersion 是 0（**非空**，只报类型）", _valid(appVersion=0), "appVersion must be a string"),
    ("appVersion 是 false（同上）", _valid(appVersion=False), "appVersion must be a string"),
    ("appVersion 是空白（trim 不过问，合法）", _valid(appVersion=" "), None),
    ("prototype 逃跑（机制 B）", _valid(prototype=1), None),
    ("toString 逃跑（机制 A）", _valid(toString=1), None),
    ("constructor 逃跑（机制 A）", _valid(constructor=1), None),
    ("valueOf 逃跑（机制 A）", _valid(valueOf=1), None),
    ("__proto__ 逃跑（两条机制都盖）", _valid(**{"__proto__": 1}), None),
    ("数组体：首条是下标", ["a"], "property 0 should not exist"),
    ("空数组体：没有下标，落字段消息", [], "appVersion should not be empty"),
    ("字符串体：字段全缺", "hello", "appVersion should not be empty"),
    ("数字体：字段全缺", 5, "appVersion should not be empty"),
    ("布尔体：字段全缺", True, "appVersion should not be empty"),
    ("null 体：字段全缺", None, "appVersion should not be empty"),
)

# 「整组消息」表（比首条狠：次序错了也红）。
FULL_MESSAGE_CASES: tuple[tuple[str, Any, tuple[str, ...]], ...] = (
    ("空体那 17 条", {}, EMPTY_BODY_MESSAGES),
    ("未知键在最前 + 空体那 17 条", {"foo": 1},
     ("property foo should not exist",) + EMPTY_BODY_MESSAGES),
    ("数组体：下标在最前", ["a"],
     ("property 0 should not exist",) + EMPTY_BODY_MESSAGES),
    ("数组体：两个下标", ["a", "b"],
     ("property 0 should not exist", "property 1 should not exist") + EMPTY_BODY_MESSAGES),
    ("三个未知键的次序 = Object.keys（下标样键在前）",
     _valid(**{"aaa": 1, "111": 1, "bbb": 1}),
     ("property 111 should not exist", "property aaa should not exist",
      "property bbb should not exist")),
    ("powerState + onlineStatus 两条",
     _valid(powerState="bogus", onlineStatus="bogus"),
     ("powerState must be one of the following values: active, suspended, locked",
      "onlineStatus must be one of the following values: online, offline")),
    ("macAddress 非串：MaxLength 在 IsString 之前",
     _valid(macAddress=123),
     ("macAddress must be shorter than or equal to 64 characters",
      "macAddress must be a string")),
    ("appVersion 空串：只有 IsNotEmpty 命中",
     _valid(appVersion=""),
     ("appVersion should not be empty",)),
)


# ══════════════════════════════════════════════════════════════════════
# 夹具
# ══════════════════════════════════════════════════════════════════════


@pytest.fixture
def client() -> Iterator[TestClient]:
    """路由体那一半：自己 `include_router`（接线归「接线包」，本包不许碰 app.py）。

    **裸 `FastAPI()` 不是 `create_app`**：这两条不碰 `app.state`、不建工作区、
    不落任何文件。
    """
    app = FastAPI()
    app.include_router(lease_heartbeat_router)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def _clean_process_globals() -> Iterator[None]:
    """两个**进程级单例**的收尾：命令队列与租约。

    走的都是公开 API（`receive({})` 排空、`releaseSuspendDrainLease()` 清零），
    不是直接改属性——这样"那一格状态机"也在夹具里跑了一遍。
    放在 `finally`，否则一条用例会把后面全部带红（单例是进程级的，这正是被测实现的行为）。
    """
    heartbeat_service.receive({})
    release_suspend_drain_lease()
    try:
        yield
    finally:
        heartbeat_service.receive({})
        release_suspend_drain_lease()


# ══════════════════════════════════════════════════════════════════════
# 一、常量段：逐条钉字面量
# ══════════════════════════════════════════════════════════════════════


def test_常量段逐字() -> None:
    """常量段的字面量，以及两条路径串。

    改坏了怎么红：把 `"/api/heartbeat"` 的斜杠去掉 → 第三条红；把
    `POWER_STATES` 的 `"locked"` 删掉 → 第四条红。
    """
    assert SUSPEND_DRAIN_LEASE_TTL_MS == 2e4
    assert MAX_PENDING_COMMANDS == 10
    assert MAC_ADDRESS_MAX_LENGTH == 64
    assert POWER_STATES == ("active", "suspended", "locked")
    assert ONLINE_STATUSES == ("online", "offline")
    assert SUSPEND_LEASE_PATH == "/api/health/suspend-lease"
    assert HEARTBEAT_PATH == "/api/heartbeat"
    # 两条都是 200：一条是 `getStatusByMethod` 的 default（DELETE），
    # 一条是被 `@HttpCode(200)` 从 201 扳回来的（POST）。
    assert SUSPEND_LEASE_STATUS_CODE == 200
    assert HEARTBEAT_STATUS_CODE == 200
    # JSON 请求体解析器的 `app.use(json())` 默认兜底（100 KB）
    assert HEARTBEAT_MAX_BODY_BYTES == 100 * 1024


def test_路由表就是那两条(client: TestClient) -> None:
    """`(方法, 路径)` 两条一字不差；**条数闸**（多一条少一条都红）。

    改坏了怎么红：给 router 挂第三条 → 集合差集打印出多出来的那一条。
    """
    operations = sorted(
        (method, route.path)
        for route in lease_heartbeat_router.routes
        for method in route.methods
        if route.path in (SUSPEND_LEASE_PATH, HEARTBEAT_PATH)
    )
    assert operations == [
        ("DELETE", "/api/health/suspend-lease"),
        ("POST", "/api/heartbeat"),
    ]


# ══════════════════════════════════════════════════════════════════════
# 二、DTO 闸（期望值是 DTO 校验器管道的输出）
# ══════════════════════════════════════════════════════════════════════


def test_整组消息逐例对固化表() -> None:
    """比**整组**（不是首条）——次序错了也红。

    数据源：`FULL_MESSAGE_CASES`（实测得数）。
    """
    for label, payload, expected in FULL_MESSAGE_CASES:
        assert heartbeat_dto_messages(payload) == expected, label


def test_首条消息逐例对固化表() -> None:
    """本边界的契约是**单条** `message` ⇒ 首条（`dto_whitelist` 的既定约定）。"""
    for label, payload, expected in FIRST_MESSAGE_CASES:
        assert heartbeat_dto_message(payload) == expected, label


def test_干净体的整组消息是空表() -> None:
    """`ok:true` 那一格：没有任何消息（不是"有消息但被吃掉"）。"""
    assert heartbeat_dto_messages(VALID_BODY) == ()


def test_空体那17条_数是从常量本身来的() -> None:
    """这个 `17` 是 `len()` 数出来的，不是另写一个数（`EMPTY_BODY_MESSAGES`
    恰好 17 条）。"""
    assert len(EMPTY_BODY_MESSAGES) == 17
    assert heartbeat_dto_messages({}) == EMPTY_BODY_MESSAGES


def test_字段内部次序是源装饰器序的倒序() -> None:
    """`IsNotEmpty` 在 `IsString` **之前**、`MaxLength` 在 `IsString` **之前**、
    `IsIn` 在 `IsString` **之前**——三处各自钉一条（实测）。

    改坏了怎么红：把 `_field_messages` 里那两条 `append` 调个序 → 本条红，
    而整组消息那条用例会跟着红（同一处坏连累同族那一组）。
    """
    assert heartbeat_dto_messages(_valid(appVersion="")) == (
        "appVersion should not be empty",
    )
    assert heartbeat_dto_messages(_valid(appVersion=None)) == (
        "appVersion should not be empty",
        "appVersion must be a string",
    )
    assert heartbeat_dto_messages(_valid(macAddress=123)) == (
        "macAddress must be shorter than or equal to 64 characters",
        "macAddress must be a string",
    )
    assert heartbeat_dto_messages(_valid(powerState=None)) == (
        "powerState must be one of the following values: active, suspended, locked",
        "powerState must be a string",
    )
    # 只有一条装饰器的那个字段：次序无从谈起，但文案那个拖尾要钉住
    assert heartbeat_dto_messages(_valid(timestamp="1")) == (
        "timestamp must be a number conforming to the specified constraints",
    )


def test_先whitelist后字段() -> None:
    """`execute` 先 `whitelist` 再 `performValidations`。

    未知键那条排在**全部**字段消息之前（实测：`{"foo":1}` 的首条是
    `property foo should not exist`，而它同时有 17 条字段消息）。
    """
    # `powerState` 那条只剩 `IsIn` 一条（`"bogus"` 仍是字符串 ⇒ `IsString` 通过）
    assert heartbeat_dto_messages(_valid(foo=1, powerState="bogus")) == (
        "property foo should not exist",
        "powerState must be one of the following values: active, suspended, locked",
    )


def test_数组体的下标被当成未知键() -> None:
    """`Object.keys(["a"])` 是 `["0"]` ⇒ 先报 `property 0 should not exist`。"""
    assert heartbeat_dto_messages(["a"])[0] == "property 0 should not exist"
    assert heartbeat_dto_messages(["a", "b"])[:2] == (
        "property 0 should not exist",
        "property 1 should not exist",
    )
    # 数组元素是**对象**也一样（whitelist 不递归，没有 `@ValidateNested`）
    assert heartbeat_dto_messages([{"appVersion": "1"}])[0] == "property 0 should not exist"
    # 空数组没有下标
    assert heartbeat_dto_messages([]) == EMPTY_BODY_MESSAGES


def test_原型盲区的十三个名字都放行() -> None:
    """两条机制合起来那 13 个（`dto_whitelist.PROTOTYPE_BLIND_KEYS`）——下面的循环逐个钉住其中 5 个。

    改坏了怎么红：把 `PROTOTYPE_BLIND_KEYS` 从过滤条件里删掉 → 这五条全红。
    """
    for key in ("prototype", "toString", "constructor", "valueOf", "__proto__"):
        assert heartbeat_dto_message(_valid(**{key: 1})) is None, key


def test_字段读法是缺键给None() -> None:
    """`payload[name]` 在缺键时给 `None`，对应 JS 的 `undefined`——
    非映射 payload 上，那九个**具名**属性都取不到（数组体上只有下标）。"""
    assert heartbeat_field_value(VALID_BODY, "os") == "win32"
    assert heartbeat_field_value({}, "os") is None
    assert heartbeat_field_value(["a"], "os") is None
    assert heartbeat_field_value("hello", "os") is None
    assert heartbeat_field_value(VALID_BODY, "nope") is None


# ══════════════════════════════════════════════════════════════════════
# 三、服务层：`maskMacHash`（14 例）
# ══════════════════════════════════════════════════════════════════════


def test_掩码逐例对固化表() -> None:
    """`maskMacHash` 的 14 例（含 BOM / U+0085 / 星平面）。"""
    service = Heartbeat()
    for raw, expected in MAC_MASK_CASES:
        assert service.mask_mac_hash(raw) == expected, repr(raw)


def test_掩码是四加四不是四加三() -> None:
    """掩码是 `slice(0,4) + "****" + slice(-4)`——四加四，不是四加三。"""
    assert Heartbeat().mask_mac_hash("abcdefg") == "abcd****defg"
    assert len("****") == 4


def test_掩码按码元不按码点() -> None:
    """`"😀"` 是 **2 个码元**——所以 3 个 emoji 就够 6（回 `"***"`），
    而 `abcdef😀` 切开时尾巴是 `"ef😀"`（4 个码元 = 3 个字）。

    改坏了怎么红：把 `utf16_length` / `slice_text` 换成 `len` / `s[:4]` →
    这两条红（第三条会变成 `"abcd****abcdef"` 那种东西）。
    """
    assert Heartbeat().mask_mac_hash("\U0001f600" * 3) == "***"
    assert Heartbeat().mask_mac_hash("abcdef\U0001f600") == "abcd****ef\U0001f600"


# ══════════════════════════════════════════════════════════════════════
# 四、服务层：队列
# ══════════════════════════════════════════════════════════════════════


def test_receive排空队列_第二次是空表() -> None:
    """`splice(0)` = **取出并清空**（连收两次，第二次 `[]`）。"""
    service = Heartbeat()
    service.enqueue_command({"type": "a"})
    service.enqueue_command({"type": "b"})
    service.enqueue_command({"type": "c"})
    assert service.receive(VALID_BODY) == [{"type": "a"}, {"type": "b"}, {"type": "c"}]
    assert service.receive({}) == []
    assert service.pending_commands == []


def test_receive只有日志与排空_不改body() -> None:
    """`receive` 的入参**只被日志读**（那 6 个字段），不进任何状态。"""
    service = Heartbeat()
    payload = dict(VALID_BODY)
    assert service.receive(payload) == []
    assert payload == VALID_BODY


def test_队列容量10_满了丢最老的() -> None:
    """`MAX_PENDING_COMMANDS = 10`；第 11 个来时 `shift()` 掉最老的。
    塞 12 个 → 留下 `c3..c12`，warn 文案里的 dropped 是 `c1`。"""
    service = Heartbeat()
    for index in range(1, 13):
        service.enqueue_command({"type": f"c{index}"})
    assert len(service.pending_commands) == MAX_PENDING_COMMANDS
    assert [command["type"] for command in service.pending_commands] == [
        f"c{index}" for index in range(3, 13)
    ]


def test_队列容量丢老的会记warn(caplog: pytest.LogCaptureFixture) -> None:
    """`this.logger.warn(...)`——**不是静默丢弃**。

    文案：`[heartbeat] Pending commands at capacity (10), dropped oldest: c1`
    """
    service = Heartbeat()
    with caplog.at_level(logging.WARNING):
        for index in range(1, 12):
            service.enqueue_command({"type": f"c{index}"})
    assert any(
        "[heartbeat] Pending commands at capacity (10), dropped oldest: c1" in record.getMessage()
        for record in caplog.records
    ), [record.getMessage() for record in caplog.records]


def test_receive会打一条debug日志(caplog: pytest.LogCaptureFixture) -> None:
    """`this.logger.debug(...)`——`{}` 那一格的文案：

    `[heartbeat] os=undefined arch=undefined mac= power=undefined online=undefined v=undefined`

    两个可观测的字面量：**缺键印 `undefined`**、**掩码空的时候印空串**。
    """
    service = Heartbeat()
    with caplog.at_level(logging.DEBUG):
        service.receive({})
    assert any(
        record.getMessage()
        == "[heartbeat] os=undefined arch=undefined mac= power=undefined online=undefined v=undefined"
        for record in caplog.records
    ), [record.getMessage() for record in caplog.records]


# ══════════════════════════════════════════════════════════════════════
# 四之二、★ `command.type` 的**抛** + 生产者哨兵
# ══════════════════════════════════════════════════════════════════════
#
# 期望值来自实测：`command` 是 `undefined` / `null` 时读 `.type` 的抛错文案、
# 推入与抛的先后、以及容量满时"丢老的 → 推入 → 抛"的次序，逐格钉在下面每一条里。

# 实测：`command` 是 `undefined` 时读 `command.type` 抛的那一句。
UNDEFINED_COMMAND_TYPE_ERROR: Final = (
    "Cannot read properties of undefined (reading 'type')"
)
# 实测：`null` 那一格抛的是**另一句**（`None` 是两个值的合成值，见第四条）。
NULL_COMMAND_TYPE_ERROR: Final = "Cannot read properties of null (reading 'type')"


def test_那句错误文案逐字对实跑() -> None:
    """V8 按**值名**生成这句文案 ⇒ `undefined` 与 `null` 是两句不同的话。"""
    assert (
        UNDEFINED_COMMAND_TYPE_ERROR_MESSAGE
        == "Cannot read properties of undefined (reading 'type')"
    )
    assert UNDEFINED_COMMAND_TYPE_ERROR == UNDEFINED_COMMAND_TYPE_ERROR_MESSAGE
    assert NULL_COMMAND_TYPE_ERROR == "Cannot read properties of null (reading 'type')"


def test_命令是undefined_抛而且抛之前已经入队(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """★ **本格的两半**：**抛** `TypeError` + **抛的时候命令已经在队列里**。

    次序是硬的：`this.pendingCommands.push(command);` 在前、读 `command.type`
    的那句模板串在后 ⇒ **推入在前、抛在后**。

    实测：

    | 入参 | 抛？ | `pendingCommands.length` | `Queued command` 日志 |
    |---|---|---|---|
    | 队列空 + `undefined` | **抛** `TypeError: Cannot read properties of undefined (reading 'type')` | **1**（那条 `undefined` 在里头） | **不发** |
    | 4 条之后 + `undefined` | 同上 | **5**（尾巴是 `<undefined>`） | **不发** |

    第三条可观测面（`caplog` 那半）：那一句是**模板串**，**求值就抛**，
    `this.logger.log(...)` 根本没被调到（`logs: []`）。Python 那边实参先于调用
    求值，形状相同。

    改坏了怎么红：把 `command_type_text` 里那句 `raise` 删掉 → 第一、二条红；
    把 `append` 挪到 `logger.info` **之后** → 第三条红（抛出去时队列还是空的）。
    """
    service = Heartbeat()
    with caplog.at_level(logging.INFO):
        with pytest.raises(TypeError) as raised:
            service.enqueue_command(None)
    assert str(raised.value) == UNDEFINED_COMMAND_TYPE_ERROR
    assert service.pending_commands == [None]
    assert [record.getMessage() for record in caplog.records if "Queued" in record.getMessage()] == []

    # 第二格：**换一个干净的服务**，
    # 先有 4 条 ⇒ 抛之后长度是 5（`push` 发生在抛之前）
    second = Heartbeat()
    for index in range(1, 5):
        second.enqueue_command({"type": f"c{index}"})
    with caplog.at_level(logging.INFO):
        with pytest.raises(TypeError):
            second.enqueue_command(None)
    assert len(second.pending_commands) == 5
    assert second.pending_commands[-1] is None
    assert [command["type"] for command in second.pending_commands[:-1]] == [
        f"c{index}" for index in range(1, 5)
    ]


def test_命令是undefined_队列满时先丢老的再推入再抛(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """次序三连：**丢老的 → 推入 → 抛**。

    实测那一格：10 条 `c1..c10` 之后再来一个 `undefined` ⇒
    **warn 发了**（`dropped oldest: c1`）、**队列换成 `c2..c10 + <undefined>`**（长度仍 10）、
    **然后才抛**。三条缺一条就不是这一格的形状。

    改坏了怎么红：把 `pop(0)` 挪到 `append` 之后 → 第四条红（丢掉的是刚推入的那条）；
    整段 `if` 删掉 → 容量那条红（队列会变 11）。
    """
    service = Heartbeat()
    for index in range(1, 11):
        service.enqueue_command({"type": f"c{index}"})
    with caplog.at_level(logging.WARNING):
        with pytest.raises(TypeError) as raised:
            service.enqueue_command(None)
    assert str(raised.value) == UNDEFINED_COMMAND_TYPE_ERROR
    assert len(service.pending_commands) == MAX_PENDING_COMMANDS
    assert service.pending_commands[-1] is None
    assert [command["type"] for command in service.pending_commands[:-1]] == [
        f"c{index}" for index in range(2, 11)
    ]
    assert any(
        "[heartbeat] Pending commands at capacity (10), dropped oldest: c1"
        in record.getMessage()
        for record in caplog.records
    ), [record.getMessage() for record in caplog.records]


def test_标量命令不抛_印undefined(caplog: pytest.LogCaptureFixture) -> None:
    """JS 的属性读**只对 `null` / `undefined` 抛**：标量（含字符串/数字/布尔）与数组
    装箱后读属性得 `undefined`，`{}` / `{type:undefined}` 也是 `undefined`。

    实测六格：日志都是 `[heartbeat] Queued command: undefined (pending=N)`。
    这一条是上面那条的**反面**——把"抛"当成"什么命令都抛"就会在这里红。

    改坏了怎么红：把 `if command is None` 放宽成 `if not command` → 第四格的 `{}`
    与第五格的 `["a"]` 会被当成 `undefined` 抛，本用例当场红（`{}` 在 JS 里是**真**）。
    """
    service = Heartbeat()
    scalar_commands: tuple[Any, ...] = ("abc", 42, True, ["a"], {}, {"type": None})
    for index, command in enumerate(scalar_commands, start=1):
        with caplog.at_level(logging.INFO):
            service.enqueue_command(command)
        assert any(
            record.getMessage()
            == f"[heartbeat] Queued command: undefined (pending={index})"
            for record in caplog.records
        ), (command, [record.getMessage() for record in caplog.records])
    assert service.pending_commands == list(scalar_commands)


def test_可选链那一格与没有可选链那一格是两个函数() -> None:
    """两种表达式必须分开：`dropped?.type`（**有**可选链）与
    `command.type`（**没有**）。`undefined` 上前者得 `undefined`、后者抛。

    所以它们是两个函数，不是一个函数带开关。

    改坏了怎么红：让 `optional_command_type_text` 转调 `command_type_text` 而**不**
    先挡 `None` → 第一条红（`undefined?.type` 在 JS 里不抛）。
    """
    assert optional_command_type_text(None) == "undefined"
    assert optional_command_type_text({"type": "x"}) == "x"
    assert optional_command_type_text("abc") == "undefined"
    assert command_type_text({"type": "x"}) == "x"
    assert command_type_text("abc") == "undefined"
    with pytest.raises(TypeError):
        command_type_text(None)


def test_null与undefined合成None_那一格已登记() -> None:
    """★ **登记（这一格不做）**：JS 的 `null` 与 `undefined` 抛的**不是同一句**——
    实测：`Cannot read properties of null (reading 'type')`。

    `None` 是**两个值的合成值**，只能落到 `undefined` 那一句。要连 `null` 一起
    区分，得先有"`undefined` 的哨兵值"这种东西（`canvas/asset_center/zip_helpers.py`
    的 `UNDEFINED`），**那属于加行为** ⇒ 本件不做，本用例即登记。

    ⚠️ 这是**留痕**，不是判别格：它钉的是"我们现在落在哪一句"。
    """
    with pytest.raises(TypeError) as raised:
        command_type_text(None)
    assert str(raised.value) == UNDEFINED_COMMAND_TYPE_ERROR
    # 两句是分开的（这一段把"我当时知道它们不同"留在账上）
    assert UNDEFINED_COMMAND_TYPE_ERROR != NULL_COMMAND_TYPE_ERROR


# ── ★ 哨兵：命令队列的**生产者**还没建 ──────────────────────────────


def _touches_symbol(text: str, names: frozenset[str]) -> bool:
    """这段源码**真的碰了**这些名字吗——**不是"文本里出现过"**。

    Why 是 `ast` 而不是裸子串（判据与 `tests/misc_ops_test.py` 的
    `_references_symbol` 同一条）：裸子串会把"**提到**"也算成消费者。
    同类实例：`reset_user_language` 包含 `set_user_language` 这段子串，只在 docstring
    里写一次就会被误伤。本文件这边还多一层：**文档行文里会提到这些符号**，
    提到它们的地方只会变多。

    三种命中：`Name`（`enqueue_command(...)`）/ `Attribute`（`service.enqueue_command`）
    / **定义处**（`def` 的名字落在 `FunctionDef.name` 上，不是 `Name` 节点）。

    ⚠️ **与那条孪生判据的唯一一处不同**：这里**把定义处也算命中**。
    那边不用算（`canvas/misc_ops.py` 内部就有调用点，本来会命中）；这边
    `enqueue_command` 在自家文件里**一个调用点都没有** ⇒ 不数定义处的话期望集是
    `[]`，读起来像"扫描坏了"。**多算这一类的代价**：同文件内出现一个内部调用点
    也会让它红——那条同样是"消费者出现了"的信号，不是误报。

    ⚠️ 代价照录：`getattr(module, "enqueue_command")` 那种**拼出来的引用**检不出来
    ——换 `ast` 只是把"提到也算"的误伤去掉，不是把覆盖面做大。
    """
    definition_nodes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    return any(
        (isinstance(node, ast.Name) and node.id in names)
        or (isinstance(node, ast.Attribute) and node.attr in names)
        or (isinstance(node, definition_nodes) and node.name in names)
        for node in ast.walk(ast.parse(text))
    )


def test_命令队列还没有生产者_已登记() -> None:
    """★ **哨兵**：`enqueue_command` 在 `src/**/*.py` 里**一个生产者都没有**。

    ### 它守的假设

    `enqueue_command` 没有生产者 ⇒ 那一格（`undefined` 进去、抛 `TypeError`）
    **目前到不了**。本仓库没建任何生产者。

    ### 它怎么红、红了怎么办

    断言"**碰** `enqueue_command` 这个名字的 `src/**/*.py` 恰好是
    `{canvas/lease_heartbeat.py}`"（= **只有它自己的定义处**，`src` 里零调用点）。
    **哪天那个文件集合变了，这一条会红并打印新集合**——那就是"生产者来了"的信号，
    该回来做两件事：
    ① 核一遍"那一格现在**真的**到得了了吗"（不再是 ◐）；
    ② 把本条哨兵的登记收掉。

    **为什么必须由一条用例盯着**：**"暂时不可达"是会变的**
    ——豁免了就等于把一个已知的行为分叉压在地上，等生产者来了它会**静默生效**，
    而那时没人会记得这里曾经差过一格。

    **它不是判别格**：今天它绿是因为"没有生产者"，**不是因为行为对**。
    """
    source_root = Path(__file__).resolve().parent.parent / "src"
    names = frozenset({"enqueue_command"})
    referencing = sorted(
        path.relative_to(source_root).as_posix()
        for path in source_root.rglob("*.py")
        if _touches_symbol(path.read_text(encoding="utf-8"), names)
    )
    assert referencing == ["canvas/lease_heartbeat.py"], (
        "引用 enqueue_command 的文件集合变了 ⇒ 命令队列有生产者了："
        "回来核『undefined 抛 TypeError 那一格现在真的到得了』，"
        "并把本条哨兵与那条登记一起收掉。当前集合："
        f"{referencing}"
    )


# ══════════════════════════════════════════════════════════════════════
# 五、租约（13 格）
# ══════════════════════════════════════════════════════════════════════


def test_租约边界逐格对固化表() -> None:
    """`LEASE_CASES`——每一格都用显式时钟钉住。"""
    for ttl, acquired_at, queried_at, expected in LEASE_CASES:
        release_suspend_drain_lease()
        if ttl is not None:
            acquire_suspend_drain_lease(ttl, acquired_at)
        assert is_suspend_draining(queried_at) is expected, (ttl, acquired_at, queried_at)


def test_租约是覆盖不是取最大() -> None:
    """`acquire` 是一句赋值 ⇒ 短的 TTL **会把长租约缩短**（20000 之后再
    `acquire(500)`，1500 那一刻已经不算了）。照"更安全"写成 `max(...)` 就是加行为。"""
    acquire_suspend_drain_lease(20000, 1000)
    assert is_suspend_draining(1500) is True
    acquire_suspend_drain_lease(500, 1000)
    assert is_suspend_draining(1500) is False


def test_release无条件清零() -> None:
    """没租约时 release 也回得去（`leaseUntil = 0` 不看旧值）。"""
    release_suspend_drain_lease()
    release_suspend_drain_lease()
    assert is_suspend_draining(1e15) is False
    acquire_suspend_drain_lease(20000, 1000)
    release_suspend_drain_lease()
    assert is_suspend_draining(1001) is False


def test_租约默认时钟走当下() -> None:
    """`now = Date.now()` 是**默认实参**——不传就是当下。"""
    release_suspend_drain_lease()
    assert is_suspend_draining() is False
    acquire_suspend_drain_lease()
    assert is_suspend_draining() is True


def test_租约的消费面_已登记() -> None:
    """★ **可执行的登记**：这三个函数（加那个 TTL 常量）在本仓库只有**四个模块**在引用。

    消费面：
    - `server/routers/health_probe.py` 的 `GET /api/health/activity` 在 `?drain=1`
      那一支里调 acquire/release——它是这个租约的**第一个消费者**。
    - `server/agent_gateway.py` 的 `route_message` 在 `case "message":` 第一句调
      `is_suspend_draining()`（为真就回 `RUNTIME_DRAINING` 并 `break`）——它是
      **`is_suspend_draining()` 的第一个读者**。
    - 另外 4 个消费面（全应用中间件 + 3 处 guard）**仍未建**（逐条见
      `canvas/lease_heartbeat.py` docstring 的「消费面」表与「不装全应用中间件」那句）。

    这就是 **◐ 空转风险** 的机器可判定形式：**不是判死**
    （形状与语义都能完整实现，缺的只是"谁读它"），所以本件**实现了**。

    **红了怎么办**：说明又有包接了消费者——那时把本表的期望改成新的文件集合
    （**不要**为了让它绿而删这条用例；它存在的意义就是"这件事变了要有人知道"）。
    """
    source_root = Path(__file__).resolve().parent.parent / "src"
    symbol_names = (
        "acquire_suspend_drain_lease",
        "release_suspend_drain_lease",
        "is_suspend_draining",
        "SUSPEND_DRAIN_LEASE_TTL_MS",
    )
    referencing = sorted(
        str(path.relative_to(source_root)).replace("\\", "/")
        for path in source_root.rglob("*.py")
        if any(name in path.read_text(encoding="utf-8") for name in symbol_names)
    )
    assert referencing == [
        "canvas/lease_heartbeat.py",
        "server/agent_gateway.py",
        "server/routers/health_probe.py",
        "server/routers/lease_heartbeat.py",
    ], f"租约的消费面变了：{referencing}（见本用例 docstring 的「红了怎么办」）"


# ══════════════════════════════════════════════════════════════════════
# 六、路由体
# ══════════════════════════════════════════════════════════════════════


def test_释放租约回200与那个体(client: TestClient) -> None:
    """`{released: true}`——**常量**，与"之前有没有租约"无关。

    改坏了怎么红：把键名改成 `"ok"` → 第二条红；状态码改成 204 → 第一条红。
    """
    response = client.delete(SUSPEND_LEASE_PATH)
    assert response.status_code == 200
    assert response.json() == {"released": True}


def test_释放租约真的清掉了那个闸(client: TestClient) -> None:
    """路由体的**唯一副作用**：调 `release_suspend_drain_lease()`。

    改坏了怎么红：把路由体里那句 `release_suspend_drain_lease()` 删掉 → 本条红
    （`is_suspend_draining` 仍是真）。
    """
    acquire_suspend_drain_lease(60000, 1000)
    assert is_suspend_draining(1001) is True
    assert client.delete(SUSPEND_LEASE_PATH).status_code == 200
    assert is_suspend_draining(1001) is False


def test_心跳回200而不是201(client: TestClient) -> None:
    """`@HttpCode(200)` 把 POST 的默认 201 **扳回来**。

    改坏了怎么红：把路由装饰器的 `status_code` 删掉 → FastAPI 的 POST 默认也是
    200、**这条不会红**——牙在常量段与路由表那两条用例那边
    （它们钉的是"状态码是 200"这件事）。**登记：本条是覆盖格，不是判别格。**
    """
    response = client.post(HEARTBEAT_PATH, json=VALID_BODY)
    assert response.status_code == 200
    assert response.status_code != 201


def test_心跳没命令时commands键整个不出现(client: TestClient) -> None:
    """`commands.length > 0 ? {status:"ok",commands} : {status:"ok"}`。

    ⚠️ **不是空数组**——那一支的字面量里没有 `commands` 这个键。
    改坏了怎么红：写成 `return {"status":"ok","commands":commands}` → 第二条红。
    """
    response = client.post(HEARTBEAT_PATH, json=VALID_BODY)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert "commands" not in response.json()
    assert list(response.json()) == ["status"]


def test_心跳有命令时带上commands(client: TestClient) -> None:
    """非空那一支：`{status:"ok", commands:[...]}`（`receive` 排空那 3 个）。"""
    heartbeat_service.enqueue_command({"type": "upload-logs"})
    response = client.post(HEARTBEAT_PATH, json=VALID_BODY)
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "commands": [{"type": "upload-logs"}]}
    # 取走了就是取走了（`splice(0)`）
    assert heartbeat_service.pending_commands == []


def test_心跳DTO闸的400体(client: TestClient) -> None:
    """400 的体走本边界约定 `{code, message}`，文案与 DTO 校验器的输出一致。"""
    response = client.post(HEARTBEAT_PATH, json=_valid(foo=1))
    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "property foo should not exist",
    }


def test_心跳空体的400是第一条字段消息(client: TestClient) -> None:
    """空 body 到解析层是 `{}` ⇒ 走字段校验 ⇒ 首条 `appVersion should not be empty`。"""
    response = client.post(HEARTBEAT_PATH, content=b"")
    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "appVersion should not be empty",
    }


def test_心跳strict解析层先拒(client: TestClient) -> None:
    """JSON 请求体解析器的 strict（默认开）：首非空白字节不是 `{`/`[` ⇒ **解析层就拒**，
    到不了管道。

    `null` / `"hello"` / `5` / `true` 四格都是——**它们不是"字段全缺"**，
    是 `{code: INVALID_JSON}` 且**没有 message**。
    """
    for raw in (b"null", b'"hello"', b"5", b"true", b"   "):
        response = client.post(HEARTBEAT_PATH, content=raw)
        assert response.status_code == 400, raw
        assert response.json() == {"code": INVALID_JSON_CODE}, raw


def test_心跳坏JSON回INVALID_JSON(client: TestClient) -> None:
    """首字符是 `{` 但后面坏掉 ⇒ 也是解析层。"""
    response = client.post(HEARTBEAT_PATH, content=b'{"a":')
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_JSON_CODE}


def test_心跳数组体走管道(client: TestClient) -> None:
    """`[` 开头**过得了** strict ⇒ 进管道 ⇒ `property 0 should not exist`。"""
    response = client.post(HEARTBEAT_PATH, content=b'["a"]')
    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST_CODE,
        "message": "property 0 should not exist",
    }


def test_心跳路由不发请求就不建任何东西() -> None:
    """夹具是裸 `FastAPI()`：这条路由**不碰 app.state、不碰盘**。

    判据：`receive_heartbeat_route` 的签名里没有 `Request.app.state` 的任何用法，
    它的依赖只有模块级的 `heartbeat_service` 与 `server.app._payload_too_large`。
    """
    import inspect

    from server.routers import lease_heartbeat as module

    source = inspect.getsource(module)
    assert "app.state" not in source
    assert "workspace" not in source
