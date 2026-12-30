"""崩溃判定**件本体**的行为契约（`server/crash_watch.py`）—— 链E·可观测性第四笔 **E4a**。

★ **本文件不 import 接线面**（`server.entry`／`server.diagnostics`）：件不认识"谁在调它"，
所以"接线"那三条用例住在 `tests/server/test_crash_watch_wiring.py`（**E4b**）——
拆笔判据是"两笔各自独立跑绿"——这道 import 边界就是那一格的哨兵。

E4 期望值从被测行为推出（手算不算证据）：

| 期望 | 判据 |
|---|---|
| 正常退出落标记／有开始无结束 ⇒ 判崩溃／首启不算崩溃 | 运行状态文件的三种收官形态：干净退出／停在开始／根本没有 |
| 记录落 `<日志目录>/crash-YYYYMMDD-HHMMSS.json`，字段＝**白名单七格** | 落点命名规则与记录字段白名单 |
| 只有走到 `finally` 的正常收尾才算"干净"（kill／断电不走 `finally`） | 进程被杀时 `finally` 不执行，状态里不会出现 `endedAt` |
| 状态文件坏档 ⇒ 不炸、按"无记录"处理且留痕 | 状态文件可能被外部改坏，判定必须兜住并打 warn |
| 原子写（临时文件不残留：目录里无 `*.tmp`） | 写盘中途失败时临时文件必须清掉 |
| 判定是同步文件 I/O，但**不在事件循环上跑**（`main` 是同步入口，两处调用点都在循环之外） | 项目规则：事件循环上禁同步 I/O（工程规范第 1 条） |

★ **边界值一律写死在本文件里**（不从实现里 import 常量）：`run-state.json`／`crash-`／
七格键名／`no-clean-exit` 全是本文件里的字面量——从实现 import 的话，改常量会跟着一起改，
等于没有闸。

本文件的刀刃（撤掉什么会红）：

| 用例 | 撤掉它就红的那一格 |
|---|---|
| `test_正常_首启无记录不误报` | `detect_previous_crash` 里"没状态文件就回 None"那一支（一律判崩溃当场红） |
| `test_正常_有开始无结束判崩溃_字段恰白名单` | 状态里那个 `endedAt` 的缺省（不写它／写成时间戳，两种都红）＋`_write_crash_record` |
| `test_正常_崩溃记录不装用户内容` | 记录**键集**被塞进路径/正文一类的字段（白名单七格当场不等） |
| `test_边界_干净退出不报` | `mark_clean_exit` 写 `endedAt` 那一句 |
| `test_边界_重复标记干净退出幂等` | `mark_clean_exit` 里"已经有 `endedAt` 就不动"那一句（重复调会把时间改掉 ⇒ 字节不等） |
| `test_边界_状态文件坏档_不炸按无记录处理且留痕` | `_read_state` 的 `except` 与那条 warn（不兜＝当场抛；不 warn＝静默） |
| `test_异常_目录不存在_判定回None` | `_read_state` 的 `is_file()` 守卫（`read_text` 会抛 `FileNotFoundError`） |
| `test_异常_状态文件没写动也只留痕不抛` | `_write_state` 的兜异常那一句（磁盘/目录不可写 ⇒ 被测件必须哑火而不是炸） |
| `test_原子写_任何一步都不留tmp` | `_write_atomic` 的 `finally`（留 `.tmp` ⇒ 红） |
| `test_边界_同一秒里两次崩溃不覆盖` | `_write_crash_record` 的补号（直接覆盖 ⇒ 只剩一条 ⇒ 红） |

（接线面那三条的刀刃表在 `tests/server/test_crash_watch_wiring.py` 的文件头。）
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
from pathlib import Path
from typing import Any

import pytest

from server import crash_watch

# 字面量（见文件头那条：不从实现 import）。
RUN_STATE_NAME = "run-state.json"
CRASH_NAME_RE = re.compile(r"^crash-\d{8}-\d{6}(-\d+)?\.json$")
# ★ 白名单七格：多一格少一格都红——这是被测件的安全边界。
CRASH_RECORD_KEYS = {
    "detectedAt",
    "lastRunStartedAt",
    "lastRunEndedAt",
    "pid",
    "appVersion",
    "pythonVersion",
    "reason",
}
NO_CLEAN_EXIT = "no-clean-exit"
# 状态文件必须有的那一格（判"有没有过运行记录"的判据）。
STATE_STARTED_AT_KEY = "startedAt"
STATE_ENDED_AT_KEY = "endedAt"


def _crash_files(log_dir: Path) -> list[Path]:
    return sorted(log_dir.glob("crash-*.json"))


def _state(log_dir: Path) -> dict[str, Any]:
    return json.loads((log_dir / RUN_STATE_NAME).read_text(encoding="utf-8"))


def _tmp_residue(log_dir: Path) -> list[Path]:
    return sorted(log_dir.glob("*.tmp"))


# ══════════════════════════════════════════════════════════════════
# 一、正常：判定本身
# ══════════════════════════════════════════════════════════════════


def test_正常_首启无记录不误报(tmp_path: Path) -> None:
    """从来没跑过（没有运行记录）⇒ **不算崩溃**——这条挡的是"第一跑必误报"。"""
    log_dir = tmp_path / "logs"

    assert crash_watch.detect_previous_crash(log_dir) is None
    assert _crash_files(log_dir) == [], "首启不该留下任何崩溃记录"


def test_正常_有开始无结束判崩溃_字段恰白名单(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """有开始、没有干净退出 ⇒ 判崩溃：落一条记录（字段恰七格）＋一行 error。"""
    log_dir = tmp_path / "logs"
    crash_watch.mark_run_started(log_dir)

    with caplog.at_level(logging.ERROR, logger="server.crash_watch"):
        record = crash_watch.detect_previous_crash(log_dir)

    assert record is not None
    files = _crash_files(log_dir)
    assert len(files) == 1, "判了崩溃就要落**恰好一条**记录"
    assert CRASH_NAME_RE.match(files[0].name), files[0].name
    payload = json.loads(files[0].read_text(encoding="utf-8"))
    assert set(payload) == CRASH_RECORD_KEYS, "字段白名单：多一格少一格都算越界"
    assert payload["reason"] == NO_CLEAN_EXIT
    assert payload["pid"] == os.getpid()
    assert payload["pythonVersion"] == platform.python_version()
    # 被杀那一条路上没机会写终点 ⇒ 如实写 null（不编、也不省掉这一格）
    assert payload["lastRunEndedAt"] is None
    # 起点＝状态文件里那一格（判定读的就是它，不许另算一个）
    assert payload["lastRunStartedAt"] == _state(log_dir)[STATE_STARTED_AT_KEY]
    assert payload["detectedAt"], "判定时刻必须有（它答的是「哪一次启动发现的」）"
    # 返回的那份与落盘那份**同一件事**（两处各写一份迟早漂）
    assert record.to_payload() == payload
    assert record.reason == NO_CLEAN_EXIT
    # 醒目一行：error 级、带 `[crash]` 前缀与记录路径（排障先看这行）
    marks = [r for r in caplog.records if r.levelno >= logging.ERROR and "[crash]" in r.getMessage()]
    assert marks, "判出崩溃必须打一行 error（不许静默留个文件了事）"
    assert files[0].name in marks[0].getMessage()


def test_正常_崩溃记录不装用户内容(tmp_path: Path) -> None:
    """白名单连带那条红线：记录里**只有**机器事实——塞进去的"名字"一格都不该出现。

    做法：让工作区／日志目录的名字足够独一份，再逐个字节扫记录。
    """
    log_dir = tmp_path / "带用户名字的目录"
    crash_watch.mark_run_started(log_dir)
    crash_watch.detect_previous_crash(log_dir)

    blob = _crash_files(log_dir)[0].read_bytes()
    assert "带用户名字的目录" not in blob.decode("utf-8"), "落点路径不该被写进记录内容里"


# ══════════════════════════════════════════════════════════════════
# 二、边界：干净退出／幂等／坏档／原子
# ══════════════════════════════════════════════════════════════════


def test_边界_干净退出不报(tmp_path: Path) -> None:
    """开始 ＋ 干净退出 ⇒ 不报（而且状态里 `endedAt` 真写下去了、起点没被盖）。"""
    log_dir = tmp_path / "logs"
    crash_watch.mark_run_started(log_dir)
    crash_watch.mark_clean_exit(log_dir)

    assert crash_watch.detect_previous_crash(log_dir) is None
    assert _crash_files(log_dir) == []
    state = _state(log_dir)
    assert state[STATE_ENDED_AT_KEY], "干净退出标记必须落盘（不然下一轮必误报）"
    assert state[STATE_STARTED_AT_KEY], "标记干净退出不许把起点抹掉"


def test_边界_重复标记干净退出幂等(tmp_path: Path) -> None:
    """`mark_clean_exit` 调两遍：**一个字节都不动**（第一遍那一刻才是这次运行的真相）。

    Why 这条有牙：退出路径本来会被跑两遍（信号处理器与 `main` 的 `finally` 各一次，同
    `entry.shutdown_workspace_index` 的自述）——第二遍若把 `endedAt` 改晚，那就是在编时间。
    """
    log_dir = tmp_path / "logs"
    crash_watch.mark_run_started(log_dir)
    crash_watch.mark_clean_exit(log_dir)
    first = (log_dir / RUN_STATE_NAME).read_bytes()

    crash_watch.mark_clean_exit(log_dir)

    assert (log_dir / RUN_STATE_NAME).read_bytes() == first


@pytest.mark.parametrize(
    "garbage",
    ["{ 这不是 JSON", "[1, 2, 3]", '{"endedAt": null}', '{"startedAt": 123}'],
    ids=["乱写 JSON", "合法 JSON 但不是对象", "对象但没起点", "起点不是字符串"],
)
def test_边界_状态文件坏档_不炸按无记录处理且留痕(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, garbage: str
) -> None:
    """状态文件被人动过／写坏 ⇒ **不炸**、按"无记录"处理（不误报崩溃）且留痕。"""
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / RUN_STATE_NAME).write_text(garbage, encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="server.crash_watch"):
        assert crash_watch.detect_previous_crash(log_dir) is None

    assert _crash_files(log_dir) == [], "坏档按「无记录」处理：不许顺手报一条崩溃"
    assert any(RUN_STATE_NAME in r.getMessage() for r in caplog.records), "坏档必须留痕（不许静默）"


def test_异常_目录不存在_判定回None(tmp_path: Path) -> None:
    """日志目录还不存在（首跑、或落点被清掉）⇒ 回 `None`，**不许抛**。"""
    assert crash_watch.detect_previous_crash(tmp_path / "不存在的" / "logs") is None


def test_异常_状态文件没写动也只留痕不抛(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """写盘失败（盘满／目录被占）⇒ 只 warn，**绝不抛**：被测件跑在启动与退出两条路上。

    Why 这条非有不可：被测件是观测面——它自己出错不该把服务变成"起不来"或"退不掉"
    （与 `entry._log_vault_index_size` 同一条口径），但也不许静默（工程底线 #7）。
    """
    log_dir = tmp_path / "logs"

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise OSError("disk on fire")

    monkeypatch.setattr(crash_watch, "_write_atomic", _boom)

    with caplog.at_level(logging.WARNING, logger="server.crash_watch"):
        crash_watch.mark_run_started(log_dir)
        crash_watch.mark_clean_exit(log_dir)

    assert any("[crash]" in r.getMessage() for r in caplog.records), "写不动必须留痕"


def test_原子写_任何一步都不留tmp(tmp_path: Path) -> None:
    """三条写路径（开始／干净退出／崩溃记录）走完，目录里**一个 `*.tmp` 都不许剩**。"""
    log_dir = tmp_path / "logs"

    crash_watch.mark_run_started(log_dir)
    assert _tmp_residue(log_dir) == []
    crash_watch.mark_clean_exit(log_dir)
    assert _tmp_residue(log_dir) == []
    crash_watch.detect_previous_crash(log_dir)  # 标过干净退出 ⇒ 不报
    assert _tmp_residue(log_dir) == []
    assert _crash_files(log_dir) == []
    # 又起一轮（`mark_run_started` 把上一份状态盖掉）⇒ 这一轮没标干净退出 ⇒ 判崩溃、落记录
    crash_watch.mark_run_started(log_dir)
    crash_watch.detect_previous_crash(log_dir)
    assert len(_crash_files(log_dir)) == 1
    assert _tmp_residue(log_dir) == []


def test_边界_同一秒里两次崩溃不覆盖(tmp_path: Path) -> None:
    """同一秒里判出两次崩溃 ⇒ **两条记录**（补号，不覆盖）——证据不许自己吃证据。"""
    log_dir = tmp_path / "logs"
    crash_watch.mark_run_started(log_dir)
    first = crash_watch.detect_previous_crash(log_dir)
    crash_watch.mark_run_started(log_dir)
    second = crash_watch.detect_previous_crash(log_dir)

    assert first is not None and second is not None
    files = _crash_files(log_dir)
    assert len(files) == 2, f"同一秒里的第二条把第一条盖掉了：{files}"
    assert len({path.name for path in files}) == 2


# ══════════════════════════════════════════════════════════════════
# 三、保留策略（D-09）：留最新 N 份；清理坏了不影响判定
# ══════════════════════════════════════════════════════════════════

# 默认上限写死在用例里（不从实现 import 常量：改了数这里就红）。
CRASH_KEEP_LIMIT_LITERAL = 20


def _seed_crash_record(path: Path, mtime: float) -> Path:
    """造一条**名字是真产物形状**的记录，并把 mtime 钉死（排序判据是 mtime）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"reason": "no-clean-exit"}', encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def test_保留_只留最新keep份且无关文件不动(tmp_path: Path) -> None:
    """`keep+2` 条记录 ⇒ 删最旧的 2 条；别的名字／目录／非本模块产物一概不碰。"""
    log_dir = tmp_path / "logs"
    base = 1_700_000_000.0
    records = [
        _seed_crash_record(log_dir / f"crash-20261016-0000{index:02d}.json", base + index)
        for index in range(5)
    ]
    unrelated = _seed_crash_record(log_dir / "notes.txt", base + 99)
    lookalike_dir = log_dir / "crash-20990101-000000.json"
    lookalike_dir.mkdir()

    removed = crash_watch.prune_old_crash_records(log_dir, keep=3)

    assert sorted(path.name for path in removed) == [records[0].name, records[1].name]
    assert sorted(
        path.name for path in _crash_files(log_dir) if path.is_file()
    ) == [
        records[2].name,
        records[3].name,
        records[4].name,
    ]
    assert unrelated.exists(), "不是本件产物形状的文件一律不许动"
    assert lookalike_dir.is_dir(), "目录不是崩溃记录，不许删"


def test_保留_默认上限是20份(tmp_path: Path) -> None:
    """不传 `keep` ⇒ 保留最新 20 份（常量写死在用例里，见文件头那条）。"""
    log_dir = tmp_path / "logs"
    base = 1_700_000_000.0
    names = [
        f"crash-20261016-0000{index:02d}.json"
        for index in range(CRASH_KEEP_LIMIT_LITERAL + 2)
    ]
    for index, name in enumerate(names):
        _seed_crash_record(log_dir / name, base + index)

    removed = crash_watch.prune_old_crash_records(log_dir)

    remaining = sorted(path.name for path in _crash_files(log_dir))
    assert remaining == names[2:], "留下的必须是最新那批（mtime 新→旧）"
    assert sorted(path.name for path in removed) == names[:2]


def test_保留_负数keep响亮拒绝(tmp_path: Path) -> None:
    """负数是程序员错误：不许按切片语义静默乱删（`keep=-1` 会留下"最旧那份"）。"""
    log_dir = tmp_path / "logs"
    _seed_crash_record(log_dir / "crash-20261016-000000.json", 1_700_000_000.0)

    with pytest.raises(ValueError):
        crash_watch.prune_old_crash_records(log_dir, keep=-1)


def test_保留_判出崩溃后自动清旧记录(tmp_path: Path) -> None:
    """先落新记录、再清旧的：判定一次后目录里只剩最近 20 份，新记录在。"""
    log_dir = tmp_path / "logs"
    base = 1_700_000_000.0
    for index in range(CRASH_KEEP_LIMIT_LITERAL + 1):
        _seed_crash_record(log_dir / f"crash-20261016-0000{index:02d}.json", base + index)

    crash_watch.mark_run_started(log_dir)
    record = crash_watch.detect_previous_crash(log_dir)

    assert record is not None
    files = _crash_files(log_dir)
    assert len(files) == CRASH_KEEP_LIMIT_LITERAL
    assert max(path.stat().st_mtime for path in files) > base + CRASH_KEEP_LIMIT_LITERAL, (
        "新记录必须先落地再清理（清理不许把刚写的记录删掉）"
    )


def test_保留_清不掉只警告不抛(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """旧记录删不掉（权限/被占用）⇒ 只 warn、不抛；能删的照删，返回值只报真删掉的。"""
    log_dir = tmp_path / "logs"
    base = 1_700_000_000.0
    locked = _seed_crash_record(log_dir / "crash-20261016-000000.json", base)
    removable = _seed_crash_record(log_dir / "crash-20261016-000001.json", base + 1)
    kept = _seed_crash_record(log_dir / "crash-20261016-000002.json", base + 2)

    real_unlink = Path.unlink

    def _locked_unlink(self: Path, *args: Any, **kwargs: Any) -> None:
        if self == locked:
            raise PermissionError(13, "Access is denied", str(self))
        real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", _locked_unlink)

    with caplog.at_level(logging.WARNING, logger="server.crash_watch"):
        removed = crash_watch.prune_old_crash_records(log_dir, keep=1)

    assert removed == [removable], "删成功的才进返回值；删失败的不许谎报"
    assert locked.exists() and kept.exists()
    assert locked.name in caplog.text, "删失败要留痕（不静默）"


def test_保留_清理器自己炸了也不影响判定(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """清理是"善后"，不是"判定"的一部分：它抛了，崩溃记录照写、判定照回。"""

    def _boom(log_dir: Path, *, keep: int = CRASH_KEEP_LIMIT_LITERAL) -> list[Path]:
        raise RuntimeError("cleanup exploded")

    monkeypatch.setattr(crash_watch, "prune_old_crash_records", _boom)
    log_dir = tmp_path / "logs"
    crash_watch.mark_run_started(log_dir)

    with caplog.at_level(logging.WARNING, logger="server.crash_watch"):
        record = crash_watch.detect_previous_crash(log_dir)

    assert record is not None
    assert len(_crash_files(log_dir)) == 1
    assert any("pruning" in r.getMessage() for r in caplog.records), "清理炸了要留痕"
