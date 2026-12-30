r"""生产入口 —— 四件启动钩子的**唯一 boot 调用点**。

## 为什么入口要单独一个文件

那四件在 `src/` 里**只有定义、零调用点**：

| 件 | 定义处 | 为什么必须由入口来调 |
|---|---|---|
| ① `boot_reconcile_async` | `canvas/vault_reconcile.py` | 对账是写者：整份重写 `vault.json`，只能在生产启动时发 |
| ② `recover_upload_commit_journals` | `canvas/upload_commit.py` | 进程启动时恢复未完成的提交日志（写盘） |
| ③ `prune_abandoned_staged_uploads` | `canvas/upload_commit.py` | 进程启动时清掉没人认领的暂存上传（写盘） |
| ④ `TrashBuffer.on_module_init` | `canvas/undo.py` | 回收站启动扫，随工作区打开跑一次 |

而挂点**不能**是 `create_app()` 末尾，也**不能**是 lifespan：

* **`create_app()` 末尾**：核对 **17 failed，其中 16 条由那一行引起**（不是 flaky）。根因 =
  对账是**写者**——它把整份 `vault.json` 写回，而 35 个测试文件把 `create_app()` 当
  **纯工厂**用（先摆好盘上那份 `vault.json`，再期待它没被覆写）。
* **lifespan**：`with TestClient(...)` **47 处 / 34 文件**会跟着跑（`TestClient(app)` 不跑、
  `with TestClient(app)` 跑）。

⇒ 判据换成**结构性分辨**：**测试不 import 本模块**。生产跑 `main()`、测试跑 `create_app()`，
两条路从此分开——**这是有意的**，代价与覆盖面就是本节上面那两条核对。

## 启动序列（**顺序是承重的，别调**）

| 步 | 干什么 | 依据 |
|---|---|---|
| ★ 0b | **崩溃判定 ＋ 落"本次运行已开始"**（**日志链起来之后立刻**，见下节） | 见「崩溃判定那三跳」 |
| 1 | `create_app(workspace)`（含启动闸：身份寿命半配即拒启动） | `app.py` 的 `create_app` |
| 2 | ★ **监听起点**：`start_workspace_watcher(service)`——**先起监听、后全扫** | 监听必须先睁眼；第 8 步与之成对 |
| 3 | ②③ 上传提交的启动恢复与暂存清理（**阻塞**，各自失败只 warn） | 两件都写盘，必须早于全扫 |
| 4 | ④ `trash_buffer` 绑工作区与 vault（`set_undo_vault`）+ `on_module_init()`（**fire-and-forget**） | 启动扫不阻塞网关 |
| 5 | ① `boot_reconcile_async(...)`（**非阻塞** daemon） | 全扫要求库与监听都已就绪 |
| 6 | 信号占位：SIGINT / SIGTERM / SIGBREAK 装成"扫完再退出" | 退出应用时要先收残留 |
| 7 | `uvicorn.run(app, ...)` | 网关主循环 |
| 8 | ★ **监听停点**：`dispose_workspace_watcher()`——停监听 → 等"在飞事件" → 清回声表 + 取消待删 | 与第 2 步成对 |
| 9 | ④ `on_application_shutdown()`（**await**） | 回收站关闭扫须在进程退出前完成 |
| 10 | ★ 落**"干净退出"标记**：`mark_clean_exit()`（**进到这个 `finally` 就是"正常收尾"的定义**） | **排在 `shutdown_logging()` 之前**＝它自己的 warn 也落得进文件链 |
| 11 | ★ 日志链**排空再收**：`shutdown_logging()`——`QueueListener.stop()` 先写完已入队的记录，再摘 handler / 收监听线程 | **排在最后**＝上面每一步的日志都还写得进去 |

**为什么 ②③ 排在 ① 前面**：三件都要写盘——对账**整份重写** `vault.json`、恢复走
`commit_staged_files` → enroll、清理要删暂存目录；先恢复再全扫，全扫看到的才是恢复后的状态。

**一处有意取舍（记录，不藏）**：① 也可以做成**惰性**的——拖到**首次资产请求**时再驱动。
本仓**一进程一工作区**，"工作区打开之后"在进程启动那一刻就成立 ⇒ 这里把它放最后一步，
**没有为惰性硬造一个推迟机制**。**同一处装配只判一遍**——监听起点、坏监听探针、
两个时长回填、`cleanupTask` 一族都不接；监听必须在全扫之前睁眼，
理由见下一节。
这条边界写在这里，是为了让下一处装配不必重复判一遍。

## 监听链（第 2 步与第 8 步）——**本仓唯一的装配点**

```
原生事件 → AssetWatcher（四道前置闸 + 归一化）→ AssetEventGate（写完成闸 → 回声闸）
         → AssetHandlers（三个 handler：写库 + 发 asset_changed）
```

三个件都住在 `canvas/` 里、各自带自己的单测，**只有这里把它们串起来**（`start_workspace_watcher`
造一个 `WatcherSubscription`；别处再装一条就是两个监听器盯着同一个目录，同一件事两条事件）。

- **boot 顺序：先起监听、后全扫**，**中间没有互斥**——
  重叠是安全的（`add` 撞上已有行只是重新入册、不发 `created`）。所以第 2 步就排在
  `boot_workspace` 之前那一行：`boot_workspace` 里三件全写盘，监听得先睁眼。
- **不需要再等一次"就绪"**（不是漏了）：`watchdog` 的 `BaseThread.start()` 在调用线程里
  先跑 `on_thread_start()`（Windows 那支就在这里 `CreateFile` 打开目录句柄）再起线程，
  `start()` 返回时内核句柄已经在；监听器不做整棵目录树的初始遍历。
  **初始那批文件由 ① 全扫收**——两条路合起来才是完整的一份视图。
- **事件出口今天只有一格**：`record_asset_change_event` 记一笔 debug（事件总线那一环已裁，
  `canvas/event_bus.py` 的头写着这条欠账）。画布刷新要的是同一条通道，接线时把这一格换掉即可。
- **停点等"在飞事件"**：`WatcherSubscription.dispose()` 自己排空：
  本仓没有 promise 账 ⇒ 一切都在同一把 `RLock` 里、被按住的事件在待发表里，于是
  "**拿到锁且待发表空**"就是"这条路上一条都不在"（详见 `_drain_in_flight` 的 docstring）。
  **这一格补的是 `AssetWatcher.stop()` docstring 里那句"`join()` 就等于等在飞事件"
  不成立的那一半**——被按住的事件是从**定时器线程**放行的，不在 emitter 线程上，
  `join()` 等不到它。
- **退出路上的次序**：先 `dispose_workspace_watcher()` 再
  `shutdown_workspace()`——先断事件源，最后那趟回收站清扫自己的动作就不会再变成事件。
  这个先后是本仓自己定的：两个收尾动作各自幂等，先后只影响"清扫会不会再产生事件"，
  而先断源显然是更稳的那一边。

**一处边界**：第 8/9 步只在 uvicorn **优雅退出**（Ctrl+C / SIGTERM）后才跑；`taskkill /F`
杀不出它。

**一处核对踩出来的坑（不许省）**：光把关闭扫挂在 `uvicorn.run(...)` 后面的 `finally` 里
**跑不到**——`uvicorn.run` 内部的信号捕获在退出时会把捕获到的信号**重新抛一次**，
默认动作就是**就地终止进程**，所以它根本不返回。**核对**：起服务后发 CTRL_BREAK，`main()` 里三段打印一行都没出现，日志停在
uvicorn 自己的 `Finished server process`。⇒ 第 6 步那三个信号
占位是**必需件**，不是锦上添花。

## 崩溃判定那三跳

件在 `server/crash_watch.py`（它自己的 docstring 写着判据、白名单与"不做"），**入口只有三跳**：

1. **0b · 判定**：`detect_previous_crash(dir)`——上一轮没走"干净退出"就写一条崩溃记录＋一行 error；
2. **0b · 起点**：`mark_run_started(dir)`——落"本次运行已开始"。★ 两跳的次序承重（**先判后标**）：
   反过来的话新状态先盖掉上一轮的证据，崩溃再也判不出来；
3. **第 10 步 · 终点**：`mark_clean_exit(dir)`——在 `finally` 里落"干净退出"。

* **为什么排在 0b**：`_configure_logging()` 之后立刻——崩溃那行日志才有文件链可写（第 10 步
  把日志链排到最后收，正是为了留着这条链写这些行）。
* **落点由 `_crash_trace_dir()` 给**（＝`current_log_file()` 的父级，**日志链今天真的写盘的那个
  目录**）：链没起来就是 `None`，三跳整组跳过——不是猜一个目录去写（早先一个版本就是这样往用户
  真日志目录灌了 33 KB 测试噪音）。副作用之一：pytest 与嵌入式运行环境里这一组自然不跑。
* **为什么不在事件循环上**（本仓规矩：事件循环上禁同步 I/O）：`main()` 是同步入口，0b 在
  `uvicorn.run(...)` **之前**（那时还没有 loop）、第 10 步在它**返回之后**（loop 已关）
  ⇒ 同步文件 I/O 不需要 `to_thread`。将来若有 async 调用方，那一侧自己包。
* **只有走到这个 `finally` 才算"干净"**：`taskkill /F`、`os._exit`、断电都不走它 ⇒ 天然判为崩溃
  （判据与边界记录在 `crash_watch.py` 模块 docstring）。
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import threading
import time
from pathlib import Path
from typing import Any, Callable, Final

import uvicorn
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from canvas import undo
from canvas.asset_event_gate import AssetEventGate
from canvas.asset_handlers import AssetHandlers
from canvas.asset_watcher import AssetEvent, AssetWatcher
from canvas.db_metrics import format_database_size
from canvas.service import VaultIndexStartupError
from canvas.upload_commit import (
    prune_abandoned_staged_uploads,
    recover_upload_commit_journals,
)
from canvas.vault_echo import EchoSuppression
from canvas.vault_reconcile import boot_reconcile_async, run_reconcile_locked
from canvas.vault_store import MigrationFailedError, SchemaAheadError
from canvas.vault_store.recovery import WorkspaceIndexRecoveryRequiredError
from comfyui_backend.manager import ComfyUiRuntimeManager, RuntimeManagerError
from server.app import create_app
from server.crash_watch import detect_previous_crash, mark_clean_exit, mark_run_started
from server.instance_guard import (
    EXIT_CODE_WORKSPACE_BUSY,
    WorkspaceInstanceBusyError,
    acquire_workspace_lock,
    check_workflow_library_single_writer,
    release_workspace_lock,
)
from server.logging_setup import (
    LOG_LEVEL_ENV,
    configure_logging,
    current_log_file,
    shutdown_logging,
)

logger = logging.getLogger(__name__)

# 上传提交恢复与暂存清理失败时对外的两句文案（入口这一层的外层
# catch；函数体内部还有各自的细粒度 warn，不归这里）。
UPLOAD_COMMIT_RECOVERY_INCOMPLETE_MESSAGE: Final = "Upload commit recovery was incomplete"
PRUNE_ABANDONED_STAGED_UPLOADS_FAILED_MESSAGE: Final = "Failed to prune abandoned staged uploads"

# 端口是既成事实：前端默认网关与 vite 代理都指 8001。
DEFAULT_HOST: Final = "127.0.0.1"
DEFAULT_PORT: Final = 8001

# 后台线程名（`boot_reconcile_async` 自己那条叫 `boot-reconcile`，见 `vault_reconcile.py`）。
TRASH_BUFFER_STARTUP_SCAN_THREAD_NAME: Final = "trash-buffer-startup-scan"

# 退出时要占住的信号（`SIGBREAK` 只有 Windows 有，取不到就跳过）。
SHUTDOWN_SIGNAL_NAMES: Final = ("SIGINT", "SIGTERM", "SIGBREAK")

# ── 监听链（第 2 步 / 第 8 步）────────────────────────────────────

# 停监听之后等"在飞事件"的上限与轮询间隔（毫秒）。Why 必须有上限：写完成闸有一条**已知
# 的卡死路径**——轮询撞上瞬时 ENOENT 的路径会永远留在待发表里（`asset_event_gate.py` 模块
# docstring 的「哑格」），无上限地等就是让退出路径吊死。到点打一条带路径名的 warn
# 再照常收尾（既不静默，也不假死）。
WATCHER_DRAIN_TIMEOUT_MS: Final = 5_000
WATCHER_DRAIN_POLL_INTERVAL_MS: Final = 20
WATCHER_DRAIN_TIMEOUT_MESSAGE: Final = "Vault watcher dispose: in-flight asset events never settled"

# 起监听失败那一句的文案（两个槽位：工作区目录、底层错误）。
# Why 用这一个形状：它把"监听没起来"与"库没
# 起来"分开——启动期只有这两个可能。
VAULT_WATCHER_START_FAILED_TEMPLATE: Final = "Vault watcher failed to start for %s: %s"

# 索引库起不来那一句。**与 `VAULT_WATCHER_START_FAILED_TEMPLATE` 同一套形状**：
# `create_app` 里那一段（启动闸 / 开库 / 迁移 / 绑身份）拒启时**不降级**
# ——喊出来让调用方决定。`%s` 两个槽位：工作区、原因（原因已经是人话，见
# `service._vault_index_refusal_reason`；类型与 marker 留在 cause 链上）。
VAULT_INDEX_START_FAILED_TEMPLATE: Final = "Vault index failed to start for %s: %s"

# "索引库起不来"的五个类型：拒启（两个闸）＋ 开库那两个不是拒启类型的失败
# （`MigrationFailedError` = 迁移失败或**迁移层拒搬**；`SchemaAheadError` = 库被更新版本迁过）
# ＋ **整数装不进 SQLite 的 64 位**（`OverflowError`：不收进来就会有一条裸 traceback
# 穿到用户面前、没有 marker 也没有下一步）
# ＋ **服务那一段已经翻好的人话**（`VaultIndexStartupError`，`RuntimeError` 的子类——
# `create_app` 实际抛的就是它，cause 链上挂着上面四个之一）。
VAULT_INDEX_START_FAILURES: Final = (
    WorkspaceIndexRecoveryRequiredError,
    MigrationFailedError,
    SchemaAheadError,
    OverflowError,
    VaultIndexStartupError,
)

# 闸还没装配好就收到原生事件（构造器里"先建监听、后建闸"那段窗口，见 `WatcherSubscription`）。
WATCHER_GATE_NOT_READY_MESSAGE: Final = (
    "Vault watcher got a raw event before the event gate was assembled, dropped"
)


def _warn_only(step: Callable[..., None], message: str, *args: Any) -> None:
    """跑一步**非致命**的启动工序：异常只落一行 warn，绝不向上抛。

    Why 不让它抛：启动路径上的一次恢复/清理失败**不该让网关起不来**。
    **不是静默失败**：异常文本照进日志。
    """
    try:
        step(*args)
    except Exception as error:  # noqa: BLE001 —— 这一层的 catch 就是"只 warn"
        logger.warning("%s: %s", message, error)


def _spawn_daemon(target: Callable[[], None], thread_name: str) -> threading.Thread:
    """发出去就不管（调用方**不 await** 这条遍历）。

    Why daemon：这条遍历是"启动期顺手清残留"，它**不该把进程吊住**——进程要退的时候
    它跟着退（`boot_reconcile_async` 用同一条口径）。
    """
    thread = threading.Thread(target=target, name=thread_name, daemon=True)
    thread.start()
    return thread


def record_asset_change_event(event: dict[str, Any]) -> None:
    """`asset_changed` 的落点（`AssetHandlers` 的 `emit` 参数就是它）。

    **这一格今天是"只记一笔"**：本仓没有事件总线（那一环已裁，`canvas/event_bus.py` 的头写着
    这笔欠账，全仓 30+ 处都是「载荷照拼、emit 做成注入点」）。所以这里**只记一条 debug**，
    不发明一条广播——画布刷新要的是同一条通道，接线时把这一格换掉即可。

    形状由 `asset_handlers.py` 的 `AssetHandlers` 拼好（四种：`created` / `updated` /
    `renamed`(+`old_path`) / `removed`(+`id`)），这里只读不判。
    """
    row = event.get("row") or {}
    logger.debug("[asset-change] %s %s", event.get("type"), row.get("path") or event.get("path"))


class WatcherSubscription:
    """监听那三条链的**装配与生命周期**（本仓唯一的装配点，见模块 docstring 那条链）。

    链的形状（事件自左向右）：

    ```
    AssetWatcher（四道前置闸 + 归一化）→ AssetEventGate（写完成闸 → 回声闸）→ AssetHandlers
    ```

    ## 为什么装配次序是"反的"（先监听、再 handler、最后闸）

    `AssetHandlers` 要拿监听器当 `runtime_ignore`（哨兵目录进出要**当场**记录/注销），
    而监听器要一个 `on_event` 回调 ⇒ 先建监听器，把回调绑在**本对象**
    的方法上；`_on_raw_event` 到调用时才读 `self.gate`，于是这段"监听器已在、闸还没在"的
    窗口不会炸（真到那一步也只是丢一条并 warn）。

    ## dispose 等"在飞事件"（本包最硬的一格）

    关停的次序是：先让监听器不再收新事件，再等已经在路上的事件全部落地，
    最后才关闸/撤销/清表。本仓没有 promise 账，等价物是 `_drain_in_flight`：
    **拿到锁 + 待发表为空**。

    ⚠️ 这一格补的是 `AssetWatcher.stop()` docstring 里那句"`join()` 就等于等在飞事件"
    **不成立**的那一半——被写完成闸按住的事件是从**定时器线程**放行的，不在 emitter 线程上，
    `join()` 等不到它。两件合起来才是完整的"停监听 + 等落地"。
    """

    def __init__(
        self,
        workspace_dir: str | os.PathLike[str],
        vault: Any,
        *,
        emit: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        """`vault` 就是 `service.vault`；`emit` 不给就落到 `record_asset_change_event`。

        一把 `RLock` 贯穿"API 写侧的标记 → 闸 → 下游 handler 写库"整条路：
        `AssetEventGate` 要求生产者与闸共用同一把锁，生产侧**必须**把同一把给进去，
        否则"生产者查了再删"与"闸的放行"会各拿一把锁赛跑。
        """
        self._workspace_dir = os.path.abspath(os.fspath(workspace_dir))
        self._lock = threading.RLock()
        # 回声表由**接线方**持有（`AssetEventGate.__init__` 的 docstring 就是这么要求的：
        # 用例里同时活着好几个 app 时，共用一张表会让 A 工作区的标记去抑制 B 的同名文件）。
        # 拿在手上还为了 `reset_volatile_watcher_state`——那个动作住在表上。
        self.echo = EchoSuppression()
        self.gate: AssetEventGate | None = None
        self.handlers: AssetHandlers | None = None
        self.watcher = AssetWatcher(self._workspace_dir, self._on_raw_event)
        self.handlers = AssetHandlers(
            vault,
            emit if emit is not None else record_asset_change_event,
            runtime_ignore=self.watcher,
        )
        self.gate = AssetEventGate(self.handlers.handle_event, echo=self.echo, lock=self._lock)

    # ── 事件入口 ─────────────────────────────────────────────────

    def _on_raw_event(self, event: AssetEvent) -> None:
        """监听器的 `on_event`：**只过闸**（闸自己拿着下游，见 `AssetEventGate` 的类 docstring）。

        `gate` 为 `None` 只在"构造器跑到一半就来了事件"时有意义（正常构造不会）——那时
        唯一安全的动作是丢掉并留一条 warn：把裸事件交给还没装配好的下游只会炸在别处。
        """
        gate = self.gate
        if gate is None:
            logger.warning(WATCHER_GATE_NOT_READY_MESSAGE)
            return
        gate.feed(event)

    # ── 生命周期 ─────────────────────────────────────────────────

    def start(self) -> None:
        """起监听。`start()` 返回 ⇒ 内核句柄已开（见 `AssetWatcher.start` 与模块 docstring）。"""
        self.watcher.start()

    def is_alive(self) -> bool:
        """监听线程还在跑吗（`start()` 过、`dispose()` 过之后为 `False`）。"""
        return self.watcher.is_alive()

    def in_flight_paths(self) -> frozenset[str]:
        """现在被写完成闸按住的路径（**在同一把锁里读**，给日志与用例看）。"""
        gate = self.gate
        if gate is None:
            return frozenset()
        with self._lock:
            return gate.pending_paths()

    def dispose(self) -> None:
        """停监听 → 等"在飞事件" → 关闸 → 取消待删 → 清回声表。（幂等，可重复调）

        次序的理由：先 `watcher.stop()`（emitter 线程 join 掉，**新事件不再进闸**），再排空
        （把已经在路上的跑完），然后才关闸/撤销/清表——反过来会把已经收了的事件丢掉，
        那正是"等落地"要避免的事。
        """
        self.watcher.stop()
        self._drain_in_flight()
        gate = self.gate
        if gate is not None:
            gate.dispose()
        handlers = self.handlers
        if handlers is not None:
            handlers.cancel_all_pending_deletions()
        # 收尾只做两件：取消待删定时器（上面那句 `cancel_all_pending_deletions()`）
        # 与清两张回声表（下面这句 `reset_volatile_watcher_state()`，它清的是
        # 期望新增表与期望删除表）。
        #
        # 本仓没有对应实现的那一部分：锚点物化表（`projectAssetReferenceMaterializations`
        # 那一族）整族未实现，理由在 `vault_echo.py` 模块 docstring 与
        # `vault_reconcile.py` 模块 docstring。
        #
        # 另有一处已知缺口：后台对账 `boot_reconcile_async` 是 daemon 线程，
        # `shutdown_workspace()` 不 join 它——关机时不等这一路跑完。取舍是：
        # 全扫可能很长，退出路径不能被它吊住；下一轮启动会从头再扫一遍，
        # 关掉时没扫完的那部分由下一轮收。
        #
        # 次序上先取消待删、再清回声表：取消动作只碰定时器，清表只碰标记，
        # 两者互不读取对方的状态，所以先后不影响结果；分开写只是让每一步的
        # 职责一眼可见。本方法也是幂等的：重复调只是再清一次空表。
        self.echo.reset_volatile_watcher_state()

    # ── 等"在飞事件"（`Promise.allSettled(pendingEvents)` 的等价物）──

    def _drain_in_flight(self) -> None:
        """排空在飞事件：**拿到锁且待发表为空**才返回。

        Why 这两句就是判据（不是猜的）：`AssetEventGate` 把**一切**都收进了同一把 `RLock`——`feed`、
        写完成闸的 `_poll_once`/`_release`、回声闸、以及**下游投递**都在锁里；放行那一刻是
        "先从待发表删掉、再在同一个临界区里投递"（`WriteCompletionGate._poll_once`）。
        ⇒ 能拿到锁、且表为空，就证明这条路上一条事件都不在：既没有"删完还没投"的缝，
        也没有"正在 handler 里跑"的事（跑着的话锁在它手上，我们拿不到）。

        Why 有上限：待发表里可能留着**永远不放行**的路径（写完成闸那条已知的哑格：轮询撞上
        瞬时 ENOENT ⇒ 那条永远不发，`asset_event_gate.py` 模块 docstring 写着）。
        无上限地等就是让退出吊死。到点打一条带路径名的 warn 再照常收尾——收尾仍然要跑，
        它比"那一条迟到的 add"重要。

        ⚠️ **到点的语义是"丢事件"，不只是"告警"**：warn 之后
        `dispose()`（本方法的下一步）会
        `write_gate.dispose()` → **摘表 + 取消那些定时器**（`asset_event_gate.py` 的
        `WriteCompletionGate.dispose`）⇒ 还卡着的待发事件**就此作废、永远不会放行**。
        上面那句"照常收尾"要按这个读：**收尾照跑，但那条事件不补发**。
        ⚠️ **还有一半：这个上限治不了"某个 handler 一直不返回"**——判据要拿那把共享锁，
        而锁在跑着的 handler 手上 ⇒ 连 `pending_paths()` 都读不到，deadline 根本轮不上判断
        （同一段 Why 里那句"跑着的话锁在它手上，我们拿不到"的另一面）。5s 上限只覆盖
        "表里有路径但没人放行"那一格。
        """
        gate = self.gate
        if gate is None:
            return
        deadline = time.monotonic() + WATCHER_DRAIN_TIMEOUT_MS / 1000.0
        while True:
            with self._lock:  # 与闸/下游同一把：读表与"表空"判据是**原子**的
                stuck = gate.pending_paths()
            if not stuck:
                return
            if time.monotonic() >= deadline:
                logger.warning(
                    "%s（%d 条）：%s",
                    WATCHER_DRAIN_TIMEOUT_MESSAGE,
                    len(stuck),
                    ", ".join(sorted(stuck)),
                )
                return
            time.sleep(WATCHER_DRAIN_POLL_INTERVAL_MS / 1000.0)


# 进程级那一个订阅。Why 是单例（与 `undo.trash_buffer.workspace` 同一种绑定）：本仓没有
# DI 容器，一进程一工作区，"注进来的那一份"就是"进程里唯一的那一份"。
# 一个工作区起两个监听器 = 同一个文件两条事件（第二份 subscription 会各自写库）。
_subscription: WatcherSubscription | None = None
_subscription_lock = threading.Lock()

# 进程级那一份服务：关机路径要够到 `service.vault_store` / `service.index_recovery`，
# 而 `shutdown_workspace()` **刻意不收参数**（理由在它的 docstring 里）。由
# `boot_workspace` 绑上（"工作区打开之后"那一刻），与上面那个 `_subscription` 同一种绑定。
# 类型是 `Any`：它只被 `getattr` 读两个属性（用例里递进来的替身也照收）。
_workspace_service: Any | None = None


def start_workspace_watcher(service: Any) -> WatcherSubscription:
    """第 2 步：起监听（**必须排在 `boot_workspace` 之前**：先起监听、后全扫）。

    幂等：已经有一份活着就返回它（不另起第二条链）。

    起不来**不降级**：先收掉半截链，再抛
    `VAULT_WATCHER_START_FAILED_TEMPLATE`。Why 比"warn 一句继续跑"好：没有监听的库在盘上
    被改了它一无所知——那种状态比起不来更危险，而这是启动期，喊出来让调用方决定。
    """
    global _subscription
    workspace_dir = str(service.workspace_dir)
    with _subscription_lock:
        if _subscription is not None:
            return _subscription
        subscription = WatcherSubscription(workspace_dir, service.vault)
        try:
            subscription.start()
        except Exception as error:  # noqa: BLE001 —— 收半截链后**把错误抛出去**（不是吞掉）
            try:
                subscription.dispose()
            except Exception as cleanup_error:  # noqa: BLE001 —— 清理失败不能盖住真错因
                logger.warning("[asset-watcher] cleanup after a failed start failed: %s", cleanup_error)
            raise RuntimeError(
                VAULT_WATCHER_START_FAILED_TEMPLATE % (workspace_dir, error)
            ) from error
        _subscription = subscription
    logger.info("[asset-watcher] watching %s", workspace_dir)
    return subscription


def dispose_workspace_watcher() -> None:
    """第 8 步：停监听并等"在飞事件"跑完（与起点成对；**幂等**，没起过就是空操作）。

    **先摘牌再收**：收的过程中若还有人调 `start_workspace_watcher`，它会新起一条干净的链，
    而不是拿到一条正在被拆的。异常只 warn——退出路径上不该被一次收尾失败炸掉
    （同 `shutdown_workspace` 的口径）。
    """
    global _subscription
    with _subscription_lock:
        subscription = _subscription
        _subscription = None
    if subscription is None:
        return
    try:
        subscription.dispose()
    except Exception as error:  # noqa: BLE001 —— 退出路径，异常只落日志
        logger.warning("[asset-watcher] dispose failed: %s", error)


def current_watcher_subscription() -> WatcherSubscription | None:
    """现在活着的那一份（没有就是 `None`）。

    给两种调用方：用例，以及**将来 API 写侧那两个生产者口**（`expect_add` / `expect_unlink`
    的四个调用点与"四步不合并"的理由，见 `AssetEventGate.expect_unlink` 的 docstring）。
    那两个调用点在 `file_ops.py` / `upload_commit.py` 里——**本包不许碰它们**。
    """
    return _subscription


def _log_vault_index_size(service: Any) -> None:
    """开机打一行「库多大」（两次可对比）。

    观测值走 `VaultStore.index_size_bytes()`（PRAGMA 乘积，含 WAL 未 checkpoint 的账）。
    失败只 warn——**观测值永远不许挡启动**；单元桩没有 `vault_store` 时跳过（debug）。
    """
    store = getattr(service, "vault_store", None)
    if store is None:
        logger.debug("[db] vault index size skipped: service has no vault_store")
        return
    try:
        size = store.index_size_bytes()
    except Exception as error:  # 防御：观测值失败只降级成 warn，绝不挡启动
        logger.warning("[db] vault index size reading failed: %s", error)
        return
    logger.info("[db] vault index size: %s path=%s", format_database_size(size), store.index_path)


def boot_workspace(service: Any) -> None:
    """四件启动钩子——**顺序是承重的**（见模块 docstring 那张表）。

    `service` 是 `app.state.canvas_service`（走 `app.state`，
    与 `routers/assets_reconcile.py` / `routers/undo.py` 同一个形状）。它给两样：
    工作区根（`workspace_dir`）与资产库（`vault`）。
    """
    global _workspace_service
    # ★ 进程级绑定：关机路径要够到 `service.vault_store` / `service.index_recovery`
    # ——`shutdown_workspace()` **刻意不收参数**（与这里的不对称是有意的，见它的 docstring），
    # 而"工作区打开之后"就是这个时刻。与 `_subscription` / `undo.trash_buffer.workspace`
    # 同一种绑定（本仓没有 DI 容器，一进程一工作区）。
    _workspace_service = service
    workspace_dir = str(service.workspace_dir)

    # ★ 库大小观测值：纯读、无次序约束；两次开机可对比。
    _log_vault_index_size(service)

    # ②③ 进程级恢复与清理（启动时先后各 await 一次）。
    # 两件都写盘 ⇒ 必须在 ① 之前做完：先恢复再全扫。
    _warn_only(
        recover_upload_commit_journals,
        UPLOAD_COMMIT_RECOVERY_INCOMPLETE_MESSAGE,
        workspace_dir,
        service.vault,
    )
    _warn_only(
        prune_abandoned_staged_uploads,
        PRUNE_ABANDONED_STAGED_UPLOADS_FAILED_MESSAGE,
        workspace_dir,
    )

    # ④ 把工作区绑给撤销这一侧的进程级单例，然后跑启动扫。
    # Why 绑在单例上：撤销这一侧的进程级单例要读到当前工作区，
    # 而本仓没有 DI 容器 ⇒ 与 `set_undo_vault` 同一种做法，走进程级绑定。
    undo.trash_buffer.workspace = service
    # ★ 生产绑定：绑 workspace 的**同一处**绑 vault（`set_undo_vault` 同时设
    # `_undo_vault` 与 `trash_buffer.assets`，一个口两条消费者）。
    # Why 必须在 boot：首次 10 秒到期 `promote` 与启动/关闭那两次 `scanResiduals`
    # 都不经过撤销请求——只靠 `routers/undo.py` 请求期绑的话，那时 `assets` 仍是
    # `None`，文件离开后资产行不会被清（幽灵行）。
    # Why 在 `_spawn_daemon` 之前：启动扫自己也会清行，线程一起来就要读得到这个口。
    undo.set_undo_vault(service.vault)
    _spawn_daemon(
        lambda: asyncio.run(undo.trash_buffer.on_module_init()),
        TRASH_BUFFER_STARTUP_SCAN_THREAD_NAME,
    )

    # ① 全扫：**非阻塞**（daemon 线程）、失败只 warn，两处语义都在 `boot_reconcile_async` 里。
    # 放在最后：它要求"工作区打开、库与监听都建好之后"（`vault_reconcile.py` 的接线要求）。
    boot_reconcile_async(lambda: run_reconcile_locked(service.vault, workspace_dir))


def shutdown_workspace_index() -> None:
    """关机前的**索引收尾**：`IndexRecovery.prepare_shutdown()` → `VaultStore.close()`。

    它在 `shutdown_workspace()` 里**新增**一跳：备份索引，然后关连接。
    本仓只有**单向路径**——一个 store、没有跨进程协商的对手方：
    `token` / `shutdownFence` / `cancel` 这套东西没有对手方，不需要。
    顺序固定为：等完在途写 → 备份 → `query_only = ON` → 关连接；
    这四个动作都在本进程内，没有要向外部进程交代的状态。

    次序与"为什么要它"：
    ① `prepare_shutdown()` 先在 `write_lock` 里等"在途写"跑完，再备份（strict）并
       **`PRAGMA query_only = ON`**——这就是"**先静默写者、再关库**"
       （两条规矩写在 `vault_store/repo.py` 的 `write_transaction` docstring 末）；
    ② 再 `close()`（先 `wal_checkpoint(TRUNCATE)` 再关连接，幂等）。

    **幂等靠"先摘牌再收"**（与 `dispose_workspace_watcher` 同一个形状）：退出路径确实会被
    跑两遍（信号处理器与 `main` 的 `finally` 各一次），而这里**必须自己认掉第二遍**——
    `prepare_shutdown` 的 `sealed_backup` 早退那一条**兜不住**它：
    早退分支还要比一次"索引内容哈希"，而第一遍的 `close()` 会做 `wal_checkpoint(TRUNCATE)`
    （`vault_store/store.py` 的 `VaultStore.close`）——**WAL 一截断，索引文件的字节就变了** ⇒ 第二遍早退会把
    `index-identity-changed-backup-preserved` 当"索引被换掉了"喊出来（本包核对：
    不摘牌连调两次，第二次必留两条 warn）。**摘牌之后第二遍是干净的空操作。**

    **失败只 warn**：与 `dispose_workspace_watcher` / ④ 的关闭扫同一条口径——退出路径上
    不该被一次收尾失败炸掉（但**不许静默**：异常文本照进日志）。备份失败了仍然要
    `close()`：不然这条连接会攥着库文件活过进程。
    """
    global _workspace_service
    service, _workspace_service = _workspace_service, None
    if service is None:
        return  # 没跑过 `boot_workspace`（或被测例替身顶掉）⇒ 没绑工作区就早返回，
        # 也含"这一个进程已经收过了"（上面那句摘牌）
    store = getattr(service, "vault_store", None)
    if store is None:
        logger.warning("[vault-index] the bound workspace has no index store; shutdown backup skipped")
        return
    recovery = getattr(service, "index_recovery", None)
    if recovery is not None:
        try:
            recovery.prepare_shutdown()
        except Exception as error:  # noqa: BLE001 —— 退出路径，异常只落日志（照 ④ 的口径）
            logger.warning("[vault-index] shutdown backup failed: %s", error)
    else:
        logger.warning("[vault-index] no index recovery handle; shutdown backup skipped")
    try:
        store.close()
    except Exception as error:  # noqa: BLE001 —— 同上：关不掉也得让退出流程走完
        logger.warning("[vault-index] closing the index store failed: %s", error)


def shutdown_workspace() -> None:
    """④ 的关闭扫——**await**。

    Why 这里 await（而启动那边 fire-and-forget）：关闭可以等，
    要的是把文件移进回收站那次调用**在进程退出之前完成**，否则残留下一轮又会被扫到。

    **不收参数**（与 `boot_workspace` 不对称是有意的）：工作区是 `boot_workspace` 绑在单例上的，
    这里**不重复绑**——`on_application_shutdown` 第一句就是读单例上那个 `workspace`，
    没绑就早返回。没跑过 boot 时它照样早返回，
    **那是本方法有意支持的一支**（工作区是可选的）。

    ★ **索引收尾那一跳排在最前**：`shutdown_workspace_index()`（关机前备份 + 关库）。
    次序理由与 `dispose_workspace_watcher()` → `shutdown_workspace()` 那一对同源——
    **先静默写者，再关库**：`boot_workspace` 起的全扫是 daemon 线程，这里的
    `prepare_shutdown()` 先在 `write_lock` 里等它的在途写跑完，然后 `query_only = ON`。
    """
    shutdown_workspace_index()
    try:
        asyncio.run(undo.trash_buffer.on_application_shutdown())
    except Exception as error:  # noqa: BLE001 —— 只 warn，不许把退出路径炸掉
        logger.warning("[trash-buffer] shutdown scanResiduals failed: %s", error)


WEB_DIST_ENV: Final = "STARDUST_WEB_DIST_DIR"

# ── 日志 ──────────────────────────────────────────────────────────────
#
# 照 `mcp_server.__main__` 同款（env 可调、缺省 INFO、拼错退回缺省并留痕）。
# **Why 必须配这一下**：`uvicorn.run` 的 LOGGING_CONFIG 只接 `uvicorn*` 三个
# logger，root 停在 WARNING ⇒ 应用 logger 的 INFO 全被丢掉，只剩 `lastResort`
# 把 WARNING+ 裸打到 stderr（核对：真服务收下 85 条 WS 连接、连
# `[ws] Client connected` 这类 INFO 一条都不落——运维排障等于瞎）。
#
# ★ 这一格从"只接 stderr"扩成"**stderr ＋ 落盘**"。
# 实体（位置/轮转/脱敏/非阻塞）搬进 `server/logging_setup.py`，入口只留一跳——后续的
# 追踪号、崩溃判定、诊断包都挂在那个模块上。`LOG_LEVEL_ENV` 走上面的转发导入
# （env 契约的名字、既有用例与文档指的都是 `entry.LOG_LEVEL_ENV`），所以它照旧可读。


def _configure_logging() -> None:
    """把应用日志接到 stderr **并落盘**（级别 env 可调、位置 env 可配）。`main()` 开头调一次。

    实现全在 `server.logging_setup.configure_logging`（那一件的 docstring 写着落点、
    轮转、脱敏与非阻塞队列的理由）。
    """
    configure_logging()


# 日志链没起来时那一条 debug：崩溃判定整组跳过（不许静默，但也不该是 warn 噪音——
# pytest／嵌入式运行环境每次启动都会走到这一支，而那一支本来是**正常**的）。
CRASH_WATCH_OFF_MESSAGE: Final = (
    "[crash] no log file chain is up; crash detection and the run state are off"
)


def _crash_trace_dir() -> Path | None:
    """崩溃留痕的落点＝**日志链今天真的写盘的那个目录**（`current_log_file()` 的父级）。

    Why 判据是它、不是 `resolve_log_dir()`：后者**总能猜出一个路径**（env／`%APPDATA%`／
    家目录三条退路），而"这条链今天到底写没写盘"只有 `current_log_file()` 知道（文件 handler
    起不来时它是 `None`）。本文件是留痕、不是猜谜：**没有落点就不写**——早先一个版本往用户真
    日志目录里灌了 33 KB 测试噪音，那正是"没判据也写"的代价。副作用之一：pytest 与嵌入式
    嵌入式运行环境（root logger 已被别处配过、又没人点名 `STARDUST_LOG_DIR`）里崩溃三跳自然跳过。

    失败取不到也算没落点（`current_log_file` 只读进程内那份 target，不碰盘）。
    """
    log_file = current_log_file()
    if log_file is None:
        return None
    return log_file.parent


# ── `/canvas-api` 前缀：同一段字面量出现在"判前缀"与"剥前缀"两处 ──────────
# 抽成常量：分开写字面量迟早漂（下面 `startswith` 与切片各要一次）。
CANVAS_API_PREFIX: Final = "/canvas-api"
_CANVAS_API_PATH_PREFIX: Final = f"{CANVAS_API_PREFIX}/"
_HTTP_SCOPE: Final = "http"


class _StripCanvasApiPrefix:
    """把 `/canvas-api/<path>` 改写成 `/<path>`——**纯 ASGI，不创建子任务**。

    ## Why 不是 `@app.middleware("http")`

    那个装饰器的实身是 `BaseHTTPMiddleware`：它的 `call_next` 用 anyio 任务组跑下游
    （`starlette/middleware/base.py` 里那句 `task_group.start_soon(coro)`），子任务里
    `set` 的 contextvar **不会**流回父任务；而 uvicorn 的 access 行是在父任务
    （`run_asgi` 任务）的 `send(http.response.start)` 里打的
    （`uvicorn/protocols/http/httptools_impl.py` 的 `RequestResponseCycle.send`）。

    ⇒ 本层在追踪中间件（`server/request_trace.py`）**外面**时，请求号被隔在子任务里，
    生产日志的 `uvicorn.access` 恒为 `[req:-]`——用户拿响应头的号 grep 一条都找不到
    （真机核对：响应头有号、应用行有号、access 行 `-`）。

    本层只改 `scope["path"]`／`raw_path`，**不读 body、不短路**，没有任何理由付出一个
    任务边界。写成纯 ASGI 后，整条链在同一个任务里，号自然落到 access 行上。

    ## Why 只吃 http scope

    与 `BaseHTTPMiddleware` 同口径——`BaseHTTPMiddleware.__call__` 对非 http
    原样放行（`starlette/middleware/base.py` 开头那个 `if scope["type"] != "http"`）。
    WS 前缀不在本文件范围内。
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == _HTTP_SCOPE:
            path = scope.get("path", "")
            if path.startswith(_CANVAS_API_PATH_PREFIX):
                stripped = path[len(CANVAS_API_PREFIX):] or "/"
                scope["path"] = stripped
                if "raw_path" in scope:
                    scope["raw_path"] = stripped.encode("utf-8")
        await self.app(scope, receive, send)


class _WebSafeStaticFiles(StaticFiles):
    """静态面挡住走错门的 WS 握手（`install_web_serving` 专用）。

    **Why**：Starlette `StaticFiles.__call__` 第一句是
    `assert scope["type"] == "http"`——WS 打到没有 WS 路由的路径时断言抛错，
    被 `ServerErrorMiddleware` 折成 **HTTP 500**（观感＝"服务器坏了"），而真相
    是"这儿没有 WS 路由"（核对复现）。非 http scope 直接按 ASGI 规矩
    `close`：uvicorn 会翻成**握手被拒**（403 语义），不再污染 500 面。
    """

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1000})
            return
        await super().__call__(scope, receive, send)


def install_web_serving(app: Any) -> None:
    """前端静态伺服 + `/canvas-api` 前缀剥离（生产入口独有的一段装配）。

    **Why 不在 `create_app`**：那是路由装配面的固定形状——路由表被 wiring 家族逐对象计数、
    405/404 语义被合同测试钉住；挂 catch-all mount 当场搅乱两样（核对 36 条
    回归红）。生产入口独有的一段装配，落在这里。

    两件：
    ① `STARDUST_WEB_DIST_DIR`（缺省 `web/dist`）存在时挂 StaticFiles(html=True)
       ——目录不存在则一个 mount 都不加（dev 行为零变化）；
    ② `/canvas-api/<path>` 剥前缀转 `/<path>`——前端 base 与 vite dev 代理
       同一个形状，前端零改动。同源：零 CORS、零代理层、WebView2 指一个端口。
    """
    dist_dir = os.environ.get(WEB_DIST_ENV)
    web_dist = (
        Path(dist_dir)
        if dist_dir
        else Path(__file__).resolve().parents[2] / "web" / "dist"
    )

    # ★ 必须走纯 ASGI（不是 `@app.middleware("http")`）：本层在追踪中间件外面，
    #   `BaseHTTPMiddleware` 会把下游丢进 anyio 子任务，请求号（contextvar）流不回
    #   父任务 ⇒ access 日志恒为 `[req:-]`（真机核对，见类 docstring）。
    app.add_middleware(_StripCanvasApiPrefix)

    if web_dist.is_dir():
        app.mount("/", _WebSafeStaticFiles(directory=web_dist, html=True), name="web")


def main(
    workspace: Path,
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
) -> None:
    """起网关：建 app → 起监听 → boot 四件 → 占住退出信号 → 跑 uvicorn → 优雅退出时停监听、跑关闭扫。

    用法：

    ```powershell
    .\\.venv\\Scripts\\python.exe -c "from pathlib import Path; from server.entry import main; main(Path(r'<工作区目录>\\canvas.json'))"
    ```
    """
    # ★ 第一件事：配日志——后面每一步（拒启、boot、连接）的 INFO 都指着它可见。
    _configure_logging()
    # ★ 工作区单实例锁（工作区级锁为主）：
    #   位置＝日志链之后、`create_app` 之前——`create_app` 一开始就建目录／开库／迁移，
    #   锁必须早于它；拒启时先把日志链排空，那行人话才落得了盘。
    try:
        lock_handle = acquire_workspace_lock(Path(workspace).parent)
    except WorkspaceInstanceBusyError as error:
        logger.error("%s", error)
        try:
            shutdown_logging()
        except Exception as shutdown_error:  # noqa: BLE001 —— 退出路径
            logger.warning("[logging] shutting the log chain down failed: %s", shutdown_error)
        raise SystemExit(EXIT_CODE_WORKSPACE_BUSY) from None
    try:
        _run_locked(workspace, host=host, port=port)
    finally:
        # 放锁是整个 main 的最后一步（含 shutdown_logging 之后）——拒启路径不进这里。
        release_workspace_lock(lock_handle)


def start_managed_runtime(app: Any) -> None:
    """随生产网关发起托管 ComfyUI 启动；未安装/已在跑由管家幂等收口。

    Why 挂在 entry 而不是运行时面板：面板只有用户打开偏好页才挂载，等它发 start
    就必然变成「每次还要手动启动」。这里只发动作、不等待就绪，网关首屏不被
    冷启拖住；同一个 app.state 实例随后供状态路由与 lifespan 关停复用。
    """
    manager = ComfyUiRuntimeManager()
    app.state.comfyui_runtime_manager = manager
    try:
        action = manager.start()
    except RuntimeManagerError as error:
        # 自动启动失败不能拖垮整个网关；状态口仍可读，后台/日志保留真因。
        logger.warning("托管 ComfyUI 自动启动未受理：%s", error)
        return
    logger.info("托管 ComfyUI 自动启动已受理：%s", action)


def _run_locked(
    workspace: Path,
    *,
    host: str,
    port: int,
) -> None:
    """`main` 的锁内部分（取锁/放锁在 `main` 里）。"""
    # ★ 工作流库单写者启动检查（启动检查、不拒启）：
    #   拿不到标记就写一份；看到另一个活进程（或问不出死活）持有同一库 ⇒ 只警告。
    check_workflow_library_single_writer()
    # ★ 崩溃判定（0b）与"本次运行已开始"（0b）——三跳之一二。
    #   位置＝日志链起来之后立刻（崩溃那行才有文件链可写）；落点＝日志链真正写盘的那个目录
    #   （链没起来就是 None ⇒ 整组跳过，`_crash_trace_dir` 的 Why 写着为什么不许猜一个）。
    #   ★ 次序承重：**先判后标**——先标的话，新状态会盖掉上一轮那份证据，崩溃再也判不出来。
    crash_dir = _crash_trace_dir()
    if crash_dir is None:
        logger.debug(CRASH_WATCH_OFF_MESSAGE)
    else:
        detect_previous_crash(crash_dir)
        mark_run_started(crash_dir)
    # ★ 拒启的**翻译点**：抛点 = `entry.main` 的 `create_app(...)`
    # 那一句，翻成一条人话错误。`create_app` 里那一段（开库前段闸 → 开库 → 迁移层 →
    # 开库后段闸 → 绑身份）拒启时抛的是三类**带机器码**的类型；在这里套上
    # `VAULT_INDEX_START_FAILED_TEMPLATE` 的形状（与 `start_workspace_watcher` 的
    # `VAULT_WATCHER_START_FAILED_TEMPLATE` 同一套形状）：**起不来不降级**，喊出来让调用方决定。
    # cause 链上原样挂着原来那个类型与 marker（`[workspace_database_recovery_required]` /
    # `[vault_migration_refused]` / `[workspace_database_not_ours]`），排障时还能 grep。
    try:
        app = create_app(Path(workspace), generation_recovery=True)
    except VAULT_INDEX_START_FAILURES as error:
        logger.error(VAULT_INDEX_START_FAILED_TEMPLATE, workspace, error)
        raise RuntimeError(
            VAULT_INDEX_START_FAILED_TEMPLATE % (workspace, error)
        ) from error
    # ★ 生产装配：前端静态 + /canvas-api 前缀剥离（create_app 保持路由装配面纯净）
    install_web_serving(app)
    # 托管运行时：已装运行时随网关启动；`start()` 只受理后台动作，不在这里等 ComfyUI 冷启。
    start_managed_runtime(app)
    service = app.state.canvas_service
    # ★ 监听起点：**必须**在这一行——先起监听、再跑全扫，
    #   而 `boot_workspace` 里那三件全都写盘。中间**没有互斥**：重叠在两侧都无害
    #   （`add` 撞上已有行只是重新入册、不发 `created`）。
    start_workspace_watcher(service)
    boot_workspace(service)
    install_shutdown_handlers()
    try:
        # ★ `log_config=None` ⇒ uvicorn **不再**按它自带的
        #   那份 dictConfig 给 `uvicorn`／`uvicorn.error`／`uvicorn.access` 装自己的
        #   handler（那份配置里这几个 logger 是 `propagate: False`，行只到 stderr、
        #   进不了文件链）。交出去之后它们走 root ⇒ 与应用日志**同一条链**（文件＋stderr，
        #   脱敏与追踪号两个过滤器也都挂在那条链上），access 行这才算真正并入日志面。
        #   它仍会把这三个 logger 的级别设成 INFO（`uvicorn.Config.configure_logging`），
        #   所以 access 行不会继续被"logger 级设成 WARNING"那种情况挡掉。
        uvicorn.run(app, host=host, port=port, log_config=None)
    finally:
        # ★ 监听停点：与起点成对。**先停监听（等"在飞事件"跑完），再跑 ④ 的关闭扫**——
        #   判据：断掉事件源之后，最后那趟回收站清扫自己的动作不会再变成事件。
        #   两个收尾动作各自幂等，先后只影响"清扫会不会再产生事件"。
        #   用 `finally` 而不是顺序调用：`uvicorn.run` 抛了也要收（`scan_residuals` 幂等，
        #   "多扫一次"没有代价）。
        #
        # ⚠️ **信号退出这一路走不到这里**（uvicorn 收尾时会重新抛信号、进程就地终止，
        #   见 `install_shutdown_handlers` 的 Why）——那一路由上面装的处理器先接住：
        #   它把信号吃掉、让 `uvicorn.run` 能返回，清扫**落到这里**这一次（真跑已证）。
        #   要撤掉这条，`test_信号退出这一路也收残留` 会红。
        dispose_workspace_watcher()
        shutdown_workspace()
        # ★ 落"干净退出"标记（落点 `.stardust/gateway-shutdown.marker`）。
        # 位置＝`shutdown_workspace()` 之后、`mark_clean_exit` 之前。标记**只喂日志**：下一轮
        # 启动见到它 ⇒ 不喊 unclean；缺席且有在途记录 ⇒ 一条 warn。写失败只 warn，不挡退出。
        # 它记录的是"上一次运行正常收尾"，不是业务数据，所以坏了也不影响下一次启动。
        from engines.generation_shutdown import write_shutdown_marker

        write_shutdown_marker(Path(workspace).parent)
        # ★ 落"干净退出"标记——三跳之三，**判据就是"进到了这个
        #   `finally`"**（`taskkill /F`／断电／`os._exit` 都不走它 ⇒ 下一轮读状态时天然判为崩溃，
        #   `crash_watch.py` 模块 docstring 那节）。次序两格：
        #   ① 排在 `dispose_workspace_watcher()`／`shutdown_workspace()` **之后**——那两跳自己的
        #      warn 也是"这次运行"的一部分，标记要等它们跑完才算数（这两跳各自吞自己的异常，
        #      收尾失败只 warn：那是"收尾里有一步没干好"，不是"进程异常终止"，两条不同的事）。
        #   ② 排在 `shutdown_logging()` **之前**——它自己万一要 warn（比如状态文件写不动），
        #      那一行也得落进文件链；排到后面就丢在队列外了。
        #   落点与 0b 同一份（同一个 `crash_dir`）：链没起来时这一跳同样跳过。
        #   ★ 本文件永不抛（crash_watch 那条规矩），所以这里不需要 try。
        if crash_dir is not None:
            mark_clean_exit(crash_dir)
        # ★ 最后一件：把日志这条链**排空再收掉**。理由：退出那一刻已入队未落盘的几条，
        #   正是后面崩溃判定／诊断包最需要的那几行。
        #   排空动作放在进程退出前，记录才不会随监听线程一起消失。
        #   Why 排在最末：`shutdown_workspace()` 里那些 warn（关库失败、备份失败）与监听停点
        #   的 warn 都是要留证据的行，它们**先入队**，这里再把队列写完（`QueueListener.stop()`
        #   的哨兵排在已入队记录之后）；排到它前面就会把最后几行丢在队列里——进程一退，
        #   daemon 监听线程跟着消失，队列里的记录没人写。
        #   Why 兜异常：与上面两件同一条口径——退出路径不该被一次收尾失败炸掉（但不静默）。
        try:
            shutdown_logging()
        except Exception as error:  # noqa: BLE001 —— 退出路径，异常只落日志
            logger.warning("[logging] shutting the log chain down failed: %s", error)


def install_shutdown_handlers() -> dict[int, Any]:
    """占住 SIGINT / SIGTERM / SIGBREAK：收到时先收残留，再按默认动作退出。

    Why 非这样绕不可（**本包核对，不是推的**）：`uvicorn.run` 在信号退出下**不返回**——
    `uvicorn.Server.serve()` 是 `with self.capture_signals(): await self._serve()`
    （见 uvicorn 的 `Server.serve`），而 `capture_signals` 退出时会把捕获到的信号
    `signal.raise_signal(...)` **重新抛一次**（见 uvicorn 的 `Server.capture_signals`），默认动作就是就地
    终止进程。于是挂在 `uvicorn.run` 后面的 `finally` 永远跑不到——核对形态：起服务后发
    CTRL_BREAK，`main()` 里三段打印一行未出现，uvicorn 自己的日志停在
    `Finished server process`。正常退出路径必须自己接住这个信号，
    否则收尾永远跑不到。

    Why 装三个而不是只装 `SIGINT`：退出应用时不止一个信号会来；这个网关
    没有窗口，退出手段就是信号。`SIGBREAK` 只有 Windows 有，取不到就跳过。

    Why 处理器第一句先把三个信号恢复成默认：给"再按一次强退"留路——清扫是脏活
    （要碰回收站/盘），万一它卡住，用户必须还能用第二次 Ctrl+C 直接干掉进程。

    Why 处理器**不总是**自己扫（核对踩出来的第二格）：`capture_signals` 的
    `raise_signal` 是在 `asyncio.run(self.serve(...))` 的**里面**抛的，此刻主线程上
    **有一个在跑的 event loop** ⇒ 处理器里调 `asyncio.run` 当场报
    `asyncio.run() cannot be called from a running event loop`（真跑日志里就是这一条）。
    所以：跑在 loop 里时，处理器只负责**把信号吃掉**、让 `uvicorn.run` 能返回，
    清扫交给 `main()` 的 `finally`（真跑已证那条路会跑到）；不在 loop 里时（比如信号
    落在启动期或 finally 期）才自己扫。

    Returns:
        `{signum: 装之前那个处理器}`，装不上的不进这个字典。**调用方可以据此恢复**
        （测试用）；生产路径上不需要恢复。
    """
    # 信号只能装在主线程（uvicorn 自己也是这条判据）。
    if threading.current_thread() is not threading.main_thread():
        logger.warning("not the main thread; the shutdown sweep stays on the signal default")
        return {}
    replaced: dict[int, Any] = {}

    def _sweep_then_default(signum: int, frame: Any) -> None:
        for installed_signum in replaced:
            signal.signal(installed_signum, signal.SIG_DFL)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            logger.info("exit signal %s: sweep handed to main()'s finally", signum)
            return
        logger.info("exit signal %s: sweeping trash-buffer residuals", signum)
        shutdown_workspace()

    for name in SHUTDOWN_SIGNAL_NAMES:
        signum = getattr(signal, name, None)
        if not isinstance(signum, int):  # 这个平台没有它（SIGBREAK 在 POSIX 上就没有）
            continue
        try:
            replaced[signum] = signal.signal(signum, _sweep_then_default)
        except (ValueError, OSError) as error:  # 非主线程 / 平台不认这个信号
            logger.warning("could not install the shutdown sweep handler for %s: %s", name, error)
    return replaced


__all__ = [
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "LOG_LEVEL_ENV",
    "PRUNE_ABANDONED_STAGED_UPLOADS_FAILED_MESSAGE",
    "SHUTDOWN_SIGNAL_NAMES",
    "TRASH_BUFFER_STARTUP_SCAN_THREAD_NAME",
    "UPLOAD_COMMIT_RECOVERY_INCOMPLETE_MESSAGE",
    "VAULT_INDEX_START_FAILED_TEMPLATE",
    "VAULT_INDEX_START_FAILURES",
    "VAULT_WATCHER_START_FAILED_TEMPLATE",
    "WATCHER_DRAIN_POLL_INTERVAL_MS",
    "WATCHER_DRAIN_TIMEOUT_MESSAGE",
    "WATCHER_DRAIN_TIMEOUT_MS",
    "WATCHER_GATE_NOT_READY_MESSAGE",
    "WatcherSubscription",
    "boot_workspace",
    "current_watcher_subscription",
    "dispose_workspace_watcher",
    "install_shutdown_handlers",
    "main",
    "record_asset_change_event",
    "shutdown_workspace",
    "shutdown_workspace_index",
    "start_workspace_watcher",
]
