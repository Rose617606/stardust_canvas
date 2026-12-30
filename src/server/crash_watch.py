r"""崩溃判定与上次运行留痕（链E·可观测性第四笔，A1 的后半）。

## 本文件补的是什么

可观测性四件套的最后一格：**"上次是不是崩溃了"**。链A 把日志落到盘上、链E·第二笔给每行
带上请求号、第三笔把它们打成诊断包；但"昨天那一次是怎么没的"在盘上仍然只有两个答案——
"日志断在半句话"或"什么都没有"。本文件把它变成一条**可判定的记录**：

    本次运行开始     → 落一份"运行中"状态（`run-state.json`）
    本次正常运行收尾 → 在同一份状态上落"干净退出"标记
    下次启动         → 读那份状态：**没有"干净退出"而又有过运行记录** ⇒ 上次是崩溃
                       ⇒ 写一条崩溃记录（`crash-<时间戳>.json`）＋日志里一行 error

## 判据为什么成立（`finally` 就是"正常退出"的定义）

只有控制流走到生产入口 `entry.main` 的 `finally`（`dispose_workspace_watcher()` →
`shutdown_workspace()` → 本文件的 `mark_clean_exit()` → `shutdown_logging()`）才算"干净"。
`taskkill /F`、`os._exit`、断电都不会走 `finally` ⇒ 状态文件里那份**没有** `endedAt` 的记录
留在盘上 ⇒ 天然判为崩溃。**反过来也成立**：能在下一轮启动时读到那份状态，说明"运行中"那一笔
落盘成功（那是启动早期的事）⇒ 崩溃的**起点**是准的；而**终点**在被杀的那条路上本来就无从
观测——记录里如实写 `null`，**不编**。

## 两个文件（都落在 `<日志目录>` 下；都不装用户内容）

| 文件 | 谁写 | 内容 |
|---|---|---|
| `run-state.json` | `mark_run_started` / `mark_clean_exit` | `startedAt` / `endedAt` / `pid` / `appVersion` / `pythonVersion` |
| `crash-YYYYMMDD-HHMMSS.json`（UTC） | `detect_previous_crash` | **白名单七格**：`detectedAt` / `lastRunStartedAt` / `lastRunEndedAt` / `pid` / `appVersion` / `pythonVersion` / `reason` |

白名单＝本文件的安全边界（与 `diagnostics.py` 同一条规矩）：崩溃记录**只装"哪次进程、
什么版本、什么时候"**这些机器事实，**不装**工作区路径、素材名、日志正文，也不装任何环境变量
（`tests/server/test_crash_watch.py` 有一条按字节扫它）。它会被诊断包原样收走
（`diagnostics.py` 的 `crashes/` 成员）⇒ 装进去的每一样都可能离开这台机器。

## 保留策略（D-09）

`crash-*.json` **按 mtime 只留最新 `CRASH_FILE_KEEP_LIMIT`（20）份**：每次判定写成功
之后调 `prune_old_crash_records` 清旧的（**先落新、再清旧**）。形态照诊断包的
`prune_old_bundles`：只碰直接子项里**本文件产物形状**的普通文件（严格文件名正则，
目录/别的名字一律不动），删不掉只 warn、绝不抛。

Why 要轮转：审计日一天 75 份、累计 89 份——没有上限的证据目录会自己变成故障源
（遍历变慢、诊断包越打越大）；而 20 份足够覆盖若干天的排障窗口。

## 写要原子（临时文件 ＋ `os.replace`）

`run-state.json` 是**下一轮启动读的那一份**：半截写（写到一半被杀／断电）会变成"状态文件坏了"
⇒ 下一轮按"没有运行记录"处理 ⇒ 正好把一次真崩溃咽掉。所以写路径一律
"临时文件 → `fsync` → `os.replace`"（同目录内替换在 Windows／POSIX 都是原子的），
临时文件带 `.tmp` 后缀、**任何路径退出都要清掉**（用例里"目录里不许留 `*.tmp`"咬的就是它）。

## 次序承重：**先判后标**

`detect_previous_crash(dir)` 必须在 `mark_run_started(dir)` **之前**调（`entry.main` 里就是这个
次序）：反过来的话，新一次运行的状态先盖掉上一次那份证据——崩溃再也判不出来。

## 本文件**永不抛**（观测面不许反过来当故障源）

三个公开函数里任何一步失败（目录建不出来、盘满、状态文件坏档）都只落一条 warn／error
（规矩 #7：不许静默），**一律不抛**——它们跑在启动早期与退出收尾两条路上，那两条路上的异常
会把服务变成"起不来"或"退不掉"，而本文件只是"记事实"的。`entry.main` 因此不带 try 直接调它们。

## 事件循环（工程规范第 1 条）

本文件三个公开函数都是**同步文件 I/O**，且都定为**不在事件循环上跑**：`entry.main` 是同步入口，
启动两跳在 `uvicorn.run(...)` 之前（那时还没有 loop），收尾那一跳在它返回之后（loop 已关）。
⇒ 不需要 `to_thread`。将来若有 async 调用方（路由／后台协程），**那一侧**要自己
`asyncio.to_thread` 包着调。

## 不做（记录，留口）

* **前端／浏览器崩溃**（WebView2／React 那一侧）：那是另一条进程，本文件只看自己。
* **Electron 壳崩溃**：壳还不存在（打包探路那一笔才有），等它落地再定。
* **崩溃上报出网**（自动上报）：本机留痕是这一笔；"往外发"是隐私决定，不在这里抢。
* **崩溃弹窗 UI**：同上，产品决定。

## 记录在案的边界（工程规范第 4 条：记录必须带出口）

* **一进程一日志目录**：两个网关进程盯同一个 `<日志目录>` 会互相盖状态（本仓遵守
  "一进程一工作区"这一部署约束）。**出口**＝托盘／多实例那一笔落地时把 `run-state.json`
  改成按 pid 分文件——文件名收在一个常量上，改一处即可。
* **拒启也算"没干净退出"**：索引库拒启（P6）时 `create_app` 抛、进程从 `main` 里直接抛出去，
  没走 `finally` ⇒ 下一轮会报一条"上次没有干净退出"。**判据**：那一次确实没跑完收尾链，
  是真话。**出口**＝A14 熔断那一笔（"拒启"有独立语义之后，再决定要不要区分）。
* **崩在 `mark_run_started` 之前**（配日志那几行之内）：状态还没写，下一轮判不出来。
  **出口**＝没有可加的出口（那时连日志落点都还没定），它窄到"进程起来就死"这一格。
"""

from __future__ import annotations

import importlib.metadata
import json
import logging
import os
import platform
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final

logger = logging.getLogger(__name__)

# ── 命名（落点＝调用方给的日志目录；`diagnostics.py` 拿 `CRASH_FILE_GLOB` 收成员）──
RUN_STATE_FILE_NAME: Final = "run-state.json"
CRASH_FILE_PREFIX: Final = "crash-"
CRASH_FILE_SUFFIX: Final = ".json"
CRASH_FILE_GLOB: Final = f"{CRASH_FILE_PREFIX}*{CRASH_FILE_SUFFIX}"
# 时间戳走 UTC（与记录里的 `detectedAt` 同一个口径；诊断包的包名同理）。
CRASH_FILE_TIMESTAMP_FORMAT: Final = "%Y%m%d-%H%M%S"
STATE_FILE_ENCODING: Final = "utf-8"
# 原子写的临时后缀——**必须**是它（用例拿 `*.tmp` 咬"没有残留"）。
ATOMIC_TEMP_SUFFIX: Final = ".tmp"
# 同一秒里崩两次的补号上限；撞到上限＝时钟或目录坏了，响亮地记一条（不覆盖、不静默）。
UNIQUE_CRASH_ATTEMPTS: Final = 64

# 保留策略（D-09）：崩溃记录是证据，但不是无限档案——按 mtime 留最新 N 份。
# Why 20：正常使用一年也就几十次异常退出，20 份跨得过若干天的排障窗口；而崩溃循环
# （审计日一天 75 份）会被这把闸刹住。形态照 `server/diagnostics.py::prune_old_bundles`。
CRASH_FILE_KEEP_LIMIT: Final = 20
# 只认**本文件产物**的形状（时间戳补号可有可无）——同名目录、笔记、别的日志一律不碰。
CRASH_FILE_NAME_PATTERN: Final = re.compile(
    rf"^{re.escape(CRASH_FILE_PREFIX)}\d{{8}}-\d{{6}}(?:-\d+)?{re.escape(CRASH_FILE_SUFFIX)}$"
)

# `reason` 的取值。今天只有一个：崩溃的判据就是"没走正常收尾"。
REASON_NO_CLEAN_EXIT: Final = "no-clean-exit"

# 状态文件里的键（写的一侧与读的两处共用——两处各写一遍字面量迟早漂）。
STATE_STARTED_AT_KEY: Final = "startedAt"
STATE_ENDED_AT_KEY: Final = "endedAt"
STATE_PID_KEY: Final = "pid"
STATE_APP_VERSION_KEY: Final = "appVersion"
STATE_PYTHON_VERSION_KEY: Final = "pythonVersion"

# 应用版本＝本仓发行版元数据。Why 本文件自带一份常量而不 import `diagnostics.py`：
# 依赖方向是 `diagnostics` → 本文件（它要拿 `CRASH_FILE_GLOB` 收成员），反向 import 会成环。
# 两处同值这件事由各自的用例钉住（改了发行版名两边都会红）。
APP_DISTRIBUTION: Final = "stardust-canvas"

# 崩溃那行（**error 级**：排障第一眼看它）；其余是失败留痕与正常路径的 debug。
CRASH_DETECTED_MESSAGE: Final = "[crash] the previous run did not exit cleanly: startedAt=%s pid=%s record=%s"
CRASH_RECORD_NOT_WRITTEN: Final = "<not written>"
CRASH_RECORD_WRITE_FAILED_MESSAGE: Final = "[crash] writing the crash record %s failed: %s"
CRASH_RECORD_EXHAUSTED_MESSAGE: Final = "[crash] %d crash record names are taken in %s"
CRASH_PRUNED_MESSAGE: Final = "[crash] pruned the old crash record %s"
CRASH_PRUNE_FAILED_MESSAGE: Final = "[crash] could not remove the old crash record %s: %s"
CRASH_PRUNE_STAT_FAILED_MESSAGE: Final = "[crash] could not stat the crash record %s: %s"
CRASH_PRUNE_SCAN_FAILED_MESSAGE: Final = "[crash] could not scan crash records in %s: %s"
CRASH_PRUNE_SKIPPED_MESSAGE: Final = "[crash] pruning old crash records failed: %s"
STATE_WRITE_FAILED_MESSAGE: Final = "[crash] writing the run state %s failed: %s"
STATE_CORRUPT_MESSAGE: Final = "[crash] the run state %s is unreadable (%s); treated as 'no previous run'"
STATE_CORRUPT_SHAPE_REASON: Final = "not a run record object (missing a string startedAt)"
CLEAN_EXIT_WRITHOUT_STATE_MESSAGE: Final = "[crash] cannot mark a clean exit: no readable run state at %s"
TEMP_CLEANUP_FAILED_MESSAGE: Final = "[crash] could not remove the temporary file %s: %s"
FIRST_RUN_MESSAGE: Final = "[crash] no previous run record; nothing to judge"
PREVIOUS_RUN_CLEAN_MESSAGE: Final = "[crash] the previous run exited cleanly"


@dataclass(frozen=True)
class CrashRecord:
    """一条崩溃记录——本文件唯一的对外形状（判定的产物、落盘的那一份都是它）。

    `last_run_ended_at` 在被杀的那条路上**无从观测**，如实写 `None`；`pid` 与版本取自
    "运行中"那一笔（崩的那一个进程），拿不到就是 `None`——**宁可空着，不许编**。
    """

    detected_at: str
    last_run_started_at: str | None
    last_run_ended_at: str | None
    pid: int | None
    app_version: str | None
    python_version: str
    reason: str

    def to_payload(self) -> dict[str, Any]:
        """落盘那一份：**键集就是白名单七格**（用例把它当契约钉住，别随手加减）。"""
        return {
            "detectedAt": self.detected_at,
            "lastRunStartedAt": self.last_run_started_at,
            "lastRunEndedAt": self.last_run_ended_at,
            "pid": self.pid,
            "appVersion": self.app_version,
            "pythonVersion": self.python_version,
            "reason": self.reason,
        }


def _utc_isoformat(timestamp: float) -> str:
    """epoch 秒 → ISO-8601（UTC，带偏移）。

    Why 本文件自带一份（而不 import `server.diagnostics.utc_isoformat`）：同 `APP_DISTRIBUTION`
    ——依赖方向单向（`diagnostics` → 本文件），反向 import 成环。
    """
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


def _app_version() -> str | None:
    """发行版版本；**查不到就 `None`**（装法异常时也在所不惜——宁可 null，不许编）。"""
    try:
        return importlib.metadata.version(APP_DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError:
        return None


def _write_atomic(path: Path, payload: str) -> None:
    """原子写：临时文件 → `fsync` → `os.replace`；**任何路径退出都不留临时文件**。

    Why `fsync`：`os.replace` 保的是"名字切换"原子、不保"内容已落盘"——而本文件要应付的正是
    "上一轮是断电死的"那一格，两样都得有。调用方负责兜异常（本函数自己会抛 `OSError`）。
    """
    temp_path = path.with_name(path.name + ATOMIC_TEMP_SUFFIX)
    try:
        with temp_path.open("w", encoding=STATE_FILE_ENCODING) as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    finally:
        # 走到这里时：成功的话临时名字已经被换走（`missing_ok` 兜它），失败的话这里清掉
        # ——"目录里不许留 `*.tmp`"是用例钉住的判据，不是顺手。
        try:
            temp_path.unlink(missing_ok=True)
        except OSError as error:  # 清不掉也要说（不然那个 .tmp 会躺到下一轮）
            logger.warning(TEMP_CLEANUP_FAILED_MESSAGE, temp_path, error)


def _write_state(log_dir: Path, state: dict[str, Any]) -> None:
    """写状态文件（**永不抛**：建目录／写盘失败都只 warn）。写之前把目录补齐。"""
    path = log_dir / RUN_STATE_FILE_NAME
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        _write_atomic(path, json.dumps(state, ensure_ascii=False, indent=2))
    except Exception as error:  # noqa: BLE001 —— 观测面永不抛（见模块 docstring）
        logger.warning(STATE_WRITE_FAILED_MESSAGE, path, error)


def _read_state(log_dir: Path) -> dict[str, Any] | None:
    """读状态文件：**没文件／读不动／形状不对一律回 `None`**（"没有运行记录"那一支）。

    `None` 的语义就一句："没有可判据的运行记录"——坏档走这一支**并留痕**（按约定：状态文件
    坏档按"无记录"处理，不许顺手报一条崩溃）。
    """
    path = log_dir / RUN_STATE_FILE_NAME
    if not path.is_file():  # 首启（目录可能还不存在）——不是错误
        return None
    try:
        state = json.loads(path.read_text(encoding=STATE_FILE_ENCODING))
    except (OSError, ValueError) as error:
        logger.warning(STATE_CORRUPT_MESSAGE, path, error)
        return None
    if not isinstance(state, dict) or not isinstance(state.get(STATE_STARTED_AT_KEY), str):
        logger.warning(STATE_CORRUPT_MESSAGE, path, STATE_CORRUPT_SHAPE_REASON)
        return None
    return state


def _state_int(state: dict[str, Any], key: str) -> int | None:
    """状态里那一格整数（类型不对就当没有——坏档的半个兜底，`_read_state` 已留过痕）。"""
    value = state.get(key)
    return value if isinstance(value, int) else None


def _state_text(state: dict[str, Any], key: str) -> str | None:
    """状态里那一格文本（同上）。"""
    value = state.get(key)
    return value if isinstance(value, str) else None


def _write_crash_record(log_dir: Path, record: CrashRecord) -> Path | None:
    """写一条崩溃记录；**同名不覆盖**（同一秒里崩两次就补号）；写不成回 `None` 并留痕。"""
    timestamp = datetime.now(timezone.utc).strftime(CRASH_FILE_TIMESTAMP_FORMAT)
    for attempt in range(UNIQUE_CRASH_ATTEMPTS):
        suffix = "" if attempt == 0 else f"-{attempt}"
        path = log_dir / f"{CRASH_FILE_PREFIX}{timestamp}{suffix}{CRASH_FILE_SUFFIX}"
        if path.exists():
            continue
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            _write_atomic(path, json.dumps(record.to_payload(), ensure_ascii=False, indent=2))
        except Exception as error:  # noqa: BLE001 —— 观测面永不抛
            logger.warning(CRASH_RECORD_WRITE_FAILED_MESSAGE, path, error)
            return None
        return path
    logger.warning(CRASH_RECORD_EXHAUSTED_MESSAGE, UNIQUE_CRASH_ATTEMPTS, log_dir)
    return None


def prune_old_crash_records(
    log_dir: Path, *, keep: int = CRASH_FILE_KEEP_LIMIT
) -> list[Path]:
    """只留最新 `keep` 份崩溃记录，其余删掉；返回**真删掉**的路径。

    **清理是善后，不是判定的一部分**：单条删不掉（权限／被占用）只 warn，不抛——
    否则"旧记录没清掉"会把"新记录已经写好"这件事一起赔进去。

    - 只碰**直接子项**里文件名匹配 `CRASH_FILE_NAME_PATTERN` 的**普通文件**；目录、
      别的名字（`notes.txt`、诊断包…）一律不动——日志目录也可能是用户看得见的目录，
      误删比不删坏得多；
    - 按 **mtime** 新→旧排序（时间戳在文件名里只到秒，补号后缀不保证字典序＝时间序），
      mtime 相同用文件名兜底，结果确定；
    - 遍历期间消失的文件（并发删除）跳过并留痕，不炸掉整轮清理。
    """
    if keep < 0:
        # 负数是程序员错误：静默钳成 0 或按切片语义都可能一次删光，响亮地拒绝。
        raise ValueError(f"keep must be >= 0, got {keep}")
    directory = Path(log_dir)
    if not directory.is_dir():
        return []
    try:
        entries = list(directory.iterdir())
    except OSError as error:  # 目录读不了：清理跳过，判定照常
        logger.warning(CRASH_PRUNE_SCAN_FAILED_MESSAGE, directory, error)
        return []
    candidates: list[tuple[float, Path]] = []
    for path in entries:
        if not CRASH_FILE_NAME_PATTERN.match(path.name):
            continue
        if not path.is_file():
            continue
        try:
            candidates.append((path.stat().st_mtime, path))
        except OSError as error:  # 扫到一半被别的进程删了；跳过，不炸整轮清理
            logger.warning(CRASH_PRUNE_STAT_FAILED_MESSAGE, path, error)
    candidates.sort(key=lambda item: (item[0], item[1].name), reverse=True)
    removed: list[Path] = []
    for _, path in candidates[keep:]:
        try:
            path.unlink()
        except OSError as error:
            logger.warning(CRASH_PRUNE_FAILED_MESSAGE, path, error)
            continue
        logger.info(CRASH_PRUNED_MESSAGE, path)
        removed.append(path)
    return removed


def mark_run_started(log_dir: str | os.PathLike[str]) -> None:
    """落"本次运行已开始"（**覆盖上一轮那份状态**——次序承重见模块 docstring）。

    幂等（重复调只是把 `startedAt` 更新成现在）；永不抛。这一笔就是下一轮判定用的
    "有过一次运行记录"。
    """
    directory = Path(log_dir)
    _write_state(
        directory,
        {
            STATE_STARTED_AT_KEY: _utc_isoformat(time.time()),
            STATE_ENDED_AT_KEY: None,
            STATE_PID_KEY: os.getpid(),
            STATE_APP_VERSION_KEY: _app_version(),
            STATE_PYTHON_VERSION_KEY: platform.python_version(),
        },
    )


def mark_clean_exit(log_dir: str | os.PathLike[str]) -> None:
    """在**已开始**的那份状态上落"干净退出"（幂等：已经有 `endedAt` 就一个字都不动）。

    Why 第二遍不许改它：退出路径本来会被跑两遍（信号处理器与 `main` 的 `finally` 各一次，
    同 `entry.shutdown_workspace_index` 的自述），而"第一遍那一刻"才是这次运行的真相——
    第二遍再写一次时间就是在编时间。没有可读状态时**不猜**（留一条 warn 就走，见常量文案）。
    """
    directory = Path(log_dir)
    state = _read_state(directory)
    if state is None:
        logger.warning(CLEAN_EXIT_WRITHOUT_STATE_MESSAGE, directory / RUN_STATE_FILE_NAME)
        return
    if state.get(STATE_ENDED_AT_KEY):
        return  # 已经标过了（幂等那一支）
    state[STATE_ENDED_AT_KEY] = _utc_isoformat(time.time())
    _write_state(directory, state)


def detect_previous_crash(log_dir: str | os.PathLike[str]) -> CrashRecord | None:
    """判"上一轮是不是崩溃了"；是的话**顺带落痕**（写记录 ＋ 一行 error），返回记录。

    Why 判定与落痕合成一跳（名字只叫 detect）：这件事只发生一次，而"判了没记"等于没判——
    拆成两步就有中间那条缝（日志打了、文件没写）。回 `None` ＝ 上一轮正常／没有运行记录／
    状态读不动（最后那一支已留痕）。

    **调用次序承重**：必须在 `mark_run_started` **之前**调（见模块 docstring）。
    """
    directory = Path(log_dir)
    state = _read_state(directory)
    if state is None:
        logger.debug(FIRST_RUN_MESSAGE)
        return None
    if state.get(STATE_ENDED_AT_KEY):
        logger.debug(PREVIOUS_RUN_CLEAN_MESSAGE)
        return None
    record = CrashRecord(
        detected_at=_utc_isoformat(time.time()),
        last_run_started_at=_state_text(state, STATE_STARTED_AT_KEY),
        # 被杀的那条路上根本没写下来（模块 docstring 那一节）——如实 null，不编。
        last_run_ended_at=None,
        pid=_state_int(state, STATE_PID_KEY),
        app_version=_state_text(state, STATE_APP_VERSION_KEY),
        # 崩的那一轮的版本优先；它那一格丢了才退到本进程（仍比编一个强）。
        python_version=_state_text(state, STATE_PYTHON_VERSION_KEY) or platform.python_version(),
        reason=REASON_NO_CLEAN_EXIT,
    )
    record_path = _write_crash_record(directory, record)
    if record_path is not None:
        # 保留策略（D-09）：先落新记录、再清旧的——清理炸了只 warn，不影响本轮判定
        # （同 `diagnostics.collect_diagnostics` 的善后形态）。
        try:
            prune_old_crash_records(directory)
        except Exception as error:  # noqa: BLE001 —— 观测面永不抛
            logger.warning(CRASH_PRUNE_SKIPPED_MESSAGE, error, exc_info=True)
    logger.error(
        CRASH_DETECTED_MESSAGE,
        record.last_run_started_at,
        record.pid,
        record_path if record_path is not None else CRASH_RECORD_NOT_WRITTEN,
    )
    return record


__all__ = [
    "APP_DISTRIBUTION",
    "ATOMIC_TEMP_SUFFIX",
    "CRASH_FILE_GLOB",
    "CRASH_FILE_KEEP_LIMIT",
    "CRASH_FILE_NAME_PATTERN",
    "CRASH_FILE_PREFIX",
    "CRASH_FILE_SUFFIX",
    "CRASH_FILE_TIMESTAMP_FORMAT",
    "CrashRecord",
    "REASON_NO_CLEAN_EXIT",
    "RUN_STATE_FILE_NAME",
    "STATE_ENDED_AT_KEY",
    "STATE_STARTED_AT_KEY",
    "detect_previous_crash",
    "mark_clean_exit",
    "mark_run_started",
    "prune_old_crash_records",
]
