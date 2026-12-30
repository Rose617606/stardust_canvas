"""裸包探针：在**不依赖仓库路径**的目录里，把打包产物起一次、留证据。

## 它回答什么

「装到一台没有我们开发环境的机器上，起得来？」——本脚本把 <dist> **拷到仓库外的
干净目录**、清掉 PYTHONPATH/PYTHONHOME/FFMPEG_PATH/FFPROBE_PATH/STARDUST_* 与 PATH 里的
Python/ffmpeg 项、在干净 cwd 下启动，然后按顺序记录：命令 / 输出 / 耗时 / 产物
sha256 / 失败时的原话。

★ 2026-10-17（随包定案）加了一跳：启动前先跑 `canvas-gateway.exe --check-deps`，
把**程序自己解析到的** ffmpeg/ffprobe 路径录进 `dependencies`，并判
`ffmpeg_bundled` / `ffprobe_bundled`（解析结果落在 dist 内）与 `*_runs`（`-version`
真能跑）。只查"dist 里有没有文件"不算验过——文件在 ≠ 程序找得到。

## 它与"真干净机"的差距（如实写在记录里，别当免检牌）

本机**装着 Python 3.14**——脚本只能（a）清掉会"偷偷帮忙"的 env、（b）把 PATH 里
含 `python`/`.venv` 的项摘掉，**不能**证明"没有 Python 的机器上也行"。这条差距是
账 119 登记过的同一格（"没在没装 Python 的干净机跑"），本探针不替它销账。

## 用法

    .venv\\Scripts\\python.exe packaging\\probe_bare.py --dist-dir <产出目录>\\launcher.dist

记录落 <repo>\\packaging\\probe-records\\<时间戳>\\（markdown + json）。
退出码：0 = 起得来（就绪 + 关键端点 200）；1 = 卡住（记录里带卡点原话）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

# ── 记录与判据里的常量（工程规范第 1 条：不写魔法值）────────────────────────
EXE_NAME = "canvas-gateway.exe"
HEALTH_READY_PATH = "/api/health/ready"
HEALTH_LIVE_PATH = "/api/health/live"
CANVAS_PATH = "/api/canvas"
CANVAS_API_PREFIXED_PATH = "/canvas-api/api/canvas"  # 前端实际走的那条（前缀剥离）
# 账 119 坑②那条路由：当时 `.sql` 没随包 ⇒ 这里 503、
# stderr 逐字 `[WinError 3] 系统找不到指定的路径。'…\canvas\asset_center\migrations'`。
# 本探针把它当**必测项**：这条 200 才算"数据文件随包"那一格真的合上了。
ASSET_CENTER_ENTITIES_PATH = "/api/asset-center/entities"
ROOT_PATH = "/"
HTTP_TIMEOUT_SECONDS = 5.0
READY_TIMEOUT_SECONDS = 60.0        # 与 启动工作台.bat 的后端 60s 同口径
POLL_INTERVAL_SECONDS = 0.5
GRACEFUL_EXIT_TIMEOUT_SECONDS = 30.0
LOG_DIR_ENV = "STARDUST_LOG_DIR"
WEB_DIST_ENV = "STARDUST_WEB_DIST_DIR"
# 资产库根：不指代理的话缺省会落到用户目录（账 119 记过"打开过 ~/StardustCanvas/.asset-center"
# 那件事）——探针不许碰用户真目录，指到探针根下。
ASSET_CENTER_DIR_ENV = "STARDUST_ASSET_CENTER_DIR"
DEFAULT_PORT = 8611                 # 避开 8001/8002 与启动工作台 8600/8601
# 依赖自检开关（打包入口 `launcher.py` 的 `--check-deps`）：返回解析结果 JSON。
DEPS_CHECK_FLAG = "--check-deps"
DEPS_JSON_PREFIX = "[canvas-gateway][deps] "
DEPS_CHECK_TIMEOUT_SECONDS = 60.0

# 会被"开发机碰巧装过"带进来的 env：子进程环境里一律先摘掉（判据 = 前缀/名单）。
# ★ 2026-10-17（随包定案）：FFMPEG_PATH/FFPROBE_PATH 也必须摘——否则探针可能
#   悄悄用开发机指的那份，验不出"包内那份是否生效"。
ENV_KEYS_TO_STRIP = ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "FFMPEG_PATH", "FFPROBE_PATH")
ENV_PREFIX_TO_STRIP = "STARDUST_"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def http_get(url: str) -> dict:
    """抓一次 URL，把"成没成、多大、多久、开头是什么"照原样带回来（不抛、不猜）。"""
    started = time.monotonic()
    try:
        with urllib.request.urlopen(url, timeout=HTTP_TIMEOUT_SECONDS) as response:
            body = response.read(4096)
            return {
                "url": url,
                "ok": True,
                "status": response.status,
                "content_type": response.headers.get("Content-Type", ""),
                "bytes_read": len(body),
                "seconds": round(time.monotonic() - started, 3),
                "head": body[:200].decode("utf-8", errors="replace"),
            }
    except urllib.error.HTTPError as error:
        return {
            "url": url, "ok": False, "status": error.code, "error": f"HTTPError: {error}",
            "seconds": round(time.monotonic() - started, 3),
        }
    except Exception as error:  # noqa: BLE001 —— 连接被拒/超时/协议错都算"这一次没成"，
        # 记录要的是原话，不是分类（纪律 #7：不静默，也不吞形状）。
        return {
            "url": url, "ok": False, "status": None, "error": f"{type(error).__name__}: {error}",
            "seconds": round(time.monotonic() - started, 3),
        }


def build_clean_env(probe_root: Path, dist_dir: Path, set_web_dist_env: bool) -> tuple[dict, list[str]]:
    """给子进程一份干净环境：摘掉开发机的 Python/STARDUST_* 与 PATH 里的 Python 项。"""
    env = dict(os.environ)
    stripped: list[str] = []
    for key in ENV_KEYS_TO_STRIP:
        if key in env:
            stripped.append(key)
            env.pop(key, None)
    for key in [k for k in env if k.startswith(ENV_PREFIX_TO_STRIP)]:
        # 开发机的 STARDUST_*（workspace/generation/dist 等）一律不带进裸包探针——
        # 它们正是"开发环境帮忙"的那一类变量。
        stripped.append(key)
        env.pop(key, None)
    kept_path_entries = []
    for part in env.get("PATH", "").split(os.pathsep):
        lowered = part.lower()
        if not part:
            continue
        # ffmpeg/ffprobe 项也摘：随包定案的判据是"真空环境里程序自己找到包内那份"，
        # PATH 上那份是开发机的拐杖（本机实测 PATH 上有 D:\software\FFmpeg\...）。
        if "python" in lowered or ".venv" in lowered or "ffmpeg" in lowered or "ffprobe" in lowered:
            stripped.append(f"PATH 项: {part}")
            continue
        kept_path_entries.append(part)
    env["PATH"] = os.pathsep.join(kept_path_entries)

    log_dir = probe_root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    # 日志落探针目录（不落开发机的 %APPDATA%）——顺带让"文件链起没起"可验。
    env[LOG_DIR_ENV] = str(log_dir)
    # 静态面：缺省按**显式 env** 这条文档口径给；对照组（--no-web-dist-env）不给，
    # 看 `install_web_serving` 的 `__file__` 兜底能不能自己找到随包 web/dist。
    if set_web_dist_env:
        env[WEB_DIST_ENV] = str(dist_dir / "web" / "dist")
    else:
        stripped.append(f"{WEB_DIST_ENV}（本次刻意不给：对照组）")
    env[ASSET_CENTER_DIR_ENV] = str(probe_root / "asset-center")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    return env, stripped


def _resolved_under(entry: dict | None, root: Path) -> bool:
    """解析结果是否落在指定根目录下（"用的是包内那份"的硬判据）。"""
    if not isinstance(entry, dict):
        return False
    raw_path = entry.get("path")
    if not isinstance(raw_path, str) or not raw_path:
        return False
    try:
        return Path(raw_path).resolve().is_relative_to(root.resolve())
    except OSError:
        return False


def check_dependencies(exe_path: Path, cwd: Path, env: dict) -> dict:
    """跑一次 `--check-deps`：把"程序解析到哪一份、能不能跑"录成证据。

    Why 不只看"dist 里有没有那两个文件"：文件在 ≠ 程序找得到。这一跳问的是
    **程序自己的解析结果**（`canvas.ffmpeg_tools.configured_path` 的答案），
    再用 `is_relative_to(dist)` 判"是不是包内那份"。
    """
    argv = [str(exe_path), DEPS_CHECK_FLAG]
    result: dict = {
        "argv": argv,
        "returncode": None,
        "ffmpeg": None,
        "ffprobe": None,
        "error": None,
    }
    started = time.monotonic()
    try:
        completed = subprocess.run(  # noqa: S603 —— 参数是列表，不经 shell
            argv,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=DEPS_CHECK_TIMEOUT_SECONDS,
            check=False,
        )
        result["returncode"] = completed.returncode
        result["stdout_tail"] = completed.stdout[-2000:]
        result["stderr_tail"] = completed.stderr[-2000:]
        for line in completed.stdout.splitlines():
            if not line.startswith(DEPS_JSON_PREFIX):
                continue
            try:
                parsed = json.loads(line[len(DEPS_JSON_PREFIX):])
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                result["ffmpeg"] = parsed.get("ffmpeg")
                result["ffprobe"] = parsed.get("ffprobe")
                break
    except (OSError, subprocess.SubprocessError) as error:
        # 自检本身失败也是证据（exe 起不来/不支持这个开关），照原话记。
        result["error"] = f"{type(error).__name__}: {error}"
    result["seconds"] = round(time.monotonic() - started, 3)
    return result


def wait_ready(base_url: str, timeout: float) -> tuple[bool, float, dict]:
    """轮询 `/api/health/ready` 直到 200；带回最后一次探测的形状与耗时。"""
    started = time.monotonic()
    last: dict = {}
    while time.monotonic() - started < timeout:
        last = http_get(base_url + HEALTH_READY_PATH)
        if last.get("ok") and last.get("status") == 200:
            return True, round(time.monotonic() - started, 3), last
        time.sleep(POLL_INTERVAL_SECONDS)
    return False, round(time.monotonic() - started, 3), last


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="probe_bare", description="bare-package probe")
    parser.add_argument("--dist-dir", required=True, help="构建产出的 launcher.dist 目录")
    # ★ help 里别写 `%`：argparse 的 help 走 `%` 格式化，`%T` 会当场 ValueError
    # （本脚本首跑实测踩到，改成尖括号记法）。
    parser.add_argument("--root", default=None, help="干净根目录（缺省 <TEMP>\\bare-probe-<时间戳>）")
    parser.add_argument("--record-dir", default=None, help="记录落点（缺省 packaging\\probe-records）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--keep", action="store_true", help="跑完不清理进程（排障用）")
    # 对照组开关：不给 STARDUST_WEB_DIST_DIR，看静态面靠 `install_web_serving` 的
    # `__file__` 兜底能不能自己找到 web/dist（判"产物是否依赖仓库路径"的那一格）。
    parser.add_argument("--no-web-dist-env", action="store_true",
                        help="不给 STARDUST_WEB_DIST_DIR（测 `__file__` 兜底那条路）")
    # 布局对照：把 web/dist 额外摆到 dist 的**上一级**（<product>\web\dist）。
    # Why 这一格存在：Nuitka standalone 的 `__file__` 是 runtime 模式——编译模块的
    # `__file__` 落在 dist 里、按源码树的层级展开 ⇒ `parents[2]` 指向 dist 的上一级。
    # 这一摆法就是拿布局去迎合那个解析，用来**证伪/证实**"不加 env 也能起界面"。
    parser.add_argument("--stage-web-at-parent", action="store_true",
                        help="额外把 web/dist 摆到 dist 上一级（<product>\\web\\dist）")
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[2]
    source_dist = Path(args.dist_dir).resolve()
    exe_source = source_dist / EXE_NAME
    if not exe_source.is_file():
        print(f"[probe] 产物 exe 不在：{exe_source}", file=sys.stderr)
        return 1

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    probe_root = Path(args.root) if args.root else Path(os.environ.get("TEMP", ".")) / f"bare-probe-{stamp}"
    record_root = Path(args.record_dir) if args.record_dir else Path(__file__).resolve().parent / "probe-records"
    record_dir = record_root / stamp

    # 干净性的第一条硬判据：探针根目录必须在仓库外（在仓内 = 探针自己把仓库路径带进去了）。
    if str(repo_root).lower() in str(probe_root.resolve()).lower():
        print(f"[probe] 拒绝：探针根目录落在仓库内（{probe_root}）", file=sys.stderr)
        return 1

    record: dict = {
        "probe": "bare-package",
        "stamp": stamp,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "probe_root": str(probe_root),
        "source_dist": str(source_dist),
        "repo_root": str(repo_root),
        "exe_sha256": sha256_of(exe_source),
        "exe_bytes": exe_source.stat().st_size,
        "steps": [],
    }
    process: subprocess.Popen | None = None
    exit_code = 1

    def note(step: str, **facts) -> None:
        record["steps"].append({"step": step, **facts})
        print(f"[probe] {step}: " + json.dumps(facts, ensure_ascii=False)[:300])

    try:
        # ── 1. 备料：把 dist 拷到干净根目录（此后一切都在仓库外发生）────────
        if probe_root.exists():
            shutil.rmtree(probe_root)
        product_dir = probe_root / "product"
        staged_dist = product_dir / source_dist.name
        shutil.copytree(source_dist, staged_dist)
        workspace_dir = probe_root / "workspace" / "fresh-user"  # 故意不预建，测首启自建
        if args.stage_web_at_parent:
            # 布局对照：web/dist 摆到 dist 上一级（`__file__` 兜底按 parents[2] 找的那一格）。
            shutil.copytree(staged_dist / "web" / "dist", product_dir / "web" / "dist")
        note("staged", staged_dist=str(staged_dist), workspace_dir=str(workspace_dir),
             web_at_parent=bool(args.stage_web_at_parent))
        staged_exe = staged_dist / EXE_NAME
        record["staged_exe_sha256"] = sha256_of(staged_exe)

        # ── 2. 环境：干净 env（摘掉开发机的 Python/STARDUST_*）───────────────────
        env, stripped = build_clean_env(probe_root, staged_dist, set_web_dist_env=not args.no_web_dist_env)
        note("env-cleaned", stripped=stripped, stardust_log_dir=env[LOG_DIR_ENV],
             web_dist=env.get(WEB_DIST_ENV, "(未给：对照组)"))

        # ── 2b. 依赖自检：真空环境里程序解析到的是不是包内那份 ─────────────
        # `build_clean_env` 已摘掉 FFMPEG_PATH/FFPROBE_PATH 与 PATH 上的 ffmpeg 项；
        # 这一跳如果还指向 dist 内的 vendor/ffmpeg，就证明"随包 + 按索引找"成立。
        dependencies = check_dependencies(staged_exe, staged_dist, env)
        record["dependencies"] = dependencies
        note(
            "dependencies",
            returncode=dependencies["returncode"],
            ffmpeg_path=(dependencies["ffmpeg"] or {}).get("path"),
            ffprobe_path=(dependencies["ffprobe"] or {}).get("path"),
            error=dependencies["error"],
        )

        # ── 3. 起进程：cwd = dist，命令原样入录 ─────────────────────────────
        command = [str(staged_exe), str(workspace_dir), "--host", "127.0.0.1", "--port", str(args.port)]
        stdout_path = probe_root / "stdout.log"
        stderr_path = probe_root / "stderr.log"
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP  # 收 CTRL_BREAK 用（优雅退出那一格）
        launch_started = time.monotonic()
        with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
            process = subprocess.Popen(
                command, cwd=str(staged_dist), env=env,
                stdout=out, stderr=err, creationflags=creationflags,
            )
        record["command"] = " ".join(command)
        note("launched", pid=process.pid, cwd=str(staged_dist))

        # ── 4. 等就绪 ───────────────────────────────────────────────────────
        base_url = f"http://127.0.0.1:{args.port}"
        ready, ready_seconds, last_probe = wait_ready(base_url, READY_TIMEOUT_SECONDS)
        record["time_to_ready_seconds"] = ready_seconds
        record["total_launch_to_ready_seconds"] = round(time.monotonic() - launch_started, 3)
        if ready:
            record["ready_probe"] = last_probe
            note("ready", seconds=ready_seconds, total=record["total_launch_to_ready_seconds"])
        else:
            note("NOT-READY", waited_seconds=ready_seconds, last_probe=last_probe)
            record["stderr_tail"] = stderr_path.read_text("utf-8", errors="replace")[-4000:]
            record["stdout_tail"] = stdout_path.read_text("utf-8", errors="replace")[-2000:]
            # 起不来也是产出：原话整段抄进记录、退出码非 0，不硬凑。
            exit_code = 1
            return _finish(record, record_dir, process, exit_code, args.keep)

        # ── 5. 端点探针（主路径）────────────────────────────────────────────
        probes = {}
        for name, path in (
            ("health_live", HEALTH_LIVE_PATH),
            ("health_ready", HEALTH_READY_PATH),
            ("canvas", CANVAS_PATH),
            ("canvas_prefixed", CANVAS_API_PREFIXED_PATH),
            ("asset_center_entities", ASSET_CENTER_ENTITIES_PATH),
            ("ui_root", ROOT_PATH),
        ):
            probes[name] = http_get(base_url + path)
        record["probes"] = probes
        note("probes", **{k: v.get("status") for k, v in probes.items()})

        # ── 6. 副作用与产物核对 ─────────────────────────────────────────────
        workspace_files = sorted(
            str(p.relative_to(probe_root)) for p in workspace_dir.rglob("*") if p.is_file()
        ) if workspace_dir.exists() else []
        log_dir = Path(env[LOG_DIR_ENV])
        log_files = sorted(str(p.name) for p in log_dir.rglob("*") if p.is_file()) if log_dir.exists() else []
        record["workspace_files_created"] = workspace_files[:40]
        record["log_files_created"] = log_files
        run_state = log_dir / "run-state.json"
        record["run_state_started"] = run_state.read_text("utf-8") if run_state.is_file() else None
        note("artifacts", workspace_files=len(workspace_files), log_files=log_files)

        # ── 7. 优雅退出：CTRL_BREAK（账 119 验过这条路；这里重验一次）────────
        shutdown_note: dict = {"method": "CTRL_BREAK_EVENT"}
        try:
            process.send_signal(signal.CTRL_BREAK_EVENT)
            try:
                code = process.wait(timeout=GRACEFUL_EXIT_TIMEOUT_SECONDS)
                shutdown_note.update({"exited": True, "exit_code": code})
            except subprocess.TimeoutExpired:
                shutdown_note.update({"exited": False, "note": "CTRL_BREAK 后未在时限内退出"})
        except Exception as error:  # noqa: BLE001 —— 没有控制台/权限不够等都落这里
            shutdown_note.update({"method": "CTRL_BREAK_EVENT 失败", "error": f"{type(error).__name__}: {error}"})
        if process.poll() is None and not args.keep:
            process.terminate()
            try:
                process.wait(timeout=10)
                shutdown_note["fallback"] = "terminate()"
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
                shutdown_note["fallback"] = "kill()"
        # 退出后：崩溃判定的终态文件（endedAt 在 = 走了"干净退出"那一支）
        if run_state.is_file():
            shutdown_note["run_state_after_exit"] = json.loads(run_state.read_text("utf-8"))
        record["shutdown"] = shutdown_note
        note("shutdown", **shutdown_note)

        # ── 8. 判据汇总 ─────────────────────────────────────────────────────
        ui = probes["ui_root"]
        record["verdict"] = {
            "ready": bool(ready),
            "health_live_200": probes["health_live"].get("status") == 200,
            "canvas_200": probes["canvas"].get("status") == 200,
            "canvas_prefixed_200": probes["canvas_prefixed"].get("status") == 200,
            # 账 119 坑②：这条不是"顺手多测一条"——它正是"迁移 .sql 有没有随包"的判据。
            "asset_center_200": probes["asset_center_entities"].get("status") == 200,
            "ui_served_html": bool(ui.get("ok")) and "text/html" in ui.get("content_type", ""),
            # 2026-10-17（随包定案）：判据 = **程序解析到的路径落在 dist 内** 且 **-version 能跑**。
            # 只看"dist 里有没有文件"不够——文件在 ≠ 程序找得到。
            "ffmpeg_bundled": _resolved_under(dependencies.get("ffmpeg"), staged_dist),
            "ffprobe_bundled": _resolved_under(dependencies.get("ffprobe"), staged_dist),
            "ffmpeg_runs": bool((dependencies.get("ffmpeg") or {}).get("ok")),
            "ffprobe_runs": bool((dependencies.get("ffprobe") or {}).get("ok")),
            "graceful_exit": bool(shutdown_note.get("exited")) and shutdown_note.get("exit_code") == 0,
        }
        all_green = all(record["verdict"].values())
        exit_code = 0 if all_green else 1
        return _finish(record, record_dir, process, exit_code, args.keep)

    except Exception as error:  # noqa: BLE001 —— 探针自身炸了也是证据：记原话、非零退出
        record["probe_error"] = f"{type(error).__name__}: {error}"
        return _finish(record, record_dir, process, 1, args.keep)


def _finish(record: dict, record_dir: Path, process, exit_code: int, keep: bool) -> int:
    """收尾：确保没有残留进程（除非 --keep）、落 markdown + json 记录。"""
    if process is not None and process.poll() is None and not keep:
        process.kill()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
    record["finished_at"] = datetime.now().isoformat(timespec="seconds")
    record["exit_code"] = exit_code
    record_dir.mkdir(parents=True, exist_ok=True)
    (record_dir / "probe-record.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = [
        f"# 裸包探针记录 {record['stamp']}",
        "",
        f"- 产物: `{record['source_dist']}`",
        f"- exe sha256: `{record['exe_sha256']}`（{record['exe_bytes']} B）",
        f"- 探针根目录: `{record['probe_root']}`",
        f"- 命令: `{record.get('command', '(未起)')}`",
        f"- 就绪耗时: {record.get('time_to_ready_seconds', 'n/a')} s",
        f"- 退出码: {exit_code}",
        "",
        "## 逐步事实",
        "",
    ]
    for step in record["steps"]:
        lines.append(f"- `{step['step']}`: " + json.dumps(
            {k: v for k, v in step.items() if k != "step"}, ensure_ascii=False)[:500])
    if record.get("dependencies"):
        lines += ["", "## 依赖自检（`--check-deps`）", "", "```json",
                  json.dumps(record["dependencies"], ensure_ascii=False, indent=2), "```"]
    if record.get("verdict"):
        lines += ["", "## 判据", "", "```json",
                  json.dumps(record["verdict"], ensure_ascii=False, indent=2), "```"]
    if record.get("stderr_tail"):
        lines += ["", "## stderr（原话末段）", "", "```", record["stderr_tail"], "```"]
    (record_dir / "probe-record.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\n[probe] 记录落盘: {record_dir}\\probe-record.md")
    print(f"[probe] 退出码 {exit_code}；判据: " + json.dumps(record.get("verdict", {}), ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
