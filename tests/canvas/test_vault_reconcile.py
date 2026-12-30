"""对账机器：五个相位、两道闸、单飞锁、启动全扫。

这一份盯**算法与相序**；行上那几格身份列与写口的契约在
`test_vault_reconcile_fields.py`。

三处测试环境的前提，先写在最上面：

1. **索引文件自己由恒定的那一支盖住**——★【P7 订正】：索引今天住
   `<workspace>/.stardust/index.sqlite`，盖住它的是 `make_ignore_matcher` 里
   **恒定**并入的内部目录 glob（`**/.stardust/**`）。恒定那一支由
   `test_索引恒定忽略_不被走查收进来` 与
   `test_忽略集_默认加以覆盖` 钉。
2. **真文件 + 真 stat**：相位 2 靠 `(dev_id, inode)` 配对，改名只换路径不换 inode，
   所以"改个名"这套动作在真盘上就能造出 Tier1.5 的场景，不用假 stat。
3. **假 stat 只在需要"盘上造不出来的状态"时用**（`SimpleNamespace` + `_fake_stat`）：
   例如"inode 撞上了但 birthtime 对不上"——真盘上造不出来，只能喂一个。

`_Clock` 是可注入的毫秒钟：它让"这一轮花了多久"与
"哪一刻落的章"都成为可控的量，而不是靠睡。
"""

import os
import sqlite3
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from canvas.vault import (
    ASSET_STATUS_ACTIVE,
    ASSET_STATUS_MISSING,
    VAULT_FILE_NAME,
    EnrollOutcome,
    Vault,
)
from canvas import vault_reconcile as reconcile_module
from canvas.upload_commit import UPLOAD_COMMIT_COPY_TEMP_PREFIX
from canvas.vault_reconcile import (
    DEFAULT_ASSET_IGNORE_PATTERNS,
    MISSING_RATIO_ABORT_THRESHOLD,
    RECONCILE_ABORTED,
    RECONCILE_COMPLETED,
    RECONCILE_REASON_MISSING_RATIO,
    RECONCILE_SKIPPED_LOCKED,
    RECONCILE_SKIPPED_SCALE,
    ReconcileLockStore,
    WalkEntry,
    anti_collision_pass,
    boot_reconcile_async,
    classify,
    detect_sentinel,
    fan_out_reconcile_events,
    gitignore_line_to_glob,
    load_ignore_patterns,
    make_ignore_matcher,
    parse_asset_ignore_file,
    phase0_evict_ignored,
    phase2_tier15_rebind,
    phase3_enroll_orphans,
    phase4_mark_missing_with_candidates,
    phase5_dirty_handling,
    read_workspace_ignore_file,
    run_reconcile,
    run_reconcile_locked,
    walk_workspace,
)

NOW_MS = 1_700_000_000_000

# "身份变了"那种场合用的哨兵（★【P6 订正】，见 `test_相位5_内容没变身份变了就全量刷身份`
# 的注释）：必须落在**身份两列的值域**里（`[0, 2**64)`，即 OS 给的无符号 64 位标识符）。
# `-1` 不行——它是"越 int64 的值被二补数环绕之后"的记号，放进去会被读成它的无符号解释。
IDENTITY_SENTINEL = 1_000_003

# 驱动级测试用的忽略集：**默认集**（见模块 docstring 第 1 条）。★【P7 订正】`vault.json`
# 是**普通用户文件名**，不能塞进忽略集——那会挡住用户真放的同名文件（"多算了"，不是
# 双保险）。本仓自己的几族由 `make_ignore_matcher` 恒定并入，不必在这里列。
DRIVER_IGNORE_PATTERNS = list(DEFAULT_ASSET_IGNORE_PATTERNS)

# 走查级用例用的**空**模式集：本仓自己的几族（画布 / 临时件）与内部目录
# （`.stardust/`）由 `make_ignore_matcher` 恒定并入，不需要在这里再列。
WALK_IGNORE_PATTERNS: list[str] = []


class _Clock:
    """逐次递增的毫秒钟，并记下被问了几次。"""

    def __init__(self, start: int = NOW_MS, step: int = 3) -> None:
        self.value = start
        self.step = step
        self.calls = 0

    def __call__(self) -> int:
        current = self.value
        self.value += self.step
        self.calls += 1
        return current


def _vault(workspace: Path, **kwargs: Any) -> Vault:
    kwargs.setdefault("sleep", lambda _seconds: None)
    kwargs.setdefault("now_ms", lambda: NOW_MS)
    return Vault(workspace, **kwargs)


def _write(workspace: Path, relative: str, body: bytes = b"body") -> Path:
    path = workspace / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    return path


def _enroll(vault: Vault, workspace: Path, relative: str = "a.png", body: bytes = b"body") -> dict[str, Any]:
    path = _write(workspace, relative, body)
    outcome = vault.enroll_asset(str(path))
    assert outcome.kind == "enrolled", outcome
    row = vault.get_by_path(relative)
    assert row is not None
    return row


def _fake_stat(
    *,
    size: int = 10,
    mtime_ms: int = NOW_MS,
    dev: Any = 1,
    inode: Any = 2,
    birthtime_ms: int | None = 1_600_000_000_000,
) -> SimpleNamespace:
    """盘上造不出来的 stat（见模块 docstring 第 3 条）。"""
    return SimpleNamespace(
        st_size=size,
        st_mtime_ns=mtime_ms * 1_000_000,
        st_dev=dev,
        st_ino=inode,
        st_birthtime_ns=0 if birthtime_ms is None else birthtime_ms * 1_000_000,
    )


def _entry(
    relative: str, *, abs_path: str | None = None, stat: Any = None, workspace: Path | None = None
) -> WalkEntry:
    if stat is None:
        assert workspace is not None
        stat = os.stat(workspace / relative)
    return WalkEntry(
        posix_rel=relative,
        abs_path=abs_path if abs_path is not None else str((workspace or Path(".")) / relative),
        stat=stat,
    )


def _events() -> tuple[list[dict[str, Any]], Any]:
    collected: list[dict[str, Any]] = []
    return collected, collected.append


# ── 忽略集：gitignore 行 → glob → 匹配器（`gitignore_line_to_glob` / `make_ignore_matcher`）


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("body", "**/body"),
        ("body/", "**/body/**"),
        ("/body", "body"),
        ("/body/", "body/**"),
        ("/a/b", "a/b"),
        ("", None),
        ("   ", None),
        ("# comment", None),
        ("!keep-me", None),  # 取消忽略那一行整行丢掉，不是减法
        ("/", None),
    ],
)
def test_gitignore_行变换的四条(line: str, expected: str | None):
    """`gitignore_line_to_glob`：空行 / `#` / `!` 丢弃，`/` 定锚、尾 `/` 定目录。"""
    assert gitignore_line_to_glob(line) == expected


def test_忽略文件全文解析_坏行不占位():
    """`parse_asset_ignore_file`：丢弃的行**不留下空串**。"""
    assert parse_asset_ignore_file("a\n\n# c\n!d\nb/\n") == ["**/a", "**/b/**"]


def test_忽略行_只含BOM的那一行当空行_我们也要当空行():
    """只含 BOM 的行按空行丢弃：`U+FEFF` 被抹掉之后就是空行。

    若按 `str.strip()` 的语义处理，会留下一条 `**/\\ufeff`——**一条谁也没要的模式**。
    """
    assert gitignore_line_to_glob("﻿") is None
    assert parse_asset_ignore_file("a\n﻿\n") == ["**/a"]


def test_忽略行_带NEL的那一行不去NEL_我们也不许去():
    """`U+0085` 是名字的一部分，不许剥：`"\\u0085drafts"` 要原样留在模式里。

    若按 `str.strip()` 的语义处理，会剥出一个**更宽**的模式 `**/drafts` → 把用户没要求
    忽略的目录一起忽略掉（少索引文件是不报错的，静默）。
    """
    assert gitignore_line_to_glob("\u0085drafts") == "**/\u0085drafts"
    assert gitignore_line_to_glob("\x1cdrafts") == "**/\x1cdrafts"


def test_忽略文件切行_只认_CRLF_LF(tmp_path: Path):
    """切行只认 `\\r?\\n`：`U+0085` 那类分隔符**不**切行。

    若按 `splitlines()` 的语义处理，会把 `"a\\u0085b"` 切成两半 → 两条模式（一条都不该有）。
    """
    assert parse_asset_ignore_file("a\u0085b") == ["**/a\u0085b"]
    assert parse_asset_ignore_file("a\r\nb") == ["**/a", "**/b"]


def test_匹配器_通配与目录自匹配():
    """`make_ignore_matcher` + `**` 的三处语义（走查那一组用例要用）。"""
    is_ignored = make_ignore_matcher(
        ["**/node_modules/**", "**/*venv*/**", "**/*~", "**/*.log"]
    )
    assert is_ignored("node_modules")
    assert is_ignored("node_modules/pkg/index.js")
    assert is_ignored("a/b/node_modules/pkg/index.js")
    assert is_ignored(".venv/lib/x.py")
    assert is_ignored("my-ui-venv/lib/x.py")
    assert is_ignored("a/b~")
    assert is_ignored("deep/nested/x.log")
    # 不吃亏的那两侧：同后缀但不同的东西不该被误伤
    assert not is_ignored("blog")
    assert not is_ignored("a/nodes_modules/x.js")
    assert not is_ignored("src/main.py")


def test_忽略集_收尾双星那一格与真picomatch同判():
    """收尾 `/**` 的「零层」**只在前一段不以 `*` 收尾时**才成立。

    期望值固化在断言里（不现算）。规则：收尾 `**` 的"零层"分支要求前一段的
    **最后一个 token 不是 `*`**。三种收尾形态：`*venv*` / `x*` / `*` 收尾
    ⇒ 那一段必须是**目录**；字面量 / `?` / `*x` 收尾 ⇒ 零层也算命中。
    """
    is_ignored = make_ignore_matcher(DEFAULT_ASSET_IGNORE_PATTERNS)
    # ① 前一段以 `*` 收尾：文件自己的名字不算数，四格都该放行
    for path in ("pyvenv.cfg", "toolkit/pyvenv.cfg", "my-toolkit/pyvenv.cfg", "env/pyvenv.cfg"):
        assert is_ignored(path) is False, path
    assert is_ignored("notes/my-venv.txt") is False
    assert is_ignored("venv-report.md") is False
    # ② 真该命中的那一侧不能松：那个段真当目录用时，整棵照旧盖住
    assert is_ignored(".venv/lib/site.py") is True
    assert is_ignored("venv/pyvenv.cfg") is True
    assert is_ignored("python-venv/pyvenv.cfg") is True
    assert is_ignored("my-ui-venv/lib/x.py") is True
    # ③ 前一段是字面量 ⇒ 零层照旧命中（这一格本就该命中，防"改过头"）
    assert is_ignored("node_modules") is True
    assert is_ignored("x.egg-info") is True  # 段尾是字面量 ⇒ 零层命中
    # ④ 段尾挂通配、但不带收尾 `/**` 的那一族不受影响（本仓三族与 `**/*.watermark-tmp.*`）
    assert is_ignored("x.tmp-abc123") is True
    assert is_ignored("canvas.json") is True
    assert is_ignored("notes/canvas.jsonx") is False
    assert is_ignored("x.tmp") is False
    assert is_ignored("a.mp4.watermark-tmp.mp4") is True
    assert is_ignored("blog") is False


def test_匹配器_连续双星折成一个():
    """连续 `**` 先折成一个：收尾那一格要问"**前一段**怎么收尾"，而前一段自己也可能是个 `**`
    ——不折的话那一格根本没有对得上的判读。形状本身可能从用户写的覆盖文件 `asset-ignore`
    里来（`gitignore_line_to_glob` 会把 `x/` 这类行做成 `**/x/**`，用户写一行 `**/` 就是
    `**/**`），所以不是纸上推演。下面每格是期望判词。
    """
    for pattern, hits, misses in (
        ("**/**", ("a", "a/b", "a/b/c"), ()),
        ("a/**/**", ("a", "a/b"), ("x",)),
        ("**/**/x", ("x", "a/x"), ("a", "a/b")),
    ):
        is_ignored = make_ignore_matcher([pattern])
        for path in hits:
            assert is_ignored(path) is True, f"{pattern} 该命中 {path}"
        for path in misses:
            assert is_ignored(path) is False, f"{pattern} 不该命中 {path}"


def test_匹配器_花括号语法按字面且留日志(caplog: pytest.LogCaptureFixture):
    """`{}`/`[]` 语法**按字面**参与匹配 + 一条 warn（不静默变成更宽的模式）。"""
    with caplog.at_level("WARNING"):
        is_ignored = make_ignore_matcher(["**/a{b}"])
    assert "brace/bracket syntax" in caplog.text
    assert not is_ignored("ab")  # 没有静默变成一条更宽的模式
    assert is_ignored("a{b}")  # 按字面：字面串本身**是**命中的


def test_工作区覆盖文件_读得到与读不到(tmp_path: Path):
    """`read_workspace_ignore_file`：没有文件 = 没配过（不是错误）；有文件就解析。

    只认 `.stardust/asset-ignore`；其它目录的覆盖文件不参与读取。
    """
    assert read_workspace_ignore_file(tmp_path) == []
    ignore_file = tmp_path / ".stardust" / "asset-ignore"
    ignore_file.parent.mkdir(parents=True, exist_ok=True)
    ignore_file.write_text("drafts/\n# note\n!keep\n", encoding="utf-8")
    assert read_workspace_ignore_file(tmp_path) == ["**/drafts/**"]

    # 其它目录的覆盖文件不算配置源：与 `.stardust` 并存时不读它。
    (tmp_path / ".old-internal").mkdir()
    (tmp_path / ".old-internal" / "asset-ignore").write_text("old/\n", encoding="utf-8")
    assert read_workspace_ignore_file(tmp_path) == ["**/drafts/**"]

    # 只有其它目录 ⇒ 没有配置源（按普通目录对待，不拒绝）。
    other_only = tmp_path / "other-only"
    (other_only / ".old-internal").mkdir(parents=True)
    (other_only / ".old-internal" / "asset-ignore").write_text("old/\n", encoding="utf-8")
    assert read_workspace_ignore_file(other_only) == []


def test_忽略集_默认加以覆盖(tmp_path: Path):
    """`load_ignore_patterns`：默认集在前、工作区覆盖在后（并集，没有减法）。"""
    ignore_file = tmp_path / ".stardust" / "asset-ignore"
    ignore_file.parent.mkdir(parents=True, exist_ok=True)
    ignore_file.write_text("drafts\n", encoding="utf-8")
    patterns = load_ignore_patterns(tmp_path)
    assert patterns[: len(DEFAULT_ASSET_IGNORE_PATTERNS)] == list(DEFAULT_ASSET_IGNORE_PATTERNS)
    assert patterns[-1] == "**/drafts"
    # ★【P7 订正】默认集共 56 条，没有任何一条覆盖本仓的索引文件——索引住在内部目录里，
    # 靠**恒定**那一支（`**/.stardust/**`）盖住，默认集那 56 条一条都不认识它。
    assert len(DEFAULT_ASSET_IGNORE_PATTERNS) == 56
    assert not any(VAULT_FILE_NAME in pattern for pattern in DEFAULT_ASSET_IGNORE_PATTERNS)
    matcher = make_ignore_matcher(DEFAULT_ASSET_IGNORE_PATTERNS)
    assert matcher(".stardust/index.sqlite")
    assert matcher("nested/.stardust/index.sqlite")  # 深一层也拦（`**/.stardust/**` 的零层语义）
    # 其它内部目录按普通目录对待，不参与恒定排除。
    assert not matcher(".old-internal/index.sqlite")
    assert not matcher("nested/.old-internal/index.sqlite")
    # `vault.json` 是**普通用户文件名**——不在忽略集里。它换文件途中的那个临时名例外：
    # `.tmp-` 是**临时件族**的记号，那一族仍由 `ATOMIC_RENAME_TEMP_GLOBS` 覆盖。
    assert not matcher(VAULT_FILE_NAME)
    assert not matcher(f"nested/{VAULT_FILE_NAME}")
    assert matcher(f".{VAULT_FILE_NAME}.tmp-0f6a1c9e")
    # ⚠️ 临时名那条的尾巴是 `[^/]*`（glob 的 `*` 语义：不吃 `/`、但吃点），所以
    # 尾巴上再挂后缀**也算命中**——这是已知的轻微过宽，不另设判据。
    assert matcher(f".{VAULT_FILE_NAME}.tmp-0f6a1c9e.bak")


# ── 哨兵（`detect_sentinel`）────────────────────────────────────


def test_哨兵_pyvenv_cfg_是文件(tmp_path: Path):
    """`detect_sentinel`：`pyvenv.cfg` 是**普通文件**才算。"""
    _write(tmp_path, "env/pyvenv.cfg", b"home = /usr")
    assert detect_sentinel(tmp_path / "env") == "python-venv"


def test_哨兵_pyvenv_cfg_是目录时不算(tmp_path: Path):
    """只认普通文件——同名的目录不是哨兵（继续往下问 conda 那一格）。"""
    (tmp_path / "env" / "pyvenv.cfg").mkdir(parents=True)
    assert detect_sentinel(tmp_path / "env") is None


def test_哨兵_conda_meta_是目录(tmp_path: Path):
    """`detect_sentinel` 的第二段：`conda-meta` 是**目录**才算。"""
    (tmp_path / "env" / "conda-meta").mkdir(parents=True)
    assert detect_sentinel(tmp_path / "env") == "conda-env"


def test_哨兵_先命中先回(tmp_path: Path):
    """顺序固定：先 pyvenv 后 conda——两个都在时报 python-venv。"""
    _write(tmp_path, "env/pyvenv.cfg", b"home = /usr")
    (tmp_path / "env" / "conda-meta").mkdir(parents=True)
    assert detect_sentinel(tmp_path / "env") == "python-venv"


def test_哨兵_没有哨兵回_none(tmp_path: Path):
    (tmp_path / "env").mkdir()
    assert detect_sentinel(tmp_path / "env") is None


def test_哨兵_探测失败走_on_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """`ENOENT` 之外的一律走 `on_error(reason, code, dir)`——PermissionError 就是这一支。"""
    calls: list[tuple[str, Any, str]] = []

    def _boom(path: Any, *args: Any, **kwargs: Any) -> Any:
        raise PermissionError(13, "denied", str(path))

    monkeypatch.setattr(reconcile_module.os, "stat", _boom)
    assert detect_sentinel(tmp_path, lambda *parts: calls.append(parts)) is None
    # 两段各自报一次（第一段失败**不**短路第二段——两段各自独立兜异常）
    assert calls == [
        ("pyvenv-stat", "EACCES", str(tmp_path)),
        ("conda-stat", "EACCES", str(tmp_path)),
    ]


# ── 走查（`walk_workspace`）────────────────────────────────────


def test_走查_文件进目录不进(tmp_path: Path):
    """`walk_workspace`：只有普通文件进 entries，路径是工作区相对的 POSIX。"""
    _write(tmp_path, "a.png")
    _write(tmp_path, "sub/b.png")
    entries, truncated = walk_workspace(tmp_path, lambda _rel: False)
    assert truncated is False
    assert sorted(entry.posix_rel for entry in entries) == ["a.png", "sub/b.png"]
    assert all(Path(entry.abs_path).is_absolute() for entry in entries)


def test_走查_忽略集在符号链接判定之前(tmp_path: Path):
    """第 1 条规则：被忽略的子树**根本不进哨兵检查**，也不进 entries。"""
    _write(tmp_path, "node_modules/pkg/index.js")
    _write(tmp_path, "keep.png")
    entries, _ = walk_workspace(tmp_path, make_ignore_matcher(["**/node_modules/**"]))
    assert [entry.posix_rel for entry in entries] == ["keep.png"]


def test_走查_符号链接跳过(tmp_path: Path):
    """第 2 条规则：符号链接一律跳过（不跟、不入册）。Windows 上造链接要权限，没有就跳过这条。"""
    _write(tmp_path, "real.png")
    try:
        os.symlink(tmp_path / "real.png", tmp_path / "link.png")
        os.symlink(tmp_path, tmp_path / "loop")
    except OSError:  # pragma: no cover —— 平台不给权限
        pytest.skip("这个平台不允许测试里建符号链接")
    entries, _ = walk_workspace(tmp_path, lambda _rel: False)
    assert [entry.posix_rel for entry in entries] == ["real.png"]


def test_走查_哨兵子树整棵跳过(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    """第 3 条规则：命中哨兵是**整棵子树**跳过（不是只跳这一层），并留一条 warn。"""
    _write(tmp_path, "env/pyvenv.cfg", b"home = /usr")
    _write(tmp_path, "env/lib/a.py")
    _write(tmp_path, "keep.png")
    with caplog.at_level("WARNING"):
        entries, _ = walk_workspace(tmp_path, lambda _rel: False)
    assert [entry.posix_rel for entry in entries] == ["keep.png"]
    assert "sentinel (python-venv)" in caplog.text


def test_走查_收尾双星判宽了会把该看见的丢掉(tmp_path: Path):
    """`_glob_to_regex` 走查也在用——判宽了文件就**不入册**。

    盘上每一格的判词：

    | 盘上 | 判词 | 为什么 |
    |---|---|---|
    | `pyvenv.cfg`（根） | 不忽略 | 走查对**根**不查哨兵，它就是个普通文件 |
    | `notes/my-venv.txt` | 不忽略 | `notes/` 里没有 venv 段 ⇒ 文件名里的 venv 不算数 |
    | `notes/plain.md` | 不忽略 | 对照组 |
    | `x.egg-info`（**文件**） | 忽略 | 段尾是字面量 ⇒ 收尾 `/**` 的零层**算**命中 |
    | `.venv/lib/site.py` | 忽略 | 目录段含 venv |
    | `toolkit/pyvenv.cfg` / `toolkit/lib/site.py` | 走查第 3 条 | 哨兵整棵跳过（与忽略集无关） |

    ⇒ 该入册的就是**三条**（前三行里那三条）。判宽的那一版只看得见 `notes/plain.md`。
    """
    _write(tmp_path, "pyvenv.cfg", b"home = /usr")
    _write(tmp_path, "notes/my-venv.txt")
    _write(tmp_path, "notes/plain.md")
    _write(tmp_path, "x.egg-info")
    _write(tmp_path, ".venv/lib/site.py")
    _write(tmp_path, "toolkit/pyvenv.cfg", b"home = /usr")
    _write(tmp_path, "toolkit/lib/site.py")
    entries, truncated = walk_workspace(tmp_path, make_ignore_matcher(DEFAULT_ASSET_IGNORE_PATTERNS))
    assert truncated is False
    assert sorted(entry.posix_rel for entry in entries) == [
        "notes/my-venv.txt",
        "notes/plain.md",
        "pyvenv.cfg",
    ]


def test_走查_预算截断(tmp_path: Path):
    """第 5 条规则：entries 数量达到 `file_budget` 就地截断。"""
    for index in range(3):
        _write(tmp_path, f"f{index}.png")
    entries, truncated = walk_workspace(tmp_path, lambda _rel: False, 2)
    assert truncated is True
    assert len(entries) == 2


def test_走查_readdir失败_warn后继续(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    """目录读失败 → warn + 这一层不走（**不抛**）：一次走查的价值就是尽量多看见。"""
    _write(tmp_path, "bad/x.png")
    _write(tmp_path, "good.png")
    real_scandir = os.scandir

    def _scandir(path: Any) -> Any:
        if str(path).endswith("bad"):
            raise PermissionError(13, "denied", str(path))
        return real_scandir(path)

    monkeypatch.setattr(reconcile_module.os, "scandir", _scandir)
    with caplog.at_level("WARNING"):
        entries, truncated = walk_workspace(tmp_path, lambda _rel: False)
    assert truncated is False
    assert [entry.posix_rel for entry in entries] == ["good.png"]
    assert "readdir failed" in caplog.text


# ── 归类（`classify`）────────────────────────


def test_归类_四种桶(tmp_path: Path):
    """四桶判据逐条：盘上有/库里有 的四种组合。"""
    vault = _vault(tmp_path)
    unchanged = _enroll(vault, tmp_path, "same.png", b"same")
    _write(tmp_path, "orphan.png")
    entries = [
        _entry("same.png", workspace=tmp_path),
        _entry("orphan.png", workspace=tmp_path),
    ]
    buckets = classify(entries, vault.list_all())
    assert [row["path"] for row in buckets["unchanged"]] == ["same.png"]
    assert buckets["unchanged"][0]["id"] == unchanged["id"]
    assert [entry.posix_rel for entry in buckets["orphan"]] == ["orphan.png"]
    assert buckets["dirty"] == []
    assert buckets["missing"] == []


def test_归类_size_变了算脏(tmp_path: Path):
    """size 变了算脏（行里的对应字段是 `fileSize`）。"""
    vault = _vault(tmp_path)
    _enroll(vault, tmp_path, "a.png", b"before")
    _write(tmp_path, "a.png", b"after-longer")
    buckets = classify([_entry("a.png", workspace=tmp_path)], vault.list_all())
    assert len(buckets["dirty"]) == 1
    assert buckets["dirty"][0]["entry"].posix_rel == "a.png"


def test_归类_mtime_变了算脏_比的是取整毫秒(tmp_path: Path):
    """mtime 变了算脏，比的是取整毫秒——行里存的就是取整值。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png")
    path = tmp_path / "a.png"
    os.utime(path, ns=((row["mtime_ms"] + 5) * 1_000_000, (row["mtime_ms"] + 5) * 1_000_000))
    buckets = classify([_entry("a.png", workspace=tmp_path)], vault.list_all())
    assert len(buckets["dirty"]) == 1


def test_归类_inode_变了算脏(tmp_path: Path):
    """指纹判定：两边都有且不同 → 脏。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png")
    fake_row = dict(row, dev_id=row["dev_id"] + 1)
    buckets = classify([_entry("a.png", workspace=tmp_path)], [fake_row])
    assert len(buckets["dirty"]) == 1


def test_归类_缺指纹的行不因缺信息被判脏(tmp_path: Path):
    """没有指纹 = 缺信息，不是变了。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png")
    fake_row = dict(row, dev_id=None, inode=None)
    buckets = classify([_entry("a.png", workspace=tmp_path)], [fake_row])
    assert [kept["path"] for kept in buckets["unchanged"]] == ["a.png"]


def test_归类_status_missing_的行即使文件在也是脏(tmp_path: Path):
    """状态本身就够判脏：`missing` 的行即使文件在也算脏。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png")
    fake_row = dict(row, status="missing")
    buckets = classify([_entry("a.png", workspace=tmp_path)], [fake_row])
    assert len(buckets["dirty"]) == 1


def test_归类_库里有盘上没有进_missing_桶(tmp_path: Path):
    """没被走查看见 → `missing`。"""
    vault = _vault(tmp_path)
    _enroll(vault, tmp_path, "a.png")
    buckets = classify([], vault.list_all())
    assert [row["path"] for row in buckets["missing"]] == ["a.png"]


# ── 反碰撞（`anti_collision_pass`）─────────────


def test_反碰撞_两边都有_birthtime_就比_birthtime():
    """第一级：两边 birthtime 都非空 → 只比它（size/mtime 不参与）。"""
    missing = {"birthtime_ms": 1_600_000_000_000, "fileSize": 1, "mtime_ms": 1}
    matching = _entry("a.png", stat=_fake_stat(size=999, mtime_ms=42, birthtime_ms=1_600_000_000_000))
    other = _entry("b.png", stat=_fake_stat(size=1, mtime_ms=1, birthtime_ms=1_600_000_000_001))
    assert anti_collision_pass(missing, matching) is True
    assert anti_collision_pass(missing, other) is False


def test_反碰撞_缺一边就退回_size_mtime_双判():
    """缺一边 → 退回 `size` + `mtime` 双判。"""
    missing = {"birthtime_ms": None, "fileSize": 10, "mtime_ms": NOW_MS}
    same = _entry("a.png", stat=_fake_stat(size=10, mtime_ms=NOW_MS, birthtime_ms=None))
    different = _entry("b.png", stat=_fake_stat(size=11, mtime_ms=NOW_MS, birthtime_ms=None))
    assert anti_collision_pass(missing, same) is True
    assert anti_collision_pass(missing, different) is False
    # 反向也成立：行上有 birthtime、盘上没有 → 同样退回双判
    assert anti_collision_pass(
        {"birthtime_ms": 123, "fileSize": 10, "mtime_ms": NOW_MS},
        _entry("c.png", stat=_fake_stat(size=10, mtime_ms=NOW_MS, birthtime_ms=None)),
    ) is True


# ── 相位 0（`phase0_evict_ignored`）─────────────


def test_相位0_被忽略集盖住的行软删并记事件(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    """软删（不是硬删）+ 一条 `removed` 事件 + 那一句 warn（早先的构建索引进来的）。"""
    vault = _vault(tmp_path)
    _enroll(vault, tmp_path, "node_modules/pkg/index.js")
    kept_row = _enroll(vault, tmp_path, "keep.png")
    events, emit = _events()
    clock = _Clock()
    is_ignored = make_ignore_matcher(["**/node_modules/**"])
    with caplog.at_level("WARNING"):
        kept, evicted = phase0_evict_ignored(vault.list_all(), vault, is_ignored, emit, clock)
    assert evicted == 1
    assert [row["path"] for row in kept] == ["keep.png"]
    assert kept_row["path"] == "keep.png"
    assert vault.get_by_path("node_modules/pkg/index.js") is None  # 按路径查：看不见了
    gone = vault.get_by_path_unfiltered("node_modules/pkg/index.js")
    assert gone is not None and gone["soft_deleted_at"] is not None
    assert events == [
        {
            "type": "removed",
            "id": gone["id"],
            "path": "node_modules/pkg/index.js",
        }
    ]
    assert "evicted 1 row(s) now covered by the ignore set" in caplog.text


def test_相位0_没有命中就不动库也不发事件(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    vault = _vault(tmp_path)
    _enroll(vault, tmp_path, "keep.png")
    events, emit = _events()
    with caplog.at_level("WARNING"):
        kept, evicted = phase0_evict_ignored(
            vault.list_all(), vault, lambda _rel: False, emit, _Clock()
        )
    assert evicted == 0
    assert [row["path"] for row in kept] == ["keep.png"]
    assert events == []
    assert "evicted" not in caplog.text


# ── 相位 2（`phase2_tier15_rebind`）────────────


def test_相位2_改名之后按_dev_inode_重绑(tmp_path: Path):
    """真盘上的 Tier1.5：改名只换路径不换 inode → 那一行被重绑到新路径上。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png", b"payload")
    os.replace(tmp_path / "a.png", tmp_path / "b.png")

    entries, _ = walk_workspace(tmp_path, make_ignore_matcher(WALK_IGNORE_PATTERNS))
    buckets = classify(entries, vault.list_all())
    assert [entry.posix_rel for entry in buckets["orphan"]] == ["b.png"]
    assert [missing["path"] for missing in buckets["missing"]] == ["a.png"]

    events, emit = _events()
    result = phase2_tier15_rebind(buckets, vault, emit, _Clock())
    assert result["rebound"] == 1
    assert result["remaining_orphans"] == []
    assert result["remaining_missing"] == []
    rebound = vault.get(row["id"])
    assert rebound is not None
    assert rebound["path"] == "b.png"
    assert rebound["status"] == ASSET_STATUS_ACTIVE
    assert rebound["inode"] == row["inode"]
    assert rebound["quick_hash"] == row["quick_hash"]
    assert [event["type"] for event in events] == ["renamed"]
    assert events[0]["row"]["path"] == "b.png"  # 发的是**库里刷新后**的那一行
    assert vault.get_by_path("b.png") is not None


def test_相位2_反碰撞不过就不重绑(tmp_path: Path):
    """反碰撞挡下的那一支：inode 撞上但 birthtime 对不上 → 留在 missing 里。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png", b"payload")
    buckets = {
        "orphan": [
            _entry(
                "b.png",
                stat=_fake_stat(
                    size=row["fileSize"],
                    mtime_ms=row["mtime_ms"],
                    dev=row["dev_id"],
                    inode=row["inode"],
                    birthtime_ms=(row["birthtime_ms"] or 0) + 1,
                ),
            )
        ],
        "missing": [row],
    }
    events, emit = _events()
    result = phase2_tier15_rebind(buckets, vault, emit, _Clock())
    assert result["rebound"] == 0
    assert result["remaining_missing"] == [row]
    assert [entry.posix_rel for entry in result["remaining_orphans"]] == ["b.png"]
    assert events == []


def test_相位2_没有指纹的_missing_不进表(tmp_path: Path):
    """没有指纹（`dev_id` / `inode` 缺一）→ 直接留 missing。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png")
    fake_missing = dict(row, dev_id=None)
    buckets = {"orphan": [], "missing": [fake_missing]}
    result = phase2_tier15_rebind(buckets, vault, lambda _event: None, _Clock())
    assert result["remaining_missing"] == [fake_missing]


def test_相位2_同_inode_的孤儿只留第一个进表(tmp_path: Path):
    """同一个 `(dev, inode)` 只留**第一个**孤儿，一个 missing 只会绑到它身上。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png", b"payload")
    # 两个**真**文件（`_quick_hash` 要读得到盘上的东西），stat 用假的：盘上造不出"同 inode 的两个路径"
    _write(tmp_path, "x.png", b"x")
    _write(tmp_path, "y.png", b"y")
    stat = _fake_stat(
        size=row["fileSize"],
        mtime_ms=row["mtime_ms"],
        dev=row["dev_id"],
        inode=row["inode"],
        birthtime_ms=row["birthtime_ms"],
    )
    first = _entry("x.png", workspace=tmp_path, stat=stat)
    second = _entry("y.png", workspace=tmp_path, stat=stat)
    buckets = {"orphan": [first, second], "missing": [row]}
    result = phase2_tier15_rebind(buckets, vault, lambda _event: None, _Clock())
    assert result["rebound"] == 1
    assert vault.get(row["id"])["path"] == "x.png"
    assert [entry.posix_rel for entry in result["remaining_orphans"]] == ["y.png"]


def test_相位2_两条missing同_inode_会撞路径_UNIQUE_抛(tmp_path: Path):
    """⚠️ **未加防护**的角落（不"顺手修"）：孤儿认领之后不删键，所以第二条同
    `(dev, inode)` 的 missing 会挑中**同一个**孤儿、往同一个路径上写——撞的是
    `assets.path` 的 UNIQUE 约束，抛 `sqlite3.IntegrityError`
    （`UNIQUE constraint failed: assets.path`）。

    判据（这一轮对账带着异常收场）不变。真出现需要的是"认领即出表"，那要新增行为；
    这里只登记该行为，不擅自修。

    造这个场景要**同一个 inode 的两个真行**，所以用硬链接：两条行共享 inode，
    一条被删、另一条改名成孤儿，于是"两个 missing 抢一个孤儿"就成立了。
    """
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "src.png", b"payload")
    try:
        os.link(tmp_path / "src.png", tmp_path / "h.png")
    except OSError:  # pragma: no cover —— 平台/文件系统不支持硬链接
        pytest.skip("这个平台不支持测试里的硬链接")
    twin = _enroll(vault, tmp_path, "h.png", b"payload")
    assert (row["dev_id"], row["inode"]) == (twin["dev_id"], twin["inode"])
    os.remove(tmp_path / "h.png")  # 第一条行变 missing
    os.replace(tmp_path / "src.png", tmp_path / "moved.png")  # 第二条行变 missing，同时造出孤儿

    entries, _ = walk_workspace(tmp_path, make_ignore_matcher(WALK_IGNORE_PATTERNS))
    rows = [row_now for row_now in vault.list_all() if row_now["path"] in ("src.png", "h.png")]
    buckets = classify(entries, rows)
    assert [missing["path"] for missing in buckets["missing"]] == ["h.png", "src.png"]
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE constraint failed"):
        phase2_tier15_rebind(buckets, vault, lambda _event: None, _Clock())


def test_相位2_算不出哈希就跳过重绑(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """`_quick_hash` 抛了 → warn + 留在 missing，不抛出去。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png", b"payload")
    os.replace(tmp_path / "a.png", tmp_path / "b.png")
    entries, _ = walk_workspace(tmp_path, make_ignore_matcher(WALK_IGNORE_PATTERNS))
    buckets = classify(entries, vault.list_all())

    def _boom(_path: Any) -> str:
        raise OSError("boom")

    monkeypatch.setattr(reconcile_module, "_quick_hash", _boom)
    result = phase2_tier15_rebind(buckets, vault, lambda _event: None, _Clock())
    assert result["rebound"] == 0
    assert [missing["path"] for missing in result["remaining_missing"]] == ["a.png"]
    assert vault.get(row["id"])["path"] == "a.png"


# ── 相位 3（`phase3_enroll_orphans`）────────────


def test_相位3_孤儿经入册写口落库并发事件(tmp_path: Path):
    """★ 入册走的是**已有的** `Vault.enroll_asset`（拒绝契约也在它里面）。"""
    vault = _vault(tmp_path)
    _write(tmp_path, "new.png", b"payload")
    entries, _ = walk_workspace(tmp_path, make_ignore_matcher(WALK_IGNORE_PATTERNS))
    assert [entry.posix_rel for entry in entries] == ["new.png"]
    events, emit = _events()
    enrolled = phase3_enroll_orphans(entries, tmp_path, vault, emit)
    assert enrolled == 1
    row = vault.get_by_path("new.png")
    assert row is not None
    assert row["status"] == ASSET_STATUS_ACTIVE
    assert row["fileSize"] == len(b"payload")
    assert row["quick_hash"] and row["mime_type"]
    assert [event["type"] for event in events] == ["created"]
    assert events[0]["row"]["path"] == "new.png"


def test_相位3_入册被拒就跳过这一个_其余照走(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    """拒绝 → warn + continue：一个入册失败不挡其余。"""
    vault = _vault(tmp_path)
    _write(tmp_path, "bad.png")
    _write(tmp_path, "good.png")
    entries, _ = walk_workspace(tmp_path, make_ignore_matcher(WALK_IGNORE_PATTERNS))
    real = vault.enroll_asset

    def _maybe_reject(abs_path: Any, **kwargs: Any) -> EnrollOutcome:
        if str(abs_path).endswith("bad.png"):
            return EnrollOutcome.rejected("hash-failed")
        return real(abs_path, **kwargs)

    monkeypatch.setattr(vault, "enroll_asset", _maybe_reject)
    events, emit = _events()
    with caplog.at_level("WARNING"):
        enrolled = phase3_enroll_orphans(entries, tmp_path, vault, emit)
    assert enrolled == 1
    assert vault.get_by_path("bad.png") is None
    assert vault.get_by_path("good.png") is not None
    assert "orphan enroll rejected for bad.png: hash-failed" in caplog.text
    assert [event["row"]["path"] for event in events] == ["good.png"]


# ── 相位 4（`phase4_mark_missing_with_candidates`）──


def test_相位4_翻missing并挂上候选(tmp_path: Path):
    """同 `(quick_hash, size)` 的另一条 active 行当候选。"""
    vault = _vault(tmp_path)
    gone = _enroll(vault, tmp_path, "a.png", b"same-bytes")
    twin = _enroll(vault, tmp_path, "twin.png", b"same-bytes")
    (tmp_path / "a.png").unlink()
    events, emit = _events()
    result = phase4_mark_missing_with_candidates([vault.get(gone["id"])], vault, emit, _Clock())
    assert result == {"marked": 1, "candidatesSet": 1}
    refreshed = vault.get(gone["id"])
    assert refreshed["status"] == ASSET_STATUS_MISSING
    assert refreshed["candidate_asset_id"] == twin["id"]
    assert refreshed["candidate_path"] == "twin.png"
    assert [event["type"] for event in events] == ["status-changed"]
    assert events[0]["status"] == ASSET_STATUS_MISSING


def test_相位4_已经没有候选可挂就摘掉旧的(tmp_path: Path):
    """已有候选但找不到新的 → 摘掉旧的（`candidate_asset_id` / `candidate_path` 清空）。"""
    vault = _vault(tmp_path)
    gone = _enroll(vault, tmp_path, "a.png", b"unique-bytes")
    twin = _enroll(vault, tmp_path, "twin.png", b"unique-bytes")
    vault.set_candidate(gone["id"], twin["id"], "twin.png", NOW_MS)
    vault.mark_missing(twin["id"], NOW_MS)  # 候选自己不再是 active → findHashSizeMatch 不再认它
    (tmp_path / "a.png").unlink()
    result = phase4_mark_missing_with_candidates([vault.get(gone["id"])], vault, lambda _event: None, _Clock())
    assert result == {"marked": 1, "candidatesSet": 0}  # 翻一次状态，但找不到候选
    refreshed = vault.get(gone["id"])
    assert refreshed["status"] == ASSET_STATUS_MISSING
    assert refreshed["candidate_asset_id"] is None
    assert refreshed["candidate_path"] is None


def test_相位4_没有哈希的只发状态事件(tmp_path: Path):
    """没有哈希的行不找候选，只发状态事件。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png")
    stripped = dict(row, quick_hash=None, status="missing")
    events, emit = _events()
    result = phase4_mark_missing_with_candidates([stripped], vault, emit, _Clock())
    assert result == {"marked": 0, "candidatesSet": 0}
    assert [event["type"] for event in events] == ["status-changed"]


# ── 相位 5（`phase5_dirty_handling`）───────────


def test_相位5_内容没变身份变了就全量刷身份(tmp_path: Path):
    """同哈希 + `(dev,inode)` 变了 → `mark_active` 全量支（name/quick/mime 原样写回，身份换新）。

    `mtime_ms` 是 `INTEGER NOT NULL` ⇒ 轻路径的 `SET mtime_ms = ?` 绑 NULL 会被**引擎**
    拦下；所以 `mtimeMs` 那一格必须按库的规矩补上。
    """
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png", b"payload")
    # ★【P6 订正】哨兵从 `-1` 换成 `IDENTITY_SENTINEL`：身份两列的值域是
    # **OS 给的无符号 64 位**（`os.stat().st_dev` / `st_ino`），而
    # `src/canvas/vault_store/repo.py` 的 `_identity_value_to_column` 在越 int64 时
    # 按**二补数环绕**落库、读回时转回原值（本机 `D:` 卷
    # `st_dev = 14305908622088735039` 装不进 SQLite 的 int64）⇒ **负数落进那一列的
    # "已被环绕"半边**，读回来是它的无符号解释（`-1 → 18446744073709551615`）。
    # 本条要的是"身份变了"这个**形状**，不是 `-1` 这个值 ⇒ 换一个不越界的哨兵，
    # 断言一个都不松（下面两句照旧断"身份被刷回真值"）。
    vault.mark_active(
        row["id"],
        {
            "path": "a.png",
            "size": row["fileSize"],
            "mtimeMs": row["mtime_ms"],
            "devId": IDENTITY_SENTINEL,
            "inode": IDENTITY_SENTINEL,
        },
        NOW_MS,
    )
    assert vault.get(row["id"])["inode"] == IDENTITY_SENTINEL
    entries, _ = walk_workspace(tmp_path, make_ignore_matcher(WALK_IGNORE_PATTERNS))
    buckets = classify(entries, vault.list_all())
    assert len(buckets["dirty"]) == 1
    events, emit = _events()
    result = phase5_dirty_handling(buckets["dirty"], vault, emit, _Clock())
    assert result == {"changed": 0, "touched": 1}
    refreshed = vault.get(row["id"])
    assert refreshed["inode"] == row["inode"]
    assert refreshed["dev_id"] == row["dev_id"]
    assert refreshed["quick_hash"] == row["quick_hash"]
    assert refreshed["name"] == row["name"]
    assert refreshed["mime_type"] == row["mime_type"]
    assert [event["type"] for event in events] == ["updated"]


def test_相位5_内容没变身份也没变就只刷_size_mtime(tmp_path: Path):
    """哈希与身份都没变，只把 size + mtime 拨到新值。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png", b"payload")
    path = tmp_path / "a.png"
    bumped_ms = row["mtime_ms"] + 7
    os.utime(path, ns=(bumped_ms * 1_000_000, bumped_ms * 1_000_000))
    buckets = classify([_entry("a.png", workspace=tmp_path)], vault.list_all())
    assert len(buckets["dirty"]) == 1
    result = phase5_dirty_handling(buckets["dirty"], vault, lambda _event: None, _Clock())
    assert result == {"changed": 0, "touched": 1}
    refreshed = vault.get(row["id"])
    assert refreshed["mtime_ms"] == bumped_ms
    assert refreshed["inode"] == row["inode"]
    assert refreshed["quick_hash"] == row["quick_hash"]


def test_相位5_内容变了就刷指纹三格(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    """size + mtime + **新哈希** 三格同刷。

    ★ P-304 e1 裁定③：自愈必须有日志（watcher 先扫到 size=0 的产物，下一轮在这里修）。
    """
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png", b"payload")
    _write(tmp_path, "a.png", b"payload-changed")
    buckets = classify([_entry("a.png", workspace=tmp_path)], vault.list_all())
    with caplog.at_level("INFO"):
        result = phase5_dirty_handling(buckets["dirty"], vault, lambda _event: None, _Clock())
    assert result == {"changed": 1, "touched": 0}
    refreshed = vault.get(row["id"])
    assert refreshed["quick_hash"] != row["quick_hash"]
    assert refreshed["fileSize"] == len(b"payload-changed")
    assert refreshed["mtime_ms"] == _entry("a.png", workspace=tmp_path).stat.st_mtime_ns // 1_000_000
    # 自愈可见：路径、分支、旧→新 size 都在（不许静默修）。
    assert "[reconcile] dirty healed" in caplog.text
    assert "branch=fingerprint" in caplog.text
    assert "a.png" in caplog.text
    assert "size=7→15" in caplog.text


def test_相位5_曾missing的脏行复活并回active(tmp_path: Path):
    """指纹处置之后**独立**看一眼原状态：missing → 轻量 `mark_active` + 事件。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png", b"payload")
    vault.mark_missing(row["id"], NOW_MS)
    buckets = classify([_entry("a.png", workspace=tmp_path)], vault.list_all())
    assert len(buckets["dirty"]) == 1
    events, emit = _events()
    result = phase5_dirty_handling(buckets["dirty"], vault, emit, _Clock())
    assert result == {"changed": 0, "touched": 1}
    refreshed = vault.get(row["id"])
    assert refreshed["status"] == ASSET_STATUS_ACTIVE
    assert [event["type"] for event in events] == ["status-changed"]
    assert events[0]["status"] == ASSET_STATUS_ACTIVE


def test_相位5_哈希算不出来就跳过这一条(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    """`_quick_hash` 抛了 → warn + continue：这一条这一轮不动。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png", b"payload")
    _write(tmp_path, "a.png", b"payload-changed")
    buckets = classify([_entry("a.png", workspace=tmp_path)], vault.list_all())

    def _boom(_path: Any) -> str:
        raise OSError("boom")

    monkeypatch.setattr(reconcile_module, "_quick_hash", _boom)
    with caplog.at_level("WARNING"):
        result = phase5_dirty_handling(buckets["dirty"], vault, lambda _event: None, _Clock())
    assert result == {"changed": 0, "touched": 0}
    assert vault.get(row["id"])["quick_hash"] == row["quick_hash"]
    assert "dirty quickHash failed for a.png" in caplog.text


# ── 驱动（`run_reconcile`）────────────────────


def _run(vault: Vault, workspace: Path, **kwargs: Any) -> dict[str, Any]:
    kwargs.setdefault("ignore_patterns", DRIVER_IGNORE_PATTERNS)
    return run_reconcile(workspace_dir=workspace, repo=vault, **kwargs)


def test_驱动_主路径_一条不改一条入册(tmp_path: Path):
    """主路径：老文件判 unchanged（不写库）、新文件当孤儿入册，账目全对。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "old.png", b"old")
    _write(tmp_path, "new.png", b"new")
    events, emit = _events()
    result = _run(vault, tmp_path, emit=emit, now_ms_callable=_Clock())
    assert result["status"] == RECONCILE_COMPLETED
    assert result["walked"] == 2
    assert result["unchanged"] == 1
    assert result["dirty"] == 0
    assert result["orphan_initial"] == 1
    assert result["missing_initial"] == 0
    assert result["rebound"] == 0
    assert result["enrolled"] == 1
    assert result["evicted"] == 0
    assert result["marked_missing"] == 0
    assert result["candidates_set"] == 0
    assert result["dirty_changed"] == 0
    assert result["dirty_touched"] == 0
    assert isinstance(result["duration_ms"], int)
    assert vault.count_active() == 2
    assert [event["type"] for event in events] == ["created"]
    assert vault.get(row["id"])["quick_hash"] == row["quick_hash"]


def test_驱动_改名一次跑完_rebind_不_enroll(tmp_path: Path):
    """改名那一趟的账：rebound 1、enrolled 0、missing_initial 1。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png", b"payload")
    os.replace(tmp_path / "a.png", tmp_path / "b.png")
    result = _run(vault, tmp_path)
    assert result == {
        "status": RECONCILE_COMPLETED,
        "walked": 1,
        "unchanged": 0,
        "dirty": 0,
        "orphan_initial": 1,
        "missing_initial": 1,
        "rebound": 1,
        "enrolled": 0,
        "evicted": 0,
        "marked_missing": 0,
        "candidates_set": 0,
        "dirty_changed": 0,
        "dirty_touched": 0,
        "duration_ms": result["duration_ms"],
    }
    assert vault.get(row["id"])["path"] == "b.png"


def test_驱动_超预算回_skipped_scale_且一个字节都不改(tmp_path: Path):
    """走查截断 → `{"status":"skipped-scale", walked, budget, duration_ms}`。"""
    vault = _vault(tmp_path)
    _enroll(vault, tmp_path, "a.png")
    _write(tmp_path, "b.png")
    before = vault.list_all()
    result = _run(vault, tmp_path, walk_file_budget=1, now_ms_callable=_Clock())
    assert result["status"] == RECONCILE_SKIPPED_SCALE
    assert result["walked"] == 1
    assert result["budget"] == 1
    assert isinstance(result["duration_ms"], int)
    assert vault.list_all() == before
    assert vault.count_active() == 1


def test_驱动_比率闸超阈值_aborted_且相位3_4没跑(tmp_path: Path):
    """`ratio > 0.5` → `aborted`：**在相位 3-4 之前**，missing 一个都没落库。"""
    vault = _vault(tmp_path)
    row = _enroll(vault, tmp_path, "a.png", b"payload")
    (tmp_path / "a.png").unlink()
    events, emit = _events()
    result = _run(vault, tmp_path, emit=emit, now_ms_callable=_Clock())
    assert result["status"] == RECONCILE_ABORTED
    assert result["reason"] == RECONCILE_REASON_MISSING_RATIO
    assert result["missingCount"] == 1
    assert result["activeCount"] == 1
    assert result["ratio"] == 1.0
    assert result["rebound"] == 0
    assert result["enrolled"] == 0
    assert result["marked_missing"] == 0
    assert result["dirty_changed"] == 0
    assert isinstance(result["duration_ms"], int)
    assert vault.get(row["id"])["status"] == ASSET_STATUS_ACTIVE
    assert events == []


def test_驱动_比率闸正好一半不中止(tmp_path: Path):
    """边界：`ratio === 0.5` 不 > 阈值 → 照常往下跑（闸是 `>` 不是 `>=`）。"""
    vault = _vault(tmp_path)
    _enroll(vault, tmp_path, "keep.png", b"keep")
    gone = _enroll(vault, tmp_path, "gone.png", b"gone")
    (tmp_path / "gone.png").unlink()
    result = _run(vault, tmp_path, now_ms_callable=_Clock())
    assert MISSING_RATIO_ABORT_THRESHOLD == 0.5
    assert result["status"] == RECONCILE_COMPLETED
    assert result["marked_missing"] == 1
    assert vault.get(gone["id"])["status"] == ASSET_STATUS_MISSING


def test_驱动_一条行都没有时不中止(tmp_path: Path):
    """`activeCount > 0` 是闸的前置：空库一轮走完，孤儿全入册。"""
    vault = _vault(tmp_path)
    _write(tmp_path, "a.png")
    _write(tmp_path, "b.png")
    result = _run(vault, tmp_path, now_ms_callable=_Clock())
    assert result["status"] == RECONCILE_COMPLETED
    assert result["enrolled"] == 2


def test_驱动_bypass_sanity_check_跳过比率闸(tmp_path: Path):
    """`bypass_sanity_check`：跳过闸之后相位 3-4 照跑。"""
    vault = _vault(tmp_path)
    gone = _enroll(vault, tmp_path, "a.png", b"payload")
    (tmp_path / "a.png").unlink()
    result = _run(vault, tmp_path, bypass_sanity_check=True, now_ms_callable=_Clock())
    assert result["status"] == RECONCILE_COMPLETED
    assert result["marked_missing"] == 1
    assert vault.get(gone["id"])["status"] == ASSET_STATUS_MISSING


def test_驱动_emit_监听器抛异常_管线照走(tmp_path: Path):
    """监听器抛异常不打断管线：一个监听器的 bug 不该让一轮对账半途而废。"""
    vault = _vault(tmp_path)
    _write(tmp_path, "a.png")
    seen: list[str] = []

    def _emit(event: dict[str, Any]) -> None:
        seen.append(event["type"])
        raise RuntimeError("listener bug")

    result = _run(vault, tmp_path, emit=_emit, now_ms_callable=_Clock())
    assert result["status"] == RECONCILE_COMPLETED
    assert result["enrolled"] == 1
    assert seen == ["created"]


def test_驱动_时长用注入的钟(tmp_path: Path):
    """`duration_ms` 用注入的钟：最后一问减第一问。"""
    vault = _vault(tmp_path)
    clock = _Clock(step=7)
    result = _run(vault, tmp_path, now_ms_callable=clock)
    assert result["duration_ms"] == clock.step * (clock.calls - 1)
    assert clock.calls > 1  # 至少问了两次（start 一次、收尾一次）


# ── 单飞锁（`ReconcileLockStore`）─────────────


def test_锁_同持有者可重入():
    """`acquire` 的第三条出口：同一个 `gateway_id` → 删旧行写新行、回真。"""
    store = ReconcileLockStore(gateway_id="gw-1")
    assert store.acquire(now_ms_callable=lambda: 1000) is True
    assert store.current() == {"gateway_id": "gw-1", "started_at": 1000}
    assert store.acquire(now_ms_callable=lambda: 2000) is True
    assert store.current() == {"gateway_id": "gw-1", "started_at": 2000}


def test_锁_别人握着不陈旧就拿不到():
    """第二条出口：不是同一个 gateway 且不陈旧 → 假（谁也别动）。"""
    store = ReconcileLockStore(gateway_id="gw-2")
    assert store.acquire("gw-1", now_ms_callable=lambda: 1000) is True
    assert store.acquire("gw-2", now_ms_callable=lambda: 1000 + 60_000) is False
    assert store.current() == {"gateway_id": "gw-1", "started_at": 1000}


def test_锁_陈旧就接管():
    """第四条出口：`now - started_at > 6e4` → 接管（严格大于，正好 6e4 不算陈旧）。"""
    store = ReconcileLockStore()
    assert store.acquire("gw-dead", now_ms_callable=lambda: 0) is True
    assert store.acquire("gw-alive", now_ms_callable=lambda: 60_000) is False
    assert store.acquire("gw-alive", now_ms_callable=lambda: 60_001) is True
    assert store.current() == {"gateway_id": "gw-alive", "started_at": 60_001}


def test_锁_释放只删自己那一行():
    """`release` 只删**自己**的：别人的锁放不掉。"""
    store = ReconcileLockStore()
    assert store.acquire("gw-other", now_ms_callable=lambda: 0) is True
    store.release("gw-mine")
    assert store.current() == {"gateway_id": "gw-other", "started_at": 0}
    store.release("gw-other")
    assert store.current() is None


def test_锁_强制清陈旧的不看清陈旧就拒绝():
    """`force_clear_stale`：不陈旧回假且什么都不做。"""
    store = ReconcileLockStore()
    assert store.acquire("gw-1", now_ms_callable=lambda: 0) is True
    assert store.force_clear_stale(now_ms_callable=lambda: 10) is False
    assert store.current() is not None
    assert store.force_clear_stale(now_ms_callable=lambda: 60_001) is True
    assert store.current() is None


def test_带锁一轮_被别的网关握着回_skipped_locked(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    """`run_reconcile_locked` 的第一步：拿不到锁就回 `skipped-locked`，**不抛**。"""
    vault = _vault(tmp_path)
    _write(tmp_path, "a.png")
    store = ReconcileLockStore()
    assert store.acquire("gw-other", now_ms_callable=lambda: NOW_MS) is True
    with caplog.at_level("WARNING"):
        # 同一个钟：不然"别人的锁"会被判成陈旧而接管（`now - started_at > 6e4`）
        result = run_reconcile_locked(
            vault, tmp_path, lock_store=store, now_ms_callable=lambda: NOW_MS
        )
    assert result == {"status": RECONCILE_SKIPPED_LOCKED, "duration_ms": 0}
    assert vault.list_all() == []  # 一个字节都没动
    assert "another gateway holds the reconcile_lock" in caplog.text


def test_带锁一轮_跑完放锁并扇出事件(tmp_path: Path):
    """事件**跑完才发**，放锁在最后（`finally`）。"""
    vault = _vault(tmp_path)
    _write(tmp_path, "a.png")
    store = ReconcileLockStore()
    batches: list[tuple[str, list[dict[str, Any]]]] = []
    result = run_reconcile_locked(
        vault,
        tmp_path,
        lock_store=store,
        now_ms_callable=_Clock(),
        emit_batch=lambda workspace, events: batches.append((workspace, list(events))),
    )
    assert result["status"] == RECONCILE_COMPLETED
    assert store.current() is None
    assert len(batches) == 1
    assert batches[0][0] == str(tmp_path)
    assert [event["type"] for event in batches[0][1]] == ["created"]


def test_带锁一轮_半路抛异常也放锁(tmp_path: Path):
    """`finally` 的意义：跑崩了锁也必须回（不然这一格就永久卡住）。"""
    vault = _vault(tmp_path)
    _write(tmp_path, "a.png")
    store = ReconcileLockStore()
    assert store.acquire(now_ms_callable=lambda: NOW_MS) is True  # 自己重入，先占住

    class _Exploding:
        def list_all(self) -> Any:
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        run_reconcile_locked(_Exploding(), tmp_path, lock_store=store)
    assert store.current() is None
    assert vault.list_all() == []


def test_事件扇出_空表或没有通道就不发(tmp_path: Path):
    """`fan_out_reconcile_events`：没事件 / 没通道都直接回。"""
    calls: list[Any] = []
    fan_out_reconcile_events([], tmp_path, lambda _w, events: calls.append(events))
    fan_out_reconcile_events([{"type": "created"}], tmp_path, None)
    assert calls == []


# ── 启动全扫（`boot_reconcile_async`）────────────────────────────────


def test_启动全扫_不阻塞且跑崩只warn(caplog: pytest.LogCaptureFixture):
    """启动全扫的三处语义：**不等它**（调用方立刻返回）、**不致命**（异常只落 warn）、
    日志文案固定为 `Boot reconcile failed (non-fatal): ...`。
    """
    done = threading.Event()
    calls: list[int] = []

    def _run() -> Any:
        calls.append(1)
        done.set()
        raise RuntimeError("disk gone")

    with caplog.at_level("WARNING"):
        thread = boot_reconcile_async(_run)
        assert done.wait(timeout=10) is True
    thread.join(timeout=10)
    assert thread.daemon is True
    assert thread.name == "boot-reconcile"
    assert calls == [1]
    assert "Boot reconcile failed (non-fatal): disk gone" in caplog.text


def test_启动全扫_成功路径不留噪音(caplog: pytest.LogCaptureFixture):
    """成功时什么都不说（失败才落 warn）。"""
    with caplog.at_level("WARNING"):
        thread = boot_reconcile_async(lambda: {"status": RECONCILE_COMPLETED})
        thread.join(timeout=10)
    assert caplog.text == ""


# ── 索引文件恒定忽略（反向 pin）──────────────────────


def test_索引恒定忽略_不被走查收进来(tmp_path: Path):
    """索引（真库 + 它的 `-wal`/`-shm` 侧车）都不该被走查收进来。

    ★【P7 订正】索引住在工作区的内部目录里（`vault.index_path`，`.stardust/index.sqlite`），
    由 `make_ignore_matcher` 恒定并入的内部目录 glob 盖住（`**/.stardust/**`）。
    判据：走查只看见用户文件、索引一行都不入册。**反向 pin**：
    谁把内部目录 glob 从恒定支里拿掉，这条当场变红
    （`walked` 会从 1 变 4——索引 + `-wal` + `-shm` 全被看见——且 `enrolled` 从 0 变 3）。
    """
    vault = _vault(tmp_path)
    _enroll(vault, tmp_path, "a.png", b"payload")
    index_relative = Path(vault.index_path).relative_to(tmp_path).as_posix()
    assert index_relative == ".stardust/index.sqlite"
    assert Path(vault.index_path).is_file()
    result = run_reconcile_locked(
        vault, tmp_path, lock_store=ReconcileLockStore(), now_ms_callable=_Clock()
    )
    assert result["status"] == RECONCILE_COMPLETED
    assert result["walked"] == 1
    assert result["enrolled"] == 0
    assert vault.get_by_path(index_relative) is None
    assert vault.get_by_path(VAULT_FILE_NAME) is None
    assert vault.count_active() == 1


def test_上传提交拷入件_不被走查收进来(tmp_path: Path):
    """上传提交的拷入临时件也不该被走查收进来。

    名字按生产者的生成式拼（`src/canvas/upload_commit.py` 的
    `UPLOAD_COMMIT_COPY_TEMP_PREFIX` ＋ `uuid4()` ＋ `.tmp`，住在**目标目录**里、只活到
    `finally` 那一次删除）。它落在 `ATOMIC_RENAME_TEMP_GLOBS` 那一族里（处境与原子改名
    临时件一样：本仓自己的东西、短命、进库就是脏行），所以走查这一侧与
    `test_索引恒定忽略_不被走查收进来` 同一个形状：**反向 pin**——把那条 glob 从
    `ATOMIC_RENAME_TEMP_GLOBS` 里拿掉，这条当场红（`walked` 变 2、`enrolled` 变 1）。
    """
    vault = _vault(tmp_path)
    _enroll(vault, tmp_path, "a.png", b"payload")
    temp_relative = f"{UPLOAD_COMMIT_COPY_TEMP_PREFIX}{uuid.uuid4()}.tmp"
    _write(tmp_path, temp_relative, b"half-copied")

    result = run_reconcile_locked(
        vault, tmp_path, lock_store=ReconcileLockStore(), now_ms_callable=_Clock()
    )

    assert result["status"] == RECONCILE_COMPLETED
    assert result["walked"] == 1, f"拷入临时件被走查看了：{result}"
    assert result["enrolled"] == 0
    assert vault.get_by_path(temp_relative) is None
    assert vault.count_active() == 1
