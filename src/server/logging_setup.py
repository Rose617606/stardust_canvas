r"""日志落盘基座（链A·可观测性第一笔）。

## 这一件补的是什么

在这之前，全仓 143 个 `getLogger` 只有一条出口：`server/entry.py::_configure_logging`
把 root 接到 **stderr**，启动器 `启动工作台.bat` 再把 stdout/stderr 重定向进
`%TEMP%\canvas-workbench\backend.log`（**每次启动清空**）。于是"昨天那一次怎么崩的"
在盘上永远找不到——那是"重定向接住"，不是日志系统。

本文件把出口补到**磁盘**：位置可配、按天轮转、写盘脱敏、**不占事件循环**。
后续三笔（追踪号 → 崩溃判定 → 诊断包）都挂在件上，所以它独立成模块，入口只留一跳。

## 两条出口

| 出口 | 去向 | 性质 |
|---|---|---|
| stderr | 现行为＋一格 `[req:<号>]`（链E·第二笔；保持现行为，只**多**这一格） | 同步——启动期崩溃、bat 重定向都还看得见它 |
| 文件 | `<log_dir>/backend.log`（按天轮转、留 14 天） | **经队列**：发出线程只入队，落盘在监听线程 |

`<log_dir>`：env `STARDUST_LOG_DIR` > `%APPDATA%\Stardust\logs`（与既有客户端同构）>
`~/.stardust/logs`（拿不到 `%APPDATA%` 时）。**不落安装目录**——代码目录可能锁写权限
（Release It! 判据），写在那儿＝换台机器日志系统自己先崩。

## 追踪号：每条记录上那一格（链E·第二笔）

`RequestIdFilter` 把"这一次请求的号"填进每一行（格式里那一格 `[req:…]`）：

* **号放在哪儿**——`REQUEST_ID_VAR`（上下文变量）。由请求入口那一侧
  （`server/request_trace.py`）设、`finally` 复位；本模块只**读**，没有请求上下文时填 `-`
  （启动期、后台线程、uvicorn 自己的行都属于这一支）。
* **为什么是上下文变量**——日志调用散在 143 处 `getLogger`，唯一"不改调用点就把号带到每一行"
  的载体。固定格式位 ＋ handler 上的 filter 是**最小改动面**：调用点无需改动。
* **为什么这一格必须有值**——`%(request_id)s` 是**硬格式位**：记录上没有这个属性时
  `Formatter` 当场抛 `ValueError`（整条日志丢失 ＋ 一条 stderr 噪音）。所以 filter 永远填。
* **一条容易踩的坑（写在明面上）**：文件链的 **target handler 跑在监听线程上**
  （`QueueListener.handle` → `Handler.handle` → 它自己的 filter），而监听线程里**没有**
  请求上下文。filter 若"无条件覆盖"，就会把**发出线程**里已经捕获好的号当场改写成 `-`
  ——整条文件链的号全丢。⇒ 判据＝**记录上已经有号就不再动它**（同一个"已做过"的语义，
  与 `RedactionFilter` 的 `_stardust_redacted` 同族）。`tests/server/test_request_trace.py`
  有一条专门咬它（文件里那一行的号）。

## 为什么文件侧非得过队列（工程规范第 1 条）

同步文件 handler 的 `emit` 就发生在**调 logger 的那个线程**上：应用日志多在 async 路径上
打，而 Python 侧阻塞调用占住的是**全站唯一的事件循环**（同第 1 条的 A-1：一次批量写盘曾冻结
全部请求）。`QueueHandler` 只做 `put_nowait`（不阻塞、不碰盘），轮转与 flush 落在
`QueueListener` 的监听线程上。

**边界（记录在案，不藏）**：队列无上限（stdlib 默认）——盘极慢时记录会在内存里堆。
兜底是标准库自己的行为，不是本模块引入的；要限流得再加"丢弃策略"，那是另一笔。

## 脱敏：与落盘同一笔做（不许先后）

账 568 触发器②：曾有实例真漏过 LLM token（日志被上传＝密钥外泄）。`RedactionFilter`
**同时挂在 stderr 与文件两条链上**——bat 把 stderr 也接进文件，哪一条都可能是"被上传的
那一份"。密钥在**入队之前**就被换掉（filter 在发出线程跑），队列里躺着的是已脱敏的记录。

## 一处与 stdlib 不同的地方（有意，写在明面上）

`QueueHandler.prepare` 的标准实现会在**发出线程**里把记录 format 成一行文本，并**丢掉
`exc_info`**（异常栈不进文件）。本文件用 `_ThreadHandoffQueueHandler` 只做浅拷贝：栈留着，
格式化留给监听线程——"落盘要有栈"正是本文件存在的意义，而格式化也不该占事件循环。

## 装不上的时候（禁静默）

- 目录建不出来 / 文件打不开：**留一条 warn**，退成"只 stderr"（`current_log_file()`
  回 `None`）——日志系统自身出错不许把启动打崩，也不许一声不吭。
- ★ **root 已经被别处配过**（`logging.basicConfig` 在那种情形下是**静默 no-op**）：那意味着
  这个进程里**已经有人占了日志出口**（pytest 自己、或将来某个嵌入式运行环境）。本模块只补挂
  stderr 一条、**不碰 root 的级别**（级别是别人的决定）；**文件链只在显式点名了
  `STARDUST_LOG_DIR` 时才建**（用户点名的落点＝明确的意图，照办），否则**不建**——判据是
  "**没人点名落点、又已经有人占了 root ⇒ 落点归那个人**"，不然测试期日志会把用户真
  `%APPDATA%\Stardust\logs` 灌满（本文件第一版就是这么干的：核对一轮 `tests/server/` 往真日志里
  写了 33 KB 测试噪音）。不建的那一支**留一条 warn**（不静默），生产不受影响：`main()`
  第一件事就是配日志，那时 root 还空着。
- 写盘本身失败（盘满、文件被占）：`FileHandler.emit` 自己吞成 `handleError` 打到
  stderr（`logging.raiseExceptions` 默认真）——不是本模块吞的，也不静默。
"""

from __future__ import annotations

import contextvars
import copy
import logging
import logging.handlers
import os
import queue
import re
import sys
import threading
from pathlib import Path
from typing import Final

from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)

# ── 位置（可配）────────────────────────────────────────────────────────

# 落点 env。优先于下面那条缺省路径（部署机把日志放到数据盘时用得上）。
LOG_DIR_ENV: Final = "STARDUST_LOG_DIR"
# `%APPDATA%` 这个 env 名（Windows；拿不到就退家目录）。
APPDATA_ENV: Final = "APPDATA"
# 缺省落点 = `%APPDATA%\<应用名>\logs`，与既有客户端同构（应用名即 `APP_DIR_NAME`）。
APP_DIR_NAME: Final = "Stardust"
LOGS_DIR_NAME: Final = "logs"
# 拿不到 `%APPDATA%` 时的退路（POSIX / 精简环境）：`~/.stardust/logs`。
FALLBACK_HOME_DIR_NAME: Final = ".stardust"
LOG_FILE_NAME: Final = "backend.log"

# ── 轮转 ──────────────────────────────────────────────────────────────
#
# 按天切、留 14 天：一天的日志能独立成文件，"上周三那次"不用在一份大文件里翻。
LOG_ROTATION_WHEN: Final = "midnight"
LOG_ROTATION_BACKUP_COUNT: Final = 14
LOG_FILE_ENCODING: Final = "utf-8"

# ── 级别与格式（`entry.py` 原来那一格 ＋ 链E·第二笔多出来的一格 `[req:…]`）──
LOG_LEVEL_ENV: Final = "STARDUST_LOG_LEVEL"
DEFAULT_LOG_LEVEL: Final = "INFO"
# ★ 链E·第二笔加的那一格：`[req:<号>]`。**贴名字前缀**是为了与 `[uid:…]` 一类 id
# 区分——一行里不带名字，日后跟 sessionId／cloudTask 一类的 id 混在一起就认不出来。
REQUEST_ID_LOG_PREFIX: Final = "req:"
LOG_FORMAT: Final = (
    "%(asctime)s %(levelname)s ["
    + REQUEST_ID_LOG_PREFIX
    + "%(request_id)s] %(name)s: %(message)s"
)

# ── 追踪号：低层那一半（上下文变量与过滤器；发号那一侧在 `server/request_trace.py`）──

# 没有请求上下文时的占位（启动期、后台线程、uvicorn 自己的行、协议层写的 access 行都是它）。
NO_REQUEST_ID: Final = "-"
# 当前请求的号——**跨调用栈的唯一载体**（设号在 `server/request_trace.py` 的中间件里）。
# Why 缺省给在这里：`.get()` 因此永不抛，`%(request_id)s` 那一格永远有值可填。
REQUEST_ID_VAR: Final = contextvars.ContextVar("stardust_request_id", default=NO_REQUEST_ID)

# ── 脱敏 ──────────────────────────────────────────────────────────────

REDACTED: Final = "***"

# 值的形状：带引号的**整段**吞掉（`key="a b"` 只吃到 `"a` 就等于漏了后半截），
# 退化成"一个非空白串"（`\S+`）只在裸值时才用。
_SECRET_VALUE = r"""(?:"[^"]*"|'[^']*'|\S+)"""

# ① `sk-` 开头的密钥（本仓 LLM 通道那种形状）。
_SECRET_SK = re.compile(r"sk-[A-Za-z0-9_-]{8,}")
# ② 认证头：`Bearer <token>`（`\S+` 吃到空白为止）。
_SECRET_BEARER = re.compile(r"(?i)\bBearer\s+\S+")
# ③ 键名后跟 `=` / `:` / 空格 的值：**键名保留**（排障要知道是哪个字段漏了），值换掉。
_SECRET_KEYED = re.compile(
    rf"(?i)\b(api[_-]?key|token|secret)\b(\s*[=:]\s*|\s+){_SECRET_VALUE}"
)
# ④ URL 查询串里的 `key=` 一族（含 `api_key=` / `access_token=` 这类带前缀的写法）。
_SECRET_QUERY = re.compile(
    r"(?i)([?&](?:key|api[_-]?key|access[_-]?key|token|access[_-]?token|secret)=)[^&\s]+"
)

# 次序＝应用次序；每条只动"值"那一半，键名与分隔符原样留下。
_REDACTION_RULES: Final = (
    (_SECRET_SK, f"sk-{REDACTED}"),
    (_SECRET_BEARER, f"Bearer {REDACTED}"),
    (_SECRET_KEYED, rf"\1\2{REDACTED}"),
    (_SECRET_QUERY, rf"\1{REDACTED}"),
)

# 记录上那面小旗：一条记录会过两个 handler，第二遍不必再扫（也是"已脱敏"的证据）。
_REDACTED_FLAG: Final = "_stardust_redacted"
# 记录上那一格号（`RequestIdFilter` 写、`LOG_FORMAT` 里的 `%(request_id)s` 读）。
# **抽成常量**的理由与上面那条旗同族：名字出现在两处（写的一侧、判"已填过"的一侧），
# 分开写字面量迟早漂。
_REQUEST_ID_ATTR: Final = "request_id"
# handler 上的标记：`configure_logging` 靠它认"这条链是不是我挂的"（重复调用不叠）。
_STDERR_HANDLER_MARKER: Final = "_stardust_stderr_log_handler"
_FILE_HANDLER_MARKER: Final = "_stardust_file_log_handler"

# root 已被别处配过、又没人点名落点时的 warn（`basicConfig` 在那种情形下什么都不做、
# 也不说一句话）。要说清"为什么没建"与"想建怎么办"。
ROOT_TAKEN_MESSAGE: Final = (
    "[logging] root already carries %d handler(s) installed elsewhere (level %s), so "
    "logging.basicConfig is a no-op: this module attached its stderr handler by hand, left "
    "root's level alone, and skipped file logging -- set "
    + LOG_DIR_ENV
    + " to name a log directory if you want files anyway (the gateway's main() does not land "
    "here; pytest and embedded hosts do)"
)
# 落盘位置一行（开机打一次）——出问题时"日志在哪"不用猜。
LOG_FILE_MESSAGE: Final = "[logging] log file: %s"
# 文件侧起不来的 warn（消息里带底层错误）。
FILE_LOGGING_OFF_MESSAGE: Final = "[logging] file logging is off: %s"
# 建不出目录的 warn。
LOG_DIR_FAILED_MESSAGE: Final = "[logging] cannot create the log directory %s: %s"
# 脱敏自身出错（参数与模板对不上）时的 warn。
REDACTION_SKIPPED_MESSAGE: Final = "[logging] redaction skipped: %s"


def redact(text: str) -> str:
    """把一段文本里像密钥的东西换成 `***`。

    **幂等**：扫过一遍的文本再扫不变（一条记录会过两个 handler，各自都会走一次；
    用例也用它验"脱敏两遍不叠加星号"）。
    """
    cleaned = text
    for pattern, replacement in _REDACTION_RULES:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


class RedactionFilter(logging.Filter):
    """落盘与上屏**同一份脱敏**（两条链各挂一个）。

    ## 为什么挂在 handler 上，而不是挂在 logger 上

    `logging` 的父 logger 上的 filter 对**子 logger 发出来的记录不生效**——
    `Logger.callHandlers` 只查"记录经过的每一层 handler 自己的 filter"，却不会去跑父
    logger 的 filter。所以"无论如何都要过一遍"只能靠挂在 handler 上。

    ## 为什么扫的是合并后的整句

    密钥可能一半在模板、一半在参数里（`logger.info("key=%s", secret)`）：只扫 `record.msg`
    会漏掉参数那一半。合并后整句扫一遍，再把 `args` 清掉——模板与参数已经合并进 `msg`，
    留着会让 Formatter 二次插值（`%` 当场炸）。`exc_info` 不动：栈是排障要的，它不在
    "值"的位置上。

    ## 出错了怎么办

    参数与模板对不上（`logger.info("%d", "x")`）会让 `getMessage()` 抛——那本来该由
    Formatter 自己吞掉；这里提前一步碰它，就得自己兜：**放行原样记录** + 一条 warn
    （规矩 #7：不许静默，也不许让日志调用变成业务异常）。
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, _REDACTED_FLAG, False):
            return True  # 这一条已经扫过了（另一条链扫的），不必再扫
        try:
            cleaned = redact(record.getMessage())
        except Exception as error:  # noqa: BLE001 —— 脱敏失败不许连累业务调用
            logging.getLogger(__name__).warning(REDACTION_SKIPPED_MESSAGE, error)
            return True
        record.msg = cleaned
        record.args = None
        setattr(record, _REDACTED_FLAG, True)
        return True


class RequestIdFilter(logging.Filter):
    """把"当前请求的号"填进每一条记录（两条链各挂一个）。

    ## 三个判据（各自都有理由，别精简掉）

    1. **挂在 handler 上，不挂在 logger 上**——与 `RedactionFilter` 同一条理由：
       `Logger.callHandlers` 只跑"记录经过的每一个 handler 自己的 filter"，父 logger 上的
       filter 对子 logger 的记录不生效。
    2. **缺省填 `-`**——`%(request_id)s` 是硬格式位，记录上没有这个属性时 `Formatter` 当场抛
       `ValueError`。启动期、后台线程、uvicorn 自己的行都没有请求上下文，它们照样要能写出去。
    3. **★ 已有号就不覆盖**（`hasattr` 那一句）——文件链的 target handler 跑在**监听线程**上：
       `QueueListener.handle` → `Handler.handle` → 它自己的 filter，而监听线程里没有请求上下文。
       无条件覆盖会把发出线程捕获好的号当场改写成 `-`（整条文件链的号全丢）。这条不是洁癖，
       是**队列交接**这个结构决定的；`tests/server/test_request_trace.py` 有专门一条咬它。
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if not hasattr(record, _REQUEST_ID_ATTR):
            setattr(record, _REQUEST_ID_ATTR, REQUEST_ID_VAR.get())
        return True


class _ThreadHandoffQueueHandler(logging.handlers.QueueHandler):
    """把记录交给监听线程的入口 handler（**只拷不改**，见模块 docstring 那一节）。

    与 stdlib 的区别就一处：`prepare` 不预先格式化、也不丢 `exc_info`。代价是格式化
    落在监听线程上（正是我们要的），收益是**异常栈进得了文件**。
    """

    def prepare(self, record: logging.LogRecord) -> logging.LogRecord:
        # 浅拷贝：格式化会在记录上写 `message` / `exc_text` 一类的栏位，别让监听线程
        # 和 stderr 那条链（可能还在同一时刻 format 同一个对象）互相踩。
        return copy.copy(record)


# 进程级那一条文件链（本仓没有 DI 容器，一进程一份；与 `entry.py` 的 `_subscription`
# 同一种绑定）。`_file_target` 只有两个用途：`current_log_file()` 与收尾时关文件。
#
# Why 是**可重入**锁：`configure_logging` 持它挑/建 handler，而 `_build_file_handler`
# 里面还要拿同一把锁换监听线程——普通 `Lock` 在那里当场自锁（核对：整条用例挂死）。
_state_lock = threading.RLock()
_file_listener: logging.handlers.QueueListener | None = None
_file_target: logging.handlers.TimedRotatingFileHandler | None = None


def _read_env_text(name: str) -> str:
    """读一个文本型 env（走 `trim_text`：与 `entry.py` 的读法一致）。"""
    return trim_text(os.environ.get(name) or "")


def resolve_log_dir() -> Path:
    """日志目录（**顺带把目录建出来**）：env > `%APPDATA%\\Stardust\\logs` > `~/.stardust/logs`。

    Why 建不出来只 warn 不抛：日志系统是"基础设施"，它自己出错不该让网关起不来
    （但也不许静默——调用方据此把它降级成"只 stderr"）。
    """
    log_dir = _preferred_log_dir()
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        logger.warning(LOG_DIR_FAILED_MESSAGE, log_dir, error)
    return log_dir


def _preferred_log_dir() -> Path:
    """挑一个落点（不建目录、不校验可写性——那是 `resolve_log_dir` 的事）。"""
    configured = _read_env_text(LOG_DIR_ENV)
    if configured:
        return Path(configured)
    appdata = _read_env_text(APPDATA_ENV)
    if appdata:
        return Path(appdata) / APP_DIR_NAME / LOGS_DIR_NAME
    # 拿不到 `%APPDATA%`（POSIX / 精简环境）：退家目录，**仍然不落安装目录**。
    return Path.home() / FALLBACK_HOME_DIR_NAME / LOGS_DIR_NAME


def resolve_log_level() -> int:
    """读 `STARDUST_LOG_LEVEL`（缺省 INFO）；拼错的**留痕**再退缺省。

    语义与 `entry.py` 那一格一致（级别名大小写不敏感、非法值退 INFO 并 warn）。
    """
    level_name = _read_env_text(LOG_LEVEL_ENV).upper() or DEFAULT_LOG_LEVEL
    level = getattr(logging, level_name, None)
    if not isinstance(level, int):
        # 拼错的级别不该让服务起不来，但也不许静默——说一句再退回缺省。
        logger.warning(
            "unknown %s=%r; falling back to %s", LOG_LEVEL_ENV, level_name, DEFAULT_LOG_LEVEL
        )
        return logging.INFO
    return level


def _installed_handler(marker: str) -> logging.Handler | None:
    """root 上那个带 `marker` 标记的 handler（没有就是 `None`）——幂等靠它。"""
    for handler in logging.getLogger().handlers:
        if getattr(handler, marker, False):
            return handler
    return None


def _build_stderr_handler(level: int) -> logging.Handler:
    """stderr 那条链：构造参数与现行为一致（`stream` 显式给，不靠 basicConfig 的缺省）。"""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    handler.addFilter(RedactionFilter())
    handler.addFilter(RequestIdFilter())
    handler.setLevel(level)
    setattr(handler, _STDERR_HANDLER_MARKER, True)
    return handler


def _build_file_handler(level: int) -> logging.Handler | None:
    """文件那条链：`QueueHandler`（挂 root）→ 队列 → `TimedRotatingFileHandler`（监听线程）。

    起不来（目录没了、文件打不开、盘满在打开那一刻就报）时返回 `None` 并留痕——
    调用方退成"只 stderr"，不许把启动打崩。
    """
    global _file_listener, _file_target

    log_dir = resolve_log_dir()
    log_path = log_dir / LOG_FILE_NAME
    try:
        # `delay` 保持缺省（False）：**在这里就把文件打开**，写不进去要在启动期喊出来，
        # 而不是等到半夜第一条日志才发现（"boot 要么证明能写，要么当场说不"）。
        target = logging.handlers.TimedRotatingFileHandler(
            log_path,
            when=LOG_ROTATION_WHEN,
            backupCount=LOG_ROTATION_BACKUP_COUNT,
            encoding=LOG_FILE_ENCODING,
        )
    except OSError as error:
        logger.warning(FILE_LOGGING_OFF_MESSAGE, error)
        return None
    target.setFormatter(logging.Formatter(LOG_FORMAT))
    target.addFilter(RedactionFilter())
    # 监听线程那一侧的过滤器：它**不会**改掉已经在记录上的号（`RequestIdFilter` 的判据 3）
    # ——这一句今天是纵深防御，不是那格号真正的来路。
    target.addFilter(RequestIdFilter())
    target.setLevel(level)

    log_queue: queue.SimpleQueue[logging.LogRecord] = queue.SimpleQueue()
    handler = _ThreadHandoffQueueHandler(log_queue)
    # ★ 脱敏在**发出线程**上先做一遍：队列里躺着的是已脱敏的记录，密钥不过线程边界。
    handler.addFilter(RedactionFilter())
    # ★ 号也在**发出线程**上捕获（队列里躺着的那一份已经带着号 → 监听线程格式化时直接可用）。
    handler.addFilter(RequestIdFilter())
    handler.setLevel(level)
    setattr(handler, _FILE_HANDLER_MARKER, True)

    listener = logging.handlers.QueueListener(
        log_queue,
        target,
        # 监听线程里也认 handler 自己的级别（缺省是"不认"）。
        respect_handler_level=True,
    )
    listener.start()
    with _state_lock:
        _stop_listener_locked()
        _file_listener = listener
        _file_target = target
    return handler


def _stop_listener_locked() -> None:
    """停掉手上这条文件链（幂等；调用方已持 `_state_lock`）。"""
    global _file_listener, _file_target
    listener, _file_listener = _file_listener, None
    target, _file_target = _file_target, None
    if listener is not None:
        # `QueueListener.stop()`＝先入哨兵再 join ⇒ **队列里已经入队的记录会先写完**再收线程
        # （这就是"退出前那几条不丢"的那一格）。
        listener.stop()
    if target is not None:
        target.close()


def configure_logging() -> None:
    """把应用日志接到 stderr（现行为）**并落盘**——`entry.main()` 的第一件事。

    **幂等**：同一条链只建一次（重复调用会多一条 stderr handler、多一个监听线程，
    同一条日志写两遍）。装不上文件侧就只装 stderr（见 `_build_file_handler`）。

    ## 装哪几条、谁说了算

    * **root 还空着**（＝生产形状：`main()` 第一件事就是这一跳）：走
      `logging.basicConfig(handlers=[stderr, 文件队列], level=…)`——它一次把两条链与级别
      都装上，再加一句"确保挂上"兜住它可能不装的那一格（见下）。
    * **root 已经被别处配过**：`basicConfig` 在那种情形下是**静默 no-op**（不抛、也不说
      一句话）⇒ 本函数**补挂 stderr 一条**、**不碰 root 的级别**，并留一条 warn。
      **文件链在那一支里只在显式点名了 `STARDUST_LOG_DIR` 时才建**（用户点名落点＝明确意图，
      照办），否则不建：判据是"**没人点名落点、又已经有人占了 root ⇒ 落点归那个人**"
      （pytest 与嵌入式调用方都落在这一支；生产不落——`main()` 第一件事就是配日志）。
      核对：不清这条判据跑一轮 `tests/server/`，真日志被灌 33 KB 测试噪音。
    * 两条路都不许静默（规矩 #7）。

    Why 值这一跳：级别、位置、轮转、脱敏、非阻塞全在本模块里，入口只负责"第一件事就调它"。
    """
    level = resolve_log_level()
    root = logging.getLogger()
    root_had_handlers = bool(root.handlers)
    log_dir_named = bool(_read_env_text(LOG_DIR_ENV))

    handlers: list[logging.Handler] = []
    with _state_lock:
        stderr_handler = _installed_handler(_STDERR_HANDLER_MARKER)
        if stderr_handler is None:
            stderr_handler = _build_stderr_handler(level)
        handlers.append(stderr_handler)
        file_handler = _installed_handler(_FILE_HANDLER_MARKER)
        if file_handler is None and (not root_had_handlers or log_dir_named):
            file_handler = _build_file_handler(level)
        if file_handler is not None:
            handlers.append(file_handler)

    logging.basicConfig(handlers=handlers, level=level)
    # `basicConfig` 只在 root **空**的时候装；root 非空它就是静默 no-op ⇒ 这里自己补挂
    # （不许把"配好了"押在一个会静默不做事的 API 上）。
    foreign_handlers = len(root.handlers)
    for handler in handlers:
        # 级别每次重配都跟着 env 走（复用那条链也一样）；handler 不 `setLevel` 就会停在
        # 第一次那个值上，`STARDUST_LOG_LEVEL` 后来的改动就成了摆设。
        handler.setLevel(level)
        if handler not in root.handlers:
            root.addHandler(handler)
    if not root_had_handlers:
        # 标准路径（root 空）：级别归 basicConfig 设；这里只兜"它没装"的那一格。
        if root.level != level:
            root.setLevel(level)
    elif file_handler is None:
        logger.warning(ROOT_TAKEN_MESSAGE, foreign_handlers, logging.getLevelName(root.level))

    log_file = current_log_file()
    if log_file is not None:
        logger.info(LOG_FILE_MESSAGE, log_file)


def current_log_file() -> Path | None:
    """这条链现在写哪个文件（文件侧没起来就是 `None`）——给开机那行"日志落哪儿"。"""
    target = _file_target
    if target is None:
        return None
    return Path(target.baseFilename)


def shutdown_logging() -> None:
    """停监听（先把队列排空）、摘掉本模块挂上的 handler（幂等）。

    与 `configure_logging` 成对：退出路径与用例收尾各用一次。**先排空再收线程**是
    `QueueListener.stop()` 自己的语义（哨兵排在已入队记录之后），所以最后几条日志照样落盘。
    """
    root = logging.getLogger()
    with _state_lock:
        _stop_listener_locked()
    for handler in list(root.handlers):
        if getattr(handler, _STDERR_HANDLER_MARKER, False) or getattr(
            handler, _FILE_HANDLER_MARKER, False
        ):
            root.removeHandler(handler)
            handler.close()


__all__ = [
    "APP_DIR_NAME",
    "DEFAULT_LOG_LEVEL",
    "LOG_DIR_ENV",
    "LOG_FILE_ENCODING",
    "LOG_FILE_NAME",
    "LOG_FORMAT",
    "LOG_LEVEL_ENV",
    "LOGS_DIR_NAME",
    "LOG_ROTATION_BACKUP_COUNT",
    "LOG_ROTATION_WHEN",
    "NO_REQUEST_ID",
    "REDACTED",
    "REQUEST_ID_LOG_PREFIX",
    "REQUEST_ID_VAR",
    "RedactionFilter",
    "RequestIdFilter",
    "configure_logging",
    "current_log_file",
    "redact",
    "resolve_log_dir",
    "resolve_log_level",
    "shutdown_logging",
]
