"""诊断包**导出前脱敏**（P1「崩溃后拿得到一手信息」）的行为契约。

这份用例只钉一件事：**白名单决定"装什么"，出口脱敏决定"装进去之前先去掉谁"**。
判据：

* `manifest.logDir` 与 `config.json` 的白名单路径值：家目录／临时目录根 → `%USERPROFILE%`／
  `%TEMP%` 一类占位，**键集不变**，结果里不许出现用户名；
* `manifest.environment`：递归脱敏所有字符串（`ffmpeg.path` 的家目录、`base_url` 的
  userinfo／query），键名可疑（`api_key`／`token`）的值整段遮成 `***`，**形状不变**；
* 环境探测抛出的异常文本既可能带 URL 凭据、也可能带家目录路径，进 `manifest.environment.error`
  之前两样都要洗，且**包照出**；
* 脱敏失败＝**不出包**：`collect_diagnostics` 直接抛出、目标目录没有 zip、error 日志留痕；
* 包内**日志副本**要做**路径脱敏**
  （`C:\\Users\\<名>\\…` → `C:\\Users\\<user>\\…`），**崩溃记录保持字节不变**，
  **盘上原始日志不动**（只改包内副本）。日志入队前的
  `RedactionFilter` 只洗密钥、不管路径；若不补这一层，用户名会跟着绝对路径出网。

本文件同时覆盖两类守卫：一类钉脱敏结果，一类钉「证据不被改坏」的回归（盘上日志与
崩溃记录的字节保持不变）。两类都绿，契约才算成立。

★ 边界值一律写死在本文件里（不从实现 import 常量）：从实现 import 的话，改常量会跟着
一起改，等于没有闸。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from server import diagnostics

# 字面量：写死在本文件，见文件头的边界值说明。
LOG_DIR_ENV_NAME = "STARDUST_LOG_DIR"
MANIFEST_MEMBER_NAME = "manifest.json"
CONFIG_MEMBER_NAME = "config.json"
# 本机（Windows）用的家目录占位；POSIX 上是 `~`。
HOME_PLACEHOLDER = "%USERPROFILE%" if os.name == "nt" else "~"
TEMP_PLACEHOLDER = "%TEMP%"
# 五个白名单键（四个路径 + 一个级别）——写死，见文件头的边界值说明。
WHITELISTED_ENV_LITERALS = (
    "STARDUST_LOG_DIR",
    "STARDUST_LOG_LEVEL",
    "STARDUST_PROJECTS_DIR",
    "STARDUST_DATA_DIR",
    "STARDUST_ASSET_CENTER_DIR",
)

# `redact_paths_in_text` 的表驱动用例名。
PATH_REDACTION_CASES = (
    "home_root",
    "temp_root",
    "windows_user_dir",
    "macos_user_dir",
    "chinese_username_dir",
    "public_dir",
    "posix_home_dir",
    "current_username_segment",
    "path_in_prose",
    "unrelated_path",
    "username_word_only",
)


def _healthy_environment_report() -> dict[str, Any]:
    """固定的四格环境结果：用例不许依赖跑测那台机器有没有 ComfyUI／显卡。"""
    return {
        "ok": True,
        "comfyui": {
            "ok": True,
            "base_url": "http://127.0.0.1:6006",
            "detail": "已连接 ComfyUI",
            "hint": None,
        },
        "gpu": {"ok": True, "detail": "NVIDIA GeForce RTX 5090", "hint": None},
        "vram": {
            "ok": True,
            "detail": "32 GB（本地轨要求 ≥24 GB）",
            "hint": None,
            "total_gb": 32,
            "required_gb": 24,
        },
        "ffmpeg": {
            "ok": True,
            "path": "C:\\tools\\ffmpeg\\ffmpeg.exe",
            "detail": "ffmpeg: C:\\tools\\ffmpeg\\ffmpeg.exe",
            "hint": None,
        },
    }


@pytest.fixture(autouse=True)
def _stub_environment_report(monkeypatch: pytest.MonkeyPatch) -> None:
    """默认把环境自检换成固定结果；需要注入假结果/异常的用例再覆盖它。"""
    monkeypatch.setattr(
        diagnostics, "build_environment_report", _healthy_environment_report
    )


@pytest.fixture
def fake_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> SimpleNamespace:
    """把「家目录／临时目录／Public」换成 tmp 下的确定性根，并收干净进程 env。

    Why 连 `TEMP`／`TMP` 一起换：pytest 的 `tmp_path` 通常就在真机 `%TEMP%` 底下，
    不换的话"最长根先匹配"会让家目录用例被真临时目录抢先命中，测的就不是家目录了。
    """
    home = tmp_path / "home" / "alice"
    temp = tmp_path / "temp-root"
    unrelated = tmp_path / "unrelated"
    for path in (home, temp, unrelated):
        path.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    # 当前用户名与家目录名**故意不同**：两条都要认（域账号／改名目录下两者会分叉）。
    monkeypatch.setenv("USERNAME", "segmentuser")
    monkeypatch.setenv("USER", "segmentuser")
    monkeypatch.setenv("LOGNAME", "segmentuser")
    monkeypatch.setenv("TEMP", str(temp))
    monkeypatch.setenv("TMP", str(temp))
    for name in ("LOCALAPPDATA", "APPDATA", "ONEDRIVE"):
        monkeypatch.setenv(name, str(unrelated / name.lower()))
    public = "C:\\Users\\Public" if os.name == "nt" else "/Users/Public"
    monkeypatch.setenv("PUBLIC", public)

    return SimpleNamespace(home=home, temp=temp, public=public)


@pytest.fixture
def log_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """日志落点指进 tmp（`STARDUST_LOG_DIR`），返回那个目录（**已建**）。"""
    target = tmp_path / "logs"
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv(LOG_DIR_ENV_NAME, str(target))
    return target


def _all_member_bytes(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _sha256(blob: bytes) -> str:
    """盘上证据的指纹（"出包前后字节不变"的判据）。"""
    return hashlib.sha256(blob).hexdigest()


def _bundle_log_copy(tmp_path: Path, log_dir: Path, blob: bytes) -> bytes:
    """写一份 `backend.log` → 出包 → 回**包内**那份日志副本的字节。"""
    (log_dir / "backend.log").write_bytes(blob)
    path = diagnostics.collect_diagnostics(tmp_path / "diagnostics")
    return _all_member_bytes(path)["logs/backend.log"]


def _failed_environment(error_text: str) -> dict[str, Any]:
    """真实四格形状的降级体（探测失败时 `environment` 就是这两键）。"""
    return {"ok": False, "error": error_text}


# ── manifest.logDir：家目录／临时目录都换占位 ─────────────────────────


@pytest.mark.parametrize(
    ("root_name", "placeholder"),
    (("home", HOME_PLACEHOLDER), ("temp", TEMP_PLACEHOLDER)),
)
def test_清单_logDir在家目录或临时目录下都换成占位且无用户名(
    fake_roots: SimpleNamespace, root_name: str, placeholder: str
) -> None:
    """`build_manifest` 的 `logDir`：根换成占位，尾段结构保留，用户名不许出现。"""
    log_dir = Path(getattr(fake_roots, root_name)) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)

    manifest = diagnostics.build_manifest(log_dir, [])

    assert manifest["logDir"] == os.path.join(placeholder, "logs")
    assert "alice" not in manifest["logDir"]
    assert "segmentuser" not in manifest["logDir"]


# ── config.json：四个路径 env 的值换占位、键集不变 ─────────────────────


def test_配置_四路径env值换成占位且键集不变(
    fake_roots: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`build_env_whitelist`：白名单键一个不少、一个不多；路径值里没有用户名。"""
    for name in WHITELISTED_ENV_LITERALS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("STARDUST_LOG_LEVEL", "DEBUG")

    path_tails = {
        "STARDUST_LOG_DIR": "logs",
        "STARDUST_PROJECTS_DIR": "projects",
        "STARDUST_DATA_DIR": "data",
        "STARDUST_ASSET_CENTER_DIR": "asset-center",
    }
    expected_paths: dict[str, str] = {}
    for name, tail in path_tails.items():
        monkeypatch.setenv(name, str(fake_roots.home / tail))
        expected_paths[name] = os.path.join(HOME_PLACEHOLDER, tail)

    collected = diagnostics.build_env_whitelist()

    assert set(collected) == set(WHITELISTED_ENV_LITERALS)
    assert collected["STARDUST_LOG_LEVEL"] == "DEBUG"
    for name, expected in expected_paths.items():
        assert collected[name] == expected
        assert "alice" not in collected[name]


# ── environment：值脱敏、形状不变 ─────────────────────────────────────


def test_环境快照_家目录路径URL凭据与可疑键值都脱敏且键形状不变(
    fake_roots: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_environment_snapshot`：字符串两遍脱敏；`api_key`／`token` 值整段遮成 `***`。

    Why 还喂 `api_key`／`token` 两格：当前环境结果没有它们，但"将来多一格可疑字段"
    正是这条脱敏要兜的；**键一个不许少**（形状是契约）。
    """
    ffmpeg_path = fake_roots.home / "bin" / "ffmpeg.exe"
    query_secret = "sk-LEAKCANARY12345678"
    report: dict[str, Any] = {
        "ok": False,
        "comfyui": {
            "ok": False,
            "base_url": f"http://alice:hunter2@10.0.0.5:6006/?api_key={query_secret}",
            "detail": "连不上",
            "hint": None,
        },
        "gpu": {"ok": False, "detail": "没有显卡", "hint": None},
        "vram": {
            "ok": False,
            "detail": "拿不到显存总量",
            "hint": None,
            "total_gb": None,
            "required_gb": 24,
        },
        "ffmpeg": {
            "ok": True,
            "path": str(ffmpeg_path),
            "detail": f"ffmpeg: {ffmpeg_path}",
            "hint": None,
        },
        "api_key": "sk-TOPLEVELLE112345678",
        "token": "opaque-token-leak",
    }
    monkeypatch.setattr(diagnostics, "build_environment_report", lambda: report)

    snapshot = diagnostics._environment_snapshot()

    assert set(snapshot) == set(report), "只换值、不增删键（形状是契约）"
    assert snapshot["api_key"] == "***"
    assert snapshot["token"] == "***"
    assert snapshot["comfyui"]["base_url"] == "http://10.0.0.5:6006/"
    assert snapshot["ffmpeg"]["path"] == os.path.join(
        HOME_PLACEHOLDER, "bin", "ffmpeg.exe"
    )
    serialized = json.dumps(snapshot, ensure_ascii=False)
    for needle in ("alice", "hunter2", query_secret, "sk-TOPLEVELLE", "opaque-token-leak"):
        assert needle not in serialized, needle


def test_采集_environment里的路径与URL凭据脱敏且四格形状不变(
    fake_roots: SimpleNamespace,
    tmp_path: Path,
    log_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """走真 `collect_diagnostics`：manifest.environment 仍是四格，值里没有家目录/凭据。"""
    ffmpeg_path = fake_roots.home / "tools" / "ffmpeg.exe"
    report: dict[str, Any] = {
        "ok": False,
        "comfyui": {
            "ok": False,
            "base_url": "http://alice:hunter2@10.0.0.5:6006/?token=abc123",
            "detail": "连不上",
            "hint": None,
        },
        "gpu": {"ok": False, "detail": "没有显卡", "hint": None},
        "vram": {
            "ok": False,
            "detail": "拿不到显存总量",
            "hint": None,
            "total_gb": None,
            "required_gb": 24,
        },
        "ffmpeg": {
            "ok": True,
            "path": str(ffmpeg_path),
            "detail": f"ffmpeg: {ffmpeg_path}",
            "hint": None,
        },
    }
    monkeypatch.setattr(diagnostics, "build_environment_report", lambda: report)

    path = diagnostics.collect_diagnostics(tmp_path / "diagnostics")
    manifest = json.loads(_all_member_bytes(path)[MANIFEST_MEMBER_NAME].decode("utf-8"))
    environment = manifest["environment"]

    assert set(environment) == {"ok", "comfyui", "gpu", "vram", "ffmpeg"}
    assert environment["comfyui"]["base_url"] == "http://10.0.0.5:6006/"
    assert environment["ffmpeg"]["path"] == os.path.join(
        HOME_PLACEHOLDER, "tools", "ffmpeg.exe"
    )
    serialized = json.dumps(environment, ensure_ascii=False)
    for needle in ("alice", "hunter2", "abc123"):
        assert needle not in serialized, needle


def test_采集_探测异常原话里的URL凭据与家目录路径都脱敏且照出包(
    fake_roots: SimpleNamespace,
    tmp_path: Path,
    log_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """探测抛出的异常文本进 `manifest.environment.error` 之前两样都洗；包照出。"""
    home_file = fake_roots.home / "db" / "cache.bin"
    message = (
        f"cannot reach http://alice:hunter2@10.0.0.5:6006/?token=abc123 "
        f"or open {home_file}"
    )

    def _boom() -> dict[str, Any]:
        raise RuntimeError(message)

    monkeypatch.setattr(diagnostics, "build_environment_report", _boom)

    path = diagnostics.collect_diagnostics(tmp_path / "diagnostics")
    manifest = json.loads(_all_member_bytes(path)[MANIFEST_MEMBER_NAME].decode("utf-8"))
    environment = manifest["environment"]

    assert environment["ok"] is False
    error_text = environment["error"]
    assert "http://10.0.0.5:6006/" in error_text
    assert HOME_PLACEHOLDER in error_text
    for needle in ("alice", "hunter2", "abc123"):
        assert needle not in error_text, needle
    assert path.exists(), "探测失败不许带塌诊断包"


def test_采集_脱敏失败则不出包且留error日志(
    tmp_path: Path,
    log_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """脱敏机制自己抛了 ⇒ 直接抛出、目标目录没有 zip、error 日志留痕（不静默）。

    Why 用 `redact_urls_in_text` 注入：它是出口脱敏的既有零件；让它炸最贴近
    "脱敏这一步坏了"的故障形态，而不是去桩一个私有函数。
    """

    def _boom(_text: str) -> str:
        raise RuntimeError("redactor exploded")

    monkeypatch.setattr(diagnostics, "redact_urls_in_text", _boom)
    dest = tmp_path / "diagnostics"

    with caplog.at_level(logging.ERROR, logger="server.diagnostics"):
        with pytest.raises(RuntimeError, match="redactor exploded"):
            diagnostics.collect_diagnostics(dest)

    assert not list(dest.glob("diagnostics-*.zip")), "脱敏失败不许留下半个包"
    error_records = [
        record for record in caplog.records if record.levelno == logging.ERROR
    ]
    assert error_records, "脱敏失败必须记 error（不静默）"
    assert any("diagnostics" in record.getMessage() for record in error_records)


# ── 包内日志副本洗路径；崩溃记录与盘上日志保持字节不变 ──────────────────


def test_采集_包内日志副本路径脱敏_崩溃记录与盘上日志仍字节原样(
    fake_roots: SimpleNamespace,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """包内**日志副本**必须做**路径脱敏**：`C:\\Users\\alice\\…` →
    `C:\\Users\\<user>\\…`；崩溃记录与盘上日志的字节保持不变（只改包内副本）。

    Why 补这一层：`RedactionFilter` 只洗密钥、**不管路径**，日志里的绝对路径会带出用户名；
    诊断包是用户主动交给支持的出网物，这一层必须补上。证据本体（盘上日志）不受影响。

    ★ 那条 `logDir` 占位断言是**反空跑**：脱敏根本没发生时，"字节不变"是句空话。
    """
    log_dir = fake_roots.home / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv(LOG_DIR_ENV_NAME, str(log_dir))
    log_blob = (
        b"2026-10-23 backend started\n"
        b"2026-10-23 error at C:\\Users\\alice\\secret\\a.txt: boom\n"
    )
    expected_log_copy = (
        b"2026-10-23 backend started\n"
        b"2026-10-23 error at C:\\Users\\<user>\\secret\\a.txt: boom\n"
    )
    crash_blob = b'{"reason":"no-clean-exit","user":"alice"}\n'
    log_path = log_dir / "backend.log"
    crash_name = "crash-20261022-101112.json"
    log_path.write_bytes(log_blob)
    (log_dir / crash_name).write_bytes(crash_blob)

    path = diagnostics.collect_diagnostics(tmp_path / "diagnostics")
    members = _all_member_bytes(path)

    assert members["logs/backend.log"] == expected_log_copy
    assert members[f"crashes/{crash_name}"] == crash_blob, "崩溃记录仍逐字节原样"
    assert log_path.read_bytes() == log_blob, "盘上原始日志不许被就地改写"
    manifest = json.loads(members[MANIFEST_MEMBER_NAME].decode("utf-8"))
    assert manifest["logDir"] == os.path.join(HOME_PLACEHOLDER, "logs")


# 三平台 ＋ 中文用户名：路径嵌在散文里 ⇒ 只洗路径，不吃周边文字（按字节比对）。
PATH_REDACTION_BUNDLE_CASES = (
    (
        "windows",
        b"error at C:\\Users\\alice\\a.txt: boom\n",
        b"error at C:\\Users\\<user>\\a.txt: boom\n",
    ),
    (
        "posix",
        b"error at /home/alice/a.txt: boom\n",
        b"error at /home/<user>/a.txt: boom\n",
    ),
    (
        "macos",
        b"error at /Users/alice/a.txt: boom\n",
        b"error at /Users/<user>/a.txt: boom\n",
    ),
    (
        "chinese",
        "error at C:\\Users\\张三\\a.txt: boom\n".encode("utf-8"),
        "error at C:\\Users\\<user>\\a.txt: boom\n".encode("utf-8"),
    ),
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(raw, expected) for _, raw, expected in PATH_REDACTION_BUNDLE_CASES],
    ids=[case for case, _, _ in PATH_REDACTION_BUNDLE_CASES],
)
def test_包内日志副本_三平台与中文用户名路径都换成占位(
    tmp_path: Path, log_dir: Path, raw: bytes, expected: bytes
) -> None:
    """Windows／POSIX／macOS／中文用户名：包内副本里那一截路径换成 `<user>`。"""
    copy = _bundle_log_copy(tmp_path, log_dir, raw)

    assert copy == expected
    assert (log_dir / "backend.log").read_bytes() == raw


def test_包内日志副本_带空格用户名整体替换且不残留后段(
    tmp_path: Path, log_dir: Path
) -> None:
    """`C:\\Users\\John Doe\\x` ⇒ `C:\\Users\\<user>\\x`，**不许**留下 ` Doe`。

    反例：只洗到 `John`、留下 `Doe` ＝ 半截脱敏（看着像洗过，比没洗更危险）⇒ 判红。
    """
    raw = b"error at C:\\Users\\John Doe\\a.txt: boom\n"

    copy = _bundle_log_copy(tmp_path, log_dir, raw)

    assert copy == b"error at C:\\Users\\<user>\\a.txt: boom\n"
    assert b"Doe" not in copy, "残留 `Doe` ＝ 半截脱敏"


def test_包内日志副本_POSIX带空格用户名整体替换且不残留后段(
    tmp_path: Path, log_dir: Path
) -> None:
    """`/home/John Doe/x` ⇒ `/home/<user>/x`（macOS `/Users/…` 走同一条 POSIX 判据）。

    Why 单独一条：Windows 与 POSIX 是两条正则，Windows 那条有牙不代表 POSIX 有牙。
    """
    raw = b"error at /home/John Doe/a.txt: boom\n"

    copy = _bundle_log_copy(tmp_path, log_dir, raw)

    assert copy == b"error at /home/<user>/a.txt: boom\n"
    assert b"Doe" not in copy, "残留 `Doe` ＝ 半截脱敏"


def test_包内日志副本_路径嵌在散文里只洗路径不吃周边文字(
    tmp_path: Path, log_dir: Path
) -> None:
    """句子前后保持不变，只替换路径里的用户名那一截。"""
    raw = (
        b"2026-10-23 request failed: could not open "
        b"C:\\Users\\alice\\notes.txt (missing) - retry later\n"
    )
    expected = (
        b"2026-10-23 request failed: could not open "
        b"C:\\Users\\<user>\\notes.txt (missing) - retry later\n"
    )

    copy = _bundle_log_copy(tmp_path, log_dir, raw)

    assert copy == expected


def test_包内日志副本_无尾分隔符的路径不吞后文(
    tmp_path: Path, log_dir: Path
) -> None:
    """`C:\\Users\\alice because…`（路径后**没有分隔符**、直接空格接散文）：只洗路径。

    允许用户名段跨空格的前提是后面紧跟分隔符；没有分隔符时按单 token 洗——
    宁可少洗一截空格名，也不许把 `because the config is missing` 当成用户名吃掉。
    """
    raw = b"error at C:\\Users\\alice because the config is missing\n"

    copy = _bundle_log_copy(tmp_path, log_dir, raw)

    assert copy == b"error at C:\\Users\\<user> because the config is missing\n", (
        "只洗用户名段，散文整句原样"
    )


def test_包内日志副本_只洗路径不二次加工URL与token(
    tmp_path: Path, log_dir: Path
) -> None:
    """日志副本只做路径层：URL 与 `sk-…` token **保持不变**（入队前已由日志过滤器洗过）。

    Why 单独钉这一条：出口脱敏那套（`_redact_text`）会再走一遍 URL／密钥规则；日志成员若误用
    那一层，就是"多一层证据加工面"——支持拿到的日志会和盘上原件越差越远。
    """
    raw = (
        b"upstream https://api.example.com/v1/generate?token=abc123 "
        b"returned 401 authorization Bearer sk-LEAKCANARY12345678\n"
        b"error at C:\\Users\\alice\\a.txt: boom\n"
    )
    expected = (
        b"upstream https://api.example.com/v1/generate?token=abc123 "
        b"returned 401 authorization Bearer sk-LEAKCANARY12345678\n"
        b"error at C:\\Users\\<user>\\a.txt: boom\n"
    )

    copy = _bundle_log_copy(tmp_path, log_dir, raw)

    assert copy == expected, "URL／token 原样保留，只洗路径"


# 非 UTF-8 字节（日志里可能混进截断的多字节序列）：路径之外的每个字节都必须保持不变。
INVALID_UTF8_BYTES = b"\xff\xfe\x80"


def test_包内日志副本_非UTF8字节逐字节保真(tmp_path: Path, log_dir: Path) -> None:
    """解码走 `surrogateescape`、编码回同一串：无效字节既不丢、也不变成 U+FFFD。"""
    raw = b"error at C:\\Users\\alice\\a.txt " + INVALID_UTF8_BYTES + b" tail\n"
    expected = b"error at C:\\Users\\<user>\\a.txt " + INVALID_UTF8_BYTES + b" tail\n"

    copy = _bundle_log_copy(tmp_path, log_dir, raw)

    assert copy == expected


def test_包内日志副本脱敏失败则不出包且异常上抛(
    tmp_path: Path,
    log_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """日志副本的路径脱敏炸了 ⇒ 直接抛出、目标目录没有 zip、error 日志留痕。

    Why 桩 `redact_paths_in_text`：它就是路径脱敏的**公开零件**，日志副本按契约必须
    复用同一套判据（另起一套＝两份判据会漂）。让它炸＝最贴近"日志脱敏这一步坏了"。
    """
    (log_dir / "backend.log").write_bytes(b"error at C:\\Users\\alice\\a.txt\n")

    def _boom(_text: str) -> str:
        raise RuntimeError("log redactor exploded")

    monkeypatch.setattr(diagnostics, "redact_paths_in_text", _boom)
    dest = tmp_path / "diagnostics"

    with caplog.at_level(logging.ERROR, logger="server.diagnostics"):
        with pytest.raises(RuntimeError, match="log redactor exploded"):
            diagnostics.collect_diagnostics(dest)

    assert not list(dest.glob("diagnostics-*.zip")), "脱敏失败不许留下半个包"
    assert any(
        record.levelno == logging.ERROR for record in caplog.records
    ), "脱敏失败必须记 error（不静默）"


def test_采集_盘上日志在出包前后字节不变(tmp_path: Path, log_dir: Path) -> None:
    """只改包内副本：出包前后盘上日志的 sha256 必须相等（含无效 UTF-8 字节的样本）。"""
    raw = b"error at C:\\Users\\alice\\a.txt\n" + INVALID_UTF8_BYTES
    log_path = log_dir / "backend.log"
    log_path.write_bytes(raw)
    before = _sha256(log_path.read_bytes())

    diagnostics.collect_diagnostics(tmp_path / "diagnostics")

    assert _sha256(log_path.read_bytes()) == before


def test_采集_崩溃记录在包内与盘上前后都字节原样(
    tmp_path: Path, log_dir: Path
) -> None:
    """崩溃记录不参与路径脱敏：包内成员与盘上日志的字节保持不变（前后 sha256 相等）。"""
    crash_blob = (
        b'{"reason":"no-clean-exit","pid":4321,'
        b'"path":"C:\\\\Users\\\\alice\\\\a.txt"}\n'
    )
    crash_name = "crash-20261023-101112.json"
    crash_path = log_dir / crash_name
    crash_path.write_bytes(crash_blob)
    before = _sha256(crash_path.read_bytes())

    path = diagnostics.collect_diagnostics(tmp_path / "diagnostics")
    members = _all_member_bytes(path)

    assert members[f"crashes/{crash_name}"] == crash_blob
    assert _sha256(crash_path.read_bytes()) == before


# ── redact_paths_in_text：表驱动 ─────────────────────────────────────


@pytest.mark.parametrize("case", PATH_REDACTION_CASES)
def test_路径脱敏表驱动(fake_roots: SimpleNamespace, case: str) -> None:
    """Windows／POSIX、Public、当前用户名段、路径接散文——逐格给输入与期望。"""
    home = fake_roots.home
    if case == "home_root":
        text = str(home / "project" / "file.txt")
        expected = os.path.join(HOME_PLACEHOLDER, "project", "file.txt")
    elif case == "temp_root":
        text = str(fake_roots.temp / "logs")
        expected = os.path.join(TEMP_PLACEHOLDER, "logs")
    elif case == "windows_user_dir":
        text = r"C:\Users\bob\AppData\Local\Stardust"
        expected = r"C:\Users\<user>\AppData\Local\Stardust"
    elif case == "macos_user_dir":
        text = "/Users/bob/Library/Application Support/Stardust"
        expected = "/Users/<user>/Library/Application Support/Stardust"
    elif case == "chinese_username_dir":
        text = r"C:\Users\张三\AppData\Local\Stardust"
        expected = r"C:\Users\<user>\AppData\Local\Stardust"
    elif case == "public_dir":
        text = fake_roots.public + os.sep + "Documents"
        expected = os.path.join("%PUBLIC%", "Documents")
    elif case == "posix_home_dir":
        text = "/home/bob/project/file.txt"
        expected = "/home/<user>/project/file.txt"
    elif case == "current_username_segment":
        text = "D:/work/segmentuser/project/file.txt"
        expected = "D:/work/<user>/project/file.txt"
    elif case == "path_in_prose":
        text = f"could not read {home / 'notes.txt'} because it is missing"
        expected = (
            f"could not read {os.path.join(HOME_PLACEHOLDER, 'notes.txt')} "
            "because it is missing"
        )
    elif case == "unrelated_path":
        text = "/opt/ffmpeg/bin/ffmpeg"
        expected = text
    elif case == "username_word_only":
        # 用户名只是散文里的一个词（没有分隔符夹住）⇒ 不许误伤。
        text = "the segmentuser account is missing"
        expected = text
    else:  # pragma: no cover —— 表驱动漏了分支就当场炸，不许静默跳过
        raise AssertionError(f"unhandled case: {case}")

    assert diagnostics.redact_paths_in_text(text) == expected


def test_路径脱敏_带空格用户名整体替换且不残留后段() -> None:
    """用户名带空格也必须**整体**换成 `<user>`。

    若用户名段判据不跨空白，只会吃到 `John`，结果是
    `C:\\Users\\<user> Doe\\x`——半截脱敏看着像洗过，比不洗更危险。
    """
    redacted = diagnostics.redact_paths_in_text(r"C:\Users\John Doe\x")

    assert redacted == r"C:\Users\<user>\x"
    assert "Doe" not in redacted
