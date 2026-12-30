r"""D-06：工作流库**单写者启动检查**的跨进程哨兵（`xfail(strict=True)`）。

## 这条证什么

两个**真 OS 进程**串行启动（第一个还活着时启动第二个），且两边指向**同一个**
`COMFYUI_WORKFLOW_DIR`。第二个进程的日志里必须出现一句**可读警告**：点名
「工作流库」，并带第一个进程的 pid。

## 为什么必须是两个进程

这条检查的对象就是"另一个写者进程"——同进程内再怎么并发也造不出它。
（工作区锁挡的是**同一工作区**；本测试让两个进程用**不同工作区**、同一个工作流
目录，正是 D-06 描述的那个形态：两边都起得来，库却有两个写者。）

## 今天：没有这条检查 ⇒ 第二个进程静默起得来 ⇒ 断言红 ⇒ xfail

`src/server/entry.py` 的 `main()` 今天只配日志 / 建 app / 起监听 / boot / 跑
uvicorn，**没有任何工作流库单写者检查**（`server.instance_guard` 也还不存在）。
所以第二个进程的日志里没有那句话 ⇒ 本测试 `xfail`。

## 哪个实现改动会让它变绿（strict XPASS，届时摘掉标记）

按 `tests/server/test_instance_guard.py` 已钉的契约：在 `entry.main()` 里
`_configure_logging()` 之后、`create_app(...)` 之前调用
`server.instance_guard.check_workflow_library_single_writer()`。它往"运行目录"
（`current_log_file()` 的父级的父级）写一个 `workflow-library-<身份>.owner` 标记；
第二个进程读到**活 pid** 时打一条 WARNING（含「工作流库」与持有者 pid）。

本测试**不 import `server.instance_guard`**（今天它还不存在，import 会让整件在
收集期就报错）：只起真 `entry.main()`，从**日志面**判它有没有做检查。这样
"实现还没落地"表现为一条会 XPASS 的 xfail，而不是一个挡住整份收集的 ImportError。

## 造法（不占固定端口）

- 临时工作区 ×2、临时工作流库目录 ×1、临时 `STARDUST_LOG_DIR` ×1（两边共享；
  标记落在这个日志目录的父级）；
- 子进程走**真** `entry.main()` 的启动序列，只把 `create_app` / uvicorn / 监听 /
  boot 换成最小替身——守卫若存在，就在这条序列上被调用；
- ★ **不绑任何端口**（uvicorn 替身不监听）：本测试要的是"第二个进程起得来 ＋
  日志有警告"，HTTP 面另有 E2E。因此不会占用 8822 / 8823 / 8973 / 5313。
- 第一个进程在替身里写 `ready` 后**挂住**（保持 pid 活着），第二个进程起完即退；
  断言第二个进程的日志（`<STARDUST_LOG_DIR>/backend.log`）里那句话。

## 已知脆弱点（照实列出）

- 判据是**日志文本**（"工作流库"＋持有者 pid），不是结构化事件；实现若改了
  那句文案，本测试会保持 xfail（修了也不认账）。届时按 `instance_guard` 的新
  文案更新 `_WARNING_KEYWORD` 与 pid 断言。
- 两个进程共享同一个 `backend.log`（守卫的标记目录就是按它推出来的）。文件
  handler 是追加模式，测试只读第二个进程退出后的文件；若将来日志链改成
  "每次启动清空"，本测试仍读得到第二个进程自己那几行（它在自己启动后写入）。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SOURCE_ROOT = _REPO_ROOT / "src"

_STARTUP_TIMEOUT_SECONDS = 60
_FINISH_TIMEOUT_SECONDS = 60

#: 判据里那句可读警告的**关键词**。取"工作流库"而不是整句：文案可能微调，
#: 这件事（库被第二个进程共享）不会变。
_WARNING_KEYWORD = "工作流库"

#: 子进程脚本：走真 `entry.main()` 的启动序列，只替身掉与守卫无关的那些跳。
#: 参数：src、workspace、ready 文件、stop 文件、**pid 文件**、模式（hold/probe）。
#:
#: ★ pid 文件不是装饰：Windows 的 venv `python.exe` 是**启动器**，`Popen.pid`
#: 是启动器的 pid，而 `os.getpid()`（守卫写进标记的那个）是真解释器的 pid。
#: 断言"警告里带持有者 pid"必须拿后者。
_CHILD_SCRIPT = r'''
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

src = sys.argv[1]
workspace = Path(sys.argv[2])
ready_path = Path(sys.argv[3])
stop_path = Path(sys.argv[4])
pid_path = Path(sys.argv[5])
mode = sys.argv[6]
pid_path.write_text(str(os.getpid()), encoding="utf-8")
sys.path.insert(0, src)

from server import entry


class _CanvasService:
    """`entry.main` 只取 `workspace_dir` 与 `vault`（见 `main` 的 `app.state` 那一句）。"""

    def __init__(self) -> None:
        self.workspace_dir = workspace
        self.vault = object()


_app = SimpleNamespace(state=SimpleNamespace(canvas_service=_CanvasService()))

# 只留启动序列里与守卫有关的那一段；其余换成最小替身。
entry.create_app = lambda canvas_path, **kwargs: _app
entry.install_web_serving = lambda app: None
entry.start_workspace_watcher = lambda service: None
entry.boot_workspace = lambda service: None
entry.install_shutdown_handlers = lambda: {}
entry.dispose_workspace_watcher = lambda: None
entry.shutdown_workspace = lambda: None
# 守卫落地后 `entry.main` 会用这两跳；今天没有这两个名字，setattr 只是先摆好替身
# （不同工作区，本来也不会互相拒绝；这里替身是为了不让锁文件干扰 tmp 断言面）。
entry.acquire_workspace_lock = lambda canvas_path: object()
entry.release_workspace_lock = lambda handle: None


def fake_uvicorn_run(app, *, host=None, port=None, log_config=None):
    # ★ 不监听任何端口：就绪信号写在"启动序列已经跑完"之后。
    ready_path.write_text("ready", encoding="utf-8")
    if mode == "hold":
        while not stop_path.exists():
            time.sleep(0.05)


entry.uvicorn = SimpleNamespace(run=fake_uvicorn_run)
entry.main(workspace)
'''


def _child_env(log_dir: Path, library: Path) -> dict[str, str]:
    environment = dict(os.environ)
    previous = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = (
        str(_SOURCE_ROOT)
        if not previous
        else str(_SOURCE_ROOT) + os.pathsep + previous
    )
    environment["STARDUST_LOG_DIR"] = str(log_dir)
    environment["COMFYUI_WORKFLOW_DIR"] = str(library)
    return environment


def _spawn_child(
    script: Path,
    workspace: Path,
    ready_path: Path,
    stop_path: Path,
    pid_path: Path,
    mode: str,
    log_dir: Path,
    library: Path,
) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [
            sys.executable,
            str(script),
            str(_SOURCE_ROOT),
            str(workspace),
            str(ready_path),
            str(stop_path),
            str(pid_path),
            mode,
        ],
        cwd=str(_REPO_ROOT),
        env=_child_env(log_dir, library),
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )


def _wait_ready(
    process: subprocess.Popen[str], ready_path: Path, label: str
) -> None:
    deadline = time.monotonic() + _STARTUP_TIMEOUT_SECONDS
    while not ready_path.exists():
        if process.poll() is not None:
            output, _ = process.communicate()
            raise AssertionError(
                f"{label}在写出就绪信号前就退了（退出码 {process.returncode}）：\n{output}"
            )
        assert time.monotonic() < deadline, f"{label}没在 {_STARTUP_TIMEOUT_SECONDS}s 内就绪"
        time.sleep(0.02)


# ★ 修正说明（#35 划掉不删）：`xfail(strict=True)` 已摘——
# ~~D-06 已知缺口：工作流库没有单写者启动检查，第二个进程静默起得来、日志无警告；
# 接上 `check_workflow_library_single_writer` 后转绿 ⇒ strict XPASS，摘标记。~~
# 当前已实现（`server/instance_guard.py` + `entry.main` 启动序列）⇒ 本测试由
# "钉缺口"转为**正常测试**：第二个进程的日志里必须有那句可读警告。
def test_第二个进程共享同一个库_日志必须有一句可读警告(tmp_path: Path) -> None:
    """第一个进程活着时串行起第二个（不同工作区、同一库）⇒ 第二个日志带警告。

    判据：第二个进程的 `backend.log` 里至少一行同时含「工作流库」与第一个进程的 pid。

    ★ 测试名里**故意不出现**「工作流库」四个字：pytest 的 `tmp_path` 目录名由
    测试名派生，而 `[logging] log file: <tmp>/...` 那一行会把目录名按原值写进日志——
    关键词会被**路径**命中，断言就成了假阳性（真跑时踩过：警告行其实是日志落点行）。
    """
    library = tmp_path / "library"
    library.mkdir()
    run_dir = tmp_path / "run"
    log_dir = run_dir / "logs"
    log_dir.mkdir(parents=True)
    workspace_a = tmp_path / "ws-a"
    workspace_b = tmp_path / "ws-b"
    workspace_a.mkdir()
    workspace_b.mkdir()

    script = tmp_path / "child-entry-main.py"
    script.write_text(_CHILD_SCRIPT, encoding="utf-8")

    ready_a = tmp_path / "ready-a"
    stop_a = tmp_path / "stop-a"
    pid_a = tmp_path / "pid-a"
    first = _spawn_child(
        script, workspace_a, ready_a, stop_a, pid_a, "hold", log_dir, library
    )
    second: subprocess.Popen[str] | None = None
    try:
        _wait_ready(first, ready_a, "第一个进程")
        holder_pid = int(pid_a.read_text(encoding="utf-8"))

        ready_b = tmp_path / "ready-b"
        stop_b = tmp_path / "stop-b"
        pid_b = tmp_path / "pid-b"
        second = _spawn_child(
            script, workspace_b, ready_b, stop_b, pid_b, "probe", log_dir, library
        )
        second_output, _ = second.communicate(timeout=_FINISH_TIMEOUT_SECONDS)
        assert second.returncode == 0, (
            f"第二个进程起不来（退出码 {second.returncode}）：\n{second_output}"
        )

        log_path = log_dir / "backend.log"
        assert log_path.exists(), f"日志链没落盘：{sorted(log_dir.iterdir())}"
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        warning_lines = [
            line for line in log_text.splitlines() if _WARNING_KEYWORD in line
        ]
        assert warning_lines, (
            "第二个进程指向同一个工作流库，却没有任何可读警告——"
            "这正是 D-06：单写者前提无人检查。\n"
            f"第二个进程输出：\n{second_output}\n"
            f"日志尾部：\n{log_text[-4000:]}"
        )
        assert any(str(holder_pid) in line for line in warning_lines), (
            "警告里没有持有者 pid（第一个进程的解释器 pid="
            f"{holder_pid}）：{warning_lines}\n"
            "进程级友好提示必须能指到「谁占着库」"
        )
    finally:
        stop_a.write_text("stop", encoding="utf-8")
        try:
            first.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            first.kill()
            first.communicate(timeout=30)
