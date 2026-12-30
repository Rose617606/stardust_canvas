r"""D-02 接缝红测：`anchor-project-asset` 并发读改写丢更新（2026-10-19，2c）。

## 这条证什么

真 `server.entry.main` ＋ 真 HTTP ＋ 真 SQLite：两发并发 `POST
/api/files/anchor-project-asset`，两发都必须回 **201**，且 201 的回体必须是成功
（`ok:true`、`anchored` 含本 asset、无 `errors`）；两发都成功后，**两条账本行都必须
留下**。当前产品契约只接 201（路由固定 201、前端按 201 消费、strict xfail 哨兵断
两行），**409 不是合法出口**；改 409 就是改产品契约，本测试不把它当修法。

## 为什么今天是红

`canvas/project_assets.py::anchor_ledgered` 的顺序是：

    load_anchor_rows(vault)        # 读整块（拿副本）
    → upsert_anchor(rows, ...)     # 只改内存里的这一份
    → save_anchor_rows(vault, rows)  # 整块替换写回

两发并发时，两发都读到同一份旧账本（各自只有自己的新行），后写者把先写者的
整块盖掉 ⇒ 末态只剩一行。接口两发都回 201，不报冲突，属于静默丢更新。

## 确定性栅栏放在哪

测试侧在**服务进程的 bootstrap** 里包一层 `Vault.project_asset_anchors`
（`load_anchor_rows` 唯一读口）：读到旧账本后，两发在 `threading.Barrier(2)`
上会合，等两边都读完才放行。这样“交错”不是靠碰运气，而是被钉死。栅栏只在
arm 文件存在时生效，服务启动/对账阶段不会被它挡住。

## 预期红与收口后

- 今天：两边读到 `{}`，各自写一行，末态一条 ⇒ 本文件在“末态两条”处红；
- 收口后（复合写口或把读改写整段圈进同一临界区）：第二条要么不再走公开读口，
  要么被锁挡住；栅栏超时被吞掉后它读到已含第一条的块 ⇒ 两条都在 ⇒ 转绿。
  那时删掉本文件的红说明、或按 e1 口径改记。

## 不证明

- 不证明 ComfyUI/生成链；不证明跨进程（本测是同一服务进程内的两个 HTTP 请求）；
- 不证明 D-01（工作流库同名导入）或 D-10（路径穿越）；
- 不证明“真实世界不加栅栏也丢”——栅栏只负责把窗口钉死，不等价于活度测量。

## 隔离

工作区、`STARDUST_DATA_DIR`、日志全部在 pytest `tmp_path` 下；ComfyUI 指到
`127.0.0.1:9`（连接拒绝，不会被访问）；不碰用户真实目录、不占 GPU、不改产品。
"""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from pathlib import Path
from typing import Any

import httpx

# 本文件在 `<repo>/tests/seam/` 下；parents[2] = `仓库根`。
REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIR = REPO_ROOT / "src"
# Why 允许覆盖：`.venv` 可能只是文档闸的精简环境（缺 fastapi/anyio/click）；
# 接缝全量必须用与 pytest 同一套依赖的解释器起真服务（缺省＝当前解释器）。
VENV_PYTHON = Path(
    os.environ.get("SEAM_SERVER_PYTHON") or sys.executable
).resolve()

ANCHOR_API_PATH = "/api/files/anchor-project-asset"
READY_API_PATH = "/api/canvas"
PROJECT_FOLDER = "proj"
ASSET_IDS = ("asset-a", "asset-b")
ANCHOR_FILENAME_TEMPLATE = "{asset_id}.png"
ANCHOR_TABLE = "project_asset_anchors"
ANCHOR_DB_RELATIVE_PATH = Path(".stardust") / "index.sqlite"

SERVER_READY_TIMEOUT_SECONDS = 120.0
READY_POLL_SECONDS = 0.1
HTTP_TIMEOUT_SECONDS = 30.0
BARRIER_TIMEOUT_SECONDS = 15.0
THREAD_JOIN_TIMEOUT_SECONDS = 60.0
DB_READ_TIMEOUT_SECONDS = 10.0
DB_READ_POLL_SECONDS = 0.05
FREE_PORT_HOST = "127.0.0.1"

# 服务进程内的确定性栅栏。只在 arm 文件出现后生效；两发各读一次旧账本后在此会合。
# 把这段写成独立文件而不是改产品：测试侧钩子，产品零改动。
BOOTSTRAP_SOURCE = r'''
import json
import os
import threading
from pathlib import Path

from canvas import vault as vault_module

_ARM_FILE = Path(os.environ["D02_ARM_FILE"])
_READ_LOG = Path(os.environ["D02_READ_LOG"])
_BARRIER_TIMEOUT = float(os.environ["D02_BARRIER_TIMEOUT"])
_barrier = threading.Barrier(2)
_log_lock = threading.Lock()
_original_read = vault_module.Vault.project_asset_anchors


def _read_with_barrier(self):
    rows = _original_read(self)
    if _ARM_FILE.exists():
        with _log_lock:
            with _READ_LOG.open("a", encoding="utf-8") as handle:
                handle.write(
                    json.dumps(
                        {"thread": threading.get_ident(), "keys": sorted(rows)},
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        try:
            _barrier.wait(timeout=_BARRIER_TIMEOUT)
        except threading.BrokenBarrierError:
            # 收口后的合法形状：第二条被挡在临界区外，栅栏等超时了。
            pass
    return rows


vault_module.Vault.project_asset_anchors = _read_with_barrier

from server.entry import main  # noqa: E402

main(Path(os.environ["D02_CANVAS_JSON"]), port=int(os.environ["D02_PORT"]))
'''


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind((FREE_PORT_HOST, 0))
        return int(sock.getsockname()[1])


def _read_log_tail(log_path: Path, lines: int = 60) -> str:
    try:
        content = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        return f"<日志读不到: {log_path}: {error}>"
    return "\n".join(content.splitlines()[-lines:])


def _wait_ready(process: subprocess.Popen[bytes], base_url: str, log_path: Path) -> None:
    deadline = time.monotonic() + SERVER_READY_TIMEOUT_SECONDS
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError(
                f"服务进程提前退出（code={process.returncode}）——日志尾：\n"
                f"{_read_log_tail(log_path)}"
            )
        try:
            with httpx.Client(timeout=5.0) as client:
                response = client.get(f"{base_url}{READY_API_PATH}")
            if response.status_code == HTTPStatus.OK:
                return
            last_error = AssertionError(
                f"就绪探针回 {response.status_code}: {response.text[:200]}"
            )
        except httpx.HTTPError as error:
            last_error = error
        time.sleep(READY_POLL_SECONDS)
    raise AssertionError(
        f"服务 {SERVER_READY_TIMEOUT_SECONDS}s 内未就绪（{last_error}）——日志尾：\n"
        f"{_read_log_tail(log_path)}"
    )


def _start_server(tmp_path: Path) -> tuple[subprocess.Popen[bytes], str, Path, Path, Path, Path]:
    """起真 `server.entry.main` 子进程；返回进程、地址、arm/读日志、服务日志、工作区。"""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log_path = tmp_path / "server.log"
    arm_file = tmp_path / "d02.arm"
    read_log = tmp_path / "d02-reads.jsonl"
    bootstrap_path = tmp_path / "d02_bootstrap.py"
    bootstrap_path.write_text(BOOTSTRAP_SOURCE, encoding="utf-8")

    port = _free_port()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SOURCE_DIR)
    env["STARDUST_DATA_DIR"] = str(tmp_path / "hub")
    env["STARDUST_LOG_DIR"] = str(tmp_path / "logs")
    env["COMFYUI_BASE_URL"] = "http://127.0.0.1:9"
    env["D02_ARM_FILE"] = str(arm_file)
    env["D02_READ_LOG"] = str(read_log)
    env["D02_CANVAS_JSON"] = str(workspace / "canvas.json")
    env["D02_PORT"] = str(port)
    env["D02_BARRIER_TIMEOUT"] = str(BARRIER_TIMEOUT_SECONDS)

    with log_path.open("wb") as log_handle:
        process = subprocess.Popen(
            [str(VENV_PYTHON), str(bootstrap_path)],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
        )
    base_url = f"http://{FREE_PORT_HOST}:{port}"
    _wait_ready(process, base_url, log_path)
    return process, base_url, arm_file, read_log, log_path, workspace


def _assert_created_anchor(response: httpx.Response, asset_id: str) -> None:
    """201 也可能是 per-file 失败：必须 `ok:true`、`anchored` 含本 asset、无 `errors`。"""
    try:
        body: Any = response.json()
    except ValueError:
        raise AssertionError(
            f"{asset_id} 的 201 回体不是 JSON：status={response.status_code} "
            f"text={response.text[:500]}"
        ) from None
    assert isinstance(body, dict), (
        f"{asset_id} 的 201 回体不是对象：status={response.status_code} body={body}"
    )
    assert body.get("ok") is True, (
        f"{asset_id} 的 201 回体不是成功：status={response.status_code} body={body}"
    )
    anchored = body.get("anchored")
    assert isinstance(anchored, list), (
        f"{asset_id} 的 201 回体缺 anchored 数组：status={response.status_code} body={body}"
    )
    expected_filename = ANCHOR_FILENAME_TEMPLATE.format(asset_id=asset_id)
    anchored_filenames = [
        item.get("filename")
        for item in anchored
        if isinstance(item, dict)
    ]
    assert expected_filename in anchored_filenames, (
        f"{asset_id} 的 201 回体没有锚定本 asset：期望 {expected_filename}，"
        f"实际 {anchored_filenames}（body={body}）"
    )
    assert "errors" not in body, (
        f"{asset_id} 的 201 回体带 errors（per-file 失败不是成功）：body={body}"
    )


def _read_read_snapshots(read_log: Path) -> list[dict[str, Any]]:
    if not read_log.exists():
        return []
    snapshots: list[dict[str, Any]] = []
    for line in read_log.read_text(encoding="utf-8").splitlines():
        if line.strip() == "":
            continue
        snapshots.append(json.loads(line))
    return snapshots


def _read_final_asset_ids(db_path: Path) -> list[str]:
    deadline = time.monotonic() + DB_READ_TIMEOUT_SECONDS
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            connection = sqlite3.connect(
                f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=2.0
            )
            try:
                rows = connection.execute(
                    f"SELECT asset_id FROM {ANCHOR_TABLE} "
                    "WHERE asset_id IN (?, ?) ORDER BY asset_id",
                    ASSET_IDS,
                ).fetchall()
            finally:
                connection.close()
            return [str(row[0]) for row in rows]
        except sqlite3.OperationalError as error:
            last_error = error
            time.sleep(DB_READ_POLL_SECONDS)
    raise AssertionError(
        f"读不到账本末态 {db_path}（{last_error}）——服务可能还没落库或库被独占"
    )


def _stop_server(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.kill()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        pass


def test_并发锚定两个资产_两发都成功后不丢更新(tmp_path: Path) -> None:
    """两发并发 201 后，两条账本行都必须留下；今天只剩一行（D-02 红）。"""
    sources = tmp_path / "sources"
    sources.mkdir()
    for asset_id in ASSET_IDS:
        source_path = sources / ANCHOR_FILENAME_TEMPLATE.format(asset_id=asset_id)
        source_path.write_bytes(b"d02-anchor-source")

    process, base_url, arm_file, read_log, log_path, workspace = _start_server(tmp_path)
    errors: list[BaseException] = []
    responses: dict[str, httpx.Response] = {}
    result_lock = threading.Lock()
    start_barrier = threading.Barrier(len(ASSET_IDS))

    def anchor(asset_id: str) -> None:
        try:
            start_barrier.wait(timeout=BARRIER_TIMEOUT_SECONDS)
            with httpx.Client(
                base_url=base_url, timeout=HTTP_TIMEOUT_SECONDS
            ) as client:
                response = client.post(
                    ANCHOR_API_PATH,
                    json={
                        "items": [
                            {
                                "path": str(
                                    sources
                                    / ANCHOR_FILENAME_TEMPLATE.format(asset_id=asset_id)
                                ),
                                "assetId": asset_id,
                                "projectFolderName": PROJECT_FOLDER,
                            }
                        ]
                    },
                )
            with result_lock:
                responses[asset_id] = response
        except BaseException as error:  # noqa: BLE001 —— 线程异常要带回主线程
            with result_lock:
                errors.append(error)

    try:
        arm_file.write_text("armed", encoding="utf-8")
        threads = [
            threading.Thread(target=anchor, args=(asset_id,), name=f"anchor-{asset_id}")
            for asset_id in ASSET_IDS
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=THREAD_JOIN_TIMEOUT_SECONDS)

        assert errors == [], f"并发请求线程异常：{errors}"
        assert sorted(responses) == list(ASSET_IDS), (
            f"只收到 {sorted(responses)} 的回体——不是两发都完成"
        )
        for asset_id in ASSET_IDS:
            response = responses[asset_id]
            assert response.status_code == HTTPStatus.CREATED, (
                f"{asset_id} 没有回 201：status={response.status_code} "
                f"body={response.text[:800]}"
            )
            _assert_created_anchor(response, asset_id)

        snapshots = _read_read_snapshots(read_log)
        db_path = workspace / ANCHOR_DB_RELATIVE_PATH
        final_asset_ids = _read_final_asset_ids(db_path)
        # 收口后的合法形状可能是复合写口（不再走公开读口，栅栏自然失效）或整段加锁
        # （第二条被挡在读口外，栅栏超时）——两种都会让 snapshots 不是“两次空块”。
        # 所以只有在“末态真丢行”时才校验栅栏：先证明本跑踩中了窗口，才能算产品红。
        if final_asset_ids != sorted(ASSET_IDS):
            assert len(snapshots) == len(ASSET_IDS), (
                f"服务端读口只被栅栏截到 {len(snapshots)} 次（期望 {len(ASSET_IDS)} 次）——"
                f"本跑没有把两发都按在读窗口里，不能当作 D-02 证据；日志尾：\n"
                f"{_read_log_tail(log_path)}"
            )
            assert all(snapshot["keys"] == [] for snapshot in snapshots), (
                f"两发读到的账本快照不是同一个空块：{snapshots}——"
                "说明栅栏没把窗口钉住（不是产品红的证据）"
            )
        assert final_asset_ids == sorted(ASSET_IDS), (
            "D-02 丢更新：两发都回 201，但账本末态只有 "
            f"{final_asset_ids}（期望 {sorted(ASSET_IDS)}）；"
            f"两发读到的旧账本={snapshots}；"
            f"两发回体={[responses[asset_id].json() for asset_id in ASSET_IDS]}；"
            f"服务日志尾：\n{_read_log_tail(log_path)}"
        )
    finally:
        _stop_server(process)
