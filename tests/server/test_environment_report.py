"""首次启动环境自检报告（`server/environment_report.py` ＋ `GET /api/environment`）。

判据（任务书夜拍板「做」，交付形态＝agent＋安装文档，本笔只做机器可读那半）：

1. **四格齐全**：`comfyui`／`gpu`／`vram`／`ffmpeg` 各一格，每格都有 `ok`；
2. **每项能独立触发**：把那一项弄坏 ⇒ 对应 `ok=false` 且 `hint` 可读可执行；
3. **环境齐全时零噪音**：全 `ok=true`、四个 `hint` 全 `None`；
4. **报告是加在既有拒绝路径前面的一层**：本文件不碰、也不改写后端的响亮拒绝。

★ 本文件**不依赖真机**：`build_environment_report` 的三个探针都是注入点；
`probe_comfyui` 用 `httpx.MockTransport`，零真网。真机上"没卡/没 ComfyUI"那两格
由交付记录里的结果负责，不在单测里碰。

★ 边界值写死在本文件（不从实现 import 常量）：`24` 是本地轨显存线、`32` 是 32607 MiB
四舍五入后的 GB 数——从实现 import 的话，改常量会跟着一起改，等于没有闸。
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from comfyui_backend.constants import MANAGED_BACKEND_LISTEN_HOST, MANAGED_BACKEND_PORT
from server import environment_report as report
from server.app import create_app
from server.routers import environment_report as environment_routes

# ── 固定数据（字面量，见文件头）─────────────────────────────────────────

ENVIRONMENT_ROUTE = "/api/environment"
REQUIRED_VRAM_GB = 24
RTX_5090_VRAM_MB = 32607  # 云端 5090 跑过（2026-10-11 真机-云卡补打报告）
EXPECTED_TOTAL_GB = 32  # round(32607 / 1024)

TOP_LEVEL_KEYS = {"ok", "comfyui", "gpu", "vram", "ffmpeg"}
ITEM_KEYS = {
    "comfyui": {"ok", "base_url", "base_url_configured", "detail", "hint"},
    "gpu": {"ok", "detail", "hint"},
    "vram": {"ok", "detail", "hint", "total_gb", "required_gb"},
    "ffmpeg": {"ok", "path", "detail", "hint"},
}

FFMPEG_PATH = r"C:\tools\ffmpeg\ffmpeg.exe"
FFPROBE_PATH = r"C:\tools\ffmpeg\ffprobe.exe"


def _device(
    name: str = "NVIDIA GeForce RTX 5090",
    *,
    cuda: bool = True,
    driver: str | None = None,
    vram_mb: int | None = RTX_5090_VRAM_MB,
    source: str = "comfyui",
) -> report.GpuDeviceInfo:
    return report.GpuDeviceInfo(
        name=name, cuda=cuda, driver_version=driver, vram_mb=vram_mb, source=source
    )


def _healthy_comfyui() -> report.ComfyUIProbeResult:
    return report.ComfyUIProbeResult(
        ok=True,
        base_url="http://127.0.0.1:6006",
        version="0.3.40",
        devices=(_device(),),
    )


def _no_local_nvidia() -> report.GpuProbeResult:
    """本机没 N 卡、ComfyUI 在远端——最常见的一种"仍然能用本地轨"的形态。"""
    return report.GpuProbeResult(ok=False, devices=(), error="nvidia-smi: command not found")


def _healthy_ffmpeg() -> report.FfmpegProbeResult:
    return report.FfmpegProbeResult(
        ok=True, ffmpeg_path=FFMPEG_PATH, ffprobe_path=FFPROBE_PATH
    )


def _build(
    *,
    comfyui: Any = None,
    nvidia: Any = None,
    ffmpeg: Any = None,
) -> dict[str, Any]:
    """统一入口：没喂的探针用"健康"那版，喂了的照用（可以是结果，也可以抛异常）。"""

    def _as_probe(value: Any, healthy: Any) -> Any:
        if value is None:
            return healthy
        if isinstance(value, BaseException):
            def _raise() -> Any:
                raise value

            return _raise
        return lambda: value

    return report.build_environment_report(
        comfyui_probe=_as_probe(comfyui, _healthy_comfyui),
        nvidia_smi_probe=_as_probe(nvidia, _no_local_nvidia),
        ffmpeg_probe=_as_probe(ffmpeg, _healthy_ffmpeg),
    )


# ── 判据 1＋3：四格齐全、环境齐全时零噪音 ─────────────────────────────


def test_报告四格齐全且环境齐全时零噪音(monkeypatch: pytest.MonkeyPatch) -> None:
    """四个探针都健康 ⇒ 顶层 ok、四格全 ok、四个 hint 全 None。"""
    monkeypatch.delenv("COMFYUI_BASE_URL", raising=False)
    body = _build()

    assert set(body) == TOP_LEVEL_KEYS
    assert body["ok"] is True
    for name, keys in ITEM_KEYS.items():
        assert set(body[name]) == keys, name
        assert body[name]["ok"] is True, name
        assert body[name]["hint"] is None, name

    assert body["comfyui"]["base_url"] == "http://127.0.0.1:6006"
    assert body["comfyui"]["base_url_configured"] is False
    assert "0.3.40" in body["comfyui"]["detail"]
    assert "RTX 5090" in body["gpu"]["detail"]
    assert body["vram"]["total_gb"] == EXPECTED_TOTAL_GB
    assert body["vram"]["required_gb"] == REQUIRED_VRAM_GB
    assert "32" in body["vram"]["detail"] and "24" in body["vram"]["detail"]
    assert body["ffmpeg"]["path"] == FFMPEG_PATH


# ── 判据 2：四项各自独立触发 ───────────────────────────────────────────


def test_comfyui_独立触发_默认兜底时指去环境页启动托管运行时(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """只弄坏 ComfyUI ⇒ 只有 comfyui 红；本机有卡时 gpu/vram 仍绿。

    ★ P-362 复核：默认兜底（env 未配置）时 `base_url` 是 `DEFAULT_BASE_URL=6006`，
    它**不是用户配置的地址**，不许当“我们试了哪里”写进指引——托管实例实际在
    `MANAGED_BACKEND_PORT`，两个端口同屏会自相矛盾。裸 6006 一律不出现。
    """
    monkeypatch.delenv("COMFYUI_BASE_URL", raising=False)
    comfyui = report.ComfyUIProbeResult(
        ok=False,
        base_url="http://127.0.0.1:6006",
        error="连不上（地址不对或 ComfyUI 没启动）",
    )
    local_gpu = report.GpuProbeResult(
        ok=True, devices=(_device(source="nvidia-smi", driver="555.99"),)
    )

    body = _build(comfyui=comfyui, nvidia=local_gpu)

    assert body["comfyui"]["ok"] is False
    assert body["gpu"]["ok"] is True
    assert body["vram"]["ok"] is True
    assert body["ffmpeg"]["ok"] is True
    hint = body["comfyui"]["hint"]
    assert body["comfyui"]["base_url_configured"] is False
    assert "6006" not in hint, "默认兜底不是用户配置的地址，指引里不许出现 6006"
    assert "试的是" not in hint
    assert "本地运行时未启动" in hint
    assert f"{MANAGED_BACKEND_LISTEN_HOST}:{MANAGED_BACKEND_PORT}" in hint
    assert "「环境」页" in hint
    assert "「启动」" in hint
    assert "重启" in hint
    assert "main.py" not in hint, "不再教用户自己起一个 ComfyUI 实例"


def test_comfyui_显式配置外部地址时_只讲外部地址不讲托管端口(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P-362 复核：env 显式配置了外部 ComfyUI ⇒ 指引只谈那个地址，18188 不许抢话。"""
    external = "http://10.0.0.5:8188"
    monkeypatch.setenv("COMFYUI_BASE_URL", external)
    comfyui = report.ComfyUIProbeResult(ok=False, base_url=external, error="连不上")

    body = _build(comfyui=comfyui)

    hint = body["comfyui"]["hint"]
    assert body["comfyui"]["base_url_configured"] is True
    assert external in hint
    assert "试的是" in hint
    assert str(MANAGED_BACKEND_PORT) not in hint, "外部地址场景不许再提托管端口"
    assert MANAGED_BACKEND_LISTEN_HOST not in hint
    assert "本地运行时未启动" not in hint
    assert "「环境」页" not in hint
    assert "重启" in hint


def test_comfyui_ok时也带base_url_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """ok=True 那支同样给 `base_url_configured`（不是只在失败 hint 分支里才算）。"""
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://10.0.0.5:8188")
    connected = report.ComfyUIProbeResult(
        ok=True,
        base_url="http://10.0.0.5:8188",
        version="0.3.40",
        devices=(_device(),),
    )

    body = _build(comfyui=connected)

    assert body["comfyui"]["ok"] is True
    assert body["comfyui"]["base_url_configured"] is True


def test_默认提示的托管监听地址只来自单一常量(monkeypatch: pytest.MonkeyPatch) -> None:
    """P-362：默认提示的主机＋端口＝托管监听地址；模板里不许出现第二处写死的端口。

    Why monkeypatch：改常量后提示跟着变，才证明 `_comfyui_item` 是**读常量**拼句，
    而不是恰好也写着 18188 的第二份字面量。
    """
    monkeypatch.delenv("COMFYUI_BASE_URL", raising=False)
    failed = report.ComfyUIProbeResult(
        ok=False, base_url="http://127.0.0.1:6006", error="连不上"
    )

    body = _build(comfyui=failed)
    hint = body["comfyui"]["hint"]
    assert f"{MANAGED_BACKEND_LISTEN_HOST}:{MANAGED_BACKEND_PORT}" in hint
    assert "{managed_host}" in report.COMFYUI_DEFAULT_HINT_TEMPLATE
    assert "{managed_port}" in report.COMFYUI_DEFAULT_HINT_TEMPLATE
    assert "6006" not in report.COMFYUI_DEFAULT_HINT_TEMPLATE, "模板里不许再写死端口"
    assert "{base_url}" in report.COMFYUI_EXTERNAL_HINT_TEMPLATE
    assert "6006" not in report.COMFYUI_EXTERNAL_HINT_TEMPLATE
    assert "18188" not in report.COMFYUI_EXTERNAL_HINT_TEMPLATE

    monkeypatch.setattr(report, "MANAGED_BACKEND_LISTEN_HOST", "10.1.2.3")
    monkeypatch.setattr(report, "MANAGED_BACKEND_PORT", 54321)
    body = _build(comfyui=failed)
    assert "10.1.2.3:54321" in body["comfyui"]["hint"]
    assert f"{MANAGED_BACKEND_LISTEN_HOST}:{MANAGED_BACKEND_PORT}" not in body["comfyui"]["hint"]


def test_gpu_独立触发_没有NVIDIA卡时给驱动与云卡两条路() -> None:
    """ComfyUI 在，但只报 CPU 设备；本机也没 nvidia-smi ⇒ gpu/vram 红，其余绿。"""
    cpu_only = report.ComfyUIProbeResult(
        ok=True,
        base_url="http://127.0.0.1:6006",
        devices=(_device(name="CPU", cuda=False, vram_mb=None),),
    )

    body = _build(comfyui=cpu_only)

    assert body["comfyui"]["ok"] is True
    assert body["gpu"]["ok"] is False
    assert body["vram"]["ok"] is False
    assert body["ffmpeg"]["ok"] is True
    hint = body["gpu"]["hint"]
    assert "NVIDIA" in hint
    assert "驱动" in hint
    assert "云卡" in hint or "云端" in hint
    assert "COMFYUI_BASE_URL" in hint


def test_vram_独立触发_显存不够时给出实际值与要求值() -> None:
    """8 GB 的卡：gpu 绿、vram 红——两项**分开**判。"""
    small = report.ComfyUIProbeResult(
        ok=True,
        base_url="http://127.0.0.1:6006",
        devices=(_device(name="NVIDIA GeForce RTX 3060", vram_mb=8192),),
    )

    body = _build(comfyui=small)

    assert body["gpu"]["ok"] is True
    assert body["vram"]["ok"] is False
    assert body["vram"]["total_gb"] == 8
    hint = body["vram"]["hint"]
    assert "8" in hint and "24" in hint
    assert "4090" in hint or "5090" in hint
    assert "COMFYUI_BASE_URL" in hint


def test_vram_边界_24GB卡实测值不被误杀() -> None:
    """24GB 卡（4090）实报约 24,564 MiB＝23.98 GiB：按显示 GB 判要能过。

    Why 单独一条：按 `24 * 1024 MiB` 硬比会把"文档说能跑"的 4090 判成不够——
    这是本笔第一版真踩到的边界（文档证据：4090 24G 峰值 23.8/24G）。
    """
    card_24gb = report.ComfyUIProbeResult(
        ok=True,
        base_url="http://127.0.0.1:6006",
        devices=(_device(name="NVIDIA GeForce RTX 4090", vram_mb=24564),),
    )

    body = _build(comfyui=card_24gb)

    assert body["vram"]["total_gb"] == 24
    assert body["vram"]["ok"] is True
    assert body["vram"]["hint"] is None


def test_ffmpeg_独立触发_缺件时给三条安装路() -> None:
    """只弄坏 ffmpeg/ffprobe ⇒ 只有 ffmpeg 格红，其余三格绿。"""
    missing = report.FfmpegProbeResult(
        ok=False,
        missing=("ffmpeg", "ffprobe"),
        error="ffmpeg was not found",
    )

    body = _build(ffmpeg=missing)

    assert body["comfyui"]["ok"] is True
    assert body["gpu"]["ok"] is True
    assert body["vram"]["ok"] is True
    assert body["ffmpeg"]["ok"] is False
    assert body["ffmpeg"]["path"] is None
    hint = body["ffmpeg"]["hint"]
    for needle in ("FFMPEG_PATH", "FFPROBE_PATH", "vendor/ffmpeg", "PATH", "重启"):
        assert needle in hint, needle


def test_某一项探针抛异常只影响自己() -> None:
    """ComfyUI 探针抛异常 ⇒ comfyui 红、hint 照给；其余三格照常出结果。"""
    local_gpu = report.GpuProbeResult(
        ok=True, devices=(_device(source="nvidia-smi", driver="555.99"),)
    )
    body = _build(comfyui=RuntimeError("boom"), nvidia=local_gpu)

    assert body["comfyui"]["ok"] is False
    assert "boom" in body["comfyui"]["detail"]
    assert body["comfyui"]["hint"] is not None
    assert body["gpu"]["ok"] is True
    assert body["vram"]["ok"] is True
    assert body["ffmpeg"]["ok"] is True


# ── 探针本身：解析与判据（零真网）─────────────────────────────────────


def test_nvidia_smi_多卡解析_保留驱动与显存() -> None:
    """`--format=csv,noheader,nounits` 的三列；多卡逐条留、不丢第二张。"""
    devices = report.parse_nvidia_smi_output(
        "NVIDIA GeForce RTX 5090, 555.99, 32607\n"
        "NVIDIA GeForce RTX 4090, 555.99, 24564\n"
    )

    assert [device.name for device in devices] == [
        "NVIDIA GeForce RTX 5090",
        "NVIDIA GeForce RTX 4090",
    ]
    assert all(device.cuda for device in devices)
    assert all(device.driver_version == "555.99" for device in devices)
    assert devices[0].vram_mb == 32607
    assert devices[1].vram_mb == 24564


def test_system_stats_解析_字节转MB与CUDA判定() -> None:
    """ComfyUI `/system_stats` 的 `vram_total` 是字节；CPU 设备不许算成可用显卡。"""
    payload = {
        "system": {"comfyui_version": "0.3.40"},
        "devices": [
            {
                "name": "cuda:0 NVIDIA GeForce RTX 5090 : cudaMallocAsync",
                "type": "cuda",
                "vram_total": 32 * 1024**3,
            },
            {"name": "cpu", "type": "cpu"},
        ],
    }

    result = report.parse_system_stats(payload, base_url="http://127.0.0.1:6006")

    assert result.ok is True
    assert result.version == "0.3.40"
    assert result.devices[0].cuda is True
    assert result.devices[0].vram_mb == 32768
    assert result.devices[1].cuda is False
    assert result.devices[1].vram_mb is None


def test_comfyui_探针走_system_stats_且不碰别的端点() -> None:
    """探活端点＝`/system_stats`（上游 `ensureBackend` 同一条，`PROBE_TIMEOUT_SEC = 2`）。"""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(
            200,
            json={
                "system": {"comfyui_version": "0.3.40"},
                "devices": [
                    {"name": "cuda:0 RTX 5090", "type": "cuda", "vram_total": 32 * 1024**3}
                ],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = report.probe_comfyui("http://example.test:6006", http=client)

    assert result.ok is True
    assert result.base_url == "http://example.test:6006"
    assert result.devices[0].vram_mb == 32768
    assert seen == ["/system_stats"]


def test_comfyui_探针_非200与连不上都给可读detail() -> None:
    """500 与 ConnectError 两种失败都不许抛出去，detail 要是人话。"""

    def status_500(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    def refuses(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    with httpx.Client(transport=httpx.MockTransport(status_500)) as client:
        bad_status = report.probe_comfyui("http://example.test:6006", http=client)
    with httpx.Client(transport=httpx.MockTransport(refuses)) as client:
        refused = report.probe_comfyui("http://example.test:6006", http=client)

    assert bad_status.ok is False and "500" in bad_status.error
    assert refused.ok is False
    assert "连不上" in refused.error
    assert "connection refused" not in refused.error, "technical text belongs in logs, not the report"


def test_ffmpeg_探针_三档解析与缺件点名(monkeypatch: pytest.MonkeyPatch) -> None:
    """探针只认**盘上存在**的结果：缺一档就点名哪一件缺。"""
    monkeypatch.setattr(report, "configured_path", lambda tool: None)
    missing_both = report.probe_ffmpeg()
    assert missing_both.ok is False
    assert set(missing_both.missing) == {"ffmpeg", "ffprobe"}

    monkeypatch.setattr(
        report,
        "configured_path",
        lambda tool: sys.executable if tool == "ffmpeg" else None,
    )
    missing_probe = report.probe_ffmpeg()
    assert missing_probe.ok is False
    assert missing_probe.missing == ("ffprobe",)
    assert missing_probe.ffmpeg_path == sys.executable

    monkeypatch.setattr(report, "configured_path", lambda tool: sys.executable)
    healthy = report.probe_ffmpeg()
    assert healthy.ok is True
    assert healthy.ffmpeg_path == sys.executable
    assert healthy.ffprobe_path == sys.executable


def test_ffmpeg_探针_环境变量指向空处时点名那个路径(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`FFMPEG_PATH` 配了但文件不在 ⇒ 报告要点名**用户配的那个路径**，不是只说"没找到"。"""
    ghost = str(tmp_path / "ghost-ffmpeg.exe")
    monkeypatch.setattr(report, "configured_path", lambda tool: ghost)

    result = report.probe_ffmpeg()

    assert result.ok is False
    assert set(result.missing) == {"ffmpeg", "ffprobe"}
    assert ghost in result.error, "配置的错路径必须出现在 detail 里，否则用户不知道该改哪"



# ── 接线与事件循环 ─────────────────────────────────────────────────────


def test_端点_真create_app上200且四格齐全(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """走真 `create_app()`：接线断了这里就是框架 404。"""
    # 换探针而不是换装配函数：这样请求走的是**真** `build_environment_report`。
    monkeypatch.setattr(report, "probe_comfyui", _healthy_comfyui)
    monkeypatch.setattr(report, "probe_nvidia_smi", _no_local_nvidia)
    monkeypatch.setattr(report, "probe_ffmpeg", _healthy_ffmpeg)
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)

    with TestClient(create_app(workspace / "canvas.json")) as client:
        response = client.get(ENVIRONMENT_ROUTE)

    assert response.status_code == 200
    assert set(response.json()) == TOP_LEVEL_KEYS
    assert response.json()["ok"] is True


def test_线程_报告离开事件循环(monkeypatch: pytest.MonkeyPatch) -> None:
    """探针是同步 I/O 重活 ⇒ 必须在别的线程里跑，不许占事件循环。"""
    record: dict[str, Any] = {}

    def _fake() -> dict[str, Any]:
        record["thread"] = threading.get_ident()
        return {"ok": True}

    monkeypatch.setattr(report, "build_environment_report", _fake)

    body = asyncio.run(environment_routes.get_environment_report())

    assert record["thread"] != threading.get_ident(), "报告跑在事件循环线程上（没走 to_thread）"
    assert body == {"ok": True}


def test_端点_报告炸了走统一错误体(monkeypatch: pytest.MonkeyPatch) -> None:
    """报告本身炸了 ⇒ `{code, message}`（不是裸 500、也不是纯文本）。"""

    def _boom() -> dict[str, Any]:
        raise RuntimeError("boom")

    monkeypatch.setattr(report, "build_environment_report", _boom)

    response = asyncio.run(environment_routes.get_environment_report())

    assert response.status_code == 500
    assert json.loads(bytes(response.body)) == {"code": "INTERNAL_ERROR", "message": "boom"}


def test_报告不改写后端拒绝_缺失项只报告不抛(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """四个探针全坏时报告本身仍然 200、仍然四格齐全——**报告不是闸**。

    Why 这条：任务书明令"不许把后端的正确拒绝改软"。报告只回答"现在缺什么"，
    它没有任何权力放行或拦截生成；生成那边该拒绝的仍旧拒绝（既有用例
    `tests/canvas/test_media_editor_local.py` 守着，本笔不碰）。
    """
    body = _build(
        comfyui=report.ComfyUIProbeResult(
            ok=False, base_url="http://127.0.0.1:6006", error="连不上"
        ),
        nvidia=report.GpuProbeResult(ok=False, error="没有 nvidia-smi"),
        ffmpeg=report.FfmpegProbeResult(ok=False, missing=("ffmpeg", "ffprobe")),
    )

    assert body["ok"] is False
    assert set(body) == TOP_LEVEL_KEYS
    for name in ("comfyui", "gpu", "vram", "ffmpeg"):
        assert body[name]["ok"] is False
        assert isinstance(body[name]["hint"], str) and body[name]["hint"]
