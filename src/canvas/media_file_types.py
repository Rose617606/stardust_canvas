r"""扩展名 → 业务类型：`EXT_TYPE_MAP` 全表 + `detect_file_type`。

## 与 vault 里那张表的差别（Why 不直接复用 `vault._MEDIA_TYPE_BY_EXTENSION`）

vault 那张表来自 `AssetStore` 入册那条链——两张表本来就是**两张**，成员不同：

| 扩展名 | `EXT_TYPE_MAP`（本表） | vault 那张 |
|---|---|---|
| `.svg` / `.json` / `.pdf` / `.docx` / `.csv` / `.xlsx` / `.pptx` / `.htable` | **在** | 不在 |
| 其余 | 相同 | 相同 |

上传/导入这条链用的就是本表，URL 导入路径的 `detect_file_type` 也查它。拿 vault
那张表顶替，`.json` 的 URL 会被送进 `files/` 而不是 `texts/`——**一个能查出来的
静默偏差**，所以各归各。
"""

from __future__ import annotations

from typing import Any, Mapping

# 上传/导入链的扩展名 → 业务类型表。
EXT_TYPE_MAP: Mapping[str, str] = {
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".gif": "image",
    ".bmp": "image",
    ".svg": "image",
    ".heic": "image",
    ".heif": "image",
    ".mp4": "video",
    ".mov": "video",
    ".avi": "video",
    ".mkv": "video",
    ".webm": "video",
    ".mp3": "audio",
    ".wav": "audio",
    ".aac": "audio",
    ".flac": "audio",
    ".ogg": "audio",
    ".m4a": "audio",
    ".txt": "text",
    ".md": "text",
    ".json": "text",
    ".pdf": "file",
    ".docx": "file",
    ".csv": "file",
    ".xlsx": "file",
    ".pptx": "file",
    ".htable": "file",
}


def detect_file_type(filename: Any) -> str:
    """扩展名 → 业务类型。

    切点是**整个字符串的最后一个点**（不是 `path.extname`）——`a.b/c` 的"扩展名"
    是 `.b/c`，查不出 → `file`。非字符串一律从宽回 `file`
    （与 `vault.detect_file_type` 同一判据、同一处已记录收紧）。
    """
    if not isinstance(filename, str):
        return "file"
    dot = filename.rfind(".")
    if dot < 0:
        return "file"
    return EXT_TYPE_MAP.get(filename[dot:].lower(), "file")


# 资产库入册另有一张表——与上一张**不是同一张**（没有 `.svg` / `.json` /
# `.pdf` 族）。`import-external` 的回执 `type` 走这一张（回执字段 = 资产库行
# 类型），行本体由 vault 的 mime 路径算——两个口径在少数扩展名上不同，
# 回执**跟资产库行类型**。
ASSET_STORE_TYPE_MAP: Mapping[str, str] = {
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".gif": "image",
    ".bmp": "image",
    ".heic": "image",
    ".heif": "image",
    ".mp4": "video",
    ".mov": "video",
    ".avi": "video",
    ".mkv": "video",
    ".webm": "video",
    ".mp3": "audio",
    ".wav": "audio",
    ".aac": "audio",
    ".flac": "audio",
    ".ogg": "audio",
    ".m4a": "audio",
    ".txt": "text",
    ".md": "text",
}


def asset_store_infer_type(filename: Any) -> str:
    """资产库入册的扩展名 → 业务类型。

    取**整个字符串的最后一个点**起的后缀并小写，查 `ASSET_STORE_TYPE_MAP`，
    查不出回 `file`。没有点 → 拿整串去查 → 查不出 → `file`（与 `detect_file_type`
    的"无点回 file"同一判据，路径不同）。
    """
    if not isinstance(filename, str):
        return "file"
    dot = filename.rfind(".")
    extension = filename[dot:].lower() if dot >= 0 else filename.lower()
    return ASSET_STORE_TYPE_MAP.get(extension, "file")


__all__ = [
    "ASSET_STORE_TYPE_MAP",
    "EXT_TYPE_MAP",
    "asset_store_infer_type",
    "detect_file_type",
]
