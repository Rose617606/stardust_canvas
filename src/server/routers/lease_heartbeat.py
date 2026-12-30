r"""挂起租约 + 心跳 —— 两条路由。

| # | 路由 | 状态码 | 行为 |
|---|---|---|---|
| 1 | `DELETE /api/health/suspend-lease` | **200** | 释放挂起排水租约，回 `{released: true}` |
| 2 | `POST /api/heartbeat` | **200** | 校验心跳 body、排空待执行命令，回 `{status: "ok"}` |

服务层在 `src/canvas/lease_heartbeat.py`（模块级单例 + `Heartbeat`）。

## 状态码：两条都显式写 200

- 心跳是 `POST`：显式 `status_code=200` 把该路由的成功码钉在 200，不依赖框架
  对该方法的默认值；
- 租约是 `DELETE`：默认就是 200，显式写出与心跳保持一致。

两条都**显式写 `status_code=200`**：行为留在代码里，而不是靠框架默认值恰好撞对。

## DTO 闸（`HeartbeatDto` 形态 + 全局 `ValidationPipe` 语义）——**本路由本地实现**

校验语义对齐 `ValidationPipe` 的三项配置：`whitelist: true`、`transform: true`、
`forbidNonWhitelisted: true`。

**它在 `POST api/heartbeat` 上真的会跑**：`transform` 对非内建类型的入参进入校验，
排除名单是 `[String, Boolean, Number, Array, Object, Buffer, Date]` 七个内建类型——
`HeartbeatDto` **不在里面** ⇒ 管道真的跑。

⚠️ 本路由的闸**没有**记录进 `dto_whitelist.WHITELIST_CHILDREN`，闸在本地实现：键序用
`canvas.plugin_data` 的公开 `bucket_keys`、保留键名单用 `server.dto_whitelist` 的 `PROTOTYPE_BLIND_KEYS`，
与 `dto_whitelist.check_dto_gate` 同一套判据。同类实现三处：
`src/server/routers/assets.py` 的 DTO 闸、`asset_tags.py`（模块 docstring「DTO 闸」段）、
`text_versions.py`（模块 docstring「DTO 闸」段）。后续可迁入 `dto_whitelist.WHITELIST_CHILDREN`。

### 消息次序：**先 whitelist（全部）、后按字段（声明序 × 反序）**

校验先跑 `whitelist`、再按字段跑 `performValidations`。
本边界"单条消息"⇒ 只发**第一条**（`dto_whitelist` 模块 docstring 同一句）。

★ **按字段那一半的次序不是装饰器声明序，是它的倒序**——这一格**真跑**
钉出来的（真 DTO 校验器 + 管道实现）：

| 字段 | 装饰器声明序 | **管道里的执行序** |
|---|---|---|
| `appVersion` / `os` / `arch` / `releaseChannel` / `releaseRegion` | `@IsString` → `@IsNotEmpty` | **`should not be empty` → `must be a string`** |
| `macAddress` | `@IsString` → `@MaxLength(64)` | **`must be shorter than or equal to 64 characters` → `must be a string`** |
| `powerState` / `onlineStatus` | `@IsString` → `@IsIn([...])` | **`must be one of the following values: …` → `must be a string`** |
| `timestamp` | `@IsNumber` | `must be a number conforming to the specified constraints` |

**成因**：装饰器注册工具**倒着应用**
（`for (var i = decorators.length - 1; i >= 0; i--)`），
而 DTO 校验器 按元数据记录序执行。**按声明次序直写 = 消息发错**。

### 消息文案：**按实际执行结果取值**（不是按文档推的）

```
appVersion should not be empty
appVersion must be a string
macAddress must be shorter than or equal to 64 characters
powerState must be one of the following values: active, suspended, locked
onlineStatus must be one of the following values: online, offline
timestamp must be a number conforming to the specified constraints
property foo should not exist
```

⚠️ **`timestamp` 那句不是 `must be a number`**——`@IsNumber()` 的默认文案拖着一个尾巴
（`$property must be a number conforming to the specified constraints`，
见 DTO 校验器的 `IsNumber` 类型检查实现）。按直觉写就少一截。

### 数组 body：**下标也会被当键**

`whitelist` 用的是 `Object.keys(object)`，而 `Object.keys(["a"])` 是 `["0"]`
——所以 `["a"]` 先报 `property 0 should not exist`，**再**报那 18 条字段消息。
**真跑确认**（`["a"]` / `["a","b"]` / `[{...}]` / `[[1]]` 四例）。

（同类实现 `assets.py` 未覆盖这一格（没真跑过不猜）；本路由**跑过了**，
所以按真跑结果处理。）

## 请求体解析的默认口径（100KB 上限 + strict 默认开）

`/api/heartbeat` **不在**任何按路由放宽的名单里，用的是全局默认的 JSON 解析口径：
**默认 100KB 上限 + strict 默认开**。

行为：strict 默认真、仅显式 false 关；空 body 视为 `{}`；
首非空白字节（跳过 `\x20` `\x09` `\x0a` `\x0d` 四种空白）不是 `{` 或 `[`
⇒ strict 语法错误。

所以 **`null` / 字符串 / 数字 / 布尔的 body 在解析层就被拒**（到不了管道），
只有**空 body**（→ `{}`）与 **`{`/`[` 开头**的能进。strict 判定就地在
`_decode_json_body` 里用 `raw.lstrip(b" \t\n\r")` 取首字节——只跳过上述四种空白。

错误体走本仓库统一约定：**`{code, message}`**，`message` 是
**单条字符串**（不使用数组信封）。

## `suspend-lease` 释放的租约：状态与消费面

释放把租约到期时刻清零（`release_suspend_drain_lease` 无条件清零，不检查当前
有没有租约）；该状态由 `is_suspend_draining` 读取。消费面三处（见
`src/canvas/lease_heartbeat.py` 模块 docstring 的「消费面」表）：
`server/agent_gateway.py` 的 `route_message`、`server/routers/health_probe.py`
的 activity 排水分支、`server/routers/lease_heartbeat.py` 的释放路由。
"""

from __future__ import annotations

import json
import logging
import math
import re
from typing import Any, Final, Mapping

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from canvas.lease_heartbeat import (
    heartbeat_field_value,
    heartbeat_service,
    release_suspend_drain_lease,
)
# JS `Object.keys` 的键序（下标样键在前）与那 13 个"永远逃得掉"的键名。
# 键序来自 `canvas.plugin_data`，保留键名单来自 `server.dto_whitelist`；本路由只读 import（本路由的闸没记录进 WHITELIST_CHILDREN）。
from canvas.plugin_data import bucket_keys
from server.dto_whitelist import PROTOTYPE_BLIND_KEYS

logger = logging.getLogger(__name__)

router = APIRouter()

# 路由路径：租约释放挂 `/api/health` 下，心跳挂 `/api/heartbeat`。
SUSPEND_LEASE_PATH = "/api/health/suspend-lease"
HEARTBEAT_PATH = "/api/heartbeat"

# 两条都是 200（见模块 docstring「状态码」）。
SUSPEND_LEASE_STATUS_CODE: Final = 200
HEARTBEAT_STATUS_CODE: Final = 200

# JSON 请求体解析器的 `app.use(json())` 默认兜底 = 100kb（本路由未单独放宽）。
HEARTBEAT_MAX_BODY_BYTES = 100 * 1024

# 错误体业务码。`INVALID_REQUEST` / `INVALID_JSON` / `INTERNAL_ERROR` 与 `app.py` 同值
# （模块级 import 会成环，故就地取值）。本边界约定"错误体必带码"。
INVALID_REQUEST_CODE = "INVALID_REQUEST"
INVALID_JSON_CODE = "INVALID_JSON"
INTERNAL_ERROR_CODE = "INTERNAL_ERROR"


def _bad_request(code: str, message: str) -> JSONResponse:
    """400 的体：`{code, message}`（本边界约定，见模块 docstring）。"""
    return JSONResponse(status_code=400, content={"code": code, "message": message})


def _invalid_json() -> JSONResponse:
    """JSON 请求体解析器 strict 那一格的 400（引擎的语法错误文案不是稳定契约，故不带 message）。"""
    return JSONResponse(status_code=400, content={"code": INVALID_JSON_CODE})


# ── DTO 闸：`HeartbeatDto` 的九个字段 ──────────────────────────────────
#
# 九个字段各挂着 DTO 校验器 装饰器（见下面每行注释）。"在名单里"的判据 =
# 判据是它的字段声明（`dto_whitelist` 模块 docstring 同一句）。

# **字段序 = 装饰器声明序**——它决定字段消息的先后，别按字母重排。
_HEARTBEAT_FIELDS: tuple[str, ...] = (
    "appVersion",      # @IsString @IsNotEmpty
    "os",              # @IsString @IsNotEmpty
    "arch",            # @IsString @IsNotEmpty
    "macAddress",      # @IsString @MaxLength(64)
    "releaseChannel",  # @IsString @IsNotEmpty
    "releaseRegion",   # @IsString @IsNotEmpty
    "powerState",      # @IsString @IsIn(["active","suspended","locked"])
    "onlineStatus",    # @IsString @IsIn(["online","offline"])
    "timestamp",       # @IsNumber
)

_HEARTBEAT_ALLOWED_FIELDS: Final = frozenset(_HEARTBEAT_FIELDS)

# `@MaxLength(64)` 的实参。
MAC_ADDRESS_MAX_LENGTH: Final = 64

# `@IsIn([...])` 的两个实参。
# ⚠️ 用 **tuple 不用 frozenset**：`x in frozenset(...)` 对不可哈希的值（数组/对象）
# 会抛 `TypeError`，而 JS 的 `possibleValues.some(...)` 对什么值都只是回假。
# 这是"两个看起来一样的写法、对边角输入行为不同"的那一族。
POWER_STATES: Final = ("active", "suspended", "locked")
ONLINE_STATUSES: Final = ("online", "offline")

# DTO 校验器的消息模板（`$property` / `$constraint1` 代换）——**按实际运行输出取值**
# （见模块 docstring）。
_SHOULD_NOT_BE_EMPTY = "{property} should not be empty"
_MUST_BE_STRING = "{property} must be a string"
_MUST_BE_SHORTER_THAN_OR_EQUAL = (
    "{property} must be shorter than or equal to {count} characters"
)
_MUST_BE_ONE_OF = "{property} must be one of the following values: {values}"
_MUST_BE_A_NUMBER = (
    "{property} must be a number conforming to the specified constraints"
)
_UNKNOWN_PROPERTY = "property {property} should not exist"

# 长度校验的"呈现序列"扣减：从 UTF-16 码元数里减去呈现序列条数与代理对条数
# （呈现序列＝变体选择符连同它前面那个字符，不重叠计数）。
#
# `str.length` 是 **UTF-16 码元**，减掉代理对之后**恰好等于 Python 的 `len()`**
# （Python 的 `str` 是码点序列）。所以只剩下呈现序列这一项要单独扣。
#
# ⚠️ **这与 `text_units.utf16_length` 不是同一条判据**：那个是裸的 `.length`
# （码元），这个是 validator.js 的"视觉字符数"（`❤️` 算 1 不算 2）。
# **两个都保留、别合并**——合并会让 `maskMacHash` 或 `@MaxLength` 其中一边错一格。
# 真跑钉过：`"❤️"×64` 过、`×65` 拒。
# 本仓用的是 `/[^\uFE0F\uFE0E][\uFE0F\uFE0E]/g`（两个字符类连写，
# 第一个吃掉变体选择符前面那个字符，所以 `findall` 数出来的是**不重叠**的条数）。
# 别把它简化成只留一个字符类——那样数出来的条数不一样。
#
# ⚠️ **码位用 `chr()` 拼，不是把字面量嵌进源码**：`U+FE0F`（变体选择符）与
# `U+FE0E`（文本选择符）都是**不可见**的——直接嵌进去，这一行在编辑器里看着
# 就像一个**空的**字符类，读不出里面到底是哪几个码位。**两个写法编译出来的
# 字符类相同**，所以这一写法零行为变化
# （`tests/lease_heartbeat_test.py` 那几条 emoji / 心形用例钉着它）。
_FE0F: Final = chr(0xFE0F)
_FE0E: Final = chr(0xFE0E)
_PRESENTATION_SEQUENCE_RE: Final = re.compile(f"[^{_FE0F}{_FE0E}][{_FE0F}{_FE0E}]")  # noqa: ISC003 - 拼串是为了不出现不可见字面量


def _length_for_max_length(text: str) -> int:
    """`validator.isLength(str, {min: 0, max})` 数的那个"长度"。

    见上面那条 ⚠️：Python 的 `len()`（码点）已经等于 `str.length − 代理对数`，
    这里只再扣掉呈现序列的条数。

    真跑钉过（下面一律写码位，因为**写成字面量会有不可见字符**）：
    `"❤️"×64` 过、`×65` 拒、`"\U0001F600"×65` 拒、`"♥"×64` 过。
    """
    return len(text) - len(_PRESENTATION_SEQUENCE_RE.findall(text))


def _is_not_empty(value: Any) -> bool:
    """`isNotEmpty`：`value !== '' && value !== null && value !== undefined`。

    ⚠️ **`0` / `false` / `[]` / `{}` 都算"非空"**（JS 是严格不等）——真跑确认
    `appVersion: 0` 只报 `must be a string`、**不报** `should not be empty`。
    照 Python 写 `if not value` 会把它们判成空（真值判定把 `[]` / `{}` 判假）。
    """
    return value != "" and value is not None


def _is_string(value: Any) -> bool:
    """`isString`：`value instanceof String || typeof value === 'string'`。"""
    return isinstance(value, str)


def _is_in(value: Any, allowed: tuple[str, ...]) -> bool:
    """`isIn`：`possibleValues.some((possibleValue) => possibleValue === value)`。

    严格相等、逐个比（不是哈希查表）——不可哈希的值在这里只是"不在名单里"。
    """
    return any(candidate == value for candidate in allowed)


def _is_number(value: Any) -> bool:
    """`isNumber`：

    判据：非数字一律不认；`±Infinity` / `NaN` 只在选项放行时认（缺省不放行）；
    其余按有限性判。

    没有 `options`（本路由的 `@IsNumber()` 是空参调用）⇒ **有限的双精度数**。

    两处 Python 与 JS 不一样的地方：

    - **`bool` 要先排掉**：Python 的 `bool` 是 `int` 的子类（`isinstance(True, int)`
      为真），而 JS 的 `typeof true` 是 `"boolean"`——真跑确认 `timestamp: true` 报错。
    - **整数要过一遍双精度**：JS 的数字**只有一种**，`JSON.parse` 一个 300 位的整数
      会得到 `Infinity`（真跑确认那一例报错）；Python 的 `int` 是精确的，
      `math.isfinite` 对它是真的。所以先 `float()`——**溢出即"JS 会得到 Infinity"**。
    """
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        try:
            value = float(value)
        except OverflowError:
            return False
        return math.isfinite(value)
    if isinstance(value, float):
        return math.isfinite(value)
    return False


def _payload_keys(payload: Any) -> tuple[str, ...]:
    """`Object.keys(object)` 的键（含次序）——`whitelist` 迭代的就是它。

    | payload | `Object.keys` | 这里 |
    |---|---|---|
    | 对象 | 自有键，下标样键排前面 | `bucket_keys` |
    | **数组** | `["0","1",…]` | `str(index)` 升序 |
    | 其余 | 字符串 body 给下标、数字/布尔给空表 | 回空表（**走不到**：strict 在解析层就拒了，见模块 docstring） |

    ⚠️ 数组那一支按 `Object.keys` 的键语义处理（真跑确认 `["a"]` 首条是
    `property 0 should not exist`）。同类实现 `assets.py` 这一格未覆盖
    （没真跑过不猜）；本路由已按真跑结果处理。
    """
    if isinstance(payload, Mapping):
        return tuple(bucket_keys(payload))
    if isinstance(payload, list):
        return tuple(str(index) for index in range(len(payload)))
    return ()


def heartbeat_dto_messages(payload: Any) -> tuple[str, ...]:
    """`HeartbeatDto` 在全局管道下的**整组**消息，按实际执行次序（真跑输出的次序）。

    两段，次序承重（先 `whitelist`、后 `performValidations`）：

    1. **未知键**——每个各一条 `property <name> should not exist`，次序 =
       对象键序（与 `dto_whitelist` 闸同一个 `bucket_keys`）；
    2. **九个字段**——按 `_HEARTBEAT_FIELDS` 的次序，每个字段内部按**执行序**
       （装饰器声明序的**倒序**，见模块 docstring 那张表）。

    `PROTOTYPE_BLIND_KEYS` 那 13 个名字**不算未知**——两条机制（查表读到原型链 /
    `stripProtoKeys` 在校验前删掉），真跑确认 `prototype` / `toString` / `constructor`
    / `valueOf` / `__proto__` 五个全放行。
    """
    messages: list[str] = []

    allowed = _HEARTBEAT_ALLOWED_FIELDS
    for key in _payload_keys(payload):
        if key not in allowed and key not in PROTOTYPE_BLIND_KEYS:
            messages.append(_UNKNOWN_PROPERTY.format(property=key))

    for field_name in _HEARTBEAT_FIELDS:
        # `payload[name]` 的读法在服务层（`receive` 的日志读同一批字段，两份会漂）。
        value = heartbeat_field_value(payload, field_name)
        messages.extend(_field_messages(field_name, value))

    return tuple(messages)


def _field_messages(field_name: str, value: Any) -> list[str]:
    """一个字段上那几条消息，**按管道里的执行序**（= 装饰器声明序的倒序）。

    每个字段的装饰器声明见 `_HEARTBEAT_FIELDS` 每行的注释。
    """
    if field_name == "macAddress":
        # 声明序 @IsString → @MaxLength(64)；执行序反过来。
        messages: list[str] = []
        if not (
            _is_string(value)
            and _length_for_max_length(value) <= MAC_ADDRESS_MAX_LENGTH
        ):
            messages.append(
                _MUST_BE_SHORTER_THAN_OR_EQUAL.format(
                    property=field_name, count=MAC_ADDRESS_MAX_LENGTH
                )
            )
        if not _is_string(value):
            messages.append(_MUST_BE_STRING.format(property=field_name))
        return messages
    if field_name in ("powerState", "onlineStatus"):
        # 声明序 @IsString → @IsIn([...])；执行序反过来。
        allowed = POWER_STATES if field_name == "powerState" else ONLINE_STATUSES
        messages: list[str] = []
        if not _is_in(value, allowed):
            messages.append(
                _MUST_BE_ONE_OF.format(property=field_name, values=", ".join(allowed))
            )
        if not _is_string(value):
            messages.append(_MUST_BE_STRING.format(property=field_name))
        return messages
    if field_name == "timestamp":
        # 声明序 @IsNumber（只有一个），执行序同。
        return (
            [] if _is_number(value) else [_MUST_BE_A_NUMBER.format(property=field_name)]
        )
    # 其余五个：声明序 @IsString → @IsNotEmpty；执行序反过来。
    messages = []
    if not _is_not_empty(value):
        messages.append(_SHOULD_NOT_BE_EMPTY.format(property=field_name))
    if not _is_string(value):
        messages.append(_MUST_BE_STRING.format(property=field_name))
    return messages


def heartbeat_dto_message(payload: Any) -> str | None:
    """本路由对调用点的**唯一入口**：合规回 `None`，否则回那句要发出去的消息。

    Why 只发第一条：违规消息是一组（真跑：空体给 18 条），而本边界的 `message`
    是**一个字符串**。取第一条 = 最先不合格的那一条，与 `app.py` 其他路由
    （第一个不合格的字段说了算）同一判据。
    """
    for message in heartbeat_dto_messages(payload):
        return message
    return None


async def _read_body_within_heartbeat_limit(request: Request) -> bytes | None:
    """读完整 body；超过 100KB 上限回 `None`（调用方回 413）。

    Why 逐块累计而不是只看 `content-length`：头**可以没有**（分块传输）——只看头的
    实现对分块请求不设防（`app._read_body_within_limit` 同一句 Why）。
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > HEARTBEAT_MAX_BODY_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _decode_json_body(raw: bytes) -> tuple[Any, JSONResponse | None]:
    """请求体 JSON 解析面（strict 默认开）。

    行为：strict 默认真、仅显式 false 关；空 body 视为 `{}`；
    首字符（跳过 `\x20\x09\x0a\x0d` 四种空白）不是 `{` 或 `[` ⇒ strict 语法错误。

    | 入参 | 结果 |
    |---|---|
    | 空 body | `{}`（**不是**"缺 body"：空对象 ⇒ 走字段校验那 17 条） |
    | 首非空白字节不是 `{`/`[`（含**全空白** body） | 400 `INVALID_JSON` |
    | JSON 解析失败 | 400 `INVALID_JSON` |
    | 其余 | 解析值（对象或数组） |

    strict 判定就地用 `raw.lstrip(b" \t\n\r")` 取首字节——只跳 `\x20\x09\x0a\x0d`
    四种空白，`\x0b`/`\x0c` 照样判违规。
    """
    if not raw:
        return {}, None
    stripped = raw.lstrip(b" \t\n\r")
    if stripped[:1] not in (b"{", b"["):
        return None, _invalid_json()
    try:
        return json.loads(raw), None
    except (ValueError, RecursionError):
        return None, _invalid_json()


# ── 两条路由 ────────────────────────────────────────────────────────────


@router.delete(SUSPEND_LEASE_PATH, status_code=SUSPEND_LEASE_STATUS_CODE)
async def release_suspend_lease_route() -> Any:
    """`DELETE /api/health/suspend-lease` → 200 `{released: true}`。

    行为：调用 `release_suspend_drain_lease()` 把租约到期时刻清零，回
    `{released: true}`；**无 body、无参数、无守卫**。

    `{released: true}` 是**常量**——它描述的是"这个动作被做了"，
    **不是**"之前真的有租约"（释放是无条件清零）。∴ **没租约时调它也回同一个体**
    （`release_twice` 与 `after_release` 两种调用序列结果相同，谁也看不出区别）。

    释放后的租约状态由 `is_suspend_draining` 观测，消费面三处（见模块 docstring
    「`suspend-lease` 释放的租约」段）。
    """
    release_suspend_drain_lease()
    return {"released": True}


@router.post(HEARTBEAT_PATH, status_code=HEARTBEAT_STATUS_CODE)
async def receive_heartbeat_route(request: Request) -> Any:
    """`POST /api/heartbeat` → 200 `{status:"ok"}` / `{status:"ok", commands:[...]}`。

    行为：校验 body，然后排空待执行命令；有命令时回
    `{status: "ok", commands: [...]}`，否则回 `{status: "ok"}`。

    ⚠️ **没命令时 `commands` 这个键整个不出现**（不是空数组）——两个分支各写一个
    对象字面量，`{status:"ok"}` 里没有 `commands`。测试钉住"键不在"而不是"是空表"。

    次序：**解析 body →（strict / 坏 JSON → 400）→ DTO 闸（→ 400）→ 服务**
    （JSON 请求体解析器 先、管道后、控制器最后）。
    """
    raw = await _read_body_within_heartbeat_limit(request)
    if raw is None:
        from server.app import _payload_too_large

        return _payload_too_large()
    payload, parse_error = _decode_json_body(raw)
    if parse_error is not None:
        return parse_error
    message = heartbeat_dto_message(payload)
    if message is not None:
        return _bad_request(INVALID_REQUEST_CODE, message)
    try:
        commands = heartbeat_service.receive(payload)
    except Exception as error:  # noqa: BLE001 — 这一格统一回 500
        logger.error("heartbeat route failed", exc_info=True)
        return JSONResponse(
            status_code=500, content={"code": INTERNAL_ERROR_CODE, "message": str(error)}
        )
    # 有命令才带 `commands` 键（`commands.length > 0 ? {status:"ok",commands} : {status:"ok"}`）
    if len(commands) > 0:
        return {"status": "ok", "commands": commands}
    return {"status": "ok"}


__all__ = [
    "HEARTBEAT_MAX_BODY_BYTES",
    "HEARTBEAT_PATH",
    "HEARTBEAT_STATUS_CODE",
    "INVALID_JSON_CODE",
    "INVALID_REQUEST_CODE",
    "INTERNAL_ERROR_CODE",
    "MAC_ADDRESS_MAX_LENGTH",
    "ONLINE_STATUSES",
    "POWER_STATES",
    "SUSPEND_LEASE_PATH",
    "SUSPEND_LEASE_STATUS_CODE",
    "heartbeat_dto_message",
    "heartbeat_dto_messages",
    "receive_heartbeat_route",
    "release_suspend_lease_route",
    "router",
]
