"""备份轮转与隔离区的行为契约。

两个目录语义相反，本文件钉的就是"哪份文件装的是哪个状态"：

- `canvas-backups/`          恢复点：被替换前的**好**旧状态
- `canvas-backups/rejected/` 取证区：差点覆盖它的**坏**入站候选

只断言"文件存在"是不够的——存在钉不住里面装的是哪一份状态，也钉不住轮转删的是
哪一份、被拒之后权威画布有没有被动过。所以每条涉及文件系统的用例都往下问一层：
读到的内容是不是那一份、另一个目录有没有被牵连。
"""

import json
import logging
import os
import re
import threading
import time
import tracemalloc
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from canvas import backup as backup_module
from canvas import durable_write
from canvas.backup import CanvasBackupStore, backup_file_name, plan_backup_pruning
from canvas.constants import BACKUP_TEMP_PREFIXES, MAX_BACKUPS, STALE_BACKUP_TEMP_AGE_MS
from canvas.durable_write import create_durable_copy_file
from canvas.models import CanvasFile

SAMPLE: CanvasFile = {"version": 1, "mode": "freeform", "nodes": [], "edges": []}


def _canvas_text(node_count: int) -> str:
    """一份最小画布 JSON 文本；node_count 用来区分"旧状态"与"新状态"。"""
    return json.dumps(
        {
            "version": 1,
            "mode": "freeform",
            "nodes": [
                {"id": f"n{index}", "type": "image", "positions": {"freeform": {"x": 0, "y": 0}}}
                for index in range(node_count)
            ],
            "edges": [],
        }
    )


def _names(directory: Path) -> list[str]:
    """目录里的 .json 文件名（升序）。目录不存在时为空表。"""
    return sorted(path.name for path in directory.glob("*.json"))


def _warnings(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [
        record
        for record in caplog.records
        if record.name == "canvas.backup" and record.levelno == logging.WARNING
    ]


def _all_entries(directory: Path) -> list[str]:
    """目录里的全部条目名——临时文件也算，用来钉"没留半截产物"。"""
    return sorted(path.name for path in directory.iterdir()) if directory.is_dir() else []


def test_backup_file_name_时间戳里的冒号与点转横线():
    name = backup_file_name(
        datetime(2026, 9, 20, 12, 34, 56, 789000, tzinfo=timezone.utc), "abcd1234", "nodes50-edges30"
    )
    # Why 毫秒是**三位**：目标形态 `...-56-789Z` 是定宽的；Python 的 %f 产出六位
    # `...-56-789000Z`——两者不等长，按名字对账会错开一格。
    assert name == "canvas-2026-09-20T12-34-56-789Z-abcd1234-nodes50-edges30.json"


def test_轮转_超份数上限_从最旧开始删_保留新备份():
    entries = [
        (f"canvas-2026-09-{i + 1:02d}T00-00-00-000000Z-aaaa0000-x.json", 10) for i in range(13)
    ]
    protected = entries[12][0]
    to_delete = plan_backup_pruning(entries, max_count=10, max_bytes=10**9, protected_name=protected)
    assert len(to_delete) == 3
    assert protected not in to_delete
    assert to_delete == [entries[0][0], entries[1][0], entries[2][0]]


def test_轮转_超字节上限_删到刚好装得下就停():
    # Why 上限取 120 而不是 100：5 份 × 40 字节删掉两份还剩 120 字节，正好等于上限；
    # 若上限仍是 100，删两份后**仍然超限**，与本用例的名字（"删到刚好装得下就停"）
    # 以及轮转"删到 ≤ 上限为止"的语义都相反。取 120 才让"删两份就刚好装得下"成立，
    # 而"只删最旧的两份、不多删"的断言保持不变。
    # 5 份 × 40 字节、上限 100 时该删三份，由下一条钉住。
    entries = [(f"canvas-2026-09-0{i + 1}T00-00-00-000000Z-aaaa0000-x.json", 40) for i in range(5)]
    to_delete = plan_backup_pruning(entries, max_count=10, max_bytes=120, protected_name=entries[4][0])
    assert to_delete == [entries[0][0], entries[1][0]]


def test_轮转_超字节上限_还在超限就得继续删():
    # Why: 上一份删完刚好到上限就该停，这一份删完还没到就**不能**停。停早了等于
    # 轮转没做事——目录每备份一次涨一份，下限直接被击穿。用同一组数字构造：
    # 5 份 × 40 字节、上限 100，删两份剩 120 仍超限，必须删到第三份（剩 80）。
    entries = [(f"canvas-2026-09-0{i + 1}T00-00-00-000000Z-aaaa0000-x.json", 40) for i in range(5)]
    to_delete = plan_backup_pruning(entries, max_count=10, max_bytes=100, protected_name=entries[4][0])
    assert to_delete == [entries[0][0], entries[1][0], entries[2][0]]


def test_受保护项排在最旧位置时_跳过它删下一个():
    # Why: 受保护项是**跳过**、继续删下一个，而不是碰到它就停。
    # 若写成碰到保护项就 `break`，受保护项排在最旧位置时一份都不删，轮转失效。
    # 保护对象从来没被删过——它只是被排除在淘汰名单之外。
    entries = [("canvas-0001.json", 10), ("canvas-0002.json", 10)]
    assert plan_backup_pruning(
        entries, max_count=1, max_bytes=10**9, protected_name="canvas-0001.json"
    ) == ["canvas-0002.json"]


def test_已在限额内_不删任何东西():
    assert plan_backup_pruning([("a.json", 1)], max_count=10, max_bytes=100, protected_name="a.json") == []


def test_create_safety_backup_落到_canvas_backups(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE), encoding="utf-8")

    store = CanvasBackupStore(tmp_path)
    name = store.create_safety_backup(canvas_path, "nodes50-edges30")

    backup_path = tmp_path / "canvas-backups" / name
    assert backup_path.exists()
    assert json.loads(backup_path.read_text(encoding="utf-8")) == SAMPLE


def test_quarantine_落到_rejected_命名带_from(tmp_path: Path):
    store = CanvasBackupStore(tmp_path)
    name = store.quarantine_rejected_snapshot(tmp_path / "canvas.json", SAMPLE, 50)

    assert name.startswith("rejected-canvas-")
    assert name.endswith("-nodes0from50.json")
    assert (tmp_path / "canvas-backups" / "rejected" / name).exists()


def test_权威文件在被拒后原封不动(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    authority = '{"version":1,"mode":"freeform","nodes":[],"edges":[]}'
    canvas_path.write_text(authority, encoding="utf-8")

    CanvasBackupStore(tmp_path).quarantine_rejected_snapshot(canvas_path, SAMPLE, 50)
    assert canvas_path.read_text(encoding="utf-8") == authority


def test_create_safety_backup_写入失败时抛错_调用方据此中止保存(tmp_path: Path):
    # 用一个不存在的、且无法创建的路径触发失败。
    bad = tmp_path / "blocked"
    bad.write_text("i am a file, not a dir", encoding="utf-8")

    store = CanvasBackupStore(bad)
    with pytest.raises(OSError):
        store.create_safety_backup(tmp_path / "canvas.json", "s")


# ── plan_backup_pruning：纯函数的边界 ────────────────────────────


def test_轮转_入参乱序也按文件名序从最旧删():
    # Why: "最旧"是文件名字典序，不是入参顺序。若实现改成按入参顺序遍历，
    # 淘汰目标会随调用方给的顺序漂移——而"删最旧"是本模块唯一的淘汰策略，
    # 漂了就变成"随机删一份"。
    entries = [
        ("canvas-2026-09-03T00-00-00-000000Z-aaaa0000-x.json", 10),
        ("canvas-2026-09-01T00-00-00-000000Z-aaaa0000-x.json", 10),
        ("canvas-2026-09-02T00-00-00-000000Z-aaaa0000-x.json", 10),
    ]
    to_delete = plan_backup_pruning(
        entries, max_count=2, max_bytes=10**9, protected_name=entries[2][0]
    )
    assert to_delete == ["canvas-2026-09-01T00-00-00-000000Z-aaaa0000-x.json"]


def test_轮转_删完仍超限时把可删的都删了():
    # Why: 上限是"尽量压回"，不是"压不回去就一份不动"。字节上限低于单份大小
    # （如上限 50、每份 100）时，除受保护那份以外都该删掉，而不是删一份就收手。
    entries = [("canvas-0001.json", 100), ("canvas-0002.json", 100), ("canvas-0003.json", 100)]
    to_delete = plan_backup_pruning(
        entries, max_count=10, max_bytes=50, protected_name=entries[2][0]
    )
    assert to_delete == ["canvas-0001.json", "canvas-0002.json"]


def test_轮转_空表不删任何东西():
    assert plan_backup_pruning([], max_count=10, max_bytes=100, protected_name="x.json") == []


def test_轮转_不改入参():
    entries = [("canvas-0002.json", 10), ("canvas-0001.json", 10)]
    snapshot = list(entries)
    plan_backup_pruning(entries, max_count=1, max_bytes=10**9, protected_name=entries[0][0])
    assert entries == snapshot


# ── backup_file_name：文件名的两个承重属性 ────────────────────────


def test_backup_file_name_带偏移的时间戳归一到_UTC():
    # Why: 时间戳一律归一到 UTC + Z——任何时区进去，出来的都是同一时刻的 UTC。
    # 若实现对入参直接 strftime（不先 astimezone），UTC+8 的 20:34 会被写成
    # "T20-34-56"：名字里的时间差了 8 小时，而名字序仍然单调，平时看不出来。
    name = backup_file_name(
        datetime(2026, 9, 20, 20, 34, 56, 789000, tzinfo=timezone(timedelta(hours=8))),
        "abcd1234",
        "nodes50-edges30",
    )
    assert name == "canvas-2026-09-20T12-34-56-789Z-abcd1234-nodes50-edges30.json"


def _expected_stamp(moment: datetime) -> str:
    """按三位毫秒口径算出时间戳，刻意不复用被测函数。

    Why 不复用：拿被测算出来的值断言被测算，等于什么都没钉。
    """
    utc = moment.astimezone(timezone.utc)
    return utc.strftime("%Y-%m-%dT%H-%M-%S-") + f"{utc.microsecond // 1000:03d}Z"


def test_backup_file_name_naive_时间按本机时区折算():
    # Why: 调用方传 datetime.now()（naive）时既不能抛，也不能假装它在 UTC。
    # 本条断言的是折算规则本身（naive 按本机时区理解，等价于先把本地时间折算成
    # UTC），不是某个固定数字：跑在 UTC 机器上两种规则同值，这条会退化成恒真。
    naive = datetime(2026, 9, 20, 12, 0, 0, 789000)
    assert (
        backup_file_name(naive, "abcd1234", "s")
        == f"canvas-{_expected_stamp(naive)}-abcd1234-s.json"
    )


def test_backup_file_name_定宽_让字典序等于时间序():
    # Why: 轮转按文件名字典序淘汰，前提就是这个时间戳定宽可比。若走 isoformat()，
    # 微秒为 0 时小数部分会整段消失（少 7 个字符），同一秒内的先后就排不出来。
    early = backup_file_name(
        datetime(2026, 9, 20, 12, 0, 0, 0, tzinfo=timezone.utc), "aaaa0000", "s"
    )
    late = backup_file_name(
        datetime(2026, 9, 20, 12, 0, 0, 1, tzinfo=timezone.utc), "bbbb0000", "s"
    )
    assert len(early) == len(late)
    assert early < late


# ── create_safety_backup：恢复点装的是哪一份状态 ──────────────────


def test_恢复点装的是被替换前的旧状态(tmp_path: Path):
    # Why 本文件最贵的一条：恢复点的全部价值在于它装的是**即将被替换掉的那份**。
    # 若哪天有人把它改成"写当前入站画布"，一次高爆删除之后恢复出来的就是被删掉的
    # 那份新状态——备份文件在、名字对、JSON 也合法，一切都看不出来。
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(_canvas_text(50), encoding="utf-8")
    old_bytes = canvas_path.read_bytes()

    store = CanvasBackupStore(tmp_path)
    name = store.create_safety_backup(canvas_path, "nodes50-edges0")

    # 备份成功之后调用方才覆盖权威文件（本用例模拟那次覆盖）。
    canvas_path.write_text(_canvas_text(3), encoding="utf-8")

    backup_path = store.backup_dir / name
    assert backup_path.read_bytes() == old_bytes
    assert backup_path.read_text(encoding="utf-8") != canvas_path.read_text(encoding="utf-8")


def test_恢复点与画布文件字节一致_不是重新序列化(tmp_path: Path):
    # Why: 恢复点是"原样留档"。重新序列化一遍会丢未知顶层键、改缩进——恢复时
    # 拿到的字节与被替换掉的字节不是同一份，排障时对着两份东西找不到差异。
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE, indent=4), encoding="utf-8")

    store = CanvasBackupStore(tmp_path)
    name = store.create_safety_backup(canvas_path, "s")

    assert (store.backup_dir / name).read_text(encoding="utf-8") == json.dumps(SAMPLE, indent=4)


def test_create_safety_backup_名字带时间戳_后缀与_uuid8(tmp_path: Path):
    # Why: 名字同时是排序键（时间戳）、唯一化手段（uuid8）、诊断线索（后缀带当时
    # 的节点/边数）。三者少一个，轮转或事后追查就断一条链。
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE), encoding="utf-8")

    name = CanvasBackupStore(tmp_path).create_safety_backup(canvas_path, "nodes50-edges30")

    assert re.fullmatch(
        r"canvas-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-\d{3}Z-[0-9a-f]{8}-nodes50-edges30\.json",
        name,
    )


def test_create_safety_backup_成功后不留半截产物(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE), encoding="utf-8")

    store = CanvasBackupStore(tmp_path)
    name = store.create_safety_backup(canvas_path, "s")

    assert _all_entries(store.backup_dir) == [name]


def test_create_safety_backup_源文件不存在时抛错_且不留下空备份(tmp_path: Path):
    # Why: 缺失的源文件绝不能变成一份"空恢复点"——那比没有备份更坏：轮转会把
    # 真的备份挤出去，而恢复时拿到手的是一份空画布。
    store = CanvasBackupStore(tmp_path)
    with pytest.raises(OSError):
        store.create_safety_backup(tmp_path / "missing.json", "s")
    assert _names(store.backup_dir) == []


def test_create_safety_backup_复制中途失败不留半截备份(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Why: "要么没有、要么完整"。复制到一半失败若把半截文件留在目标名下，目录里
    # 就出现一份**看起来像恢复点**的坏 JSON——真出事去恢复时才发现读不动。
    # 打桩点选在**替换就位**这一步（durable_write.rename_with_retry）：复制走
    # durable_write.create_durable_copy_file，失败同样是"写盘过程中失败"，而清理路径
    # （收掉临时文件）与失败发生在哪一步无关。
    # 临时文件前缀（.tmp-copy-，清扫扫帚认它）由 test_durable_write.py 直接钉。
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE), encoding="utf-8")
    store = CanvasBackupStore(tmp_path)

    def _fail(source: object, destination: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(durable_write, "rename_with_retry", _fail)

    with pytest.raises(OSError):
        store.create_safety_backup(canvas_path, "s")

    assert _names(store.backup_dir) == []
    assert _all_entries(store.backup_dir) == []


def test_create_safety_backup_落盘顺序是先_fsync_再_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Why: 耐久写把备份拆成"流式复制 + fsync + rename"，这三步的顺序是承重的：
    # rename 是"这份备份从此刻起可见"的那个动作。fsync 若排在 rename 之后，断一次电
    # 就会留下一份**名字对、内容空**的恢复点——比没有备份更坏，因为恢复的人会信它。
    # 所以本用例钉的是顺序，不是"调过 fsync"。
    #
    # Why 给全局 os 打桩：落盘骨架在 durable_write 里，仍打在 backup_module.os 上
    # 就成了空打桩——桩看不见任何调用，断言会在空表上"成立"。
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE), encoding="utf-8")
    store = CanvasBackupStore(tmp_path)

    calls: list[str] = []
    real_fsync, real_replace = os.fsync, os.replace

    def _fsync(fd: int) -> None:
        calls.append("fsync")
        real_fsync(fd)

    def _replace(source: object, destination: object) -> None:
        calls.append("replace")
        real_replace(source, destination)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "fsync", _fsync)
    monkeypatch.setattr(os, "replace", _replace)

    store.create_safety_backup(canvas_path, "s")

    # 目录 fsync 排在替换之后，所以这里**不**断言"总共两次调用"，
    # 只断言那次内容的 fsync 确实在替换之前——这条在任何平台上都成立。
    assert "replace" in calls
    assert "fsync" in calls[: calls.index("replace")]


def test_恢复点写入后为目录做_fsync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Why: 恢复点是"出事之后唯一能回去的地方"，它自己的耐久性不该比画布本体低一档。
    # 骨架的平台矩阵（win32 跳过、打不开/失败都不崩）由 test_persistence.py 的
    # 目录 fsync 用例钉——同一份实现；这里只钉**备份这条路确实走到了那一步**。
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE), encoding="utf-8")
    store = CanvasBackupStore(tmp_path)
    fsynced_dirs: list[Path] = []

    monkeypatch.setattr(durable_write, "fsync_directory", fsynced_dirs.append)

    store.create_safety_backup(canvas_path, "s")

    assert fsynced_dirs == [store.backup_dir]


def test_三个写者都走共用的耐久写(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Why 钉接线而不是再钉一遍行为：行为（内容 fsync → 替换就位 → 目录 fsync）已经由
    # test_persistence.py 在画布这条路上钉死，这里钉的是**它们共用同一份骨架**——备份、
    # 取证、坏字节留档若各自另写一份，行为今天一样、明天就会漂移，而漂移方向总是变弱。
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE), encoding="utf-8")
    store = CanvasBackupStore(tmp_path)
    # 备份与坏字节留档走 create_durable_copy_file（备份是"生成新的恢复点"，目标必须
    # 不存在），取证走 replace_durably。**两者住在同一个模块**，所以"共用同一份骨架"
    # 这条仍然成立，钉法要跟着改。
    targets: list[Path] = []
    real_replace_durably = durable_write.replace_durably
    real_copy = durable_write.create_durable_copy_file

    def _recording(target: Path, write_body: object, *, tmp_name: str) -> None:
        targets.append(Path(target))
        real_replace_durably(target, write_body, tmp_name=tmp_name)  # type: ignore[arg-type]

    def _recording_copy(source: Path, destination: Path) -> None:
        targets.append(Path(destination))
        real_copy(source, destination)

    monkeypatch.setattr(backup_module, "replace_durably", _recording)
    monkeypatch.setattr(backup_module, "create_durable_copy_file", _recording_copy)

    backup_name = store.create_safety_backup(canvas_path, "s")
    quarantine_name = store.quarantine_rejected_snapshot(canvas_path, SAMPLE, 50)
    corrupt_name = store.copy_corrupt_aside(canvas_path)

    assert targets == [
        store.backup_dir / backup_name,
        store.quarantine_dir / quarantine_name,
        store.backup_dir / str(corrupt_name),
    ]


def _backup_peak_bytes(tmp_path: Path, pad_bytes: int) -> int:
    """备份一份约 pad_bytes 大的画布，返回这段调用的 tracemalloc 峰值。"""
    canvas_path = tmp_path / f"canvas-{pad_bytes}.json"
    canvas_path.write_text(json.dumps({**SAMPLE, "pad": "x" * pad_bytes}), encoding="utf-8")
    store = CanvasBackupStore(tmp_path)
    tracemalloc.start()
    try:
        store.create_safety_backup(canvas_path, "s")
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_恢复点是流式复制_峰值内存不随画布大小涨(tmp_path: Path):
    # Why: 上限是 100MB 级的画布（MAX_BACKUP_BYTES）。改成一次性
    # read_bytes()/write_bytes() 也能让本文件其余用例全绿——但那时一次备份要吃掉
    # 与画布等量的内存，服务在最大画布上直接 OOM：备份成了压垮进程的那一下。
    # 断言的是"不随体积涨"而不是某个绝对上限：这条路径上有个固定的 ~2.3MB 开销
    # （与文件无关，实测 1MB/5MB/20MB 三档同值），钉绝对值会钉到解释器的实现细节上。
    small_peak = _backup_peak_bytes(tmp_path, 2 * 1024 * 1024)
    large_peak = _backup_peak_bytes(tmp_path, 20 * 1024 * 1024)

    assert large_peak < small_peak + 1024 * 1024
    assert large_peak < 4 * 1024 * 1024


def test_复制产物不是普通文件时拒绝(tmp_path: Path):
    # Why 这条钉的**判据**：不靠显式检查"仍是普通文件且非符号链接"
    # （`is_file()` / `is_symlink()`）——真正拿下风险的是两件别的事：
    #   1. 临时文件用**独占创建**（`wx` / `O_EXCL`）——临时路径被预置成符号链接或
    #      已存在文件时，创建直接 EEXIST 失败，根本写不进去；
    #   2. 目标**前后各断言一次不存在**——目标位置被预置成链接时第二次断言当场拦下。
    # 所以这条直接钉那个真正要保的语义：**目标已存在就拒绝，绝不覆盖**。
    # 覆盖掉一份已有的恢复点就是把退路烧了。
    source = tmp_path / "canvas.json"
    source.write_text(json.dumps(SAMPLE), encoding="utf-8")
    destination = tmp_path / "canvas-backups" / "existing.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text("原有的恢复点，不许被覆盖", encoding="utf-8")

    with pytest.raises(FileExistsError):
        create_durable_copy_file(source, destination)

    assert destination.read_text(encoding="utf-8") == "原有的恢复点，不许被覆盖"
    assert _all_entries(destination.parent) == ["existing.json"]
    assert _names(tmp_path / "canvas-backups") == ["existing.json"]


# ── 轮转的接线：上限来自 constants，且只在备份之后跑 ───────────────


def test_轮转_份数上限取自_constants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Why: 上限若在 backup.py 里写死成字面量，constants.py 里的值就与实际行为脱钩
    # ——改常量没人会知道行为没变。改这个模块读到的那一份，同时钉住"读的是常量"
    # 与"每次备份之后确实执行了轮转"。
    monkeypatch.setattr(backup_module, "MAX_BACKUPS", 1)

    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE), encoding="utf-8")
    store = CanvasBackupStore(tmp_path)
    first = store.create_safety_backup(canvas_path, "a")
    second = store.create_safety_backup(canvas_path, "b")

    # 同毫秒内时间戳完全相同，名字序由随机 uuid 决定；不能把 first < second
    # 当契约（产品轮转按名字序排的是“时间”，同毫秒是并列）。下面的精确名单仍钉
    # “只留下本次受保护的那份”。
    assert first != second
    assert _names(store.backup_dir) == [second]
    assert not (store.backup_dir / first).exists()


def test_轮转_字节上限取自_constants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Why: 与上一条同款，测字节维度。上限调成 0 是合法手段——任何非空备份都超它，
    # 于是"上一份必须被删、本次那份必须留下"这条能一次钉死。
    monkeypatch.setattr(backup_module, "MAX_BACKUP_BYTES", 0)

    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE), encoding="utf-8")
    store = CanvasBackupStore(tmp_path)
    first = store.create_safety_backup(canvas_path, "a")
    second = store.create_safety_backup(canvas_path, "b")

    # 同毫秒名字的字典序由 uuid 随机决定；这里只要求两份名字不同，轮转结果由
    # 下面的精确名单钉住（仍必须只剩受保护的 second）。
    assert first != second
    assert _names(store.backup_dir) == [second]


def test_轮转不删非_json_文件(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Why: 临时文件（BACKUP_TEMP_PREFIXES）不是轮转对象。它们既不该被删——一次
    # 正在复制中的备份被顺手删掉，失败现场就再也查不清了——也不该占份数名额，
    # 把真备份挤出去。
    monkeypatch.setattr(backup_module, "MAX_BACKUPS", 1)

    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE), encoding="utf-8")
    store = CanvasBackupStore(tmp_path)
    store.backup_dir.mkdir(parents=True)
    stray = store.backup_dir / f"{BACKUP_TEMP_PREFIXES[0]}deadbeef"
    stray.write_text("half a copy", encoding="utf-8")

    name = store.create_safety_backup(canvas_path, "s")

    assert stray.exists()
    assert _names(store.backup_dir) == [name]


def test_只剩保护对象时压不回上限_一份都不删() -> None:
    # 找不到可删项（目录里只剩被保护的那一份）时直接停手。
    assert (
        plan_backup_pruning(
            [("canvas-0001.json", 999)], max_count=1, max_bytes=10, protected_name="canvas-0001.json"
        )
        == []
    )


def test_名字比保护对象更新时_删的是它而不是一份都不删(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    # **判据是跳过保护对象继续删，不是碰到它就停。**
    #
    # 所以真正会发生的是：名字序里排在最前、又不是保护对象的那一份被删掉——**哪怕它的
    # 时间戳在 2999 年**。名字序就是轮转的唯一判据，它不解释时间戳。
    # 唯一"一份都不删"的情形是目录里只剩保护对象（由上一条钉）。
    monkeypatch.setattr(backup_module, "MAX_BACKUPS", 1)
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE), encoding="utf-8")
    store = CanvasBackupStore(tmp_path)
    store.backup_dir.mkdir(parents=True)
    future = store.backup_dir / "canvas-2999-01-01T00-00-00-000Z-aaaa0000-x.json"
    future.write_text(json.dumps(SAMPLE), encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="canvas.backup"):
        name = store.create_safety_backup(canvas_path, "s")

    assert _names(store.backup_dir) == [name]
    assert _warnings(caplog) == []


def test_轮转只认自己的前缀_外来_json_既不算数也不会被删(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Why: 轮转只认自己写出的文件名——以 `canvas-` 开头、以 `.json` 结尾。
    # 若只看 `.json` 后缀，**任何外来 json 都会被算进份数、并成为删除对象**，
    # 而轮转的删除是 unlink，删错了不可逆。备份目录里住着的不只有自己人。
    monkeypatch.setattr(backup_module, "MAX_BACKUPS", 1)
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE), encoding="utf-8")
    store = CanvasBackupStore(tmp_path)
    store.backup_dir.mkdir(parents=True)
    foreign = store.backup_dir / "a-notes.json"
    foreign.write_text("别人的东西", encoding="utf-8")

    store.create_safety_backup(canvas_path, "s")

    assert foreign.exists()
    assert foreign.read_text(encoding="utf-8") == "别人的东西"


def test_陈旧临时文件被清掉_新鲜的和非前缀的留下(tmp_path: Path):
    # Why: 陈旧临时文件的清扫靠 `STALE_BACKUP_TEMP_AGE_MS` 与 `BACKUP_TEMP_PREFIXES`
    # 两个条件，缺一不可：前缀把临时文件与正式备份分开；年龄把"陈年垃圾"与
    # "**另一个写者此刻正在写**的那个"分开——少了年龄这一条，并发保存时会删掉别人
    # 正在写的文件。
    store = CanvasBackupStore(tmp_path)
    store.backup_dir.mkdir(parents=True)
    stale = store.backup_dir / f"{BACKUP_TEMP_PREFIXES[0]}stale"
    stale.write_text("x", encoding="utf-8")
    ancient = time.time() - (STALE_BACKUP_TEMP_AGE_MS / 1000) - 60
    os.utime(stale, (ancient, ancient))
    fresh = store.backup_dir / f"{BACKUP_TEMP_PREFIXES[1]}fresh"
    fresh.write_text("x", encoding="utf-8")
    unrelated = store.backup_dir / "notes.txt"
    unrelated.write_text("x", encoding="utf-8")

    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE), encoding="utf-8")
    store.create_safety_backup(canvas_path, "s")

    remaining = set(_all_entries(store.backup_dir))
    assert stale.name not in remaining
    assert fresh.name in remaining
    assert unrelated.name in remaining


def test_轮转读不了目录时不打断保存(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    # Why: 恢复点写好之后才轮到轮转——写失败才该中止保存。轮转是打扫卫生，因为
    # "列不出旧备份"让一次保存整体失败，是拿可用性换整洁。
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE), encoding="utf-8")
    store = CanvasBackupStore(tmp_path)

    def _boom(self: Path) -> object:
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "iterdir", _boom)

    with caplog.at_level(logging.WARNING, logger="canvas.backup"):
        name = store.create_safety_backup(canvas_path, "s")

    assert (store.backup_dir / name).exists()
    assert len(_warnings(caplog)) == 1


# ── quarantine_rejected_snapshot：取证区装的是哪一份状态 ───────────


def test_隔离区装的是入站候选_不是磁盘上的旧状态(tmp_path: Path):
    # Why: 本文件要防的头号事故就是两个目录串味。取证文件必须装**被拒的那份候选**；
    # 若它装的是磁盘旧状态，支持同学看到的"证据"其实是一份恢复点，诊断方向直接反了。
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(_canvas_text(50), encoding="utf-8")
    incoming: CanvasFile = json.loads(_canvas_text(3))

    store = CanvasBackupStore(tmp_path)
    name = store.quarantine_rejected_snapshot(canvas_path, incoming, 50)

    quarantined = json.loads((store.quarantine_dir / name).read_text(encoding="utf-8"))
    assert quarantined == incoming
    assert len(quarantined["nodes"]) == 3
    # 取证文件只在 rejected/ 里，备份目录根下不该多出东西。
    assert _names(store.backup_dir) == []


def test_取证文件里的非有限数落盘是_null(tmp_path: Path):
    """`NaN` / `±Infinity` 在取证文件里必须写成 `null`，盘上不许留非法字面量。

    Why 钉的是**字节**（不是"函数没抛"）：后果全在盘上——`json.dumps` 默认
    `allow_nan=True` 写的是字面量 `NaN`，那是**非法 JSON**，JS 的 `JSON.parse`
    当场 `SyntaxError`。而取证文件正是"要给排障的人读回来"的证据，
    **读不回来的证据与没有证据是同一种东西**。
    落盘走的是带缩进的 JSON 序列化——非有限数在序列化结果里就是 `null`。

    Why 这几格真到得了：候选有两条来路——请求体（`json.loads` 认 `NaN` 字面量）、
    以及**我们自己的画布**（分组几何在脏 `size` 上算出来的就是 `NaN`）。
    """
    incoming: CanvasFile = {
        "version": 1,
        "mode": "workflow",
        "nodes": [
            {
                "id": "n1",
                "type": "image",
                "positions": {"workflow": {"x": float("nan"), "y": 3.0}},
                "size": {"width": float("inf"), "height": float("-inf")},
            }
        ],
        "edges": [],
    }

    store = CanvasBackupStore(tmp_path)
    name = store.quarantine_rejected_snapshot(tmp_path / "canvas.json", incoming, 50)
    raw = (store.quarantine_dir / name).read_bytes()

    assert b"NaN" not in raw
    assert b"Infinity" not in raw
    text = raw.decode("utf-8")
    assert text.count("null") == 3
    # `parse_constant` 一旦被调用，就说明盘上还有非有限数字面量——严格解析器读不回来。
    parsed = json.loads(
        text, parse_constant=lambda token: pytest.fail(f"盘上还有非有限数字面量：{token}")
    )
    assert parsed["nodes"][0]["positions"]["workflow"] == {"x": None, "y": 3.0}
    assert parsed["nodes"][0]["size"] == {"width": None, "height": None}


def test_取证区写入先_fsync_再就位(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Why: 取证是**证据**，一断电就蒸发的东西不算证据。若只用 `Path.write_text`
    # 落盘，连一次 fsync 都没有（内容没有、目录也没有）——那不算耐久。
    # "best-effort" 说的是**失败不改变裁决**，不是说不做耐久——两件事。
    # 直接给全局 os 打桩：本条的落盘动作由共用的耐久写骨架执行，桩要能看见它。
    calls: list[str] = []
    real_fsync, real_replace = os.fsync, os.replace

    def _fsync(fd: int) -> None:
        calls.append("fsync")
        real_fsync(fd)

    def _replace(source: object, destination: object) -> None:
        calls.append("replace")
        real_replace(source, destination)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "fsync", _fsync)
    monkeypatch.setattr(os, "replace", _replace)

    store = CanvasBackupStore(tmp_path)
    name = store.quarantine_rejected_snapshot(tmp_path / "canvas.json", SAMPLE, 50)

    assert (store.quarantine_dir / name).exists()
    # Why 先确认桩确实看见了这次落盘：否则下面那条断言是在空表上成立，等于没钉。
    assert "replace" in calls
    assert "fsync" in calls[: calls.index("replace")]


def test_隔离区轮转_上限取自_constants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(backup_module, "MAX_QUARANTINED_SNAPSHOTS", 1)

    store = CanvasBackupStore(tmp_path)
    first = store.quarantine_rejected_snapshot(tmp_path / "canvas.json", SAMPLE, 50)
    second = store.quarantine_rejected_snapshot(tmp_path / "canvas.json", SAMPLE, 50)

    # 同毫秒名字的字典序由 uuid 随机决定；这里只要求两份名字不同，轮转结果由
    # 下面的精确名单钉住（仍必须只剩受保护的 second）。
    assert first != second
    assert _names(store.quarantine_dir) == [second]


def test_隔离区轮转_字节上限取自_constants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Why: 与份数上限同理，两个维度各自接线。这里防的是"取证区借用了备份区的
    # 上限"——两个值（50MB / 100MB）互换谁都看不出来，取证区会悄悄多占一倍磁盘。
    monkeypatch.setattr(backup_module, "MAX_QUARANTINE_BYTES", 0)

    store = CanvasBackupStore(tmp_path)
    first = store.quarantine_rejected_snapshot(tmp_path / "canvas.json", SAMPLE, 50)
    second = store.quarantine_rejected_snapshot(tmp_path / "canvas.json", SAMPLE, 50)

    # 同毫秒名字的字典序由 uuid 随机决定；这里只要求两份名字不同，轮转结果由
    # 下面的精确名单钉住（仍必须只剩受保护的 second）。
    assert first != second
    assert _names(store.quarantine_dir) == [second]


def test_隔离区轮转不碰恢复点(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # Why: 取证区的打扫只能在自己那一层删。父目录装的是恢复点——被取证区的轮转
    # 顺手删掉，就是"因为一次拒绝，把真正的退路丢了"。
    monkeypatch.setattr(backup_module, "MAX_QUARANTINED_SNAPSHOTS", 1)

    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(json.dumps(SAMPLE), encoding="utf-8")
    store = CanvasBackupStore(tmp_path)
    backup_name = store.create_safety_backup(canvas_path, "nodes50-edges0")

    store.quarantine_rejected_snapshot(canvas_path, SAMPLE, 50)
    store.quarantine_rejected_snapshot(canvas_path, SAMPLE, 50)

    assert (store.backup_dir / backup_name).exists()
    assert _names(store.backup_dir) == [backup_name]


@pytest.mark.parametrize(
    "incoming",
    [
        pytest.param(None, id="不是对象"),
        pytest.param("oops", id="是字符串"),
        pytest.param({"version": 1, "mode": "freeform", "edges": []}, id="缺_nodess"),
        pytest.param({"version": 1, "mode": "freeform", "nodes": "oops", "edges": []}, id="nodess_不是数组"),
        pytest.param({"version": 1, "mode": "freeform", "nodes": None, "edges": []}, id="nodess_是_null"),
    ],
)
def test_隔离区_入站形状读不出节点数时不抛错(tmp_path: Path, incoming: object):
    # Why: 隔离区恰恰是在"这道闸判它坏"之后被调用的——收到坏形状是常态而非例外
    # （第一道闸就是在入站画布形状坏了之后才调它）。这里若抛 KeyError/TypeError，
    # 一次 409 就变成 500：真正的拒绝原因被取证环节的崩溃盖掉。
    # 名字里写 unknown 而不写 0：0 会说"候选里没有节点"，那是句假话。
    store = CanvasBackupStore(tmp_path)
    name = store.quarantine_rejected_snapshot(
        tmp_path / "canvas.json", incoming, 50  # type: ignore[arg-type]
    )

    assert name.startswith("rejected-canvas-")
    assert name.endswith("-nodesunknownfrom50.json")
    assert (store.quarantine_dir / name).exists()


def test_隔离区_候选序列化不了时不抛错(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    # Why: 候选来自请求体，字段值由客户端决定。json.dumps 对不可序列化的值抛
    # TypeError、对自引用结构抛 ValueError——两者都不该把 409 变成 500。
    incoming: CanvasFile = json.loads(json.dumps(SAMPLE))
    incoming["weird"] = {1, 2}  # type: ignore[typeddict-unknown-key]

    store = CanvasBackupStore(tmp_path)
    with caplog.at_level(logging.WARNING, logger="canvas.backup"):
        name = store.quarantine_rejected_snapshot(tmp_path / "canvas.json", incoming, 50)

    assert name.startswith("rejected-canvas-")
    assert len(_warnings(caplog)) == 1


def test_隔离区_写不进去时只告警不抛错(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    # Why: 取证失败不许影响裁决本身——写不进去只是没有证据，而把 409 升级成 500
    # 会让"你被拒了"这个真正的原因消失在 IO 故障后面。
    blocked = tmp_path / "blocked"
    blocked.write_text("i am a file, not a dir", encoding="utf-8")
    store = CanvasBackupStore(blocked)

    with caplog.at_level(logging.WARNING, logger="canvas.backup"):
        name = store.quarantine_rejected_snapshot(tmp_path / "canvas.json", SAMPLE, 50)

    assert name.startswith("rejected-canvas-")
    assert len(_warnings(caplog)) == 1


# ── copy_corrupt_aside：坏字节照原样留档 ──────────────────────────


def test_损坏备份_落备份目录且字节原样(tmp_path: Path):
    # Why: 损坏备份的用途是事后看**原始**坏字节（谁写坏的、坏在哪一步）。被重新
    # 序列化或被截断，线索就没了——而它偏偏是此时唯一的线索。
    canvas_path = tmp_path / "canvas.json"
    broken = '{"version":1,"mode":"freeform","nodes":[ 坏了'
    canvas_path.write_text(broken, encoding="utf-8")

    store = CanvasBackupStore(tmp_path)
    name = store.copy_corrupt_aside(canvas_path)

    assert name is not None
    assert name.startswith("canvas-")
    assert name.endswith("-corrupt.json")
    # Why 比字节而不是比文本：坏字节是"原始证据"，文本往返（换编码、去 BOM、
    # 改行尾）会在谁也看不出来的地方把证据改掉——而这份文件偏偏是最后的线索。
    assert (store.backup_dir / name).read_bytes() == canvas_path.read_bytes()
    assert _names(store.backup_dir) == [name]


def test_损坏备份_失败返回_None_不抛错(tmp_path: Path):
    # Why: 坏字节是最后一点线索，但为它把工作区卡死（既读不了也存不了）更糟。
    # 返回 None 让调用方自己决定放不放行——本函数不替它做决定。
    blocked = tmp_path / "blocked"
    blocked.write_text("i am a file, not a dir", encoding="utf-8")
    store = CanvasBackupStore(blocked)

    assert store.copy_corrupt_aside(tmp_path / "canvas.json") is None


# ── 并发创建恢复点（真两线程、先证区间重叠、末态不丢）──────────────


def test_并发创建恢复点_两个都在_旧点不被覆盖(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """两线程同时打恢复点：两个新点都在，最新旧点字节不变。

    Why 先垫到 MAX_BACKUPS-1 份旧点：不触发轮转的并发只是"各写各的"，钉不住
    "轮转看不见对方刚写的恢复点"这条真正的竞态。这里两次创建都进入轮转，而
    轮转从最旧开始删——最新旧点正是最容易被并发误删的那一份。
    """
    canvas_path = tmp_path / "canvas.json"
    canvas_bytes = _canvas_text(7).encode("utf-8")
    canvas_path.write_bytes(canvas_bytes)
    store = CanvasBackupStore(tmp_path)
    store.backup_dir.mkdir(parents=True, exist_ok=True)

    old_names = [
        f"canvas-2020-01-{day:02d}T00-00-00-000Z-old{day:04d}-nodes0-edges0.json"
        for day in range(1, MAX_BACKUPS)
    ]
    for name in old_names:
        (store.backup_dir / name).write_text(f"old-{name}", encoding="utf-8")
    newest_old = store.backup_dir / old_names[-1]
    newest_old_bytes = newest_old.read_bytes()

    barrier = threading.Barrier(2, timeout=5)
    real_copy = backup_module._create_durable_copy_file
    spans: list[tuple[int, int]] = []

    def _overlap_copy(source: Path, target: Path) -> None:
        # Why 先记开始再等栅栏：两个区间必须包住同一段等待，才能证明它们
        # 在"复制 → 轮转"这段时间里真有交集，而不是先后各跑一遍。
        # Why perf_counter_ns 而非 monotonic：Windows 的 3.12 `time.monotonic()`
        # 走 GetTickCount64（分辨率 15.625ms），两次快速复制常落在同一刻度上，
        # 会把"真重叠"误判成"没有交集"；perf_counter_ns 走 QPC（100ns）。
        started = time.perf_counter_ns()
        barrier.wait()
        try:
            real_copy(source, target)
        finally:
            spans.append((started, time.perf_counter_ns()))

    monkeypatch.setattr(backup_module, "_create_durable_copy_file", _overlap_copy)

    names: list[str] = []
    errors: list[Exception] = []

    def _create(suffix: str) -> None:
        try:
            names.append(store.create_safety_backup(canvas_path, suffix))
        except Exception as error:
            errors.append(error)

    threads = [
        threading.Thread(target=_create, args=(f"run{index}",)) for index in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not errors, errors
    assert len(names) == 2
    assert len(set(names)) == 2, "两个恢复点不能共用同一个名字"
    for name in names:
        assert (store.backup_dir / name).read_bytes() == canvas_bytes
    assert newest_old.read_bytes() == newest_old_bytes, "并发创建不能覆盖旧恢复点"
    assert len(_names(store.backup_dir)) <= MAX_BACKUPS
    residue = [
        entry.name
        for entry in store.backup_dir.iterdir()
        if any(entry.name.startswith(prefix) for prefix in BACKUP_TEMP_PREFIXES)
    ]
    assert residue == [], "失败/成功都不许留下临时复制件"
    assert len(spans) == 2
    assert max(start for start, _ in spans) < min(
        end for _, end in spans
    ), f"两次复制在时间上没有交集: {spans}"
