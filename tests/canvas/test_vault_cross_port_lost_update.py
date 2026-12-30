"""跨口读改写（D-02）的**正向红测**：两笔并发修改都该保留。

## 被测的入口

- **版本块**：终态读 `Vault.text_versions()`；写者走复合写口
  `Vault.mutate_text_versions(mutate)`；
- **锚点块**：终态读 `Vault.project_asset_anchors()`；写者走复合写口
  `Vault.mutate_project_asset_anchors(mutate)`。

复合写口把「读整块 → 回调就地改 → 写回整块」整段圈进**同一个**
`store.write_transaction()`（`vault.py` 的 `Vault._mutate_block`）：`BEGIN IMMEDIATE`
在读之前就位，进程内由 `write_lock`（RLock）罩住整段。所以两个并发写者不再
"各自读到同一份旧块、后写者整块盖掉先写者"——排队等到的那个在轮到自己时才读，
读到的是前一个已提交的块 ⇒ 两笔修改都保留。

## 历史：旧形状为什么丢更新（D-02）

`text_versions()` / `project_asset_anchors()` 返回即放锁，`set_text_versions()` /
`set_project_asset_anchors()` 是整块替换（DELETE 全表 → 逐行 INSERT）。两个
"读整块 → 改 → 写回整块"的调用序列交错 ⇒ 后写者拿旧快照盖掉先写者，两发都成功
返回、末态只剩一行。复合写口收口的正是这个窗口。

★ **本文件今天不再用"公开读口 + 公开写口"构造那个危险交错**：那条路已被复合写口
取代，继续走它测的是不存在的调用形状。反向记录
`test_vault_p5_contracts.py` 的 `test_跨两口的读改写今天仍会丢更新_这是待收口的登记`
已按方案第 3.5 节「红即删登记」删除。

## 构造（每条用例）

1. 真 SQLite：`tmp_path` 下的工作区，`Vault` 自己开库跑迁移（不 mock 被测逻辑）；
2. 两个写者，各「到栅栏 → [放行] → 调复合写口加自己一行」——栅栏让两边**同时
   进入端口**，由端口内的锁/事务决定谁先谁后；
3. **先断言交错真的发生**：两个写者都到达栅栏（都放行）且在任一写者返回之前，
   另一写者已经出发——防止线程被环境串行化后"假绿"（今天断言内容之前先过这道闸）；
4. **第二道栅栏（14 号审计 S3）**：给域子仓库的 `rows()` / `replace_all()` 套测试钩子
   ——第一个读者读完**不许先写**，必须等第二个读者也读完（或超时放行）。这样：
   - 复合写口**没有整段临界区**时，两个 `rows()` 都被逼到任一 `replace_all()` 之前
     （最坏交错），末态只剩一行 ⇒ 内容断言红；
   - 有整段临界区时，第二个读者被 `write_lock` 挡在外面，栅栏超时放行，而第二个
     读者随后读到的块**已经包含第一个写者提交的行**（`baseline + 1`）⇒ 等价证明
     「读 → 改 → 写回」整段串行。
   只证明"端口窗口时间重叠"是不够的：旧断言下，调度让一个写者跑完读-改-写再让
   另一个读，末态仍是两行，去掉外层事务也绿（14 号审计 M16 跑出来 10/10 幸存）。
5. **再断言末态两行都在**（真正的内容判据）。

数据形状的两处刻意选择（为了让"收口后两行都留得下"）：版本行两笔用不同的
`seq`（表上有 `UNIQUE (asset_id, seq)`），锚点行两笔用不同的 `projectFolder`
（唯一索引是 `(asset_id, project_folder)`）。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable, NamedTuple

import pytest

from canvas.vault import Vault
from canvas.vault_store.project_anchors_repo import ProjectAnchorRepo
from canvas.vault_store.text_versions_repo import TextVersionRepo

# 线程收尾上界（与 `test_vault_p5_contracts.py` 同一套判据：卡住要以断言失败出现）。
_JOIN_SECONDS = 10.0

#: 栅栏超时。栅栏在**进端口之前**，端口内的锁在栅栏之后才拿 ⇒ 正常构造下两线程
#: 毫秒级同时到达；若某个写者没走到栅栏（线程异常/环境串行化），另一个会等满
#: 这个时长后抛 `BrokenBarrierError`，由交错闸报告。
_BARRIER_TIMEOUT_SECONDS = 5.0

#: 第二道栅栏（读者栅栏）的超时。第一个读者等第二个读者一起读完的窗口：
#: - 有整段临界区时，第二个读者永远来不了（被 write_lock 挡着）⇒ 等满超时放行；
#: - 没有整段临界区时，第二个读者毫秒级就会读到 ⇒ 提前放行并留下"读-读交错"证据。
#: 取 1.5s：足够覆盖机器繁忙时的线程调度，又不让正确实现的两条用例慢太多。
_READ_FENCE_WAIT_SECONDS = 1.5

#: 真 SQLite 文件的头 16 字节（"真库、不是 mock"的实物判据）。
_SQLITE_HEADER = b"SQLite format 3\x00"

#: 复合写口：`mutate(block)` 就地改整块，返回值忽略。
_MutateBlock = Callable[[dict[str, dict[str, Any]]], Any]

#: 写者调用形状：`(vault, mutate) -> None`，内部进同一个临界区。
_MutatePort = Callable[[Vault, _MutateBlock], None]


def _vault(tmp_path: Path) -> Vault:
    """真 `Vault`（真 `VaultStore`、真迁移）：只把入册重试的睡眠去掉，其余零替身。"""
    return Vault(tmp_path, sleep=lambda _seconds: None)


def _seed_asset(vault: Vault) -> None:
    """版本块有 FK（`text_document_versions.asset_id → assets.id`）⇒ 先摆一行资产。"""
    assert vault.insert_row_and_persist(
        {
            "id": "asset-1",
            "path": "doc.md",
            "type": "text",
            "name": "doc.md",
            "time": "2026-01-01T00:00:00.000Z",
            "fileSize": 0,
            "metadata": {},
        }
    )


def _version_row(version_id: str, seq: int) -> dict[str, Any]:
    """版本块的一行。两笔用不同 `seq`：`UNIQUE (asset_id, seq)` 要求如此。"""
    return {
        "id": version_id,
        "assetId": "asset-1",
        "seq": seq,
        "contentHash": "a" * 64,
        "contentBytes": 1,
        "storedBytes": 1,
        "codec": "zstd",
        "createdAt": seq * 1_000,
    }


def _anchor_row(anchor_rel_path: str, project_folder: str) -> dict[str, Any]:
    """锚点块的一行。两笔用不同 `projectFolder`：唯一索引是 (asset_id, project_folder)。"""
    return {
        "anchorRelPath": anchor_rel_path,
        "assetId": "asset-1",
        "projectFolder": project_folder,
        "sourceRelPath": anchor_rel_path,
        "srcIno": 42,
        "srcSize": 7,
        "srcMtimeMs": 1_700_000_000_000,
        "linkMode": "hardlink",
        "createdAt": 1_700_000_000_000,
        "updatedAt": 1_700_000_000_000,
    }


# 两个域各自的"终态读 / 复合写口 / 两笔各自的增量 / 是否要资产行 / 域子仓库类"。
# 键 = 块里的键（版本域是 id；锚点域是 anchorRelPath，且必须等于行里的同名字段）。
# 最后一项是给第二道栅栏挂测试钩子用的：两个域同形，`rows()` / `replace_all()` 同名。
_DOMAINS: tuple[
    tuple[
        str,
        Callable[[Vault], dict[str, dict[str, Any]]],
        _MutatePort,
        dict[str, dict[str, Any]],
        bool,
        type[Any],
    ],
    ...,
] = (
    (
        "versions",
        lambda vault: vault.text_versions(),
        lambda vault, mutate: vault.mutate_text_versions(mutate),
        {
            "version-a": _version_row("version-a", seq=1),
            "version-b": _version_row("version-b", seq=2),
        },
        True,
        TextVersionRepo,
    ),
    (
        "anchors",
        lambda vault: vault.project_asset_anchors(),
        lambda vault, mutate: vault.mutate_project_asset_anchors(mutate),
        {
            "assets/a.png": _anchor_row("assets/a.png", project_folder="proj-a"),
            "assets/b.png": _anchor_row("assets/b.png", project_folder="proj-b"),
        },
        False,
        ProjectAnchorRepo,
    ),
)


class _FenceEvent(NamedTuple):
    """第二道栅栏记下的一件事：`kind` = `rows` / `replace_all`。"""

    kind: str
    writer: str
    block_size: int


class _ReadFence:
    """读者栅栏：把「两个 `rows()` 都在任一 `replace_all()` 之前」的最坏调度逼出来。

    Why 需要第二道栅栏：端口窗口时间重叠**不等于**读-读交错。没有整段临界区时，
    调度只要让一个写者跑完 `rows → replace_all` 再让另一个读，末态仍是两行——
    旧断言（只证明窗口交叠）对「去掉外层事务」的倒退无牙（14 号审计 S3/M16）。

    机制：
    - **第一个读者**读完 `rows()` 后不许返回，等第二个读者也读完（`_all_readers_arrived`，
      超时 `_wait_seconds` 放行）；第二个读者读完直接返回。
    - 有整段临界区 ⇒ 第二个读者被 `write_lock` 挡在端口外，第一个读者等满超时；
      随后第二个读者读到的块**已含第一个写者提交的行**（`baseline + 1`）。
    - 没有整段临界区 ⇒ 第二个读者立刻读到**旧块**（同样大小 = `baseline`），两个
      `rows()` 都在任一 `replace_all()` 之前，后写者整块盖掉先写者 ⇒ 末态只剩一行。
    """

    def __init__(self, expected_readers: int, wait_seconds: float) -> None:
        self._mutex = threading.Lock()
        self._all_readers_arrived = threading.Event()
        self._expected_readers = expected_readers
        self._wait_seconds = wait_seconds
        self._reads: list[_FenceEvent] = []
        self._events: list[_FenceEvent] = []
        #: 第一个读者等到了第二个读者 ⇒ 读-读交错真的被构造出来（危险形状）。
        self.concurrent_reads_observed = False
        #: 关掉之后不再记录/等待（最终态读口不该被算作第三个读者）。
        self.active = True

    def on_read(self, writer: str, block_size: int) -> None:
        with self._mutex:
            self._reads.append(_FenceEvent("rows", writer, block_size))
            self._events.append(_FenceEvent("rows", writer, block_size))
            is_first_reader = len(self._reads) == 1
            if len(self._reads) >= self._expected_readers:
                self._all_readers_arrived.set()
        if not is_first_reader:
            return
        observed = self._all_readers_arrived.wait(self._wait_seconds)
        with self._mutex:
            self.concurrent_reads_observed = observed

    def on_replace_all(self, writer: str) -> None:
        with self._mutex:
            self._events.append(_FenceEvent("replace_all", writer, -1))

    def reads_by(self, writers: set[str]) -> list[_FenceEvent]:
        with self._mutex:
            return [event for event in self._reads if event.writer in writers]

    def events_snapshot(self) -> list[_FenceEvent]:
        with self._mutex:
            return list(self._events)


def _install_read_fence(
    monkeypatch: pytest.MonkeyPatch, repo_class: type[Any], fence: _ReadFence
) -> None:
    """给域子仓库的 `rows()` / `replace_all()` 套测试钩子（产品零改）。"""
    original_rows = repo_class.rows
    original_replace_all = repo_class.replace_all

    def fenced_rows(self: Any) -> dict[str, dict[str, Any]]:
        block = original_rows(self)
        if fence.active:
            fence.on_read(threading.current_thread().name, len(block))
        return block

    def fenced_replace_all(self: Any, rows: Any) -> None:
        if fence.active:
            fence.on_replace_all(threading.current_thread().name)
        original_replace_all(self, rows)

    monkeypatch.setattr(repo_class, "rows", fenced_rows)
    monkeypatch.setattr(repo_class, "replace_all", fenced_replace_all)


def _concurrent_mutate_once(
    vault: Vault,
    mutate_block: _MutatePort,
    additions: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, float]], list[BaseException]]:
    """两个线程各调一次复合写口："到栅栏 → [放行] → 加自己一行 → 写回整块"。

    返回 `(每个写者的时间刻度, 线程异常)`。时间刻度用来在断言内容之前先证明
    **两个写者真的同时在场**（都到达栅栏、且在任一写者返回前都已出发）。
    """
    keys = list(additions)
    barrier = threading.Barrier(len(keys), timeout=_BARRIER_TIMEOUT_SECONDS)
    marks: dict[str, dict[str, float]] = {}
    marks_lock = threading.Lock()
    errors: list[BaseException] = []

    def write_one(key: str) -> None:
        try:
            window_started = time.perf_counter()
            barrier.wait()  # ← 两边都到场，再同时进复合写口（端口内串行）

            def apply(block: dict[str, dict[str, Any]]) -> None:
                block[key] = additions[key]

            mutate_block(vault, apply)  # ← 读整块 → 改 → 写回：同一个事务
            window_finished = time.perf_counter()
            with marks_lock:
                marks[key] = {
                    "window_started": window_started,
                    "window_finished": window_finished,
                }
        except BaseException as error:  # noqa: BLE001 — 线程里的异常要带回主线程
            errors.append(error)

    threads = [
        threading.Thread(target=write_one, args=(key,), name=f"mutate-{key}")
        for key in keys
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=_JOIN_SECONDS)

    return marks, errors


def _assert_interleaving_happened(
    keys: list[str], marks: dict[str, dict[str, float]], errors: list[BaseException]
) -> None:
    """★ 防假绿：先证明两个写者**真的并发在场**，再允许跑内容断言。

    判据两部分：
    1. **两个写者都到达栅栏并放行**（`BrokenBarrierError` ⇒ 有一个没出发，
       交错没构造出来）；
    2. 两段 `[window_started, window_finished]` 区间交叠：每个写者的窗口都在
       自己到达栅栏之前开始、在端口返回之后结束，而栅栏要等两边都到齐才放行
       ⇒ 任一写者的起点都早于另一写者的终点（窗口交叠＝同时在场）。
    """
    assert errors == [], (
        f"线程异常：{errors}——若看到 BrokenBarrierError，说明某个写者没走到栅栏，"
        f"本用例的并发交错没有构造出来"
    )
    assert sorted(marks) == sorted(keys), (
        f"时间刻度不齐：拿到 {sorted(marks)}，期望 {sorted(keys)}——线程没有走完复合写口"
    )

    last_started = max(marks[key]["window_started"] for key in keys)
    first_finished = min(marks[key]["window_finished"] for key in keys)
    assert last_started <= first_finished, (
        "两个写者的窗口没有同时在场（后一个还没出发，前一个已经返回）——"
        "并发交错没构造出来，内容断言会变成假绿"
    )

    intervals = [
        (marks[key]["window_started"], marks[key]["window_finished"]) for key in keys
    ]
    overlap = intervals[0][0] < intervals[1][1] and intervals[1][0] < intervals[0][1]
    assert overlap, (
        f"两段复合写窗口没有交叠：{intervals}——线程被环境串行化了，"
        "本用例不能用来证明/证伪并发丢更新"
    )


def _assert_read_fence_proves_critical_section(
    fence: _ReadFence, writer_names: set[str], baseline_size: int
) -> None:
    """★ 第二道栅栏的判据：要么逼出最坏交错（并交给内容断言），要么证明读被写挡住。

    - `concurrent_reads_observed=True`（两个读者同时读到了旧块）：先钉事件顺序
      ——两个 `rows()` 必须都排在第一个 `replace_all()` 之前（这正是"复合写口没把
      整段圈住"时才会出现的形状）。走到这里时用例**没有假绿**：接下来末态若只剩
      一行，内容断言会红。
    - `False`（第二个读者被挡在临界区外，第一个读者等满超时）：第二个读者读到的
      块必须比基线多一行（`baseline_size + 1`）——它看到了第一个写者**已提交**的
      那一笔 ⇒ 读-改-写整段串行（等价判据）。
    """
    reads = fence.reads_by(writer_names)
    assert sorted(event.writer for event in reads) == sorted(writer_names), (
        f"读者栅栏只看到 {sorted(event.writer for event in reads)} 的 rows()，"
        f"期望 {sorted(writer_names)}——写者没走完复合写口，构造不完整"
    )

    if fence.concurrent_reads_observed:
        events = fence.events_snapshot()
        first_replace_index = next(
            (index for index, event in enumerate(events) if event.kind == "replace_all"),
            None,
        )
        assert first_replace_index is not None, (
            "两个读者都读完了，但没有任何 replace_all 事件——用例没跑到内容断言"
        )
        read_indices = [
            index
            for index, event in enumerate(events)
            if event.kind == "rows" and event.writer in writer_names
        ]
        assert all(index < first_replace_index for index in read_indices), (
            f"事件顺序 {events}：第一个 replace_all 抢在某个 rows() 之前，"
            "「两个 rows() 都在任一 replace_all() 之前」没有构造出来"
        )
        # 最坏交错已构造；末态两行都在由调用方的内容断言判（去掉整段临界区会红）。
        return

    sizes = sorted(event.block_size for event in reads)
    assert sizes[-1] == baseline_size + 1, (
        f"两个 rows() 读到的块大小 {sizes}（基线 {baseline_size}）：第二个读者没有看到"
        "第一个写者已提交的行——读-改-写没有共享同一临界区，或第二道栅栏失效"
    )


@pytest.mark.parametrize(
    ("read_block", "mutate_block", "additions", "needs_asset", "repo_class"),
    [case[1:] for case in _DOMAINS],
    ids=[case[0] for case in _DOMAINS],
)
def test_复合写口_两次并发修改都该保留(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    read_block: Callable[[Vault], dict[str, dict[str, Any]]],
    mutate_block: _MutatePort,
    additions: dict[str, dict[str, Any]],
    needs_asset: bool,
    repo_class: type[Any],
) -> None:
    """两笔并发"复合写口 → 加一行" ⇒ 末态**两行都在**。

    收口形状（`vault.py` 的 `Vault._mutate_block`）：`rows()` → `mutate(block)` →
    `replace_all(block)` 整段在同一个 `store.write_transaction()` 里；进程内由
    `write_lock`（RLock）串行。后进端口的写者在 `rows()` 才读 ⇒ 读到前一个已提交
    的块 ⇒ 两笔都保留。

    今天实现下应绿。若红，先看末态是"只剩一笔"（复合写口没串行）还是线程异常
    （栅栏/端口出了别的形状），再决定是产品问题还是构造问题。
    """
    vault = _vault(tmp_path)
    if needs_asset:
        _seed_asset(vault)

    # 实物判据：库是真 SQLite 文件（不是 mock / 内存库）。
    index_path = vault.index_path
    assert index_path.is_file(), f"索引库不存在：{index_path}"
    assert index_path.read_bytes()[: len(_SQLITE_HEADER)] == _SQLITE_HEADER, (
        f"{index_path} 不是 SQLite 文件（头 16 字节不符）"
    )

    keys = list(additions)
    writer_names = {f"mutate-{key}" for key in keys}
    baseline_size = len(read_block(vault))
    # 第二道栅栏：给域子仓库的读/整块写挂测试钩子（产品零改），逼出读-读交错。
    fence = _ReadFence(
        expected_readers=len(additions), wait_seconds=_READ_FENCE_WAIT_SECONDS
    )
    _install_read_fence(monkeypatch, repo_class, fence)

    marks, errors = _concurrent_mutate_once(vault, mutate_block, additions)
    # 最终态的验读口不该被算作第三个读者（栅栏已经完成使命）。
    fence.active = False

    # ★ 先断交错（防假绿），再断第二道栅栏，最后断内容。
    _assert_interleaving_happened(keys, marks, errors)
    _assert_read_fence_proves_critical_section(fence, writer_names, baseline_size)

    final = read_block(vault)
    read_sizes = [event.block_size for event in fence.reads_by(writer_names)]
    assert sorted(final) == sorted(keys), (
        f"末态只有 {sorted(final)}，期望 {sorted(keys)}——两笔并发复合写丢了一笔："
        f"读-改-写没有整段串行（后写者用读到的旧整块把先写者的行盖掉了）。"
        f"两笔写都成功返回（errors 为空），库在 {index_path}；"
        f"读者栅栏读数：concurrent={fence.concurrent_reads_observed}，块大小={read_sizes}。"
    )
