r"""粘贴文本建一份 `.md` 资产。

`POST /api/files/text-asset` 的服务层。与 `Vault.create_text_asset` 的分工：后者走
`AssetStore.create`，是画布「新建文本节点」那条——调用方给名字；本模块是粘贴/剪贴板
那条——名字从内容首行派生。两者命名语义不同，不要混用。

## 行为

| 环节 | 行为 |
|---|---|
| `derive_text_asset_stem` | 首行 → `sanitize_file_name` → 空则 `timestamp_fallback_name` |
| `sanitize_file_name` | 违禁字符→空格、空白折叠、两端修剪、去前导点、12 代码点截断 |
| `timestamp_fallback_name` | UTC `text-YYYYMMDD-HHMMSS` |
| 写盘 | `wx` 独占（Python `open(..., "x")` 即 `O_EXCL`）；撞名 `-2`、`-3`…；超过 100 次拒绝 |
| 目录 | 父目录递归建好后进写循环 |
| 入册 | 成功入册；被拒则抛错，提示文件已写但不可用 |
| 首版本记账 | fire-and-forget；无 textVersions 服务时为空操作 |
| 回执 | `{ok:true, assetId, path}` |
| 位置 | 工作区根（不是 `.stardust/texts/`） |

## 两处容易踩的差别

- **落盘字节**：按 UTF-8 原样写，不做换行翻译。Python 的 `open(..., "x")` 默认
  `newline=None` 会把 LF 翻译成 CRLF——必须显式传空串：
  `newline=""`，否则同一份内容会写出不同字节（有测试钉住）。
- **空白类语义**：ECMAScript 的 `\s` 不含 `\x85`（NEL）；Python `re` 的空白类
  却含它——用自定义字符类对齐，否则 `a\x85b` 会被折叠，而按语言语义应保留。
"""

import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .value_semantics import trim_text, is_truthy
from .vault import Vault

# 名字上限（代码点数）。
DEFAULT_NAME_MAX_CHARS = 12

# 撞名重试上限：-2 … -100，第 101 次抛。
STARDUST_TEXTS_MAX_RENAME_ATTEMPTS = 100

# 违禁字符 → 替换成空格。
_JS_FORBIDDEN_CHARACTER_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')

# 空白类：ECMAScript 的 `\s`（WhiteSpace + LineTerminator）不含 `\x85` / `\x1c-\x1f`
# （后者已被上一组收走）；Python 的 `\s` 含 `\x85`，用这个自定义类对齐。
_JS_WHITESPACE_RE = re.compile(
    r"[\t\n\v\f\r    -     　﻿]+"
)

# 前导点：只去开头的连续点，`a..b` 中间的点不去。
_LEADING_DOTS_RE = re.compile(r"^\.+")


def sanitize_file_name(seed: Any) -> str:
    """清洗文件名：违禁字符换空格、空白折叠、修剪两端、去前导点、截断到 12 代码点。

    - 假值判定走 `is_truthy`：`""` / `None` / `0` → 空串。
    - 按**代码点**截断：emoji 算 1，切 12 不会劈开代理对。
    - 两处修剪用 `trim_text`（含 U+FEFF）；`str.strip` 不含。
    """
    if not is_truthy(seed):
        return ""
    if not isinstance(seed, str):
        # 非字符串到这里抛 TypeError（DTO 闸已在路由外挡）；服务层照抛不静默，
        # 与 `vault.ensure_md_name` 同判据。
        raise TypeError(f"file name seed must be a string, got {type(seed).__name__}")
    cleaned = _JS_FORBIDDEN_CHARACTER_RE.sub(" ", seed)
    cleaned = _JS_WHITESPACE_RE.sub(" ", cleaned)
    cleaned = trim_text(cleaned)
    cleaned = _LEADING_DOTS_RE.sub("", cleaned)
    cleaned = trim_text(cleaned)
    if not cleaned:
        return ""
    chars = list(cleaned)
    if len(chars) > DEFAULT_NAME_MAX_CHARS:
        cleaned = trim_text("".join(chars[:DEFAULT_NAME_MAX_CHARS]))
    return cleaned


def timestamp_fallback_name(now: datetime | None = None) -> str:
    """UTC 的 `text-YYYYMMDD-HHMMSS` 时间戳名。

    Why 取 UTC 而不是本地时区：名字里带本地时区会让两台时区不同的机器对同一时刻
    起出不同的名字。
    """
    moment = now if now is not None else datetime.now(timezone.utc)
    return "text-" + moment.astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")


def derive_text_asset_stem(content: str, now: datetime | None = None) -> str:
    """首行洗名字，洗不出落时间戳。

    只按 `\n` 切首行——`"abc\r"` 是首行（其中的回车符在违禁组里被洗掉），不是"两个
    换行符都切"。
    """
    if not isinstance(content, str):
        raise TypeError(f"text asset content must be a string, got {type(content).__name__}")
    first_line = content.split("\n", 1)[0]
    return sanitize_file_name(first_line) or timestamp_fallback_name(now)


class TextAssetPathTraversalError(Exception):
    """越界闸。

    基名洗不出路径分隔符，这一格**不可达**——保留这道闸：将来有人改
    `sanitize_file_name` 时，闸还在。
    """


class TextAssetNameCollisionsExhaustedError(Exception):
    """撞名 100 次还没位置。文案在抛出点。"""


class TextAssetEnrollFailedError(Exception):
    """文件已落盘、入册被拒。"""


def _resolve_under_workspace(workspace_dir: Path, relative_path: str) -> Path:
    """把相对路径解析到工作区下：词法判据，越界抛。

    解析 = `abspath` + `normpath` + `join`；判据 = 相对路径以 `..` 开头或是绝对路径。
    跨盘符的 `os.path.relpath` 会抛 `ValueError`，同样按拒绝处理。两层判据**只做词法**，
    不解析符号链接——不额外加 `realpath` 加固。
    """
    base = os.path.abspath(os.fspath(workspace_dir))
    resolved = os.path.normpath(os.path.join(base, relative_path))
    try:
        relative = os.path.relpath(resolved, base)
    except ValueError:
        raise TextAssetPathTraversalError() from None
    if relative.startswith("..") or os.path.isabs(relative):
        raise TextAssetPathTraversalError()
    return Path(resolved)


def create_text_asset_file(
    vault: Vault,
    content: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """建一份新的 `.md`，绝不覆盖。

    流程：派生基名 → `mkdir` 父目录 → `wx` 独占写循环（撞名 `-2`/`-3`…）→ 入册 → 回执。
    入册失败**抛**：文件留在盘上——文件在、只是没有行。
    """
    if not isinstance(content, str):
        raise TypeError(f"text asset content must be a string, got {type(content).__name__}")
    stem = derive_text_asset_stem(content, now)
    candidate_stem = stem
    counter = 1
    actual_rel_path = f"{candidate_stem}.md"
    abs_path = _resolve_under_workspace(vault.workspace_dir, actual_rel_path)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    while True:
        try:
            # 写盘不做换行翻译：缺了 `newline=""`，Windows 上 LF 会被翻译成 CRLF，
            # 同一份内容会写出不同字节（有测试钉住）。
            with open(abs_path, "x", encoding="utf-8", newline="") as handle:
                handle.write(content)
            break
        except FileExistsError:
            counter += 1
            if counter > STARDUST_TEXTS_MAX_RENAME_ATTEMPTS:
                raise TextAssetNameCollisionsExhaustedError(
                    f"同名文件太多，无法生成唯一名称：{stem}.md"
                )
            candidate_stem = f"{stem}-{counter}"
            actual_rel_path = f"{candidate_stem}.md"
            abs_path = _resolve_under_workspace(vault.workspace_dir, actual_rel_path)

    outcome = vault.enroll_asset(abs_path)
    if outcome.kind != "enrolled":
        # 入册失败这一格还记一条 warn 再抛；路由层 500 时统一记 error 日志。
        raise TextAssetEnrollFailedError(
            f"文本资产入册失败（{outcome.reason}）；文件已写入 "
            f"{actual_rel_path}，但对齐完成前不可用"
        )
    # 首版本记账 fire-and-forget：没有 textVersions 服务时为空操作——本侧没有该服务，
    # 按其自身守卫跳过。
    return {
        "ok": True,
        "assetId": outcome.record["id"],  # type: ignore[index]
        "path": actual_rel_path,
    }


__all__ = [
    "DEFAULT_NAME_MAX_CHARS",
    "STARDUST_TEXTS_MAX_RENAME_ATTEMPTS",
    "TextAssetEnrollFailedError",
    "TextAssetNameCollisionsExhaustedError",
    "TextAssetPathTraversalError",
    "create_text_asset_file",
    "derive_text_asset_stem",
    "sanitize_file_name",
    "timestamp_fallback_name",
]
