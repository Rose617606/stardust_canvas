"""日志落盘基座（`server/logging_setup.py`）的行为契约——链A·可观测性第一笔。

这里钉住的判据：

| 期望 | 这么定的理由 |
|---|---|
| 位置＝`%APPDATA%\\<应用名>\\logs`、**不落安装目录** | 代码目录可能锁写权限，日志不能跟代码树绑在一起 |
| 落盘与脱敏**同一笔做** | 日志里会带 LLM token，脱敏不能靠调用方自觉 |
| 文件 handler 走队列：**发记录的那个线程不碰盘** | 事件循环上禁同步 I/O |
| 按天轮转、留 14 天、utf-8 | A1 日志落盘基座的约定：日志量有界、中文不糊 |
| 重复调用不叠 handler | 入口、测试、重配都可能各调一次 |

本文件的刀刃（撤掉什么会红）：

| 用例 | 撤掉它就红的那一格 |
|---|---|
| `test_写盘_...` | `configure_logging` 里那条文件链的接线（或 `QueueListener.start()`） |
| `test_脱敏_stderr侧同样扫` | `_build_stderr_handler` 里那句 `handler.addFilter(RedactionFilter())`——**承重的是它** |
| `test_脱敏_文件侧_...` | 咬的是**链的形状**（文件里出现脱敏后的行），**不是** `_build_file_handler` 里那两句 `addFilter`（见下面那段说明） |
| `test_非阻塞_...` | 文件 handler 直接挂 root（不走 `QueueHandler`）⇒ 写盘落回调用线程 |
| `test_异常栈也落盘` | `_ThreadHandoffQueueHandler.prepare` 这一层（退回 stdlib 的 `QueueHandler.prepare`＝`exc_info` 被丢掉） |
| `test_幂等_...` | `_installed_handler(...)` 那个复用分支（重建＝同一条日志写两遍） |
| `test_目录建不出来_...` | 建目录那句 `try/except OSError`（不兜＝日志系统自己把启动打崩） |
| `test_root被别处占了又没点名落点_...` | `configure_logging` 那个 `or log_dir_named` 判据（去掉＝测试期往真日志目录里写东西） |
| `test_应用INFO也落盘_...` | root 级别那一格（`basicConfig` 装上之后 root 必须是 INFO，不是 WARNING） |

★ **脱敏那两个 filter 谁承重——这里记的是当前装配下的真实行为**：单摘**文件侧**
那两处（`_build_file_handler` 里 `target` 与 `handler` 各一处 `addFilter`）→ **全绿
（存活）**；单摘 **stderr 侧**（`_build_stderr_handler` 那一句）→ 红；两侧同摘 → 两条
都红。
真因：root 上 stderr handler 排在文件 handler **之前**，它的 filter 把**共享的那个
record** 就地改掉（`msg` 换掉、`args` 清掉、`_stardust_redacted` 置位）⇒ 文件侧两个 filter
走到时已经被短路——**这两句今天是冗余的**。
**保留不摘**：它们是**纵深防御**（防将来有人把 stderr 那一条摘掉、重排 root 上的次序，
或只留文件出口时无人脱敏）；但**现有用例咬不到它们**——如实记着，别当成"已测"。
要单独咬住它们，得让 stderr 侧不参与（例如只留文件出口的装配），这里没做。

⚠️ 要建文件链的用例都经 `log_dir` 夹具把落点指进 `tmp_path`（`STARDUST_LOG_DIR` 同时是
"显式点名落点"那一格）；只点名了它、没清 root 的那几条走"root 已被别处配过 ⇒ 只建
文件链不碰级别"那一支，够用。真清 root（＝生产形状）的只有 `test_应用INFO也落盘_…`
一条，它把为什么不能在夹具 setup 期清写在 docstring 里。
"""

from __future__ import annotations

import io
import logging
import logging.handlers
import sys
import threading
import time
from pathlib import Path
from typing import Any, Iterator

import pytest

from server import logging_setup

# 轮询落盘的等待上限与间隔（秒）。Why 有上限：真慢＝真红，不许把用例吊死。
_WRITE_WAIT_TIMEOUT_SECONDS = 2.0
_WRITE_POLL_INTERVAL_SECONDS = 0.02


@pytest.fixture(autouse=True)
def _restore_root_logging() -> Iterator[None]:
    """`configure_logging` 是**全局**动作（往 root 挂 handler、起监听线程）：逐条收干净。

    Why 必须收：本仓其余用例（`test_entry_watcher_wiring.py` 一族）只动自己的 logger，
    根上多两条 handler ＝ 后面所有用例的日志都被引到这套链上（还会多写一份盘）。
    """
    root = logging.getLogger()
    handlers_before = list(root.handlers)
    level_before = root.level
    yield
    logging_setup.shutdown_logging()
    for handler in list(root.handlers):
        if handler not in handlers_before:
            root.removeHandler(handler)
    root.setLevel(level_before)


@pytest.fixture
def log_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把落盘位置指进 tmp（`STARDUST_LOG_DIR`），返回那个目录。

    ★ 夹具不只"指路"：`STARDUST_LOG_DIR` 还是**显式点名落点**的那一格——本模块在"root 已被
    别处配过"（pytest 就是这样）时只有见到它才建文件链。见 `configure_logging` 的判据。
    """
    target = tmp_path / "logs"
    monkeypatch.setenv(logging_setup.LOG_DIR_ENV, str(target))
    return target


def _log_file(log_dir: Path) -> Path:
    return log_dir / logging_setup.LOG_FILE_NAME


def _read_log(log_dir: Path) -> str:
    return _log_file(log_dir).read_text(encoding="utf-8")


def _wait_for_log_text(log_dir: Path, needle: str) -> str:
    """等监听线程把那一行写下去（轮询到上限为止；返回最后一次读到的内容）。"""
    deadline = time.monotonic() + _WRITE_WAIT_TIMEOUT_SECONDS
    text = ""
    while time.monotonic() < deadline:
        if _log_file(log_dir).exists():
            text = _read_log(log_dir)
            if needle in text:
                return text
        time.sleep(_WRITE_POLL_INTERVAL_SECONDS)
    return text


# ══════════════════════════════════════════════════════════════════
# 一、位置（可配；缺省 %APPDATA%\Stardust\logs；拿不到 %APPDATA% 退家目录）
# ══════════════════════════════════════════════════════════════════


def test_位置_env优先_且递归把目录建出来(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`STARDUST_LOG_DIR` 指哪儿就写哪儿；目录不存在（含中间层）就建出来。

    **牙齿**：把 `mkdir(parents=True, exist_ok=True)` 撤成 `mkdir()` → 中间层不存在时红。
    """
    target = tmp_path / "深一层" / "logs"
    monkeypatch.setenv(logging_setup.LOG_DIR_ENV, str(target))

    assert logging_setup.resolve_log_dir() == target
    assert target.is_dir(), "目录不存在时该自动建出来"


def test_位置_缺省跟随_APPDATA_应用名_logs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """缺省＝`%APPDATA%\\Stardust\\logs`（**字面量写死**，不从常量读回去）。"""
    monkeypatch.delenv(logging_setup.LOG_DIR_ENV, raising=False)
    monkeypatch.setenv(logging_setup.APPDATA_ENV, str(tmp_path / "roaming"))

    resolved = logging_setup.resolve_log_dir()

    assert resolved == tmp_path / "roaming" / "Stardust" / "logs"
    assert resolved.is_dir()


def test_位置_拿不到APPDATA退用户家目录(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """非 Windows / 精简环境拿不到 `%APPDATA%`：退 `~/.stardust/logs`，**仍然不落安装目录**。"""
    monkeypatch.delenv(logging_setup.LOG_DIR_ENV, raising=False)
    monkeypatch.delenv(logging_setup.APPDATA_ENV, raising=False)
    # 只把"家"指进 tmp（`Path.home()` 是本模块真调的那个），别在开发机上真建 `~/.stardust`。
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))

    resolved = logging_setup.resolve_log_dir()

    assert resolved == tmp_path / "home" / ".stardust" / "logs"
    assert resolved.is_dir()


def test_位置_缺省不落在安装目录里(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """代码目录可能锁写权限 ⇒ **落点绝不许在代码树里**。

    **牙齿**：把缺省改成 `Path(__file__).parents[1] / "logs"`（安装目录）→ 这条红。
    """
    monkeypatch.delenv(logging_setup.LOG_DIR_ENV, raising=False)
    monkeypatch.setenv(logging_setup.APPDATA_ENV, str(tmp_path / "roaming"))

    resolved = logging_setup.resolve_log_dir()
    install_root = Path(logging_setup.__file__).resolve().parents[2]

    assert install_root not in resolved.parents, f"{resolved} 落在代码树 {install_root} 里"
    assert resolved != install_root


# ══════════════════════════════════════════════════════════════════
# 二、落盘（写盘 / 中文路径 / 异常栈 / 目录建不出来时降级）
# ══════════════════════════════════════════════════════════════════


def test_写盘_文件出现_行里有级别与消息(log_dir: Path) -> None:
    """正常路径：配一次 → 打一条 → 文件里真出现（带级别、logger 名、消息本体）。"""
    logging_setup.configure_logging()
    logging.getLogger("tests.logging_setup").warning("落盘基座：这一行要进文件 %s", "中文参数")

    logging_setup.shutdown_logging()  # 停监听＝把队列排空（stop 会写完再收线程）
    text = _read_log(log_dir)

    assert "WARNING" in text, text
    assert "tests.logging_setup" in text, text
    assert "落盘基座：这一行要进文件 中文参数" in text, text


def test_应用INFO也落盘_root空的生产形状(log_dir: Path) -> None:
    """IT-6 N-1 那一格：**应用 INFO 也要进文件**（root 停在 WARNING 时它全被丢掉）。

    ★ 这一条要在用例体里把 root 清空＝生产形状（`main()` 第一件事、root 还空着）。
    **不能在夹具的 setup 期清**：pytest 的 logging 插件在**调用期**还会往 root 挂它自己的
    handler（setup 期清完，进到用例体时 root 又会多出 handler ⇒ 走上"root 已被
    别处配过"那一支，root 级别留在 WARNING，INFO 当场被吞）。收尾把原来的 handler 挂回去——
    少了这一步，后面所有用例的 caplog 都会哑（那是拿别人的用例换自己的绿）。
    """
    root = logging.getLogger()
    saved_handlers = list(root.handlers)
    saved_level = root.level
    for handler in saved_handlers:
        root.removeHandler(handler)
    try:
        logging_setup.configure_logging()
        logging.getLogger("tests.info").info("落盘基座：INFO 也要进文件")
        logging_setup.shutdown_logging()

        assert "落盘基座：INFO 也要进文件" in _read_log(log_dir)
    finally:
        logging_setup.shutdown_logging()
        for handler in list(root.handlers):
            if handler not in saved_handlers:
                root.removeHandler(handler)
        for handler in saved_handlers:
            if handler not in root.handlers:
                root.addHandler(handler)
        root.setLevel(saved_level)


def test_root被别处占了又没点名落点_不建文件链(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """判据那一格：**没人点名落点、又已经有人占了 root ⇒ 落点归那个人**（不建文件链）。

    Why 要这条判据（不是洁癖）：没有它，"跑一遍 `tests/server/`"就会往用户的真
    `%APPDATA%\\Stardust\\logs` 灌测试噪音——日志目录正是这里要让人信的东西，
    不能自带噪音。

    **牙齿**：把 `configure_logging` 里那个 `or log_dir_named` 去掉 → 这条红（`resolve_log_dir`
    会被真调一次、`current_log_file()` 不再是 `None`）。
    """
    monkeypatch.delenv(logging_setup.LOG_DIR_ENV, raising=False)
    resolved: list[str] = []
    monkeypatch.setattr(
        logging_setup, "resolve_log_dir", lambda: resolved.append("called") or Path("nowhere")
    )

    with caplog.at_level(logging.WARNING):
        logging_setup.configure_logging()

    assert logging_setup.current_log_file() is None
    assert resolved == [], "没人点名落点就不该去挑/建目录"
    assert any(
        "skipped file logging" in record.getMessage() for record in caplog.records
    ), f"不建文件链要留痕（不许静默）：{[r.getMessage() for r in caplog.records]}"


def test_写盘_中文路径不炸(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """含中文的目录名 + 中文消息（win 上踩过的坑：中文路径的原生调用）——照写不误。"""
    target = tmp_path / "中文日志目录" / "logs"
    monkeypatch.setenv(logging_setup.LOG_DIR_ENV, str(target))

    logging_setup.configure_logging()
    logging.getLogger("tests.中文").warning("中文消息 %s", "值")
    logging_setup.shutdown_logging()

    assert "中文消息 值" in _read_log(target)


def test_异常栈也落盘(log_dir: Path) -> None:
    """落盘要有**栈**——这正是"昨天怎么崩的"唯一能给人看的东西。

    **牙齿**：文件侧改走 stdlib 的 `QueueHandler.prepare`（它会清掉 `exc_info`）→ 这条红
    （文件里只剩一句 "炸了"，没有 `Traceback`）。
    """
    logging_setup.configure_logging()
    try:
        raise ValueError("落盘基座-异常样本")
    except ValueError:
        logging.getLogger("tests.exc").exception("炸了")

    logging_setup.shutdown_logging()
    text = _read_log(log_dir)

    assert "Traceback" in text, text
    assert "落盘基座-异常样本" in text, text


def test_目录建不出来_降级成只stderr_不炸(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """日志系统自身出错也要有兜底：目录建不出来（父级是文件）→ 只 warn、退成"只 stderr"。

    **牙齿**：撤掉建目录那句 `except OSError` → 这条当场炸在 `configure_logging()` 里
    （＝日志系统把启动打崩，比没日志还糟）。
    """
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv(logging_setup.LOG_DIR_ENV, str(blocker / "logs"))

    with caplog.at_level(logging.WARNING):
        logging_setup.configure_logging()  # 不许抛

    assert logging_setup.current_log_file() is None, "建不出来就不该报出一个文件路径"
    assert any(
        "cannot create the log directory" in record.getMessage() for record in caplog.records
    ), f"降级必须留痕（不许静默）：{[r.getMessage() for r in caplog.records]}"


# ══════════════════════════════════════════════════════════════════
# 三、脱敏（两个 handler 都挂；message 与 args 都扫）
# ══════════════════════════════════════════════════════════════════


def test_脱敏_文件侧_message与args都扫(log_dir: Path) -> None:
    """四类形状：`sk-` 密钥、`Bearer`、键名后跟 `=/:/空格` 的值、URL 查询串里的 `key=`。

    **牙齿**：只扫 `record.msg`（不合并 args）→ 第一行（密钥在**参数**里）漏成明文。
    """
    logging_setup.configure_logging()
    logger = logging.getLogger("tests.redact")
    logger.warning("llm key=%s", "sk-abcdefgh12345678")
    logger.warning("Authorization: Bearer abc123def456ghi")
    logger.warning("api_key=plain-value token: t-12345678 secret hunter2secret")
    logger.warning("GET /v1/x?key=urlkey123&page=2")

    logging_setup.shutdown_logging()
    text = _read_log(log_dir)

    for leaked in (
        "sk-abcdefgh12345678",
        "abc123def456ghi",
        "plain-value",
        "t-12345678",
        "hunter2secret",
        "urlkey123",
    ):
        assert leaked not in text, f"{leaked} 明文落进文件了：{text}"
    assert "sk-***" in text, text
    assert "Bearer ***" in text, text
    assert "api_key=***" in text, text
    assert "token: ***" in text, text
    assert "secret ***" in text, text
    assert "?key=***" in text, text
    assert "page=2" in text, "只换值，别牵连它的邻居"


def test_脱敏_stderr侧同样扫(monkeypatch: pytest.MonkeyPatch, log_dir: Path) -> None:
    """stderr 也要脱敏——bat 把 stderr 接进 `%TEMP%` 那份文件，用户会把它传出去。

    **牙齿**：`RedactionFilter` 只挂文件侧 → 这条红（stderr 上那行仍是明文）。
    """
    stream = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stream)  # 我们的 handler 在这一刻抓的是它

    logging_setup.configure_logging()
    logging.getLogger("tests.redact.stderr").warning("token=%s", "secret-value-123")

    printed = stream.getvalue()
    assert "secret-value-123" not in printed, printed
    assert "token=***" in printed, printed


def test_脱敏_常见值形态都吃得住() -> None:
    """`redact()` 是纯函数：贴几组真会出现在日志里的形状（含带引号的值）。"""
    assert logging_setup.redact("sk-abcdefgh12345678") == "sk-***"
    assert logging_setup.redact("Bearer eyJhbGciOi.payload.sig") == "Bearer ***"
    assert logging_setup.redact('api_key = "a b c"') == 'api_key = ***'
    assert logging_setup.redact("?access_token=abc&x=1") == "?access_token=***&x=1"
    # 幂等：脱敏过的文本再扫一遍不再变（一条记录可能被两个 handler 各扫一次）
    once = logging_setup.redact("llm key=sk-abcdefgh12345678")
    assert logging_setup.redact(once) == once


# ══════════════════════════════════════════════════════════════════
# 四、非阻塞（写盘在监听线程上，不在发记录的线程上）
# ══════════════════════════════════════════════════════════════════


def test_非阻塞_写盘不在调用线程_且轮转参数是钉死的(
    monkeypatch: pytest.MonkeyPatch, log_dir: Path
) -> None:
    """判据取**真行为**：`emit` 发生在哪个线程 + 那个 handler 的轮转三格。

    **牙齿**：把文件 handler 直接挂 root（不走 `QueueHandler`）→ `emit` 落回调用线程，
    第一条断言当场红（这正是"事件循环上写盘"的形状）。
    """
    seen: list[tuple[str, logging.Handler]] = []
    original_emit = logging.handlers.TimedRotatingFileHandler.emit

    def recording_emit(handler: logging.Handler, record: logging.LogRecord) -> None:
        seen.append((threading.current_thread().name, handler))
        return original_emit(handler, record)

    monkeypatch.setattr(logging.handlers.TimedRotatingFileHandler, "emit", recording_emit)

    logging_setup.configure_logging()
    caller_thread = threading.current_thread().name
    logging.getLogger("tests.thread").warning("谁在写盘")
    logging_setup.shutdown_logging()  # 排空队列＝等监听线程真的写下去（stop 会 join）

    assert seen, "文件 handler 一次都没 emit——记录没走到落盘链上"
    thread_name, rotated = seen[-1]
    assert thread_name != caller_thread, f"文件写盘落在调用线程上（{thread_name}）＝占了事件循环"
    assert rotated.when == "MIDNIGHT", rotated.when
    assert logging_setup.LOG_ROTATION_WHEN == "midnight", "常量本身也要是 midnight 这一档"
    assert rotated.backupCount == 14, rotated.backupCount
    assert rotated.encoding.lower() == "utf-8", rotated.encoding


# ══════════════════════════════════════════════════════════════════
# 五、幂等与级别
# ══════════════════════════════════════════════════════════════════


def test_幂等_连调三次不叠handler也不双写(log_dir: Path) -> None:
    """重复调用（入口、测试、将来的重配都可能各调一次）：**同一条链**，不叠、不双写。

    **牙齿**：撤掉复用分支（每次都重建）→ 第一条断言多出两条 handler；第二条当场出现
    两份同样的日志（两条链各写一遍同一个文件）。
    """
    logging_setup.configure_logging()
    before = list(logging.getLogger().handlers)

    logging_setup.configure_logging()
    logging_setup.configure_logging()

    assert list(logging.getLogger().handlers) == before, "重复调用叠 handler 了"

    logging.getLogger("tests.idem").warning("只该有一行-幂等")
    logging_setup.shutdown_logging()
    _wait_for_log_text(log_dir, "只该有一行-幂等")
    time.sleep(0.05)  # 给"可能多出来的第二条链"一个机会：真叠了就会多一行
    assert _read_log(log_dir).count("只该有一行-幂等") == 1, _read_log(log_dir)


def test_级别_认env_拼错退回INFO并留痕(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, log_dir: Path
) -> None:
    """级别从 `STARDUST_LOG_LEVEL` 来（缺省 INFO）；拼错的**留痕**再退缺省。

    这里把 `logging.basicConfig` 换成替身来读"这一跳给了什么级别"——不落盘、不动全局。
    """
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(logging, "basicConfig", lambda **kwargs: calls.append(kwargs))

    monkeypatch.setenv(logging_setup.LOG_LEVEL_ENV, "debug")
    logging_setup.configure_logging()
    assert calls[-1]["level"] == logging.DEBUG

    monkeypatch.setenv(logging_setup.LOG_LEVEL_ENV, "nope")
    with caplog.at_level(logging.WARNING):
        logging_setup.configure_logging()
    assert calls[-1]["level"] == logging.INFO, "拼错的级别该退回缺省"
    assert any(
        "unknown" in record.getMessage() for record in caplog.records
    ), "退回缺省必须留痕（不许静默）"

    monkeypatch.delenv(logging_setup.LOG_LEVEL_ENV, raising=False)
    logging_setup.configure_logging()
    assert calls[-1]["level"] == logging.INFO, "缺省＝INFO"


def test_级别_不许生产默认debug(monkeypatch: pytest.MonkeyPatch) -> None:
    """`STARDUST_LOG_LEVEL` 不设时**不许**是 DEBUG（生产默认 debug＝日志面爆炸）。"""
    monkeypatch.delenv(logging_setup.LOG_LEVEL_ENV, raising=False)

    assert logging_setup.resolve_log_level() == logging.INFO
