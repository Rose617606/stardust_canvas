r"""故障注入接缝 ④：**盘写失败**。

## 这条接缝查什么

真 `server.entry.main` ＋ 真 HTTP ＋ 真盘，两格盘故障：

| 用例 | 故障 | 判据 |
|---|---|---|
| 目标目录是普通文件 | 真实文件系统错误（`os.makedirs` → `FileExistsError`） | 500 结构化错误；**源文件**不被写坏；无部分产物；服务可继续 |
| 写入抛 `ENOSPC` | 测试侧在 `_write_file_exclusive` 边界注入 `OSError(ENOSPC)` | 不假 201；暂存世代目录被清掉；无半截文件；摘下注入后可正常上传/提交 |

## 两种故障各自的窗口证中

- 目录是文件：不靠注入——前提就是真文件；用例先断它仍然是那个文件、字节未变，
  再断 500。
- ENOSPC：bootstrap 的 `[FAULT-HOOK] disk-enospc` 行 ＋ 注入边界写出的 marker
  （包含目标目录/文件名/字节数）。marker 不在就先红，不让“没踩中”冒充绿。

## 隔离

子进程 `cwd=tmp_path`：`upload_import._default_base_dir()` 的相对路径
`./output_files` 因此落在临时目录，不碰仓库/用户目录。工作区、日志、数据根全在
`tmp_path` 下。
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path
from typing import Any, Iterator

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fault_harness import (  # noqa: E402
    ManagedServer,
    require_hook,
    require_structured_error,
    start_server,
    wait_for_marker,
)

UPLOAD_URL = "/api/upload"
COMMIT_URL = "/api/upload/commit"
READY_URL = "/api/canvas"
FILE_NAME = "disk-fault.txt"
FILE_BYTES = ("盘写失败：不许假成功 " * 48).encode("utf-8")
DEFAULT_OUTPUT_DIR_NAME = "output_files"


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


def _exists_under(root: Path, name: str) -> list[Path]:
    return sorted(path for path in root.rglob(name) if path.is_file())


# ── 1. 目标目录是普通文件（真实文件系统错误）──────────────────────────────


def test_上传目标目录是文件_500结构化_目标文件不被写坏_服务可继续(
    tmp_path: Path, servers: Any
) -> None:
    """`/api/upload?useDefaultDir=true` 的目标路径是**普通文件** ⇒ 真实 EEXIST。

    判据不是“失败也要成功”，而是：①失败明确（`{code,message}`，不是裸 traceback）；
    ②**源文件**字节不变（没有被当成目录写坏）；③没有半截产物；④服务还能继续接活。
    """
    # 子进程 cwd=tmp_path；`_default_base_dir()` 会解析到它下面。
    output_dir = tmp_path / DEFAULT_OUTPUT_DIR_NAME
    sentinel = b"this path is a file, not a directory"
    output_dir.write_bytes(sentinel)

    server = servers(comfyui_base_url="http://127.0.0.1:9")

    with server.client() as client:
        response = client.post(
            UPLOAD_URL,
            files={"file": (FILE_NAME, FILE_BYTES, "text/plain")},
            data={"useDefaultDir": "true"},
        )

        assert response.status_code != 201, (
            f"目标目录是普通文件，上传却回了 201（假成功）：{response.status_code} {response.text}"
        )
        assert response.status_code == 500, (
            f"预期真实写盘错误折成 500，实际 {response.status_code}：{response.text}"
        )
        body = require_structured_error(response, keys=("code", "message"))
        assert body["code"] == "INTERNAL_ERROR", body

        # **源文件**没有被当成目录写坏/清掉。
        assert output_dir.is_file(), "写盘失败把 output_files（原本是文件）删掉或换型了"
        assert output_dir.read_bytes() == sentinel, "写盘失败改动了原文件字节"

        # 没有半截产物落到工作区/暂存目录。
        assert _exists_under(server.workspace, FILE_NAME) == [], (
            "写盘失败后盘上留下了上传件："
            f"{[str(p) for p in _exists_under(server.workspace, FILE_NAME)]}"
        )

        # 服务可继续：就绪口仍 200，随后一次正常暂存上传成功。
        assert client.get(READY_URL).status_code == 200
        recovered = client.post(
            UPLOAD_URL,
            files={"file": (FILE_NAME, FILE_BYTES, "text/plain")},
            data={"staging": "true"},
        )
        assert recovered.status_code == 201, recovered.text
        assert recovered.json().get("staged") is True, recovered.text
        staged = server.workspace / recovered.json()["path"]
        assert staged.read_bytes() == FILE_BYTES
        print(
            "[DISK-EEXIST-READING] "
            f"failed_status=500 code={body['code']} "
            "target_file_unchanged=True partial_files=0 "
            "service_healthy=True recovery_upload=201"
        )


# ── 2. 写入抛 ENOSPC（测试侧盘故障注入）──────────────────────────────────


def test_写盘ENOSPC_不假201_清理暂存_摘下注入后可恢复(
    tmp_path: Path, servers: Any
) -> None:
    """`_write_file_exclusive` 抛 `OSError(ENOSPC)` ⇒ 500；无半截文件；随后可上传/提交。"""
    arm_file = tmp_path / "disk.arm"
    marker_file = tmp_path / "disk.marker"
    arm_file.write_text("armed", encoding="utf-8")

    server = servers(
        comfyui_base_url="http://127.0.0.1:9",
        disk_fault_arm=arm_file,
        disk_fault_marker=marker_file,
    )
    require_hook(server, "disk-enospc")

    with server.client() as client:
        failed = client.post(
            UPLOAD_URL,
            files={"file": (FILE_NAME, FILE_BYTES, "text/plain")},
            data={"staging": "true"},
        )

        # 窗口证中：注入边界真的被走到，且拿到的是这一次上传的字节数。
        marker = wait_for_marker(
            marker_file, timeout=10.0, description="上传写盘走到 ENOSPC 注入点"
        )
        assert marker.get("name") == FILE_NAME, marker
        assert marker.get("bytes") == len(FILE_BYTES), marker
        print(f"[DISK-WINDOW-HIT] {marker}")

        assert failed.status_code != 201, (
            f"写盘抛 ENOSPC 却回了 201（假成功）：{failed.status_code} {failed.text}"
        )
        assert failed.status_code == 500, failed.text
        body = require_structured_error(failed, keys=("code", "message"))
        assert body["code"] == "INTERNAL_ERROR", body

        # 不半截：文件没落盘，暂存世代目录也被清掉（store_uploaded_file 的失败清理）。
        assert _exists_under(server.workspace, FILE_NAME) == [], (
            "ENOSPC 后盘上留下了半截上传件："
            f"{[str(p) for p in _exists_under(server.workspace, FILE_NAME)]}"
        )
        staging_root = server.workspace / ".stardust" / ".tmp" / "uploads"
        generation_dirs = (
            [path for path in staging_root.iterdir() if path.is_dir()]
            if staging_root.is_dir()
            else []
        )
        assert generation_dirs == [], (
            f"ENOSPC 后暂存世代目录没有被清理（孤儿）：{[str(p) for p in generation_dirs]}"
        )

        # 摘下注入 ⇒ 同一条口恢复：上传 201、提交 201、内容**按原值**落盘。
        arm_file.unlink()
        recovered = client.post(
            UPLOAD_URL,
            files={"file": (FILE_NAME, FILE_BYTES, "text/plain")},
            data={"staging": "true"},
        )
        assert recovered.status_code == 201, recovered.text
        staged_path = recovered.json()["path"]

        committed = client.post(
            COMMIT_URL,
            json={"paths": [staged_path], "operationId": str(uuid.uuid4())},
        )
        assert committed.status_code == 201, committed.text

    published = server.workspace / FILE_NAME
    assert published.is_file(), f"提交后目标文件不在工作区根：{published}"
    assert published.read_bytes() == FILE_BYTES, "恢复后落盘内容与上传载荷不一致"
