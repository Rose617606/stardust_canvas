r"""故障注入接缝 ③：**写盘中途杀进程 → 重启 → 状态一致**。

## 这条接缝查什么

真 `server.entry.main` 子进程 ＋ 真 HTTP ＋ 真盘。取上传提交的**发布窗口**：

```
POST /api/upload (staging=true)   → 暂存文件落盘
POST /api/upload/commit          → 先落 journal → 再 os.link 发布到工作区根
```

测试侧在 `canvas.upload_commit._link_upload_commit_target` 外面挂一个**确定性栅栏**：
armed 时写 marker 后阻塞。父进程看到 marker 立刻 `Process.kill()`（Windows =
TerminateProcess，不跑任何关闭扫）。于是被杀死的位置是钉死的：

- journal **已经**落盘（发布意图在）；
- 目标文件**还没有**建立（硬链接未发生）。

## 判据（用户可见契约）

1. **不丢更新**：重启后的启动恢复（`recover_upload_commit_journals`）把这次提交
   **推完**——目标文件出现且字节与上传内容完全一致；HTTP 读口读得到；
2. **不孤儿**：盘上没有半截临时件（`.stardust-upload-commit-*.tmp`），journal 在恢复后
   仍可被 `finalize` 正常收掉（它是恢复记录，不是垃圾）；
3. **不卡死在途**：同一个 `operationId` 再提交一次是**幂等**的（201、同一映射、
   不产生第二份文件）；`finalize` 后 journal 与暂存源被清掉；
4. **服务能重启**：同一工作区第二次启动仍能就绪（工作区锁随进程死亡由内核释放）。

## 窗口证中

`[FAULT-HOOK] kill-at-link` 行 ＋ marker 文件里的 `destination` ＋ kill 前 journal
文件确实在盘上 ＋ kill 前目标文件确实不在。四条缺一条就先红，不让“没撞上”冒充绿。

## 不证明

- 不证明 SQLite 事务中途被杀的恢复（另有 WAL 原子性；本测试只打文件发布窗口）；
- 不证明真实断电；`Process.kill()` 的语义见 `tests/integration/conftest.py`。
"""

from __future__ import annotations

import os
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fault_harness import (  # noqa: E402
    ManagedServer,
    require_hook,
    start_server,
    wait_for_marker,
    wait_until,
)

UPLOAD_URL = "/api/upload"
COMMIT_URL = "/api/upload/commit"
FINALIZE_URL = "/api/upload/commit/finalize"
CONTENT_URL = "/api/files/content"

FILE_NAME = "fault-payload.txt"
FILE_BYTES = ("故障注入：写盘中途杀进程 " * 64).encode("utf-8")
JOURNAL_DIR = Path(".stardust") / ".tmp" / "upload-commit-journals"
STAGING_DIR = Path(".stardust") / ".tmp" / "uploads"
COPY_TEMP_PREFIX = ".stardust-upload-commit-"

#: 提交请求在进程被杀后不会返回；给它一个短超时，别把收尾拖到 30s。
COMMIT_REQUEST_TIMEOUT_SECONDS = 5.0


@pytest.fixture
def servers(tmp_path: Path) -> Iterator[Any]:
    started: list[ManagedServer] = []

    def _start(**kwargs: Any) -> ManagedServer:
        server = start_server(tmp_path, **kwargs)
        started.append(server)
        return server

    yield _start
    for server in started:
        server.kill()


def _upload_staged(client: httpx.Client) -> str:
    response = client.post(
        UPLOAD_URL,
        files={"file": (FILE_NAME, FILE_BYTES, "text/plain")},
        data={"staging": "true"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body.get("ok") is True and body.get("staged") is True, body
    staged_path = body.get("path")
    assert isinstance(staged_path, str) and staged_path.startswith(STAGING_DIR.as_posix() + "/"), body
    return staged_path


def _temporary_leftovers(root: Path) -> list[Path]:
    return sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and path.name.startswith(COPY_TEMP_PREFIX)
    )


def test_发布中途杀进程_重启后恢复_不丢不孤儿不卡在途(
    tmp_path: Path, servers: Any
) -> None:
    operation_id = str(uuid.uuid4())
    arm_file = tmp_path / "kill.arm"
    marker_file = tmp_path / "kill.marker"

    # 第一段：起服务、暂存上传、在「journal 已落 / link 未发」处被杀。
    arm_file.write_text("armed", encoding="utf-8")
    server = servers(
        comfyui_base_url="http://127.0.0.1:9",  # 本用例不碰生成链
        kill_arm=arm_file,
        kill_marker=marker_file,
    )
    require_hook(server, "kill-at-link")

    commit_errors: list[BaseException] = []
    commit_outcome: list[Any] = []

    with httpx.Client(
        base_url=server.base_url, timeout=30.0, trust_env=False
    ) as client:
        staged_path = _upload_staged(client)

        def _commit() -> None:
            try:
                with httpx.Client(
                    base_url=server.base_url,
                    timeout=COMMIT_REQUEST_TIMEOUT_SECONDS,
                    trust_env=False,
                ) as commit_client:
                    response = commit_client.post(
                        COMMIT_URL,
                        json={"paths": [staged_path], "operationId": operation_id},
                    )
                    commit_outcome.append(
                        (response.status_code, response.text[:200])
                    )
            except BaseException as error:  # noqa: BLE001 —— 进程被杀后这里是预期路径
                commit_errors.append(error)

        thread = threading.Thread(target=_commit, name="fault-commit", daemon=True)
        thread.start()

        marker = wait_for_marker(
            marker_file, timeout=20.0, description="提交走到硬链接发布栅栏"
        )

    destination = Path(str(marker["destination"]))
    journal_file = server.workspace / JOURNAL_DIR / f"{operation_id}.json"
    assert journal_file.is_file(), (
        "kill 之前 journal 不在盘上——这一枪没有打在「发布意图已落、链接未建」窗口："
        f"{journal_file}"
    )
    assert not destination.exists(), (
        "kill 之前目标文件已经建立——栅栏放得太晚，这一跑证明不了「发布中途被杀」："
        f"{destination}"
    )
    assert server.process.poll() is None, "kill 之前服务进程已经自己退出了"

    # 窗口证中结果先打印（报告可回取）。
    print(
        f"[KILL-WINDOW-HIT] operation_id={operation_id} "
        f"journal={journal_file.name} destination={destination.name} "
        f"source_bytes={len(FILE_BYTES)}"
    )

    server.kill()
    thread.join(timeout=10.0)
    print(
        f"[KILL-CLIENT-READING] errors={commit_errors!r} outcome={commit_outcome!r} "
        f"thread_alive={thread.is_alive()}"
    )
    # 恢复期不能再被同一道栅栏拦住（arm 必须在重启前摘掉）。
    arm_file.unlink()

    # 第二段：同一工作区重启。启动恢复在 uvicorn 就绪之前同步跑（entry.boot_workspace）。
    restarted = servers(
        comfyui_base_url="http://127.0.0.1:9",
        workspace=server.workspace,
    )

    # 不丢更新：恢复把发布推完，内容与上传载荷完全一致。
    wait_until(
        destination.exists,
        timeout=20.0,
        description="重启恢复后目标文件出现（不丢更新）",
    )
    assert destination.read_bytes() == FILE_BYTES, (
        "恢复后的目标文件内容与上传载荷不一致（半截/串写）："
        f"len(actual)={destination.stat().st_size} len(expected)={len(FILE_BYTES)}"
    )

    # 用户可见：真 HTTP 读口读得到原始文本。
    relative = destination.relative_to(server.workspace).as_posix()
    with httpx.Client(
        base_url=restarted.base_url, timeout=30.0, trust_env=False
    ) as client:
        content = client.get(CONTENT_URL, params={"path": relative})
        assert content.status_code == 200, content.text
        assert content.json().get("content") == FILE_BYTES.decode("utf-8")

        # 不孤儿：没有半截临时件。
        leftovers = _temporary_leftovers(server.workspace)
        assert leftovers == [], f"恢复后盘上留下半截临时件：{[str(p) for p in leftovers]}"

        # 不卡死在途：同 operationId 再提交一次是幂等的，不产生第二份文件。
        replay = client.post(
            COMMIT_URL, json={"paths": [staged_path], "operationId": operation_id}
        )
        assert replay.status_code == 201, replay.text
        replay_body = replay.json()
        committed = replay_body.get("committed")
        assert isinstance(committed, list) and len(committed) == 1, replay_body
        assert committed[0].get("to") == relative, replay_body
        copies = [
            path
            for path in server.workspace.iterdir()
            if path.is_file() and path.name.startswith("fault-payload")
        ]
        assert len(copies) == 1, f"幂等重放产生了多份文件：{[p.name for p in copies]}"

        # finalize：journal 与暂存源收干净，目标文件不动。
        finalized = client.post(FINALIZE_URL, json={"operationId": operation_id})
        assert finalized.status_code == 201, finalized.text

    assert not journal_file.exists(), "finalize 后 journal 还在盘上"
    assert not (server.workspace / staged_path).exists(), "finalize 后暂存源还在盘上"
    assert destination.read_bytes() == FILE_BYTES, "finalize 改动了已发布文件"
    print(
        "[KILL-RECOVERY-READING] "
        f"destination_bytes={destination.stat().st_size} content_http=200 "
        f"replay=201 finalize=201 leftovers=0 journal_cleared=True"
    )

    # 失败侧观测：提交请求必然没拿到 2xx（进程被杀）。具体形态取决于客户端/传输层
    # （连接重置、短读、或空 503），这里只钉“没有假成功”。
    assert commit_errors or commit_outcome, (
        "提交线程既没有异常也没有回体——这一跑的客户端读数不成立"
    )
    for status_code, text in commit_outcome:
        assert not 200 <= status_code < 300, (
            f"进程被杀后提交请求居然拿到 2xx（{status_code}）：{text!r}"
        )


# ── 附：崩溃后的孤儿暂存目录（重启清剪）────────────────────────────────────


STAGING_RETENTION_DAYS = 7
STALE_AGE_SECONDS = (STAGING_RETENTION_DAYS + 1) * 24 * 60 * 60


def test_重启后孤儿暂存目录被清剪_新鲜目录保留(
    tmp_path: Path, servers: Any
) -> None:
    """启动期 `prune_abandoned_staged_uploads` 必须清掉 >7 天的暂存世代。

    ★ 当前产品红（证据在报告）：`canvas/upload_commit.py` 的
    `prune_abandoned_staged_uploads` 对 `os.scandir` 的 `DirEntry` 用了
    `with file_entry:`；Python 3.14 的 `nt.DirEntry` 没有上下文管理器协议 ⇒
    函数在第一个条目上抛 `TypeError`，被 `entry.boot_workspace` 的 `_warn_only`
    吞成一条 warning，**整趟清剪一行都没做**（连 7 天前的也不删）。

    判据只钉用户可见契约：崩溃/中断留下的旧暂存件不该永远堆在盘上；
    新鲜件（7 天内）必须保留（保护在途上传）。
    """
    workspace = tmp_path / "workspace"
    staging_root = workspace / ".stardust" / ".tmp" / "uploads"
    stale_dir = staging_root / str(uuid.uuid4())
    fresh_dir = staging_root / str(uuid.uuid4())
    stale_dir.mkdir(parents=True)
    fresh_dir.mkdir(parents=True)
    stale_file = stale_dir / "stale.bin"
    fresh_file = fresh_dir / "fresh.bin"
    stale_file.write_bytes(b"stale")
    fresh_file.write_bytes(b"fresh")
    old_epoch = time.time() - STALE_AGE_SECONDS
    os.utime(stale_file, (old_epoch, old_epoch))
    os.utime(stale_dir, (old_epoch, old_epoch))

    server = servers(
        comfyui_base_url="http://127.0.0.1:9",
        workspace=workspace,
    )

    # 先证负控：新鲜件（7 天内）必须保留——排除“把整棵暂存树都清了”的假修复。
    assert fresh_file.exists(), "重启把 7 天内的在途暂存件也清了（误伤）"
    # 再证正题：旧孤儿必须被清掉。
    assert not stale_file.exists(), (
        "重启后 >7 天的孤儿暂存件仍在盘上——清剪没有生效"
        f"（日志尾：\n{server.log_tail()}）"
    )
