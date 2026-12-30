r"""P-220 接缝：外部 ComfyUI 基址（`COMFYUI_BASE_URL`）→ 真入口 `entry.main` → 假 ComfyUI。

## 缺口是什么

P-220 的三段各自有覆盖，但**没有一条用例把它们接起来**：

- 桌面侧 `desktop/test/backend.test.js` 的 `buildBackendEnv` 用例只证 env 白名单会
  直接转发 `COMFYUI_BASE_URL`（不证后端真的用它）；
- `tests/server/test_environment_report.py` 的端点用例把三个探针全部换成假件
  （`probe_comfyui` 被 monkeypatch），零真出网；
- `tests/server/test_comfyui_runtime_routes.py` 的状态口用 `_FakeManager`，
  看不到真管家怎么报外部基址；
- `tests/seam/test_seam_11_comfyui_protocol.py` 虽然设了 `COMFYUI_BASE_URL`，
  但只打生成提交链，从未请求 `/api/environment` 或运行时状态。

所以「设了外部地址之后，环境自检到底打的是哪台机器」「运行时状态报的是外部基址
还是托管 18188」这两格在今天没有任何一条用例钉住。

## 这条接缝查什么

真 `server.entry.main` 子进程（真 uvicorn、真 lifespan、真 HTTP）＋ `FakeComfyUI`
（真 TCP，127.0.0.1 随机端口）。唯一的替身是 ComfyUI 那一侧的网络边界；网关侧零替身。

判据：

1. `GET /api/environment` 200，`comfyui.ok=true`、`comfyui.base_url` **等于**
   假服务地址、`detail` 带假服务报的版本号；`gpu.ok=true` 且设备名来自假服务；
   `vram.total_gb=32`（假服务报的 32607 MiB，不是本机 `nvidia-smi`）；
2. 假服务**至少收到一发** `GET /system_stats`（健康探测结果确实来自外部地址，
   不是 6006/8188 兜底）；
3. `GET /api/runtime/comfyui/status` 200：`generation.baseUrlEnv="COMFYUI_BASE_URL"`、
   `generation.baseUrl` 等于假服务地址、`generation.managed=false`；
   `process.running=false`（没有托管实例被拉起来）。

★ `health` 格的范围：运行时状态的 `health` 是**托管实例**的探活
（`ComfyUiRuntimeManager._probe_healthy` 只打 `_managed_base_url`），不采外部地址；
外部 ComfyUI 的健康由 `/api/environment` 的 `comfyui` 格负责。本用例按这个分工断言，
不把「状态口 health=unknown」误读成外部不可用。

## 哪一改动会让它变红

- `environment_report.probe_comfyui` 不再走 `_resolve_base_url`／忽略 env ⇒
  `comfyui.base_url` 与假服务请求计数红；
- 网关或运行时管家把外部基址覆盖成托管 18188 ⇒ `generation.baseUrl/managed` 红；
- `/api/environment` 改回注入假探针、不再真出网 ⇒ 假服务 `GET /system_stats` 计数红。
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pytest

# 测试件同目录：显式插一次 sys.path，换 importmode 也不会"测不到"（本仓有前科）。
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fault_harness  # noqa: E402  —— 必须在 sys.path 插入之后
from fake_comfyui import FakeComfyUI, ScriptedResponse  # noqa: E402

ENVIRONMENT_ROUTE: Final = "/api/environment"
RUNTIME_STATUS_ROUTE: Final = "/api/runtime/comfyui/status"
COMFYUI_BASE_URL_ENV: Final = "COMFYUI_BASE_URL"

# 假服务报的结果——全部写死字面量，不从被测模块 import（改实现不会带着期望一起改）。
EXTERNAL_COMFYUI_VERSION: Final = "0.34.0-seam-external"
EXTERNAL_GPU_NAME: Final = "NVIDIA GeForce RTX 5090"
EXTERNAL_VRAM_MIB: Final = 32607
BYTES_PER_MIB: Final = 1024 * 1024
EXPECTED_VRAM_GB: Final = 32  # round(32607 / 1024)
SYSTEM_STATS_ROUTE: Final = "/system_stats"


def _external_system_stats_body() -> dict[str, object]:
    """外部实例的 `/system_stats` 应答：版本、卡名、显存都带可辨认的字面量。"""
    total_bytes = EXTERNAL_VRAM_MIB * BYTES_PER_MIB
    return {
        "system": {
            "os": "nt",
            "comfyui_version": EXTERNAL_COMFYUI_VERSION,
            "python_version": "3.12-seam",
        },
        "devices": [
            {
                "name": EXTERNAL_GPU_NAME,
                "type": "cuda",
                "vram_total": total_bytes,
                "vram_free": total_bytes // 2,
            }
        ],
    }


@pytest.fixture
def fake_comfyui() -> Iterator[FakeComfyUI]:
    """一个真 TCP 的假 ComfyUI；`/system_stats` 回外部实例的响应。"""
    fake = FakeComfyUI()
    fake.system_stats_response = ScriptedResponse(
        json_body=_external_system_stats_body()
    )
    fake.start()
    try:
        yield fake
    finally:
        fake.close()


@pytest.fixture
def entry_main_server(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_comfyui: FakeComfyUI,
) -> Iterator[fault_harness.ManagedServer]:
    """真 `entry.main` 子进程，`COMFYUI_BASE_URL` 指向假服务。

    Why 把 `VENV_PYTHON` 换成本套件的解释器：本仓的 `.venv` 可能只是文档闸的精简
    环境（子进程所用解释器未装 fastapi/uvicorn），而跑本套件的解释器一定装齐了产品依赖。
    这是测试宿主选择，不是产品行为替身。
    """
    monkeypatch.setattr(fault_harness, "VENV_PYTHON", Path(sys.executable))
    server = fault_harness.start_server(
        tmp_path,
        comfyui_base_url=fake_comfyui.base_url,
        # 子进程日志里有中文；固定 UTF-8，排障时读到的才是本来的内容。
        extra_env={"PYTHONIOENCODING": "utf-8"},
    )
    try:
        yield server
    finally:
        server.kill()


def test_环境自检与运行时状态都按_COMFYUI_BASE_URL_指向外部实例(
    entry_main_server: fault_harness.ManagedServer,
    fake_comfyui: FakeComfyUI,
) -> None:
    with entry_main_server.client() as client:
        environment_response = client.get(ENVIRONMENT_ROUTE)
        status_response = client.get(RUNTIME_STATUS_ROUTE)

    assert environment_response.status_code == 200, environment_response.text
    assert status_response.status_code == 200, status_response.text

    environment_body = environment_response.json()
    status_body = status_response.json()
    comfyui = environment_body["comfyui"]
    generation = status_body["generation"]

    # ── 判据 1a：基址出处——**前置且独立**于探活成败 ────────────────────
    # Why 先钉 base_url 再钉 ok：默认地址 6006/8188 恰好可响应时，`ok=true` 也能
    # 通过——只有 base_url 这一条能证明探的是**外部地址**而不是默认地址。
    assert comfyui["base_url"] == fake_comfyui.base_url, comfyui

    # ── 判据 3a：运行时状态的 generation 格也先于 health/探活断言 ────────
    assert generation["baseUrlEnv"] == COMFYUI_BASE_URL_ENV, generation
    assert generation["baseUrl"] == fake_comfyui.base_url, generation

    # ── 判据 1b：外部探活的结果（版本、卡、显存都来自假服务）────────────
    assert comfyui["ok"] is True, environment_body
    assert EXTERNAL_COMFYUI_VERSION in comfyui["detail"], comfyui

    # ComfyUI 报告的卡优先于本机 nvidia-smi：设备名与显存都必须来自假服务。
    assert environment_body["gpu"]["ok"] is True, environment_body["gpu"]
    assert EXTERNAL_GPU_NAME in environment_body["gpu"]["detail"], environment_body["gpu"]
    assert environment_body["vram"]["ok"] is True, environment_body["vram"]
    assert environment_body["vram"]["total_gb"] == EXPECTED_VRAM_GB, environment_body["vram"]

    # ── 判据 2：健康探测确实打了外部地址 ────────────────────────────────
    system_stats_requests = fake_comfyui.requests_for("GET", SYSTEM_STATS_ROUTE)
    assert system_stats_requests, (
        "环境自检没有请求外部 ComfyUI 的 /system_stats；它可能仍在打默认 6006/8188"
    )

    # ── 判据 3b：运行时状态不冒充托管实例 ───────────────────────────────
    assert generation["managed"] is False, generation
    assert status_body["process"]["running"] is False, status_body["process"]

    # ★ health 放最后：它只覆盖**托管实例**（`_probe_healthy` 打 18188）；本场景没有
    # 托管实例，所以它必须是 unknown——不许把外部环境的绿冒充成状态口的绿。先断言
    # 它会把上面 generation/base_url 的证据全部挡住。
    assert status_body["health"]["status"] == "unknown", status_body["health"]
