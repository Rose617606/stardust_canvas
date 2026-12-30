"""备份轮转与隔离区。

两个目录语义相反，搞混就是事故：

- `canvas-backups/`          被替换前的**好**旧状态（恢复点）
- `canvas-backups/rejected/` 差点覆盖它的**坏**入站候选（证据用）

一份装错了内容的"备份"，在恢复的人眼里就是一份合法的恢复点——那比没有备份更坏。

轮转规则：按文件名字典序（即时间序）从最旧开始删，直到 ≤ 上限；本次新备份不可删；
超限仍装不下则只告警、保留最新。
"""

import json
import logging
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import json_finite
from .constants import (
    BACKUP_DIR_NAME,
    BACKUP_TEMP_PREFIXES,
    MAX_BACKUP_BYTES,
    MAX_BACKUPS,
    MAX_QUARANTINE_BYTES,
    MAX_QUARANTINED_SNAPSHOTS,
    QUARANTINE_DIR_NAME,
    STALE_BACKUP_TEMP_AGE_MS,
)
from .durable_write import create_durable_copy_file, replace_durably
from .models import CanvasFile

logger = logging.getLogger(__name__)

# 证据文件名里"入站节点数读不出来"的占位符。
# Why 不用 0：那是把"形状读不出来"写成了"候选里没有节点"——证据文件的名字恰恰是
# 最不该说谎的地方，读名字的人（排障时）没有第二条线索去校验它。
_UNREADABLE_COUNT = "unknown"

# 临时文件名的前缀取自 BACKUP_TEMP_PREFIXES：将来按前缀清扫陈旧临时文件的那把
# 扫帚认的就是它。（本模块不做清扫，STALE_BACKUP_TEMP_AGE_MS 属后续任务。）
_TEMP_PREFIX = BACKUP_TEMP_PREFIXES[0]


def _js_json_value(value: Any) -> Any:
    """落盘 JSON 的口径：**非有限数（`NaN` / `±Infinity`）写成 `null`**。

    证据文件是"给排障的人读回来的证据"，所以它必须**真能被读回来**：
    `json.dumps` 默认 `allow_nan=True`，写的是**字面量 `NaN`**——那不是合法
    JSON，任何严格解析器当场报语法错误。
    一份读不回来的"证据"，与没有证据是同一种东西。

    本仓的 JSON 落盘路径不会产出坏 JSON：序列化前先过本函数，
    再按两空格缩进写出。直接按 Python 默认写就会分岔。

    ## 为什么规则放在 `canvas/json_finite.py`

    这条规则之前有三份同源实现（本模块、`persistence` 与
    `plugin_storage._js_number_shape`），谁也不 import 谁：改一处不提醒另两处，
    而且当时没有交叉断言——"三处行为一致"只是三份拷贝当时的巧合。
    现在规则与递归形状都在 `canvas/json_finite.py`（一个**叶子**模块，只 import
    `math` / `typing`，不会把 `persistence` 这条边带进来）。本函数是一行转发，
    **行为不变**。
    """
    return json_finite.finite_json_value(value)


def _timestamp_stamp(now: datetime) -> str:
    """文件名里的时间戳：UTC、定宽、以 Z 结尾。

    Why 不能直接用 `isoformat()`：目标形状是 UTC、毫秒、定宽的 ISO 串，
    `isoformat()` 的本地时区/微秒位数都不对（对 aware 时间给 "+00:00"，
    把冒号与点转横线后成 "+00-00"；对 naive 时间连时区都不给）。
    所以显式归一到 UTC 再定宽格式化：naive 时间按本机时区理解
    （`astimezone` 的既定语义），再转成 UTC。定宽（`%f` 恒为六位）是承重的：
    轮转按文件名字典序淘汰，靠的就是"字典序 == 时间序"。

    分隔符全用横线是因为冒号在 Windows 文件名里非法。

    Why 毫秒**取三位**：目标形状 `2026-09-20T12-34-56-789Z` 恒为三位毫秒；
    Python 的 `%f` 是六位，`...-56-789000Z` 与它**不等长**，任何按名字做
    匹配/对账的地方都会错开一格。
    """
    utc = now.astimezone(timezone.utc)
    return utc.strftime("%Y-%m-%dT%H-%M-%S-") + f"{utc.microsecond // 1000:03d}Z"


def backup_file_name(now: datetime, uuid8: str, suffix: str) -> str:
    """形如 canvas-<ts>-<uuid8>-<suffix>.json。"""
    return f"canvas-{_timestamp_stamp(now)}-{uuid8}-{suffix}.json"


def plan_backup_pruning(
    entries: list[tuple[str, int]],
    *,
    max_count: int,
    max_bytes: int,
    protected_name: str,
) -> list[str]:
    """返回该删的文件名列表（从最旧开始）。protected_name 永不删。

    受保护项**不是删除终止点**：跳过它继续删更旧的（不是 `break`）。轮转的顺序契约
    是"从最旧开始"——在**已按名字排序**的列表上取第一个非保护项，它就是最旧的可删项；
    只剩受保护那一份时停。

    Why 不能写成碰到受保护项就 `break`：时钟回拨或人工改名会让新备份的名字排在最前，
    那样轮转会表现为**一份都不删、上界失效**（持续超限）。
    """
    retained = sorted(entries, key=lambda item: item[0])
    to_delete: list[str] = []
    retained_bytes = sum(size for _, size in retained)

    while len(retained) > max_count or retained_bytes > max_bytes:
        index = next(
            (i for i, (name, _) in enumerate(retained) if name != protected_name), -1
        )
        if index < 0:
            break
        name, size = retained.pop(index)
        to_delete.append(name)
        retained_bytes -= size
    return to_delete


def _create_durable_copy_file(source_path: Path, target_path: Path) -> None:
    """把 source_path 的字节原样、完整地落到 target_path 上。

    Why 走 `create_durable_copy_file` 而不是通用的 `replace_durably`：
    两者的差别正好落在备份的语义上——**备份是"生成一份新的恢复点"，
    覆盖掉一份已有的恢复点就是把退路烧了**。
    所以这条路径要求目标**必须不存在**（前后各验一次），
    并且临时文件用独占创建 + 0600 权限。

    耐久保证（要么没有、要么完整）与画布本体是**同一条**，两份各自实现就会各自漂移，
    而漂移方向总是变弱——所以骨架仍然只有一份（`durable_write`）。
    """
    create_durable_copy_file(source_path, target_path)


# 两类目录各自认的名字前缀。轮转**只动自己人**。
BACKUP_NAME_PREFIX = "canvas-"
QUARANTINE_NAME_PREFIX = "rejected-canvas-"


def _list_backups(directory: Path, name_prefix: str) -> list[tuple[str, int]]:
    """目录里的 (文件名, 字节数)；目录不存在则为空表。

    Why 只认 **前缀 + .json + 普通文件** 三条一起：前缀把两类目录分开
    （`canvas-` / `rejected-canvas-` 不相交），`.json` 是轮转对象的形状，
    `is_file()` 把符号链接与目录排除在外。只按 `.json` 后缀判——于是
    **任何外来 json 都会被算进份数、并成为删除对象**，而轮转的删除是 `unlink`，
    删错了不可逆。只认 .json 是对的（临时文件不是轮转对象：算进份数等于让一次
    失败的复制挤掉一份真备份，当成删除对象则会删掉正在写的临时文件），
    但**光有后缀不够**。
    """
    if not directory.is_dir():
        return []
    entries: list[tuple[str, int]] = []
    for path in directory.iterdir():
        if (
            not path.name.startswith(name_prefix)
            or path.suffix != ".json"
            or not path.is_file()
        ):
            continue
        entries.append((path.name, path.stat().st_size))
    return entries


def _remove_stale_backup_temps(directory: Path, names: list[str]) -> None:
    """清掉"从来没被发布过"的临时文件。

    Why 前缀 + 陈旧时间**两个条件一起**才动手：前缀把它与正式备份分开（正式名以
    `canvas-` / `rejected-canvas-` 开头，两者不相交）；`STALE_BACKUP_TEMP_AGE_MS`
    把它与**此刻正在写**的那一个分开——另一个写者的临时文件可能刚建出来几百毫秒，
    时间戳看不出来就只能靠年龄。少任何一个条件，都可能删掉别人正在写的东西。

    Why 失败只记 warning：清扫是旁路。删不下一个陈年临时文件，不该影响本次保存。
    （`STALE_BACKUP_TEMP_AGE_MS` 与 `BACKUP_TEMP_PREFIXES` 的使用者就是这里。）
    """
    stale_before = time.time() - STALE_BACKUP_TEMP_AGE_MS / 1000
    for name in names:
        if not any(name.startswith(prefix) for prefix in BACKUP_TEMP_PREFIXES):
            continue
        temp_path = directory / name
        try:
            info = temp_path.stat()
        except OSError:
            continue
        if not temp_path.is_file() or info.st_mtime > stale_before:
            continue
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            logger.warning("stale backup temp cleanup failed: %s", name, exc_info=True)


def _apply_rotation(
    directory: Path, *, name_prefix: str, max_count: int, max_bytes: int, protected_name: str
) -> None:
    """把目录压回上限内：从最旧开始删，protected_name 不删。

    Why 轮转自己**不抛**：它是旁路。恢复点这时候已经写好了（那一步失败才是必须抛的，
    调用方据此中止保存），因为"删不下旧备份"把一次保存整体中止，是拿可用性换整洁。
    列不出目录、删不动文件都只记 warning——日志在，问题就查得到。

    Why 先清扫陈旧临时文件：轮转按份数/字节数算上限，一个半截的临时文件
    虽然不进计数（前缀不符），但它占着磁盘；更重要的是**它是失败留下的垃圾**，
    而失败的那些本来就不该留到下一次保存。
    """
    try:
        names = [entry.name for entry in directory.iterdir()] if directory.is_dir() else []
        _remove_stale_backup_temps(directory, names)
        entries = _list_backups(directory, name_prefix)
    except OSError:
        logger.warning("cannot list %s, skipping rotation", directory, exc_info=True)
        return

    to_delete = plan_backup_pruning(
        entries, max_count=max_count, max_bytes=max_bytes, protected_name=protected_name
    )
    for name in to_delete:
        try:
            (directory / name).unlink(missing_ok=True)
        except OSError:
            logger.warning("failed to prune backup %s", name, exc_info=True)

    if not to_delete:
        total_bytes = sum(size for _, size in entries)
        if len(entries) > max_count or total_bytes > max_bytes:
            logger.warning(
                "%s is over its limit (%d files / %d bytes vs %d / %d) but nothing is prunable",
                directory,
                len(entries),
                total_bytes,
                max_count,
                max_bytes,
            )


def _count_marker(incoming: Any) -> str:
    """证据文件名里的入站节点数；读不出来回 _UNREADABLE_COUNT。

    Why 形参是 Any 而不是 CanvasFile：本模块的调用时机决定了入站画布**可能是坏的**
    （隔离区就是在判坏之后被调用的），标成 CanvasFile 只会让人以为这里可以放心取键。
    """
    if isinstance(incoming, dict):
        nodes = incoming.get("nodes")
        if isinstance(nodes, list):
            return str(len(nodes))
    return _UNREADABLE_COUNT


class CanvasBackupStore:
    """一个 workspace 的备份与隔离区。workspace_dir 是画布文件所在目录。"""

    def __init__(self, workspace_dir: Path) -> None:
        self._workspace_dir = Path(workspace_dir)

    @property
    def backup_dir(self) -> Path:
        return self._workspace_dir / BACKUP_DIR_NAME

    @property
    def quarantine_dir(self) -> Path:
        """证据区是备份目录的**子目录**（`canvas-backups/rejected/`）。"""
        return self.backup_dir / QUARANTINE_DIR_NAME

    def create_safety_backup(self, canvas_path: Path, suffix: str) -> str:
        """保存前打恢复点：把**当前**（即将被替换的）画布原样留一份。

        Why 失败必须抛错、不许降级成告警：调用方据此中止保存。备份失败却继续写，
        等于把唯一的退路也丢了——出问题时既没有新画布也没有旧画布。
        """
        name = backup_file_name(datetime.now(timezone.utc), uuid.uuid4().hex[:8], suffix)
        backup_path = self.backup_dir / name
        try:
            _create_durable_copy_file(Path(canvas_path), backup_path)
            # Why 轮转失败只记 warning：轮转是旁路，而"恢复点已经
            # 写好了"这件事不因为旧备份没删掉而改变。为整洁中止一次保存是拿可用性换干净。
            _apply_rotation(
                self.backup_dir,
                name_prefix=BACKUP_NAME_PREFIX,
                max_count=MAX_BACKUPS,
                max_bytes=MAX_BACKUP_BYTES,
                protected_name=name,
            )
            # Why 轮转**之后**还要再验一次"它仍是普通文件"：
            # 轮转要动的是目录里别的文件，但目录内容这一侧从来不是我们能单方面控制的
            # （别的进程、符号链接、竞争写入）。恢复点的全部价值在于"它是一份能读回来的
            # 普通文件"——一个链接看着像备份，真数据却在别处。
            if not backup_path.is_file() or backup_path.is_symlink():
                raise OSError("清理后安全备份不再是常规文件")
        except OSError as error:
            # Why 失败要把半成品收掉：留下一份"名字像恢复点、
            # 内容不完整"的文件，比没有备份更坏——恢复的人会信它。
            backup_path.unlink(missing_ok=True)
            raise OSError(f"画布安全备份失败：{error}") from error
        return name

    def quarantine_rejected_snapshot(
        self, canvas_path: Path, incoming: CanvasFile, current_count: int | None
    ) -> str:
        """把被拒的入站候选留一份证据；权威 canvas.json 一个字都不动。

        Why best-effort：证据不是裁决的一部分。写不进去不该把一次"你被拒了"升级成
        一个 500——那会让真正的拒绝原因消失在 IO 故障后面。

        `current_count` 为 None 表示**权威侧节点数读不出来**（Task 7 的第二道闸在磁盘
        容器读不出来时判拒，调用的就是这条）：名字里按与入站侧同一个口径写 `unknown`，
        不写 0——0 是一个真实状态（权威画布本来就是空的），写进去等于为了一份好看的文件名
        说谎。这处签名因此允许 None，行为对既有的整数调用方一字未改。

        返回值是打算用的文件名：写失败时它也返回（调用方多半只记日志），
        但会留下一条带堆栈的 warning。
        """
        name = (
            f"rejected-canvas-{_timestamp_stamp(datetime.now(timezone.utc))}"
            f"-{uuid.uuid4().hex[:8]}-nodes{_count_marker(incoming)}"
            f"from{_UNREADABLE_COUNT if current_count is None else current_count}.json"
        )
        try:
            # Why 连 TypeError/ValueError 一起吞：候选来自请求体，形状坏是**常态**
            # （本函数就是在"判坏之后"被调用的）。json.dumps 对不可序列化的值抛
            # TypeError、对自引用结构抛 ValueError——两者都不该把 409 变成 500。
            #
            # Why 走共用的耐久写骨架：留证是**证据**，一断电就蒸发的东西
            # 不算证据。这里以前用 write_text 落盘，连一次 fsync 都没有。
            # "best-effort" 指的是**失败不改变裁决**，不是不做耐久——两件事。
            #
            # Why 序列化前过 `_js_json_value`：非有限数在序列化时写成 `null`；
            # 直接按 Python 默认写会得到**读不回来的证据**
            # （见 `_js_json_value` 那条 Why）。候选里的非有限数有两条来路：
            # 请求体（`json.loads` 认 `NaN` 字面量）与**我们自己的画布**
            # （分组几何在脏 `size` 上算出来的就是 `NaN`）。
            #
            # `allow_nan=False` 是兜底：`_js_json_value` 已经把非有限数换掉了，
            # 万一漏进来就走到上面那个 `except ValueError`——**证据文件不写、但裁决不变**
            # （这正是本函数既定的 best-effort 语义），而不是静默写一份坏证据。
            replace_durably(
                self.quarantine_dir / name,
                lambda handle: handle.write(
                    json.dumps(
                        _js_json_value(incoming),
                        indent=2,
                        ensure_ascii=False,
                        allow_nan=False,
                    ).encode("utf-8")
                ),
                tmp_name=f"{_TEMP_PREFIX}{uuid.uuid4().hex[:8]}",
            )
            _apply_rotation(
                self.quarantine_dir,
                name_prefix=QUARANTINE_NAME_PREFIX,
                max_count=MAX_QUARANTINED_SNAPSHOTS,
                max_bytes=MAX_QUARANTINE_BYTES,
                protected_name=name,
            )
        except (OSError, TypeError, ValueError):
            logger.warning("quarantine failed for %s", canvas_path, exc_info=True)
        return name

    def copy_corrupt_aside(self, canvas_path: Path) -> str | None:
        """canvas.json 本身字节损坏时，先把坏字节原样备份出来再放行替换。

        返回 None 表示没能留下坏字节——本函数**不抛错、也不替调用方做决定**：它只陈述
        "字节有没有留下来"这一个事实，放不放行由调用方决定。

        Why 失败只有一条 warning（不升级成异常）：这一层没有资格判定"留不下来该怎么办"
        ——放行会让下一次保存覆盖坏字节的唯一拷贝，不放行则工作区暂时既读不了也存不了。
        两种代价该由调用方权衡，所以这里只如实返回结果。**当前调用方（Task 7 的
        `get_canvas`）选择 fail closed：留不下来就拒绝这次读**；那是调用方的政策，
        本函数不因为它的存在而改变自己的失败处理。
        """
        name = backup_file_name(datetime.now(timezone.utc), uuid.uuid4().hex[:8], "corrupt")
        try:
            _create_durable_copy_file(Path(canvas_path), self.backup_dir / name)
            # Why 也要轮转：坏画布副本与保存前的恢复点落在同一个备份目录，
            # 就必须遵守**同一套轮转**。漏了它，反复遇到坏画布的工作区会把备份目录
            # 撑破上限（而上限存在的理由就是这些自动产生的文件不该无限堆积）。
            _apply_rotation(
                self.backup_dir,
                name_prefix=BACKUP_NAME_PREFIX,
                max_count=MAX_BACKUPS,
                max_bytes=MAX_BACKUP_BYTES,
                protected_name=name,
            )
        except OSError:
            logger.warning("corrupt copy failed for %s", canvas_path, exc_info=True)
            return None
        return name


__all__: list[str] = [
    "CanvasBackupStore",
    "backup_file_name",
    "plan_backup_pruning",
]
