r"""并发数据面⑤上传提交：两发并发把**同名不同内容**的暂存件提交到工作区根。

## 这条证什么

真 `server.entry.main` ＋ 真 HTTP ＋ 真盘：两个不同 `operationId` 的
`POST /api/upload/commit` 同时提交各自那一份 `same.png`（字节不同）。判据：

1. **两发都 201**（各自成功，不静默丢一份）；
2. 两发回体的 `committed[].to` 恰好落在 `same.png` 与 `same(1).png` 两个不同目标；
3. 两个目标的字节**各自与它那一发的暂存内容完全一致**（没有互相覆盖、没有串写）；
4. 两份 operation ledger 都落盘，且各自记录的 `to` 与回体一致；
5. 盘上不留下上传提交的临时件（`_copy_upload_commit_target_atomically` 的
   `.stardust-upload-commit-*.tmp` 一族）。

## 为什么今天应该是绿（这条是缺口补测，不是红测）

发布本体走 `canvas/upload_commit.py` 的 `_link_upload_commit_target`：先
`os.link(source, destination)`（**无覆盖**），`FileExistsError` 落回
`_commit_staged_files_task` 的 `except FileExistsError: continue`，重新
`lstat` 目标、走 `_find_available_upload_commit_target` 退避到 `same(1).png`。
这条路径在仓里**没有任何并发测试**（审计第 5.1 节的"上传提交台账"零并发一格）。
**一旦有人把发布改成"先查再写"或让复制回退覆盖目标，本测试会红。**

## 确定性：栅栏钉在哪（先证两发都在同一目标上，再放行）

子进程 bootstrap 在服务进程内包一层 `_create_upload_commit_hard_link`（产品零
改动），按**暂存源路径**只拦第一次发布尝试：两发都到达"准备 link 同一候选名
`same.png`"那一刻，`threading.Barrier(2)` 才放行。父进程先断"两条 before 记录的
目标都是 `same.png`、两条 after 记录都在"——栅栏没踩中就直接红，不让"没撞上"
冒充绿。重试（退避到 `same(1).png`）不再次过栅栏（同一源路径只拦一次）。

## 不证明

- 不证明同一 `operationId` 的两发（进程内 `_operation_lock` / `_IN_FLIGHT_COMMITS`
  已在别处覆盖）；
- 不证明缩略图/入册后的资产行内容；不证明 abort/finalize 的并发；
- 不证明跨进程：`server/entry.py::main` 的 `acquire_workspace_lock` 保证同一
  工作区只起一个网关进程（本测试是同一服务进程内的两个真 HTTP 请求）。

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
import uuid
from http import HTTPStatus
from pathlib import Path
from typing import Any

import httpx

from canvas.upload_commit import UPLOAD_COMMIT_LEDGER_DIR

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIR = REPO_ROOT / "src"
# Why 允许覆盖：`.venv` 可能只是文档闸的精简环境（缺 fastapi/anyio/click）；
# 接缝全量必须用与 pytest 同一套依赖的解释器起真服务（缺省＝当前解释器）。
VENV_PYTHON = Path(
    os.environ.get("SEAM_SERVER_PYTHON") or sys.executable
).resolve()

UPLOAD_API_PATH = "/api/upload"
COMMIT_API_PATH = "/api/upload/commit"
READY_API_PATH = "/api/canvas"

SHARED_FILENAME = "same.png"
FIRST_TARGET = SHARED_FILENAME
SECOND_TARGET = "same(1).png"
EXPECTED_TARGETS = frozenset({FIRST_TARGET, SECOND_TARGET})

PAYLOAD_BY_TAG: dict[str, bytes] = {
    "a": b"same-name-payload-a",
    "b": b"same-name-payload-b",
}

SERVER_READY_TIMEOUT_SECONDS = 120.0
READY_POLL_SECONDS = 0.1
HTTP_TIMEOUT_SECONDS = 30.0
THREAD_JOIN_TIMEOUT_SECONDS = 60.0
LINK_BARRIER_TIMEOUT_SECONDS = 20.0
FREE_PORT_HOST = "127.0.0.1"

# 测试侧钩子：只包发布原语 `_create_upload_commit_hard_link`，按源路径只拦第一次。
BOOTSTRAP_SOURCE = r'''
import json
import os
import threading
import time
from pathlib import Path

from canvas import upload_commit as upload_commit_module

_ARM_FILE = Path(os.environ["UPC_ARM_FILE"])
_LOG_FILE = Path(os.environ["UPC_LOG_FILE"])
_BARRIER_TIMEOUT = float(os.environ["UPC_BARRIER_TIMEOUT"])

_log_lock = threading.Lock()
_gated_sources = set()
_barrier = threading.Barrier(2)


def _record(event, **extra):
    with _log_lock:
        with _LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(
                {"event": event, "thread": threading.get_ident(), "at": time.monotonic(), **extra},
                ensure_ascii=False,
            ) + "\n")


_original_link = upload_commit_module._create_upload_commit_hard_link


def _link_with_barrier(source, destination):
    gate = False
    if _ARM_FILE.exists():
        with _log_lock:
            if source not in _gated_sources:
                _gated_sources.add(source)
                gate = True
    if gate:
        _record("link_before", destination=os.path.basename(destination))
        try:
            _barrier.wait(timeout=_BARRIER_TIMEOUT)
        except threading.BrokenBarrierError:
            _record("link_timeout", destination=os.path.basename(destination))
            # 栅栏没等到另一半：照常发布，由父进程的"踩中"断言判红。
        else:
            _record("link_after", destination=os.path.basename(destination))
    return _original_link(source, destination)


upload_commit_module._create_upload_commit_hard_link = _link_with_barrier

from server.entry import main  # noqa: E402

main(Path(os.environ["UPC_CANVAS_JSON"]), port=int(os.environ["UPC_PORT"]))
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
) -> tuple[subprocess.Popen[bytes], str, Path, Path, Path, Path]:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    log_path = tmp_path / "server.log"
    arm_file = tmp_path / "upload.arm"
    fence_log = tmp_path / "link-fence.jsonl"
    bootstrap_path = tmp_path / "upload_bootstrap.py"
    bootstrap_path.write_text(BOOTSTRAP_SOURCE, encoding="utf-8")

    port = _free_port()
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SOURCE_DIR)
    env["STARDUST_DATA_DIR"] = str(tmp_path / "hub")
    env["STARDUST_LOG_DIR"] = str(tmp_path / "logs")
    env["COMFYUI_BASE_URL"] = "http://127.0.0.1:9"
    env["UPC_ARM_FILE"] = str(arm_file)
    env["UPC_LOG_FILE"] = str(fence_log)
    env["UPC_BARRIER_TIMEOUT"] = str(LINK_BARRIER_TIMEOUT_SECONDS)
    env["UPC_CANVAS_JSON"] = str(workspace / "canvas.json")
    env["UPC_PORT"] = str(port)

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
    return process, base_url, arm_file, fence_log, log_path, workspace


def _read_fence_records(log_path: Path) -> list[dict[str, Any]]:
    if not log_path.exists():
        return []
    records: list[dict[str, Any]] = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        records.append(json.loads(line))
    return records


def _stage_upload(base_url: str, payload: bytes) -> str:
    """经真路由落一份暂存件，回工作区相对路径。"""
    with httpx.Client(base_url=base_url, timeout=HTTP_TIMEOUT_SECONDS) as client:
        response = client.post(
            UPLOAD_API_PATH,
            files={"file": (SHARED_FILENAME, payload, "image/png")},
            data={"staging": "true"},
        )
    assert response.status_code == HTTPStatus.CREATED, (
        f"暂存上传失败：status={response.status_code} body={response.text[:400]}"
    )
    body = response.json()
    assert body.get("staged") is True, f"上传没有落成暂存件：{body}"
    path = body.get("path")
    assert isinstance(path, str) and path, f"暂存回体缺 path：{body}"
    return path


def _commit_one(base_url: str, path: str, operation_id: str) -> httpx.Response:
    with httpx.Client(base_url=base_url, timeout=HTTP_TIMEOUT_SECONDS) as client:
        return client.post(
            COMMIT_API_PATH,
            json={"paths": [path], "operationId": operation_id},
        )


def _committed_targets(body: dict[str, Any]) -> list[str]:
    committed = body.get("committed")
    assert isinstance(committed, list) and committed, f"提交回体缺 committed：{body}"
    targets: list[str] = []
    for mapping in committed:
        assert isinstance(mapping, dict), f"committed 条目不是对象：{mapping}"
        target = mapping.get("to")
        assert isinstance(target, str) and target, f"committed 条目缺 to：{mapping}"
        targets.append(target)
    return targets


def test_两发并发提交同名暂存件_不覆盖且各自成功(tmp_path: Path) -> None:
    """两发并发提交同名不同内容 ⇒ 目标自动退避、字节各归各、账本一致。"""
    process, base_url, arm_file, fence_log, log_path, workspace = _start_server(tmp_path)
    responses: dict[str, httpx.Response] = {}
    errors: list[BaseException] = []
    result_lock = threading.Lock()
    staged_paths: dict[str, str] = {}
    operation_ids: dict[str, str] = {}

    try:
        for tag, payload in PAYLOAD_BY_TAG.items():
            staged_paths[tag] = _stage_upload(base_url, payload)
            operation_ids[tag] = str(uuid.uuid4())
        # 两个暂存件同名、不同内容、住在不同的世代目录。
        assert len(set(staged_paths.values())) == len(PAYLOAD_BY_TAG)
        assert all(path.endswith("/" + SHARED_FILENAME) for path in staged_paths.values())
        assert not (workspace / FIRST_TARGET).exists()

        arm_file.write_text("armed", encoding="utf-8")
        client_barrier = threading.Barrier(len(PAYLOAD_BY_TAG))

        def commit(tag: str) -> None:
            try:
                client_barrier.wait(timeout=LINK_BARRIER_TIMEOUT_SECONDS)
                response = _commit_one(base_url, staged_paths[tag], operation_ids[tag])
                with result_lock:
                    responses[tag] = response
            except BaseException as error:  # noqa: BLE001 —— 线程异常要带回主线程
                with result_lock:
                    errors.append(error)

        threads = [
            threading.Thread(target=commit, args=(tag,), name=f"upload-commit-{tag}")
            for tag in PAYLOAD_BY_TAG
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=THREAD_JOIN_TIMEOUT_SECONDS)

        assert errors == [], f"并发提交线程异常：{errors}"
        assert set(responses) == set(PAYLOAD_BY_TAG), (
            f"两发没有都拿到回体：{sorted(responses)}"
        )

        records = _read_fence_records(fence_log)
        before = [record for record in records if record.get("event") == "link_before"]
        after = [record for record in records if record.get("event") == "link_after"]
        timeouts = [record for record in records if record.get("event") == "link_timeout"]
        assert len(before) == len(PAYLOAD_BY_TAG), (
            f"发布栅栏只截到 {len(before)} 发（期望 {len(PAYLOAD_BY_TAG)} 发）——"
            f"本跑没有把两发都按在同一目标上，不能当作并发证据：{records}"
        )
        assert all(record.get("destination") == SHARED_FILENAME for record in before), (
            "两发到达发布栅栏时目标不是同一个 `same.png`——竞态窗口没有形成："
            f"{before}"
        )
        assert len(after) == len(PAYLOAD_BY_TAG) and not timeouts, (
            "发布栅栏没有两发都放行（另一半没到或超时）——本跑不能证明并发："
            f"before={before} after={after} timeouts={timeouts}"
        )
        print(
            "[UPC-BARRIER-HIT] "
            + "; ".join(
                f"{record.get('event')}->{record.get('destination')}" for record in records
            )
        )

        for tag, response in responses.items():
            assert response.status_code == HTTPStatus.CREATED, (
                f"{tag} 的提交没有 201（同名不同内容必须自动退避，不许冲突/覆盖）："
                f"status={response.status_code} body={response.text[:800]}"
            )
        targets_by_tag: dict[str, str] = {}
        for tag, response in responses.items():
            targets = _committed_targets(response.json())
            assert len(targets) == 1, f"{tag} 的 committed 不是一条：{targets}"
            targets_by_tag[tag] = targets[0]
        assert set(targets_by_tag.values()) == EXPECTED_TARGETS, (
            "两发提交的目标不是 `same.png` ＋ `same(1).png`——有覆盖或落错名字："
            f"实际={targets_by_tag}；盘上={sorted(path.name for path in workspace.iterdir())}"
        )
        print(f"[UPC-RESULT] targets={targets_by_tag}")

        for tag, target in targets_by_tag.items():
            actual = (workspace / target).read_bytes()
            assert actual == PAYLOAD_BY_TAG[tag], (
                f"{target} 的字节不属于拿到它的那一发（{tag}）——内容互相覆盖或串写："
                f"期望={PAYLOAD_BY_TAG[tag]!r} 实际={actual!r}"
            )

        ledger_dir = workspace / UPLOAD_COMMIT_LEDGER_DIR
        for tag, operation_id in operation_ids.items():
            ledger_path = ledger_dir / f"{operation_id}.json"
            assert ledger_path.is_file(), f"{tag} 的 operation ledger 没落盘：{ledger_path}"
            ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
            ledger_targets = [
                mapping.get("to") for mapping in ledger.get("committed", [])
            ]
            assert ledger_targets == [targets_by_tag[tag]], (
                f"{tag} 的 ledger 与回体不一致：ledger={ledger_targets} "
                f"回体={targets_by_tag[tag]}"
            )

        leftovers = sorted(
            path.name for path in workspace.iterdir() if ".stardust-upload-commit-" in path.name
        )
        assert leftovers == [], f"上传提交在目标目录留下了临时件：{leftovers}"
    finally:
        if process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            pass
