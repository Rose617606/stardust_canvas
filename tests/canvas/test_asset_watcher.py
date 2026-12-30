"""资产事件源：事件归一化 + 四道前置闸。

文件分两半：

1. **手工构造原生事件**（`FileCreatedEvent(...)` 直接 new 出来，确定性）：kind 映射、
   目录丢弃、四道闸的顺序、哨兵分类、runtime ignore 集合，全在这一半。
2. **真监听**（`watchdog.observers.Observer` 真起线程、真动盘）：只钉"归一化结果与内核
   实际交出来的事件对得上"。断言一律收到"至少出现一次 / 一个都没有"这个粒度——实测
   同批新建会给子文件**重复** `created`，按条数断言是看运气。
"""

from __future__ import annotations

import logging
import os
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from watchdog.events import (
    DirCreatedEvent,
    DirDeletedEvent,
    DirModifiedEvent,
    DirMovedEvent,
    FileClosedEvent,
    FileCreatedEvent,
    FileDeletedEvent,
    FileModifiedEvent,
    FileMovedEvent,
    FileSystemEvent,
)

from canvas.asset_watcher import (
    KIND_ADDED,
    KIND_DELETED,
    KIND_MODIFIED,
    KIND_MOVED,
    WINDOWS_EXTENDED_PREFIX,
    WINDOWS_EXTENDED_UNC_PREFIX,
    AssetEvent,
    AssetWatcher,
    classify_sentinel_event_path,
    safe_realpath,
    strip_windows_extended_prefix,
)
from canvas.durable_write import replace_durably
from canvas.persistence import atomic_write_json
# 上传提交拷入件的名字**按生产者原样拼**（前缀常量取自那边，测试里不另抄一份字面量）。
from canvas.upload_commit import UPLOAD_COMMIT_COPY_TEMP_PREFIX
from canvas.vault import VAULT_FILE_NAME
from canvas.vault_reconcile import (
    CONDA_META_DIRNAME,
    DEFAULT_ASSET_IGNORE_PATTERNS,
    PYVENV_SENTINEL_FILENAME,
    SENTINEL_CONDA_ENV,
    SENTINEL_PYTHON_VENV,
    make_ignore_matcher,
)

# 与默认集里 `**/*venv*/**` 那条**不冲突**的目录名：`venv` 之外的词不能撞上默认集
# （`my-toolkit/` 这种名字也不撞）。凡是拿它当 runtime ignore 的用例
# 都先断言前提，前提不成立就当场红，而不是静默变成一条测不到东西的用例。
RUNTIME_DIR = "toolkit"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


@pytest.fixture
def make_watcher(workspace: Path) -> Callable[..., tuple[AssetWatcher, list[AssetEvent]]]:
    """造一个**不起监听**的 watcher + 它收到的归一化事件（手工喂事件用）。"""

    def factory(
        *, ignore_patterns: list[str] | None = None
    ) -> tuple[AssetWatcher, list[AssetEvent]]:
        seen: list[AssetEvent] = []
        watcher = AssetWatcher(workspace, seen.append, ignore_patterns=ignore_patterns)
        return watcher, seen

    return factory


@pytest.fixture
def live(workspace: Path) -> Iterator[tuple[AssetWatcher, list[AssetEvent]]]:
    """真起 watchdog 的 watcher（真监听那个半边用）。"""
    seen: list[AssetEvent] = []
    watcher = AssetWatcher(workspace, seen.append)
    watcher.start()
    try:
        yield watcher, seen
    finally:
        watcher.stop()


def _wait_for(predicate: Callable[[], bool], *, timeout_s: float = 15.0) -> bool:
    """轮询到条件成立。

    Why 轮询而不是 sleep 一个常数：真监听是异步的，`sleep(0.5)` 在慢机器上会假红，
    在快机器上白等。宽松超时 + 提早返回，两边都不吃亏。
    """
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def _kinds(events: list[AssetEvent]) -> str:
    return " / ".join(f"{event.kind}:{event.posix_relative}" for event in events)


# ══ 一、手工构造原生事件：归一化 ═══════════════════════════════════


def test_四种原生类型映射到四种kind(make_watcher, workspace):
    """`add` / `change` / `unlink` 三路 + 我方新增的 `moved`（watchdog 的原生改名）。"""
    watcher, _ = make_watcher()
    cases = [
        (FileCreatedEvent(str(workspace / "a.md")), KIND_ADDED),
        (FileModifiedEvent(str(workspace / "a.md")), KIND_MODIFIED),
        (FileDeletedEvent(str(workspace / "a.md")), KIND_DELETED),
        (FileMovedEvent(str(workspace / "a.md"), str(workspace / "b.md")), KIND_MOVED),
    ]
    for raw, expected in cases:
        normalized = watcher.handle_raw_event(raw)
        assert normalized is not None, f"{type(raw).__name__} 被丢了"
        assert normalized.kind == expected, f"{type(raw).__name__} → {normalized.kind}"


def test_未知与空事件类型丢弃(make_watcher, workspace):
    """`closed` / `opened` 不是资产事件；`FileSystemEvent` 基类的 `event_type` 是空串。

    两个都得**安静地**丢——不知道是什么的事件，唯一安全的动作是当它没发生。
    """
    watcher, _ = make_watcher()
    assert watcher.handle_raw_event(FileClosedEvent(str(workspace / "a.md"))) is None
    assert watcher.handle_raw_event(FileSystemEvent(str(workspace / "a.md"))) is None


def test_归一化给两个坐标(make_watcher, workspace):
    """`(kind, posix_rel, abs, dest?)`：相对那一个是**给库用的**（`vault` 的 `path` 列
    只存 posix 相对路径，`get_by_path` 是精确匹配），绝对那一个是**给 stat 用的**。

    两者都从 realpath 之后的那一串算出来——事件的原始路径是内核给的，可能带短名、
    符号链接或 `.`/`..`（由 `safe_realpath` 清洗）。
    """
    watcher, _ = make_watcher()
    sub = workspace / "sub"
    sub.mkdir()
    normalized = watcher.handle_raw_event(FileCreatedEvent(str(sub / "one.md")))
    assert normalized is not None
    assert normalized.posix_relative == "sub/one.md"
    assert "\\" not in normalized.posix_relative
    assert normalized.absolute_path == safe_realpath(str(sub / "one.md"))
    assert os.path.isabs(normalized.absolute_path)
    assert normalized.dest_posix_relative is None
    assert normalized.dest_absolute_path is None


def test_moved两个坐标都在(make_watcher, workspace):
    watcher, _ = make_watcher()
    normalized = watcher.handle_raw_event(
        FileMovedEvent(str(workspace / "old.md"), str(workspace / "new.md"))
    )
    assert normalized is not None
    assert normalized.kind == KIND_MOVED
    assert normalized.posix_relative == "old.md"
    assert normalized.dest_posix_relative == "new.md"
    assert normalized.dest_absolute_path == safe_realpath(str(workspace / "new.md"))


def test_moved的目标在工作区外时dest为None(make_watcher, workspace, tmp_path):
    """**本仓新增的一格，口径留给 2b-2**（`moved` 是本仓新增的语义）。

    选"只按来源端过闸、目标端在工作区外就留 None"而不是自己发明一个"降级成删除"：
    降级会把"来源端刚消失"这条信息吃掉，而 2b-2 的 `(dev, ino)` 配对恰恰要它。
    ⚠️ Windows 上这一格**实测不该出现**——跨目录移动会被内核降级成 `deleted`+`created`，
    所以 `moved` 的两端正常都在工作区内。这里只是不把话说死。
    """
    watcher, _ = make_watcher()
    normalized = watcher.handle_raw_event(
        FileMovedEvent(str(workspace / "gone.md"), str(tmp_path / "outside.md"))
    )
    assert normalized is not None
    assert normalized.kind == KIND_MOVED
    assert normalized.posix_relative == "gone.md"
    assert normalized.dest_posix_relative is None
    assert normalized.dest_absolute_path is None


def test_moved的目标端不过闸只作数据(make_watcher, workspace):
    """**目标端不被四道闸判**——它是携带的数据，不是第二条事件路径。

    两种"过不了闸的目标端"各有一条用例：目标在工作区外（上一条 ⇒ `dest` 留 `None`）
    与目标被忽略族拦（本条 ⇒ 照原样带出去）。两处的共同点是**整条 `moved` 都不许丢**。

    若目标端被忽略族判掉就整条丢，`a.md -> canvas.json` 这种改名会**整条消失**——
    来源端那半的信息（一个真资产没了）也跟着丢，而那正是 2b-2 配对要的。
    这一格**是本仓自己定的口径**（`moved` 是本仓新增的语义），写在这里是为了让 2b-2 改它时
    看得见自己在改什么，而不是撞上一个没人说过的行为。
    """
    watcher, seen = make_watcher()
    target = workspace / "canvas.json"
    target.write_text("{}", encoding="utf-8")
    assert watcher.is_ignored_path("canvas.json") is True, "前提：目标端真被忽略族拦"
    normalized = watcher.handle_raw_event(
        FileMovedEvent(str(workspace / "a.md"), str(target))
    )
    assert normalized is not None, "目标端被忽略族拦掉了整条 moved"
    assert normalized.dest_posix_relative == "canvas.json"
    assert seen == [normalized]


@pytest.mark.parametrize(
    "raw",
    [
        DirCreatedEvent("d"),
        DirModifiedEvent("d"),
        DirDeletedEvent("d"),
        DirMovedEvent("d", "e"),
    ],
    ids=["DirCreated", "DirModified", "DirDeleted", "DirMoved"],
)
def test_目录事件一律丢弃(make_watcher, workspace, raw):
    """目录本身不是资产。watchdog 把 `Dir*Event` 一起交出来，所以这一刀得我们自己下。

    ⚠️ 目录改名会**额外**交出一串子文件的 `moved`，
    那些是文件事件、照常过闸——丢弃的只是"目录自己"那一条。
    """
    watcher, _ = make_watcher()
    raw.src_path = str(workspace / "d")
    assert watcher.handle_raw_event(raw) is None


# ══ 二、手工构造原生事件：四道闸 ═══════════════════════════════════


def test_第一道闸_工作区外拒并打warn(make_watcher, tmp_path, caplog):
    """边界：`relative` 为空 / 以 `..` 开头 / 是绝对路径，三种都拒。

    warn 文案是 `[AssetWatcher] event outside workspace, rejected: ...`——
    这一格是**唯一**能证明"边界闸先跑了"的外部痕迹，所以下面那条顺序 pin 就咬它。
    """
    watcher, _ = make_watcher()
    with caplog.at_level(logging.WARNING, logger="canvas.asset_watcher"):
        assert watcher.handle_raw_event(FileCreatedEvent(str(tmp_path / "outside.md"))) is None
    assert "event outside workspace, rejected" in caplog.text


def test_前缀清洗_扩展长度写法判成同一条路径(make_watcher, workspace, caplog):
    """`\\\\?\\C:\\...` 与 `C:\\...` 必须是**同一条**路径，不能判成"工作区外"。

    Why 这不是假想的一格：实测**踩到过一次**——`canvas.json.tmp-...` 这种"正被
    `os.replace` 换掉的临时名"上，`safe_realpath` 回了一串带 `\\\\?\\` 前缀的绝对路径，
    `os.path.relpath` 拿 `\\\\?\\C:` 与 `C:` 一比判成跨盘符、抛 `ValueError`，于是这条事件
    在第一道闸上**静默**变成"工作区外"。
    机制没钉死（单独复现不出来，`os.path.realpath(strict=True)` 平时都回平路径），
    但后果不轻：同一个漏子落在资产路径上就是"删了看不见"。按防御补齐，这一格咬住它。
    """
    watcher, seen = make_watcher()
    target = workspace / "asset.md"
    target.write_text("payload", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="canvas.asset_watcher"):
        normalized = watcher.handle_raw_event(
            FileCreatedEvent(WINDOWS_EXTENDED_PREFIX + str(target))
        )
    assert "event outside workspace" not in caplog.text, "带前缀的写法被当成了工作区外"
    assert normalized == AssetEvent(KIND_ADDED, "asset.md", safe_realpath(str(target)))
    assert seen == [normalized]


def test_前缀清洗_两个出口都不带前缀(workspace):
    """`safe_realpath` 的每条出口（解得出 / 解父目录 / 退回 abspath）都不许漏出 `\\\\?\\`。

    三格分别走三条分支：存在的文件走第 1 条、不存在的文件走第 2 条、带前缀的输入
    第 1 条（清洗在 `abspath` 之前，所以输入带前缀也能落回平路径）。
    """
    existing = workspace / "asset.md"
    existing.write_text("payload", encoding="utf-8")
    for raw in [
        str(existing),
        str(workspace / "gone.md"),
        WINDOWS_EXTENDED_PREFIX + str(existing),
    ]:
        resolved = safe_realpath(raw)
        assert not resolved.startswith(WINDOWS_EXTENDED_PREFIX), f"{raw} → {resolved}"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("\\\\?\\C:\\ws\\a.md", "C:\\ws\\a.md"),
        (f"{WINDOWS_EXTENDED_UNC_PREFIX}srv\\share\\a.md", "\\\\srv\\share\\a.md"),
        # 平路径原样；`?` 出现在**名字里**（合法字符，不是前缀）也不许被误伤
        ("C:\\ws\\a.md", "C:\\ws\\a.md"),
        ("C:\\ws\\a?b.md", "C:\\ws\\a?b.md"),
        ("", ""),
    ],
)
def test_前缀清洗_只剥前缀不动别的(raw, expected):
    assert strip_windows_extended_prefix(raw) == expected


def test_顺序_边界闸在忽略闸之前(make_watcher, tmp_path, caplog):
    """**顺序 pin**：挑一条"既在工作区外、又长得像忽略集里的东西"的路径。

    两种情况都丢，区别只在**为什么丢**：边界先跑 → 有 warn；忽略先跑 → 一声不响。
    （四道闸的顺序就是这样：先边界，后忽略。）
    """
    watcher, _ = make_watcher()
    outside = tmp_path / "outside" / "node_modules" / "pkg" / "index.js"
    with caplog.at_level(logging.WARNING, logger="canvas.asset_watcher"):
        assert watcher.handle_raw_event(FileCreatedEvent(str(outside))) is None
    assert "event outside workspace, rejected" in caplog.text


@pytest.mark.parametrize(
    "relative",
    [
        # ① 索引族：索引住在 `.stardust/` 里，靠恒定那一支 `**/.stardust/**` 拦
        ".stardust/index.sqlite",
        ".stardust/index.sqlite-wal",
        f".{VAULT_FILE_NAME}.tmp-{uuid.uuid4()}",  # 临时件族的记号（`.tmp-`），与上面两条同族
        # ② 画布族：工作区根那张画布
        "canvas.json",
        # ③ 原子改名临时件族：**七处** `replace_durably` 落点的**五种**实测形状
        #    （`.vault.json.tmp-<uuid>` 那一种随索引换底退休）
        "canvas.json.tmp-1a2b3c4d",  # `src/canvas/persistence.py` 的 `atomic_write_json` → `<目标名>.tmp-<hex8>`
        ".tmp-1a2b3c4d",  # `src/canvas/service.py` 的 `Canvas.split_sub_images` / `src/canvas/upload_commit.py` 的 `_unlink_staged_upload_file`
        ".tmp-copy-9f8e7d6c",  # `src/canvas/backup.py` 的 `copy_corrupt_aside`（生产者）/ `src/canvas/durable_write.py` 的 `create_durable_copy_file`（名字规则）
        ".note.md.tmp-687fbce7-0000-0000-0000-000000000000",  # `src/canvas/vault.py` 的 `Vault.create_text_asset`
        ".report.md.tmp-687fbce7-0000-0000-0000-000000000000",  # 见 `plugin_storage.py` 的 `_persist`（临时文件名）
        ".op-1.ledger.tmp-687fbce7-0000-0000-0000-000000000000",  # `src/canvas/file_ops.py` 的 `_persist_adopt_operation_ledger`
        "sub/canvas.json.tmp-1a2b3c4d",  # 深一层也得拦
        # 同族的另一种形状：上传提交把源料拷到目标目录时用的临时件，
        # 记号与上面五种不同（前缀 `.stardust-upload-commit-`，不是 `.tmp-`），但**处境一样**：
        # 它住在目标目录里、只活到 `finally` 那一次删除，进资产库就是一条脏行。
        # 名字按生产者原样拼（`src/canvas/upload_commit.py` 的 `_plan_upload_commit_mappings`：前缀 + uuid + `.tmp`）。
        f"{UPLOAD_COMMIT_COPY_TEMP_PREFIX}{uuid.uuid4()}.tmp",
        f"sub/{UPLOAD_COMMIT_COPY_TEMP_PREFIX}{uuid.uuid4()}.tmp",
    ],
)
def test_第二道闸_三族忽略各拦真实样本(make_watcher, workspace, relative):
    """三类"我们自己的东西"都不该进资产库（**三类样本 ≠ 恒定并入的族数**——
    ① 索引那两条走的是恒定支 `**/.stardust/**`，②③ 才是 `STARDUST_INTERNAL_GLOBS` 那**两族**）。

    不过滤的话，监听器会把临时件单独入册（或者在改名窗口里把原件标成 missing），
    打断画布上的占位→资产替换。这一族在我们这里是**五种形状（七处落点）**
    （索引那一处随换底退休，形状数 6→5、落点 8→7）+ 上传提交
    那一件，共用的处境是"住在工作区里、只活一小会儿、进库就是脏行"。
    """
    watcher, _ = make_watcher()
    assert watcher.is_ignored_path(relative) is True, f"忽略集没盖住 {relative}"
    target = workspace.joinpath(*relative.split("/"))
    target.parent.mkdir(parents=True, exist_ok=True)
    assert watcher.handle_raw_event(FileCreatedEvent(str(target))) is None


def test_忽略集恒定并入本仓自己那一族():
    """**反向 pin**：把本仓自己的两族从 `make_ignore_matcher` 里拿掉，这条当场变红。

    给一个**空**模式集，本仓自己的两族（画布 / 临时件）与 `.stardust/` 仍然必须被拦——
    它们是恒定并入的，与 `STARDUST_DIR_GLOB` 同格：任何调用方都无权把它们拉进资产库。
    索引今天在 `.stardust/` 下，所以断言的是那个路径。
    """
    matcher = make_ignore_matcher([])
    assert matcher(".stardust/index.sqlite") is True
    # 其它内部目录按普通目录对待，不参与恒定拦。
    assert matcher(".old-internal/index.sqlite") is False
    assert matcher("canvas.json") is True
    assert matcher("sub/canvas.json") is True
    assert matcher(f".{VAULT_FILE_NAME}.tmp-{uuid.uuid4()}") is True
    assert matcher("canvas.json.tmp-1a2b3c4d") is True
    assert matcher(".tmp-1a2b3c4d") is True
    assert matcher(".note.md.tmp-687fbce7") is True
    # 2b 收尾补的那一种形状：上传提交拷入件（按生产者原样拼名字）。
    assert matcher(f"{UPLOAD_COMMIT_COPY_TEMP_PREFIX}{uuid.uuid4()}.tmp") is True
    assert matcher(f"sub/{UPLOAD_COMMIT_COPY_TEMP_PREFIX}{uuid.uuid4()}.tmp") is True
    # 反面：普通资产一个都不许被这几族（两族 + 内部目录）误伤。
    assert matcher("note.md") is False
    assert matcher("sub/notes.json") is False
    assert matcher("canvas.png") is False
    # 反面：同名前缀但**没有 `.tmp` 收尾**的名字不是我们的临时件
    # ——临时件的记号是"前缀 + uuid + `.tmp`"整一个，不是光看前缀。
    assert matcher(f"{UPLOAD_COMMIT_COPY_TEMP_PREFIX}data.json") is False
    # 默认集共 56 条（两条历史日志 glob 已随旧内部目录机制退出；条数被别的用例钉着）。
    assert len(DEFAULT_ASSET_IGNORE_PATTERNS) == 56


def test_顺序_忽略闸在哨兵例外之前(make_watcher, workspace):
    """**顺序 pin**：`pyvenv.cfg` 那个例外**只免 runtime ignore 那一闸**，不免忽略集。

    忽略集先问（命中就 true，没命中才看是不是 `pyvenv.cfg`），哨兵例外在后；
    两处的顺序一致，不是巧合：忽略集里的
    `**/*venv*/**` 是**用户可见的**"别碰这个目录"的意愿，哨兵例外不该翻它。

    ★ 这一格两边的界线（实测）：
    `**/*venv*/**` 收尾那个 `/**` 要的是一**层**——所以它盖住的是"目录名含 venv 的整棵"
    （`.venv/pyvenv.cfg` ⇒ 命中、在第二道闸就被收走），**不**盖"文件名自己含 venv"
    （`pyvenv.cfg`、`toolkit/pyvenv.cfg` ⇒ 都不命中，第 ③ 道的例外因此**够得着**——
    下一条用例就是它）。真实匹配器量出来同样是这个界线。
    """
    watcher, _ = make_watcher()
    watcher.register_runtime_ignore_dir(".venv")
    # 前提：`.venv/pyvenv.cfg` 真被默认集盖住（靠 `.venv` 这个**目录段**）。
    assert watcher.is_ignored_path(f".venv/{PYVENV_SENTINEL_FILENAME}") is True
    # 反面：目录名不含 venv 时，忽略集**收不走**它——第 ③ 道才有得做。
    assert watcher.is_ignored_path(f"{RUNTIME_DIR}/{PYVENV_SENTINEL_FILENAME}") is False
    # 顺序咬在这里：哨兵**也**在忽略集里时，忽略闸先开火 ⇒ 事件照样被丢。
    # （把顺序反过来、让哨兵例外先于忽略闸，这一条就会红：它会被放行。）
    inside_venv = workspace / ".venv" / PYVENV_SENTINEL_FILENAME
    inside_venv.parent.mkdir(parents=True, exist_ok=True)
    assert watcher.handle_raw_event(FileCreatedEvent(str(inside_venv))) is None
    # 而"忽略集收不走它"的那一格正常放行（若忽略闸把它吃了，这里就会红）。
    loose = workspace / RUNTIME_DIR / PYVENV_SENTINEL_FILENAME
    loose.parent.mkdir(parents=True, exist_ok=True)
    assert watcher.handle_raw_event(FileCreatedEvent(str(loose))) is not None


def test_顺序_哨兵例外在runtime_ignore之前(make_watcher, workspace):
    """**顺序 pin**：注册在 runtime ignore 里的目录，它那个 `pyvenv.cfg` 仍要放行。

    放行的理由：删掉 venv 再在原目录建真资产
    （`rm -rf my-toolkit/ && mkdir my-toolkit/ && cp song.mp3 my-toolkit/`）不该继续被
    忽略。而"删掉"这个动作本身就得先看得见——看不见就永远解不开。

    ★ 用的是**默认集**（不留口子）：`my-toolkit/` 这种"目录名不含 venv"的名字，
    默认集收不走它（判据见上一条），第 ③ 道因此真的开场。若实现把 `*venv*` 判宽到
    文件名上，这里就得换一套只挡 `node_modules` 的模式集才碰得到第 ③ 道。
    """
    watcher, _ = make_watcher()
    watcher.register_runtime_ignore_dir(RUNTIME_DIR)
    sentinel = f"{RUNTIME_DIR}/{PYVENV_SENTINEL_FILENAME}"
    assert watcher.is_ignored_path(sentinel) is False, "前提：哨兵不在忽略集里"
    target = workspace / RUNTIME_DIR / PYVENV_SENTINEL_FILENAME
    target.parent.mkdir(parents=True, exist_ok=True)
    normalized = watcher.handle_raw_event(FileCreatedEvent(str(target)))
    assert normalized is not None, "哨兵被 runtime ignore 吃掉了——顺序反了"
    assert normalized.posix_relative == sentinel
    # 同目录里**别的**文件照旧被 runtime ignore 挡着（例外的只是哨兵自己）。
    other = workspace / RUNTIME_DIR / "lib" / "site.py"
    other.parent.mkdir(parents=True, exist_ok=True)
    assert watcher.handle_raw_event(FileCreatedEvent(str(other))) is None
    # ★ 例外的**只有 pyvenv 那一个 basename**：判据是 basename 等于
    # `PYVENV_SENTINEL_FILENAME`，conda 那族**不在此列**。容易猜反的一格：
    # `classify_sentinel_event_path` 认两族，是给"注册 runtime ignore"那条路用的，
    # 不是给这道闸用的——conda 环境里的文件落在注册过的目录里，照样被丢。
    conda = workspace / RUNTIME_DIR / "conda-meta" / "history"
    conda.parent.mkdir(parents=True, exist_ok=True)
    assert classify_sentinel_event_path(f"{RUNTIME_DIR}/conda-meta/history") is not None, (
        "前提：conda-meta 认得出是哨兵"
    )
    assert watcher.handle_raw_event(FileCreatedEvent(str(conda))) is None, "conda 不该有例外"
    # 反面：没注册过的目录里的 `pyvenv.cfg` 与它旁边的东西都正常放行。
    loose = workspace / "plain" / PYVENV_SENTINEL_FILENAME
    loose.parent.mkdir(parents=True, exist_ok=True)
    assert watcher.handle_raw_event(FileCreatedEvent(str(loose))) is not None


def test_哨兵两族在默认集下都可达(make_watcher):
    """同是哨兵，默认集下**两族都送得出来**——不是只活一半。

    - `pyvenv.cfg`：默认集里那条 `**/*venv*/**` 收尾的 `/**` 要一**层**，所以它咬的是
      "**目录**名含 venv"（`.venv/pyvenv.cfg` 命中），咬不到"文件名自己含 venv"。
      `my-toolkit/` 这种目录里的哨兵因此能到第 ③ 道的例外，在这些格上是**活的**。
      （若把 `*venv*` 套在文件名自己身上，四格全被第二道闸收走，哨兵例外形同虚设。）
    - `conda-meta`：默认集那 56 条里没有 conda 相关的一条，`conda-meta` 也不含 `venv`
      ⇒ 这一支本来就活。

    两条都测，是因为 2b-2 要建的两条 live 哨兵 handler **都**要靠事件到得了才有得跑。
    """
    watcher, _ = make_watcher()
    assert len(DEFAULT_ASSET_IGNORE_PATTERNS) == 56
    # ① pyvenv：文件名自己含 venv **不**算数，四格默认集都不盖
    assert watcher.is_ignored_path(PYVENV_SENTINEL_FILENAME) is False
    for directory in (RUNTIME_DIR, "my-toolkit", "env"):
        assert watcher.is_ignored_path(f"{directory}/{PYVENV_SENTINEL_FILENAME}") is False, directory
    # 反面收口：目录**段**里含 venv 的照旧盖住（界线在这一格上，不是"整族都放开"）
    assert watcher.is_ignored_path(f".venv/{PYVENV_SENTINEL_FILENAME}") is True
    assert watcher.is_ignored_path(f"python-venv/{PYVENV_SENTINEL_FILENAME}") is True
    # ② conda：默认集盖不住 ⇒ 分类器认得出、闸也放得过
    assert watcher.is_ignored_path(f"env/{CONDA_META_DIRNAME}/history") is False
    assert watcher.is_ignored_path(f"{RUNTIME_DIR}/{CONDA_META_DIRNAME}/history") is False
    classified = classify_sentinel_event_path(f"{RUNTIME_DIR}/mylib/{CONDA_META_DIRNAME}/history")
    assert classified is not None
    assert classified.kind == SENTINEL_CONDA_ENV
    assert classified.env_root == f"{RUNTIME_DIR}/mylib"


def test_第四道闸_runtime_ignore是精确或前缀(make_watcher, workspace):
    """`is_under_runtime_ignore`：精确相等，或前缀 `dir + "/"`。

    ⚠️ 前缀必须带那个斜杠：`toolkit2/` 不是 `toolkit/` 的子目录，写成裸
    `startswith(dir)` 会把它一起吞掉。
    """
    watcher, _ = make_watcher()
    watcher.register_runtime_ignore_dir(RUNTIME_DIR)
    assert watcher.is_under_runtime_ignore(RUNTIME_DIR) is True
    assert watcher.is_under_runtime_ignore(f"{RUNTIME_DIR}/a.md") is True
    assert watcher.is_under_runtime_ignore(f"{RUNTIME_DIR}/deep/b.md") is True
    assert watcher.is_under_runtime_ignore(f"{RUNTIME_DIR}2/a.md") is False
    assert watcher.is_under_runtime_ignore("other/a.md") is False

    inside = workspace / RUNTIME_DIR / "a.md"
    inside.parent.mkdir(parents=True, exist_ok=True)
    assert watcher.handle_raw_event(FileCreatedEvent(str(inside))) is None


def test_runtime_ignore_注册拒空与点(make_watcher):
    """`register_runtime_ignore_dir` 拒 falsy 与 `"."`。

    收下 `"."` 等于把**整个工作区**设成忽略——那是一条静默的全局静音键，绝不能收。
    """
    watcher, _ = make_watcher()
    assert watcher.register_runtime_ignore_dir("") is False
    assert watcher.register_runtime_ignore_dir(".") is False
    assert watcher.register_runtime_ignore_dir(".") is False
    assert watcher.runtime_ignore_dirs == frozenset()
    assert watcher.register_runtime_ignore_dir(f"{RUNTIME_DIR}/") is False, "带斜杠不是目录名"
    assert watcher.register_runtime_ignore_dir(RUNTIME_DIR) is True
    assert watcher.runtime_ignore_dirs == frozenset({RUNTIME_DIR})
    assert watcher.unregister_runtime_ignore_dir(RUNTIME_DIR) is True
    assert watcher.unregister_runtime_ignore_dir(RUNTIME_DIR) is False
    assert watcher.runtime_ignore_dirs == frozenset()


def test_disposed之后一律丢(make_watcher, workspace):
    """`_disposed` 是四道闸**之后**的第五道——照样先做边界与忽略的判断，
    再问"还活着吗"。丢的方向是安全的那一侧：停了就不再往外说话。
    """
    watcher, seen = make_watcher()
    watcher.stop()  # 没 start 过也应当能停（幂等）
    assert watcher.handle_raw_event(FileCreatedEvent(str(workspace / "a.md"))) is None
    assert seen == []


# ══ 三、手工构造原生事件：哨兵分类 ══════════════════════════════════


@pytest.mark.parametrize(
    ("relative", "expected"),
    [
        (f"env/{PYVENV_SENTINEL_FILENAME}", (SENTINEL_PYTHON_VENV, "env")),
        (f"a/b/{PYVENV_SENTINEL_FILENAME}", (SENTINEL_PYTHON_VENV, "a/b")),
        # 工作区根自己：`env_root` 会是 `"."`，判定为 None（根不是"一个虚拟环境目录"）。
        (PYVENV_SENTINEL_FILENAME, None),
        (f"env/{CONDA_META_DIRNAME}/history", (SENTINEL_CONDA_ENV, "env")),
        (f"a/b/{CONDA_META_DIRNAME}/x", (SENTINEL_CONDA_ENV, "a/b")),
        # 第一段就是 `conda-meta` 时没有"环境根"，不算。
        (f"{CONDA_META_DIRNAME}/x", None),
        ("env/other.md", None),
        ("", None),
    ],
)
def test_哨兵事件分类(relative, expected):
    """`classify_sentinel_event_path`：`pyvenv.cfg` 看 basename + 父目录；`conda-meta`
    看**段**且必须不在第一段。两者都在"认出这是虚拟环境"时给出环境根（相对 posix）。"""
    classified = classify_sentinel_event_path(relative)
    if expected is None:
        assert classified is None
        return
    assert classified is not None
    assert (classified.kind, classified.env_root) == expected


# ══ 四、真监听（真起 watchdog 线程、真动盘）═════════════════════════


def test_真监听_预置文件零事件(workspace):
    """**等价"预置文件不补事件"**（两个库都不为预置文件补事件）。
    接线是"先起监听，后跑全扫"；预置的那批由全扫收，不由事件收——两条路各管一段、互不重复。

    ⚠️ 前提是"起监听之前文件就在盘上"，所以这条**不能**用 `live` fixture（那个已经把
    监听起起来了）。
    """
    (workspace / "已有.md").write_text("在起监听之前就在盘上", encoding="utf-8")
    seen: list[AssetEvent] = []
    watcher = AssetWatcher(workspace, seen.append)
    watcher.start()
    try:
        time.sleep(0.6)
    finally:
        watcher.stop()
    assert seen == [], _kinds(seen)


def test_真监听_自己写画布零事件(workspace, live, caplog):
    """★ 最该有的一条：**我们自己写一次，一条事件都不许被当成新资产**。

    写一次画布 = 建 `canvas.json.tmp-<hex8>` → `os.replace` 就位（`src/canvas/persistence.py`
    的 `atomic_write_json`，写盘口径见其 docstring）。写一次索引 = 今天库住在 `<ws>/.stardust/index.sqlite`
    （SQLite，`src/canvas/vault_store/store.py` 的 `VaultStore.open`），写它（连同 `-wal`/`-shm` 侧车）一条事件
    都不该有——旧写法"在工作区根换一次 `.vault.json.tmp-<uuid>`"随 JSON 索引一起退休
    （原先给它在忽略集里补的那两条 glob 也退休了）。两条路一共 3~6 条原生事件，
    **全部**必须被忽略族吃掉：临时件那一条靠 `.tmp-`，
    画布那条靠 `canvas.json` 自己，索引那条靠恒定支的 `**/.stardust/**`。

    这一条同时也是 `make_ignore_matcher` 与事件源**真的接上了**的证据——不是两个各自
    单测过的零件。

    ⚠️ 同时咬住"零是因为忽略闸、不是因为边界闸"：**只看 `seen == []` 会漏掉另一种零**——
    路径在第一道闸上被判成工作区外，同样一条不剩。那是个静默漏子（不是本次要的语义），
    所以这里连 warn 一起断言。实测踩到过一次：`safe_realpath` 回带 `\\\\?\\` 前缀的路径时
    `relpath` 判成跨盘符、事件被边界闸拒掉，而这条用例照样"绿"。
    """
    watcher, seen = live
    internal_dir = workspace / ".stardust"
    internal_dir.mkdir(parents=True, exist_ok=True)
    with caplog.at_level(logging.WARNING, logger="canvas.asset_watcher"):
        atomic_write_json(workspace / "canvas.json", {"nodes": [], "edges": []})
        replace_durably(
            internal_dir / "index.sqlite",
            lambda handle: handle.write(b"{}"),
            tmp_name=f".index.sqlite.tmp-{uuid.uuid4()}",
        )
        time.sleep(1.0)
    assert seen == [], _kinds(seen)
    assert "event outside workspace" not in caplog.text, "零事件是被边界闸拒的，不是忽略闸"


def test_真监听_同目录改名是一条moved(workspace, live):
    """同目录改名 → 内核给一对 rename，watchdog 把它合成**一条带两端**的 `moved`
    （实测形状：`moved ext-created.md -> ext-renamed.md`）。

    这是选 watchdog 而不是 watchfiles 的头号理由：同目录改名能合成一条带两端的事件。
    """
    watcher, seen = live
    (workspace / "ext-created.md").write_text("x", encoding="utf-8")
    assert _wait_for(lambda: any(e.posix_relative == "ext-created.md" for e in seen)), _kinds(seen)
    mark = len(seen)

    os.rename(workspace / "ext-created.md", workspace / "ext-renamed.md")
    assert _wait_for(
        lambda: any(e.kind == KIND_MOVED and e.posix_relative == "ext-created.md" for e in seen[mark:])
    ), _kinds(seen[mark:])
    moved = next(e for e in seen[mark:] if e.kind == KIND_MOVED)
    assert moved.dest_posix_relative == "ext-renamed.md"
    assert moved.dest_absolute_path == safe_realpath(str(workspace / "ext-renamed.md"))


def test_真监听_跨目录移动退化成删除加新建(workspace, live):
    """跨目录移动**没有** `moved`（实测退化成 `deleted`+`created`）。

    ⚠️ 这条**不**把"退化成 `deleted`+`created`"钉成断言：那是内核交出来的形状，
    换个文件系统或换个 Windows 版本就可能变。断言的是 2b-2 真正依赖的那条**合同**：

        来源端消失 + 目标端出现，且形状是"一条带两端的 moved"或者"deleted + added"之一。

    ⇒ 事件源**不保证**给出改名对内幕；`(dev, ino)` 配对（2b-2 的 `pending_renames`）
    就是为这条不保证准备的。
    """
    watcher, seen = live
    sub = workspace / "sub"
    sub.mkdir()
    (workspace / "mover.md").write_text("x", encoding="utf-8")
    assert _wait_for(lambda: any(e.posix_relative == "mover.md" for e in seen)), _kinds(seen)
    mark = len(seen)

    os.rename(workspace / "mover.md", sub / "mover.md")
    assert _wait_for(
        lambda: any(e.posix_relative == "sub/mover.md" for e in seen[mark:]), timeout_s=15.0
    ), _kinds(seen[mark:])
    window = seen[mark:]
    moved_pair = [e for e in window if e.kind == KIND_MOVED and e.dest_posix_relative == "sub/mover.md"]
    deleted_source = [e for e in window if e.kind == KIND_DELETED and e.posix_relative == "mover.md"]
    added_target = [e for e in window if e.kind == KIND_ADDED and e.posix_relative == "sub/mover.md"]
    assert moved_pair or (deleted_source and added_target), _kinds(window)
    print(f"[实测] 跨目录移动的形状：{_kinds(window)}")


def test_真监听_新建资产至少来一条added(workspace, live):
    """新建一个真资产：**至少**一条 `added`（实测是 `created` + `modified` 两条，
    同批新建还可能重复——所以只断言"至少"）。"""
    watcher, seen = live
    (workspace / "asset.md").write_text("payload", encoding="utf-8")
    assert _wait_for(
        lambda: any(e.kind == KIND_ADDED and e.posix_relative == "asset.md" for e in seen)
    ), _kinds(seen)


def test_真监听_venv哨兵四格都送得出来(workspace, live):
    """非 venv 命名的目录里那些 `pyvenv.cfg`，事件**必须**到。

    「四格」= `pyvenv.cfg` / `toolkit/pyvenv.cfg` / `my-toolkit/pyvenv.cfg` /
    `env/pyvenv.cfg`。`my-toolkit/` 这种目录正是要覆盖的场景：`rm -rf` 掉它
    再在原目录建真资产，不该继续被忽略——而"删掉"这个动作本身就得先看得见。
    默认集里收尾 `/**` 那条 `**/*venv*/**` 判宽一分，这四格就会在**第二道闸**被静默收走，
    2b-2 那条「哨兵事件 → `register_runtime_ignore_dir`」的 handler 于是**永远不触发**——
    整棵非 venv 命名的 venv 会被当资产入册。

    ⚠️ 末一条同时钉住**接缝在哪**：`my-toolkit/lib/site.py` 这类内容件在 2b-1 这一层
    照旧送得出来——送来之后谁把它挡掉，是 2b-2 handler 注册 runtime ignore 的事。
    """
    watcher, seen = live
    relatives = ("pyvenv.cfg", "toolkit/pyvenv.cfg", "my-toolkit/pyvenv.cfg", "env/pyvenv.cfg")
    for relative in relatives:
        target = workspace.joinpath(*relative.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("home = /usr", encoding="utf-8")
    contents = workspace / "my-toolkit" / "lib" / "site.py"
    contents.parent.mkdir(parents=True, exist_ok=True)
    contents.write_text("payload", encoding="utf-8")
    expected = {*relatives, "my-toolkit/lib/site.py"}
    assert _wait_for(
        lambda: expected <= {e.posix_relative for e in seen if e.kind == KIND_ADDED}
    ), _kinds(seen)


def test_真监听_stop之后线程真的退出(workspace):
    """`stop()` 要**等在飞事件跑完**（先置 `_disposed`，再关 observer 并 `join()`）。

    Why 靠 `join()` 而不是自己攒一个在飞计数：watchdog 是在 emitter 线程里**同步**调
    我们的 handler 的，所以"线程结束了"与"没有在飞事件了"是同一件事——这是那个库给
    我们的免费保证，不必自己再实现一遍。
    """
    seen: list[AssetEvent] = []
    watcher = AssetWatcher(workspace, seen.append)
    watcher.start()
    assert watcher.is_alive() is True
    watcher.stop()
    assert watcher.is_alive() is False
    watcher.stop()  # 幂等
