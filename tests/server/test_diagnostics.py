"""诊断包（`server/diagnostics.py` ＋ 那条路由）的行为契约 —— 链E·可观测性第三笔 A7。

期望值一律手算写死在本文件里：五类成员（`manifest.json`／`config.json`／
`README.txt`／`logs/`／**`crashes/`**——最后一类＝"诊断包把 `crash-*.json` 收进包"，
本文件那条成员清单断言**同步扩**）与出网体三键 `{bundle_path, bytes, created_at}`；
"日志缺也出包／包名唯一／路径穿越被拒"；"env 里可疑键与值不入包"＝脱敏红线
（别把没脱敏的东西装进去）；"采集在 `to_thread` 里跑"＝
工程规范第 1 条。

★ **边界值一律写死在本文件里**（不从实现里 import 常量）：从实现 import 的话，
改常量会跟着一起改，等于没有闸。

本文件的刀刃（撤掉什么会红）：成员清单／manifest 那 14 键（含 `environment`）／
"日志按收到内容收下（不加工）"（`test_采集_…`）；"目录不在就回空表"
（`test_边界_日志目录不存在或为空也出包`）；补号那一格（`test_边界_连打两次不覆盖`）；
**白名单本身**（`test_安全_不在白名单的env不入包`）
与**可疑键名那道闸**（`test_安全_白名单里混进可疑键名也照样被挡`）——两条各咬一道闸，
各有能把它咬红的断言；直接子项判据（`test_安全_路径穿越被拒`）；**保留策略**
（`test_保留_…` 六条：只删该删的／默认 10／负数拒绝／撤掉采集后的 prune 调用／
unlink 失败吞掉／清理器抛异常时把包也带塌）；**环境探测降级**（`test_环境_探测抛异常也照出包`：撤掉
`build_manifest` 里的 try/except）；`app.py` 那一行 `include_router`
（`test_端点_返回三键且200`——接线断了这里就是框架 404）；路由里的 catch
（`test_端点_失败走统一错误体`）；`asyncio.to_thread`（`test_线程_采集离开事件循环`）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server import diagnostics, environment_report
from server.app import create_app
from server.routers import diagnostics as diagnostics_routes

# 字面量（见文件头那条：不从实现 import）。
LOG_DIR_ENV_NAME = "STARDUST_LOG_DIR"
BUNDLE_ROUTE = "/api/diagnostics/bundle"
MANIFEST_MEMBER_NAME = "manifest.json"
CONFIG_MEMBER_NAME = "config.json"
README_MEMBER_NAME = "README.txt"
# manifest 的键集（14 格）——必备那些＋如实标注来源那两格＋
# `environment`（四格环境自检报告不做改写地转交）。
EXPECTED_MANIFEST_KEYS = {
    "generatedAt",
    "appVersion",
    "pythonVersion",
    "uvicornVersion",
    "pydanticVersion",
    "platform",
    "machine",
    "pid",
    "serviceStartedAt",
    "serviceStartedAtSource",
    "logDir",
    "logsIncluded",
    "logFiles",
    "environment",
}
# `environment` 的顶层形状＝`GET /api/environment` 同一张四格报告。
EXPECTED_ENVIRONMENT_KEYS = {"ok", "comfyui", "gpu", "vram", "ffmpeg"}
FIXED_MEMBER_NAMES = [README_MEMBER_NAME, CONFIG_MEMBER_NAME, MANIFEST_MEMBER_NAME]
# 崩溃记录那一类的成员目录（链E·第四笔；字面量，见文件头：不从实现 import）。
CRASHES_MEMBER_DIR_NAME = "crashes"
# 保留策略那两个数写死在用例里（见文件头：不从实现 import 常量）。
BUNDLE_KEEP_LIMIT_LITERAL = 10
BUNDLE_GLOB_LITERAL = "diagnostics-*.zip"


@pytest.fixture
def log_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """把日志落点指进 tmp（`STARDUST_LOG_DIR`），返回那个目录（**已建**、且是空的）。"""
    target = tmp_path / "logs"
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv(LOG_DIR_ENV_NAME, str(target))
    return target


def _fake_comfyui_probe() -> environment_report.ComfyUIProbeResult:
    """健康档：ComfyUI 在、报一张 5090——单测不碰真网，只回答"manifest 转交了它"。"""
    device = environment_report.GpuDeviceInfo(name="NVIDIA GeForce RTX 5090", vram_mb=32607)
    return environment_report.ComfyUIProbeResult(
        ok=True, base_url="http://127.0.0.1:6006", version="0.3.40", devices=(device,)
    )


def _fake_nvidia_smi_probe() -> environment_report.GpuProbeResult:
    return environment_report.GpuProbeResult(ok=False, error="nvidia-smi: command not found")


def _fake_ffmpeg_probe() -> environment_report.FfmpegProbeResult:
    return environment_report.FfmpegProbeResult(
        ok=True, ffmpeg_path=r"C:\tools\ffmpeg\ffmpeg.exe", ffprobe_path=r"C:\tools\ffmpeg\ffprobe.exe"
    )


@pytest.fixture(autouse=True)
def _fake_environment_probes(monkeypatch: pytest.MonkeyPatch) -> None:
    """把环境自检的三个探针换成固定结果：**本文件的用例不许依赖跑测那台机器**。

    Why：`manifest.environment` 现在会在每次 `collect_diagnostics` 里跑真探针
    （ComfyUI 2 秒超时／nvidia-smi 10 秒超时／PATH 查找）——不换掉的话，绿不绿取决于
    跑测的机器上有没有 ComfyUI／显卡。真探针的行为由 `tests/server/test_environment_report.py`
    咬；这里只咬"诊断包把它不改写地转交、探测炸了也照出包"。
    """
    monkeypatch.setattr(environment_report, "probe_comfyui", _fake_comfyui_probe)
    monkeypatch.setattr(environment_report, "probe_nvidia_smi", _fake_nvidia_smi_probe)
    monkeypatch.setattr(environment_report, "probe_ffmpeg", _fake_ffmpeg_probe)


def _all_member_bytes(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


# ── 正常：成员名 ＋ manifest 键集 ──────────────────────────────────────


def test_采集_成员名与manifest键集(tmp_path: Path, log_dir: Path) -> None:
    """采集一次：五类成员齐、manifest 键集一份不差、**日志与崩溃记录按收到内容收下（不二次加工）**。

    ★ 链E·第四笔：成员清单从四类扩到五类（`crashes/` 那一类
    ＝"诊断包把崩溃判定记录收进包"）——清单本身就是这条断言的靶子，
    加了成员不收，这里当场红。
    """
    # 用 write_bytes（不是 write_text）：Windows 的文本模式会把 `\n` 变 `\r\n`，
    # 而下面那条"按字节收"的断言比的是**字节**。
    (log_dir / "backend.log").write_bytes(b"hello\n")
    (log_dir / "backend.log.2026-10-15").write_bytes(b"older\n")
    crash_blob = b'{"reason": "no-clean-exit"}\n'
    (log_dir / "crash-20261016-101112.json").write_bytes(crash_blob)

    path = diagnostics.collect_diagnostics(tmp_path / "diagnostics")

    assert path.exists() and path.suffix == ".zip"
    members = _all_member_bytes(path)
    assert sorted(members) == [
        README_MEMBER_NAME,
        CONFIG_MEMBER_NAME,
        f"{CRASHES_MEMBER_DIR_NAME}/crash-20261016-101112.json",
        "logs/backend.log",
        "logs/backend.log.2026-10-15",
        MANIFEST_MEMBER_NAME,
    ]
    manifest = json.loads(members[MANIFEST_MEMBER_NAME].decode("utf-8"))
    assert set(manifest) == EXPECTED_MANIFEST_KEYS
    # ★ `environment` 是 `build_environment_report()` 的四格报告不做改写地转交
    #   （与 `GET /api/environment` 同一件）——多一格/少一格都要过来说一声。
    assert set(manifest["environment"]) == EXPECTED_ENVIRONMENT_KEYS
    assert manifest["environment"]["ok"] is True
    assert manifest["pid"] == os.getpid()
    assert manifest["logsIncluded"] is True
    # ★ 崩溃记录**不算**日志：`logFiles` 只列 `logs/` 那一类（两类口径分开，别混进来——
    #   这条同时钉住"新成员没有偷偷改 manifest 的键/值形状"）。
    assert manifest["logFiles"] == ["logs/backend.log", "logs/backend.log.2026-10-15"]
    assert members["logs/backend.log"] == b"hello\n", "日志要原样收（加工过的日志不算证据）"
    assert members[f"{CRASHES_MEMBER_DIR_NAME}/crash-20261016-101112.json"] == crash_blob, (
        "崩溃记录也要原样收（加工过的记录不算证据）"
    )
    # README 三行，明写"不含画布内容与素材"。
    assert members[README_MEMBER_NAME].decode("utf-8").count("\n") == 3
    assert "画布内容" in members[README_MEMBER_NAME].decode("utf-8")


# ── 边界 ──────────────────────────────────────────────────────────────


def test_边界_日志目录不存在或为空也出包(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """日志目录**不存在**或**是空的**时都照样出包，并在 manifest 里如实注明"日志缺"。"""
    empty = tmp_path / "empty-logs"
    empty.mkdir()
    for log_dir in (tmp_path / "no-such-logs", empty):
        monkeypatch.setenv(LOG_DIR_ENV_NAME, str(log_dir))

        path = diagnostics.collect_diagnostics(tmp_path / "diagnostics")

        members = _all_member_bytes(path)
        assert sorted(members) == FIXED_MEMBER_NAMES
        manifest = json.loads(members[MANIFEST_MEMBER_NAME].decode("utf-8"))
        assert manifest["logsIncluded"] is False
        assert manifest["logFiles"] == []
        # 那具补号不是这里要的：两个落点各出一个包（这里只钉"包在"）
        assert path.exists()


def test_边界_连打两次不覆盖(tmp_path: Path, log_dir: Path) -> None:
    """两个包、两个名字，前一个还在（补号那一格）。"""
    first = diagnostics.collect_diagnostics(tmp_path / "diagnostics")
    second = diagnostics.collect_diagnostics(tmp_path / "diagnostics")

    assert first != second
    assert first.exists() and second.exists()


# ── 异常：脱敏红线（硬断言，逐成员扫字节）─────────────────────────────


def test_安全_可疑env键与值不入包(
    tmp_path: Path, log_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """注入 `FAKE_TOKEN=abc` 与 `MY_SECRET=xyz`：包里**任何文件**都不得出现这两个键或值。

    这是本文件的安全边界用例（白名单就是防线）：从可疑键名到可疑值，逐成员扫字节。
    """
    monkeypatch.setenv("FAKE_TOKEN", "abc")
    monkeypatch.setenv("MY_SECRET", "xyz")

    members = _all_member_bytes(diagnostics.collect_diagnostics(tmp_path / "diagnostics"))

    for name, blob in members.items():
        for needle in (b"FAKE_TOKEN", b"MY_SECRET", b"abc", b"xyz"):
            assert needle not in blob, (name, needle)


def test_安全_不在白名单的env不入包(
    tmp_path: Path, log_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**白名单自己的**哨兵：名字不敏感、又不在清单里的 env 不许进 config.json。

    Why 单独一条（不并进上面那条）：上面那条咬的是"可疑值被挡在包外"，而它靠的正是
    白名单；这条咬的**就是白名单本身**——把白名单摘掉（改成收全量 env）时，只有这条会红。
    第三条断言是**反空跑**：config.json 若被写成空对象，前两条会假绿。
    """
    monkeypatch.setenv("STARDUST_TEST_NOT_LISTED", "not-whitelisted-value")

    config = _all_member_bytes(diagnostics.collect_diagnostics(tmp_path / "diagnostics"))[
        CONFIG_MEMBER_NAME
    ].decode("utf-8")

    assert "STARDUST_TEST_NOT_LISTED" not in config
    assert "not-whitelisted-value" not in config
    assert "STARDUST_LOG_DIR" in config, "白名单里的键（本用例设了）必须还在"


def test_安全_白名单里混进可疑键名也照样被挡(
    tmp_path: Path, log_dir: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """**第二道闸（可疑键名）自己的**哨兵：白名单里混进一个 `..._TOKEN` 也必须被挡回去。

    Why 要喂一个"白名单**内**的可疑键"：现白名单那 5 个键名都干净 ⇒ 那道闸平时不咬任何东西，
    摘掉它全绿。只有把白名单换成含 `token` 的键，它才咬得到。
    走真件 `build_env_whitelist`（不单测私有函数）：要的正是"它在采集路径上生效"。
    `caplog` 那一句咬"不静默"——挡下要留痕（工程规范第 7 条）。
    """
    monkeypatch.setattr(diagnostics, "WHITELISTED_ENV_KEYS", ("STARDUST_TEST_TOKEN",))
    monkeypatch.setenv("STARDUST_TEST_TOKEN", "leaky")

    with caplog.at_level(logging.WARNING):
        collected = diagnostics.build_env_whitelist()

    assert collected == {}
    assert "STARDUST_TEST_TOKEN" in caplog.text


def test_安全_路径穿越被拒(tmp_path: Path) -> None:
    """拼出来的落点不是目标目录的**直接子项**就拒（`../` 那格）。"""
    with pytest.raises(ValueError):
        diagnostics._bundle_path_within(tmp_path, "../evil")

    inside = diagnostics._bundle_path_within(tmp_path, "diagnostics-20261016")
    assert inside.parent == tmp_path and inside.parent.resolve() == tmp_path.resolve()


# ── 保留策略：只留最新 N 份；清理坏了不影响出包 ──────────────────────


def _seed_bundle(path: Path, mtime: float) -> Path:
    """造一个包名像真包的文件，并把 mtime **钉死**（排序判据是 mtime，不靠 sleep）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"zip!")
    os.utime(path, (mtime, mtime))
    return path


def test_保留_只留最新keep份且无关文件不动(tmp_path: Path) -> None:
    """`keep+2` 个包 ⇒ 删最旧的 2 个；别的名字／目录一概不碰。"""
    dest = tmp_path / "diagnostics"
    base = 1_700_000_000.0
    bundles = [
        _seed_bundle(dest / f"diagnostics-20261016-0000{index:02d}.zip", base + index)
        for index in range(5)  # keep=3 ⇒ keep+2
    ]
    unrelated = _seed_bundle(dest / "notes.txt", base + 99)
    # 名字像包、其实是目录：`is_file()` 那一格必须把它跳过（删目录不是本函数的事）。
    lookalike_dir = dest / "diagnostics-20990101-000000.zip"
    lookalike_dir.mkdir()

    removed = diagnostics.prune_old_bundles(dest, keep=3)

    assert sorted(path.name for path in removed) == [bundles[0].name, bundles[1].name]
    assert sorted(path.name for path in dest.glob(BUNDLE_GLOB_LITERAL) if path.is_file()) == [
        bundles[2].name,
        bundles[3].name,
        bundles[4].name,
    ]
    assert unrelated.exists(), "不是 diagnostics-*.zip 的东西一律不许动"
    assert lookalike_dir.is_dir(), "目录不是包，不许删"


def test_保留_默认上限是10份(tmp_path: Path) -> None:
    """不传 `keep` ⇒ 保留最新 10 份（常量写死在用例里：改成别的数这里就红）。"""
    dest = tmp_path / "diagnostics"
    base = 1_700_000_000.0
    names = [
        f"diagnostics-20261016-0000{index:02d}.zip"
        for index in range(BUNDLE_KEEP_LIMIT_LITERAL + 2)
    ]
    for index, name in enumerate(names):
        _seed_bundle(dest / name, base + index)

    removed = diagnostics.prune_old_bundles(dest)

    remaining = sorted(path.name for path in dest.glob(BUNDLE_GLOB_LITERAL))
    assert remaining == names[2:], "留下的必须是最新那批（mtime 新→旧）"
    assert sorted(path.name for path in removed) == names[:2]


def test_保留_负数keep响亮拒绝(tmp_path: Path) -> None:
    """负数是程序员错误：不许按切片语义静默乱删（`keep=-1` 会留下"最旧那份"）。"""
    dest = tmp_path / "diagnostics"
    _seed_bundle(dest / "diagnostics-20261016-000000.zip", 1_700_000_000.0)

    with pytest.raises(ValueError):
        diagnostics.prune_old_bundles(dest, keep=-1)


def test_保留_采集成功后自动清旧包(tmp_path: Path, log_dir: Path) -> None:
    """先落新包、再清旧的：`collect_diagnostics` 出包后，旧包只剩最近 10 份。"""
    dest = tmp_path / "diagnostics"
    base = 1_700_000_000.0
    for index in range(BUNDLE_KEEP_LIMIT_LITERAL + 2):
        _seed_bundle(dest / f"diagnostics-20261016-0000{index:02d}.zip", base + index)

    fresh = diagnostics.collect_diagnostics(dest)

    remaining = sorted(dest.glob(BUNDLE_GLOB_LITERAL))
    assert fresh.exists()
    assert len(remaining) == BUNDLE_KEEP_LIMIT_LITERAL
    assert fresh in remaining, "新包必须先落地再清理（清理不许把刚出的包删掉）"


def test_保留_清不掉只警告不抛(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """旧包删不掉（权限/被占用）⇒ 只 warn、不抛；能删的照删，返回值只报真删掉的。"""
    dest = tmp_path / "diagnostics"
    base = 1_700_000_000.0
    locked = _seed_bundle(dest / "diagnostics-20261016-000000.zip", base)
    removable = _seed_bundle(dest / "diagnostics-20261016-000001.zip", base + 1)
    kept = _seed_bundle(dest / "diagnostics-20261016-000002.zip", base + 2)

    real_unlink = Path.unlink

    def _locked_unlink(self: Path, *args: Any, **kwargs: Any) -> None:
        # 只锁那一个文件：模拟 Windows 上的"被占用/只读"，其余 unlink 照常。
        if self == locked:
            raise PermissionError(13, "Access is denied", str(self))
        real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", _locked_unlink)

    with caplog.at_level(logging.WARNING):
        removed = diagnostics.prune_old_bundles(dest, keep=1)

    assert removed == [removable], "删成功的才进返回值；删失败的不许谎报"
    assert locked.exists() and kept.exists()
    assert locked.name in caplog.text, "删失败要留痕（不静默）"


def test_保留_清理器自己炸了也不影响出包(
    tmp_path: Path, log_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """清理是"善后"，不是"出包"的一部分：它抛了，包照样返回。"""

    def _boom(dest_dir: Path) -> list[Path]:
        raise RuntimeError("cleanup exploded")

    monkeypatch.setattr(diagnostics, "prune_old_bundles", _boom)

    path = diagnostics.collect_diagnostics(tmp_path / "diagnostics")

    assert path.exists()


# ── environment：四格报告进 manifest；探测炸了也照出包 ────────────────


def test_环境_探测抛异常也照出包(
    tmp_path: Path,
    log_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """环境探测炸了 ⇒ 包照出；`environment` 降级成 `{ok: false, error: 错误文案（不改写）}` 并留痕。

    Why：诊断包是"出事时最后能交出去的东西"——它自己不能因为探针坏了就打不出来。
    """
    probe_error = "probe exploded"

    def _boom() -> dict[str, Any]:
        raise RuntimeError(probe_error)

    monkeypatch.setattr(diagnostics, "build_environment_report", _boom)

    with caplog.at_level(logging.WARNING):
        path = diagnostics.collect_diagnostics(tmp_path / "diagnostics")
        manifest = json.loads(
            _all_member_bytes(path)[MANIFEST_MEMBER_NAME].decode("utf-8")
        )

    assert manifest["environment"] == {"ok": False, "error": probe_error}
    assert "environment" in caplog.text, "降级要留痕（不静默）"


# ── 端点 ──────────────────────────────────────────────────────────────


def test_端点_返回三键且200(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """真 `create_app()`（不自己挂 router）→ POST → 200 ＋ 三键，落在 `diagnostics/`。

    Why 走 `create_app` 而不自建裸 app：这样顺带咬住 `app.py` 那一行
    `include_router`——接线断了这里就是框架 404。
    """
    monkeypatch.setenv(LOG_DIR_ENV_NAME, str(tmp_path / "logs"))
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)

    with TestClient(create_app(workspace / "canvas.json")) as client:
        response = client.post(BUNDLE_ROUTE)

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"bundle_path", "bytes", "created_at"}
    bundle = Path(body["bundle_path"])
    assert bundle.exists()
    assert body["bytes"] == bundle.stat().st_size
    # 落点＝日志目录的**父级**下的 diagnostics/（不落进 logs 里、更不落别处）
    assert bundle.parent == tmp_path / "diagnostics"


def test_端点_失败走统一错误体(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """采集炸了 ⇒ `{code, message}`（不是裸 500、也不是纯文本）。"""

    def _boom(_dest_dir: Path) -> Path:
        raise RuntimeError("boom")

    monkeypatch.setenv(LOG_DIR_ENV_NAME, str(tmp_path / "logs"))
    monkeypatch.setattr(diagnostics_routes, "collect_diagnostics", _boom)

    response = asyncio.run(diagnostics_routes.create_diagnostics_bundle())

    assert response.status_code == 500
    assert json.loads(bytes(response.body)) == {"code": "INTERNAL_ERROR", "message": "boom"}


def test_线程_采集离开事件循环(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """采集（I/O 重活）必须跑在**别的线程**上，不许占事件循环。"""
    record: dict[str, Any] = {}
    bundle = tmp_path / "fake.zip"
    bundle.write_bytes(b"zip!")

    def _fake(dest_dir: Path) -> Path:
        record["thread"] = threading.get_ident()
        record["dest_dir"] = dest_dir
        return bundle

    monkeypatch.setenv(LOG_DIR_ENV_NAME, str(tmp_path / "logs"))
    monkeypatch.setattr(diagnostics_routes, "collect_diagnostics", _fake)

    body = asyncio.run(diagnostics_routes.create_diagnostics_bundle())

    assert record["thread"] != threading.get_ident(), "采集跑在事件循环线程上（没走 to_thread）"
    assert record["dest_dir"] == tmp_path / "diagnostics"
    assert body["bytes"] == 4
