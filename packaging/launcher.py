"""打包入口：Nuitka 编译的顶层脚本（`src/server/entry.py` 没有 `__main__` 守卫）。

## 为什么必须有这个文件（账 119 实测，不是设计偏好）

`src/server/entry.py` 只有 `main(workspace, *, host, port)` 这个函数、**没有**
`if __name__ == "__main__"` 块——生产上它由 `启动工作台.bat` 那条内联
`python -c "from server.entry import main; main(...)"` 调起。Nuitka 编的是一个
**顶层脚本**，直接编 `entry.py` 出来的 exe **什么都不做**（账 119 坑清单第 1 条，
实测原话："现象：直接编 entry.py 出来的 exe 什么都不做"）。所以 launcher 是承重件。

## 用法

    canvas-gateway.exe <工作区目录 或 canvas.json 路径> [--host H] [--port P]
    canvas-gateway.exe --check-deps          # 只打印媒体依赖解析结果（JSON），不启动
    canvas-gateway.exe --mcp                 # 作为 stdio MCP 服务器运行（供产品脑连接）

工作区参数与 `启动工作台.bat` 同一口径：给目录就追加 `canvas.json`（目录不在就建，
与 .bat 的"首次双击自建数据目录"同款）；给文件路径就照用（父目录不在也建）。
端口缺省取 `entry.DEFAULT_PORT`——这里**不写死数字**（同一个数只该有一个出处）。

## 为什么不在这里做环境检查 / 端口探测

那是启动器（bat / Electron 外壳）的活，不是网关进程的活。本件只做一件事：
把 argv 翻译成 `entry.main(...)` 的一次调用。多做的事越多，打包面和排障面越大。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import traceback
from pathlib import Path

# 工作区清单文件名：与 `启动工作台.bat` 传给 `entry.main` 的那一串逐字一致（`.bat:138`）。
# Why 是常量不写字面量：两处各写一份，改一处漂一处（工程规范第 1 条）。
CANVAS_MANIFEST_NAME = "canvas.json"

# 依赖自检开关（2026-10-17）：不启动服务，只把 ffmpeg/ffprobe 的解析结果打一行
# JSON。裸包探针靠它证明"真空环境里程序拿到的是包内那份"，客户端排障也可以先跑它。
DEPS_CHECK_FLAG = "--check-deps"
DEPS_JSON_PREFIX = "[canvas-gateway][deps] "
VERSION_PROBE_TIMEOUT_SECONDS = 10

# MCP 模式开关（P-226，2026-10-28）：同一随包 exe 把自己切成 stdio MCP 服务器，
# 由产品脑（opencode）拉起。Why 不另编一个 exe：MCP server 与网关共用同一套
# Python 依赖与包内资源；多编一个 exe 只多一条会漂的构建/布局路径。
MCP_FLAG = "--mcp"


def _check_dependencies() -> int:
    """解析并试跑 ffmpeg / ffprobe，把证据打一行 JSON；全可用回 0，否则回 2。

    **只 import 解析层**（`canvas.ffmpeg_tools`），不 import `server.entry`：
    自检不该拉起数据库/监听端口，也不该因为工作区坏了而答不出"媒体工具在哪"。
    """
    from canvas.ffmpeg_tools import (
        ENV_FFMPEG_PATH,
        ENV_FFPROBE_PATH,
        TOOL_FFMPEG,
        TOOL_FFPROBE,
        configured_path,
    )

    report: dict[str, dict[str, object]] = {}
    all_ok = True
    for tool, env_name in ((TOOL_FFMPEG, ENV_FFMPEG_PATH), (TOOL_FFPROBE, ENV_FFPROBE_PATH)):
        resolved = configured_path(tool)
        entry: dict[str, object] = {"env": env_name, "path": resolved, "ok": False}
        if resolved is not None:
            try:
                completed = subprocess.run(  # noqa: S603 —— 参数是列表，不经 shell
                    [resolved, "-version"],
                    capture_output=True,
                    text=True,
                    timeout=VERSION_PROBE_TIMEOUT_SECONDS,
                    check=False,
                )
                entry["ok"] = completed.returncode == 0
                lines = (completed.stdout or completed.stderr).splitlines()
                entry["version"] = lines[0] if lines else ""
            except OSError as error:
                # 解析到了但跑不起来（权限/坏文件）也是证据；不让自检自己炸。
                entry["error"] = str(error)
        report[tool] = entry
        all_ok = all_ok and bool(entry["ok"])

    # ensure_ascii 缺省 True：本 exe 可能被重定向到 GBK 控制台（同主横幅那条理由）。
    print(DEPS_JSON_PREFIX + json.dumps(report), flush=True)
    if not all_ok:
        print(
            DEPS_JSON_PREFIX + "one or more media tools are unavailable; see the JSON above",
            flush=True,
        )
    return 0 if all_ok else 2


def _resolve_workspace(raw: str) -> Path:
    """把 argv 给的那一个路径翻译成 `entry.main` 要的清单路径。

    判据是**后缀**而不是"文件存不存在"：首次运行时目录与清单都还不存在，
    "不存在就当文件"会把用户给的目录名当成一个没有后缀的文件、建出个怪文件。
    """
    target = Path(raw)
    if target.suffix.lower() != ".json":
        target = target / CANVAS_MANIFEST_NAME
    # 目录不在就建（与 .bat 的 `if not exist "%WS%" mkdir "%WS%"` 同一口径）：
    # 首次运行的机器上这个目录一定不在，这不是错误、是正常首启。
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _run_mcp() -> int:
    """把本 exe 切成 stdio MCP 服务器。

    Why 函数内 import：MCP 模式不加载 `server.entry`（不拉数据库/监听端口），
    也不让 `--help`/`--check-deps` 为这一条多付启动成本。
    """
    from mcp_server.__main__ import main as run_mcp_server

    return run_mcp_server()


def main(argv: list[str] | None = None) -> int:
    # MCP 模式先分流：它不需要工作区，也不该 import 网关入口。
    raw_argv = sys.argv[1:] if argv is None else argv
    if MCP_FLAG in raw_argv:
        return _run_mcp()

    # Why 函数内 import（不顶层 import）：`server.entry` 一连串 import 会拉起
    # canvas 全包（含迁移发现、SQLite 栈）——argparse 报错/`--help` 这类路径
    # 不该因此变慢或变脆。Nuitka 侧不受影响（静态跟随照样把它编进去）。
    from server.entry import DEFAULT_HOST, DEFAULT_PORT, main as run_gateway

    parser = argparse.ArgumentParser(
        prog="canvas-gateway",
        description="canvas-core gateway (packaged)",
    )
    parser.add_argument(
        "workspace",
        nargs="?",
        help="workspace directory, or a path to canvas.json (omit only with --check-deps or --mcp)",
    )
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        DEPS_CHECK_FLAG,
        dest="check_deps",
        action="store_true",
        help="print resolved ffmpeg/ffprobe paths as JSON and exit (0 = both runnable)",
    )
    parser.add_argument(
        MCP_FLAG,
        dest="mcp",
        action="store_true",
        help="run as a stdio MCP server instead of the HTTP gateway",
    )
    args = parser.parse_args(argv)

    if args.check_deps:
        return _check_dependencies()
    if args.mcp:
        return _run_mcp()
    if not args.workspace:
        parser.error("workspace is required unless --check-deps or --mcp is given")

    workspace = _resolve_workspace(args.workspace)
    # ASCII-only 横幅：本 exe 会被双击/被脚本重定向到 GBK 控制台，中文横幅在
    # 936 码页下会撞 UnicodeEncodeError（.bat 头注记过同族的坑）。启动提示不值得冒这个险。
    print(f"[canvas-gateway] workspace={workspace} host={args.host} port={args.port}", flush=True)
    try:
        run_gateway(workspace, host=args.host, port=args.port)
    except Exception:  # noqa: BLE001 —— 顶层的最后一道：打全栈再给非零码，绝不静默退出
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
