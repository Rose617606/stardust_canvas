"""资产中心导入导出的 ZIP 小工具。

包括：文件名清洗、清单主版本号解析、ZIP 缓冲读取与清单条目定位，以及几件
JS 内建语义的对应物（成员访问、字符串化、左填充、ISO 时间）。

行为要点：

- 文件名截断按 UTF-16 码元计（上限 100 个码元）：60 个 emoji 只保留 50 个，
  所以必须走 `slice_text`，不能改成 Python 字符串切片。
- 清洗先做 NFC 归一（组合字符会先合成）；非法字符的连续段并成一个 `_`
  （`a<b>c` → `a_b_c`）；空格在允许集内，不会被替换。
- 纯空白不算空：长度大于 0 就原样返回，只有空串才回退到 fallback。
- ZIP 读取跳过目录项；键是条目名原样（`/` 分隔，不做归一）；同名条目后写赢。
- 坏 ZIP 的异常文案由底层库决定，路由把它拼进 `Invalid ZIP: …`；文案只求
  可诊断，不承诺固定措辞。
- 清单定位根优先；否则取字典序最小的子目录清单。排序键是条目名的码点序，
  本地化比较跟随运行时默认 locale（跨机器可变）：ASCII 名两种序一致，
  非 ASCII 子目录名可能选中不同条目——该差异不追。
- 主版本号按 JS 数值转换（不是 parseInt）：`"1e2"` → 100、`" 12 "` → 12、
  `"0x10"` → 16、`"Infinity"` → ∞、`"5."` → 5；`".5"` 切出的首段是空串，
  结果为 0。
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from datetime import datetime, timezone
from typing import Any

from canvas.number_parse import parse_number
from canvas.text_units import slice_text

# 清单格式版本号。
MANIFEST_VERSION = "1.0"

# 清单文件名；根清单与子目录清单都按这个名字找。
MANIFEST_FILENAME = "manifest.json"

# 文件名里的非法字符段：连续命中并成一个 `_`（正则末尾的 `+` 承重）。
_FORBIDDEN_RUN = re.compile('[/\\\\<>:"|?*\x00-\x1f]+')
_LEADING_DOTS_OR_UNDERSCORES = re.compile(r"^[._]+")
_UNDERSCORE_RUN = re.compile(r"_{2,}")
_EDGE_UNDERSCORES = re.compile(r"^_+|_+$")

# 文件名保留的码元数上限（按 UTF-16 码元计）。
_MAX_FILENAME_UNITS = 100


def sanitize_for_filename(name: str, fallback: str = "entity") -> str:
    """清洗文件名：NFC 归一、非法字符段并成 `_`、去首尾点与下划线、
    按 UTF-16 码元截断；结果为空串时返回 `fallback`。"""
    cleaned = unicodedata.normalize("NFC", name)
    cleaned = _FORBIDDEN_RUN.sub("_", cleaned)
    cleaned = _LEADING_DOTS_OR_UNDERSCORES.sub("", cleaned)
    cleaned = _UNDERSCORE_RUN.sub("_", cleaned)
    cleaned = _EDGE_UNDERSCORES.sub("", cleaned)
    cleaned = slice_text(cleaned, 0, _MAX_FILENAME_UNITS)
    return cleaned if len(cleaned) > 0 else fallback


def parse_manifest_major(version: str) -> float:
    """取清单主版本号：按 `.` 切出首段，再做 JS 数值转换。

    返回 `float`；`parse_number` 的 `None` 出口在这里映射成 NaN，由调用方
    按 NaN 判断。
    """
    head = version.split(".")[0]
    parsed = parse_number(head)
    return float("nan") if parsed is None else parsed


def read_zip_buffer_to_map(zip_buffer: bytes) -> dict[str, bytes]:
    """把 ZIP 缓冲读成「条目名 → 内容」。

    目录项（名字以 `/` 结尾）跳过；同名条目后写赢（后出现的覆盖先出现的）。
    键保持条目名原样，不做归一。
    """
    entries: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(zip_buffer)) as archive:
        for info in archive.infolist():
            if info.filename.endswith("/"):
                continue
            entries[info.filename] = archive.read(info)
    return entries


def find_manifest_entry(entries: dict[str, bytes]) -> dict[str, Any] | None:
    """定位清单条目：根 manifest 优先，否则取字典序最小的子目录 manifest；
    都没有回 `None`。"""
    root = entries.get(MANIFEST_FILENAME)
    if root is not None:
        return {"data": root, "dirPrefix": ""}
    subdir_manifests = [
        {"name": name, "data": data}
        for name, data in entries.items()
        if name.endswith(f"/{MANIFEST_FILENAME}")
    ]
    if len(subdir_manifests) == 0:
        return None
    subdir_manifests.sort(key=lambda item: item["name"])
    first = subdir_manifests[0]
    return {
        "data": first["data"],
        "dirPrefix": first["name"][: -len(MANIFEST_FILENAME)],
    }


# ── JS 内建语义的对应物（成员访问、字符串化、左填充、ISO 时间）────────


class _Undefined:
    """JS `undefined` 的哨兵。

    Why 用哨兵而不是 `None`：清单版本号在缺键（或值不是对象）时是
    `undefined`，显式为 null 时是 `null`；两者字符串化后分别是
    `"undefined"` 与 `"null"`，出网结果不同，必须分开。"""

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return "undefined"


UNDEFINED = _Undefined()


def js_member(value: Any, key: str) -> Any:
    """JS 成员访问 `value[key]`。

    - 对象（`dict`）→ 取键，缺键是 `UNDEFINED`；
    - `null` / `undefined` → 抛 `TypeError`（非 Http 异常，走 500
      `internal_error` 信封）；
    - 其它标量 / 数组 → `UNDEFINED`（JS 里对非对象读成员得 `undefined`，不抛）。

    ⚠️ 数组在 JS 里也能读成员（读出来是 `undefined`），所以这里不把数组当对象。
    """
    if isinstance(value, dict):
        return value.get(key, UNDEFINED)
    if value is None or value is UNDEFINED:
        raise TypeError(f"Cannot read properties of null (reading '{key}')")
    return UNDEFINED


def js_string(value: Any) -> str:
    """JS 字符串化语义（只用在版本号那一句错误文案上）。

    数字只覆盖到「整数值不带小数点」；`1e21` 以上 JS 走指数形式，未覆盖；
    完整实现见 `src/canvas/generation_sweep.py` 的 `_js_number_text`。
    数组按逗号拼接（`null` / `undefined` 项视为空串）；对象一律给出
    `[object Object]`。
    """
    if value is UNDEFINED:
        return "undefined"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        # JSON 没有 Infinity/NaN 字面量，但 1e999 这类数值会溢出成 Infinity；
        # 字符串化为 "Infinity" / "NaN"（不是 Python 的 "inf"）。
        if value != value:
            return "NaN"
        if value == float("inf"):
            return "Infinity"
        if value == float("-inf"):
            return "-Infinity"
        if value.is_integer() and abs(value) < 1e21:
            return str(int(value))
        return repr(value)
    if isinstance(value, list):
        return ",".join(
            "" if item is None or item is UNDEFINED else js_string(item)
            for item in value
        )
    return "[object Object]"


def js_pad_start(value: Any, target_length: int, fill: str = "0") -> str:
    """左填充：把 `value` 字符串化后补到目标长度（默认用 `"0"`）。

    Why 不用 `str.zfill`：负数语义不同——JS 的左填充加在最左（`-1` 补三位
    得 `"0-1"`），`zfill` 保留符号位（得 `"-01"`）。
    """
    text = js_string(value)
    if len(text) >= target_length:
        return text
    return fill * (target_length - len(text)) + text


def js_to_iso_string(epoch_ms: int) -> str:
    """把毫秒时间戳格式成 ISO 8601：UTC、毫秒三位、`Z` 结尾。

    Why 不用 `datetime.isoformat()`：它给 `+00:00` 而不是 `Z`，且微秒位是
    6 位。负数时间戳按 JS Date 语义处理（`-1` ms → `1969-12-31T23:59:59.999Z`）。
    """
    seconds, milliseconds = divmod(epoch_ms, 1000)
    moment = datetime.fromtimestamp(seconds, tz=timezone.utc)
    return f"{moment.strftime('%Y-%m-%dT%H:%M:%S')}.{milliseconds:03d}Z"
