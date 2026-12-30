"""vault 写的并发面：**一个写事务 + 同一把 `RLock`** 罩住整段动作。

★ **本文件钉三个并发面**：入册（`enroll_asset`）、整份替换（`commit_changes`）、
首读（`get_by_path` / `_read_index`）。三个面共享同一个串行点（同一把 `RLock` +
同一个 `BEGIN IMMEDIATE` 写事务），可观察的只有"这笔写提交了没有"：

| 并发面 | 落库形态 | 判据（P5） |
|---|---|---|
| ① 行写入（`insert_row_and_persist`） | 一行 INSERT/UPDATE 落在一个 `BEGIN IMMEDIATE` 里 | 两笔并发入册，两行都在 |
| ② 整份替换（`commit_changes`） | 读-改-写整段在一个写事务里 | 入参迭代到一半时并发入册，那一行不丢 |
| ③ 首读（`_read_index`） | 只做"库读得动吗"的探针（返回 `None`） | 读与入册并发，入册那一行留得住 |

三条用例守的**不变量**是同一条：**并发的两笔写都不许丢**。构造手法统一为
**真并发**——两笔动作在两条真线程里经 `threading.Barrier` 对齐起跑，并跑多轮；
`test_并发改行_...` 那一条另外用"入参迭代到一半停住"当接缝（`rows` 是公开入参），
把"写事务已经开着、还没提交"的姿态摆出来。

**「坏文件」这一格不可达**：文本文件落盘走 `durable_write.replace_durably`
（同目录 tmp + fsync + `os.replace`），读者永远看不到半截文件，所以
"读到坏文件"不是这条锁能造成的形态。缺锁丢的是**行**，不是文件的完整性。
本文件不为此打桩一条产品里不存在的写路径。

**线程收尾一律有界**（每条等待都带超时）：卡住要以断言失败的样子出现，
不是让 pytest 挂住。
"""

import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from canvas.vault import Vault

# 并发对齐用的栅栏等待上界（秒）。**不是调参**：它只负责"不许死锁"——
# 线程真跑起来就立刻过，跑不起来才等到超时。
_BARRIER_SECONDS = 5.0

# 线程收尾的上界。给得比栅栏宽：让"卡住了"以一个断言失败出现。
_JOIN_SECONDS = 10.0

# 并发用例的轮数：两笔写在同一个串行点上排队，跑多轮是为了让"真并发"这件事
# 不取决于某一次调度的运气（轮数不进判据，判据是"每一轮两样都在"）。
_CONCURRENT_ROUNDS = 25


def _vault(workspace: Path) -> Vault:
    # 重试休眠在测试里一律不打（判据只看落库结果，不靠等）。
    return Vault(workspace, sleep=lambda _seconds: None)


def _make_workspace(tmp_path: Path, *names: str) -> Path:
    """一个装好若干份小文件的工作区。每份一个字节——内容不是这几条要看的东西。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    for name in names:
        (workspace / name).write_bytes(b"x")
    return workspace


def _rows_on_disk(workspace: Path) -> list[str]:
    """**从库里重新读一遍**（不是问内存）。丢行只在那一次写没落库时看得见。"""
    return sorted(row["path"] for row in Vault(workspace).list())


def _finish(thread: threading.Thread, release: threading.Event) -> None:
    """放行等待中的那条线程，然后收尾；还活着就断言失败，不留给 pytest 挂住。"""
    release.set()
    thread.join(timeout=_JOIN_SECONDS)
    assert not thread.is_alive(), "线程没能在上界内收尾——锁把自己锁死了"


def _run_pair(first: Any, second: Any) -> list[BaseException]:
    """两笔写在**两条真线程**里同时起跑（`Barrier` 对齐），回后台线程抛出的异常。

    Why 栅栏而不是"先后调用"：这两条钉的是**并发**面——顺序调用的话，
    串行点根本不会被同时踩到，用例就退化成"单独跑一遍没事"。
    """
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def run(action: Any) -> None:
        try:
            barrier.wait(timeout=_BARRIER_SECONDS)
            action()
        except BaseException as error:  # noqa: BLE001 — 后台线程里的异常要带回主线程
            errors.append(error)

    threads = [
        threading.Thread(target=run, args=(first,), name="first"),
        threading.Thread(target=run, args=(second,), name="second"),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=_JOIN_SECONDS)
        assert not thread.is_alive(), "线程没能在上界内收尾——锁把自己锁死了"
    return errors


# ── 并发写：两笔都不许丢 ────────────────────────────────────────────


def test_并发入册_两笔都得留下(tmp_path: Path) -> None:
    """两个线程同时入册两个文件 ⇒ **两行都在**（不许丢更新）。

    构造：两笔入册在两条真线程里同时起跑（`Barrier` 对齐），多轮重复。
    写入是"一行 `INSERT` 落在一个 `BEGIN IMMEDIATE` 里"，两笔在串行点上排队，
    先后提交都算数——没有能"盖掉"对方的中间态。
    判据：一笔都不许丢（内存与库两个方向都查）。
    """
    workspace = _make_workspace(tmp_path, "a.png", "b.png")
    vault = _vault(workspace)

    outcomes: dict[str, Any] = {}
    errors = _run_pair(
        lambda: outcomes.setdefault("a", vault.enroll_asset(str(workspace / "a.png"))),
        lambda: outcomes.setdefault("b", vault.enroll_asset(str(workspace / "b.png"))),
    )

    assert errors == [], errors
    assert outcomes["a"].kind == "enrolled", outcomes["a"].reason
    assert outcomes["b"].kind == "enrolled", outcomes["b"].reason
    assert _rows_on_disk(workspace) == ["a.png", "b.png"]
    assert vault.get_by_path("a.png") is not None
    assert vault.get_by_path("b.png") is not None


class _PausingRows(Sequence[Mapping[str, Any]]):
    """一个 `rows` 序列：迭代到第 `pause_after` 项之前停下，等有界放行。

    Why 拿公开入参当接缝、不打桩 vault 内部：`commit_changes` 的入参就是它。
    停在这里 = 停在"这一笔还开着写事务"的状态里——正是要压那个串行点。
    """

    def __init__(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        pause_after: int,
        reached: threading.Event,
        release: threading.Event,
    ) -> None:
        self._rows = list(rows)
        self._pause_after = pause_after
        self._reached = reached
        self._release = release

    def __len__(self) -> int:
        return len(self._rows)

    def __getitem__(self, index: int) -> Mapping[str, Any]:
        return self._rows[index]

    def __iter__(self) -> Any:
        for index, row in enumerate(self._rows):
            if index == self._pause_after:
                self._reached.set()
                self._release.wait(timeout=_BARRIER_SECONDS)
            yield row


def test_并发改行_慢的commit不许把并发入册的行抹掉(tmp_path: Path) -> None:
    """一笔 `commit_changes` 卡在入参迭代里时，另一条线程的入册**不许丢**。

    这一条压的是 `commit_changes` 的串行点：整段在一个写事务里
    （入参没迭代完就不提交），另一笔入册要么被串行点挡在门外、
    要么被 `RLock` 挡住——两种情况下**都不许丢**。
    判据：那一行在库里查得到，库文件重读也在。
    """
    workspace = _make_workspace(tmp_path, "a1.png", "a2.png", "b.png")
    vault = _vault(workspace)
    first_row = vault.enroll_asset(str(workspace / "a1.png")).record
    second_row = vault.enroll_asset(str(workspace / "a2.png")).record
    assert first_row is not None and second_row is not None

    reached = threading.Event()
    release = threading.Event()
    tagged = {"metadata": {"tagIds": ["t1"]}}
    # 两行才停得下来：`pause_after=1` = 第一行改完、第二行还没改之前。
    rows = _PausingRows(
        [{**first_row, **tagged}, {**second_row, **tagged}],
        pause_after=1,
        reached=reached,
        release=release,
    )

    errors: list[BaseException] = []

    def commit() -> None:
        try:
            vault.commit_changes(rows, None)
        except BaseException as error:  # noqa: BLE001 — 后台线程里的异常要带回主线程
            errors.append(error)

    commit_thread = threading.Thread(target=commit, name="commit-changes")
    commit_thread.start()
    assert reached.wait(timeout=_BARRIER_SECONDS), "commit 没走到入参迭代的中间那一段"

    b_outcome = vault.enroll_asset(str(workspace / "b.png"))
    _finish(commit_thread, release)

    assert errors == [], errors
    assert b_outcome.kind == "enrolled", b_outcome.reason
    # 两个方向都要留住：库里查得到，库文件重读也在。
    assert vault.get_by_path("b.png") is not None
    assert _rows_on_disk(workspace) == ["a1.png", "a2.png", "b.png"]


def test_并发首读_不许把并发入册的行换掉(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """首读与入册并发 ⇒ 入册那一行**留得住**（读不许造成任何回退）。

    这一条压的是首读与入册的并发：`_read_index` 只做"库读得动吗"的探针
    （返回 `None`），读口不持有、也不回写任何内存状态，读不会把入册那一行换掉。
    构造：读与入册在两条真线程里同时起跑（`Barrier` 对齐）。
    判据：先入册的那一行不许因为并发的一次读而消失（库里、读口两条都查），
    读到的要么是 `None`（入册还没提交）、要么就是那一行。
    """
    workspace = _make_workspace(tmp_path, "b.png")
    vault = _vault(workspace)

    read_result: list[Any] = []
    errors = _run_pair(
        lambda: read_result.append(vault.get_by_path("b.png")),
        lambda: vault.enroll_asset(str(workspace / "b.png")),
    )

    assert errors == [], errors
    # 读到的可能是 `None`（入册还没提交）或那一行——**两种都对**，不许是别的。
    assert read_result[0] is None or read_result[0]["path"] == "b.png"
    assert vault.get_by_path("b.png") is not None
    assert _rows_on_disk(workspace) == ["b.png"]


@pytest.mark.parametrize(
    ("port_name", "write_ledger", "read_ledger", "ledger_rows"),
    [
        (
            "set_text_versions",
            lambda vault, rows: vault.set_text_versions(rows),
            lambda vault: vault.text_versions(),
            {
                "v1": {
                    "id": "v1",
                    "assetId": "asset-1",
                    "seq": 1,
                    "contentHash": "a" * 64,
                    "contentBytes": 3,
                    "storedBytes": 3,
                    "codec": "zstd",
                    "createdAt": 1_700_000_000_000,
                }
            },
        ),
        (
            "set_project_asset_anchors",
            lambda vault, rows: vault.set_project_asset_anchors(rows),
            lambda vault: vault.project_asset_anchors(),
            {
                "assets/hero.png": {
                    "anchorRelPath": "assets/hero.png",
                    "assetId": "asset-1",
                    "projectFolder": "proj-a",
                    "sourceRelPath": "assets/hero.png",
                    "srcIno": 42,
                    "srcSize": 7,
                    "srcMtimeMs": 1_700_000_000_000,
                    "linkMode": "hardlink",
                    "createdAt": 1_700_000_000_000,
                    "updatedAt": 1_700_000_000_000,
                }
            },
        ),
    ],
    ids=["set_text_versions", "set_project_asset_anchors"],
)
def test_整份替换账本与并发入册互不相干(
    tmp_path: Path, port_name: str, write_ledger: Any, read_ledger: Any, ledger_rows: dict[str, Any]
) -> None:
    """整份替换一块账本时，另一条线程的入册**不许丢**。

    账本与资产行**各占自己的表**、共用一个串行点（同一把 `RLock` + 同一个写事务），
    任何一路都盖不掉另一路，所以这一条钉的是"两路并发之后两样都在"。
    构造：两笔在两条真线程里同时起跑，多轮重复（每轮先删行，回到同一起点）。
    判据：跑完之后**两样都在**（那一行 + 账本那一块）。
    改坏了怎么红：谁把这两条路从同一个串行点上摘下来（各开各的连接 / 绕过锁），
    多轮并发里就会出现 `database is locked` 或丢行。
    """
    workspace = _make_workspace(tmp_path, "x.md")
    vault = _vault(workspace)
    # 账本两族各自的**最少可写行**：版本行那一族带 FK（`0009:72` ON DELETE CASCADE）
    # ⇒ 先得有一行资产；资产行的 `time` / `fileSize` 按库的规矩补（NOT NULL，R4）。
    assert vault.insert_row_and_persist(
        {
            "id": "asset-1",
            "path": "allowed.md",
            "type": "text",
            "name": "allowed.md",
            "time": "2026-01-01T00:00:00.000Z",
            "fileSize": 0,
            "metadata": {},
        }
    )
    row_to_insert = {
        "id": "row-x",
        "path": "x.md",
        "type": "text",
        "name": "x.md",
        "time": "2026-01-01T00:00:00.000Z",
        "fileSize": 0,
        "metadata": {},
    }

    for round_index in range(_CONCURRENT_ROUNDS):
        errors = _run_pair(
            lambda: write_ledger(vault, ledger_rows),
            lambda: vault.insert_row_and_persist(dict(row_to_insert)),
        )
        assert errors == [], f"[{port_name}] 第 {round_index} 轮：{errors}"
        assert vault.get_by_path("x.md") is not None, f"[{port_name}] 第 {round_index} 轮丢了行"
        # 账本那一段自己也别丢：**写进去的每一格**读回来的值相等（缺的列由 DDL 默认值
        # 补上，那是 P3 的契约，不进这条断言）。
        stored_ledger = read_ledger(vault)
        assert set(stored_ledger) == set(ledger_rows), f"[{port_name}] 第 {round_index} 轮丢了账本"
        for map_key, written_row in ledger_rows.items():
            stored_row = stored_ledger[map_key]
            for key, expected in written_row.items():
                assert stored_row.get(key) == expected, (
                    f"[{port_name}] 第 {round_index} 轮：账本那一格 {key!r} 变了"
                )
        # 每一轮把那一行删掉，让下一轮从同一起点开始（幂等插入会回假、不构成新写入）。
        assert vault.delete_row_by_path("x.md")

    assert _rows_on_disk(workspace) == ["allowed.md"]


def test_同名文本资产的两次创建不许互相盖(tmp_path: Path) -> None:
    """`create_text_asset` 的临界区是**定名 → 写文件 → 插行**整段。

    构造：两笔**真并发**创建同一个名字。锁生效时它们各自走完整条，第二个只能拿
    `x(1).md`；关键的一格是**文件与那一行必须是同一次创建的**（不是"名字定了、
    写下去的却是另一份内容"）。

    `replace_durably` 那一跳只在 `create_text_asset` 里（写 `.md` 文件），
    与插行同在一个临界区里；多轮重复让"同一次创建的配对"不靠某一次调度。
    判据一致：两份文件各自属于写下它的那一次创建。
    改坏了怎么红：把 `with self._index_lock:` / `with self._repo.write_transaction():`
    换成 `if True:` → 两次创建挑到同一个名字（`x(1).md` 根本没有，或文件内容
    与那一行对不上）。
    """
    workspace = _make_workspace(tmp_path)
    vault = _vault(workspace)

    first_rows: list[dict[str, Any]] = []
    second_rows: list[dict[str, Any]] = []
    for round_index in range(_CONCURRENT_ROUNDS):
        first_rows.clear()
        second_rows.clear()
        stem = f"x{round_index}"
        errors = _run_pair(
            lambda: first_rows.append(vault.create_text_asset("先来的内容", stem)),
            lambda: second_rows.append(vault.create_text_asset("后来的内容", stem)),
        )
        assert errors == [], f"第 {round_index} 轮：{errors}"
        paths = {first_rows[0]["path"], second_rows[0]["path"]}
        assert paths == {f"{stem}.md", f"{stem}(1).md"}, f"第 {round_index} 轮：{paths}"
        # 关键的一格：每份文件的内容都属于写下它的那一次创建。
        for row in (first_rows[0], second_rows[0]):
            expected = "先来的内容" if row is first_rows[0] else "后来的内容"
            assert (workspace / row["path"]).read_text(encoding="utf-8") == expected
