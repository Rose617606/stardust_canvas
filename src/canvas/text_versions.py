"""文本版本 CAS——`TextVersion`。

版本行存在资产索引的 `text_document_versions` 表；对象按内容 sha256 命名，
zstd/gzip 压缩后落在内部目录的 `text-versions/objects/<hash[:2]>/` 下。

## 本实现的两处存储形状

1. 版本行与文档版本数据一起存放；资产行的删除级联尚未建立，这半面暂缺。
2. codec 使用 zstd：Python 3.14+ 走标准库 `compression.zstd`，3.12/3.13 回退
   `zstandard`，两者帧格式一致。`_read_range` 整解压后切片，解压结果与压缩前一致。

## 不实现的部分

- 孤儿对象清扫缺少启动定时器与资产变更事件来路，暂不实现；`remove` 的
  “最后引用删对象”保留。
- `snapshotBeforeAgentEdit` / `ensureInitialVersion` 的调用方不在本包，方法体
  保留等调用方；本包只实现 `ensureBaselineVersion`。
- `restore` 后的 `canvas.notifyTextAssetReplaced` 推送不实现，出网响应完整。
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Mapping

# zstd 编解码：Python 3.14+ 用标准库 `compression.zstd`（PEP 784），3.12/3.13
# 回退到第三方 `zstandard`；`text_version_object_extension` 的 `zstd → "zst"`
# 正是给这一格准备的。
# Why 回退（兼容回退）：`compression` 是 3.14 才进标准库的包，3.12/3.13 上顶层导入
# 即 ModuleNotFoundError；第三方 `zstandard` 产出同一 zstd 帧格式（跨版本可互解），
# 且两边 `compress`/`decompress` 门面一致，调用面零改动。只捕获
# ModuleNotFoundError——3.14 标准库自身的导入期错误照常抛出，不吞。
try:
    import compression.zstd as _zstd  # Python 3.14+（PEP 784 标准库）
except ModuleNotFoundError as error:  # 3.12/3.13：`compression` 整包缺失
    # Why 判名：只有「`compression` 包本身不存在」才是回退场景；`compression`
    # 在但内部导入失败是真故障，照常抛出，不回退把错误藏到更晚。
    if error.name != "compression":
        raise
    import zstandard as _zstd  # 依赖见 pyproject（marker: python_version < "3.14"）

from . import internal_storage
from .value_semantics import is_truthy, trim_text
# 借 `text_units.slice_text`（JS 的 `slice` 数 UTF-16 码元，`text_units.py` 模块 docstring
# 记着这条分叉的判据）——`sanitizeVersionStem` / `normalizeTitle` /
# `normalizeNote` 三处的截断都要这个口径。
from .text_units import slice_text
from .text_version_diff import (
    TEXT_VERSION_DIFF_CONTEXT_LINES,
    TEXT_VERSION_DIFF_HUNK_LIMIT,
    compute_line_diff_hunks,
)
from .vault import Vault

logger = logging.getLogger(__name__)

# ── 常量（与既定常量同一组值）──────────────────────────────────────

# 每文档最多保留的版本数。
TEXT_VERSION_MAX_PER_DOCUMENT = 20
# 每文档版本对象占用的存储字节上限（512MB）。
TEXT_VERSION_MAX_STORED_BYTES_PER_DOCUMENT = 512 * 1024 * 1024
# 工作区版本存储的软配额（5GB）。
TEXT_VERSION_WORKSPACE_SOFT_QUOTA_BYTES = 5 * 1024 * 1024 * 1024
# S 档内容上限（1MB）。
TEXT_VERSION_TIER_S_MAX_BYTES = 1024 * 1024
# M 档内容上限（8MB）。
TEXT_VERSION_TIER_M_MAX_BYTES = 8 * 1024 * 1024
# 单次内容读取窗口上限（512KB）。
TEXT_VERSION_CONTENT_CHUNK_MAX_BYTES = 512 * 1024
# 版本标题最大字符数。
TEXT_VERSION_TITLE_MAX_CHARS = 120
# 版本备注最大字符数。
TEXT_VERSION_NOTE_MAX_CHARS = 2000
# 跟踪的文本扩展名。
TEXT_VERSION_TRACKED_EXTENSIONS = (".md", ".markdown", ".txt")
# 一次 diff 的输入合计字节上限（64MB）。
DIFF_MAX_TOTAL_BYTES = 64 * 1024 * 1024
# 快照重试次数上限。
SNAPSHOT_MAX_ATTEMPTS = 3
# 版本对象目录、对象子目录与临时文件子目录（都相对内部目录）。
# 写路径跟当前目标目录走；读侧由 `internal_subpath` 在新旧两个目录间回退。
VERSIONS_DIR = Path(internal_storage.WRITE_INTERNAL_DIR_NAME) / "text-versions"
OBJECTS_DIR = VERSIONS_DIR / "objects"
TMP_DIR = VERSIONS_DIR / ".tmp"

# 本实现的 codec：zstd（3.14+ 标准库 `compression.zstd`，3.12/3.13 回退
# `zstandard`）——与 `detectCodec` 在 Electron 的 Node 运行时上选出的
# 同一格（见模块 docstring 第 2 条）。
TEXT_VERSION_CODEC = "zstd"

# ── summarize 家族常量（summarize 收尾件）──────

# summarize 头窗字节预算。
SUMMARY_HEAD_BYTES = 24 * 1024
# diff 摘要渲染预算；本实现 LLM 不建，产出只用于"diff 文本为空"守卫。
TEXT_VERSION_SUMMARY_DIFF_BUDGET_CHARS = 8000
# 写入者声明回体截 **50 个 CJK 字**——口径「≤50 字中文」。★差异说明：历史上无
# 此数——prompt 软约束 60 CJK＋硬截 2000，从严取
# 口径 50；且只管 summarize 回体，库里 note 全文不动（save/update 链零改动）。
SUMMARY_NOTE_CJK_MAX_CHARS = 50

# 机械统计句与机械标签——口径措辞与目标措辞一致（码点已核：
# ＋=U+FF0B、，=U+FF0C、−=U+2212；title 的 + 为 ASCII U+002B、− 为 U+2212）。
_DIFF_STATS_NOTE_FORMAT = "＋{added_lines} 行，−{removed_lines} 行，{content_bytes} 字节"
_WHOLE_DOC_NOTE_FORMAT = "全文 {content_bytes} 字节"
_DIFF_TITLE_FORMAT = "改动 +{added_lines} −{removed_lines}"
_INITIAL_VERSION_TITLE = "初始版本"

# CJK 汉字区（"中文字"计数用）：扩展 A、基本区、兼容区、扩展 B–F＋兼容补充。
_CJK_CODE_POINT_RANGES = (
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0x20000, 0x2FA1F),
)

# ── 异常（对应上游异常族；本边界"错误体必带码"由路由层映射）──────


class TextVersionError(Exception):
    """文本版本一族的基类。"""


class TextVersionDocumentNotFoundError(TextVersionError):
    """`resolveAsset` 查不到文档。"""


class TextVersionNotFoundError(TextVersionError):
    """`requireRow` 查不到版本行。"""


class TextVersionObjectUnavailableError(TextVersionError):
    """对象状态不是 `present`。"""


class TextVersionObjectMissingError(TextVersionError):
    """对象文件在盘上没了（ENOENT 那一支）。"""


class TextVersionContentBudgetExceededError(TextVersionError):
    """整版本读的字节预算。"""


class TextVersionDiffBudgetExceededError(TextVersionError):
    """diff 输入合计预算。"""


class TextVersionCurrentBudgetExceededError(TextVersionError):
    """当前文档超 diff 预算。"""


class TextVersionSnapshotUnstableError(TextVersionError):
    """快照重试耗尽。"""


class TextVersionFileNotFoundError(TextVersionError):
    """快照源文件不在盘上。"""


class TextVersionMaterializeCollisionError(TextVersionError):
    """物化撞名 100 次。"""


class TextVersionEnrollFailedError(TextVersionError):
    """物化文件入册被拒。"""


class TextVersionPathTraversalError(TextVersionError):
    """`safeResolve` 越界。"""


class TextVersionRefRequiredError(TextVersionError):
    """list 两个引用参数都缺。"""


# ── 纯函数 ────────────────────────────────────────────────────────────


def text_version_object_extension(codec: str) -> str:
    """`textVersionObjectExtension`：`zstd → "zst"`，否则 `"gz"`。"""
    return "zst" if codec == "zstd" else "gz"


def resolve_text_version_tier(content_bytes: Any) -> str:
    """`resolveTextVersionTier`：S ≤1MB ＜ M ≤8MB ＜ L。"""
    if content_bytes <= TEXT_VERSION_TIER_S_MAX_BYTES:
        return "S"
    if content_bytes <= TEXT_VERSION_TIER_M_MAX_BYTES:
        return "M"
    return "L"


def is_text_version_tracked_path(rel_path: Any) -> bool:
    """`isTextVersionTrackedPath`：扩展名在跟踪表里。

    非字符串在取小写时会抛 TypeError（旧行为如此）；
    这里按"不跟踪"回（调用方是 list 的基线回填，一个手改坏的值不该把一次
    列表查询变成崩溃）。属我们的收紧，已注明。
    """
    if not isinstance(rel_path, str):
        return False
    lower = rel_path.lower()
    return any(lower.endswith(extension) for extension in TEXT_VERSION_TRACKED_EXTENSIONS)


def row_to_version(row: Mapping[str, Any]) -> dict[str, Any]:
    """`rowToVersion`——行 → 出网版本对象。键序照该对象的字面量顺序。

    四个条件键的判据是**JS 真值**（三元展开那一形态），
    借 `value_semantics.is_truthy`：`0` / `""` 也当"没有"（`value_semantics.is_truthy` 的 docstring
    记着这条规矩的来历）。
    """
    version: dict[str, Any] = {
        "id": row["id"],
        "assetId": row["assetId"],
        "seq": row["seq"],
        "title": row["title"],
        "note": row["note"],
        "noteSource": row["noteSource"],
        "contentHash": row["contentHash"],
        "contentBytes": row["contentBytes"],
        "storedBytes": row["storedBytes"],
        "codec": row["codec"],
        "storageKind": row["storageKind"],
        "objectState": row["objectState"],
    }
    base_version_id = row.get("baseVersionId")
    if is_truthy(base_version_id):
        version["baseVersionId"] = base_version_id
    version["origin"] = row["origin"]
    restored_from_version_id = row.get("restoredFromVersionId")
    if is_truthy(restored_from_version_id):
        version["restoredFromVersionId"] = restored_from_version_id
    node_id = row.get("nodeId")
    if is_truthy(node_id):
        version["nodeId"] = node_id
    rel_path = row.get("relPath")
    if is_truthy(rel_path):
        version["relPath"] = rel_path
    # `row.pinned` 是 sqlite 的 0/1 列；我们存 bool，`True == 1`。
    version["pinned"] = row["pinned"] == 1
    version["createdAt"] = row["createdAt"]
    return version


def sanitize_version_stem(title: str) -> str:
    """`sanitizeVersionStem`——版本标题 → 物化文件名基。

    控制字符（码点 < 32）换空格 → 路径禁字符换空格 → 连续空白塌一个 → trim →
    前 48 个码元（借 `slice_text`）；全空回 `version-<base36(ms)>`。
    """
    without_controls = "".join(" " if ord(ch) < 32 else ch for ch in title)
    cleaned = re.sub(r'[\\/:*?"<>|]', " ", without_controls)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = slice_text(trim_text(cleaned), 0, 48)
    if len(cleaned) > 0:
        return cleaned
    return f"version-{_base36(int(time.time() * 1000))}"


def _base36(value: int) -> str:
    """当前毫秒时间戳的小写 base-36 写法。"""
    if value == 0:
        return "0"
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = ""
    while value > 0:
        out = digits[value % 36] + out
        value //= 36
    return out


def trim_utf8_window(
    buffer: bytes, requested_offset: int, at_start: bool, at_end: bool
) -> dict[str, Any]:
    """`trimUtf8Window`——把一个字节窗口修成合法 UTF-8 边界。

    - 不是起点：跳开头所有**续字节**（`0x80-0xBF`）——`start` 是**字节数**；
    - 不是终点：末尾的续字节回退到引导字节，引导字节装不下的整组都砍掉；
    - `offset` 是**字节**位置（`requestedOffset + start`），`length` 是**字节**长。
    """
    start = 0
    if not at_start:
        while start < len(buffer) and 128 <= buffer[start] < 192:
            start += 1
    end = len(buffer)
    if not at_end:
        probe = end - 1
        while probe >= start and 128 <= buffer[probe] < 192:
            probe -= 1
        if probe >= start:
            lead = buffer[probe]
            needed = 4 if lead >= 240 else 3 if lead >= 224 else 2 if lead >= 192 else 1
            if probe + needed > end:
                end = probe
    end = max(start, end)
    window = buffer[start:end]
    return {
        # JS 的 `Buffer` 按 UTF-8 解码时对坏序列给 U+FFFD，与 Python `errors="replace"` 一致。
        "text": window.decode("utf-8", errors="replace"),
        "offset": requested_offset + start,
        "length": len(window),
    }


def truncate_cjk(text: str, max_cjk: int) -> str:
    """截到 ≤ `max_cjk` 个 CJK 汉字——口径「≤50 字中文」的执行器。

    非汉字字符随行保留；截点钉在第 `max_cjk` 个汉字处（其后的非汉字不补位）。
    只作用于 summarize 回体——库里 note 全文不动（范围约束）。
    """
    kept: list[str] = []
    counted = 0
    for ch in text:
        code_point = ord(ch)
        if any(low <= code_point <= high for low, high in _CJK_CODE_POINT_RANGES):
            if counted >= max_cjk:
                break
            counted += 1
        kept.append(ch)
    return "".join(kept)


def _render_diff_text_for_summary(
    hunks: list[dict[str, Any]], total_hunks: int, budget_chars: int
) -> str:
    """`renderDiffForSummary`——diff hunks 渲染成摘要文本。

    旧行为产出喂 LLM 提示词；本实现 LLM 不建，产出只用于"diff 文本为空"守卫
    ——按预算截断只是保守判据，保证守卫不走样。预算按 JS `.length`（UTF-16 码元）口径，Python `len` 是码点——
    对守卫判据（空/非空）无影响，记录不修。
    """
    parts: list[str] = []
    used = 0
    rendered = 0
    for hunk in hunks:
        header = (
            f"@@ -{hunk['oldStart']},{hunk['oldCount']}"
            f" +{hunk['newStart']},{hunk['newCount']} @@"
        )
        body = "\n".join(
            f"{'+' if line['kind'] == 'add' else '-'}{line['text']}"
            for line in hunk["lines"]
            if line["kind"] in ("add", "del")
        )
        block = f"{header}\n{body}"
        if used + len(block) > budget_chars:
            break
        parts.append(block)
        used += len(block) + 1
        rendered += 1
    if rendered < total_hunks:
        parts.append(f"... 另有 {total_hunks - rendered} 个变更块未展示")
    return "\n".join(parts)


def summarize_diff_mechanically(
    hunks: list[dict[str, Any]],
    total_hunks: int,
    added_lines: int,
    removed_lines: int,
    content_bytes: int,
    target: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """`summarizeDiff` 的机械版——内容来路改为：
    LLM 出网点换成「声明优先（已存 note 截 50 CJK）＋统计兜底」。

    - 空守卫照旧：diff 文本空 → `{title:"", note:"", wholeDocument:false}`；
    - 声明优先：target 的 note/title 非空（JS 真值）→ 原样回（note 截 50 CJK）；
    - 统计兜底：`＋A 行，−R 行，B 字节` ／ 标签 `改动 +A −R`；
    - `wholeDocument` 该支恒 **False**（旧行为同一格；按分支定，不按是否截断定）。
    """
    diff_text = _render_diff_text_for_summary(
        hunks, total_hunks, TEXT_VERSION_SUMMARY_DIFF_BUDGET_CHARS
    )
    if trim_text(diff_text) == "":
        return {"title": "", "note": "", "wholeDocument": False}
    declared_note = target.get("note") if target is not None else None
    if is_truthy(declared_note):
        note = truncate_cjk(declared_note, SUMMARY_NOTE_CJK_MAX_CHARS)
    else:
        note = _DIFF_STATS_NOTE_FORMAT.format(
            added_lines=added_lines,
            removed_lines=removed_lines,
            content_bytes=content_bytes,
        )
    declared_title = target.get("title") if target is not None else None
    if is_truthy(declared_title):
        title = declared_title
    else:
        title = _DIFF_TITLE_FORMAT.format(added_lines=added_lines, removed_lines=removed_lines)
    return {"title": title, "note": note, "wholeDocument": False}


def summarize_document_mechanically(
    head: str,
    truncated: bool,
    content_bytes: int,
    target: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """`summarizeDocument` 的机械版——同 summarize_diff 的替换口径。

    - 空头守卫照旧：head 空 → `{title:"", note:"", wholeDocument:true}`；
    - 统计兜底：`全文 B 字节` ／ 标签 `初始版本`；声明优先同 diff 支；
    - `wholeDocument` 该支恒 **True**（旧行为同一格）；`truncated` 在旧行为里只进
      LLM 提示词，LLM 不建——形参保留只为调用链不变。
    """
    if trim_text(head) == "":
        return {"title": "", "note": "", "wholeDocument": True}
    declared_note = target.get("note") if target is not None else None
    if is_truthy(declared_note):
        note = truncate_cjk(declared_note, SUMMARY_NOTE_CJK_MAX_CHARS)
    else:
        note = _WHOLE_DOC_NOTE_FORMAT.format(content_bytes=content_bytes)
    declared_title = target.get("title") if target is not None else None
    if is_truthy(declared_title):
        title = declared_title
    else:
        title = _INITIAL_VERSION_TITLE
    return {"title": title, "note": note, "wholeDocument": True}


# ── 服务 ──────────────────────────────────────────────────────────────


def _load_rows(vault: Vault) -> dict[str, dict[str, Any]]:
    """从 vault 读版本行表；没有这一键 = 空表（`None` 与 `{}` 在这一层同一件事）。"""
    raw = vault.text_versions()
    if not isinstance(raw, Mapping):
        return {}
    return {str(key): dict(row) for key, row in raw.items() if isinstance(row, Mapping)}


# ── 版本块读改写的串行闸（并发口径 收口）───────────────────────────────────

#: 测试替身（没有 `_store`）上退回的进程级锁：只串行化本服务的调用方。
#: 真 `Vault` 永远走 `_index_lock` 那一支（见 `_version_block_lock`）。
_TEXT_VERSION_FALLBACK_LOCK = threading.RLock()


class TextVersionLockInvariantError(RuntimeError):
    """真 vault 的索引锁接线不变量被破坏——**响亮失败**，不许静默降级。

    Why：`TextVersion` 的「读整块 → 改 → 写回整块」必须与
    `Vault.text_versions` / `Vault.set_text_versions` 的读写口进**同一把**
    RLock。换一把新锁只串行化本服务的线程，挡不住 `Vault` 自己的读写口
    ⇒ 并发口径 的丢更新窗口会重新打开，而路由仍回 201/200。
    """


def _version_block_lock(vault: Any) -> Any:
    """版本块「读整块 → 改 → 写回整块」的串行闸：vault 读写口共用的那把锁。

    Why 要外层锁：两个口**各自**原子（`Vault.text_versions` 与
    `Vault.set_text_versions` 都进 `VaultStore.write_lock`），但**两次调用
    之间锁是放开的**——两个并发 `save` 各读到同一份旧块，后写者用旧快照
    整块盖掉先写者（并发口径下 跑过：两发都成功返回，末态只剩一行）。⇒ 整段
    读改写必须圈进同一把 RLock；它可重入，读写口内部的取锁无碍。

    Why 必须是**这一把**（`_index_lock`，即 `_store.write_lock`）：别的锁
    挡不住其他写者。接线不一致时记 error 日志并抛
    `TextVersionLockInvariantError`——绝不静默退回模块锁（那样丢更新照旧，
    而接口仍回成功）。测试替身没有 `_store`，退回模块锁只串行化本模块调用。
    """
    store = getattr(vault, "_store", None)
    if store is None:
        return _TEXT_VERSION_FALLBACK_LOCK
    lock = getattr(vault, "_index_lock", None)
    store_lock = getattr(store, "write_lock", None)
    if lock is None or store_lock is None or lock is not store_lock:
        logger.error(
            "text-versions block lock invariant broken: vault._index_lock=%r is not "
            "store.write_lock=%r (vault=%s) — refusing to fall back",
            lock,
            store_lock,
            type(vault).__name__,
        )
        raise TextVersionLockInvariantError(
            "_version_block_lock: vault._index_lock must be vault._store.write_lock "
            f"(got _index_lock={lock!r}, store.write_lock={store_lock!r})"
        )
    return lock


class TextVersion:
    """文本版本 CAS 的服务面。构造 `(vault, workspace_dir)`。

    构造器曾接收 `(assets, storage, eventBus)`——`assets` 是
    资产域服务（行在 vault sqlite）、`storage` 是 WorkspacePaths
    （`safeResolve`）、`eventBus` 是可选注入（孤儿清扫的 `assets:changed`
    订阅）。我们这边：行在 `vault.json` 的 `textVersions` 键（同一份存储）、
    `safeResolve` 采用本模块的纯词法实现、事件总线订阅已裁
    （见模块 docstring 的「不实现的部分」）。

    **单写者**：与画布/资产库同一前提。`_settled_initial` 是进程内缓存
    ——"这个资产已经有过基线判定"，
    避免每次 list 都重查行表。

    **读改写的并发口径（并发口径）**：`textVersions` 是整块替换；读口与写口
    **各自**原子，但两次调用之间锁是放开的。四个读改写调用点（`save` /
    `update` / `remove` / `_mark_object_missing`）整段进 vault 读写口共用的
    那把 RLock（见 `_version_block_lock`）——两发并发不再丢行；重 I/O
    （文件快照）留在锁外。
    """

    def __init__(self, vault: Vault, workspace_dir: str | os.PathLike[str]) -> None:
        self._vault = vault
        self._workspace_dir = Path(workspace_dir)
        self._settled_initial: set[str] = set()

    # ── 路径─────────────────────────────────────

    def _objects_root(self) -> Path:
        return self._workspace_dir / OBJECTS_DIR

    def _tmp_root(self) -> Path:
        return self._workspace_dir / TMP_DIR

    def _object_path(self, content_hash: str, codec: str) -> Path:
        """新写对象的落点（当前目标目录）。读旧对象走 `_object_read_path`。"""
        return (
            self._objects_root()
            / content_hash[:2]
            / f"{content_hash}.{text_version_object_extension(codec)}"
        )

    def _object_read_path(self, content_hash: str, codec: str) -> Path:
        """读旧对象：当前写目录优先，旧内部目录回退。"""
        return internal_storage.internal_subpath(
            self._workspace_dir,
            "text-versions",
            "objects",
            content_hash[:2],
            f"{content_hash}.{text_version_object_extension(codec)}",
        )

    def _safe_resolve(self, relative_path: str) -> Path:
        """`safeResolve`——**纯词法**那版（不是 media_files 的
        加 realpath 版；那边多的一层是 media 包自己的收紧，本包照此实现）。"""
        resolved = os.path.normpath(os.path.join(os.path.abspath(str(self._workspace_dir)), relative_path))
        base = os.path.abspath(str(self._workspace_dir))
        try:
            relative = os.path.relpath(resolved, base)
        except ValueError:
            # 跨盘符：Node 的 path.relative 回绝对路径 → isAbsolute 那一支被拒。
            relative = os.path.abspath(resolved)
        if relative.startswith("..") or os.path.isabs(relative):
            raise TextVersionPathTraversalError(f"检测到路径越界：{relative_path}")
        return Path(resolved)

    # ── 文档解析──────────────────────────────────

    def resolve_asset(self, ref: Mapping[str, Any]) -> dict[str, Any]:
        """版本键在 **assetId** 上（改名/移动不漂），但画布只带 path——
        两种拼法都收。

        非字符串的 `assetId` / `path`（重复的查询参数会给出数组）在旧行为里是
        原驱动绑定 TypeError → 500；这里同样抛（不静默按查不到处理）。
        """
        asset_id = ref.get("assetId")
        if asset_id is not None:
            if not isinstance(asset_id, str):
                raise TypeError(f"assetId must be a string, got {type(asset_id).__name__}")
            by_id = self._vault.get(asset_id)
            if by_id is not None:
                return by_id
        asset_path = ref.get("path")
        if asset_path is not None:
            if not isinstance(asset_path, str):
                raise TypeError(f"path must be a string, got {type(asset_path).__name__}")
            by_path = self._vault.get_by_path(asset_path)
            if by_path is not None:
                return by_path
        raise TextVersionDocumentNotFoundError(
            f"Document not found (assetId: {asset_id if asset_id is not None else '-'}, "
            f"path: {asset_path if asset_path is not None else '-'})"
        )

    # ── 查询──────────────────────────────────────

    def list(self, ref: Mapping[str, Any]) -> dict[str, Any]:
        """`list`：`{versions: [...], quota: {...}}`。"""
        asset = self.resolve_asset(ref)
        self.ensure_baseline_version(asset["id"], asset["path"])
        rows = _load_rows(self._vault)
        document_rows = [row for row in rows.values() if row.get("assetId") == asset["id"]]
        document_rows.sort(key=lambda row: (row["createdAt"], row["seq"]), reverse=True)
        return {
            "versions": [row_to_version(row) for row in document_rows],
            "quota": self._read_quota(rows, asset["id"]),
        }

    def get(self, version_id: str) -> dict[str, Any]:
        """`get`。"""
        return row_to_version(self._require_row(_load_rows(self._vault), version_id))

    def _require_row(self, rows: Mapping[str, dict[str, Any]], version_id: str) -> dict[str, Any]:
        """`requireRow`。"""
        if not isinstance(version_id, str):
            raise TextVersionNotFoundError(f"文本版本不存在：{version_id}")
        row = rows.get(version_id)
        if row is None:
            raise TextVersionNotFoundError(f"文本版本不存在：{version_id}")
        return row

    def _next_seq(self, rows: Mapping[str, dict[str, Any]], asset_id: str) -> int:
        """`nextSeq`：MAX(seq) + 1。"""
        return max((row["seq"] for row in rows.values() if row.get("assetId") == asset_id), default=0) + 1

    def _read_quota(self, rows: Mapping[str, dict[str, Any]], asset_id: str) -> dict[str, Any]:
        """`readQuota`。

        workspace 那一笔的口径是 `SELECT DISTINCT content_hash, stored_bytes`
        ——同一内容哈希共享同一对象，只算一次。
        """
        document_bytes = sum(
            row["storedBytes"] for row in rows.values() if row.get("assetId") == asset_id
        )
        seen_pairs: set[tuple[Any, Any]] = set()
        workspace_bytes = 0
        for row in rows.values():
            pair = (row.get("contentHash"), row.get("storedBytes"))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            workspace_bytes += row["storedBytes"]
        return {
            "documentStoredBytes": document_bytes,
            "workspaceStoredBytes": workspace_bytes,
            "workspaceQuotaExceeded": workspace_bytes > TEXT_VERSION_WORKSPACE_SOFT_QUOTA_BYTES,
            "maxPerDocument": TEXT_VERSION_MAX_PER_DOCUMENT,
        }

    # ── 落版本────────────────────────────────────

    def save(self, req: Mapping[str, Any]) -> dict[str, Any]:
        """`save` / `saveInternal`。

        返回 `{ok, version, deduped, prunedIds, quota}`。顺序是承重的：
        CAS 对象先落盘、行后进表，裁剪在插入之后。

        Why 只有「读整块 → 改 → 写回整块」进锁（并发口径）：`_load_rows` 与
        `set_text_versions` 各自原子，但两次调用之间锁是放开的——两个并发
        `save` 各拿同一份旧块，后写者整块盖掉先写者。锁取的是 vault 读写口
        共用的那把 RLock（见 `_version_block_lock`）；快照（读盘/哈希/压缩）
        留在锁外，锁内只有内存读改写与裁剪那一小步。
        """
        asset = self.resolve_asset(req)
        asset_id = asset["id"]
        abs_path = self._safe_resolve(asset["path"])
        # 快照是重 I/O（读全文 + sha256 + zstd）：留在临界区外，避免锁被大文件占住。
        snapshot = self._snapshot_file(abs_path)
        with _version_block_lock(self._vault):
            rows = _load_rows(self._vault)
            seq = self._next_seq(rows, asset_id)
            origin = req.get("origin") if req.get("origin") is not None else "manual"
            title = self._normalize_title(req.get("title"))
            note = self._normalize_note(req.get("note"))
            document_rows = [row for row in rows.values() if row.get("assetId") == asset_id]
            document_rows.sort(key=lambda row: (row["createdAt"], row["seq"]), reverse=True)
            latest = document_rows[0] if document_rows else None
            version: dict[str, Any] = {
                "id": str(uuid.uuid4()),
                "assetId": asset_id,
                "seq": seq,
                "title": title,
                "note": note,
                "noteSource": "ai" if req.get("noteSource") == "ai" else "manual",
                "contentHash": snapshot["hash"],
                "contentBytes": snapshot["contentBytes"],
                "storedBytes": snapshot["storedBytes"],
                "codec": snapshot["codec"],
                "storageKind": "full",
                "objectState": "present",
            }
            if latest is not None:
                version["baseVersionId"] = latest["id"]
            version["origin"] = origin
            restored_from = req.get("restoredFromVersionId")
            if origin == "restore" and restored_from is not None:
                version["restoredFromVersionId"] = restored_from
            node_id = req.get("nodeId")
            if node_id is not None:
                version["nodeId"] = node_id
            version["relPath"] = asset["path"]
            version["pinned"] = False
            version["createdAt"] = int(time.time() * 1000)
            rows[version["id"]] = version
            pruned_ids = self._prune_document(rows, asset_id)
            self._vault.set_text_versions(rows)
            quota = self._read_quota(rows, asset_id)
        return {
            "ok": True,
            "version": version,
            "deduped": snapshot["deduped"],
            "prunedIds": pruned_ids,
            "quota": quota,
        }

    def _normalize_title(self, raw: Any) -> str:
        """`normalizeTitle`：缺省空串、trim、取前 120 字符。

        非字符串（数字等）在取 trim 时会抛 TypeError → 500（旧行为如此）；
        这里同样抛。路由的 DTO 闸已经把非字符串挡在 400。
        """
        value = "" if raw is None else raw
        if not isinstance(value, str):
            raise TypeError(f"title must be a string, got {type(value).__name__}")
        return slice_text(trim_text(value), 0, TEXT_VERSION_TITLE_MAX_CHARS)

    def _normalize_note(self, raw: Any) -> str:
        """`normalizeNote`。"""
        value = "" if raw is None else raw
        if not isinstance(value, str):
            raise TypeError(f"note must be a string, got {type(value).__name__}")
        return slice_text(trim_text(value), 0, TEXT_VERSION_NOTE_MAX_CHARS)

    # ── 基线──────────────────────────────────────

    def ensure_baseline_version(self, asset_id: str, rel_path: str) -> None:
        """`ensureBaselineVersion`。

        版本栏被打开前给"一份版本都没有"的文档补 `origin: "initial"` 基线。
        非跟踪扩展名 → 记 settled（不建）；有行 → settled；文件不在盘上 →
        **不** settled。失败只告警不抛。
        """
        if asset_id in self._settled_initial:
            return
        try:
            if not is_text_version_tracked_path(rel_path):
                self._settled_initial.add(asset_id)
                return
            rows = _load_rows(self._vault)
            if any(row.get("assetId") == asset_id for row in rows.values()):
                self._settled_initial.add(asset_id)
                return
            abs_path = self._safe_resolve(rel_path)
            if not os.path.isfile(abs_path):
                return
            self.save({"assetId": asset_id, "origin": "initial"})
            self._settled_initial.add(asset_id)
        except Exception as error:  # noqa: BLE001 — 旧行为这一格 warn 不抛
            logger.warning("ensureBaselineVersion skipped for %s: %s", rel_path, error)

    # ── 快照──────────────────────────────────────

    def _snapshot_file(self, abs_path: Path) -> dict[str, Any]:
        """`snapshotFile`——哈希 + 压缩一遍过，`.tmp` 落地再改名。

        size/mtime 前后不一致 = 并发写者动了文件 → 重试（最多 3 次）。
        """
        last_error: str | None = None
        for _attempt in range(SNAPSHOT_MAX_ATTEMPTS):
            try:
                before = os.stat(abs_path)
            except OSError:
                raise TextVersionFileNotFoundError(f"文件不存在：{abs_path}")
            self._tmp_root().mkdir(parents=True, exist_ok=True)
            tmp_path = self._tmp_root() / f"{uuid.uuid4()}.part"
            data = abs_path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            content_bytes = len(data)
            compressed = _zstd.compress(data)
            try:
                tmp_path.write_bytes(compressed)
            except OSError:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
            try:
                after = os.stat(abs_path)
            except OSError:
                after = None
            if (
                after is None
                or after.st_size != before.st_size
                or after.st_mtime_ns != before.st_mtime_ns
            ):
                tmp_path.unlink(missing_ok=True)
                last_error = "File changed while snapshotting"
                continue
            target = self._object_path(digest, TEXT_VERSION_CODEC)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                tmp_path.unlink(missing_ok=True)
                return {
                    "hash": digest,
                    "contentBytes": content_bytes,
                    "storedBytes": os.stat(target).st_size,
                    "codec": TEXT_VERSION_CODEC,
                    "deduped": True,
                }
            tmp_stat = os.stat(tmp_path)
            os.rename(tmp_path, target)
            return {
                "hash": digest,
                "contentBytes": content_bytes,
                "storedBytes": tmp_stat.st_size,
                "codec": TEXT_VERSION_CODEC,
                "deduped": False,
            }
        raise TextVersionSnapshotUnstableError(
            f"连续 {SNAPSHOT_MAX_ATTEMPTS} 次尝试后仍无法取得一致的快照："
            f"{last_error or 'unknown'}"
        )

    def _hash_file(self, abs_path: Path) -> str | None:
        """`hashFile`——流式 sha256，读不动回 `None`。"""
        try:
            digest = hashlib.sha256()
            with open(abs_path, "rb") as handle:
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
            return digest.hexdigest()
        except OSError:
            return None

    # ── 保留策略──────────────────────────────────

    def _prune_document(self, rows: dict[str, dict[str, Any]], asset_id: str) -> list[str]:
        """`pruneDocument`——逐出最旧未钉版本。

        逐出序：先 `origin == "agent"` 行（自动快照最便宜），再其余；钉住的
        （pinned）永不逐出；至少留 1 行。
        """
        document_rows = [row for row in rows.values() if row.get("assetId") == asset_id]
        document_rows.sort(key=lambda row: (row["createdAt"], row["seq"]))
        count = len(document_rows)
        bytes_total = sum(row["storedBytes"] for row in document_rows)
        victims: list[str] = []
        eviction_order = [
            *[row for row in document_rows if row.get("origin") == "agent"],
            *[row for row in document_rows if row.get("origin") != "agent"],
        ]
        for row in eviction_order:
            if (
                count <= TEXT_VERSION_MAX_PER_DOCUMENT
                and bytes_total <= TEXT_VERSION_MAX_STORED_BYTES_PER_DOCUMENT
            ):
                break
            if row["pinned"] == 1:
                continue
            if count <= 1:
                break
            victims.append(row["id"])
            count -= 1
            bytes_total -= row["storedBytes"]
        for version_id in victims:
            self._remove_row(rows, version_id)
        return victims

    # ── 改/删─────────────────────────────────────

    def update(self, version_id: str, patch: Mapping[str, Any]) -> dict[str, Any]:
        """`update`。

        缺省口径：**键在但值是 `null`** 也当"给了"（`title: null` → 归一后是
        `""`）；`noteSource` 按空值回退处理（`null` 算没给）。

        Why 读改写整段进锁（并发口径）：否则并发的 `update` / `save` 会各拿旧块，
        后写者把前一发的行改动静默盖掉（同 `save` 的窗口）。
        """
        with _version_block_lock(self._vault):
            rows = _load_rows(self._vault)
            row = self._require_row(rows, version_id)
            if "title" in patch:
                title = self._normalize_title(patch["title"])
            else:
                title = row["title"]
            if "note" in patch:
                note = self._normalize_note(patch["note"])
            else:
                note = row["note"]
            if patch.get("noteSource") is not None:
                note_source = patch["noteSource"]
            elif "note" not in patch:
                note_source = row["noteSource"]
            else:
                note_source = "manual"
            if "pinned" in patch:
                pinned = bool(patch["pinned"])
            else:
                pinned = row["pinned"] == 1
            row["title"] = title
            row["note"] = note
            row["noteSource"] = note_source
            row["pinned"] = pinned
            self._vault.set_text_versions(rows)
            return row_to_version(row)

    def remove(self, version_id: str) -> None:
        """`remove`——删行；最后引用时删对象（best-effort）。

        **查不到不抛**：DELETE 一条不存在的 id 也回 `{ok:true}`
        ——这是既定形状，不是漏写。

        Why 整段进锁（并发口径）：删行与「最后引用」判定必须同拍，否则并发 `save`
        仍用旧块写回时会把已删的行复原（或把并发新增的行盖掉）。
        """
        with _version_block_lock(self._vault):
            rows = _load_rows(self._vault)
            row = rows.get(version_id) if isinstance(version_id, str) else None
            if row is None:
                return
            self._remove_row(rows, version_id)
            self._vault.set_text_versions(rows)

    def _remove_row(self, rows: dict[str, dict[str, Any]], version_id: str) -> None:
        """`remove` 的体内半面：删行 + 最后引用删对象。调用方负责落盘。"""
        row = rows[version_id]
        del rows[version_id]
        remaining = sum(
            1 for candidate in rows.values() if candidate.get("contentHash") == row["contentHash"]
        )
        if remaining > 0:
            return
        target = self._object_read_path(row["contentHash"], row["codec"])
        try:
            target.unlink(missing_ok=True)
        except OSError as error:
            logger.warning("Failed to remove version object %s: %s", target, error)

    # ── 内容读────────────────────────────────────

    def read_content(self, version_id: str, offset: int = 0, limit: int | None = None) -> dict[str, Any]:
        """`readContent`——按字节窗口解压读。

        `limit` 缺省取 512KB 再夹到 `[0, 512KB]`；`start` 夹进内容长度；
        `eof` 判据是**修边后**的 `offset + length`。
        """
        rows = _load_rows(self._vault)
        row = self._require_row(rows, version_id)
        self._assert_object_present(row)
        start = max(0, min(offset, row["contentBytes"]))
        span = max(
            0,
            min(
                limit if limit is not None else TEXT_VERSION_CONTENT_CHUNK_MAX_BYTES,
                TEXT_VERSION_CONTENT_CHUNK_MAX_BYTES,
            ),
        )
        end = min(row["contentBytes"], start + span)
        buffer = self._read_range(row, start, end)
        at_end = end >= row["contentBytes"]
        window = trim_utf8_window(buffer, start, start == 0, at_end)
        return {
            "content": window["text"],
            "offset": window["offset"],
            "length": window["length"],
            "totalBytes": row["contentBytes"],
            "eof": window["offset"] + window["length"] >= row["contentBytes"],
            "tier": resolve_text_version_tier(row["contentBytes"]),
        }

    def _assert_object_present(self, row: Mapping[str, Any]) -> None:
        """`assertObjectPresent`。"""
        if row["objectState"] != "present":
            raise TextVersionObjectUnavailableError(
                f"Version content is not available locally (state: {row['objectState']})"
            )

    def _read_range(self, row: Mapping[str, Any], start: int, end: int) -> bytes:
        """`readRange`——解压出 `[start, end)` 那一窗。

        旧行为流式解压省内存；我们整解压后切片——**解压结果与压缩前一致（无损）**，内存画像
        不同（已注明，见模块 docstring 的存储形状第 2 条族）。
        """
        object_path = self._object_read_path(row["contentHash"], row["codec"])
        try:
            data = _zstd.decompress(object_path.read_bytes())
        except FileNotFoundError:
            self._mark_object_missing(row)
            raise TextVersionObjectMissingError("版本内容对象在磁盘上缺失")
        return data[start:end]

    def _mark_object_missing(self, row: Mapping[str, Any]) -> None:
        """`markObjectMissing`——行上标 `missing` 并落盘。

        Why 读改写整段进锁（并发口径）：这是第四个读改写调用点；不罩住的话，
        它与并发 `save` 谁后写谁用旧块把对方的行状态盖掉。
        """
        with _version_block_lock(self._vault):
            rows = _load_rows(self._vault)
            target = rows.get(row["id"])
            if target is not None:
                target["objectState"] = "missing"
                self._vault.set_text_versions(rows)

    def _read_whole_version(self, row: Mapping[str, Any], budget_bytes: int) -> str:
        """`readWholeVersion`。"""
        if row["contentBytes"] > budget_bytes:
            raise TextVersionContentBudgetExceededError(
                f"版本内容为 {row['contentBytes']} 字节，超出 {budget_bytes} 字节的上限"
            )
        self._assert_object_present(row)
        buffer = self._read_range(row, 0, row["contentBytes"])
        return buffer.decode("utf-8", errors="replace")

    # ── diff──────────────────────────────────────

    def diff(self, params: Mapping[str, Any]) -> dict[str, Any]:
        """`diff`——`from` 对 `to`；缺 `to` 就对**当前盘上内容**。

        固定参数：`ignoreWhitespace: true` +
        `coalesceBlankGaps: true`。
        """
        rows = _load_rows(self._vault)
        from_row = self._require_row(rows, params["from"])
        to_row = self._require_row(rows, params["to"]) if params.get("to") else None
        current_bytes = to_row["contentBytes"] if to_row is not None else self._current_content_bytes(from_row)
        if from_row["contentBytes"] + current_bytes > DIFF_MAX_TOTAL_BYTES:
            raise TextVersionDiffBudgetExceededError(
                f"diff 输入为 {from_row['contentBytes'] + current_bytes} 字节，"
                f"超出 {DIFF_MAX_TOTAL_BYTES} 字节的上限"
            )
        old_text = self._read_whole_version(from_row, DIFF_MAX_TOTAL_BYTES)
        new_text = (
            self._read_whole_version(to_row, DIFF_MAX_TOTAL_BYTES)
            if to_row is not None
            else self._read_current_content(from_row)
        )
        tier = resolve_text_version_tier(max(from_row["contentBytes"], current_bytes))
        tier_limit = TEXT_VERSION_DIFF_HUNK_LIMIT[tier]
        result = compute_line_diff_hunks(
            old_text,
            new_text,
            {
                "contextLines": TEXT_VERSION_DIFF_CONTEXT_LINES[tier],
                "maxHunks": min(
                    params["limit"] if params.get("limit") is not None else tier_limit,
                    tier_limit,
                ),
                "hunkOffset": params["offset"] if params.get("offset") is not None else 0,
                "ignoreWhitespace": True,
                "coalesceBlankGaps": True,
            },
        )
        return {
            "hunks": result["hunks"],
            "offset": params["offset"] if params.get("offset") is not None else 0,
            "total": result["total"],
            "truncated": result["truncated"],
            "coarse": result["coarse"],
            "addedLines": result["addedLines"],
            "removedLines": result["removedLines"],
            "tier": tier,
        }

    def _resolve_asset_path(self, asset_id: str) -> Path:
        """`resolveAssetPath`。"""
        asset = self.resolve_asset({"assetId": asset_id})
        return self._safe_resolve(asset["path"])

    def _current_content_bytes(self, row: Mapping[str, Any]) -> int:
        """`currentContentBytes`——盘上当前大小，stat 失败回 0。"""
        try:
            return os.stat(self._resolve_asset_path(row["assetId"])).st_size
        except OSError:
            return 0

    def _read_current_content(self, row: Mapping[str, Any]) -> str:
        """`readCurrentContent`。"""
        abs_path = self._resolve_asset_path(row["assetId"])
        try:
            stat = os.stat(abs_path)
        except OSError:
            return ""
        if stat.st_size > DIFF_MAX_TOTAL_BYTES:
            raise TextVersionCurrentBudgetExceededError(
                f"当前文档为 {stat.st_size} 字节，超出 {DIFF_MAX_TOTAL_BYTES} 字节的上限"
            )
        return abs_path.read_text(encoding="utf-8", errors="replace")

    def get_latest_version_id(self, ref: Mapping[str, Any]) -> str | None:
        """`getLatestVersionId`——created_at DESC, seq DESC
        最先那行的 id；没有行回 `None`（summarize 的 base 兜底查询）。"""
        asset = self.resolve_asset(ref)
        rows = _load_rows(self._vault)
        document_rows = [row for row in rows.values() if row.get("assetId") == asset["id"]]
        if not document_rows:
            return None
        document_rows.sort(key=lambda row: (row["createdAt"], row["seq"]), reverse=True)
        return document_rows[0]["id"]

    def read_current_head(self, ref: Mapping[str, Any], max_bytes: int) -> dict[str, Any]:
        """`readCurrentHead`——活文档头窗（"第一版没得比"
        的摘要路）。有界读，15MB 和 2KB 同价。

        stat 失败回空窗**不抛**
        ——资产行在、文件不在 = 空头守卫接手，不是 404。
        """
        asset = self.resolve_asset(ref)
        abs_path = self._safe_resolve(asset["path"])
        try:
            size = os.stat(abs_path).st_size
        except OSError:
            return {"head": "", "truncated": False}
        end = min(size, max_bytes)
        with open(abs_path, "rb") as handle:
            buffer = handle.read(end)
        window = trim_utf8_window(buffer, 0, True, end >= size)
        return {"head": window["text"], "truncated": size > end}

    def summarize(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """`summarize`——summarize 收尾件。

        端点形状/三段降级/回体**照旧**（含空值回退＋真值判断：
        空串 baseVersionId 被空值回退收下、再被真值判掉跳过 diff）；**内容来路
        换血**——LLM 出网点换成「声明优先（截 50 CJK）＋统计兜底」（机械拼装器
        见模块级纯函数）；旧行为 503 支无
        出网即无对应，不建。

        字节数来路：diff 支无 target 时兜的是**当前盘上内容**，取活文档 stat
        全文长（`currentContentBytes` 同一口径）；有 target 取行上
        `contentBytes`。头窗两支同理——活文档支取 stat 全文长，不是窗长。
        """
        ref: dict[str, Any] = {}
        if body.get("assetId"):
            ref["assetId"] = body["assetId"]
        if body.get("path"):
            ref["path"] = body["path"]
        target = self.get(body["versionId"]) if body.get("versionId") else None
        base_version_id = body.get("baseVersionId")
        if base_version_id is None:
            if target is not None:
                base_version_id = target.get("baseVersionId")
            else:
                base_version_id = self.get_latest_version_id(ref)
        if base_version_id:
            diff_params: dict[str, Any] = {
                "from": base_version_id,
                "limit": TEXT_VERSION_DIFF_HUNK_LIMIT["M"],
            }
            if target is not None:
                diff_params["to"] = target["id"]
            diff = self.diff(diff_params)
            if diff["total"] > 0:
                return summarize_diff_mechanically(
                    hunks=diff["hunks"],
                    total_hunks=diff["total"],
                    added_lines=diff["addedLines"],
                    removed_lines=diff["removedLines"],
                    content_bytes=(
                        target["contentBytes"]
                        if target is not None
                        else self._current_content_bytes(self._diff_fallback_row(ref))
                    ),
                    target=target,
                )
        if target is not None:
            slice_head = self.read_content(target["id"], 0, SUMMARY_HEAD_BYTES)
            return summarize_document_mechanically(
                head=slice_head["content"],
                truncated=not slice_head["eof"],
                content_bytes=target["contentBytes"],
                target=target,
            )
        head = self.read_current_head(ref, SUMMARY_HEAD_BYTES)
        return summarize_document_mechanically(
            head=head["head"],
            truncated=head["truncated"],
            content_bytes=self._current_content_bytes(self._diff_fallback_row(ref)),
            target=None,
        )

    def _diff_fallback_row(self, ref: Mapping[str, Any]) -> dict[str, Any]:
        """活文档字节统计的行形——`_current_content_bytes` 只认 `assetId` 一键，
        这里把 ref 解析成它要的最小行形。"""
        asset = self.resolve_asset(ref)
        return {"assetId": asset["id"]}

    # ── 恢复 / 物化────────────────────────────────

    def restore(self, version_id: str, opts: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """`restore`——文档覆写为存的那一版。

        恢复前先自动快照当前内容（除非内容没变）——"恢复"永远不可能是丢工
        作的那一步。写走 tmp + rename，中途崩溃保留旧内容。
        """
        opts = opts or {}
        rows = _load_rows(self._vault)
        row = self._require_row(rows, version_id)
        self._assert_object_present(row)
        asset = self.resolve_asset({"assetId": row["assetId"]})
        abs_path = self._safe_resolve(asset["path"])
        current_hash = self._hash_file(abs_path)
        auto_snapshot: dict[str, Any] | None = None
        if current_hash != row["contentHash"]:
            save_req: dict[str, Any] = {
                "assetId": row["assetId"],
                "note": opts.get("autoSnapshotNote"),
                "origin": "restore",
                "restoredFromVersionId": version_id,
            }
            node_id = opts.get("nodeId")
            if node_id is not None:
                save_req["nodeId"] = node_id
            saved = self.save(save_req)
            auto_snapshot = saved["version"]
        object_path = self._object_read_path(row["contentHash"], row["codec"])
        tmp_path = Path(f"{abs_path}.restore-{uuid.uuid4()}.tmp")
        try:
            try:
                data = _zstd.decompress(object_path.read_bytes())
            except FileNotFoundError:
                self._mark_object_missing(row)
                raise TextVersionObjectMissingError("版本内容对象在磁盘上缺失")
            tmp_path.write_bytes(data)
            # Why os.replace 而不是 os.rename：旧行为里 `fs.rename` 是**覆盖**语义
            # （POSIX rename）；Windows 的 `os.rename` 目标存在时抛
            # FileExistsError——"恢复覆写当前文件"正是这条路径的本意。
            os.replace(tmp_path, abs_path)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        result: dict[str, Any] = {"ok": True, "path": asset["path"]}
        if auto_snapshot is not None:
            result["autoSnapshot"] = auto_snapshot
        return result

    def materialize(self, version_id: str) -> dict[str, Any]:
        """`materialize`——版本另存成工作区根一份新 `.md`。

        文件名 = `sanitizeVersionStem(title)`，撞名加 `-2` / `-3`…（`wx` 独占开），
        超过 100 → 400。落成后入册（`ensureEnrolled`）——结果是一份普通
        用户文档（文件面板看得见、agent 能按路径引用），所以落工作区根不是
        `.stardust/texts/`。
        """
        rows = _load_rows(self._vault)
        row = self._require_row(rows, version_id)
        self._assert_object_present(row)
        stem = sanitize_version_stem(row["title"])
        directory = self._workspace_dir
        directory.mkdir(parents=True, exist_ok=True)
        candidate = stem
        counter = 1
        abs_path = directory / f"{candidate}.md"
        while True:
            try:
                handle = open(abs_path, "x")
                handle.close()
                break
            except FileExistsError:
                counter += 1
                if counter > 100:
                    raise TextVersionMaterializeCollisionError(f"同名文件太多，无法生成唯一名称：{stem}.md")
                candidate = f"{stem}-{counter}"
                abs_path = directory / f"{candidate}.md"
        object_path = self._object_read_path(row["contentHash"], row["codec"])
        try:
            try:
                data = _zstd.decompress(object_path.read_bytes())
            except FileNotFoundError:
                self._mark_object_missing(row)
                raise TextVersionObjectMissingError("版本内容对象在磁盘上缺失")
            abs_path.write_bytes(data)
        except BaseException:
            abs_path.unlink(missing_ok=True)
            raise
        outcome = self._vault.enroll_asset(abs_path)
        if outcome.kind != "enrolled":
            raise TextVersionEnrollFailedError(f"文本资产入册失败：{outcome.reason}")
        return {
            "ok": True,
            "assetId": outcome.record["id"],
            "path": f"{candidate}.md",
            "name": f"{candidate}.md",
        }


__all__ = [
    "DIFF_MAX_TOTAL_BYTES",
    "OBJECTS_DIR",
    "SNAPSHOT_MAX_ATTEMPTS",
    "SUMMARY_HEAD_BYTES",
    "SUMMARY_NOTE_CJK_MAX_CHARS",
    "TEXT_VERSION_CODEC",
    "TEXT_VERSION_CONTENT_CHUNK_MAX_BYTES",
    "TEXT_VERSION_MAX_PER_DOCUMENT",
    "TEXT_VERSION_MAX_STORED_BYTES_PER_DOCUMENT",
    "TEXT_VERSION_NOTE_MAX_CHARS",
    "TEXT_VERSION_SUMMARY_DIFF_BUDGET_CHARS",
    "TEXT_VERSION_TITLE_MAX_CHARS",
    "TEXT_VERSION_TRACKED_EXTENSIONS",
    "TEXT_VERSION_WORKSPACE_SOFT_QUOTA_BYTES",
    "TextVersionContentBudgetExceededError",
    "TextVersionCurrentBudgetExceededError",
    "TextVersionDiffBudgetExceededError",
    "TextVersionDocumentNotFoundError",
    "TextVersionEnrollFailedError",
    "TextVersionError",
    "TextVersionFileNotFoundError",
    "TextVersionMaterializeCollisionError",
    "TextVersionNotFoundError",
    "TextVersionObjectMissingError",
    "TextVersionObjectUnavailableError",
    "TextVersionPathTraversalError",
    "TextVersionRefRequiredError",
    "TextVersion",
    "TextVersionSnapshotUnstableError",
    "TMP_DIR",
    "VERSIONS_DIR",
    "is_text_version_tracked_path",
    "resolve_text_version_tier",
    "row_to_version",
    "sanitize_version_stem",
    "summarize_diff_mechanically",
    "summarize_document_mechanically",
    "text_version_object_extension",
    "trim_utf8_window",
    "truncate_cjk",
]
