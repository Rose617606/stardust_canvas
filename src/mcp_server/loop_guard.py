r"""防死循环（LoopGuard）—— 三样防呆之三 · **`refuse` 档**（拦下直接拒，无人、无壳）。

## 它挡的是哪一件具体事

脑**在同一件事上转圈**：同一张图重生成第 3 次、同一段语音重新合成、同一个工作流重跑。
钱按次/按分钟走，而**没有任何一层会喊停**（摸底：`loop[-_]?guard` 在
`src` / `tests` 里零命中）。"同一份东西又跑了一遍"在本仓是**真实发生过的形态**，两条实据：
`comfyui-cache-fixed-upload-name`（本地上传固定名 ⇒ 同图同参重发命中执行缓存、产物按字节同）、
`scene-design-brief-stale-cache-trap`（坏 brief 按 `inputHash` 被复用 ⇒ rerun 无效）。

## 判据来路

| 这一格 | 本仓口径 |
|---|---|
| 两个数 | `window` 缺省 5 / `threshold` 缺省 3 |
| 判定 | `hits + 1 < threshold` 放行 ⇒ **第 3 次才拦** |
| 记账时点 | 挂在 `ToolRegistry.call` **跑完 handler 之后** |
| 拦下那一下 | 回 `isError` **结果**（工具失败是结果不是协议事件，见 `errors.py` 的 Why） |
| 记历史的界 | 拦下的**不进**历史（否则同一人类用户的"再来一张"/重复催促会跨轮累积指纹、在合法重试上误拦） |
| 拒信形状 | 说清 ＋ 三条出路（换工具/模型、实质改参、停下来问人）；**形状同一口径、文案自拟** |

## 四处**有意不同**（逐条 Why）

1. **指纹只做精确档**，不做族归一（视频生成 / 音频生成 / 读 / 任务 / 默认五支）。
   Why："容小改"（时长 3 秒一桶、提示词截 32 字符、
   read 只取路径忽略 offset）是为拦住"改一点点再来"；而本实现**没有标定数据**，把不同的调用
   并成一次（**误拦**）比漏拦贵得多——误拦挡的是正常干活，且这一档没有"人放行"的路。
   ⇒ 先精确档，等 shadow 数据再谈族归一。
   ★ 如实记录的代价：**微调参数即可绕过本闸**（"Do NOT retry with another small
   parameter tweak; …" 那句话对本实现**不成立**，所以文案里没采用它）。
2. **进程级一份历史，不按会话分桶**。完整形态按会话分桶，带桶数与空闲 TTL
   （`maxSessions = 200` / `idleTTLms = 30 分钟`）。
   机制前提：**2026-07-28 世代把协议层的会话移除了**（`specification/2026-07-28/changelog.md`
   的 `Remove protocol-level sessions and the Mcp-Session-Id header`）⇒ 服务端拿不到会话身份。
   ★ **但"一个进程就是一个客户端"不能当依据**：
   `basic/index.md` 的 Note *"an open connection, such as a STDIO process, is not
   a conversation or session … a server must not treat connection or process identity as a
   proxy for conversation or session continuity"*，同页的 **SHOULD**
   *"be prepared to handle requests associated with multiple tasks, threads, or conversations."*
   ⇒ 正确的说法是：**当前** `.mcp.json` 是"一件客户端拉起一个 stdio 子进程"（拓扑事实）
   ⇒ 进程级分桶**今天行为正确**；而规范的**期望形态**是一个进程服务多个会话 ——
   那是**该满足的形状**，不是"将来可能"。写成"重合"会让下一个读它的人以为这一格是安全的。
   ★ 记录两条：① 一个进程服务多个客户端时，这里必须重新分桶（`maxSessions`／
   TTL 那套就是为它准备的）；② ★ **规范推荐的"显式 handle"这条路，本文件不适用**——
   指纹账是**服务端的**安全策略，不是**客户端**要拿着的 handle，
   交出去反而给了绕闸的把手（`server/tools.md` 的 *Stateful Tools* 那节说的是"客户端要
   跨调用维系的业务状态"）。这一层"为什么不适用"必须写下来，否则下一个读规范的人会拿
   那一条 MUST 来判本文件违规。
3. **配置非法当场报错**，不做静默回落（`positiveInteger(value, fallback)`）。
   Why：`threshold` 大于窗口装得下的票数 ⇒ **永远拦不住**；静默回落的后果是
   "装了一道永远不开的闸，而没人知道"（工程规范第 7 条）。
4. **记账口径加宽一格：失败也记**（★ **本文件有意加宽**，完整形态那一格**不记**）。
   完整形态的**实际行为**：MCP 工具适配器在 `isError` 时抛错，
   而记账钩子排在工具执行
   **之后** ⇒ 工具失败时生成器中止、钩子触发不到 ⇒
   **失败「不」记账**。（同族的 `task` 工具路径相反：它先吞掉异常再触发 after
   ⇒ 那一条**失败也记** —— 那一格本就是分叉的。）
   Why 本实现要记两条：① 判据来路的 `anti-loop.md` 的 Trip rule 是**按调用次数**
   措辞的（`Trip rule: same fingerprint 3 times in any 5 tool calls -> next call is
   rejected.`）⇒ 加宽是**往契约文字上靠**，不是往原创上跑；② 本仓 `errors.py` 那条
   "失败是结果不是协议事件"的口径下，**所有**失败都变成 `isError` 结果 ⇒ 只记成功会让
   本实现几乎只剩"成功了还重复"那一种在射程内（同参重发命中缓存恰是那一种，见模块头实据）。

## 「防死循环」是协议层还是应用层？—— ★ **应用层策略**（协议不给机制，但**不是**没提）

依据在 `specification/2026-07-28/server/tools.md` 的 *Error Handling* 一节：协议把错误分两类，
本文件属第二类：*"**Tool Execution Errors** contain actionable feedback that language models
can use to self-correct and retry with adjusted parameters: … **Business logic errors**"*，
且 *"They are reported in tool results with `isError: true`"*。同篇
*Security Considerations* 的 **Servers MUST** 里另有一条 *"Rate limit tool invocations"*
——**也是服务端自己的策略**。两处都不带方法名、字段名或错误码 ⇒ **从机制上**，
协议没有规定"重复调用"该怎么办，它只是承认"服务端可以有业务规则，用 `isError` 回"。

★ **但"协议没为『重复调用』设任何东西"这句是错的**。
规范里**三处**直接谈"重复调用／跨请求状态"：

1. `specification/2026-07-28/schema.md` 的 `ToolAnnotations.idempotentHint`：
   *"If true, calling the tool repeatedly with the same arguments will have no additional
   effect on its environment."* —— **一枚以"同样的参数反复调用"为陈述对象的协议字段**。
   ★ 但同段自述 *"all properties in `ToolAnnotations` are **hints** … Clients
   should never make tool use decisions based on `ToolAnnotations`"* ⇒ 它**是提示不是机制**：
   "拦重复只能走应用层策略"这个**结论照样成立**，错的只是那个"任何"。
2. `basic/index.md`（**MUST**）：*"State that needs to span multiple requests (e.g.,
   long-running tasks, application-level handles) **MUST** be referenced by an explicit
   identifier the client passes on each request."* ⇒ 本文件持有的正是**跨请求状态**（进程内
   指纹账），落在这条 MUST 的射程里——"为什么不走规范推荐的显式 handle"写在上面「有意不同」
   第 2 条。
3. `client/sampling.md`（*Parallel Tool Use*）：*"MCP allows models to make multiple
   tool use requests in parallel (returning an array of `ToolUseContent`)."* ⇒ **"一回合并发
   几条"是规范承认的常态**，不是本实现拓扑里的怪形状（这一条直接决定模块末那个缺口的严重度）。

⇒ **本文件不引入任何协议面**（不加方法、不加字段、不动 `tools` 的 `list` 那张表、不碰 `initialize`
与 `server/discover`——后者由 SDK 自带默认处理器），**这一点 diff 可证**；它站在 SDK 已经
处理好的那一代之下，只吃 `registry.call` 已经拿到的 `(name, arguments)`。
★ 但**「不新增协议面」不等于「没有任何世代问题」**：上面第 2 条那条 **MUST** 是**方案层**的事，
本文件用"进程内隐式账"而不是规范推荐的"显式 handle"——那一格的理由与记录见上面「有意不同」
第 2 条。

## ★ 已知缺口：**同一回合并发发同一条** —— 本闸**时拦时不拦（竞态，不是硬边界）**

在真 stdio 子进程上跑了 **46 趟同回合突发**：**SDK 对 `tools` 的 `call` 是并发
派发的** —— 硬证是某趟**第 5 条被拦而第 3、4 条放行**（串行处理下不可能出现；回帧次序也核对
到乱序 `1,2,4,3,5` 等，且回帧时刻几乎同毫秒）。

Why 会漏：判据是"最近 N 条**已完成**调用里同指纹达 threshold"（`hits` 的口径）
⇒ 同一回合里那几条**都还没完成**，谁都不占票。**但这不是"一律拦不住"**：

| 形状 | 观测值（两个都要写，别只留一个） |
|---|---|
| **串行**（发一次 → 读回 → 再发，＝"agent 转圈"那个形状） | **每次都拦**：第 3 次被拦，第 4 次仍被拦 |
| **同回合突发**（一口气写完 N 帧） | 46 趟里 **15 趟（≈33%）** 拦下了其中一条或几条，其余放行 —— ★ **是竞态**；被拦的下标还会漂（第 3／4／5 条都出现过） |

★ 所以**不许**把这一格写成"并发一律拦不住"（那是把一次采样的结果当成不变量）；
对一个**会拦真活**的闸来说，**同一份输入时拦时不拦**比"一律不拦"更难排查。

- **在射程内的是"agent 转圈"**：发一次 → 看结果（失败/没达到预期）→ **用同一份参数再发**。
  这条路上每次调用都等到了结果，前两次都已记账 ⇒ 第 3 次必拦（真 stdio 用例钉着它）。
- **结果不定的是"一回合并发发三条"**：那是客户端并行工具调用的形状（规范承认的常态，
  见上 `client/sampling.md`）。对并发同指纹的处置，完整形态住在**确认通道**里
  （同指纹并发共用一张卡，只放一条）——那条通道本模块**不做**（`refuse` 档无 UI）。
  补法（**留待拍板，本模块不动**）：在 `check` 时先占一张"在飞票"、`record` 时转正，
  判据改成"已完成 ＋ 在飞"。
- ★ **连带后果（记录，本模块不改）**：被拦的那些调用**不是"重复"，是"同一回合并行发出"**，
  而拒信里那句 `was called with the same arguments {hits} times within the last {window}
  tool calls` 在那一格**说了假话**（说人"重复"，其实人"并行"）。修法属拍板项
  （与上面那条补法同源：判据里有了"在飞票"，文案就能说实话）。

## 挂在哪（本实现唯一能"执行前拦住"的点）

`ToolRegistry.call` 的次序：`查表 → 类型 → validate_arguments → _warn_unknown_argument_names
→ handler → 翻异常`——**handler 之前没有任何钩子**，所以只有这一个点能拦。
本文件插在"校验之后、handler 之前"；**记账插在 handler 跑完之后、返回之前**。两个性质由此成立：

1. **拦下 = 真没执行**（没花钱、没落盘）——这是跟"网关侧拦"的分水岭（那边请求已经到了）；
2. **票只算真跑过的**——被校验挡下的、被拦下的都不占票。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from collections import deque
from dataclasses import dataclass
from typing import Any, Final, Mapping, Sequence

from mcp_server.config import FALSY_TEXT_VALUES, TRUTHY_TEXT_VALUES
from mcp_server.text_norm import ascii_trim

logger = logging.getLogger(__name__)

# 两个数的缺省值：窗口 5 条、阈值 3 次。
DEFAULT_WINDOW: Final = 5
DEFAULT_THRESHOLD: Final = 3

# 历史长度上限 20。窗口每轮只看最近 `window` 条 ⇒ 留 `window` 条就够判，20 是给排障留的余量。
DEFAULT_MAX_HISTORY: Final = 20

# 指纹的十六进制长度 16（sha256 前 16 位）。
FINGERPRINT_HEX_CHARS: Final = 16

# 拒绝的码。
# 它进文案是有意的：agent 读码决策（本仓 `errors.py` 那条"code 必须在"的口径）。
LOOP_GUARD_BLOCK_CODE: Final = "LOOP_GUARD_BLOCK"

# 开关的环境变量名。前缀与本仓现有变量一致（`STARDUST_`，见 `config.py` 模块头那张表）。
LOOP_GUARD_ENV: Final = "STARDUST_LOOP_GUARD"


def _positive_int(value: int, *, name: str, minimum: int = 1) -> int:
    """收下一个不小于 `minimum` 的整数，否则**当场报错**（不静默回落，见模块头第 3 条）。"""
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} 必须是不小于 {minimum} 的整数，实读 {value!r}")
    return value


def _canonical_arguments(arguments: Mapping[str, Any]) -> str | None:
    """把入参归一成**同一份字节**（键序无关）；编不出来回 `None`。

    Why `sort_keys`：键序不同**语义就是同一次调用**（若按原样序列化，
    键序敏感 ⇒ 换个键序就绕过去了）。归一只会多拦住真重复，不会并掉不同的调用。

    Why 编不出来回 `None` 而不是抛：参数来自协议帧、本就该是 JSON ⇒ 走到这一支是
    **本模块自己的 bug**。此时**放行**（判不出指纹就动手拦 = 拿"保护"换"误拦"），
    但**记一条 error**（工程规范第 7 条：禁止静默失败）。
    """
    try:
        return json.dumps(
            dict(arguments),
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError, RecursionError):
        logger.error("loop guard could not serialize tool arguments", exc_info=True)
        return None


def fingerprint(tool: str, arguments: Mapping[str, Any]) -> str | None:
    """一次调用的指纹（短摘要，**不含参数正文**——它要进日志）。编不出来回 `None`。

    工具名**进哈希输入**（指纹按 `default|${tool}|${sha8(json)}` 拼）：
    不带它的话，两件工具参数恰好相同就会被并成同一次调用（**误拦**）。
    """
    canonical = _canonical_arguments(arguments)
    if canonical is None:
        return None
    digest = hashlib.sha256(f"{tool}|{canonical}".encode("utf-8")).hexdigest()
    return digest[:FINGERPRINT_HEX_CHARS]


@dataclass(frozen=True)
class LoopGuardBlock:
    """一次"拦下来"的裁决。

    **不是异常**：本模块口径是回 `isError` 结果（`errors.py` 的 Why），所以这条裁决跟
    `errors.py` 那几个 `describe()` 一样，自己会拼给 agent 看的那一句话。
    """

    tool: str
    fingerprint: str
    #: 本次是窗口里第几次同指纹（含本次）——与判定式里的 `hits + 1` 同义。
    hits: int
    window: int

    def describe(self) -> str:
        """给 agent 的那一段（形状：说清 ＋ 三条出路；文案自拟）。

        ★ 末尾那句 `Do NOT retry with another small parameter tweak; LoopGuard
        fingerprints ignore minor changes (…, read offset).` **未采用**——本模块是精确
        指纹，那句话对我们是假的（见模块头第 1 条）。
        """
        return (
            f'Blocked by the loop guard: "{self.tool}" was called with the same arguments '
            f"{self.hits} times within the last {self.window} tool calls, so this call was "
            "not executed. Repeating it will fail the same way. Choose one: change the "
            "arguments substantively, switch to a different tool or model, or stop and ask "
            f"the user (code: {LOOP_GUARD_BLOCK_CODE})"
        )


class LoopGuard:
    """进程内的调用指纹账（只做 `refuse` 档）。

    ## 一趟调用怎么走

    ```
    check(tool, args)  →  None           ⇒ 放行，去跑 handler
                       →  LoopGuardBlock ⇒ 拦下，**不进账**
    handler 跑完（成功或失败都算） →  record(tool, args)
    ```

    ## 并发口径

    `check` / `record` 都是**同步**方法、体内没有 `await` ⇒ 在单事件循环上不会被切开，
    记账不会半途交错。两条调用**在飞**时可能交错（B 的 check 看到 A 的 handler 还没跑完
    ⇒ A 还没记账），这是闸的既定处境：闸判的是"**已完成**的调用"。
    ★ 后果＝模块末那条**竞态**（同回合突发时拦时拦不住）——别把它读成"并发一律拦不住"。
    """

    def __init__(
        self,
        *,
        window: int = DEFAULT_WINDOW,
        threshold: int = DEFAULT_THRESHOLD,
        max_history: int = DEFAULT_MAX_HISTORY,
        enabled: bool = True,
    ) -> None:
        self._window = _positive_int(window, name="window")
        self._threshold = _positive_int(threshold, name="threshold")
        resolved_history = _positive_int(max_history, name="max_history")
        if not isinstance(enabled, bool):
            raise ValueError(f"enabled 必须是布尔，实读 {enabled!r}")

        # 窗口里最多装得下 `window` 张票 ⇒ 要拦住，"先攒够 threshold - 1 张"这件事必须装得下。
        # 装不下 = 这道闸**永远不开**，而那是最坏的一种：装了、没人知道它不开（工程规范第 7 条）。
        if self._threshold - 1 > self._window:
            raise ValueError(
                f"threshold 必须不大于 window + 1（否则永远拦不住）："
                f"threshold={self._threshold}, window={self._window}"
            )
        if resolved_history < self._window:
            raise ValueError(
                f"max_history 必须不小于 window（否则窗口读不满）："
                f"max_history={resolved_history}, window={self._window}"
            )

        self._enabled = enabled
        # `deque(maxlen=…)`：满了从**旧**那一头丢。
        self._history: deque[str] = deque(maxlen=resolved_history)

    @property
    def enabled(self) -> bool:
        """这道闸开没开（关掉时 `check` 恒放行、`record` 不记账）。"""
        return self._enabled

    def check(self, tool: str, arguments: Mapping[str, Any]) -> LoopGuardBlock | None:
        """这一次该不该拦。`None` = 放行。**不改变任何状态**（记账是 `record` 的事）。"""
        if not self._enabled:
            return None
        value = fingerprint(tool, arguments)
        if value is None:
            return None
        hits = sum(1 for seen in self._recent() if seen == value)
        if hits + 1 < self._threshold:  # 判定式：第 threshold 次才拦
            return None

        block = LoopGuardBlock(
            tool=tool, fingerprint=value, hits=hits + 1, window=self._window
        )
        # 拦下来这件事必须留痕（工程规范第 7 条）：指纹是短的、不含参数正文，可以进日志。
        logger.warning(
            "loop guard blocked %s: fingerprint %s hit %d of the last %d tool call(s)",
            tool,
            value,
            block.hits,
            self._window,
        )
        return block

    def record(self, tool: str, arguments: Mapping[str, Any]) -> None:
        """记一笔**真跑过**的调用。"""
        if not self._enabled:
            return
        value = fingerprint(tool, arguments)
        if value is not None:
            self._history.append(value)

    def reset(self) -> None:
        """清空历史（本模块用在"将来谁认出回合边界"上）。"""
        self._history.clear()

    def history_size(self) -> int:
        """当前记了多少笔（排障与用例观测用；它不是判据）。"""
        return len(self._history)

    def _recent(self) -> Sequence[str]:
        """窗口内的记账（最近 `window` 条）。"""
        return list(self._history)[-self._window :]

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "LoopGuard":
        """读 `STARDUST_LOOP_GUARD`（**缺省开**）。

        值走本仓现有的真假词表（`config.py` 的 `TRUTHY_TEXT_VALUES` / `FALSY_TEXT_VALUES`），
        不另立一套；**不认识的值当场报错**，口径与 `config.py::_read_trust_env` 相同
        （`STARDUST_LOOP_GUARD=offf` 静默当成"开" = 运营以为关掉了、闸还开着）。

        Why 要有这个出口：这是一道**会拦真活**的闸。真误拦那一天，运营不该只能改代码。
        本仓开关只分开/关（真假词表），不另立 mode 档位。
        """
        source = os.environ if env is None else env
        raw = source.get(LOOP_GUARD_ENV)
        if raw is None:
            return cls()
        lowered = ascii_trim(raw).lower()
        if lowered == "":
            return cls()
        if lowered in FALSY_TEXT_VALUES:
            return cls(enabled=False)
        if lowered in TRUTHY_TEXT_VALUES:
            return cls()
        raise ValueError(
            f"{LOOP_GUARD_ENV} 只认 {sorted(TRUTHY_TEXT_VALUES | FALSY_TEXT_VALUES)}，"
            f"实读 {raw!r}"
        )


__all__ = [
    "DEFAULT_MAX_HISTORY",
    "DEFAULT_THRESHOLD",
    "DEFAULT_WINDOW",
    "FINGERPRINT_HEX_CHARS",
    "LOOP_GUARD_BLOCK_CODE",
    "LOOP_GUARD_ENV",
    "LoopGuard",
    "LoopGuardBlock",
    "fingerprint",
]
