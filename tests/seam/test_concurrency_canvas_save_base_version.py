r"""并发数据面①画布保存：两个**在飞**的整份保存带同一张基版本凭证。

## 这条证什么

真 `server.entry.main` ＋ 真 HTTP ＋ 真 SQLite/盘：两发 `POST /api/canvas` 同时
在飞，**都带同一张 `x-stardust-canvas-base-version`**（它们都基于盘上同一份基线版本）。
判据四条：

1. **恰一发 201、一发 409**——不能两发都 201（那就是陈旧快照静默覆盖）；
2. 409 的体是**该路由的既定形状** `{code, message}`，码＝
   `CANVAS_STALE_VERSION_REJECTED`（`server/http_errors.py::error_response` 的兜底
   映射；该异常不在 `_structured_body` 的五条复制体里）；
3. 末态画布**恰是先落那一发的内容**——后到那发载荷里多出来的节点不许复活；
4. 先落那发的 201 **换发了新凭证**（`x-stardust-canvas-version`，与旧凭证不同）。

## 为什么今天应该是绿（这条是回归加强，不是红测）

版本凭证那一格是本仓延伸（决定 #18／#21①）：判定在
`canvas/service.py` 的 `Canvas._persist_pipeline` ⑦′，**在画布写锁内**、
在两道闸之后。两发同时到达时，后进锁的那一发读到的 `previous` 已是先落那发
写下的盘面，`base_version` 对不上 ⇒ `CanvasStaleVersionRejectedError`。
**一旦有人把版本判定挪出锁外、或改成先判后取锁，本测试会红。**

## 确定性：栅栏钉在哪（先证窗口，再断言）

子进程 bootstrap 在**服务进程内**装两道测试侧钩子（产品零改动）：

1. `CanvasPersistence.write`：第一发真的进到落盘那一刻时停住并落 marker；
2. `Canvas.replace_canvas` 入口：只记时刻，让第二发**已进入方法**这件事
   可观测（它在取锁处排队）。

父进程次序＝发 A → 等 A 的写栅栏 marker → 发 B → 等第二条 `replace_entry`
marker → 放行写栅栏。于是 **B 进入 `replace_canvas` 的时刻落在 A 的写区间内**
是可算的（本跑先断这个交集，否则"没撞上"不能当证据）。

## 不证明

- 不证明跨进程：`server/entry.py::main` 的 `acquire_workspace_lock` 保证同一
  工作区只起一个网关进程（本测试因此是**同一服务进程内的两个真 HTTP 请求**）；
- 不证明两发不相干内容都合法时的合并语义（本测试只断"陈旧整份快照不许覆盖"）；
- 不证明 GET 并发、广播、ComfyUI。

## 隔离

工作区、`STARDUST_DATA_DIR`、日志、marker 全部在 pytest `tmp_path` 下；ComfyUI 指到
`127.0.0.1:9`；不碰真实目录、不占 GPU、不占固定端口、不改产品。
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIR = REPO_ROOT / "src"
# Why 允许覆盖：`.venv` 可能只是文档闸的精简环境（缺 fastapi/anyio/click）；
# 接缝全量必须用与 pytest 同一套依赖的解释器起真服务（缺省＝当前解释器）。
VENV_PYTHON = Path(
    os.environ.get("SEAM_SERVER_PYTHON") or sys.executable
).resolve()

CANVAS_API_PATH = "/api/canvas"
BASE_VERSION_HEADER = "x-stardust-canvas-base-version"
VERSION_HEADER = "x-stardust-canvas-version"
STALE_VERSION_CODE = "CANVAS_STALE_VERSION_REJECTED"

NODE_A = "node-a"
NODE_B = "node-b"
ASSET_A = "asset-a"
ASSET_B = "asset-b"
CANVAS_MODE = "freeform"

SERVER_READY_TIMEOUT_SECONDS = 120.0
READY_POLL_SECONDS = 0.1
HTTP_TIMEOUT_SECONDS = 30.0
THREAD_JOIN_TIMEOUT_SECONDS = 60.0
LOG_WAIT_TIMEOUT_SECONDS = 30.0
LOG_POLL_SECONDS = 0.01
WRITE_GATE_TIMEOUT_SECONDS = 60.0
FREE_PORT_HOST = "127.0.0.1"

# 测试侧钩子：只在 arm 文件存在后生效；第一发落盘时停住，等父进程放行。
BOOTSTRAP_SOURCE = r'''
import json
import os
import threading
import time
from pathlib import Path

from canvas import persistence as persistence_module
from canvas import service as service_module

_ARM_FILE = Path(os.environ["CNV_ARM_FILE"])
_RELEASE_FILE = Path(os.environ["CNV_RELEASE_FILE"])
_LOG_FILE = Path(os.environ["CNV_LOG_FILE"])
_WRITE_GATE_TIMEOUT = float(os.environ["CNV_WRITE_GATE_TIMEOUT"])

_log_lock = threading.Lock()
_write_gate_used = False


def _record(stage, event, **extra):
    with _log_lock:
        with _LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(
                {
                    "stage": stage,
                    "event": event,
                    "thread": threading.get_ident(),
                    "at": time.perf_counter_ns(),
                    **extra,
                },
                ensure_ascii=False,
            ) + "\n")


_original_write = persistence_module.CanvasPersistence.write


def _write_with_gate(self, target_path, canvas, *, source=None):
    global _write_gate_used
    if _ARM_FILE.exists() and not _write_gate_used:
        _write_gate_used = True
        _record("write", "start")
        deadline = time.monotonic() + _WRITE_GATE_TIMEOUT
        while not _RELEASE_FILE.exists() and time.monotonic() < deadline:
            time.sleep(0.005)
        _record("write", "end")
    return _original_write(self, target_path, canvas, source=source)


persistence_module.CanvasPersistence.write = _write_with_gate


_original_replace = service_module.Canvas.replace_canvas


async def _replace_with_entry_log(self, **kwargs):
    if _ARM_FILE.exists():
        _record("replace_entry", "enter")
    return await _original_replace(self, **kwargs)


service_module.Canvas.replace_canvas = _replace_with_entry_log

from server.entry import main  # noqa: E402

main(Path(os.environ["CNV_CANVAS_JSON"]), port=int(os.environ["CNV_PORT"]))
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
                response = client.get(f"{base_url}{CANVAS_API_PATH}")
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
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log_path = tmp_path / "server.log"
    arm_file = tmp_path / "canvas.arm"
    release_file = tmp_path / "canvas.release"
    fence_log = tmp_path / "fence.jsonl"
    bootstrap_path = tmp_path / "canvas_bootstrap.py"
    bootstrap_path.write_text(BOOTSTRAP_SOURCE, encoding="utf-8")

    port = _free_port()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SOURCE_DIR)
    env["STARDUST_DATA_DIR"] = str(tmp_path / "hub")
    env["STARDUST_LOG_DIR"] = str(tmp_path / "logs")
    env["COMFYUI_BASE_URL"] = "http://127.0.0.1:9"
    env["CNV_ARM_FILE"] = str(arm_file)
    env["CNV_RELEASE_FILE"] = str(release_file)
    env["CNV_LOG_FILE"] = str(fence_log)
    env["CNV_WRITE_GATE_TIMEOUT"] = str(WRITE_GATE_TIMEOUT_SECONDS)
    env["CNV_CANVAS_JSON"] = str(workspace / "canvas.json")
    env["CNV_PORT"] = str(port)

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
    return process, base_url, arm_file, release_file, fence_log, log_path


def _read_fence_records(log_path: Path) -> list[dict[str, Any]]:
    if not log_path.exists():
        return []
    records: list[dict[str, Any]] = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        records.append(json.loads(line))
    return records


def _wait_for_records(
    log_path: Path,
    predicate: Any,
    minimum: int,
    description: str,
) -> list[dict[str, Any]]:
    deadline = time.monotonic() + LOG_WAIT_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        records = _read_fence_records(log_path)
        matched = [record for record in records if predicate(record)]
        if len(matched) >= minimum:
            return matched
        time.sleep(LOG_POLL_SECONDS)
    records = _read_fence_records(log_path)
    raise AssertionError(
        f"等不到 {minimum} 条 {description} 栅栏记录（实际记录：{records}）"
    )


def _canvas_node(node_id: str, asset_id: str) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": "image",
        "assetId": asset_id,
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
    }


def _canvas_payload(nodes: list[dict[str, Any]]) -> dict[str, Any]:
    return {"version": 1, "mode": CANVAS_MODE, "nodes": nodes, "edges": []}


def _post_canvas(base_url: str, payload: dict[str, Any], base_version: str) -> httpx.Response:
    with httpx.Client(base_url=base_url, timeout=HTTP_TIMEOUT_SECONDS) as client:
        return client.post(
            CANVAS_API_PATH,
            json=payload,
            headers={BASE_VERSION_HEADER: base_version},
        )


def _get_canvas(base_url: str) -> httpx.Response:
    with httpx.Client(base_url=base_url, timeout=HTTP_TIMEOUT_SECONDS) as client:
        return client.get(CANVAS_API_PATH)


def test_两发在飞整份保存带同一基版本_恰一发被版本闸拒且末态不丢(tmp_path: Path) -> None:
    """两发同时在飞、同基版本 ⇒ 恰一发 201、一发 409；末态只在赢家那一份。"""
    process, base_url, arm_file, release_file, fence_log, log_path = _start_server(tmp_path)
    responses: dict[str, httpx.Response] = {}
    errors: list[BaseException] = []
    result_lock = threading.Lock()

    def save(tag: str, payload: dict[str, Any], base_version: str) -> None:
        try:
            response = _post_canvas(base_url, payload, base_version)
            with result_lock:
                responses[tag] = response
        except BaseException as error:  # noqa: BLE001 —— 线程异常要带回主线程
            with result_lock:
                errors.append(error)

    try:
        initial = _get_canvas(base_url)
        assert initial.status_code == HTTPStatus.OK, initial.text
        base_version = initial.headers.get(VERSION_HEADER)
        assert base_version, "GET /api/canvas 没换发版本凭证头"

        # A：只含 node-a；B：基于同一基线版本的 node-a + node-b（"陈旧页把新加的
        # 节点写回"的 #18 形状）。B 的节点集合是 A 的超集 ⇒ 第二道删除闸放行，
        # 真正拦住它的必须是版本凭证那一格。
        payload_a = _canvas_payload([_canvas_node(NODE_A, ASSET_A)])
        payload_b = _canvas_payload(
            [_canvas_node(NODE_A, ASSET_A), _canvas_node(NODE_B, ASSET_B)]
        )

        arm_file.write_text("armed", encoding="utf-8")
        thread_a = threading.Thread(
            target=save, args=("a", payload_a, base_version), name="canvas-save-a"
        )
        thread_a.start()

        write_start_records = _wait_for_records(
            fence_log,
            lambda record: record.get("stage") == "write"
            and record.get("event") == "start",
            1,
            "第一发落盘",
        )
        write_start = float(write_start_records[0]["at"])

        thread_b = threading.Thread(
            target=save, args=("b", payload_b, base_version), name="canvas-save-b"
        )
        thread_b.start()

        entry_records = _wait_for_records(
            fence_log,
            lambda record: record.get("stage") == "replace_entry",
            2,
            "两发进入 replace_canvas",
        )
        second_entry = float(sorted(record["at"] for record in entry_records)[1])

        release_file.write_text("release", encoding="utf-8")
        thread_a.join(timeout=THREAD_JOIN_TIMEOUT_SECONDS)
        thread_b.join(timeout=THREAD_JOIN_TIMEOUT_SECONDS)
        assert not thread_a.is_alive() and not thread_b.is_alive(), "保存线程没有退出"

        assert errors == [], f"并发保存线程异常：{errors}"
        assert set(responses) == {"a", "b"}, f"两发没有都拿到回体：{sorted(responses)}"

        # ★ 先证窗口：B 进入 replace_canvas 的时刻落在 A 的落盘区间内。
        write_end_records = [
            record
            for record in _read_fence_records(fence_log)
            if record.get("stage") == "write" and record.get("event") == "end"
        ]
        assert len(write_end_records) == 1, f"写栅栏记录不完整：{write_end_records}"
        write_end = float(write_end_records[0]["at"])
        assert write_start < second_entry < write_end, (
            "第二发没有在第一发落盘窗口内进入保存路径（栅栏未踩中），"
            f"本跑不能用来证明并发：write_start={write_start} "
            f"second_entry={second_entry} write_end={write_end}；"
            f"栅栏记录={_read_fence_records(fence_log)}"
        )
        print(
            "[CNV-BARRIER-HIT] "
            f"write=[{write_start:.6f},{write_end:.6f}] second_entry={second_entry:.6f}"
        )

        response_a = responses["a"]
        response_b = responses["b"]
        statuses = sorted([response_a.status_code, response_b.status_code])
        assert statuses == [HTTPStatus.CREATED, HTTPStatus.CONFLICT], (
            "两发在飞整份保存的状态码不对——期望恰一发 201、一发 409（版本闸）："
            f" a={response_a.status_code} b={response_b.status_code}"
            f" a_body={response_a.text[:400]!r} b_body={response_b.text[:400]!r}"
        )

        rejected = response_a if response_a.status_code == HTTPStatus.CONFLICT else response_b
        accepted = response_b if rejected is response_a else response_a
        try:
            rejected_body = rejected.json()
        except ValueError:
            raise AssertionError(f"409 回体不是 JSON：{rejected.text[:400]}") from None
        assert rejected_body.get("code") == STALE_VERSION_CODE, (
            "409 不是版本凭证拒绝——该路由的既定形状是 `{code, message}`，"
            f"码应为 {STALE_VERSION_CODE}，实际 {rejected_body}"
        )
        assert set(rejected_body) == {"code", "message"}, (
            f"409 回体的键集不是该路由既定形状 `{{code, message}}`：{rejected_body}"
        )
        assert isinstance(rejected_body.get("message"), str) and rejected_body["message"].strip(), (
            f"409 回体缺非空 message：{rejected_body}"
        )

        issued = accepted.headers.get(VERSION_HEADER)
        assert issued and issued != base_version, (
            "被受理的那一发没有换发新版本凭证（响应头缺失或与旧凭证相同）："
            f"issued={issued!r} base={base_version!r}"
        )

        final = _get_canvas(base_url)
        assert final.status_code == HTTPStatus.OK, final.text
        final_nodes = [node.get("id") for node in final.json().get("nodes", [])]
        assert final_nodes == [NODE_A], (
            "末态画布不是先落那一发的内容——陈旧快照把节点写回（丢更新/复活）："
            f"实际节点={final_nodes}；状态码 a={response_a.status_code} "
            f"b={response_b.status_code}；服务日志尾：\n{_read_log_tail(log_path)}"
        )
        assert NODE_B not in final_nodes, f"陈旧页多出来的节点复活了：{final_nodes}"
        print(
            "[CNV-RESULT] "
            f"a={response_a.status_code} b={response_b.status_code} "
            f"rejected_code={rejected_body.get('code')} final_nodes={final_nodes} "
            f"issued_version={issued[:12]}…"
        )
    finally:
        release_file.write_text("release", encoding="utf-8")
        if process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass
