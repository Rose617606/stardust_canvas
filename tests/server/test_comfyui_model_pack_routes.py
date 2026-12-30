"""模型包三条 HTTP 路由（`GET status` / `POST install` / `POST cancel`）的契约。

契约来源：
- `server/routers/comfyui_models.py` 模块 docstring（202 新 / 200 已受理、已装或
  幂等哨兵、不同集合 409、取消首次 202 / 无活跃或已取消 200、动作闸 403、
  错误体五字段、`Cache-Control: no-store`）；
- `comfyui_backend/model_pack.py` 模块 docstring（状态形状、幂等集合、取消收口）；
- `packaging/model-packs/starter.json` 的产品真值（2026-10-26 P-264 增 layered/upscale，
  2026-10-31 增 FlashVSR，B4b-2 增 FLUX3 w4a8：
  图像 4＋FLUX3 Klein 4＋视频 5＋h3-t2v 5＋图层拆分 3＋超分 1＋SDXL Inpainting 4＋
  FlashVSR 4＝30 个条目、26 个唯一落点；全局 totalBytes 按落点去重＝150,359,222,316 B）。
  模型 starter-pack 设计文档（2026-10-22） 只写到部分包；本文件按清单真值断言，不按旧文档写。

本文件用 `create_app()` 真路由表；下载面全部注入假件，绝不联网、绝不真下 86 GB。
`tests/server/router_wiring_support.py` 的 `_real_app_client` 不自行 include_router，
所以路由没接进 `app.py` 时这些用例会 404（方向正确）。
"""

from __future__ import annotations

import copy
import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from comfyui_backend.model_pack import (
    ACTION_ALREADY_CANCELLING,
    ACTION_NOT_RUNNING,
    ModelPackError,
    ModelPackManager,
    is_operation_id,
)
from server.routers import comfyui_models as models_router
from server.routers.comfyui_runtime import (
    FORBIDDEN_CODE,
    RUNTIME_ACTION_HEADER,
    RUNTIME_ACTION_VALUE,
)
from tests.server.router_wiring_support import _real_app_client

STATUS_ROUTE = models_router.MODEL_STATUS_PATH
INSTALL_ROUTE = models_router.MODEL_INSTALL_PATH
CANCEL_ROUTE = "/api/runtime/models/cancel"
ACTION_HEADER = {RUNTIME_ACTION_HEADER: RUNTIME_ACTION_VALUE}
JSON_HEADERS = {**ACTION_HEADER, "Content-Type": "application/json"}

# 30 个条目里 h3-t2v 复用视频包 3 件、layered 复用 image 包 clip 1 件 ⇒ 全局字节按
# 落点去重（26 个落点）。包级求和是 181,244,098,851 B；状态口的 totalBytes 必须是
# 去重后的 150,359,222,316 B。
STARTER_TOTAL_BYTES = 150_359_222_316
STARTER_SDXL_TOTAL_BYTES = 6_938_041_649
STARTER_FLUX3_TOTAL_BYTES = 17_746_736_091
STARTER_H3_T2V_TOTAL_BYTES = 44_426_778_471
SNAPSHOT_KEYS = {
    "schemaVersion",
    "state",
    "packs",
    "totalBytes",
    "installedBytes",
    "missingBytes",
    "operation",
    "error",
    "updatedAt",
    "modelsRoot",
}
ERROR_PAYLOAD_KEYS = {"code", "message", "retryable", "phase", "at"}
ACTION_RESPONSE_KEYS = {"operationId", "state", "accepted", "operation"}


class _FakeManager:
    """路由只看五格面；这里造一个可观察的假件。"""

    def __init__(
        self,
        *,
        value: str = "op-1",
        error: BaseException | None = None,
        cancel_error: BaseException | None = None,
        snapshot: dict[str, Any] | None = None,
    ) -> None:
        self.value = value
        self.error = error
        self.cancel_error = cancel_error
        self._snapshot = snapshot
        self.calls: list[tuple[str, ...] | None] = []
        self.cancelled = False
        self.accepted = False

    def status(self) -> dict[str, Any]:
        if self._snapshot is not None:
            return copy.deepcopy(self._snapshot)
        operation = None
        if self.accepted and is_operation_id(self.value):
            operation = {
                "operationId": self.value,
                "kind": "model-install",
                "phase": "downloading",
                "progress": 0.0,
                "packs": [],
                "currentFile": None,
                "filesTotal": 1,
                "filesDone": 0,
                "bytesTotal": 8,
                "bytesDone": 0,
                "startedAt": 1.0,
                "finishedAt": None,
                "error": None,
            }
        return {
            "schemaVersion": 1,
            "state": "downloading" if operation is not None else "missing",
            "packs": [],
            "totalBytes": 8,
            "installedBytes": 0,
            "missingBytes": 8,
            "operation": operation,
            "error": None,
            "updatedAt": 0.0,
            "modelsRoot": None,
        }

    def install(self, pack_ids: tuple[str, ...] | None = None) -> str:
        self.calls.append(pack_ids)
        if self.error is not None:
            raise self.error
        if is_operation_id(self.value):
            self.accepted = True
        return self.value

    def cancel(self) -> str:
        if self.cancel_error is not None:
            raise self.cancel_error
        if not self.accepted:
            return ACTION_NOT_RUNNING
        if self.cancelled:
            return ACTION_ALREADY_CANCELLING
        self.cancelled = True
        return self.value

    def shutdown(self) -> None:
        pass


@contextmanager
def _client_with_manager(
    tmp_path: Path, manager: Any
) -> Iterator[TestClient]:
    client, _workspace = _real_app_client(tmp_path)
    with client:
        client.app.state.model_pack_manager = manager
        yield client


def _closed_failed_snapshot(
    *, code: str = "manifest-missing", message: str = "清单缺失"
) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "state": "failed",
        "packs": [],
        "totalBytes": None,
        "installedBytes": None,
        "missingBytes": None,
        "operation": None,
        "error": {
            "code": code,
            "message": message,
            "retryable": False,
            "phase": None,
            "at": 1.0,
        },
        "updatedAt": 1.0,
    }


def _tiny_manifest_payload() -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "packs": [
            {
                "id": "image",
                "kind": "image",
                "label": "图像",
                "files": [
                    {
                        "file": "tiny.safetensors",
                        "url": "https://example.invalid/tiny.safetensors",
                        "sizeBytes": 8,
                        "targetSubdir": "diffusion_models",
                        "license": "Apache-2.0",
                    }
                ],
            }
        ],
    }


def _write_tiny_manifest(tmp_path: Path) -> Path:
    import json

    path = tmp_path / "tiny-manifest.json"
    path.write_text(json.dumps(_tiny_manifest_payload()), encoding="utf-8")
    return path


class _WritingDownloader:
    """写满清单字节数的假下载器（线程内被调用）。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(
        self,
        model_file: Any,
        destination: str | Path,
        *,
        progress: Any = None,
    ) -> Path:
        self.calls.append(model_file.file)
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x" * model_file.size_bytes)
        if progress is not None:
            progress(model_file.size_bytes)
        return target


class _FailOnceDownloader(_WritingDownloader):
    """第一次抛可重试错误，之后成功（验证错误态可重试）。"""

    def __call__(
        self,
        model_file: Any,
        destination: str | Path,
        *,
        progress: Any = None,
    ) -> Path:
        if not self.calls:
            self.calls.append(model_file.file)
            raise ModelPackError("download-failed", "网络断了", retryable=True)
        return super().__call__(model_file, destination, progress=progress)


class _BlockingDownloader(_WritingDownloader):
    """第一件下载进入后阻塞，供路由层在活跃 operation 上发取消。"""

    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.gate = threading.Event()

    def __call__(
        self,
        model_file: Any,
        destination: str | Path,
        *,
        progress: Any = None,
    ) -> Path:
        self.entered.set()
        assert self.gate.wait(5), "测试未放行下载"
        return super().__call__(model_file, destination, progress=progress)


# ---------- 路由表 ----------


def test_路由路径与管理器状态槽与契约一致() -> None:
    assert STATUS_ROUTE == "/api/runtime/models/status"
    assert INSTALL_ROUTE == "/api/runtime/models/install"
    assert CANCEL_ROUTE == models_router.MODEL_CANCEL_PATH
    assert models_router.MODEL_PACK_MANAGER_STATE_ATTR == "model_pack_manager"


# ---------- GET status ----------


def test_status_200_no_store且形状固定(tmp_path: Path) -> None:
    fake = _FakeManager()
    with _client_with_manager(tmp_path, fake) as client:
        response = client.get(STATUS_ROUTE)

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert set(response.json()) == SNAPSHOT_KEYS


def test_status_未安装不4xx(tmp_path: Path) -> None:
    fake = _FakeManager()
    with _client_with_manager(tmp_path, fake) as client:
        response = client.get(STATUS_ROUTE)

    assert response.status_code == 200, response.text
    assert response.json()["state"] == "missing"


def test_status_清单缺失也200且错误在体里(tmp_path: Path) -> None:
    manager = ModelPackManager(
        tmp_path / "absent-manifest.json",
        models_root=tmp_path / "models",
    )
    with _client_with_manager(tmp_path, manager) as client:
        response = client.get(STATUS_ROUTE)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "failed"
    assert body["packs"] == []
    assert body["totalBytes"] is None
    assert body["error"]["code"] == "manifest-missing"
    assert body["error"]["retryable"] is False
    assert response.headers["cache-control"] == "no-store"


def test_status_默认清单读出starter去重总字节与二十六个唯一落点(
    tmp_path: Path,
) -> None:
    # 不传 manifest_path：走 default_manifest_path() 的随包 starter.json。
    manager = ModelPackManager(models_root=tmp_path / "models")
    with _client_with_manager(tmp_path, manager) as client:
        response = client.get(STATUS_ROUTE)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "missing"
    assert [pack["id"] for pack in body["packs"]] == [
        "image",
        "flux3-klein",
        "video",
        "h3-t2v",
        "layered",
        "upscale",
        "sdxl-inpaint",
        "flashvsr",
    ]
    assert [pack["fileCount"] for pack in body["packs"]] == [4, 4, 5, 5, 3, 1, 4, 4]
    # 30 个条目、26 个唯一落点：共享件只计一次，缺件字节＝真实要下的字节。
    assert body["totalBytes"] == STARTER_TOTAL_BYTES
    assert body["installedBytes"] == 0
    assert body["missingBytes"] == STARTER_TOTAL_BYTES

    # FLUX3 包在状态口逐件可见：字节之和、四件都带 sha256（下载提交时校验）。
    flux3 = body["packs"][1]
    assert flux3["label"] == "图像 · FLUX3 Klein"
    assert flux3["totalBytes"] == STARTER_FLUX3_TOTAL_BYTES
    assert len(flux3["files"]) == 4
    assert all(item["sha256"] for item in flux3["files"])

    # h3-t2v 包 5 件，包级 44.4 GB（含共享件的 21.5 GB）；新增两件带 sha。
    h3_t2v = body["packs"][3]
    assert h3_t2v["label"] == "视频 · MiniMax H3 T2V"
    assert h3_t2v["totalBytes"] == STARTER_H3_T2V_TOTAL_BYTES
    assert len(h3_t2v["files"]) == 5
    assert [item["sha256"] for item in h3_t2v["files"][:2]] == [
        "e889202c41dafb67b10d67b97f0d8541508036a6090af23425a5c2615d03c47a",
        "2339acdf19bfe123f46b971ea35d367a84adb85de43627e1eceafa5a5b2b111e",
    ]
    assert all(item["sha256"] is None for item in h3_t2v["files"][2:])

    # SDXL-S：扩图包四件（UNET/VAE/CLIP-L/CLIP-G），字节＝实测 Content-Range 总长；
    # sha256 留空，由测试机下载后回填（本机不落权重）。
    sdxl = body["packs"][6]
    assert sdxl["label"] == "图像 · SDXL 1.0 Inpainting 扩图"
    assert sdxl["totalBytes"] == STARTER_SDXL_TOTAL_BYTES
    assert [item["file"] for item in sdxl["files"]] == [
        "sd_xl_inpaint_unet_fp16.safetensors",
        "sd_xl_inpaint_vae_fp16.safetensors",
        "sd_xl_clip_l_fp16.safetensors",
        "sd_xl_clip_g_fp16.safetensors",
    ]
    assert all(item["sha256"] is None for item in sdxl["files"])


def test_status_首次请求懒建manager并缓存(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STARDUST_DATA_DIR", str(tmp_path / "data"))
    client, _workspace = _real_app_client(tmp_path)
    with client:
        first = client.get(STATUS_ROUTE)
        assert first.status_code == 200, first.text
        # 真 manager + 默认清单：总字节等于清单真值，证明不是空壳快照。
        assert first.json()["totalBytes"] == STARTER_TOTAL_BYTES
        created = client.app.state.model_pack_manager
        assert isinstance(created, ModelPackManager)
        second = client.get(STATUS_ROUTE)
        assert second.status_code == 200, second.text
        assert second.json()["totalBytes"] == STARTER_TOTAL_BYTES
        assert client.app.state.model_pack_manager is created


# ---------- POST install：动作闸 ----------


def test_install_缺动作头403(tmp_path: Path) -> None:
    fake = _FakeManager()
    with _client_with_manager(tmp_path, fake) as client:
        response = client.post(INSTALL_ROUTE, json={})

    assert response.status_code == 403, response.text
    body = response.json()
    assert set(body) == ERROR_PAYLOAD_KEYS
    assert body["code"] == FORBIDDEN_CODE
    assert body["retryable"] is False
    assert fake.calls == []


def test_install_非JSON内容类型403(tmp_path: Path) -> None:
    fake = _FakeManager()
    headers = {**ACTION_HEADER, "Content-Type": "text/plain"}
    with _client_with_manager(tmp_path, fake) as client:
        response = client.post(INSTALL_ROUTE, headers=headers, content="{}")

    assert response.status_code == 403, response.text
    assert response.json()["code"] == FORBIDDEN_CODE
    assert fake.calls == []


def test_install_body不是JSON对象403(tmp_path: Path) -> None:
    fake = _FakeManager()
    with _client_with_manager(tmp_path, fake) as client:
        response = client.post(INSTALL_ROUTE, headers=ACTION_HEADER, json=[])

    assert response.status_code == 403, response.text
    assert response.json()["code"] == FORBIDDEN_CODE
    assert fake.calls == []


def test_install_坏JSON403(tmp_path: Path) -> None:
    fake = _FakeManager()
    with _client_with_manager(tmp_path, fake) as client:
        response = client.post(
            INSTALL_ROUTE, headers=JSON_HEADERS, content="{oops"
        )

    assert response.status_code == 403, response.text
    assert response.json()["code"] == FORBIDDEN_CODE
    assert fake.calls == []


def test_install_超过64KB动作体403(tmp_path: Path) -> None:
    fake = _FakeManager()
    oversized = '{"packs":["' + "a" * 70_000 + '"]}'
    with _client_with_manager(tmp_path, fake) as client:
        response = client.post(
            INSTALL_ROUTE, headers=JSON_HEADERS, content=oversized
        )

    assert response.status_code == 403, response.text
    assert fake.calls == []


# ---------- POST install：成功面 ----------


def test_install_新动作202与operationId(tmp_path: Path) -> None:
    fake = _FakeManager(value="op-1")
    with _client_with_manager(tmp_path, fake) as client:
        response = client.post(INSTALL_ROUTE, headers=ACTION_HEADER, json={})

    assert response.status_code == 202, response.text
    body = response.json()
    assert set(body) == ACTION_RESPONSE_KEYS
    assert body["operationId"] == "op-1"
    assert body["accepted"] is True
    assert body["state"] == "downloading"
    assert body["operation"]["operationId"] == "op-1"
    assert fake.calls == [None]  # {} = 全部包（路由传 None）


def test_install_重复请求200且accepted_false(tmp_path: Path) -> None:
    fake = _FakeManager(value="op-1")
    with _client_with_manager(tmp_path, fake) as client:
        first = client.post(INSTALL_ROUTE, headers=ACTION_HEADER, json={})
        second = client.post(INSTALL_ROUTE, headers=ACTION_HEADER, json={})

    assert first.status_code == 202, first.text
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["operationId"] == "op-1"
    assert body["accepted"] is False
    assert fake.calls == [None, None]


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"packs": ["image"]}, ("image",)),
        ({"packs": ["video"]}, ("video",)),
        ({"packs": ["image", "image", "video"]}, ("image", "video")),
        ({"packs": [" video "]}, ("video",)),
    ],
    ids=["单包", "另一包", "去重保序", "trim"],
)
def test_install_按packs选包并去重(
    payload: dict[str, Any],
    expected: tuple[str, ...],
    tmp_path: Path,
) -> None:
    fake = _FakeManager(value="op-1")
    with _client_with_manager(tmp_path, fake) as client:
        response = client.post(
            INSTALL_ROUTE, headers=ACTION_HEADER, json=payload
        )

    assert response.status_code == 202, response.text
    assert fake.calls == [expected]


def test_install_已装哨兵200(tmp_path: Path) -> None:
    fake = _FakeManager(value="already-installed")
    with _client_with_manager(tmp_path, fake) as client:
        response = client.post(INSTALL_ROUTE, headers=ACTION_HEADER, json={})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["operationId"] is None
    assert body["accepted"] is False
    assert body["operation"] is None
    assert fake.calls == [None]


# ---------- POST install：错误面 ----------


@pytest.mark.parametrize(
    "payload",
    [
        {"packs": []},
        {"packs": "image"},
        {"packs": [1]},
        {"packs": [""]},
        {"packs": ["   "]},
        {"packs": None},
    ],
    ids=["空数组", "字符串", "非字符串项", "空串", "空白串", "null"],
)
def test_install_非法packs400且不派发(
    payload: dict[str, Any], tmp_path: Path
) -> None:
    fake = _FakeManager()
    with _client_with_manager(tmp_path, fake) as client:
        response = client.post(
            INSTALL_ROUTE, headers=ACTION_HEADER, json=payload
        )

    assert response.status_code == 400, response.text
    body = response.json()
    assert set(body) == ERROR_PAYLOAD_KEYS
    assert body["code"] == "invalid-packs"
    assert body["retryable"] is False
    assert body["phase"] is None
    assert isinstance(body["at"], float)
    assert fake.calls == []


def test_install_未知包400带稳定code(tmp_path: Path) -> None:
    fake = _FakeManager(
        error=ModelPackError("unknown-pack", "未知模型包：audio")
    )
    with _client_with_manager(tmp_path, fake) as client:
        response = client.post(
            INSTALL_ROUTE, headers=ACTION_HEADER, json={"packs": ["audio"]}
        )

    assert response.status_code == 400, response.text
    body = response.json()
    assert body["code"] == "unknown-pack"
    assert body["message"] == "未知模型包：audio"
    assert body["retryable"] is False
    assert body["phase"] is None
    assert isinstance(body["at"], float)


def test_install_另一集合进行中409且可重试(tmp_path: Path) -> None:
    fake = _FakeManager(
        error=ModelPackError(
            "operation-in-progress",
            "另一个模型包安装正在进行：image",
            retryable=True,
            http_status=409,
        )
    )
    with _client_with_manager(tmp_path, fake) as client:
        response = client.post(INSTALL_ROUTE, headers=ACTION_HEADER, json={})

    assert response.status_code == 409, response.text
    body = response.json()
    assert body["code"] == "operation-in-progress"
    assert body["retryable"] is True
    assert body["phase"] is None


def test_install_内部异常500统一错误体(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    fake = _FakeManager(error=RuntimeError("boom"))
    with _client_with_manager(tmp_path, fake) as client:
        with caplog.at_level(
            logging.ERROR, logger="server.routers.comfyui_models"
        ):
            response = client.post(
                INSTALL_ROUTE, headers=ACTION_HEADER, json={}
            )

    assert response.status_code == 500, response.text
    body = response.json()
    assert set(body) == ERROR_PAYLOAD_KEYS
    assert body["code"] == models_router.INTERNAL_ERROR_CODE
    assert body["retryable"] is True
    assert body["phase"] is None
    assert "model pack install dispatch failed" in caplog.text


# ---------- 真 manager 端到端（假下载器，不联网）----------


def test_端到端_安装后GET为installed且再次POST为200(tmp_path: Path) -> None:
    manifest = _write_tiny_manifest(tmp_path)
    downloader = _WritingDownloader()
    operation_ids = iter(["op-e2e-1"])
    manager = ModelPackManager(
        manifest,
        models_root=tmp_path / "models",
        download_impl=downloader,
        operation_id_factory=lambda: next(operation_ids),
    )

    with _client_with_manager(tmp_path, manager) as client:
        before = client.get(STATUS_ROUTE)
        assert before.status_code == 200, before.text
        assert before.json()["state"] == "missing"
        assert before.json()["totalBytes"] == 8

        accepted = client.post(INSTALL_ROUTE, headers=ACTION_HEADER, json={})
        assert accepted.status_code == 202, accepted.text
        assert accepted.json()["operationId"] == "op-e2e-1"

        assert manager.wait(5)["state"] == "installed"

        after = client.get(STATUS_ROUTE)
        assert after.status_code == 200, after.text
        body = after.json()
        assert body["state"] == "installed"
        assert body["installedBytes"] == 8
        assert body["missingBytes"] == 0
        assert body["packs"][0]["files"][0]["installed"] is True

        again = client.post(INSTALL_ROUTE, headers=ACTION_HEADER, json={})
        assert again.status_code == 200, again.text
        assert again.json()["operationId"] is None
        assert again.json()["accepted"] is False

    target = tmp_path / "models" / "diffusion_models" / "tiny.safetensors"
    assert target.is_file()
    assert target.stat().st_size == 8
    assert downloader.calls == ["tiny.safetensors"]


def test_端到端_失败态GET带code且再次POST可重试成功(tmp_path: Path) -> None:
    manifest = _write_tiny_manifest(tmp_path)
    downloader = _FailOnceDownloader()
    operation_ids = iter(["op-fail", "op-retry"])
    manager = ModelPackManager(
        manifest,
        models_root=tmp_path / "models",
        download_impl=downloader,
        operation_id_factory=lambda: next(operation_ids),
    )

    with _client_with_manager(tmp_path, manager) as client:
        first = client.post(INSTALL_ROUTE, headers=ACTION_HEADER, json={})
        assert first.status_code == 202, first.text
        assert first.json()["operationId"] == "op-fail"
        assert manager.wait(5)["state"] == "failed"

        failed = client.get(STATUS_ROUTE)
        assert failed.status_code == 200, failed.text
        failed_body = failed.json()
        assert failed_body["state"] == "failed"
        assert failed_body["error"]["code"] == "download-failed"
        assert failed_body["error"]["retryable"] is True
        assert failed_body["error"]["phase"] == "failed"

        retry = client.post(INSTALL_ROUTE, headers=ACTION_HEADER, json={})
        assert retry.status_code == 202, retry.text
        assert retry.json()["operationId"] == "op-retry"
        assert manager.wait(5)["state"] == "installed"

        recovered = client.get(STATUS_ROUTE)
        assert recovered.status_code == 200, recovered.text
        recovered_body = recovered.json()
        assert recovered_body["state"] == "installed"
        assert recovered_body["error"] is None


# ---------- POST cancel ----------


def test_cancel_缺动作头403且不派发(tmp_path: Path) -> None:
    fake = _FakeManager()
    with _client_with_manager(tmp_path, fake) as client:
        response = client.post(CANCEL_ROUTE, json={})

    assert response.status_code == 403, response.text
    body = response.json()
    assert set(body) == ERROR_PAYLOAD_KEYS
    assert body["code"] == FORBIDDEN_CODE
    assert body["retryable"] is False
    assert fake.cancelled is False


def test_cancel_无活跃operation200且回幂等哨兵(tmp_path: Path) -> None:
    fake = _FakeManager()  # 没有 install 过 ⇒ 无活跃 operation
    with _client_with_manager(tmp_path, fake) as client:
        response = client.post(CANCEL_ROUTE, headers=ACTION_HEADER, json={})

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == ACTION_RESPONSE_KEYS
    assert body["operationId"] is None
    assert body["accepted"] is False
    assert body["state"] == "missing"
    assert body["operation"] is None
    assert fake.cancelled is False


def test_cancel_首次取消202_重复取消200(tmp_path: Path) -> None:
    fake = _FakeManager(value="op-1")
    with _client_with_manager(tmp_path, fake) as client:
        install = client.post(INSTALL_ROUTE, headers=ACTION_HEADER, json={})
        assert install.status_code == 202, install.text

        first = client.post(CANCEL_ROUTE, headers=ACTION_HEADER, json={})
        second = client.post(CANCEL_ROUTE, headers=ACTION_HEADER, json={})

    assert first.status_code == 202, first.text
    first_body = first.json()
    assert first_body["operationId"] == "op-1"
    assert first_body["accepted"] is True
    assert first_body["state"] == "downloading"
    assert first_body["operation"]["operationId"] == "op-1"

    assert second.status_code == 200, second.text
    second_body = second.json()
    assert second_body["operationId"] is None
    assert second_body["accepted"] is False
    assert fake.cancelled is True


def test_cancel_内部异常500统一错误体(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    fake = _FakeManager(cancel_error=RuntimeError("boom"))
    with _client_with_manager(tmp_path, fake) as client:
        with caplog.at_level(
            logging.ERROR, logger="server.routers.comfyui_models"
        ):
            response = client.post(CANCEL_ROUTE, headers=ACTION_HEADER, json={})

    assert response.status_code == 500, response.text
    body = response.json()
    assert set(body) == ERROR_PAYLOAD_KEYS
    assert body["code"] == models_router.INTERNAL_ERROR_CODE
    assert body["retryable"] is True
    assert "model pack cancel dispatch failed" in caplog.text


def test_端到端_取消后GET为cancelled且再次POST为200(tmp_path: Path) -> None:
    manifest = _write_tiny_manifest(tmp_path)
    downloader = _BlockingDownloader()
    operation_ids = iter(["op-cancel-1"])
    manager = ModelPackManager(
        manifest,
        models_root=tmp_path / "models",
        download_impl=downloader,
        operation_id_factory=lambda: next(operation_ids),
    )

    with _client_with_manager(tmp_path, manager) as client:
        accepted = client.post(INSTALL_ROUTE, headers=ACTION_HEADER, json={})
        assert accepted.status_code == 202, accepted.text
        assert downloader.entered.wait(5), "下载器没有被调到"

        cancelled = client.post(CANCEL_ROUTE, headers=ACTION_HEADER, json={})
        assert cancelled.status_code == 202, cancelled.text
        assert cancelled.json()["operationId"] == "op-cancel-1"
        assert cancelled.json()["accepted"] is True

        again = client.post(CANCEL_ROUTE, headers=ACTION_HEADER, json={})
        assert again.status_code == 200, again.text
        assert again.json()["operationId"] is None
        assert again.json()["accepted"] is False

        downloader.gate.set()
        assert manager.wait(5)["state"] == "cancelled"

        final = client.get(STATUS_ROUTE)
        assert final.status_code == 200, final.text
        body = final.json()
        assert body["state"] == "cancelled"
        assert body["operation"]["phase"] == "cancelled"
        assert body["error"]["code"] == "cancelled"
        assert body["error"]["retryable"] is False
        assert body["error"]["phase"] == "cancelled"
