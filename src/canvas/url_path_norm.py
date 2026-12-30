r"""JS `new URL(input, base).pathname` —— WHATWG URL 的**路径抽取**子集（媒体-3 的判据层）。

| 这层的函数 | 职责 |
|---|---|
| `url_pathname` | 取 `new URL(source, "http://stardust.local").pathname` 那条路径 |
| `to_string` | 同一句里 `new URL` 对**数组**调用的隐式 `ToString`（同名参数出现多次时给数组） |

## 为什么单开一份而不是"随手 `urllib.parse`"

`urllib.parse.urlsplit(source).path` 与本函数在**同一批输入上给出不同的路径**，
而这些差别**每一条都改变路由的结局**（`/files/` 那一支 → 去工作区取文件；
`/files/id/` 那一支 → 去资产库查；其余 → 400）。逐条列出（全部逐格真跑）：

| 输入 | 本函数（`new URL` 同） | `urlsplit(...).path` | 差别为什么有后果 |
|---|---|---|---|
| `\files\a.mp4` | `/files/a.mp4` | `\files\a.mp4` | 特殊 scheme 把 `\` 当 `/`；`urlsplit` 不当 |
| `files/a.mp4` | `/files/a.mp4` | `files/a.mp4` | 相对路径要**并到 base 上**；`urlsplit` 不并 |
| `/files/./a.mp4` | `/files/a.mp4` | `/files/./a.mp4` | 点段要消解 |
| `/files/%2e%2e/a.mp4` | `/a.mp4` | `/files/%2e%2e/a.mp4` | `%2e` **算**点段 |
| `/files/中文.mp4` | `/files/%E4%B8%AD%E6%96%87.mp4` | `/files/中文.mp4` | 非 ASCII 要 UTF-8 百分号编码 |
| `/files/a b.mp4` | `/files/a%20b.mp4` | `/files/a b.mp4` | 空格要编码 |
| `//example.com/files/a.mp4` | `/files/a.mp4` | `/files/a.mp4` | 这一格两者**同**（协议相对） |
| `http://exa mple.com/x` | **抛** | `/x` | 主机非法要当场抛 |
| `http://example.com:abc/x` | **抛** | `/x` | 端口非法要当场抛 |
| `https:files/a.mp4` | `/a.mp4` | `files/a.mp4` | 少斜杠：scheme ≠ base 的 scheme ⇒ 走 authority |
| `http:files/a.mp4` | `/files/a.mp4` | `files/a.mp4` | 少斜杠：scheme **=** base 的 scheme ⇒ 走 relative |
| `c:\videos\a.mp4` | `\videos\a.mp4` | `\videos\a.mp4` | 非特殊 scheme 走 opaque path（反斜杠**不**当分隔符、点段**不**消解） |

## ★ 期望值来路：**逐格真跑**，不是照着规范/代码推

`tests/canvas/playback_pathname_cases.py` 里那张表由逐格真跑确定，
`tests/canvas/test_url_path_norm.py` 拿它对每一行断言。**改本文件之前先跑那张表**。

⚠️ 一条**规范文本与真跑不一致**的地方，按真跑走：`^`（U+005E）在路径里被编码成 `%5E`，
而规范里 path percent-encode set 那一版没有列它（0x20…0x7E 每个字符逐格真跑确定）。
**判据以真跑为准**，见 `_PATH_ASCII_ENCODE` 的注释。

## 没建模的状态（记录在案）

主机那一格只做到"够判抛不抛"：**IDNA/punycode 映射、IPv4 规范化、完整 IPv6 语法、
各 scheme 的默认端口**都没有建模。影响面**只在主机本身稀奇古怪的输入上**——
路径抽取（本函数唯一的产品）与它们无关。逐格真跑过的 166 行里没有一行落在这几个状态上。
"""

from __future__ import annotations

import re
from typing import Any, Final


class InvalidUrlError(ValueError):
    """输入当不了 URL 时抛这个错。

    Why 继承 `ValueError`：它就是"这个串当不了 URL"，调用方按 400 处理；
    与"我们内部不一致"那种该 500 的情形分得开（本模块不抛后者）。
    """


# base 是**写死的** `http://stardust.local`，所以它的两个属性也是定的——
# 本模块直接钉住，不做"任意 base"的通用实现：
# 通用化会带来一批**没有真跑格子背书**的分支（本模块不为它们负责）。
BASE_SCHEME: Final = "http"
_BASE_PATH_IS_EMPTY: Final = True  # `http://stardust.local` 的 pathname 是 `/` ⇒ 段列表是 [""]

# 特殊 scheme（WHATWG URL Standard 里 "special scheme" 一组共六个，全部真跑过）。
SPECIAL_SCHEMES: Final = frozenset({"http", "https", "ws", "wss", "ftp", "file"})

# scheme 的语法（`[A-Za-z][A-Za-z0-9+\-.]*` 后紧跟 `:`）。**大小写不敏感**，这里取小写。
_SCHEME_PATTERN: Final = re.compile(r"^([A-Za-z][A-Za-z0-9+\-.]*):")

# 解析前的两步预处理（真跑：`"\t/files/a.mp4\n"` → `/files/a.mp4`、
# `"\u0000/files/a.mp4"` → `/files/a.mp4`、`" /files/a.mp4 "` → `/files/a.mp4`）。
_ASCII_TAB_OR_NEWLINE: Final = frozenset("\t\n\r")
_C0_OR_SPACE_MAX: Final = 0x20
_URL_CODE_POINT_MAX: Final = 0x7E

# ★ 路径段里要百分号编码的 **ASCII**（0x20…0x7E 之外的一律编码，见 `_percent_encode`）。
#
# **真跑定的**：把 0x20…0x7E 的每个字符各插一次
# `new URL("/files/a" + ch + "b.mp4", BASE).pathname`，结论是这 8 个：
#
#     空格  `"`   `<`   `>`   `^`   `` ` ``   `{`   `}`
#
# ⚠️ 其中 `^` 是**规范文本与真跑不一致的那一格**（规范那一版 path percent-encode set
# 没列它）。按真跑走。
# ⚠️ `%` **不**在这张表里（`/files/%zz` → `/files/%zz`，原样留），
# `#` / `?` 走不到这里（它们是 path state 的出口，见 `_path_segments`），
# `[` `]` `|` 也不编码（真跑确认）。
_PATH_ASCII_ENCODE: Final = frozenset(" \"<>^`{}")

# opaque path（非特殊 scheme 且不以 `/` 开头）的编码集**只有 C0**：
# 跑过 `c:a b` → `a b`、`c:a"b` → `a"b`、`c:a^b` → `a^b`（逐格真跑）。
_OPAQUE_ASCII_ENCODE: Final = frozenset()

# 特殊 scheme 的主机里不允许出现的字符（`http://exa mple.com/…` 因此**当场抛**）。
# `[` `]` 单列在 `_validate_special_host` 里处理（IPv6），不在这张表内。
_FORBIDDEN_HOST_CODE_POINTS: Final = frozenset("\x00\t\n\r #/:<>?@\\^|")

# 端口：**ASCII** 数字（不用 `str.isdigit()`——那会认阿拉伯-印度数字等一串非 ASCII 数字）。
_ASCII_DIGITS_PATTERN: Final = re.compile(r"^[0-9]*$")

# 主机里的 `%` 只认合法转义（对应规范里 "`%` 后面不是两个十六进制位 ⇒ 校验错误"）。
_VALID_PERCENT_ESCAPES_PATTERN: Final = re.compile(r"^(?:[^%]|%[0-9A-Fa-f]{2})*$")

# 点段四形（**大小写不敏感**，`%2e` 算 `.`）。真跑：`/files/%2e/a.mp4` → `/files/a.mp4`，
# 而 `/files/..%2E/a.mp4` → `/files/..%2E/a.mp4`（三个符号不算双点段）。
_SINGLE_DOT_SEGMENTS: Final = frozenset({".", "%2e"})
_DOUBLE_DOT_SEGMENTS: Final = frozenset({"..", ".%2e", "%2e.", "%2e%2e"})

_PATH_SEPARATOR: Final = "/"
_BACKSLASH: Final = "\\"
_PATH_OR_BACKSLASH: Final = "/\\"
_QUERY_OR_FRAGMENT: Final = "?#"
_IPV6_ALLOWED_CHARACTERS: Final = "0123456789abcdefABCDEF:."


def _array_element_text(value: Any) -> str:
    """`Array.prototype.join` 对**元素**的处置：`null` / `undefined` → **空串**。

    ★ 这一格是逐格真跑**抓出来的真分歧**，不是照语义推的：顶层 `String(null)` 是
    `"null"`，而 `[null, "/files/a.mp4"].toString()` 是 `",/files/a.mp4"`——数组里
    `join` 把 `null` 写成**空**。

    同一次隐式 `ToString`，两条支路结论不同。写成 `str(None)` → `"null"` 会多出四个字符，
    而 `"null/files/a.mp4"` 与 `",/files/a.mp4"` **不是同一个路径**（前者命中工作区的文件、
    后者不命中）。真跑那 9 行见 `tests/canvas/text_units_cases.py` 的 `ARRAY_CASES`。
    """
    if value is None:
        return ""
    return to_string(value)


def to_string(value: Any) -> str:
    """JS 的 `String(value)`（**顶层**那一支）：数组 → `join(",")`（递归）。

    Why 这一格必须保留：同名参数出现多次时给的是**数组**；数组在布尔判断里
    恒真（连 `[]` 都是），于是它被交给 `new URL`，JS 会先把 `["a","b"]` 变成 `"a,b"`
    再解析（真跑：`/a,b`）。
    直写 `str(["a","b"])` 会拼出 `['a', 'b']` 这种 Python 形状，直接改变分支结局。

    逐格真跑：数组两条、空数组（→ `""` → 解析成 `/`）、
    嵌套数组（**递归**取内层）、`undefined` / `null` 元素（→ 空串，见
    `_array_element_text`）、数字元素（→ `"1"`）、`true` 元素（→ `"true"`）；
    顶层 `null` / `true` / `false` / `0` 四格见
    `tests/canvas/text_units_cases.py` 的 `STANDALONE_CASES`；`undefined` 未单独建模，
    与 `null` 同落到 `None`。

    ⚠️ 边界（**未建模、也没真跑**）：普通对象 / `Symbol`。JS 的 `String({})` 是
    `"[object Object]"`、`String(Object.create(null))` **抛**；这里落到 Python 的 `str()`
    （形状不同）。**够用了**：这条路由的入参只可能是字符串或数组（查询串解析），
    这个分支碰不到。未建模（记录在案）。
    """
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return ",".join(_array_element_text(item) for item in value)
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


def _preprocess(text: str) -> str:
    """URL 解析器开工前的两步：①抽掉**全部** tab/CR/LF；②去掉首尾的 C0 与空格。

    顺序不能换：`"\\t/files/a.mp4\\n"` 先抽掉那三个才是 `/files/a.mp4`，
    反过来只去掉首尾那个 `\\t` 会把 `\\n` 留成尾字符（然后被第二步去掉）——同一个结果，
    但 `"a\\tb"` 这种**中间**的 tab 只有第一步管得着（真跑：`/files/a\\tb.mp4` → `/files/ab.mp4`）。
    """
    without_body_whitespace = "".join(
        char for char in text if char not in _ASCII_TAB_OR_NEWLINE
    )
    start = 0
    end = len(without_body_whitespace)
    while start < end and ord(without_body_whitespace[start]) <= _C0_OR_SPACE_MAX:
        start += 1
    while end > start and ord(without_body_whitespace[end - 1]) <= _C0_OR_SPACE_MAX:
        end -= 1
    return without_body_whitespace[start:end]


def _percent_encode(text: str, extra: frozenset[str]) -> str:
    """C0 control percent-encode set ∪ `extra`，UTF-8 百分号编码（大写十六进制）。

    落单代理（`"\\ud800"`）按 JS 的 UTF-8 编码路径变成 **U+FFFD 的三字节**
    （真跑：`/files/\\ud800.mp4` → `/files/%EF%BF%BD.mp4`）。Python 的
    `encode("utf-8")` 对落单代理**直接抛**，所以这里先把它换成 `\\ufffd`——
    换成 `errors="replace"` 只会得到 `b"?"`（`%3F`），那是另一个字节。
    """
    pieces: list[str] = []
    for char in text:
        code_point = ord(char)
        if 0xD800 <= code_point <= 0xDFFF:
            char = "\ufffd"
            code_point = 0xFFFD
        if code_point <= 0x1F or code_point > _URL_CODE_POINT_MAX or char in extra:
            pieces.extend(f"%{byte:02X}" for byte in char.encode("utf-8"))
        else:
            pieces.append(char)
    return "".join(pieces)


def _before_query_or_fragment(text: str) -> str:
    """`?` / `#` 之前的那一段（两者在 URL 里各自开一个新组件，路径到此为止）。"""
    indexes = [index for index in (text.find("?"), text.find("#")) if index >= 0]
    return text[: min(indexes)] if indexes else text


def _path_segments(text: str, *, special: bool) -> list[str]:
    """path state + 点段消解 → **已编码**的段列表。

    `special` 管两件事：`\\` 算不算分隔符（特殊 scheme 算——真跑 `\\files\\a.mp4` → `/files/a.mp4`），
    以及编码集用哪一张（特殊与非特殊走**同一张** path 表；真跑 `c:/a\\b` → `/a\\b`，
    反斜杠既不切段也不编码——建在 `_PATH_ASCII_ENCODE` 里没有 `\\` 这一条上）。

    ## 两处"按真跑"而不是"照直觉"的收尾

    ① **前导分隔符那一段永远不落地**：`/files/a.mp4` 的段是 `["files","a.mp4"]`
       （不是 `["", …]`），可 `//files/a.mp4` 是 `["", "files", "a.mp4"]`——所以是
       "只丢**第一**段"，不是"丢掉所有空段"（真跑 `file:////files/a.mp4` → `//files/a.mp4`，
       那正是第二段空段存活的证据）。
    ② **末段（EOF 缓冲）为空时要不要落地，看有没有尾分隔符**：
       `/files` → `/files`（尾空段不落地）、`/files/` → `/files/`（落地）。
       真跑表里 `/a//` → `/a//`（两个空段都在）与 `/a/` → `/a/` 一起把这条钉死。
    """
    separators = _PATH_OR_BACKSLASH if special else _PATH_SEPARATOR
    body = _before_query_or_fragment(text)

    parts: list[str] = []
    buffer = ""
    for char in body:
        if char in separators:
            parts.append(buffer)
            buffer = ""
        else:
            buffer += char
    parts.append(buffer)
    if body[:1] and body[0] in separators:
        parts = parts[1:]
    ends_with_separator = bool(body) and body[-1] in separators

    segments: list[str] = []
    last_index = len(parts) - 1
    for index, part in enumerate(parts):
        encoded = _percent_encode(part, _PATH_ASCII_ENCODE)
        folded = encoded.lower()
        is_eof = index == last_index
        if folded in _DOUBLE_DOT_SEGMENTS:
            if segments:
                segments.pop()
            if is_eof:
                segments.append("")
        elif folded in _SINGLE_DOT_SEGMENTS:
            if is_eof:
                segments.append("")
        elif not is_eof or encoded or ends_with_separator:
            segments.append(encoded)
    return segments


def _serialize_pathname(segments: list[str], *, special: bool) -> str:
    """段列表 → pathname：每段前面一个 `/`。

    **特殊 URL 的段列表不会为空**（`http://stardust.local` 与 `file:` 的 pathname 都是 `/`，
    真跑），非特殊的不补（`c:` 的 pathname 就是空串，真跑）。
    """
    if special and not segments:
        segments = [""]
    return "".join(f"{_PATH_SEPARATOR}{segment}" for segment in segments)


def _split_authority(text: str, *, special: bool) -> tuple[str, str]:
    """切出主机那一段，返回 `(authority, 余下)`；余下以分隔符 / `?` / `#` 开头，或为空。

    只做**切**不做解析：这条路由一个字节的主机信息都不需要（本模块只取 `pathname`），
    主机只决定"抛不抛"（`_validate_special_host`）。
    """
    separators = _PATH_OR_BACKSLASH if special else _PATH_SEPARATOR
    index = 0
    while (
        index < len(text)
        and text[index] not in separators
        and text[index] not in _QUERY_OR_FRAGMENT
    ):
        index += 1
    return text[:index], text[index:]


def _validate_port(port_suffix: str, authority: str) -> None:
    """端口那一格：`:` 后必须全是 ASCII 数字（`http://example.com:abc/…` 真跑**当场抛**）。

    空端口合法（`http://x:/files/a.mp4`）——URL 解析器把空端口读成"没有端口"；
    这一格没进真跑表（它不影响 pathname），照解析器的宽松处置，不另加拒绝。
    """
    if not port_suffix:
        return
    if not port_suffix.startswith(":"):
        raise InvalidUrlError(f"unexpected host tail in {authority!r}")
    port = port_suffix[1:]
    if port and not _ASCII_DIGITS_PATTERN.match(port):
        raise InvalidUrlError(f"invalid port in {authority!r}")


def _validate_special_host(authority: str) -> None:
    """特殊 scheme 的主机校验：**只判"抛不抛"**，不产出任何主机信息。

    真跑过的三格：`http://` 与 `//`（空主机）抛、`http://exa mple.com/…`（主机含空格）抛、
    `http://example.com:abc/…`（端口非数字）抛；`http://[::1]:3000/…` 过、`http://[::1/…` 抛。

    ⚠️ **IPv6 只做括号与字符集**（`_IPV6_ALLOWED_CHARACTERS`），不做完整语法
    （零压缩规则、内嵌 IPv4 之类）。未建模（记录在案）：影响面是"主机长得像 IPv6
    但非法"的输入，那时我们会比 JS 解析器多放行一格。
    """
    credentials_end = authority.rfind("@")
    host_and_port = (
        authority[credentials_end + 1 :] if credentials_end >= 0 else authority
    )

    if host_and_port.startswith("["):
        closing = host_and_port.find("]")
        if closing < 0:
            raise InvalidUrlError(f"unclosed IPv6 host in {authority!r}")
        inner = host_and_port[1:closing]
        if not inner or any(
            char not in _IPV6_ALLOWED_CHARACTERS for char in inner
        ):
            raise InvalidUrlError(f"invalid IPv6 host in {authority!r}")
        _validate_port(host_and_port[closing + 1 :], authority)
        return

    colon = host_and_port.rfind(":")
    if colon < 0:
        host, port_suffix = host_and_port, ""
    else:
        host, port_suffix = host_and_port[:colon], host_and_port[colon:]
    if not host:
        raise InvalidUrlError(f"empty host in {authority!r}")
    for char in host:
        if char in _FORBIDDEN_HOST_CODE_POINTS:
            raise InvalidUrlError(f"forbidden host code point in {authority!r}")
    if not _VALID_PERCENT_ESCAPES_PATTERN.match(host):
        raise InvalidUrlError(f"malformed percent-escape in host {authority!r}")
    _validate_port(port_suffix, authority)


def _authority_pathname(text: str) -> str:
    """特殊 scheme 的 authority 那一段：**先吃掉全部前导分隔符**再读主机。

    "吃掉全部"是真跑定的、也是反直觉的那一格：`http:///x/files/a.mp4` 与
    `http:////x/files/a.mp4` 的 pathname 都是 `/files/a.mp4`（主机是 `x`，不是空）——
    URL 解析器的 `special authority ignore slashes state` 就是这样，斜杠几个都一样。
    """
    index = 0
    while index < len(text) and text[index] in _PATH_OR_BACKSLASH:
        index += 1
    authority, remainder = _split_authority(text[index:], special=True)
    _validate_special_host(authority)
    return _serialize_pathname(_path_segments(remainder, special=True), special=True)


def _file_pathname(rest: str) -> str:
    """`file:` 那一支 —— 与其余特殊 scheme **不是同一个形状**（真跑定的）。

    | 写法 | 真跑 pathname | 规则 |
    |---|---|---|
    | `file://x/files/a.mp4` | `/files/a.mp4` | **两个**前导分隔符才进主机段 |
    | `file:///files/a.mp4` | `/files/a.mp4` | 同上（主机为空） |
    | `file:////files/a.mp4` | `//files/a.mp4` | 同上（多出来的那个斜杠**留在路径里**） |
    | `file:/files/a.mp4` | `/files/a.mp4` | **一个**分隔符 = 路径本身 |
    | `file:\\files\\a.mp4` | `/files/a.mp4` | 同上（`\\` 当 `/`） |
    | `file:files/a.mp4` | `/files/a.mp4` | 没有分隔符 ⇒ 补一个 `/` |
    | `file:` / `file://` / `file://x` | `/` | 路径空 ⇒ 特殊 URL 补成 `/` |

    ⚠️ 这一支的规则是**从真跑表拟合出来的**（11 行，见
    `tests/canvas/playback_pathname_cases.py` 里以 `file:` 开头的行），不是从规范文本推的——
    规范里 `file` 有自己一套（`file state` / `file slash state` / `file host state`）
    三态，三态读出来的行为与上面这张表有出入、而**表是跑过的**。
    """
    if len(rest) > 1 and rest[0] in _PATH_OR_BACKSLASH and rest[1] in _PATH_OR_BACKSLASH:
        _, remainder = _split_authority(rest[2:], special=True)
        return _serialize_pathname(_path_segments(remainder, special=True), special=True)
    if rest[:1] and rest[0] in _PATH_OR_BACKSLASH:
        return _serialize_pathname(_path_segments(rest, special=True), special=True)
    return _serialize_pathname(
        _path_segments(_PATH_SEPARATOR + rest, special=True), special=True
    )


def _relative_pathname(text: str) -> str:
    """无 scheme —— 以及 **scheme 恰好等于 base 的 scheme（`http`）** —— 那一支。

    ★ 后半个条件是本模块最容易看漏的一格，且它**改变结局**：
    `http:files/a.mp4` → `/files/a.mp4`（scheme 与 base 同为 `http` ⇒ 走**相对**）；
    `https:files/a.mp4` → `/a.mp4`（≠ ⇒ 走 authority，`files` 被当成主机吃掉）。

    两条真跑相邻、一位之差。漏掉它，`http:files/x.mp4` 会从"取工作区的 x.mp4"
    变成"400 不是本地文件路由"。

    base 的 pathname 是 `/`（段列表 `[""]`），relative 状态先 `shorten` 掉最后一段 ⇒
    合并结果就是 `text` 本身，所以这里不做真正的"并路径"。
    """
    if (
        len(text) > 1
        and text[0] in _PATH_OR_BACKSLASH
        and text[1] in _PATH_OR_BACKSLASH
    ):
        return _authority_pathname(text)
    return _serialize_pathname(_path_segments(text, special=True), special=True)


def _non_special_pathname(rest: str) -> str:
    """非特殊 scheme 那一支：有 `/` 开头走普通路径，否则 **opaque path**。

    opaque 那一条**不消解点段、不把 `\\` 当分隔符、编码集只有 C0**——三条一起构成
    "这个串就是一坨不可拆的路径"。真跑：`c:a/b/../c` → `a/b/../c`、
    `c:\\videos\\a.mp4` → `\\videos\\a.mp4`、`c:a b` → `a b`。
    """
    if rest.startswith(_PATH_SEPARATOR * 2):
        _, remainder = _split_authority(rest[2:], special=False)
        return _serialize_pathname(
            _path_segments(remainder, special=False), special=False
        )
    if rest.startswith(_PATH_SEPARATOR):
        return _serialize_pathname(
            _path_segments(rest, special=False), special=False
        )
    return _percent_encode(_before_query_or_fragment(rest), _OPAQUE_ASCII_ENCODE)


def url_pathname(value: Any) -> str:
    r"""`new URL(value, "http://stardust.local").pathname`。

    `value` 可以是 `str` 或 `list`（同名参数出现多次时给数组，见 `to_string`）。
    解析不了就抛 `InvalidUrlError` —— 路由据此回 400 `Invalid video playback source`。

    分派次序按 WHATWG URL 的解析状态，五条路互斥且都有真跑格子背书：

    | 条件 | 走哪条 | 真跑见证 |
    |---|---|---|
    | 没有 scheme | `_relative_pathname` | `files/a.mp4` → `/files/a.mp4` |
    | scheme == `file` | `_file_pathname` | `file:/files/a.mp4` → `/files/a.mp4` |
    | scheme == base 的 scheme（`http`） | `_relative_pathname` | `http:files/a.mp4` → `/files/a.mp4` |
    | 其余特殊 scheme | `_authority_pathname` | `https:files/a.mp4` → `/a.mp4` |
    | 非特殊 scheme | `_non_special_pathname` | `c:/videos/./a.mp4` → `/videos/a.mp4` |
    """
    text = _preprocess(to_string(value))

    match = _SCHEME_PATTERN.match(text)
    if match is None:
        return _relative_pathname(text)

    scheme = match.group(1).lower()
    rest = text[match.end() :]
    if scheme == "file":
        return _file_pathname(rest)
    if scheme == BASE_SCHEME:
        # ★ 见 `_relative_pathname` 的 docstring：这一格是"base 的 scheme 与本 URL 相同"。
        # `_BASE_PATH_IS_EMPTY` 是那条"合并结果 = text 本身"的前提，写在这里当哨兵。
        assert _BASE_PATH_IS_EMPTY
        return _relative_pathname(rest)
    if scheme in SPECIAL_SCHEMES:
        return _authority_pathname(rest)
    return _non_special_pathname(rest)


__all__: list[str] = [
    "BASE_SCHEME",
    "InvalidUrlError",
    "SPECIAL_SCHEMES",
    "to_string",
    "url_pathname",
]
