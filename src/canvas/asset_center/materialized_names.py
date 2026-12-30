"""物化文件名计算：排序、重名去重、清洗与字节截断。

关键语义：

- **排序**：按 `(ord, id)` 排序——`ord` 相同按 `id` 字典序，**不按原始数组顺序**。
- **重名去重**：`used` 集合按小写比较（大小写不敏感）；重名时在最后一个点前插
  `-2`/`-3`…（形如 `stem-counter.ext`）。
- **清洗**：NFC 归一 → `/\\<>:"|?*` 与 U+0000–U+001F 全替换成 `_` →
  去两端空白（`trim_text`，与 JS `trim` 同语义）→ 空名回 `"file"`。
- **字节截断**：按 UTF-8 字节数截到 255；全截光回 `"file"`。

三个函数：

- `sanitize_materialized_name`：清洗单个文件名，末尾走字节截断。
- `truncate_to_bytes`：按 UTF-8 字节数截断，截光时回退兜底名。
- `compute_materialized_names`：批量算出 attachment id → 最终文件名。
"""

from __future__ import annotations

import unicodedata
from typing import Any

from canvas.value_semantics import trim_text

# 非法字符类：`/\<>:"|?*` 与 U+0000–U+001F 控制字符
_INVALID_NAME_CHARS = set('/\\<>:"|?*') | set(chr(code) for code in range(0x20))
_FALLBACK_NAME = "file"  # 清洗或截断后为空时使用的兜底名
_MAX_NAME_BYTES = 255  # 单个文件名的 UTF-8 字节数上限


def sanitize_materialized_name(name: str) -> str:
    """清洗单个文件名：NFC 归一、非法字符替换成 `_`、去两端空白，空名用兜底名，最后按 UTF-8 截到 255 字节。"""
    normalized = unicodedata.normalize("NFC", name)
    cleaned = "".join(
        "_" if character in _INVALID_NAME_CHARS else character
        for character in normalized
    )
    cleaned = trim_text(cleaned)
    safe = cleaned if len(cleaned) > 0 else _FALLBACK_NAME
    return truncate_to_bytes(safe, _MAX_NAME_BYTES)


def truncate_to_bytes(value: str, max_bytes: int) -> str:
    """按 UTF-8 字节数截断 `value`：字节数不超过 `max_bytes` 时原样返回；超过则按字符累计到不超上限为止，截光时回退兜底名。"""
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value
    out_chars: list[str] = []
    byte_count = 0
    for character in value:
        char_bytes = len(character.encode("utf-8"))
        if byte_count + char_bytes > max_bytes:
            break
        out_chars.append(character)
        byte_count += char_bytes
    out = "".join(out_chars)
    return out if len(out) > 0 else _FALLBACK_NAME


def compute_materialized_names(
    attachments: list[dict[str, Any]],
) -> dict[str, str]:
    """计算 attachment id → 物化文件名：先按 `(ord, id)` 排序，再逐个清洗，重名时在最后一个点前插 `-2`/`-3`…。"""
    sorted_attachments = sorted(
        attachments,
        key=lambda attachment: (
            attachment["ord"],
            attachment["id"],
        ),
    )
    used: set[str] = set()
    final_names: dict[str, str] = {}
    for attachment in sorted_attachments:
        base = sanitize_materialized_name(attachment["originalFilename"])
        candidate = base
        key = candidate.lower()
        if key in used:
            stem, dot, ext = base.rpartition(".")
            # 无点分支：stem=base、dot/ext 都为空
            if not dot:
                stem, ext = base, ""
            counter = 2
            while key in used:
                candidate = f"{stem}-{counter}{dot}{ext}"
                key = candidate.lower()
                counter += 1
        used.add(key)
        final_names[attachment["id"]] = candidate
    return final_names
