r"""并发数据面⑥组执行/任务账本：两张生成任务卡**并发**落到同一张画布。

## 这条证什么

真 `server.entry.main` ＋ 真 HTTP ＋ 真盘：两发并发 `POST
/api/canvas/generation-task`（各建一张生成任务卡）。这一格的产品实现是
`canvas/service.py::Canvas.create_generation_task_card` 的
`get_canvas()` → `replace_canvas(canvas=...)` 两步读改写（docstring 自述
"这一步不是原子的"）。判据按**不丢更新/不假成功**写：

1. **每个 201 的 `nodeId` 必须在末态画布里找得到**——回了 201 却说不出卡在哪，
   就是假成功（服务层自己也是这么判的：找不到就 500）；
2. 末态卡集合只能由"201 的 nodeId"组成；被拒的那一发**不许**留半张卡；
3. 若两发都 201 ⇒ 两张卡都在（未来改用 `mutate=` 的合法收口）；
   若一发 201、一发 409 ⇒ 409 必须是该路由既定形状的结构化体
   （`CANVAS_DESTRUCTIVE_SAVE_REJECTED` 那一族：`{statusCode,error,code,reason,
   message,currentNodeCount,incomingNodeCount}`）；
4. 末态节点集合恰等于 201 那一发的卡（多一张或少一张都红）。

## 为什么今天可能一绿一红（两种合法收口）

今天是"读 → 改 → 整份写"：两发都先读到同一份旧画布，后写者的入站快照里没有
先落那张卡 ⇒ `canvas/shrink_guard.py::decide_destructive_write` 判成"删除没举证"
⇒ 409。所以**今天预期是 201＋409**（响亮拒绝，不是静默丢卡）。若将来改用
`replace_canvas(mutate=...)` 把读改写收进同一临界区，两发都 201、两张卡都在，
本件照样绿。**只有"两发都 201 但少一张卡"或"409 不是结构化体"才红。**

## 确定性：栅栏钉在哪（先证第二发读到的是旧画布）

服务进程 bootstrap 包 `Canvas.get_canvas`：arm 之后的前两次调用各自在
ticket 文件上停住（**读发生在停住之前**，拿到的就是当时的旧画布）。父进程次序＝
A 读 → B 读 → 放 A → 等 A 的 `replace` 结束 → 放 B。于是
`B 的读时刻 < A 的写开始时刻` 是可算的；先断这条，再谈末态。

## 不证明

- 不证明组执行 `execute-group` 的重入闸（`tests/integration/test_concurrent_dispatch_gate.py`）
  与同层 worker 池（`tests/canvas/test_group_executor_concurrency.py`）；
- 不证明生成账本（另见 `test_concurrency_generation_begin_vs_settle.py`）；
- 不证明跨进程：`server/entry.py::main` 的 `acquire_workspace_lock` 保证同一
  工作区只起一个网关进程（本件是同一服务进程内的两个真 HTTP 请求）。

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

TASK_CARD_API_PATH = "/api/canvas/generation-task"
CANVAS_API_PATH = "/api/canvas"
DESTRUCTIVE_CODE = "CANVAS_DESTRUCTIVE_SAVE_REJECTED"

SERVER_READY_TIMEOUT_SECONDS = 120.0
READY_POLL_SECONDS = 0.1
HTTP_TIMEOUT_SECONDS = 30.0
THREAD_JOIN_TIMEOUT_SECONDS = 60.0
LOG_WAIT_TIMEOUT_SECONDS = 30.0
LOG_POLL_SECONDS = 0.01
FREE_PORT_HOST = "127.0.0.1"

BODY_BY_TAG: dict[str, dict[str, Any]] = {
    "a": {"nodeType": "image", "modelId": "model-a", "prompt": "卡 A"},
    "b": {"nodeType": "image", "modelId": "model-b", "prompt": "卡 B"},
}

# 测试侧钩子：arm 后前两次 get_canvas 各自在 ticket 文件上停住（读已发生）。
BOOTSTRAP_SOURCE = r'''
import asyncio
import json
import os
import threading
import time
from pathlib import Path

from canvas import service as service_module

_ARM_FILE = Path(os.environ["GTC_ARM_FILE"])
_RELEASE_DIR = Path(os.environ["GTC_RELEASE_DIR"])
_LOG_FILE = Path(os.environ["GTC_LOG_FILE"])

_log_lock = threading.Lock()
_gate_lock = threading.Lock()
_gate_tickets = 0


def _record(stage, event, **extra):
    with _log_lock:
        with _LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(
                {
                    "stage": stage,
                    "event": event,
                    "thread": threading.get_ident(),
                    # perf_counter_ns：Windows 的 monotonic tick 约 15.6ms，读/写两拍会并列；
                    # ns 计数器的分辨率远小于本件要证的窗口。
                    "at": time.perf_counter_ns(),
                    **extra,
                },
                ensure_ascii=False,
            ) + "\n")


_original_get = service_module.Canvas.get_canvas


async def _get_with_gate(self):
    global _gate_tickets
    canvas = await _original_get(self)  # 读发生在停住之前：拿到的就是当时的旧画布
    ticket = None
    if _ARM_FILE.exists():
        with _gate_lock:
            if _gate_tickets < 2:
                ticket = _gate_tickets
                _gate_tickets += 1
    if ticket is not None:
        _record("get", "read", ticket=ticket)
        release = _RELEASE_DIR / f"ticket-{ticket}"
        while not release.exists():
            await asyncio.sleep(0.005)
        _record("get", "released", ticket=ticket)
    return canvas


service_module.Canvas.get_canvas = _get_with_gate


_original_replace = service_module.Canvas.replace_canvas


async def _replace_with_log(self, **kwargs):
    if _ARM_FILE.exists():
        _record("replace", "start")
    try:
        return await _original_replace(self, **kwargs)
    finally:
        if _ARM_FILE.exists():
            _record("replace", "end")


service_module.Canvas.replace_canvas = _replace_with_log

from server.entry import main  # noqa: E402

main(Path(os.environ["GTC_CANVAS_JSON"]), port=int(os.environ["GTC_PORT"]))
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


def _start_server(
    tmp_path: Path,
) -> tuple[subprocess.Popen[bytes], str, Path, Path, Path, Path]:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log_path = tmp_path / "server.log"
    arm_file = tmp_path / "task-card.arm"
    release_dir = tmp_path / "release"
    release_dir.mkdir()
    fence_log = tmp_path / "task-card-fence.jsonl"
    bootstrap_path = tmp_path / "task_card_bootstrap.py"
    bootstrap_path.write_text(BOOTSTRAP_SOURCE, encoding="utf-8")

    port = _free_port()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SOURCE_DIR)
    env["STARDUST_DATA_DIR"] = str(tmp_path / "hub")
    env["STARDUST_LOG_DIR"] = str(tmp_path / "logs")
    env["COMFYUI_BASE_URL"] = "http://127.0.0.1:9"
    env["GTC_ARM_FILE"] = str(arm_file)
    env["GTC_RELEASE_DIR"] = str(release_dir)
    env["GTC_LOG_FILE"] = str(fence_log)
    env["GTC_CANVAS_JSON"] = str(workspace / "canvas.json")
    env["GTC_PORT"] = str(port)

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
    return process, base_url, arm_file, release_dir, fence_log, log_path


def _read_fence_records(log_path: Path) -> list[dict[str, Any]]:
    if not log_path.exists():
        return []
    records: list[dict[str, Any]] = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        records.append(json.loads(line))
    return records


def _wait_for_record(
    log_path: Path,
    predicate: Any,
    description: str,
) -> dict[str, Any]:
    deadline = time.monotonic() + LOG_WAIT_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        for record in _read_fence_records(log_path):
            if predicate(record):
                return record
        time.sleep(LOG_POLL_SECONDS)
    raise AssertionError(
        f"等不到 {description} 栅栏记录（实际记录：{_read_fence_records(log_path)}）"
    )


def _create_card(base_url: str, body: dict[str, Any]) -> httpx.Response:
    with httpx.Client(base_url=base_url, timeout=HTTP_TIMEOUT_SECONDS) as client:
        return client.post(TASK_CARD_API_PATH, json=body)


def _get_canvas(base_url: str) -> httpx.Response:
    with httpx.Client(base_url=base_url, timeout=HTTP_TIMEOUT_SECONDS) as client:
        return client.get(CANVAS_API_PATH)


def test_两发并发建任务卡_201的卡必须落盘且不静默丢(tmp_path: Path) -> None:
    """并发建卡：每个 201 的 nodeId 都在末态画布；被拒那发不留半张卡。"""
    process, base_url, arm_file, release_dir, fence_log, log_path = _start_server(
        tmp_path
    )
    responses: dict[str, httpx.Response] = {}
    errors: list[BaseException] = []
    result_lock = threading.Lock()

    def create(tag: str) -> None:
        try:
            response = _create_card(base_url, BODY_BY_TAG[tag])
            with result_lock:
                responses[tag] = response
        except BaseException as error:  # noqa: BLE001 —— 线程异常要带回主线程
            with result_lock:
                errors.append(error)

    try:
        arm_file.write_text("armed", encoding="utf-8")

        thread_a = threading.Thread(target=create, args=("a",), name="task-card-a")
        thread_a.start()
        read_a = _wait_for_record(
            fence_log,
            lambda record: record.get("stage") == "get"
            and record.get("event") == "read"
            and record.get("ticket") == 0,
            "A 读到画布",
        )

        thread_b = threading.Thread(target=create, args=("b",), name="task-card-b")
        thread_b.start()
        read_b = _wait_for_record(
            fence_log,
            lambda record: record.get("stage") == "get"
            and record.get("event") == "read"
            and record.get("ticket") == 1,
            "B 读到画布",
        )

        # 先放 A，等 A 的整份写结束；再放 B。
        (release_dir / "ticket-0").write_text("release", encoding="utf-8")
        replace_end_a = _wait_for_record(
            fence_log,
            lambda record: record.get("stage") == "replace"
            and record.get("event") == "end",
            "A 的整份写结束",
        )
        (release_dir / "ticket-1").write_text("release", encoding="utf-8")

        thread_a.join(timeout=THREAD_JOIN_TIMEOUT_SECONDS)
        thread_b.join(timeout=THREAD_JOIN_TIMEOUT_SECONDS)
        assert not thread_a.is_alive() and not thread_b.is_alive(), "建卡线程没有退出"

        # ★ 先证窗口：B 的读发生在 A 的写开始之前（B 手里是旧画布）。
        replace_start_a = _wait_for_record(
            fence_log,
            lambda record: record.get("stage") == "replace"
            and record.get("event") == "start",
            "A 的整份写开始",
        )
        assert float(read_b["at"]) < float(replace_start_a["at"]) < float(
            replace_end_a["at"]
        ), (
            "第二发没有读到旧画布（栅栏未踩中），本跑不能用来证明并发："
            f"A_read={read_a} B_read={read_b} "
            f"A_replace={replace_start_a}->{replace_end_a}；"
            f"栅栏记录={_read_fence_records(fence_log)}"
        )
        print(
            "[GTC-BARRIER-HIT] "
            f"A_read={read_a['at']:.6f} B_read={read_b['at']:.6f} "
            f"A_write=[{replace_start_a['at']:.6f},{replace_end_a['at']:.6f}]"
        )

        assert errors == [], f"并发建卡线程异常：{errors}"
        assert set(responses) == {"a", "b"}, f"两发没有都拿到回体：{sorted(responses)}"

        created: dict[str, str] = {}
        rejected: dict[str, httpx.Response] = {}
        for tag, response in responses.items():
            if response.status_code == HTTPStatus.CREATED:
                body = response.json()
                node_id = body.get("nodeId")
                assert isinstance(node_id, str) and node_id, (
                    f"{tag} 的 201 回体缺 nodeId：{body}"
                )
                created[tag] = node_id
            else:
                rejected[tag] = response

        assert created, (
            "两发都没成功——至少应有一发 201："
            + "; ".join(
                f"{tag}={response.status_code} {response.text[:400]}"
                for tag, response in responses.items()
            )
        )

        for tag, response in rejected.items():
            assert response.status_code == HTTPStatus.CONFLICT, (
                f"{tag} 被拒但状态码不是 409（该路由的既有拒绝族是 409）："
                f"status={response.status_code} body={response.text[:800]}"
            )
            try:
                body = response.json()
            except ValueError:
                raise AssertionError(f"{tag} 的 409 回体不是 JSON：{response.text[:400]}") from None
            assert body.get("code") == DESTRUCTIVE_CODE, (
                "409 不是该路由既定形状的破坏性拒绝——两发读到同一旧画布时，"
                "后写者的入站快照缺先落那张卡，应走 `decide_destructive_write`："
                f"body={body}"
            )
            assert {
                "statusCode",
                "error",
                "code",
                "reason",
                "message",
                "currentNodeCount",
                "incomingNodeCount",
            } <= set(body), (
                "409 回体缺该路由既有破坏性拒绝的键（`error_body` 的七键）："
                f"body={body}"
            )
            assert isinstance(body.get("message"), str) and body["message"].strip(), (
                f"{tag} 的 409 回体缺非空 message：{body}"
            )

        final = _get_canvas(base_url)
        assert final.status_code == HTTPStatus.OK, final.text
        final_node_ids = [node.get("id") for node in final.json().get("nodes", [])]

        # ★ 每个 201 的卡都必须在末态画布里——这是"不假成功"的硬判据。
        missing = [tag for tag, node_id in created.items() if node_id not in final_node_ids]
        assert not missing, (
            "回了 201 却没找到那张卡（假成功/静默丢卡）："
            f"缺={missing}；201={created}；末态节点={final_node_ids}；"
            f"状态码={ {tag: response.status_code for tag, response in responses.items()} }；"
            f"服务日志尾：\n{_read_log_tail(log_path)}"
        )
        # 末态不许有 201 之外的卡（被拒那发留下半张卡也是丢/多更新）。
        assert set(final_node_ids) == set(created.values()), (
            "末态节点集合与 201 的卡对不上（多出或缺少）："
            f"201={sorted(created.values())} 末态={sorted(final_node_ids)}；"
            f"状态码={ {tag: response.status_code for tag, response in responses.items()} }"
        )
        print(
            "[GTC-RESULT] "
            f"statuses={ {tag: response.status_code for tag, response in responses.items()} } "
            f"created={created} final_nodes={final_node_ids}"
        )
    finally:
        (release_dir / "ticket-0").write_text("release", encoding="utf-8")
        (release_dir / "ticket-1").write_text("release", encoding="utf-8")
        if process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass
