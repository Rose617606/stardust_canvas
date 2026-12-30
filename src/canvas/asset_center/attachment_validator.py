r"""资产中心附件校验器与协议常量。

| 符号 | 职责 |
|---|---|
| `ENTITY_TYPES` / `ENTITY_SORT_MODES` / `ATTACHMENT_EXTENSIONS` | 实体类型、排序方式与各附件 kind 的扩展白名单 |
| `ATTACHMENT_FORMATS` / `extension_of` | 由扩展白名单派生的允许格式表；文件名 → 小写扩展名（不含前导点） |
| `validate_attachment_format` | 校验附件扩展名是否属于该 kind 的白名单 |
| `build_ext_to_kind` / `kind_for_extension` / `kind_for_filename` | 扩展名 → 附件 kind 的反查（懒建缓存） |
| `max_attachments_for_type` / `validate_attachment_count` | 附件数量上限（恒无穷）与数量校验（恒通过） |

关键语义：

- **`max_attachments_for_type` 恒回 `float("inf")`**——所谓「custom <= 12」
  上限**不存在于这份代码**；`validate_attachment_count` 因此恒 `{ok: true}`
  （有测试钉死「恒 ok」，防有人照注释"补上"上限）。这是有意的非限制。
- `extension_of` 取扩展名后转小写，再去掉一个前导点。Why 自写 `_js_extname`
  而不是 `pathlib.Path.suffix`：JS 的 extname 有「前导点不算」「尾点不算」
  「最后分隔符之后的点才算」三条判据（`trail.`/`.hidden`/`a.b.c` 三格），
  有测试逐格钉住——用 Path.suffix 那三格的答案未经逐格核过。
- `ATTACHMENT_FORMATS` 的 `allowed` 输出是**数组**且顺序 = `ATTACHMENT_EXTENSIONS`
  的声明顺序——Python 侧用 list 保序，不用 set（set 无序，输出会漂）。
- `kind_for_extension` 只去**一个**前导点：`..png` → `.png` → 查表失败。
"""

from __future__ import annotations

from typing import Any

ENTITY_TYPES: list[str] = ["character", "scene", "style_pack", "prop", "custom"]
ENTITY_SORT_MODES: list[str] = ["updated_at", "use_count"]

# 每个 kind 的扩展白名单
ATTACHMENT_EXTENSIONS: dict[str, list[str]] = {
    "image": ["png", "jpg", "jpeg", "webp", "gif", "heic", "heif"],
    "video": ["mp4", "webm"],
    "audio": ["mp3", "wav", "m4a", "ogg"],
    "text": ["txt", "md", "json", "jsonl", "yaml", "yml", "csv"],
    "document": [
        "pptx",
        "ppt",
        "pot",
        "potx",
        "pps",
        "ppsx",
        "dps",
        "dpt",
        "pptm",
        "potm",
        "ppsm",
        "doc",
        "dot",
        "wps",
        "wpt",
        "docx",
        "dotx",
        "docm",
        "dotm",
        "xls",
        "xlt",
        "et",
        "ett",
        "xlsx",
        "xltx",
        "xlsb",
        "xlsm",
        "xltm",
        "ets",
        "pdf",
    ],
}

# 由 ATTACHMENT_EXTENSIONS 派生
ATTACHMENT_FORMATS: dict[str, list[str]] = {
    kind: list(extensions) for kind, extensions in ATTACHMENT_EXTENSIONS.items()
}

# 附件 kind 名单（按声明顺序）
ATTACHMENT_KINDS: list[str] = list(ATTACHMENT_EXTENSIONS.keys())


def _js_extname(filename: str) -> str:
    """取扩展名（含前导点）：前导点不算、尾点不算、仅最后分隔符之后的点才算。"""
    last_slash = max(filename.rfind("/"), filename.rfind("\\"))
    last_dot = filename.rfind(".")
    if last_dot == -1 or last_dot <= last_slash:
        return ""
    if last_dot == last_slash + 1:  # 前导点（.hidden）
        return ""
    if last_dot == len(filename) - 1:  # 尾点（trail.）
        return ""
    return filename[last_dot:]


def extension_of(filename: str) -> str:
    """文件名 → 小写扩展名（不含前导点）；无扩展名回空串。"""
    extension = _js_extname(filename).lower()
    return extension[1:] if extension.startswith(".") else extension


def _allowed(kind: str) -> list[str]:
    """取某 kind 的扩展白名单——未知 kind 时抛 `TypeError`。Why 不兜成空表：
    DTO 的 kind 白名单把未知 kind 挡在路由之外，服务层到不了这一格；兜了就是
    既有代码没有的行为（有测试钉住这一格会崩）。"""
    try:
        return ATTACHMENT_FORMATS[kind]
    except KeyError:
        raise TypeError(f"unknown attachment kind: {kind!r}") from None


def validate_attachment_format(kind: str, filename: str) -> dict[str, Any]:
    """校验附件扩展名是否属于该 kind 的白名单。

    两格失败体：`{ok: false, reason, allowed}`（无扩展名 / 扩展名不在白名单）；
    成功体只有 `{ok: true}`。
    """
    allowed = _allowed(kind)
    extension = extension_of(filename)
    if not extension:
        return {
            "ok": False,
            "reason": (
                f'附件 "{filename}" 没有扩展名；{kind} 只接受以下扩展名之一：'
                f'{", ".join(allowed)}'
            ),
            "allowed": allowed,
        }
    if extension not in allowed:
        return {
            "ok": False,
            "reason": (
                f'附件 "{filename}" 的扩展名 "{extension}" 不能用于 '
                f'kind={kind}；允许的扩展名：{", ".join(allowed)}'
            ),
            "allowed": allowed,
        }
    return {"ok": True}


_EXT_TO_KIND_CACHE: dict[str, str | None] | None = None


def build_ext_to_kind() -> dict[str, str | None]:
    """扩展 → kind 的懒建缓存表（首次调用时构建，之后复用）。"""
    global _EXT_TO_KIND_CACHE
    if _EXT_TO_KIND_CACHE is not None:
        return _EXT_TO_KIND_CACHE
    mapping: dict[str, str | None] = {}
    for kind, extensions in ATTACHMENT_EXTENSIONS.items():
        for extension in extensions:
            mapping[extension] = kind
    _EXT_TO_KIND_CACHE = mapping
    return mapping


def kind_for_extension(extension: str) -> str | None:
    """扩展名 → kind：小写化 + 去一个前导点后查表；查不到回 `None`。"""
    normalized = extension.lower()
    if normalized.startswith("."):
        normalized = normalized[1:]
    return build_ext_to_kind().get(normalized)


def kind_for_filename(filename: str) -> str | None:
    """按文件名推附件 kind；无扩展名时回 `None`。"""
    extension = extension_of(filename)
    if not extension:
        return None
    return kind_for_extension(extension)


def max_attachments_for_type(_type: str) -> float:
    """附件数量上限：恒 `float("inf")`（有意不设上限）。"""
    return float("inf")


def validate_attachment_count(
    type_: str, current_count: int, added_count: int
) -> dict[str, Any]:
    """附件数量校验：上限恒为无穷 → 恒 `{ok: true}`。"""
    maximum = max_attachments_for_type(type_)
    if maximum == float("inf"):
        return {"ok": True}
    next_total = current_count + added_count
    if next_total > maximum:
        return {
            "ok": False,
            "reason": (
                f'实体类型 "{type_}" 最多允许 {maximum} 个附件'
                f"（当前已有 {current_count} 个，本次新增 {added_count} 个）"
            ),
            "max": maximum,
            "current": current_count,
        }
    return {"ok": True}
