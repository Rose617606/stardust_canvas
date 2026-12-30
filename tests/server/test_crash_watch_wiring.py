"""崩溃判定的**接线面**契约（链E·E4b）——入口三跳的落点与次序，以及诊断包里的崩溃记录。

## 为什么单独一个文件（E4a／E4b 两笔各自独立跑绿）

* **E4a**＝`src/server/crash_watch.py`（判定件本体）＋`tests/server/test_crash_watch.py`
  （件本体用例）——那一边**不许 import 接线面**（`server.entry`／`server.diagnostics`），
  件不认识"谁在调它"；
* **E4b**＝接线面（`entry.py` 的三跳接线／`diagnostics.py` 收崩溃记录）＋**本文件**
  （件被谁接、接到哪儿、按什么次序）＋`tests/server/test_diagnostics.py` 的成员清单适配。

判定件那边不认识调用方，接线面这边只走真入口——两个文件的用例互不借力。

## 期望值怎么定

三条用例的期望值一律按判据手工推导后直接写死在断言里，
不借助运行结果反推：

| 期望 | 判据 |
|---|---|
| 三跳的落点＝日志链真正写盘的目录；次序＝判定→起点标记→（收尾）干净退出标记 | 判定要早于起服务，干净退出标记要早于关日志链 |
| 只有走到 `finally` 的正常收尾才算"干净"（kill／断电不走 `finally`） | 崩溃与断电都收不到 `finally` |
| 崩溃记录进诊断包（成员名 `crashes/…`） | 收件的 glob 与产出的文件名同形 |

★ **边界值一律写死在本文件里**（不从实现里 import 常量）：`STARDUST_LOG_DIR`／`crash-` 是
本文件里的字面量——从实现 import 的话，改常量会跟着一起改，等于没有闸。

## 本文件守的判据（撤掉实现里的对应段落就会红）

| 用例 | 撤掉它就红的那一格 |
|---|---|
| `test_集成_main_崩溃三跳落在日志链目录` | `entry.main` 里那两跳＋`finally` 里那一跳的**位置** |
| `test_集成_日志链没起来就不做崩溃判定` | `entry._crash_trace_dir` 里 `current_log_file() is None` 那一支 |
| `test_集成_真崩溃记录进诊断包` | `diagnostics.collect_diagnostics` 收 `crashes/` 那两句（收不到＝红） |
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from server import crash_watch, diagnostics, entry

# 字面量（见文件头那条：不从实现 import）。
LOG_DIR_ENV_NAME = "STARDUST_LOG_DIR"


def _crash_files(log_dir: Path) -> list[Path]:
    return sorted(log_dir.glob("crash-*.json"))


def _stub_main_seams(
    monkeypatch: pytest.MonkeyPatch, labels: list[str], tmp_path: Path
) -> None:
    """`main()` 除崩溃三跳之外的缝全换成替身（labels 记录法与 `test_entry_boot.py` 相同）。

    `install_shutdown_handlers` 也换成空的：它是进程级副作用（装真信号处理器、活过本用例），
    信号那一格本文件一条都不判（由 `test_entry_boot.py` 整文件守着）。

    `install_web_serving` 换空：它要真 FastAPI 的 `middleware`／`mount`，假 app 撑不住
    （与 `test_entry_boot.py` 的 autouse 夹具同一理由）——静态服务的用例在
    `tests/server/test_web_static_serving.py`。
    """
    service = SimpleNamespace(workspace_dir=tmp_path / "ws", vault=object())
    app = SimpleNamespace(state=SimpleNamespace(canvas_service=service))
    monkeypatch.setattr(entry, "create_app", lambda canvas_path, **kwargs: app)
    monkeypatch.setattr(entry, "install_web_serving", lambda app: None)
    monkeypatch.setattr(entry, "start_workspace_watcher", lambda got: None)
    monkeypatch.setattr(entry, "boot_workspace", lambda got: None)
    monkeypatch.setattr(entry, "install_shutdown_handlers", lambda: {})
    monkeypatch.setattr(entry, "_configure_logging", lambda: labels.append("configure_logging"))
    monkeypatch.setattr(
        entry, "uvicorn", SimpleNamespace(run=lambda *a, **k: labels.append("uvicorn.run"))
    )
    monkeypatch.setattr(
        entry, "dispose_workspace_watcher", lambda: labels.append("dispose_workspace_watcher")
    )
    monkeypatch.setattr(entry, "shutdown_workspace", lambda: labels.append("shutdown_workspace"))
    monkeypatch.setattr(entry, "shutdown_logging", lambda: labels.append("shutdown_logging"))


def test_集成_main_崩溃三跳落在日志链目录(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """三跳的**落点与次序**：判定与起点标记在起服务之前；干净退出标记在关日志链**之前**。

    * 落点：三跳拿到的都是**日志链真正写盘的那个目录**（`backend.log` 的父级），
      不是工作区，也不是另外猜出来的目录。
    * 次序：`mark_clean_exit` 必须排在 `dispose_workspace_watcher`／`shutdown_workspace`
      **之后**（那两跳自己的 warn 要算在"这次运行"里）、`shutdown_logging` **之前**
      （它自己的 warn 也要落进文件链——链A 因此把这一跳排在最后收）。
    """
    log_file = tmp_path / "logs" / "backend.log"
    log_file.parent.mkdir()
    labels: list[str] = []
    _stub_main_seams(monkeypatch, labels, tmp_path)
    monkeypatch.setattr(entry, "current_log_file", lambda: log_file)
    monkeypatch.setattr(
        entry,
        "detect_previous_crash",
        lambda directory: labels.append(f"detect:{Path(directory).name}"),
    )
    monkeypatch.setattr(
        entry,
        "mark_run_started",
        lambda directory: labels.append(f"mark_run_started:{Path(directory).name}"),
    )
    monkeypatch.setattr(
        entry,
        "mark_clean_exit",
        lambda directory: labels.append(f"mark_clean_exit:{Path(directory).name}"),
    )

    entry.main(tmp_path)

    assert labels == [
        "configure_logging",
        "detect:logs",
        "mark_run_started:logs",
        "uvicorn.run",
        "dispose_workspace_watcher",
        "shutdown_workspace",
        "mark_clean_exit:logs",
        "shutdown_logging",
    ], "崩溃三跳的落点／位置不对（判定要早于起服务；干净退出标记要早于关日志链）"


def test_集成_日志链没起来就不做崩溃判定(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`current_log_file()` 是 `None`（文件链没建起来：pytest、嵌入式宿主、落点不可写）⇒
    崩溃三跳**一跳都不跑**——没有落点就不写（不许往别处猜一个目录；链A 的判据是
    "没有落点就不写"，否则测试目录会堆满无用的崩溃记录），服务仍然正常启动。
    """
    labels: list[str] = []
    _stub_main_seams(monkeypatch, labels, tmp_path)
    monkeypatch.setattr(entry, "current_log_file", lambda: None)
    monkeypatch.setattr(entry, "detect_previous_crash", lambda directory: labels.append("detect"))
    monkeypatch.setattr(entry, "mark_run_started", lambda directory: labels.append("mark_run_started"))
    monkeypatch.setattr(entry, "mark_clean_exit", lambda directory: labels.append("mark_clean_exit"))

    entry.main(tmp_path)

    assert labels == [
        "configure_logging",
        "uvicorn.run",
        "dispose_workspace_watcher",
        "shutdown_workspace",
        "shutdown_logging",
    ], "没有日志落点时不许做崩溃判定（也不许少收任何一步）"


def test_集成_真崩溃记录进诊断包(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """真产出一条崩溃记录 ⇒ 诊断包里**有它**（成员名 `crashes/<文件名>`，内容按落盘字节收）。

    Why 要这条：两件各自的用例都绿、而"产出的名字"与"收件的 glob"对不上时（改名漂移），
    只有这条会红——它从生产者一侧守着 `diagnostics` 收 `crashes/` 的那两句。
    """
    log_dir = tmp_path / "logs"
    crash_watch.mark_run_started(log_dir)
    crash_watch.detect_previous_crash(log_dir)
    produced = _crash_files(log_dir)
    assert len(produced) == 1

    monkeypatch.setenv(LOG_DIR_ENV_NAME, str(log_dir))
    bundle = diagnostics.collect_diagnostics(tmp_path / "diagnostics")

    with zipfile.ZipFile(bundle) as archive:
        names = archive.namelist()
        crashed = [name for name in names if name.startswith("crashes/")]
        assert crashed == [f"crashes/{produced[0].name}"], names
        # 按落盘字节收（二次加工过的记录不能作为判定依据，与 logs/ 同一处理方式）
        assert archive.read(crashed[0]) == produced[0].read_bytes()
