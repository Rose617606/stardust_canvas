r"""D-02b 接缝红测：`anchor` 与 `propagate` 跨方法并发读改写丢更新。

## 这条证什么

真 `server.entry.main` ＋ 真 HTTP ＋ 真 SQLite：

1. 先种一行 asset-a 锚点；
2. 一发 `POST /api/files/project-asset-propagate`（`deleted` asset-a——删它是
   **合法**行为）；
3. 一发 `POST /api/files/anchor-project-asset`（**新增** asset-b）。

两发都回 **201** 且都报成功；末态账本**必须至少保留 asset-b**——propagate 删
asset-a 可以，但它拿旧快照整块写回时，不许把 anchor 刚加的 asset-b 静默盖掉。

## 为什么今天是红

`canvas/project_assets.py` 的 `propagate_project_asset_events` 在函数开头
`load_anchor_rows(vault)` 拿一份整块快照，事件处理完 `save_anchor_rows(vault,
rows)` 整块写回，**读改写之间没有拿 D-02 收口时给 `anchor_ledgered` 加的那把账本
锁**（`_anchor_ledger_lock` → `Vault._index_lock` ＝ `VaultStore.write_lock`）。
于是两条请求各走一个 `asyncio.to_thread` 线程时：

    propagate 读 {a} ───────────────────────────────────┐
            anchor 读 {a}（持锁）→ 加 b → 写 {a,b} ────┤
    propagate 写回 {a} 减 a = {} ←────────── 旧快照 ────┘  ⇒ asset-b 被静默丢掉

## 确定性栅栏放在哪

测试侧在**服务进程的 bootstrap** 里包一层 `canvas.project_assets.save_anchor_rows`
（anchor 与 propagate 两条写回都从这里过），不改产品：

1. 先种 asset-a，再落 arm 文件，栅栏才生效；
2. **先发 propagate**；它读完、删完行，到写回口时栅栏 #1 停住并落 marker；
3. 测试看到 marker 才发 anchor——保证 anchor 的读发生在 propagate 写回之前；
4. anchor 写回时栅栏 #2 落 marker 并放行 propagate——两边都满足「先读完，再写」；
5. 收口后的合法形状：propagate 把整段读改写圈进同一把锁 → anchor 被挡在读口外，
   栅栏 #1 等 marker 超时后放行（末态仍保留 asset-b，测试转绿）。

## 预期红与收口后

- 今天：末态 `[]`，两发都 201 ⇒ 本测试在「末态 == ['asset-b']」处红；
- 收口后（propagate 也走同一临界区，或改复合写口）：末态恰为 `['asset-b']` ⇒ 绿；
- **两个方向都断**：asset-b 不在 = anchor 的新增被整块盖掉；asset-a 还在 =
  propagate `removed=1` 的删除也被盖掉。任一都是静默丢更新，不能只断一半。

## 不证明

- 不证明真实世界不加栅栏也丢——栅栏只负责把窗口钉死，不等价于活度测量；
- 不证明跨进程（本测是同一服务进程内的两个 HTTP 请求）；
- 不证明 D-02（anchor↔anchor，已由 `test_d02_anchor_lost_update.py` 覆盖）；
- 不证明 ComfyUI / 生成链。

## 隔离

工作区、`STARDUST_DATA_DIR`、日志、marker 全部在 pytest `tmp_path` 下；ComfyUI 指到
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
PROPAGATE_API_PATH = "/api/files/project-asset-propagate"
READY_API_PATH = "/api/canvas"
PROJECT_FOLDER = "proj"

SEED_ASSET_ID = "asset-a"
ADDED_ASSET_ID = "asset-b"
ANCHOR_FILENAME_TEMPLATE = "{asset_id}.png"
PROPAGATE_EVENT_TYPE_DELETED = "deleted"

ANCHOR_TABLE = "project_asset_anchors"
ANCHOR_DB_RELATIVE_PATH = Path(".stardust") / "index.sqlite"

# 栅栏只认这两次写回：第一发 = propagate（测试看到 marker 后才发 anchor），
# 第二发 = anchor。两发的语义由测试的发送顺序钉死，不靠线程调度碰运气。
PROPAGATE_SAVE_CALL_ORDINAL = 1
ANCHOR_SAVE_CALL_ORDINAL = 2

SERVER_READY_TIMEOUT_SECONDS = 120.0
READY_POLL_SECONDS = 0.1
HTTP_TIMEOUT_SECONDS = 30.0
# 栅栏 #1 等 anchor 写回 marker 的上限：收口后 anchor 会被账本锁挡在读口外，
# 等不到 marker 是合法形状，超时放行即可。
SAVE_GATE_TIMEOUT_SECONDS = 15.0
# 测试等 propagate 到达写回口的时限。今天产品是毫秒级；若未来的收口改掉了
# `save_anchor_rows` 这个接缝，则超时后照常发 anchor（不误判产品红）。
PROPAGATE_SAVE_MARKER_TIMEOUT_SECONDS = 10.0
MARKER_POLL_SECONDS = 0.01
THREAD_JOIN_TIMEOUT_SECONDS = 60.0
DB_READ_TIMEOUT_SECONDS = 10.0
DB_READ_POLL_SECONDS = 0.05
FREE_PORT_HOST = "127.0.0.1"

# 服务进程内的确定性栅栏。只在 arm 文件出现后生效；产品零改动。
# Why 包 `save_anchor_rows` 而不是 `Vault.project_asset_anchors`：账本读口在
# `_index_lock` 里（见 `ProjectAnchorRepo.rows`），而 anchor 的整个读改写在
# `_anchor_ledger_lock` 里；若在读口拦 anchor，它会**持锁**等在栅栏上，把
# propagate 的读也一起锁死，窗口反而钉不住。写回口是两条路径唯一的公共汇聚点。
BOOTSTRAP_SOURCE = r'''
import json
import os
import threading
import time
from pathlib import Path

from canvas import project_assets as project_assets_module

_ARM_FILE = Path(os.environ["D02B_ARM_FILE"])
_PROPAGATE_SAVE_MARKER = Path(os.environ["D02B_PROPAGATE_SAVE_MARKER"])
_ANCHOR_SAVE_MARKER = Path(os.environ["D02B_ANCHOR_SAVE_MARKER"])
_SAVE_LOG = Path(os.environ["D02B_SAVE_LOG"])
_GATE_TIMEOUT = float(os.environ["D02B_GATE_TIMEOUT"])

_original_save = project_assets_module.save_anchor_rows
_save_call_lock = threading.Lock()
_armed_save_calls = 0


def _write_marker(path):
    try:
        path.write_text("reached", encoding="utf-8")
    except OSError:
        pass


def _asset_ids(rows):
    return sorted(
        str(row.get("assetId"))
        for row in rows.values()
        if isinstance(row, dict) and row.get("assetId") is not None
    )


def _save_with_gate(vault, rows):
    global _armed_save_calls
    if not _ARM_FILE.exists():
        _original_save(vault, rows)
        return
    with _save_call_lock:
        _armed_save_calls += 1
        call_number = _armed_save_calls
    try:
        with _SAVE_LOG.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "call": call_number,
                        "assets": _asset_ids(rows),
                        "thread": threading.get_ident(),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    except OSError:
        pass
    if call_number == 1:
        # 第一发 = propagate。它此时已经读完旧账本，停在写回之前；让 anchor
        # 先读、先写，propagate 再拿旧快照整块盖掉。
        _write_marker(_PROPAGATE_SAVE_MARKER)
        deadline = time.monotonic() + _GATE_TIMEOUT
        while time.monotonic() < deadline:
            if _ANCHOR_SAVE_MARKER.exists():
                break
            time.sleep(0.01)
    else:
        # 第二发 = anchor。落 marker 放行 propagate。
        _write_marker(_ANCHOR_SAVE_MARKER)
    _original_save(vault, rows)


project_assets_module.save_anchor_rows = _save_with_gate

from server.entry import main  # noqa: E402

main(Path(os.environ["D02B_CANVAS_JSON"]), port=int(os.environ["D02B_PORT"]))
'''


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind((FREE_PORT_HOST, 0))
        return int(sock.getsockname()[1])


def _read_log_tail(log_path: Path, lines: int = 80) -> str:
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


def _start_server(
    tmp_path: Path,
) -> tuple[subprocess.Popen[bytes], str, Path, Path, Path, Path, Path]:
    """起真 `server.entry.main` 子进程。

    返回：进程、base_url、arm 文件、propagate 写回 marker、anchor 写回 marker、
    写回日志、服务日志。
    """
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log_path = tmp_path / "server.log"
    arm_file = tmp_path / "d02b.arm"
    propagate_save_marker = tmp_path / "d02b-propagate-at-save.marker"
    anchor_save_marker = tmp_path / "d02b-anchor-saved.marker"
    save_log = tmp_path / "d02b-saves.jsonl"
    bootstrap_path = tmp_path / "d02b_bootstrap.py"
    bootstrap_path.write_text(BOOTSTRAP_SOURCE, encoding="utf-8")

    port = _free_port()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SOURCE_DIR)
    env["STARDUST_DATA_DIR"] = str(tmp_path / "hub")
    env["STARDUST_LOG_DIR"] = str(tmp_path / "logs")
    env["COMFYUI_BASE_URL"] = "http://127.0.0.1:9"
    env["D02B_ARM_FILE"] = str(arm_file)
    env["D02B_PROPAGATE_SAVE_MARKER"] = str(propagate_save_marker)
    env["D02B_ANCHOR_SAVE_MARKER"] = str(anchor_save_marker)
    env["D02B_SAVE_LOG"] = str(save_log)
    env["D02B_CANVAS_JSON"] = str(workspace / "canvas.json")
    env["D02B_PORT"] = str(port)
    env["D02B_GATE_TIMEOUT"] = str(SAVE_GATE_TIMEOUT_SECONDS)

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
    return (
        process,
        base_url,
        arm_file,
        propagate_save_marker,
        anchor_save_marker,
        save_log,
        log_path,
    )


def _wait_for_marker(
    marker: Path,
    process: subprocess.Popen[bytes],
    log_path: Path,
    description: str,
    timeout_seconds: float,
) -> bool:
    """等 marker；进程死了立刻报错（那是环境问题，不是产品红）。超时回 False。"""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if marker.exists():
            return True
        if process.poll() is not None:
            raise AssertionError(
                f"等「{description}」时服务进程已退出（code={process.returncode}）——"
                f"日志尾：\n{_read_log_tail(log_path)}"
            )
        time.sleep(MARKER_POLL_SECONDS)
    return marker.exists()


def _anchor_payload(asset_id: str, source_path: Path) -> dict[str, Any]:
    return {
        "items": [
            {
                "path": str(source_path),
                "assetId": asset_id,
                "projectFolderName": PROJECT_FOLDER,
            }
        ]
    }


def _propagate_delete_payload(asset_id: str) -> dict[str, Any]:
    return {
        "events": [
            {
                "type": PROPAGATE_EVENT_TYPE_DELETED,
                "assetId": asset_id,
                "projectFolderName": PROJECT_FOLDER,
            }
        ]
    }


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


def _assert_propagate_removed(response: httpx.Response, asset_id: str) -> None:
    """propagate 的 201 必须真删到了这一行（否则本跑没踩进目标窗口）。"""
    try:
        body: Any = response.json()
    except ValueError:
        raise AssertionError(
            f"propagate 的 201 回体不是 JSON：status={response.status_code} "
            f"text={response.text[:500]}"
        ) from None
    assert isinstance(body, dict), (
        f"propagate 的 201 回体不是对象：status={response.status_code} body={body}"
    )
    assert body.get("ok") is True, (
        f"propagate 的 201 回体不是成功：status={response.status_code} body={body}"
    )
    assert body.get("removed") == 1, (
        f"propagate 没有真删到 {asset_id}（removed={body.get('removed')}，"
        f"body={body}）——本跑没有进入目标窗口"
    )
    assert body.get("failed") == 0, (
        f"propagate 有事件失败（failed={body.get('failed')}）：body={body}"
    )


def _read_save_log(save_log: Path) -> list[dict[str, Any]]:
    if not save_log.exists():
        return []
    entries: list[dict[str, Any]] = []
    for line in save_log.read_text(encoding="utf-8").splitlines():
        if line.strip() == "":
            continue
        entries.append(json.loads(line))
    return entries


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
                    (SEED_ASSET_ID, ADDED_ASSET_ID),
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


def test_锚定新增b与传播删除a并发_末态不许丢掉b(tmp_path: Path) -> None:
    """两发都 201 后，propagate 可以删掉 asset-a，但不许静默丢掉 asset-b。"""
    sources = tmp_path / "sources"
    sources.mkdir()
    seed_source = sources / ANCHOR_FILENAME_TEMPLATE.format(asset_id=SEED_ASSET_ID)
    added_source = sources / ANCHOR_FILENAME_TEMPLATE.format(asset_id=ADDED_ASSET_ID)
    seed_source.write_bytes(b"d02b-seed-source")
    added_source.write_bytes(b"d02b-added-source")

    (
        process,
        base_url,
        arm_file,
        propagate_save_marker,
        anchor_save_marker,
        save_log,
        log_path,
    ) = _start_server(tmp_path)
    errors: list[BaseException] = []
    responses: dict[str, httpx.Response] = {}
    result_lock = threading.Lock()

    def request(kind: str, path: str, payload: dict[str, Any]) -> None:
        try:
            with httpx.Client(
                base_url=base_url, timeout=HTTP_TIMEOUT_SECONDS
            ) as client:
                response = client.post(path, json=payload)
            with result_lock:
                responses[kind] = response
        except BaseException as error:  # noqa: BLE001 —— 线程异常要带回主线程
            with result_lock:
                errors.append(error)

    try:
        # 1) 种一行 asset-a（此时栅栏未 arm，直通产品原写回口）。
        with httpx.Client(
            base_url=base_url, timeout=HTTP_TIMEOUT_SECONDS
        ) as client:
            seed_response = client.post(
                ANCHOR_API_PATH, json=_anchor_payload(SEED_ASSET_ID, seed_source)
            )
        assert seed_response.status_code == HTTPStatus.CREATED, (
            f"种子锚定 asset-a 没有回 201：status={seed_response.status_code} "
            f"body={seed_response.text[:800]}"
        )
        _assert_created_anchor(seed_response, SEED_ASSET_ID)

        # 2) 武装栅栏，先发 propagate；等它读完、停在写回口。
        arm_file.write_text("armed", encoding="utf-8")
        propagate_thread = threading.Thread(
            target=request,
            args=(
                "propagate",
                PROPAGATE_API_PATH,
                _propagate_delete_payload(SEED_ASSET_ID),
            ),
            name="d02b-propagate",
        )
        propagate_thread.start()
        window_pinned = _wait_for_marker(
            propagate_save_marker,
            process,
            log_path,
            "propagate 到达写回口",
            PROPAGATE_SAVE_MARKER_TIMEOUT_SECONDS,
        )

        # 3) propagate 已读旧账本，才发 anchor——保证 anchor 的读早于 propagate 的写。
        anchor_thread = threading.Thread(
            target=request,
            args=(
                "anchor",
                ANCHOR_API_PATH,
                _anchor_payload(ADDED_ASSET_ID, added_source),
            ),
            name="d02b-anchor",
        )
        anchor_thread.start()
        for thread in (anchor_thread, propagate_thread):
            thread.join(timeout=THREAD_JOIN_TIMEOUT_SECONDS)

        assert errors == [], f"并发请求线程异常：{errors}"
        assert sorted(responses) == ["anchor", "propagate"], (
            f"只收到 {sorted(responses)} 的回体——不是两发都完成"
        )
        anchor_response = responses["anchor"]
        propagate_response = responses["propagate"]
        assert anchor_response.status_code == HTTPStatus.CREATED, (
            f"anchor 没有回 201：status={anchor_response.status_code} "
            f"body={anchor_response.text[:800]}"
        )
        _assert_created_anchor(anchor_response, ADDED_ASSET_ID)
        assert propagate_response.status_code == HTTPStatus.CREATED, (
            f"propagate 没有回 201：status={propagate_response.status_code} "
            f"body={propagate_response.text[:800]}"
        )
        _assert_propagate_removed(propagate_response, SEED_ASSET_ID)

        db_path = (tmp_path / "workspace") / ANCHOR_DB_RELATIVE_PATH
        final_asset_ids = _read_final_asset_ids(db_path)
        save_entries = _read_save_log(save_log)
        response_bodies = {
            kind: response.json() for kind, response in responses.items()
        }
        diagnostics = (
            f"末态={final_asset_ids}；两发回体={response_bodies}；"
            f"写回日志={save_entries}；"
            f"propagate 写回 marker={propagate_save_marker.exists()}；"
            f"anchor 写回 marker={anchor_save_marker.exists()}；"
            f"服务日志尾：\n{_read_log_tail(log_path)}"
        )

        # 先证明本跑真踩进了窗口，才把「丢行」算作产品红（与 D-02 同一套判据）。
        if ADDED_ASSET_ID not in final_asset_ids:
            assert window_pinned and anchor_save_marker.exists(), (
                "本跑没有把两发钉进读改写窗口（propagate 写回 marker="
                f"{propagate_save_marker.exists()}，anchor 写回 marker="
                f"{anchor_save_marker.exists()}）——不能当作 D-02b 证据；"
                f"{diagnostics}"
            )
            assert len(save_entries) >= 2 and ADDED_ASSET_ID not in save_entries[0].get(
                "assets", []
            ), (
                "第一发写回（propagate）的旧快照里竟然已有 asset-b——栅栏没把窗口"
                f"钉住，不能当作 D-02b 证据；写回日志={save_entries}；{diagnostics}"
            )

        # 两格都断（不是只断 b）：b 丢了 = anchor 的新增被整块盖掉；a 还在 =
        # propagate `removed=1` 的删除同样被盖掉。任一都是静默丢更新。
        assert final_asset_ids == [ADDED_ASSET_ID], (
            "D-02b 丢更新：两发都回 201，propagate removed=1（删 asset-a），"
            f"账本末态应为 ['{ADDED_ASSET_ID}']，实际={final_asset_ids}——"
            f"asset-b 在场={ADDED_ASSET_ID in final_asset_ids}，"
            f"asset-a 已删={SEED_ASSET_ID not in final_asset_ids}；"
            f"{diagnostics}"
        )
    finally:
        _stop_server(process)
