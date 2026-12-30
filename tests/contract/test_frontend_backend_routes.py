r"""前后端路由契约 —— 把"前端声明的路径"与"后端真路由表"用一条绳拴起来。

## 这条缝查什么

前端声明的每一条路由，都必须落在真后端路由表里。这条缝长期没有自动化约束：

1. 机械闸只查 `src/`，**不查 `web/`**；
2. 前端那批路径断言全是**冻结副本**（`createTextNodeApi.test.ts` 写死
   `"/api/canvas/text-node"`、`textContentApi.test.ts` 断言 `BASE_URL + 前端自己的常量`）
   ⇒ **后端改名它照绿**；`canvasTagsClient.ts` 文件头自己承认"后端动过整张表就漂了"；
3. **不存在机器可读的路由清单**。

**这条缝吃过一次亏**：本模块出现过"前端发单数、后端白名单是复数"——对位实现回 400、
本仓也回 400，把它自己的 bug 一起带了过来，靠人眼才发现。

## 判据（按"引用/结构"判，不按裸子串）

**提一句名字不算用了它。** 前端侧的每一条声明都必须**落在一个真的请求点上**才算数：
`{ method, path }` 描述表、`fetchImpl(url, { method })` 直发、或经真 URL 构造函数产出。
**注释里的裸名字一律不算**（先剥注释再匹配 —— 见 `_strip_comments`）。
后端侧不用解析：直接摊平**真 `create_app()` 的路由表**（结构本身就是真值）。

## 两侧的路径参数

后端 `{tag_id}`、前端 `${encodeURIComponent(tagId)}` —— 两侧**都是"一个参数段"**，
所以归一成同一个占位符 `{}` 再比。这样 `/api/canvas/tags/{tag_id}` 与
`/api/canvas/tags/${...}` 同类，而 `/api/canvas/tags/order`（字面段）**不会**被
误当成参数段——它归一后仍是 `/api/canvas/tags/order`。

## 量的数值

本文件写下的这一版，同一条命令跑出来是：

- 后端：`279` 条 `(方法, 路径)` 操作 / `253` 条唯一路径（`create_app` 递归摊平；
  **不含**框架自带的 `/openapi.json`——它由 `_backend_operations` 显式排除）；
- 前端（非测试生产代码）：`171` 个导出路径常量 + 若干产出路径的函数
  （`tagApiPath` / `tagImpactApiPath` / `buildCanvasSearchUrl` 三条走请求形状；
  `mediaFileUrl` 与其余导出按形状 F 单列；`assetCenterEntityPath` 是描述表里那条具名构造器）。
  ★ 这一格的**框**：若按"函数表里解析值以 `/` 开头的项"数，是 `8`——多出来的那个是**抽取器的副产品**
  `createAssetCenterClient`（客户端工厂；函数表收的是它内嵌方法 `exportEntityUrl` 的那句 `return` 模板）。
  两个数都对，别跨框取（`7` = 人认的路径构造器 / `8` = 机器表项数）。
- 声明：`232` 处 = `222` 条唯一。「确实被引用」守卫是**逐名核的**——新名字自动被它罩住。

数字漂了以「重核命令」为准，别信注释。

**重核命令**（`python` 必须是装好依赖的解释器——本机＝主仓 `.venv312/Scripts/python.exe`
的绝对路径；**cwd 必须是当前 checkout 根**——worktree 时就是 worktree 根，
否则 `sys.path` 里导入的是别棵树，跑出来的数会假）：

```
python -m pytest tests/contract -q

python -c "import os,sys;os.environ.pop('STARDUST_WORKSPACE_INSTANCE_ID',None);os.environ.pop('STARDUST_WORKSPACE_GENERATION',None);sys.path[:0]=['src','tests/contract'];import test_frontend_backend_routes as m;o=m._backend_operations();c=m._all_claims();print(len(o),len({p for _,p in o}),len(m._declared_path_constants()),len(c),len({x.key for x in c}))"

grep -n "export const [A-Z_]* = " web/src/*/constants.ts
```

## ⚠️ 这个文件**不**钉后端路由条数

上面的数字只是写下时的快照，**没有断言**——钉它等于钉一个会腐烂的值：
后端每加一条与前端无关的路由都会红，而红的原因不是契约破了。**契约的判据是"前端声明的
每一条都能在后端表里找到"，不是"后端表有多大"。**
"""

from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pytest

from server.app import create_app

# ── 坐标 ─────────────────────────────────────────────────────────────

_REPO_ROOT = Path(__file__).resolve().parents[2]
_WEB_SRC = _REPO_ROOT / "web" / "src"
_VITE_CONFIG = _REPO_ROOT / "web" / "vite.config.ts"

#: 两侧的路径参数都归一成它（后端 `{x}` / 前端 `${...}` / 无法解析的插值）。
_PARAM = "{}"

#: 测试文件不参与："前端生产代码"的判据是**不带 `.test.`**（本包的测试与被测同目录）。
_TEST_MARKER = ".test."


# ════════════════════════════════════════════════════════════════════
# 1. 后端侧：摊平**真** `create_app()` 的路由表
# ════════════════════════════════════════════════════════════════════


def _flatten(routes: object) -> list[tuple[str, str]]:
    r"""递归摊平 `app.router.routes`。

    **Why 必须递归**：本仓 FastAPI 0.141.1 的 `include_router` **不把子路由摊平**进
    `app.router.routes` —— 每个 include 收成一个 `_IncludedRouter`，子路由住在
    `original_router.routes` 里（`tests/files_by_id_test.py` 的 `WILDCARD_ROUTE_OWNER`（该注释块记的就是这件事），
    第一版夹具按路径串找当场 `StopIteration`）。**只读顶层会漏掉全部 router 里的路由**，
    而"漏掉"的表现是"没找到 ⇒ 判红"或"没找到 ⇒ 静默跳过"，后者更危险。
    所以 `test_摊平函数真的递归进了_include_router` 单独钉这一条。
    """
    found: list[tuple[str, str]] = []
    for route in routes:  # type: ignore[union-attr]
        children = getattr(getattr(route, "original_router", None), "routes", None)
        if children is not None:
            found.extend(_flatten(children))
            continue
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", None)
        if not path or not methods:
            continue
        for method in methods:
            found.append((method, path))
    return found


def _normalize(path: str) -> str:
    """`{tag_id}`（后端）与 `${...}`（前端，已被调用方换成 `{}`）都归一成 `{}`。"""
    return re.sub(r"\{[^{}]*\}", _PARAM, path)


#: 摊平一次就够 —— 每条声明一个 parametrize 用例，各建一个真 app 是白烧。
#: Why 能缓存：路由表在**进程内**是启动期定死的（`include_router` 全在 `create_app` 里），
#: 没有"跑着跑着长出一条路由"的机制。
@lru_cache(maxsize=1)
def _backend_operations() -> frozenset[tuple[str, str]]:
    """真 app 的路由表 —— `(方法, 归一化路径)`。**不含**框架自带的 openapi 路由。

    `docs_url=None` / `redoc_url=None` 关掉了两个文档页，但 `openapi_url` 仍是 FastAPI
    的默认值，于是表里多一条**框架声明的** `/openapi.json`。它不是本仓的路由，
    拿它去比前端常量只会制造噪声——按 `app.openapi_url`（app 自己的属性，不是写死的串）
    排除。
    """
    app = create_app(_canvas_path())
    framework_openapi = app.openapi_url
    operations: set[tuple[str, str]] = set()
    for method, path in _flatten(app.router.routes):
        if framework_openapi is not None and path == framework_openapi:
            continue
        operations.add((method, _normalize(path)))
    return frozenset(operations)


def _canvas_path() -> Path:
    """给 `create_app` 一份落点。**不要**用真工作区：本文件只读路由表，不碰盘。"""
    return Path(tempfile.mkdtemp(prefix="contract-routes-")) / "canvas.json"


@pytest.fixture(autouse=True)
def _clear_workspace_identity_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """清掉两根身份 env —— `create_app` 在**半配**时按既定行为拒绝启动（fail closed）。

    不清的话，宿主机恰好只配了其中一根时，本文件会在**建 app 那一句**就炸，
    报的却像是契约问题（`tests/server/test_app.py` 的 `_clear_fence_env` 同一手法）。
    """
    monkeypatch.delenv("STARDUST_WORKSPACE_INSTANCE_ID", raising=False)
    monkeypatch.delenv("STARDUST_WORKSPACE_GENERATION", raising=False)


# ════════════════════════════════════════════════════════════════════
# 2. 前端侧：先把注释剥干净（**这是"不算裸子串"的第一道**）
# ════════════════════════════════════════════════════════════════════


def _strip_comments(source: str) -> str:
    """去掉 `//` 与 `/* */`，**但保留字符串与模板字面量里的内容**。

    **Why 不能朴素地 `re.sub(r"//.*", "", s)`**：本包的前端源码里就有
    `"http://127.0.0.1:8001"`（`web/src/canvas/constants.ts` 里的本机基址字面量）与正则里的 `\\/canvas-api`
    这类串，朴素实现会把串从 `//` 处咬掉半截、`"` 变单数 ⇒ 后面所有匹配全错位。
    同一处也会让"注释里提了一句某路由"被当成真引用 —— **#82 那条哨兵就是被裸子串
    误伤过一次**，本函数是那件事的对策。

    **Why 是"用空格盖掉"而不是"删掉"**：删掉会让后面所有 offset 前移，
    于是报出来的**行号是错的**（第一版就是这么错的：报出来的行号整体偏前）。
    盖掉（换行留 `\\n`、其余字符换空格）**长度与行号都不变**，offset 可以直接对回源串。行号错了的契约测试比没有更糟：人会照着错行号去改别处。

    处理三层：`//` 行注释、`/* */` 块注释、`"` `'` `` ` `` 三种字面量（含 `\\` 转义；
    模板里的 `${...}` 按花括号配平跳过，免得把 `${}` 里的 `}` 当成串的结尾）。
    """
    out: list[str] = []
    index = 0
    length = len(source)

    def blank(start: int, end: int) -> None:
        out.append("".join("\n" if char == "\n" else " " for char in source[start:end]))

    while index < length:
        char = source[index]
        if char == "/" and source[index + 1 : index + 2] == "/":
            start = index
            while index < length and source[index] != "\n":
                index += 1
            blank(start, index)
            continue
        if char == "/" and source[index + 1 : index + 2] == "*":
            end = source.find("*/", index + 2)
            stop = length if end == -1 else end + 2
            blank(index, stop)
            index = stop
            continue
        if char in "\"'`":
            quote = char
            out.append(quote)
            index += 1
            while index < length:
                if source[index] == "\\":
                    out.append(source[index : index + 2])
                    index += 2
                    continue
                if source[index] == quote:
                    out.append(quote)
                    index += 1
                    break
                if quote == "`" and source[index] == "$" and source[index + 1 : index + 2] == "{":
                    start = index
                    depth = 0
                    while index < length:
                        if source[index] == "{":
                            depth += 1
                        elif source[index] == "}":
                            depth -= 1
                            if depth == 0:
                                index += 1
                                break
                        index += 1
                    out.append(source[start:index])
                    continue
                out.append(source[index])
                index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


# ════════════════════════════════════════════════════════════════════
# 3. 前端的符号表：常量与"产出路径的函数"
# ════════════════════════════════════════════════════════════════════


class ContractExtractionError(RuntimeError):
    """**不是** pytest 的 `AssertionError`：它表示"抽取器看不懂这段源码了"。

    Why 单独一个类型、且让用例**.raises 之前先让它抛**：抽取器读不懂时必须**炸**，
    不能静默少收一条声明 —— 少收一条 = 那段契约**没有绳子**，而用例会全绿。
    """


@dataclass(frozen=True)
class Claim:
    """前端的一条"我要打这个后端路由"的声明。"""

    source: str  # 文件（相对仓库根，给报告看）
    line: int  # 那一行的行号（1 起）
    method: str
    path: str  # 已解析、且已把插值归一成 `{}`
    evidence: str  # 剥注释后的原句（人复核用）
    symbols: tuple[str, ...]  # 这条声明**引用**了哪些前端符号

    @property
    def key(self) -> tuple[str, str]:
        return (self.method, self.path)


#: `export const NAME = "字面量";` 或 `export const NAME = `模板`;`
_CONST_DECL = re.compile(
    r"export\s+const\s+(?P<name>[A-Za-z_$][\w$]*)\s*=\s*"
    r"(?:\"(?P<dquoted>[^\"\n]*)\"|`(?P<tquoted>[^`]*)`)\s*;"
)
_FUNCTION_HEAD = re.compile(r"function\s+(?P<name>[A-Za-z_$][\w$]*)\s*\(")
_RETURN_TEMPLATE = re.compile(r"return\s+(?:`(?P<tpl>[^`]*)`|\"(?P<str>[^\"\n]*)\")")
_INTERPOLATION = re.compile(r"\$\{(?P<expr>[^{}]*)\}")
_CALL_EXPRESSION = re.compile(r"^(?P<name>[A-Za-z_$][\w$]*)\s*\(")
#: 无法解析的插值（真参数、真变量）——**当成一个路径参数段**，不当成错误：
#: `encodePath(path)` 那一段在后端就是 `{requested_path:path}`。
_OPAQUE_INTERPOLATION = _PARAM

_MAX_RESOLVE_DEPTH = 8


def _closed_body(source: str, open_index: int, open_char: str, close_char: str) -> str:
    """从 `open_index`（指向 open_char）配平取出整段，含两端。"""
    depth = 0
    index = open_index
    while index < len(source):
        if source[index] == open_char:
            depth += 1
        elif source[index] == close_char:
            depth -= 1
            if depth == 0:
                return source[open_index : index + 1]
        index += 1
    raise ContractExtractionError(f"括号不配平，从 offset {open_index} 起：{source[open_index:open_index + 80]!r}")


def _extract_symbol_table(source: str) -> tuple[dict[str, str], dict[str, str]]:
    """一份源文件 → （常量表，函数返回值表）。两边的值都**还没做插值替换**。

    Why 函数的返回值也算符号：前端有三条路径**不是常量、是函数**
    （`tagApiPath` / `tagImpactApiPath` / `buildCanvasSearchUrl`）——它们产出的才是
    最终路径。只认常量的话，`/api/canvas/tags/{id}` 这一族整族没有绳子。
    """
    table: dict[str, str] = {}
    for match in _CONST_DECL.finditer(source):
        raw = match.group("dquoted")
        table[match.group("name")] = match.group("tquoted") if raw is None else raw

    functions: dict[str, str] = {}
    for match in _FUNCTION_HEAD.finditer(source):
        paren = match.end() - 1
        try:
            params = _closed_body(source, paren, "(", ")")
        except ContractExtractionError:
            continue
        brace = source.find("{", paren + len(params))
        if brace == -1:
            continue
        try:
            body = _closed_body(source, brace, "{", "}")
        except ContractExtractionError:
            continue
        returned = _RETURN_TEMPLATE.search(body)
        if returned is None:
            continue
        value = returned.group("tpl")
        functions[match.group("name")] = returned.group("str") if value is None else value
    return table, functions


# ── 方法常量表 ─────────────────────────────────────────────────────────
#
# Why 单立一张：三个客户端把 HTTP 方法写成**模块级常量**（`HTTP_METHOD.GET`、
# `HTTP_POST`、`ASSET_TAG_MUTATION_METHOD`），请求形状里拿到的是标识符不是字面量。
# 判据**只认同文件模块级字面量**（`const X = "GET"`／对象字面量属性 `X.KEY`），
# 解析不到就炸——不许任何缺省/猜法（缺省会静默把方法认错，绳子就断了）。
_HTTP_METHOD_VERBS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
_METHOD_CONST = re.compile(
    r"(?:export\s+)?const\s+(?P<name>[A-Za-z_$][\w$]*)\s*=\s*\"(?P<value>[A-Z]+)\"\s*;"
)
_METHOD_OBJECT = re.compile(
    r"(?:export\s+)?const\s+(?P<name>[A-Za-z_$][\w$]*)\s*=\s*\{(?P<body>[^{}]*)\}\s*as\s+const\s*;"
)
_METHOD_PROP = re.compile(r"(?P<key>[A-Za-z_$][\w$]*)\s*:\s*\"(?P<value>[A-Z]+)\"")


def _extract_method_table(source: str) -> dict[str, str]:
    """一份源文件 → （方法常量名 → 方法值）。键两种：`NAME` 与 `NAME.KEY`。"""
    methods: dict[str, str] = {}
    for match in _METHOD_CONST.finditer(source):
        if match.group("value") in _HTTP_METHOD_VERBS:
            methods[match.group("name")] = match.group("value")
    for match in _METHOD_OBJECT.finditer(source):
        for prop in _METHOD_PROP.finditer(match.group("body")):
            if prop.group("value") in _HTTP_METHOD_VERBS:
                methods[f"{match.group('name')}.{prop.group('key')}"] = prop.group("value")
    return methods


def _resolve_method(
    expression: str,
    methods: dict[str, str],
    relative: str,
    line: int,
) -> str:
    """方法表达式 → 方法串：字面量原样，标识符**只查本文件模块级方法常量表**。"""
    text = expression.strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        return text[1:-1]
    if text in methods:
        return methods[text]
    raise ContractExtractionError(
        f"{relative}:{line} 的方法来源 {text!r} 在本文件模块级方法常量里查不到 —— "
        "不许猜（缺省/回退都会把方法悄悄认错）"
    )


def _resolve_with_symbols(
    source: str,
    table: dict[str, str],
    functions: dict[str, str],
    *,
    depth: int = 0,
) -> tuple[str, tuple[str, ...]]:
    """把一段表达式解析成路径串，并把**引用到的符号名**一路带出来（"引用了它"的证据）。

    三种输入形态，都是结构判据不是子串判据：

    - **光杆标识符**（`TAGS_API_PATH` / `tagApiPath(tagId)`）—— 查符号表代进去；
      查不到 = 真变量（`baseUrl` / `path`）。
    - **模板串**（`` `${A}${B}` ``）—— 逐段代插值，`${}` 里的表达式递归回本函数。
    - **字面量**（`"/api/canvas"`）—— 按字面。

    归一化两条（都在下面标了 Why）：**源**（baseUrl 那一段）→ 空；
    **查询串**（`?` 之后）→ 截掉。
    """
    if depth > _MAX_RESOLVE_DEPTH:
        raise ContractExtractionError(f"插值递归过深（>{_MAX_RESOLVE_DEPTH}）：{source!r}")

    text = source.strip()
    if len(text) >= 2 and text[0] == "`" and text[-1] == "`":
        text = text[1:-1]

    if "${" not in text:
        return _resolve_atom(text, table, functions, depth)

    parts: list[str] = []
    symbols: list[str] = []
    cursor = 0
    for match in _INTERPOLATION.finditer(text):
        parts.append(text[cursor : match.start()])
        cursor = match.end()
        value, inner = _resolve_atom(match.group("expr"), table, functions, depth)
        parts.append(value)
        symbols.extend(inner)
    parts.append(text[cursor:])
    return _join_url_fragments(parts, symbols)


def _join_url_fragments(parts: list[str], symbols: list[str]) -> tuple[str, tuple[str, ...]]:
    """拼完再做两处归一，**Why 各一条**：

    - **截掉 `?` 之后**：`buildCanvasSearchUrl` 产出的是
      `` `${baseUrl}${CANVAS_SEARCH_PATH}?${params}` `` —— 查询串不是路由的一部分，
      后端路由表里一条 `?` 都没有。留着它就会"每加一个请求参数就红"。
    - **源（baseUrl 那一段）已经被 `_resolve_atom` 换成空串**：见那边的 Why。
    """
    return "".join(parts).split("?", 1)[0], tuple(symbols)


#: URL 的**源**（origin）那一节在源码里的名字。判据是**符号名**（`baseUrl` 一族），
#: 不是"第一个 `{}`"——后者会把真的首段参数一起吃掉。
_ORIGIN_SYMBOL = re.compile(r"^(?:this\.|options\.)?[A-Za-z_$]*[Bb]aseUrl$")

#: 光杆标识符（含 `a.b` 点号访问）。**只有这一类**认不出时才当"一个路径参数段"。
_PLAIN_IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*$")


def _resolve_atom(
    expression: str,
    table: dict[str, str],
    functions: dict[str, str],
    depth: int,
) -> tuple[str, tuple[str, ...]]:
    """一个"原子"表达式：常量 / 函数调用 / 源 / 真变量 / **字面量**。

    ⚠️ **最后那条字面量分支是必须的**：第一版把"查不到就回 `{}`"当兜底，于是
    `/api/canvas` 这种**已经解析出来的路径串**被再解析一遍、当成认不出的变量 →
    `{}`。表现是"每一条声明都变成 `{}`"，而账本与后端表**双双对不上**时，
    人第一反应会去怀疑后端——所以这里把五类**分开**写，不共用兜底。
    """
    text = expression.strip()
    if text in table:
        value, inner = _resolve_with_symbols(table[text], table, functions, depth=depth + 1)
        return value, (text, *inner)
    call = _CALL_EXPRESSION.match(text)
    if call is not None:
        if call.group("name") in functions:
            name = call.group("name")
            value, inner = _resolve_with_symbols(functions[name], table, functions, depth=depth + 1)
            return value, (name, *inner)
        # 认不出的函数调用（`encodePath(path)`）—— 产出的是一个路径段。
        return _OPAQUE_INTERPOLATION, ()
    if _ORIGIN_SYMBOL.match(text):
        # 源不是路径段：`${baseUrl}${CANVAS_API_PATH}` 的路径部分是 `/api/canvas`。
        # 换成空串而不是 `{}` —— 换成 `{}` 会拼出 `{}/api/canvas`，与后端一条都对不上。
        return "", ()
    if _PLAIN_IDENTIFIER.match(text):
        # 真变量（`path` / `tagId` / `params`）—— 在后端就对应一个 `{...}` 段。
        return _OPAQUE_INTERPOLATION, ()
    # 字面量 / 已是路径串：按字面返回。
    return text, ()


# ════════════════════════════════════════════════════════════════════
# 4. 请求点：**只有落在这些形状上的声明才算"引用了某条路由"**
# ════════════════════════════════════════════════════════════════════
#
# 四种形状覆盖了本包**全部**真请求点。每种都在下面留了"为什么是这个形状"。
# ⚠️ **形状写死、条数就会随重构掉**——所以每条声明都进第 6 节的账本，
# 掉一条账本当场红。这是"抽取器静默少收"的兜底。

#: 形状 A：`{ method: "X", path: <表达式> }` 描述表。
#: Why 要求 **method 在前、path 紧随**：本包六条标签路由全是这个键序
#: （`canvasTagsClient.ts` 的标签描述表）。键序变了 ⇒ 本形状收不到 ⇒ **账本红**。
_PATTERN_DESCRIPTOR = re.compile(
    r"\{\s*method:\s*\"(?P<method>[A-Z]+)\"\s*,\s*path:\s*(?P<path>[^,}\n]+?)\s*[,}]"
)

#: 形状 B：`fetchImpl(`模板`, { method: "X"` —— 路径与方法**在同一个表达式里**。
#: Why 要求 method 是**第一个键**：本包三处直发全是这个形状
#: （`createTextNodeApi.ts`、`textContentApi.ts` 的直发点）。
_PATTERN_DIRECT_FETCH = re.compile(
    r"fetch(?:Impl)?\(\s*`(?P<path>[^`]*)`\s*,\s*\{\s*method:\s*\"(?P<method>[A-Z]+)\""
)

#: 形状 C：`doFetch(构造器(...), { method: "X"` —— 路径由一个**具名 URL 构造器**产出
#: （`canvasSearchClient.ts` 的 `buildCanvasSearchUrl`）。
_PATTERN_BUILDER_FETCH = re.compile(
    r"(?:doFetch|fetchImpl|fetch)\(\s*(?P<builder>[A-Za-z_$][\w$]*)\s*\("
    r"[^)]*\)\s*,\s*\{\s*method:\s*"
    r"(?P<method>\"[A-Z]+\"|[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)?)"
)

#: 形状 D：类自己的 fetch 点上只有 **一个路径常量**（`${this.baseUrl}${CONST}`），
#: 方法在各调用点的描述表里（`canvasClient.ts` 的 GET／POST 两处）。
_PATTERN_CLASS_FETCH_SITE = re.compile(
    r"`\$\{this\.baseUrl\}\$\{(?P<const>[A-Za-z_$][\w$]*)\}`"
)
_PATTERN_CLASS_REQUESTER = re.compile(
    r"this\.requestJson(?:\s*<[^<>]*>)?\(\s*\{\s*method:\s*\"(?P<method>[A-Z]+)\""
)

#: 形状 E：位置式 `this.requestJson<...>(PATH)、PATH 与方法分开给`（`assetIndex.ts`）。
#: 方法缺省值**从私有助手的签名里读**（签名里的 `= { method: "GET" }`），不是我在
#: 这里写死"缺省就是 GET"——助手缺省改了，这里跟着改，不是靠记忆。
_PATTERN_POSITIONAL_WITH_METHOD = re.compile(
    r"this\.requestJson(?:\s*<[^<>]*>)?\(\s*(?P<path>[A-Za-z_$][\w$]*(?:\([^)]*\))?)\s*,"
    r"\s*\{\s*method:\s*"
    r"(?P<method>\"[A-Z]+\"|[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)?)"
)
_PATTERN_POSITIONAL_PLAIN = re.compile(
    r"this\.requestJson(?:\s*<[^<>]*>)?\(\s*(?P<path>[A-Za-z_$][\w$]*(?:\([^)]*\))?)\s*\)"
)
_PATTERN_DEFAULT_METHOD = re.compile(r"=\s*\{\s*method:\s*\"(?P<method>[A-Z]+)\"\s*\}")

#: 形状 I：类助手 `this.exchange(构造器(...), 方法常量)`。
#: 方法来源＝**第 2 实参**；该方法在助手体内原样透传给 fetch
#: （`web/src/luts/lutsApi.ts` 里 `this.exchange` 的调用点、以及助手体内的
#: `this.fetchImpl(url, { method })`）。
_PATTERN_CLASS_EXCHANGE = re.compile(
    r"this\.exchange\s*(?:<[^(]*>)?\(\s*(?P<builder>[A-Za-z_$][\w$]*)\s*\([^)]*\)\s*,\s*"
    r"(?P<method>[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)?)\s*[,)]"
)

#: 形状 J：`this.postJson(() => 构造器(...), …)`——方法**不在调用点**，
#: 由助手体内硬编码：`web/src/misc/miscApi.ts` 的 `this.postJson` 调用点，与助手体内的
#: `this.fetchImpl(buildUrl(), { method: HTTP_POST, … })`，`HTTP_POST` 在同文件的模块级方法常量里。
_PATTERN_CLASS_POST_JSON = re.compile(
    r"this\.postJson\s*(?:<[^(]*>)?\(\s*\(\s*\)\s*=>\s*(?P<builder>[A-Za-z_$][\w$]*)\s*\([^)]*\)\s*,"
)

#: 形状 K：`fetchImpl(构造器(...), init助手(...))`——方法写在 init 助手
#: 的 return 里（`web/src/references/canvasReferencesApi.ts` 的 `resolveRequestInit`
#: 调用点，其定义里 `method: "POST"`）。
#: **只认列名助手**（`_RECOGNIZED_INIT_HELPERS`），未列名的不泛化匹配。
_PATTERN_INIT_HELPER_FETCH = re.compile(
    r"(?:doFetch|fetchImpl|fetch)\(\s*(?P<builder>[A-Za-z_$][\w$]*)\s*\([^)]*\)\s*,\s*"
    r"(?P<init_helper>[A-Za-z_$][\w$]*)\s*\("
)
_RECOGNIZED_INIT_HELPERS = frozenset({"resolveRequestInit"})

#: 形状 J/K 的"方法在助手体内"：每个认名助手各自的定义头 + 坐标（不泛化）。
_HELPER_BODY_HEAD = {
    "postJson": re.compile(r"(?:private\s+|protected\s+|public\s+)?async\s+postJson\s*\("),
    "resolveRequestInit": re.compile(r"function\s+resolveRequestInit\s*\("),
}


#: 可调用体的定义头：`function NAME(` 或**带修饰符**的类方法（`private async NAME(`）。
#: Why 必须限死：裸标识符 + `(` 会把 `if (`／`for (`／`constructor(` 也收进来，
#: 再配平错函数体就会把"所在函数"认成别人。
_CALLABLE_HEAD = re.compile(
    r"(?:function\s+(?P<name>[A-Za-z_$][\w$]*)|"
    r"(?:(?:private|protected|public|static|async)\s+)+(?P<method>[A-Za-z_$][\w$]*))\s*\("
)


def _find_body_brace(source: str, start: int) -> int:
    """参数表/返回类型之后，**下一个真正是函数体**的 `{` 的位置（找不到回 -1）。

    Why 不能简单取第一个 `{`：返回类型里的泛型会带花括号
    （`Promise<Record<string, unknown>>` 的 `Record<…>`）。判据：只在尖括号深度 0
    处的 `{` 才是函数体；类型里的花括号按配平整段跳过。遇到 `;`/`=` 判为无函数体。
    """
    angle = 0
    index = start
    while index < len(source):
        char = source[index]
        if char == "<":
            angle += 1
        elif char == ">":
            angle = max(0, angle - 1)
        elif char == "{":
            if angle == 0:
                return index
            try:
                group = _closed_body(source, index, "{", "}")
            except ContractExtractionError:
                return -1
            index += len(group) - 1
        elif char in ";=":
            return -1
        index += 1
    return -1


#: 箭头函数的赋值头（`const f = (a, b) => …`）；参数表允许**一层**嵌套括号
#: （`(buildUrl: () => string)` 这种函数类型形参）。
_ARROW_HEAD = re.compile(
    r"(?:const|let|var)\s+[A-Za-z_$][\w$]*\s*=\s*(?:async\s*)?"
    r"\((?P<params>(?:[^()]|\([^()]*\))*)\)\s*(?::\s*[^=;]+?)?=>"
)


def _arrow_body_span(source: str, arrow_end: int) -> tuple[int, int] | None:
    """箭头函数体跨度：`{…}` 配平，或表达式体到本语句的 `;`（括号深度 0）。"""
    cursor = arrow_end
    while cursor < len(source) and source[cursor] in " \t\r\n":
        cursor += 1
    if cursor >= len(source):
        return None
    if source[cursor] == "{":
        try:
            body = _closed_body(source, cursor, "{", "}")
        except ContractExtractionError:
            return None
        return cursor, cursor + len(body)
    depth = 0
    index = cursor
    while index < len(source):
        char = source[index]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == ";" and depth == 0:
            return cursor, index + 1
        index += 1
    return cursor, len(source)


def _parameter_names(params: str) -> set[str]:
    """参数表字符串（含外层括号）→ **只取形参名**。

    Why 不能对整段 findall：类型注解与默认值里也会出现标识符——
    `function h(u: URL)` 的 `URL`、`function h(x = buildUrl)` 的 `buildUrl`
    都不是形参；把它们当形参会让"未知构造器"被静默跳过（静默少收，本笔最防的）。
    判据：按**顶层逗号**分段（括号/方括号/花括号/尖括号按深度跨过），每段只取
    `:`／`=` 之前的那一个名字；解构形参不产生名字（不豁免，宁炸不默）。
    """
    body = params.strip()
    if body.startswith("(") and body.endswith(")"):
        body = body[1:-1]
    segments: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(body):
        if char in "([{<":
            depth += 1
        elif char in ")]}>":
            depth = max(0, depth - 1)
        elif char == "," and depth == 0:
            segments.append(body[start:index])
            start = index + 1
    segments.append(body[start:])

    names: set[str] = set()
    for segment in segments:
        text = segment.strip()
        if text.startswith("..."):
            text = text[3:].strip()
        match = re.match(r"^(?P<name>[A-Za-z_$][\w$]*)\s*(?=$|[:=])", text)
        if match is not None:
            names.add(match.group("name"))
    return names


def _enclosing_parameter_names(source: str, offset: int) -> set[str]:
    """`offset` 所在的**最内层**函数的形参名集合（找不到回空集）。

    Why 需要它：形状 C 扩成"方法可写常量"后，助手体内的
    `this.fetchImpl(buildUrl(), { method: HTTP_POST })` 也会落进该形状。只有
    `buildUrl` 确实是**所在函数的形参**时才算"内部转发、不是请求点"（跳过）；
    否则（未知构造器）必须炸——静默跳过会把一条真声明悄悄丢掉（见 `_resolve_atom` 的 Why）。

    覆盖两类函数体：定义头（`function`／类方法）与箭头函数（含表达式体）；
    嵌套时取**最内层**（闭包里外层形参不算，宁炸不默）。
    """
    best_start = -1
    best_names: set[str] = set()

    def consider(body_start: int, body_end: int, params: str) -> None:
        nonlocal best_start, best_names
        if body_start <= offset < body_end and body_start > best_start:
            best_start = body_start
            best_names = _parameter_names(params)

    for match in _CALLABLE_HEAD.finditer(source):
        if match.end() > offset:
            break
        paren = match.end() - 1
        try:
            params = _closed_body(source, paren, "(", ")")
        except ContractExtractionError:
            continue
        after = paren + len(params)
        # 定义头的判据：参数表后先是 `:`（TS 返回类型）或 `{`（函数体）；调用点被排除。
        probe = after
        while probe < len(source) and source[probe] in " \t\r\n":
            probe += 1
        if probe >= len(source) or source[probe] not in ":{":
            continue
        brace = _find_body_brace(source, probe + 1 if source[probe] == ":" else probe)
        if brace == -1 or brace > offset:
            continue
        try:
            body = _closed_body(source, brace, "{", "}")
        except ContractExtractionError:
            continue
        consider(brace, brace + len(body), params)
    for match in _ARROW_HEAD.finditer(source):
        if match.end() > offset:
            break
        span = _arrow_body_span(source, match.end())
        if span is not None:
            consider(span[0], span[1], match.group("params"))
    return best_names


def _method_from_helper_body(
    stripped: str,
    helper: str,
    methods: dict[str, str],
    relative: str,
) -> str:
    """从认名助手的函数体里读 `method: <表达式>`，再按本文件方法常量表解析。"""
    head = _HELPER_BODY_HEAD[helper].search(stripped)
    if head is None:
        raise ContractExtractionError(
            f"{relative}: 认名助手 {helper!r} 找不到定义 —— 抽取器看不懂，不许静默跳过"
        )
    paren = head.end() - 1
    params = _closed_body(stripped, paren, "(", ")")
    brace = stripped.find("{", paren + len(params))
    if brace == -1:
        raise ContractExtractionError(f"{relative}: 助手 {helper!r} 没有函数体")
    body = _closed_body(stripped, brace, "{", "}")
    match = re.search(
        r"\bmethod:\s*(?P<method>\"[A-Z]+\"|[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)?)",
        body,
    )
    if match is None:
        raise ContractExtractionError(
            f"{relative}: 助手 {helper!r} 体内读不到 `method:` —— 抽取器看不懂，不许猜"
        )
    return _resolve_method(
        match.group("method"), methods, relative, _line_of(stripped, head.start())
    )

#: 形状 G：**本地助手** `requestJson(PATH_CONST, { method: "X" ... })`
#: ——不带 `this.` 的本地请求助手走这个形（形状 D/E 都收不到它们）。
#: 路径＝`${baseUrl}${path}`；前缀**从同文件符号表取**（不写死 `/api`），且随符号
#: 一并带上（被引用的前缀常量因此算"被引用"——不许塞进豁免表）。
_PATTERN_LOCAL_REQUEST_JSON = re.compile(
    r"(?<!\.)\brequestJson\(\s*(?P<const>[A-Z][A-Z0-9_]*)\s*,"
    r"\s*\{\s*method:\s*\"(?P<method>[A-Z]+)\""
)
#: 形状 H：本地 `send(\`${options.baseUrl}${PATH_CONST}\`, init, label)`
#: ——`web/src/runtime/runtimeApi.ts` 四条口都经这个助手；路径与方法不在同一行。
#: GET 直接写 `{ method: "GET" }`；三条动作传 `actionInit()`，方法从它的定义里读
#: （不在这里写死 "POST"——助手改了这里会红/抽不到）。
_PATTERN_LOCAL_SEND_WITH_METHOD = re.compile(
    r"(?<!\.)\bsend\(\s*`\$\{options\.baseUrl\}\$\{(?P<const>[A-Z][A-Z0-9_]*)\}`\s*,"
    r"\s*\{\s*method:\s*\"(?P<method>[A-Z]+)\""
)
_PATTERN_LOCAL_SEND_ACTION_INIT = re.compile(
    r"(?<!\.)\bsend\(\s*`\$\{options\.baseUrl\}\$\{(?P<const>[A-Z][A-Z0-9_]*)\}`\s*,"
    r"\s*actionInit\(\)"
)
_ACTION_INIT_METHOD = re.compile(
    r"const\s+actionInit\s*=[\s\S]*?method:\s*\"(?P<method>[A-Z]+)\""
)
_LOCAL_REQUEST_BASE_CONST = "DEFAULT_LICENSE_BASE_PATH"


def _line_of(source: str, offset: int) -> int:
    return source.count("\n", 0, offset) + 1


def _expression_source(raw: str) -> str:
    """把 match 到的那一小段收拾成"可解析的表达式"。

    **Why 只 `strip()`、不 `rstrip(",}")`**：第一版就是 `rstrip(",}")`，把
    `` `${a}${b}` `` 结尾那个 `}` 也啃掉了 —— 于是模板少一个花括号、解析不出符号，
    报出来的路径还是错的。各形状的捕获组本来就已经用 `[^,}\\n]+?` / `[^`]*` /
    `[A-Za-z_$][\\w$]*(?:\\([^)]*\\))?` 把边界卡住了，不需要再修边。
    """
    return raw.strip()


def _claims_in_file(
    relative: str,
    stripped: str,
    table: dict[str, str],
    functions: dict[str, str],
    methods: dict[str, str],
) -> list[Claim]:
    """一份（已剥注释的）源文件 → 它声明的全部请求点。"""
    claims: list[Claim] = []

    def add(offset: int, method: str, raw_path: str, matched: str) -> None:
        expression = _expression_source(raw_path)
        value, symbols = _resolve_with_symbols(expression, table, functions)
        claims.append(
            Claim(
                source=relative,
                line=_line_of(stripped, offset),
                method=method,
                path=value,
                # 证据取**匹配到的那一段源串**（剥注释后 offset 与源串对齐，见 `_strip_comments`）
                evidence=" ".join(matched.split()),
                symbols=symbols,
            )
        )

    # A
    for match in _PATTERN_DESCRIPTOR.finditer(stripped):
        add(match.start(), match.group("method"), match.group("path"), match.group(0))

    # B
    for match in _PATTERN_DIRECT_FETCH.finditer(stripped):
        add(match.start(), match.group("method"), match.group("path"), match.group(0))

    # C
    for match in _PATTERN_BUILDER_FETCH.finditer(stripped):
        builder = match.group("builder")
        method_expression = match.group("method")
        if builder not in functions:
            # 方法写成常量时，助手体内的 `this.fetchImpl(buildUrl(), { method: HTTP_POST })`
            # 也会落进本形状。**只有 builder 是所在函数形参**才算内部转发、跳过；
            # 否则（未知构造器）照旧炸——静默跳过会把一条真声明悄悄丢掉。
            # 方法仍是字面量时维持原判：构造器未见 return 模板 ⇒ 炸（不许静默少收）。
            if not method_expression.startswith('"') and builder in _enclosing_parameter_names(
                stripped, match.start()
            ):
                continue
            raise ContractExtractionError(
                f"{relative}:{_line_of(stripped, match.start())} 的 URL 构造器 "
                f"{builder!r} 没有可见的 `return` 模板 —— 抽取器看不懂它，不许静默跳过"
            )
        add(
            match.start(),
            _resolve_method(method_expression, methods, relative, _line_of(stripped, match.start())),
            functions[builder],
            match.group(0),
        )

    # D
    fetch_sites = _PATTERN_CLASS_FETCH_SITE.findall(stripped)
    if len(fetch_sites) == 1 and fetch_sites[0] in table:
        for match in _PATTERN_CLASS_REQUESTER.finditer(stripped):
            add(match.start(), match.group("method"), fetch_sites[0], match.group(0))

    # E
    default_methods = {m.group("method") for m in _PATTERN_DEFAULT_METHOD.finditer(stripped)}
    if len(default_methods) > 1:
        raise ContractExtractionError(
            f"{relative}: 助手签名里读出多于一个缺省方法 {sorted(default_methods)} —— "
            "抽取器不知道该信哪个，不许静默挑一个"
        )
    default_method = next(iter(default_methods), None)
    with_method_spans = {
        match.start() for match in _PATTERN_POSITIONAL_WITH_METHOD.finditer(stripped)
    }
    for match in _PATTERN_POSITIONAL_WITH_METHOD.finditer(stripped):
        add(
            match.start(),
            _resolve_method(match.group("method"), methods, relative, _line_of(stripped, match.start())),
            match.group("path"),
            match.group(0),
        )
    for match in _PATTERN_POSITIONAL_PLAIN.finditer(stripped):
        # `requestJson(PATH, { method: ... })` 的同一 offset 会被上面那种形状先吃到
        # （两个正则都从 `this.requestJson` 起），这里挡一道，免得同一条声明进账两次。
        if match.start() in with_method_spans:
            continue
        if default_method is None:
            raise ContractExtractionError(
                f"{relative}:{_line_of(stripped, match.start())} 有一条位置式请求，"
                "但助手签名里读不出缺省方法 —— 不许猜"
            )
        add(match.start(), default_method, match.group("path"), match.group(0))

    # G：本地助手 `requestJson(CONST, { method: ... })`（形状说明见上面那条 Why）。
    for match in _PATTERN_LOCAL_REQUEST_JSON.finditer(stripped):
        constant = match.group("const")
        if constant not in table:
            raise ContractExtractionError(
                f"{relative}:{_line_of(stripped, match.start())} 的本地请求点常量 "
                f"{constant!r} 在符号表里查不到 —— 抽取器看不懂，不许静默跳过"
            )
        value, symbols = _resolve_with_symbols(constant, table, functions)
        prefix = ""
        prefix_symbols: tuple[str, ...] = ()
        if _LOCAL_REQUEST_BASE_CONST in table:
            prefix, prefix_symbols = _resolve_with_symbols(
                _LOCAL_REQUEST_BASE_CONST, table, functions
            )
        claims.append(
            Claim(
                source=relative,
                line=_line_of(stripped, match.start()),
                method=match.group("method"),
                path=prefix + value,
                evidence=" ".join(match.group(0).split()),
                symbols=symbols + prefix_symbols,
            )
        )

    # H：本地 `send(\`${options.baseUrl}${CONST}\`, ...)`（runtimeApi 的四条口）。
    def _add_local_send(match: re.Match[str], method: str) -> None:
        constant = match.group("const")
        if constant not in table:
            raise ContractExtractionError(
                f"{relative}:{_line_of(stripped, match.start())} 的本地 send 路径常量 "
                f"{constant!r} 在符号表里查不到 —— 抽取器看不懂，不许静默跳过"
            )
        value, symbols = _resolve_with_symbols(constant, table, functions)
        claims.append(
            Claim(
                source=relative,
                line=_line_of(stripped, match.start()),
                method=method,
                path=value,
                evidence=" ".join(match.group(0).split()),
                symbols=symbols,
            )
        )

    for match in _PATTERN_LOCAL_SEND_WITH_METHOD.finditer(stripped):
        _add_local_send(match, match.group("method"))
    action_init = _ACTION_INIT_METHOD.search(stripped)
    if action_init is not None:
        for match in _PATTERN_LOCAL_SEND_ACTION_INIT.finditer(stripped):
            _add_local_send(match, action_init.group("method"))

    # I：类助手 exchange（方法＝第 2 实参；`lutsApi.ts` 的 `listLuts`／`importLut`／`loadLutContent`／`deleteLut` 四个调用点）
    for match in _PATTERN_CLASS_EXCHANGE.finditer(stripped):
        builder = match.group("builder")
        if builder not in functions:
            raise ContractExtractionError(
                f"{relative}:{_line_of(stripped, match.start())} 的 URL 构造器 "
                f"{builder!r} 没有可见的 `return` 模板 —— 抽取器看不懂它，不许静默跳过"
            )
        add(
            match.start(),
            _resolve_method(match.group("method"), methods, relative, _line_of(stripped, match.start())),
            functions[builder],
            match.group(0),
        )

    # J：postJson 的 lambda 包构造器（方法＝助手体内 `method: HTTP_POST`；`miscApi.ts` 的 `setLanguage`／`webMedia`）
    for match in _PATTERN_CLASS_POST_JSON.finditer(stripped):
        builder = match.group("builder")
        if builder not in functions:
            raise ContractExtractionError(
                f"{relative}:{_line_of(stripped, match.start())} 的 postJson 构造器 "
                f"{builder!r} 没有可见的 `return` 模板 —— 抽取器看不懂它，不许静默跳过"
            )
        add(
            match.start(),
            _method_from_helper_body(stripped, "postJson", methods, relative),
            functions[builder],
            match.group(0),
        )

    # K：构造器 + init 助手（方法＝init 助手 return 内 `method: "POST"`；
    #    `canvasReferencesApi.ts` 的 `resolveReferences`；只认列名助手）
    for match in _PATTERN_INIT_HELPER_FETCH.finditer(stripped):
        helper = match.group("init_helper")
        if helper not in _RECOGNIZED_INIT_HELPERS:
            continue
        builder = match.group("builder")
        if builder not in functions:
            raise ContractExtractionError(
                f"{relative}:{_line_of(stripped, match.start())} 的 URL 构造器 "
                f"{builder!r} 没有可见的 `return` 模板 —— 抽取器看不懂它，不许静默跳过"
            )
        add(
            match.start(),
            _method_from_helper_body(stripped, helper, methods, relative),
            functions[builder],
            match.group(0),
        )

    return claims


def _frontend_sources() -> dict[str, str]:
    """`web/src/**` 的**生产**源码（不含 `*.test.*`），键是相对仓库根的路径。"""
    if not _WEB_SRC.is_dir():
        raise ContractExtractionError(f"找不到前端源码目录：{_WEB_SRC}")
    sources: dict[str, str] = {}
    for path in sorted(_WEB_SRC.rglob("*")):
        if not path.is_file() or path.suffix not in {".ts", ".tsx"}:
            continue
        if _TEST_MARKER in path.stem or _TEST_MARKER in path.name:
            continue
        sources[str(path.relative_to(_REPO_ROOT)).replace("\\", "/")] = path.read_text(
            encoding="utf-8"
        )
    return sources


def _build_tables(sources: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """全仓**一张**符号表。**同名不同值 ⇒ 当场炸**（不许悄悄合并成一条）。"""
    table: dict[str, str] = {}
    functions: dict[str, str] = {}
    for relative, text in sources.items():
        local_table, local_functions = _extract_symbol_table(_strip_comments(text))
        for name, value in local_table.items():
            if name in table and table[name] != value:
                raise ContractExtractionError(
                    f"符号 {name!r} 在两处声明了不同的值：{table[name]!r}（前面）"
                    f" vs {value!r}（{relative}）—— 全局表会张冠李戴，抽取器拒绝继续"
                )
            table[name] = value
        for name, value in local_functions.items():
            if name in functions and functions[name] != value:
                raise ContractExtractionError(
                    f"函数 {name!r} 在两处返回不同模板（{relative}）—— 抽取器拒绝继续"
                )
            functions[name] = value
    return table, functions


def _frontend_claims() -> list[Claim]:
    sources = _frontend_sources()
    table, functions = _build_tables(sources)
    claims: list[Claim] = []
    for relative, text in sorted(sources.items()):
        stripped = _strip_comments(text)
        claims.extend(
            _claims_in_file(
                relative,
                stripped,
                table,
                functions,
                # 方法常量表**按文件**建：方法标识符只许解析到本文件模块级字面量。
                _extract_method_table(stripped),
            )
        )
    return claims


#: 形状 F：**浏览器自己去取**的 URL 构造器（没有 `fetch` 调用点，`<img src>` / `<a href>` 直接吃）。
#: 判据不是"我认定它是 GET"——是它**确实被引用**（见 `test_浏览器取用型_URL_构造器真的被引用`）。
#
# 导出那两条在后端就是 ZIP 字节流：浏览器走的是一次合成的 `<a href>` 导航
# （`src/server/routers/asset_center.py` 的 `controller_export_entities_batch`，其 docstring
# 讲的就是这条），所以**前端没有 fetch 调用点**，四种请求形状一条都收不到它们。
# 用形状 F 接它们：本文件里给浏览器取用型构造器的接口就是这一族（同类的还有 `mediaFileUrl`）。
#
# 这一族的守卫是**逐名**核的：`test_浏览器取用型_URL_构造器真的被引用` 对每个名字
# 核查「声明处之外有没有出现点」——名字只加进 roster、没有任何调用点，用例当场红。
_BROWSER_URL_BUILDERS = (
    "mediaFileUrl",
    "assetCenterEntityExportPath",
    "assetCenterEntitiesExportPath",
    # 附件与 blob 的**字节/播放**四条全是浏览器取用型（`<img src>` / `<video src>`，
    # `GET attachments/:aid/blob`、`attachments/:aid/playback`、`blobs/preview`、
    # `blobs/playback`）——没有 fetch 调用点。
    "assetCenterAttachmentBlobUrl",
    "assetCenterAttachmentPlaybackUrl",
    "assetCenterBlobPreviewUrl",
    "assetCenterBlobPlaybackUrl",
    # `/api/local-file?path=<绝对路径>` 是浏览器取用型——文件面板的「打开」把原件丢给
    # 新标签（`window.open`），没有 fetch 调用点；语义＝按绝对路径出字节。
    "localFileUrl",
    # ComfyUI 导出那条是**本仓自造口**（对位实现没有这条路由；后端块头写的是
    # "你的工作流随时带走"）——回的是盘上文件的**原始字节**＋`Content-Disposition: attachment`，
    # 前端落成 `<a href download>` 导航，没有 fetch 调用点。
    "comfyUiWorkflowExportPath",
    # 三条字节口全是浏览器取用型——视频卡 `<video src>` 与它的 `poster`、悬停预览层
    # `<video src>`，没有 fetch 调用点：`thumbnail`＝视频/音频缩略图、
    # `video-stream`＝悬停预览流、`video-playback`＝画布视频卡＋灯箱。
    "thumbnailUrl",
    "videoStreamUrl",
    "videoPlaybackUrl",
    # `localVideoThumbnailUrl` → `/api/local-video-thumbnail`（**本仓新增**，对位实现无）。
    # 项目资产卡的 `<img src>` 直接吃这个 URL，没有 fetch 调用点；后端＝
    # `server/routers/files_read.py` 的 `serve_local_video_thumbnail`。
    "localVideoThumbnailUrl",
)


def _browser_url_claims(
    sources: dict[str, str], table: dict[str, str], functions: dict[str, str]
) -> list[Claim]:
    """形状 F：浏览器**自己去取**的 URL 构造器（没有 `fetch` 调用点，`<img src>` 直接吃）。

    Why 单列一个形状：`mediaFileUrl` 是**真的**在打后端 `/files/{path}`（`<img>`/`<video>`
    的 src），但它不经过任何 `fetch`，四种请求形状一条都收不到它。把它记在这里就等于
    承认"这条绳子的一段是人工接的"——所以另配
    `test_浏览器取用型_URL_构造器真的被引用` 钉住"它确实被引用"，不是空转的。
    """
    claims: list[Claim] = []
    for name in _BROWSER_URL_BUILDERS:
        if name not in functions:
            raise ContractExtractionError(f"浏览器取用型 URL 构造器 {name!r} 不在符号表里")
        owner = next(
            (
                relative
                for relative, text in sorted(sources.items())
                if name in _extract_symbol_table(_strip_comments(text))[1]
            ),
            None,
        )
        if owner is None:
            raise ContractExtractionError(f"{name!r} 找不到声明文件")
        stripped = _strip_comments(sources[owner])
        declaration = re.search(rf"function\s+{re.escape(name)}\s*\(", stripped)
        value, symbols = _resolve_with_symbols(functions[name], table, functions)
        claims.append(
            Claim(
                source=owner,
                line=_line_of(stripped, declaration.start()) if declaration else 1,
                method="GET",
                path=value,
                evidence=f"浏览器取用：{name}() 的返回值直接进资源 URL（无 fetch 调用点）",
                symbols=symbols,
            )
        )
    return claims


# ════════════════════════════════════════════════════════════════════
# 5. 路径常量的**全清单**（防"新加一个常量但没进绳"）
# ════════════════════════════════════════════════════════════════════
#
# Why 单独一张清单：上面那套抽取器只认"落进已知请求形状"的声明。**新加**一个
# `export const X = "/api/canvas/whatever"` 之后，如果它落在抽取器不认识的形状上，
# 抽取器**收不到它**、用例全绿，而那段契约**没有绳子**。
# 所以：**凡是 `/` 开头的导出常量，要么被请求点引用，要么在这里记入豁免 + 理由。**

#: 豁免表：名字 → 理由。**只准放"不是后端路由"的东西**。
_EXEMPT_PATH_CONSTANTS: dict[str, str] = {
    "GATEWAY_PROXY_PATH": (
        "vite dev/preview 的**代理前缀**（`vite.config.ts:15` 的 proxy key，"
        "下面有一条专门的用例把它与 vite 配置对起来），不是后端路由。"
        "它被剥掉之后剩下的那段（`CANVAS_API_PATH`）才是路由。"
    ),
    "CANVAS_SOCKET_PATH": (
        "**WS 根路径不是 HTTP 路由**：网关自己伺服 `/ws`（同源），页面照打裸路径；"
        "它与 vite 的 `^/ws` 代理键由 `test_代理前缀与_vite_配置是同一个值` 对起来"
        "（两处同源，改一处即红），没有后端 HTTP 路由可对。"
    ),
    "SKILLS_SLASH_KEY": (
        "**调用键不是路由**：`/`＝聊天框唤出技能的键（i18n 主包 `:316372` 那句"
        "「…and `/` to use skills」；控者 2026-10-10 定键），`skillShortcut(name)` "
        "把它拼成 `/name` 给用户复制。值恰好以 `/` 开头才被本表收进来，"
        "它没有任何后端路由可对。"
    ),
    "BRAND_LOCKUP_SRC": (
        "**静态图路径不是 API**：`shell/brandConstants.ts` 的 `BRAND_LOCKUP_SRC` "
        "指向 `web/public/brand/stardust-canvas-lockup-dark.png`（该文件实际存在，"
        "由 Vite 的 public 根直接伺服），后端没有同名路由。消费点是 "
        "`license/LoginBrandHero.tsx` 的 `<img src={BRAND_LOCKUP_SRC} …>`——浏览器"
        "取图不走 fetch，本文件抽取器只认请求形状，故收不到它；值本身由 "
        "`shell/brandConstants.test.ts` 的 `PINNED_BRAND_COPY` 逐字钉住。"
    ),
}


def _declared_path_constants() -> dict[str, tuple[str, str, str]]:
    """名字 → （解析后的值，文件，声明出处）。

    判据是**结构**不是子串：必须是一条 `export const NAME = ...` 声明，且**解析后**
    以 `/` 开头。`NODE_HEADERS_HIDDEN_CLASS = "canvas-node-headers-hidden"` 这类
    不以 `/` 开头，自然不进表。
    """
    sources = _frontend_sources()
    table, functions = _build_tables(sources)
    declared: dict[str, tuple[str, str, str]] = {}
    for relative, text in sorted(sources.items()):
        stripped = _strip_comments(text)
        for match in _CONST_DECL.finditer(stripped):
            name = match.group("name")
            raw = match.group("dquoted")
            template = match.group("tquoted") if raw is None else raw
            value = _resolve_with_symbols(template, table, functions)[0]
            if not value.startswith("/"):
                continue
            declared[name] = (value, relative, match.group(0))
    return declared


# ════════════════════════════════════════════════════════════════════
# 6. 账本：抽出来的声明逐条写死
# ════════════════════════════════════════════════════════════════════
#
# ⚠️ **这不是"期望值的冻结副本"** —— 两条断言一起才成立：
#   ① 本表 == 抽取器**实际**抽到的（掉一条/多一条 → 红，逼人来看）；
#   ② 抽取器抽到的每一条 ∈ **真**后端路由表（后端改名 → 红）。
# 冻结副本只有①、没有②（`createTextNodeApi.test.ts` 写死一条路径就是只有①），所以后端改名它照绿。

#: （方法，归一化路径）—— 前端对后端路由的**全部**声明，**232 处**（唯一键 222）。
#: 数字只是写下时的快照；账本与抽取器的全等由对账用例钉住，
#: 漂了以「重核命令」为准。逐条注释应写清「这条声明住哪、走什么形状、对应哪个后端口」。
_EXPECTED_CLAIMS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/canvas"),
    ("POST", "/api/canvas"),
    ("POST", "/api/canvas/nodes/detail"),
    ("POST", "/api/canvas/text-node"),
    ("POST", "/api/canvas/text-node"),
    # 「跑这一组」按钮（`web/src/nodes/groupExecutionApi.ts` → `EXECUTE_GROUP_API_PATH`）。
    ("POST", "/api/canvas/execute-group"),
    # P-04 组跑状态只读口（**本仓自定**；对位实现无此路由）。声明＝
    # `executeGroupStatusApiPath`（`groupExecutionApi.ts`）→ 形状 B 直发。
    # 撤法＝删路由＋删这条声明，并把 `GroupNode` 轮询回退到画布变化。
    ("GET", "/api/canvas/execute-group/{}/status"),
    # 建组（`web/src/api/groupApi.ts` → `GROUP_API_PATH`）。
    ("POST", "/api/canvas/group"),
    # 开一个生成任务（`web/src/canvas/generationTaskApi.ts` → 两个常量）：
    # 列盘上的工作流 + 建卡。两条形状 B（直发）。
    ("GET", "/api/canvas/workflows"),
    ("POST", "/api/canvas/generation-task"),
    # 单卡跑 ＋ 生成口底座（`web/src/generation/generationApi.ts` → 六个常量）。
    # 六条都是一条形状 B（直发），每条一个直发点——后端 = E-16／E-17／E-21／E-22／E-⑨／E-①
    #（`src/server/routers/generation.py`）。
    ("POST", "/api/generate/image"),
    ("POST", "/api/generate/image/submit"),
    ("POST", "/api/generate/video"),
    ("POST", "/api/generate/video/submit"),
    ("POST", "/api/generate/speech"),
    ("POST", "/api/generate/speech/submit"),
    # 上传入库最小闭环（`web/src/upload/**` 的两个客户端）。
    # 五条 upload 族＝形状 A 描述表（`uploadApi.ts` 的 `requestJson({method, path})` 调用点，
    # 形制照 `tags/canvasTagsClient.ts`）；media-node＝形状 B（`canvasMediaNodeApi.ts` 直发）。
    # 后端 = `src/server/routers/upload_import.py` 五条 ＋ `app.py` 的 `CanvasController` 那一条。
    ("POST", "/api/upload"),
    ("POST", "/api/upload/commit"),
    ("POST", "/api/upload/commit/abort"),
    ("POST", "/api/upload/commit/finalize"),
    ("POST", "/api/upload/staging/delete"),
    ("POST", "/api/canvas/media-node"),
    # H2/H3 导入两口（`web/src/upload/uploadApi.ts` 的两个常量）。
    # 两条都是一条形状 A（`requestJson({method, path})` 描述表）；
    # 后端 = `src/server/routers/upload_import.py` 的 import-external / import-url 两条。
    ("POST", "/api/files/import-external"),
    ("POST", "/api/files/import-url"),
    # 图片小件三条（`web/src/edit/mediaEditApi.ts` → 三个常量）。三条都是一条形状 B（直发），
    # 每条一个直发点——后端 = `media_edit.py` 的卡 2／卡 3／卡 7。
    ("POST", "/api/edit/remove-background"),
    ("POST", "/api/edit/erase"),
    ("POST", "/api/edit/enhance-image"),
    ("GET", "/api/canvas/search"),
    ("POST", "/api/canvas/tags"),
    ("GET", "/api/canvas/tag-registry"),
    ("PUT", "/api/canvas/tags/order"),
    ("PATCH", "/api/canvas/tags/{}"),
    ("DELETE", "/api/canvas/tags/{}"),
    ("GET", "/api/canvas/tags/{}/impact"),
    # F 资产中心·库管理面（`web/src/assetCenter/assetCenterApi.ts`）。十条＝形状 A
    # （描述表 `{method, path}`），其中三条带路径参数的走具名构造器
    # `assetCenterEntityPath`（同 `tags` 的 `tagApiPath` 形制）；后端 =
    # `src/server/routers/asset_center.py` 的十条路由（逐条按常量名可查）。
    ("GET", "/api/asset-center/entities"),
    ("POST", "/api/asset-center/entities"),
    ("GET", "/api/asset-center/entities/{}"),
    ("PATCH", "/api/asset-center/entities/{}"),
    ("DELETE", "/api/asset-center/entities/{}"),
    ("GET", "/api/asset-center/search"),
    ("GET", "/api/asset-center/library-status"),
    ("GET", "/api/asset-center/workspace-refs"),
    ("POST", "/api/asset-center/entities-from-paths"),
    ("POST", "/api/asset-center/import"),
    # 导出两条＝形状 F（浏览器 `<a href>` 导航，没有 fetch 调用点）——见 `_BROWSER_URL_BUILDERS`
    # 那一块的说明；后端 = `asset_center.py` 的两条导出路由。
    ("GET", "/api/asset-center/entities/{}/export"),
    ("GET", "/api/asset-center/entities-export"),
    # F 资产中心·第二半（素材与挂接，`web/src/assetCenter/assetCenterApi.ts` 与
    # `EntityMaterials.tsx`）。十二条＝形状 A（描述表 `{method, path}`），带路径参数的
    # 四条走具名构造器；后端 = `src/server/routers/asset_center.py` 的十二条路由。
    ("POST", "/api/asset-center/blobs"),
    ("POST", "/api/asset-center/entities/{}/attachments-from-workspace"),
    ("GET", "/api/asset-center/attachments/{}"),
    ("GET", "/api/asset-center/lookup-attachment"),
    ("PATCH", "/api/asset-center/attachments/{}/prompt"),
    ("POST", "/api/asset-center/entities/{}/materialize"),
    ("DELETE", "/api/asset-center/entities/{}/materialize"),
    ("POST", "/api/asset-center/entities/{}/drop-to-canvas"),
    ("POST", "/api/asset-center/suggestions"),
    ("GET", "/api/asset-center/suggestions"),
    ("POST", "/api/asset-center/suggestions/{}/approve"),
    ("POST", "/api/asset-center/suggestions/{}/reject"),
    # 四条浏览器取用型（形状 F，roster 里那四个名字）——后端 = `asset_center.py` 的四条口
    # （后三条各带一个并列 HEAD，本表只记 GET）。
    ("GET", "/api/asset-center/attachments/{}/blob"),
    ("GET", "/api/asset-center/attachments/{}/playback"),
    ("GET", "/api/asset-center/blobs/preview"),
    ("GET", "/api/asset-center/blobs/playback"),
    ("GET", "/api/assets"),
    ("GET", "/api/canvas"),
    # ★ `GET /api/canvas` 的**第三处声明**——`web/src/api/canvasClient.ts`
    # 的 `refreshCanvasVersion`（P-258「保存前取版本」腿）也直发
    # `requestJson<CanvasFile>({ method: "GET" })`；该方法不传 path，路径由 `requestJson`
    # 兜底拼 `CANVAS_API_PATH`（与上面两处共用同一常量）。前两处＝`canvasClient.ts` 的
    # `getCanvas` 与 `tags/assetIndex.ts` 的 `getCanvasAssetIds`。本表按**声明处**收录、
    # 不去重（同一多键情形见下面 `PATCH /api/assets/tags/mutations/batch` 两条）。
    ("GET", "/api/canvas"),
    # ★ 同一 `(PATCH, /api/assets/tags/mutations/batch)` 有**两处独立声明**——
    # `web/src/tags/assetIndex.ts` 的 `ASSET_TAG_MUTATIONS_BATCH_PATH`（`mutateAssetTags`）
    # 与 `web/src/assetSurface/assetSurfaceApi.ts` 的 `ASSET_SURFACE_TAG_MUTATIONS_API_PATH`
    # （在 `assetSurfaceConstants.ts` 里由 `${ASSET_SURFACE_ASSETS_API_PATH}/tags/mutations/batch`
    # 拼出同值）。账本按**声明处**收录（与本表其余重复键同制），不去重——任一处请求点被
    # 重构掉，这里都该少一条而红。
    ("PATCH", "/api/assets/tags/mutations/batch"),
    ("PATCH", "/api/assets/tags/mutations/batch"),
    ("GET", "/files/{}"),
    # ── C 族收口件：生成观测六条 ─────────────────────────────────────────
    # 客户端＝`web/src/generationOps/generationOpsConstants.ts`；
    # 路径与状态码逐条对四个路由 py（`generation_queue.py` 的四个装饰器、
    # `generation_task_query.py` 的 `TASK_QUERY_PATH`、`generation_metrics.py` 的 `METRICS_PATH`）。
    ("GET", "/api/generation-queue/summary"),
    ("POST", "/api/generation-queue/cancel"),
    ("POST", "/api/generation/cancel"),
    # ★ 失败卡「重试」走**真路由**（占位卡那条曾是 disabled
    # ＋「接口未接」）。客户端＝`web/src/generationOps/generationOpsConstants.ts` 的
    # `GENERATION_RETRY_API_PATH`（`retryGeneration`）；后端＝`generation.py` 的
    # `RETRY_PATH`（`retry_generation_route`，成功回 **201**）。同族六条在上，本行单列。
    ("POST", "/api/generation/retry"),
    ("POST", "/api/generation/ledger/force-clear"),
    ("GET", "/api/generate/tasks/{}/query"),
    ("GET", "/api/generate/metrics"),
    # 模型目录八条（`web/src/modelCatalog/modelCatalogConstants.ts`）；
    # 路径逐条对 `model_catalog.py` 的八条路由。
    ("GET", "/api/models"),
    ("GET", "/api/v1/models/config"),
    ("GET", "/api/models/image"),
    ("GET", "/api/models/video"),
    ("GET", "/api/mention-models"),
    ("GET", "/api/models/speech"),
    # ★ 第二个**声明点**——`web/src/voice/speechModelsApi.ts` 的
    # `listSpeechModels`（消费者＝已注册媒体卡
    # `MediaNode.tsx`，**活**）。后端仍只有 `model_catalog.py` 一条路由；
    # 本表按**声明处**口径收录两处（与 docstring「两个客户端各声明一次就是两条」同口径，
    # 不编码运行期可达性）。
    # 第一处 `modelCatalogApi.ts` 的 `speechModels()` 消费者是
    # `ModelCatalogPanel.tsx`——**该面板 P-140b 已从模型台下架、全仓未挂载**，
    # 同面板名下其余 4 个请求点亦按声明处口径在册；本行如实记「声明在、运行期无人走」。
    # 复数常量已收口为复用 `modelCatalogConstants` 的单一声明，不再本地 `export const`。
    ("GET", "/api/models/speech"),
    ("GET", "/api/v1/models/concurrency/limits"),
    ("POST", "/api/v1/models/concurrency/usage"),
    # ── I 族「文件读写」二十条口 ─────────────────────────────────────────
    # 客户端＝`web/src/files/filesApi.ts`（形制照 `canvasTagsClient`：描述表 ＋
    # 三条形状 C 的查询串构造器 ＋ 一条形状 F）。后端：
    # 写九条＝`file_writes.py` 的九个路径常量与装饰器；
    # 读十条＝`files_read.py` 的十条路由。
    # ★ 与对位实现的一处微差：`GET /api/files` 无参数时本仓发 `/api/files?`（尾随问号）
    # ——对位实现发不带问号的那一串；同一路由、同等语义。
    ("GET", "/api/workspace"),
    ("POST", "/api/workspace"),
    ("GET", "/api/files"),
    ("GET", "/api/files/scan-media"),
    # ★ **第二个引用点**（同一条口、两个客户端）：`web/src/projects/projectMediaApi.ts`
    # （详情页那一格的缩略图）。
    # Why 不借上面那件的 `FilesClient.scanMedia`：它当时走**相对路径**（不拼基址）——
    # 生产里网关与 SPA 同源够用，**vite dev 上会命中 vite 自己**、回一份 `index.html`
    # （HTTP 200 假绿）再 `JSON.parse` 炸掉（`files/filesApi.ts` 的
    # `filesMentionSearchPath` 头注记过这条坑）。`filesApi.ts` 四条 GET 现已补齐基址。
    # 端点常量仍住客户端模块（组件里不写路径）。
    ("GET", "/api/files/scan-media"),
    ("GET", "/api/files/workspace-summary"),
    ("GET", "/api/files/mention-search"),
    ("POST", "/api/files/check-conflicts"),
    ("GET", "/api/files/dirs"),
    ("GET", "/api/files/content"),
    ("PUT", "/api/files/content"),
    ("POST", "/api/files/mkdir"),
    ("POST", "/api/files/rename"),
    ("POST", "/api/files/fork-rename"),
    ("POST", "/api/files/move"),
    ("POST", "/api/files/copy"),
    ("POST", "/api/files/duplicate"),
    ("POST", "/api/files/delete"),
    ("POST", "/api/files/adopt"),
    # 形状 F 那条（浏览器 `<img>`/新标签直接取原件，没有 fetch 调用点）：
    # `localFileUrl` → `/api/local-file?path=`（后端 `files_read.py` 的本地文件口）。
    ("GET", "/api/local-file"),
    # ── ComfyUI 库管理面·库管理页半 ───────────────────────────────────────
    # 客户端＝`web/src/comfyui/comfyuiLibraryApi.ts`（形制照 `assetCenterApi`：描述表
    # `{method, path, payload}` ＋ 参数化路径走具名构造器；导出那条走**形状 F**——
    # 浏览器 `<a href download>` 直接导航，没有 fetch 调用点，见 `_BROWSER_URL_BUILDERS`）。
    # 后端＝`src/server/routers/comfyui_workflows.py` 的路径常量与装饰器（清单、
    # 详情／删除〔**同段两法**、裸 id 路径〕、导出〔**本仓自造口**，对位实现无此路由〕、
    # agent-access、元数据、导入、预检、打开、清绑定）。
    ("GET", "/api/comfyui/workflows"),
    ("GET", "/api/comfyui/workflows/{}"),
    ("GET", "/api/comfyui/workflows/param-keys"),
    ("GET", "/api/comfyui/workflows/{}/export"),
    ("PATCH", "/api/comfyui/workflows/{}/agent-access"),
    ("PATCH", "/api/comfyui/workflows/{}/metadata"),
    ("DELETE", "/api/comfyui/workflows/{}"),
    ("POST", "/api/comfyui/workflows/import"),
    ("POST", "/api/comfyui/workflows/preflight"),
    ("POST", "/api/comfyui/workflows/{}/open"),
    ("POST", "/api/comfyui/workflows/{}/open-in-comfyui"),
    ("POST", "/api/comfyui/workflows/{}/clear-deleted-bindings"),
    # ── A 族「建节点面」七条口 ──────────────────────────────────────────
    # 客户端＝`web/src/nodes/nodeOpsApi.ts`（形制照 `canvasTagsClient`：`postJson({method, path}, body)`
    # 描述表，七个调用点各一条）。后端＝`src/server/app.py` 内联的 CanvasController 一族。
    # ★ 状态码：`split-sub-images` 是 **200**（对位实现显式 `@HttpCode(200)`），
    # 其余六条 **201**（上游服务按方法给的默认值）——本表只记 (方法, 路径)，码写在客户端注释里。
    ("POST", "/api/canvas/nodes/delete"),
    ("POST", "/api/canvas/split-sub-images"),
    ("POST", "/api/canvas/text-node/apply-edits"),
    ("POST", "/api/canvas/text-node/revert-edits"),
    ("POST", "/api/canvas/table-node"),
    ("POST", "/api/canvas/add-node"),
    ("POST", "/api/canvas/file-node"),
    # ── 占位卡清理（P0「占位卡失败/排队动作」）──────────────────────────
    # 客户端＝`web/src/nodes/nodeOpsApi.ts` 的 `cleanupPlaceholder`（描述表 `{method, path}`，
    # 与上面七条同一形制；常量 `PLACEHOLDER_CLEANUP_API_PATH`）；后端＝
    # `src/server/routers/generation.py` 的 `cleanup_placeholder_route`
    # （`@Post("placeholder/cleanup")` ＋ 显式 204）。
    ("POST", "/api/canvas/placeholder/cleanup"),
    # ── ComfyUI 编辑器与跑存半 ──────────────────────────────────────────
    # 客户端＝`web/src/comfyui/comfyuiRunApi.ts`（形制照 `comfyuiLibraryApi`：描述表
    # `{method, path, payload}` ＋ 参数化路径走具名构造器）。后端逐条实读：
    # draft-parameters＝`workflow_draft_params.py`；inputs/import＝`comfyui_inputs.py` 的
    # `INPUT_IMPORT_PATH` 路由；run＝`workflow_run.py`；runs 注册 / run-status /
    # dependencies / node-workflows / edit / save-node / save-run ＝ `comfyui_workflows.py`
    # 的对应路由。**executable／editable 两条不做前端**（无生产者——对位实现由内嵌
    # 编译器页/转换器调；全表 G 行原判「等价能力走 G-29 配方快照＋备货」／「轻档＝导出→
    # G-10 导入闭环」），故不在此表、也不建死客户端方法。
    # ★ 列表口再次声明（`GET /api/comfyui/workflows`，库管理页半已登过一笔）——两处请求点的
    # 同一情形（`GET /api/canvas` 与 `POST /api/canvas/text-node` 同样两处）。
    ("POST", "/api/comfyui/workflows/draft-parameters"),
    ("POST", "/api/comfyui/inputs/import"),
    ("GET", "/api/comfyui/workflows"),
    ("POST", "/api/comfyui/workflows/{}/run"),
    ("GET", "/api/comfyui/runs/{}/status"),
    ("GET", "/api/comfyui/workflows/{}/dependencies"),
    ("GET", "/api/comfyui/node-workflows/{}"),
    ("POST", "/api/comfyui/runs"),
    ("POST", "/api/comfyui/workflows/edit"),
    ("POST", "/api/comfyui/workflows/save-node-workflow"),
    ("POST", "/api/comfyui/runs/{}/save-workflow"),
    # ── J 族「文件预览与播放」七条口 ────────────────────────────────────
    # 客户端＝`web/src/preview/previewApi.ts`。四条 JSON 口走**形状 C**
    #（`doFetch(构造器(...), { method: "GET" })`，同形制见 `files/filesApi.ts` 的 `getViaBuilder`）；
    # 三条字节口走**形状 F**（`<img src>` / `<video src>` / `<video poster>` 直接吃，
    # 记在 `_BROWSER_URL_BUILDERS`，没有 fetch 调用点）。
    # 后端逐条实读 `src/server/routers/`：`asset_preview.py` 的
    # `TEXT_PREVIEW_PATH`／`DOCUMENT_READ_PATH`／`ASSET_METADATA_PATH`；
    # `src/server/routers/audio_peaks.py` 的 `AUDIO_PEAKS_ROUTE`、`thumbnail.py` 的 `THUMBNAIL_ROUTE`、`video_stream.py` 的 `VIDEO_STREAM_ROUTE`、`video_playback.py` 的 `VIDEO_PLAYBACK_ROUTE`。
    # ★ 三条资产预览口**从不回 4xx/5xx**（失败＝200 + `{ok:false, reason}`）——那是出网体
    # 的形状，不是路由表的事；客户端的解码口径写在 `previewApi.ts` 模块头。
    ("GET", "/api/asset/text-preview"),
    ("GET", "/api/internal/document/read"),
    ("GET", "/api/asset/{}/metadata"),
    ("GET", "/api/asset/peaks"),
    # 三条形状 F（浏览器取用型）：
    ("GET", "/api/thumbnail/{}"),
    ("GET", "/api/asset/video-stream"),
    ("GET", "/api/asset/video-playback"),
    # ★ 缩略图宽度链：项目资产卡的本地绝对路径视频抽帧。
    # `localVideoThumbnailUrl`（`web/src/preview/previewApi.ts`）是**本仓新增**口的
    # 浏览器取用型构造器（`<img src>`，没有 fetch 调用点）⇒ 形状 F；
    # 后端＝`server/routers/files_read.py` 的 `serve_local_video_thumbnail`
    # （`LOCAL_VIDEO_THUMBNAIL_ROUTE`，`?path=&dir=&w=`）。
    ("GET", "/api/local-video-thumbnail"),
    # ── L 族「技能」六条口 ──────────────────────────────────────────────
    # 客户端＝`web/src/skills/skillsApi.ts`（形制照 `comfyuiLibraryApi`：描述表
    # `{method, path, payload}`；参数化路径走私有具名构造器 `skillsTogglePath`／
    # `skillsFilesPath`／`skillsFileContentPath`——后者的查询键 `?path=` 带着走）。
    # 后端＝`src/server/routers/skills.py` 的常量与装饰器：
    # `SKILLS_LIST_ROUTE`（GET，回裸数组）／`SKILLS_RUNTIME_ROUTE`（GET，恒走
    # 本地降级、形状同 list）／`SKILLS_TOGGLE_ROUTE`（POST，体 `{enabled}`）／
    # `SKILLS_FILES_ROUTE`（GET）／`SKILLS_FILE_CONTENT_ROUTE`（GET，`?path=`）／
    # `SKILLS_RELOAD_ROUTE`（POST，体可空——`unloadedSkills`/`autoUpdate` 是条件键）。
    # ★ 两条**不登**（前端不建死客户端方法）：
    # `POST /api/skills/permissions`（权限不做——账 I 组 38
    # 「回收站/fork/权限不做」）与 `POST /api/skills/upload-check`（
    # 「云上传那半保持死」后只剩 name 校验，无 UI 语义）。
    ("GET", "/api/skills"),
    ("GET", "/api/skills/runtime"),
    ("POST", "/api/skills/{}/toggle"),
    ("GET", "/api/skills/{}/files"),
    ("GET", "/api/skills/{}/file-content"),
    ("POST", "/api/skills/reload"),
    # ── Q 族「文本版本 CAS」九条口 ──────────────────────────────────────
    # 客户端＝`web/src/versions/textVersionsApi.ts`（形制照 `preview/previewApi.ts`：
    # 带基址的具名构造器 ＋ `doFetch(构造器(...), { method: "X" })`＝形状 C）。
    # 后端＝`src/server/routers/text_versions.py` 的装饰器：
    # diff／清单／存（**201**）／summarize（**201**）／content／restore（**201**）／
    # materialize（**201**）／PATCH／DELETE（查不到也 200 `{ok:true}`）。
    # ★ `textVersionPath` 一条构造器供**两条法**（PATCH／DELETE）⇒ 两处请求点，
    # 与 `GET /api/canvas`／`POST /api/canvas/text-node` 的"两处声明"同一形制。
    ("GET", "/api/files/versions/diff"),
    ("GET", "/api/files/versions"),
    ("POST", "/api/files/versions"),
    ("POST", "/api/files/versions/summarize"),
    ("GET", "/api/files/versions/{}/content"),
    ("POST", "/api/files/versions/{}/restore"),
    ("POST", "/api/files/versions/{}/materialize"),
    ("PATCH", "/api/files/versions/{}"),
    ("DELETE", "/api/files/versions/{}"),
    # ── M 族「记忆」五条口：**前端不登** ────────────────────────────────
    # 原记的五处随 `web/src/memory/memoryApi.ts` 一起撤下：
    # 口径「记忆是 agent 自治数据，agent 自己存、自己查」，偏好页记忆节撤除 ⇒
    # 渲染端不再有客户端与请求点。**后端五条路由仍在**（`src/server/routers/memory.py`
    # 的 `MEMORY_*_ROUTE` 五条），消费者改由 **MCP 工具 `memory`**
    # （MCP 服务端 memory 工具模块，经服务端 HTTP 客户端调用）承担——那条链路
    # 不走本表（本表只收 `web/src/**` 的浏览器侧声明）。
    # ★ 本表是"前端声明"的账，不是"后端有什么"的账：这五行不在表里不是没能力，
    #   是不再从渲染端发这五条请求。
    # ── N 族「项目归档」两条 zip 口 ──────────────────────────────────────
    # 客户端＝`web/src/archive/archiveApi.ts`（形制照 `versions/textVersionsApi.ts`：
    # 带基址的具名构造器 ＋ `doFetch(构造器(...), { method: "POST" })`＝形状 C）。
    # 后端＝`src/server/routers/project_archive.py` 的两条**本仓自创面**路由：
    # export-zip／import-zip（成功码 **200**——自创面，无 上游服务默认可言）。
    # ★ 网关侧另有五条内部口（`prepare-export`／`export`／`asset-hashes`／`import`／
    # `rewrite-vault-paths`）**前端不登**——它们是导出/导入流程的**内部步骤**：对位实现由
    # 桌面端**主进程**在 `exportProjectToZip`／`importProjectFromZip` 内部调用（渲染端零调用），
    # 本仓由服务层**直调函数**（`canvas/archive_bundler.py` 模块头「与这五条的调用关系」）
    # ⇒ 无请求点、不进本表（不建死客户端方法）。
    ("POST", "/api/projects/archive/export-zip"),
    ("POST", "/api/projects/archive/import-zip"),
    # ── O 族「引用与依赖」八条口 ─────────────────────────────────────────
    # 客户端两件（同一形状 C：带基址的具名构造器 ＋ `doFetch(构造器(...), { method })`）：
    # `web/src/references/canvasReferencesApi.ts`（三条引用）＋
    # `web/src/references/dependenciesApi.ts`（五条依赖）。
    # 后端：`src/server/routers/canvas_references.py` 的 `SEARCH_PATH`／`RESOLVE_PATH`／
    # `CONTENT_PATH` 三条；`src/server/routers/dependencies.py` 的 `UPSTREAM_ROUTE`／
    # `DOWNSTREAM_ROUTE`／`INPUTS_ROUTE`／`ADD_DEPENDENCY_ROUTE`（**201**）／
    # `DELETE_DEPENDENCY_ROUTE`（行不在也 200）。
    # ★ 两条写口（POST／DELETE `/api/dependencies`）对位实现的渲染端**零消费者**（只有
    # `API_PATHS` 表里的常量行）——按「对象模型漏出来的东西 → 客户端补齐、界面不挂入口」
    # 处置：界面不挂入口，但客户端补齐（绳子要它落在真请求点上）。
    ("GET", "/api/canvas-references/search"),
    ("POST", "/api/canvas-references/resolve"),
    ("GET", "/api/canvas-references/content"),
    ("GET", "/api/dependencies/{}/upstream"),
    ("GET", "/api/dependencies/{}/downstream"),
    ("GET", "/api/dependencies/{}/inputs"),
    ("POST", "/api/dependencies"),
    ("DELETE", "/api/dependencies/{}"),
    # ── P 族「项目资产挂接」四条口 ───────────────────────────────────────
    # 客户端＝`web/src/projectAssets/projectAssetsApi.ts`（同一形状 C）。
    # 后端＝`src/server/routers/project_assets.py` 四条：
    # mention-search（GET，**没有** workspace 查询参数）／anchor（**201**）／
    # propagate（**201**）／track（**201**）。
    # ★ 后两条对位实现的渲染端**零消费者**：propagate 由主进程调、track 由 headless worker 调
    # ——同一处置：客户端补齐、界面不挂入口。
    ("GET", "/api/files/project-asset-mention-search"),
    ("POST", "/api/files/anchor-project-asset"),
    ("POST", "/api/files/project-asset-propagate"),
    ("POST", "/api/files/track"),
    # ── E 语音族四条口 ──────────────────────────────────────────────────
    # 客户端＝`web/src/voice/voiceApi.ts`（形制照 `archive/archiveApi.ts`：带基址的具名
    # 构造器 ＋ `doFetch(构造器(...), { method })`＝形状 C；四条各一个请求点）。
    # 后端＝`src/server/routers/voice_isolation.py` 的装饰器：
    # voices（GET，**200 裸数组**——对位实现把云 `voices` 直接拼接）／clone（**201**）／
    # design（**201**）／isolation（**201**）。
    # ★ 挂点对照：voices＝TTS 生成卡「选择音色」浮层／isolation＝音频节点工具栏一键／
    # design＝`voice_design` 参数对应的节点卡；**clone＝对位实现的渲染端零消费者**（`API_PATHS` 表里没有它；
    # 唯一调用方＝ agent 的 MCP 工具（注册名 `voice_prepare`，agent 侧名 `hub_voice_prepare`
    # 由 hub 加前缀）；界面自建）。
    ("GET", "/api/speech/voices"),
    ("POST", "/api/speech/voice_clone"),
    ("POST", "/api/speech/voice_design"),
    ("POST", "/api/speech/voice_isolation"),
    # ── R 族「调色与水印」五条口 ─────────────────────────────────────────
    # 客户端两件（同一形状 C：带基址的具名构造器 ＋ `doFetch(构造器(...), { method })`）：
    # `web/src/luts/lutsApi.ts`（LUT 库四条）＋`web/src/canvas/watermarkApi.ts`（水印一条）。
    # 后端＝`src/server/routers/luts.py` 的装饰器：list（GET，200）／import（POST，**201**
    # ——对位实现无 `@HttpCode`，上游服务按方法给 CREATED）／content（GET，200；**找不到回 400
    # 不是 404**）／delete（DELETE，200；幂等、删内置预设 403）；
    # `src/server/routers/watermark_config.py` 的 `watermark_config_route`（**200**——
    # 对位实现显式 `@HttpCode(200)`）。
    # ★ **`/api/luts` 一个常量供两条法**：`lutsListUrl`（GET）与 `lutsDeleteUrl`（DELETE，
    # 集合前缀＋`/${encodeURIComponent(name)}`）——与 `memoryEntryPath` 供 GET／DELETE
    # 两条法同一形制（两条声明、一个常量）。
    # ★ 挂点对照：LUT 四条＝渲染端四个 hook，消费点＝媒体节点「调色」对话框的 LUT 一栏
    # （图／视频）；**「套色」不是后端口**——它在渲染端 WebGL 里跑，`lut3d` 三 bundle 零命中。
    # 水印一条＝画布右下角 chip ＋设置页「通用」的开关；**写这条口的对位调用方是桌面端
    # 主进程**，渲染端自己那份住在 electron-store。
    ("GET", "/api/luts"),
    ("POST", "/api/luts/import"),
    ("GET", "/api/luts/content"),
    ("DELETE", "/api/luts/{}"),
    ("POST", "/api/watermark/config"),
    # ── S 族「杂项」三件真用户件 ─────────────────────────────────────────
    # 客户端＝`web/src/misc/miscApi.ts`（形制照 `voice/voiceApi.ts`：带基址的具名
    # 构造器 ＋ `doFetch(构造器(...), { method: "POST" })`＝形状 C；三条各一个请求点）。
    # 后端＝`src/server/routers/misc_ops.py` 的装饰器：
    # i18n（**200**——对位实现 `@HttpCode(200)`）／heic（**201**，回 `image/jpeg` 字节；
    # 对位实现无 `@HttpCode` ⇒ 上游服务 POST 默认）／yt-dlp（**201**；失败也是 2xx 回体
    # `{ok:false,error}`——`execute` 收一切进 catch）。
    # ★ 挂点对照：语言＝渲染端设置页一节 ＋**桌面端主进程**广播 `POST /api/i18n/lang`
    # （渲染端零直调）；HEIC＝渲染端三函数 `createHeicPreviewObjectUrl{FromFile,FromUrl}`，
    # 消费点＝聊天附件；**yt-dlp＝渲染端零消费者**（`API_PATHS.webMedia` 只命中常量行）
    # ——唯一调用方＝ **MCP 工具 `web_media`**，界面自建。S 族另 6 条
    # （health_probe 4＋lease_heartbeat 2）＝机器口，不接。
    ("POST", "/api/i18n/lang"),
    ("POST", "/api/media/heic-preview"),
    ("POST", "/api/web-media/yt-dlp"),
    # ── G 族「资产面」九条口 ─────────────────────────────────────────────
    # 客户端＝`web/src/assetSurface/assetSurfaceApi.ts`（形制照 `tags/assetIndex.ts`：
    # 类 ＋ 位置式 `this.requestJson(构造器(...), { method })`＝**形状 E**；缺省方法从
    # 私有助手签名 `= { method: "GET" }` 读出）。10 处＝九条口 ＋ `GET /api/assets` 的
    # **第二个请求点**（与 `tags/assetIndex.ts` 那处共存——「两处请求点」同
    # `GET /api/canvas`／`POST /api/canvas/text-node`）。
    # 后端：`assets.py` 的 `GET_ALL_ASSETS_PATH`／`CREATE_TEXT_ASSET_PATH`（后者 **201**）；
    # `asset_surface.py` 的 `GET_ASSETS_BY_FOLDER_PATH`（**裸数组**）／
    # `UPDATE_ASSET_METADATA_PATH`；`asset_tags.py` 的 `UPDATE_ASSET_TAGS_PATH`／
    # `MERGE_CANDIDATE_PATH`（**201**）／`REMOVE_MISSING_PATH`（**201**）／
    # `LOCATE_MISSING_PATH`（**201**）；`asset_tags_batch.py` 的
    # `UPDATE_ASSET_TAGS_BATCH_PATH`；`assets_reconcile.py` 的 `RECONCILE_PATH`（**201**）。
    # 后九条是**从"前端零调用"接上的**（落差表的九条待接清单）。
    # ★ 挂点对照：缺件三件＝文件浏览器缺失行动作条（`MissingCandidateActions`，埋点
    # `missing-merge`／`missing-locate`／`missing-remove`）；`text-asset`＝画布粘贴纯文本
    # （`handleSystemTextPaste`）；`metadata` 写口＝浏览器粘贴图片那一跳；**folder／单条
    # tags／tags-batch 三条＝渲染端零消费者**（路径常量在、无人调）；**reconcile＝桌面端
    # 主进程**。宿主不在本仓的逐条落成面板各节。
    ("GET", "/api/assets"),
    ("GET", "/api/assets/{}"),
    ("POST", "/api/files/text-asset"),
    ("PATCH", "/api/assets/{}/metadata"),
    ("PATCH", "/api/assets/{}/tags"),
    ("PATCH", "/api/assets/tags/batch"),
    ("POST", "/api/assets/{}/merge-candidate"),
    ("POST", "/api/assets/{}/remove-missing"),
    ("POST", "/api/assets/{}/locate"),
    ("POST", "/api/assets/reconcile"),
    # ── D 族「媒体编辑」另 11 条口 ───────────────────────────────────────
    # 客户端＝`web/src/edit/mediaEditApi.ts`（**扩既有件**；形制与上文那三条一致：
    # 形状 B 直发点 `fetchImpl(\`${options.baseUrl}${X_API_PATH}\`, { method: "POST"`，
    # 每条一个请求点）。去背景／擦除／超分三条在上文"图片小件三条"那一段，**不与本段重复**。
    # 后端＝`src/server/routers/media_edit.py` 的路径常量与装饰器：
    # 文件三件 —— `CONCATENATE_ROUTE`（**201**）／`EMBED_AUDIO_ROUTE`（201）／
    # `EXTRACT_AUDIO_ROUTE`（201；★ **失败也是 201**＋`{ok:false,error}`——体形状、
    # 不是路由表的事）；
    # ASR 三条 —— `ASR_ROUTE`（201、回 `{ok,text,segments}`）／`ASR_MEDIAKIT_ROUTE`（201）／
    # `ASR_WHISPER_ROUTE`（201）；
    # 图片四条 —— `LIP_SYNC_ROUTE`（201）／`REDRAW_ROUTE`（201）／
    # `OUTPAINT_ROUTE`（201）／`MOVE_OBJECT_ROUTE`（201）／
    # `LAYER_DECOMPOSE_ROUTE`（201，回四键 `{ok,asset_ids,node_ids,group_id}`）。
    # ★ 挂点对照：六条住在**节点工具条**上——图片条 14 项（`IMAGE_TOOLBAR_TOOLS`）里的
    # `redraw`／`outpaint`／`layer-decompose`（移动对象由模式菜单进）与视频条 9 项里的
    # `extract-audio`／`asr`；**拼接／嵌音／唇形三条＝渲染端零消费者**（`API_PATHS` 只有
    # 常量行；拼接与 ASR 三条另有 agent 面的 MCP 工具）——界面自建（四节面板 ＋ 卡上两块）。
    ("POST", "/api/edit/concatenate-videos"),
    ("POST", "/api/edit/embed-audio"),
    ("POST", "/api/edit/extract-audio"),
    ("POST", "/api/edit/asr"),
    ("POST", "/api/edit/asr-mediakit"),
    ("POST", "/api/edit/asr-whisper"),
    ("POST", "/api/edit/lip-sync"),
    ("POST", "/api/edit/redraw"),
    ("POST", "/api/edit/outpaint"),
    ("POST", "/api/edit/move-object"),
    # ★ E96-Ⅶ-18：**本仓新增**的文字编辑口（对位实现 12 条里没有）。
    # 客户端＝`web/src/edit/mediaEditApi.ts` 的 `textEditImage`（形状 B 直发）；
    # 后端真源＝`src/server/routers/media_edit.py` 的 `TEXT_EDIT_ROUTE`（201）。
    ("POST", "/api/edit/text-edit"),
    ("POST", "/api/edit/layer-decompose"),
    # ── 视频超分两条轨（定案：双轨 双路由——API ＋ 自己的卡）────────────────
    # 客户端＝`web/src/edit/mediaEditApi.ts`（形状 B 两个直发点：`superResolution` 与
    # `videoUpscale`——**两条各一个请求点**）。
    # 后端＝`src/server/routers/media_edit.py` 的 `SUPER_RESOLUTION_ROUTE`
    # （装饰器 `super_resolution_route`，**201**）与 `VIDEO_UPSCALE_ROUTE`
    # （`video_upscale_route`，**201**）——两条都是对位实现的**真路由**。
    # ★ 挂点对照：卡 11 ＝ 视频工具条**第 1 项**那枚钮的真对位（`VIDEO_TOOLBAR_TOOLS[0]`；
    # label「H3 2K 超分」；交互型 `opens_mode`；提交点）；卡 9 在对位实现的渲染端
    # **零消费者**（`API_PATHS.superResolution` 只有常量行），本仓按定案把它接成**本地轨**
    # （FlashVSR，`comfyui-workflows/flashvsr_upscale.json`）。
    # ★ 两条的**失败面 on-band**（201 ＋ `{ok:false,…}`，与同族 8 条的 500 相反）：
    # 卡 9 两键／卡 11 四键。
    # ★ 前端那一半：`web/src/edit/mediaEditOps.ts` 的 `resolveCardVideoEdit` 出**选轨口**
    # （`route` 二值）＋ `SuperResolutionPopover.tsx` 那枚「2K」小浮层。
    ("POST", "/api/edit/super-resolution"),
    ("POST", "/api/edit/video-upscale"),
    # ★ P-94：超分只读预览（**本仓新增**，对位实现无此路由）。声明＝
    # `mediaEditApi.ts` 的 `superResolutionPreview`（形状 B 直发，GET；查询串两格）。
    ("GET", "/api/edit/super-resolution/preview"),
    # ── K 族「撤销」1 条口 ─────────────────────────────────────────────
    # 客户端＝`web/src/undo/undoApi.ts`（形状 B 直发点 `fetchImpl(\`${baseUrl}${UNDO_API_PATH}\`,
    # { method: "POST" }`——**没有体**：对位实现两处消费者都发空体）。
    # 前端两个真消费者＝`web/src/files/FilePanel.tsx`（删文件 toast 的撤销钮 ＋ 面板 Ctrl+Z）。
    # 后端＝`src/server/routers/undo.py` 的 `UNDO_PATH`（**成功 201 / 空栈 409**）＝对位实现的
    # `OPERATIONS_UNDO_PATH`。
    # ★ 契约：空栈回 409 + `{code:"UNDO_STACK_EMPTY",message:"Undo stack is empty"}`
    # （成功码配失败体是缺陷）。
    # ★ 挂点对照：`DeleteUndoToast` 的 `handleUndoClick` 与文件浏览器面板的
    # `handleUndoShortcut`——两处都是 `gatewayFetch2(OPERATIONS_UNDO_PATH, { method: "POST",
    # headers: { "Content-Type": "application/json" } })`，**无体**；两处的分支不一样
    # （toast 钮：ok/partial ⇒ 成功、expired ⇒ 静默、其余 ⇒ `fileExplorer.undoFailed`；
    # Ctrl+Z：expired ⇒ 静默、path-conflict ⇒ `fileExplorer.undoPathConflict`、partial ⇒
    # 收 toast＋刷、default ⇒ `undoFailed`）——本仓两套分支落进 `FilePanel`。
    # ★ empty-stack 走 4xx，前端在非 2xx 分支把 `message` 上屏（不再静默）。
    ("POST", "/api/operations/undo"),
    # ── R4 运行时管家：四条口 ───────────────────────────────────────────
    # 客户端＝`web/src/runtime/runtimeApi.ts`（本地 `send` 助手，形状 H）：
    # status GET ＋ install/start/stop 三条 POST（`actionInit()` 的 method 从定义读）。
    # 后端＝`server.routers.comfyui_runtime` 的四条。
    ("GET", "/api/runtime/comfyui/status"),
    ("POST", "/api/runtime/comfyui/install"),
    ("POST", "/api/runtime/comfyui/start"),
    ("POST", "/api/runtime/comfyui/stop"),
    # ── R5 模型包：三条口 ───────────────────────────────────────────────
    # 客户端＝`web/src/modelPacks/modelPackApi.ts`（本地 `send` 助手，形状 H）：
    # status GET 直写 method、install/cancel 走 `actionInit()`（method 从定义读）。
    # 后端真源＝`src/server/routers/comfyui_models.py` 的 `MODEL_STATUS_PATH` /
    # `MODEL_INSTALL_PATH` / `MODEL_CANCEL_PATH` 三条装饰器。
    ("GET", "/api/runtime/models/status"),
    ("POST", "/api/runtime/models/install"),
    ("POST", "/api/runtime/models/cancel"),
    # ★ 模型目录两条口——客户端＝`web/src/modelPacks/
    # modelDirectoryConstants.ts` 的 `MODEL_DIRECTORIES_PATH`（**一个常量供多条法**：
    # `modelDirectoryApi.ts` 的读取 GET 与 POST 请求点；与 `PROJECTS_API_PATH` 同形，
    # 按声明处收录、各记一条）；后端＝`comfyui_models.py` 的 `MODEL_DIRECTORIES_PATH`
    # 两条装饰器（`@router.get` 与 `@router.post`）。
    ("GET", "/api/runtime/models/directories"),
    ("POST", "/api/runtime/models/directories"),
    # P-435：同一 POST 口另有两个客户端请求点——`setActive` 与
    # `setActiveDefault`（单根 UI 的切换/恢复默认），按声明处各记一条。
    ("POST", "/api/runtime/models/directories"),
    ("POST", "/api/runtime/models/directories"),
    # ── 多项目／切画布：**三条** ────────────────────────────────────────
    # `web/src/projects/projectsApi.ts` 的三个请求点，**全走形状 E**
    # （`this.requestJson(路径, { method })`）。三条口**都是本仓自造**——对位实现这一层
    # 住 Electron 主进程/壳里，网关侧没有对应路由（逐条对位与差异见
    # `src/server/projects.py` 模块 docstring）。
    # 一个常量供两条法：`PROJECTS_API_PATH` 在列表（GET）与建项目（POST，**201**）
    # 各落一处 ⇒ 本段声明 ＋3、常量只 ＋2。
    ("GET", "/api/projects"),
    ("POST", "/api/projects"),
    ("POST", "/api/projects/switch"),
    # ── 诊断包前端按钮：一条口 ──────────────────────────────────────────
    # `web/src/api/diagnosticsApi.ts` 的 `DIAGNOSTICS_BUNDLE_PATH`（形状 B：直发
    # `fetch(${baseUrl}${PATH}, { method: "POST" })`）。后端真源＝
    # `src/server/routers/diagnostics.py` 的 `create_diagnostics_bundle`
    # （同文件 `DIAGNOSTICS_BUNDLE_PATH` 与前端这条常量同值）。
    ("POST", "/api/diagnostics/bundle"),
    # ── R3 环境自检：一条口 ─────────────────────────────────────────────
    # 声明＝`web/src/environment/environmentApi.ts` 的 `ENVIRONMENT_API_PATH`
    # （形状 B：GET 直发，带 AbortSignal、无 body）。
    ("GET", "/api/environment"),
)


def _all_claims() -> list[Claim]:
    sources = _frontend_sources()
    table, functions = _build_tables(sources)
    claims = _frontend_claims()
    claims.extend(_browser_url_claims(sources, table, functions))
    return claims


# ════════════════════════════════════════════════════════════════════
# 7. 用例
# ════════════════════════════════════════════════════════════════════


def test_摊平函数真的递归进了_include_router() -> None:
    """★ 守卫：摊平**没**漏掉 router 里的路由。

    Why 单列一条：本仓 `include_router` 不摊平子路由（见 `_flatten` 的 Why）。只读顶层
    的话"后端表"会退化成**只有 `app.py` 里那几条**，于是下面"每一条前端声明都在表里"
    会对**大部分**声明判红（噪声），或者更糟——如果哪天改成"找不到就跳过"，绳就断了。
    这里拿一条**确定住在 router 里**的路由当探针（`media_files.py` 的
    `GET /files/{requested_path:path}`，`src/server/routers/media_files.py`）。
    """
    operations = _backend_operations()
    router_owned = {(method, _normalize("/files/{requested_path:path}")) for method in ("GET", "HEAD")}
    assert operations & router_owned, (
        "摊平没有递归进 `include_router` —— 后端表退化成顶层那几条，"
        f"表里 {len(operations)} 条却连 router 里的探针都没有"
    )
    assert ("GET", _normalize("/api/canvas")) in operations  # 顶层那条也在（两边都要有）


def test_后端表非空且不含框架自带的_openapi() -> None:
    """框架路由（`/openapi.json`）不进表——它是 FastAPI 的，不是本仓声明的。"""
    operations = _backend_operations()
    assert len(operations) > 50, f"后端表只剩 {len(operations)} 条，摊平多半坏了"
    assert not any(path == "/openapi.json" for _, path in operations)


@pytest.mark.parametrize(
    "claim",
    _all_claims(),
    ids=lambda claim: f"{claim.method}-{claim.path}-{Path(claim.source).name}-{claim.line}",
)
def test_前端每一条路由声明都落在真后端路由表里(claim: Claim) -> None:
    """★ **这条就是绳子**：后端路由改名字 ⇒ 本用例红；前端常量改值 ⇒ 本用例红。

    判据用的是**引用出来的** `(方法, 路径)` —— 不是"某个串在源码里出现过"。
    所以注释里提一句某路由**不会**让它变绿（那是 #82 栽过的坑）。
    """
    operations = _backend_operations()
    assert claim.key in operations, (
        f"{claim.source}:{claim.line} 声明 {claim.method} {claim.path}，"
        f"后端路由表里没有这一条。\n  原句：{claim.evidence}\n"
        f"  （前端与后端的路径参数已归一成 `{_PARAM}`）"
    )


def test_前端声明的账本一字不差() -> None:
    """★ 反漂：抽取器抽到的集合必须**恰好**等于账本 —— 少一条也会红。

    Why 必须有这条：抽取器是靠"请求形状"认声明的，重构改了形状它就可能**静默少收**。
    少收一条 = 那段契约从此没绳子，而上面那条 parametrize 会**全绿**（它只对收到的东西
    做判断）。所以这里比对的是**集合本身**。
    ★ 比的是**多重集**（按声明处计数），不是去重后的路由集：同一 `(方法, 路径)` 被两个
    客户端各声明一次就是两条，账本也收录两条。去重会让"某处请求点被重构掉"变成静默绿
    （少一处 = 少一根绳子），而多重集能咬住。
    """
    actual = sorted(claim.key for claim in _all_claims())
    assert actual == sorted(_EXPECTED_CLAIMS), (
        "前端声明的路由账本对不上。\n"
        f"  抽到但账本没有：{sorted(set(actual) - set(_EXPECTED_CLAIMS))}\n"
        f"  账本有但没抽到：{sorted(set(_EXPECTED_CLAIMS) - set(actual))}\n"
        "（抽到的是前端**真的**在打的；差集要么是真改动、要么是抽取器看不懂了某段代码）"
    )
    assert len(actual) == len(_EXPECTED_CLAIMS), f"条数对不上：抽到 {len(actual)}，账本 {len(_EXPECTED_CLAIMS)}"


def test_每个路径常量要么被引用_要么登记豁免() -> None:
    """★ 反漂（另一头）：`/` 开头的导出常量**一个都不许漏**。

    Why：新加一个 `export const X = "/api/canvas/whatever"` 而它落在抽取器不认识的形状上
    ⇒ 抽取器收不到 ⇒ 上面两条用例全绿，而这段契约没有绳子。**这条把缺口变成红灯。**
    """
    declared = _declared_path_constants()
    referenced = {symbol for claim in _all_claims() for symbol in claim.symbols}
    unaccounted = {
        name: value
        for name, value in declared.items()
        if name not in referenced and name not in _EXEMPT_PATH_CONSTANTS
    }
    assert not unaccounted, (
        f"这些 `/` 开头的导出常量既没被任何请求点引用、也没登记豁免：{unaccounted}\n"
        "要么给它接上请求点（进绳），要么在 `_EXEMPT_PATH_CONSTANTS` 里写明为什么它不是路由。"
    )
    # 豁免表不许腐烂：表里的每一条都必须是**真的还存在**的常量。
    stale = sorted(set(_EXEMPT_PATH_CONSTANTS) - set(declared))
    assert not stale, f"豁免表里这些常量已经不存在了，删掉它们：{stale}"


def _vite_proxy_blocks(vite_source: str) -> list[tuple[str, str]]:
    """按 `server:`／`preview:` 切两段，各取从 `proxy: {` 起的子串（键集只在这两块里数）。

    ★ 旧判据把整份 vite 源码当一处数键、且正则只收 `/` 开头的键——
    `^/ws`（WS 代理，vite 的正则键形态）**整个漏收**，删掉它两块也照样全绿。
    现按块取，键集多一个少一个都红。
    """
    parts = re.split(r"\n    preview:", vite_source)
    assert len(parts) == 2, "vite.config.ts 里找不到独立的 preview 段（server／preview 应各一段）"
    blocks: list[tuple[str, str]] = []
    for label, part in zip(("server", "preview"), parts):
        proxy_at = part.find("proxy: {")
        assert proxy_at >= 0, f"vite.config.ts 的 {label} 段没有 proxy 块"
        blocks.append((label, part[proxy_at:]))
    return blocks


def test_代理前缀与_vite_配置是同一个值() -> None:
    """`GATEWAY_PROXY_PATH` 被豁免的**代价说明**：它换来的是另一条更硬的绳。

    它是"前端把请求打到网关"的那一跳——vite 的 proxy key **与它不等** 的话，
    `${GATEWAY_BASE_URL}${CANVAS_API_PATH}` 整条链在 dev/preview 下**根本不落到本后端**，
    那么上面"路径对得上"全是纸上成立。所以这一条把两处对起来。
    """
    declared = _declared_path_constants()
    assert "GATEWAY_PROXY_PATH" in declared, "GATEWAY_PROXY_PATH 不在路径常量清单里"
    assert "CANVAS_SOCKET_PATH" in declared, "CANVAS_SOCKET_PATH 不在路径常量清单里"
    proxy_path = declared["GATEWAY_PROXY_PATH"][0]
    socket_path = declared["CANVAS_SOCKET_PATH"][0]

    vite_source = _strip_comments(_VITE_CONFIG.read_text(encoding="utf-8"))
    # ⚠️【判据本身立错了，不是"正则漏了"】旧判据 `all(key == proxy_path)`
    # 只能容下"所有键都等于同一前缀"——而 `^/ws`（WS 代理）**本来就不等于** `/canvas-api`；
    # 且旧正则 `"/[^"]*"` 把以 `^` 开头的键整个漏收 ⇒ **删掉 `^/ws` 两块，旧闸仍全绿**。
    # 现改成**逐块键集**判据：
    # 每块（server／preview）键集必须**恰好等于** {`/canvas-api`, `^` + `CANVAS_SOCKET_PATH`}，
    # 多一个少一个都红；`^/ws` 那条还要单独断 `ws: true`（键收了但不转升级请求＝代理照样不通，
    # 而键集断言此时是全绿的）。
    for label, block in _vite_proxy_blocks(vite_source):
        keys = set(re.findall(r"\"(?P<key>[^\"]+)\"\s*:\s*\{", block))
        expected_keys = {proxy_path, "^" + socket_path}
        assert keys == expected_keys, (
            f"vite.config.ts 的 {label}.proxy 键集是 {sorted(keys)}，期望 {sorted(expected_keys)}"
            f"（`{proxy_path}` 与 `^{socket_path}`）——多一个少一个都红"
        )
        socket_entry = re.search(r"\"\^(?P<path>[^\"]+)\"\s*:\s*\{(?P<body>[^}]*)\}", block)
        assert socket_entry is not None and socket_entry.group("path") == socket_path, (
            f"{label}.proxy 里没有 `^{socket_path}` 这一条——dev/preview 下页面的同源 WS 会落空"
        )
        assert re.search(r"\bws:\s*true\b", socket_entry.group("body")), (
            f"{label}.proxy 的 `^{socket_path}` 没开 `ws: true`——键收了、升级请求不转，"
            "代理照样不通（键集断言此时是全绿的，这一格必须单独断）"
        )
    # 光有 key 还不够：**剥不掉前缀**的话后端收到的是 `/canvas-api/api/canvas`，
    # 一条路由都匹配不上（而"key 对得上"会让人以为这里没问题）。所以按字符比 rewrite。
    rewrite = re.search(r"rewrite:\s*\([^)]*\)\s*=>\s*(?P<body>[^\n]+)", vite_source)
    assert rewrite is not None, (
        f"vite.config.ts 的 proxy 里没有 rewrite —— {proxy_path!r} 前缀不会被剥掉，"
        "后端收到的是带前缀的路径，一条都匹配不上"
    )
    body = rewrite.group("body").rstrip().rstrip(",")
    # 正则字面量里的转义反斜杠（`/^\/canvas-api/` 那个 `\`）先去掉，再按"剥成空"按字符比。
    normalized = re.sub(r"\s+", "", body.replace("\\", ""))
    assert normalized == f'path.replace(/^{proxy_path}/,"")', (
        f"rewrite 不是把 {proxy_path!r} 剥成空那一条：{body.strip()!r}"
    )


def test_浏览器取用型_URL_构造器真的被引用() -> None:
    r"""★ **逐个**名单里的名字都要有**声明处之外**的调用点 —— 不是"有一个名字被引用就算过"。

    **Why 改成逐名**：原判据把 `mediaFileUrl` 硬编码在用例体里——`_BROWSER_URL_BUILDERS`
    的名字增多之后，新加入的名字**零覆盖**：往 `assetCenterApi.ts` 塞一颗"真函数、零调用点"的
    **死构造器**（返回一条真实存在的后端路由）＋roster ＋账本各加一条 ⇒ 契约全绿，
    即**一条空转声明可以全绿进绳**（而"幽灵名"—— roster 里写了但源码里没有这个函数——
    在收集期就炸 `ContractExtractionError`，那一半恰放不过；两半合起来才是这条绳的真实覆盖面）。
    逐名之后，"死声明"这一格当场红。

    **Why 判据是"声明处之外"、不是"声明文件之外"**：`mediaFileUrl` 的调用点在别的文件里，
    但 `assetCenterEntityExportPath` / `assetCenterEntitiesExportPath` 的**唯一符号消费点住在
    同一个文件的客户端方法里**（`assetCenterApi.ts` 的 `exportEntityUrl` / `exportEntitiesBatchUrl`）
    —— 照 `mediaFileUrl` 的旧形状（"除声明文件外"）套，这两条**真名**会当场红。判据要的是
    "**它不只是声明了自己**"，不是"跨文件"：所以逐名数 `NAME(` 的出现次数，减掉
    `function NAME(` 的声明次数，`> 0` 才算被引用。
    """
    sources = {
        relative: _strip_comments(text)
        for relative, text in sorted(_frontend_sources().items())
    }
    unaccounted: dict[str, str] = {}
    for name in _BROWSER_URL_BUILDERS:
        call_site = re.compile(rf"\b{re.escape(name)}\s*\(")
        declaration = re.compile(rf"function\s+{re.escape(name)}\s*\(")
        call_sites = [
            relative
            for relative, text in sources.items()
            if len(call_site.findall(text)) > len(declaration.findall(text))
        ]
        if not call_sites:
            unaccounted[name] = "零调用点（源码里只有它自己的声明）"
    assert not unaccounted, (
        f"这些浏览器取用型构造器没有任何调用点，声明是空转的：{unaccounted}\n"
        "要么给它接上调用点，要么从 `_BROWSER_URL_BUILDERS` 里删掉（连带删账本那条）。"
    )
    # ★ 覆盖面与**不**覆盖面（#26）：本条管的是"这个构造器除了声明自己，源码里还有没有第二个出现点"；
    # 它**不**保证那个出现点真的是调用——字符串/模板/类型位里提一句 `NAME(` 同样算数（本仓是文本级
    # 抽取，比这更硬要上 AST）。它也不管"调用点是否可达"（死分支里的调用照样算）。


# ── 抽取器自身的守卫（"不算裸子串"这条规矩的回归防线）──────────────────


def test_注释里的路由形状不算引用() -> None:
    """★ #82 的回归防线：**提一句名字不算用了它**。

    合成一段源码，把一条**后端不存在**的路由写成三种"看起来像引用"的注释形态，
    断言抽取器**一条都不收**。这条红了就说明剥注释那一步坏了，
    而坏了的表现是"注释里提了一句 → 绳子上多一条假声明"，比漏收更难发现。
    """
    synthetic = (
        "// const A = `${base}/api/canvas/ghost-a`;\n"
        "/* fetchImpl(`${base}/api/canvas/ghost-b`, { method: \"POST\" }); */\n"
        "/** 形状 A 描述表：{ method: \"DELETE\", path: ghostCApiPath } —— 只是文档 */\n"
        "export const REAL = \"/api/canvas\";\n"
    )
    stripped = _strip_comments(synthetic)
    table, functions = _extract_symbol_table(stripped)
    claims = _claims_in_file(
        "synthetic.ts", stripped, table, functions, _extract_method_table(stripped)
    )
    assert claims == [], f"注释里的路由形状被当成了引用：{claims}"
    assert table == {"REAL": "/api/canvas"}, f"注释里的常量声明被收了：{table}"


def test_形状C_方法常量_只跳过形参构造器() -> None:
    """skip 分界：形状 C 里"方法写成常量"的匹配，只有构造器**是所在函数的
    形参**时才跳过（助手内部转发，如 `fetchImpl(buildUrl(), { method: HTTP_POST })`）；
    未知构造器必须炸——静默跳过会把一条真声明悄悄丢掉。"""
    ok_source = (
        'const HTTP_POST = "POST";\n'
        "function helper(buildUrl: () => string): Promise<Response> {\n"
        "  return fetchImpl(buildUrl(), { method: HTTP_POST });\n"
        "}\n"
    )
    stripped = _strip_comments(ok_source)
    table, functions = _extract_symbol_table(stripped)
    claims = _claims_in_file(
        "synthetic.ts", stripped, table, functions, _extract_method_table(stripped)
    )
    assert claims == [], f"形参构造器被当成了请求点：{claims}"

    bad_source = (
        'const HTTP_POST = "POST";\n'
        "function helper(): Promise<Response> {\n"
        "  return fetchImpl(unknownUrl(), { method: HTTP_POST });\n"
        "}\n"
    )
    stripped = _strip_comments(bad_source)
    table, functions = _extract_symbol_table(stripped)
    with pytest.raises(ContractExtractionError, match="unknownUrl"):
        _claims_in_file(
            "synthetic.ts", stripped, table, functions, _extract_method_table(stripped)
        )

    # 箭头函数：形参算数（表达式体也要认）；无该形参 ⇒ 炸。
    arrow_ok = (
        'const HTTP_POST = "POST";\n'
        "const forward = (buildUrl: () => string) => fetchImpl(buildUrl(), { method: HTTP_POST });\n"
    )
    stripped = _strip_comments(arrow_ok)
    table, functions = _extract_symbol_table(stripped)
    claims = _claims_in_file(
        "synthetic.ts", stripped, table, functions, _extract_method_table(stripped)
    )
    assert claims == [], f"箭头函数形参构造器被当成了请求点：{claims}"

    arrow_bad = (
        'const HTTP_POST = "POST";\n'
        "const forward = () => fetchImpl(unknownUrl(), { method: HTTP_POST });\n"
    )
    stripped = _strip_comments(arrow_bad)
    table, functions = _extract_symbol_table(stripped)
    with pytest.raises(ContractExtractionError, match="unknownUrl"):
        _claims_in_file(
            "synthetic.ts", stripped, table, functions, _extract_method_table(stripped)
        )

    # 闭包：只有**最内层**函数的形参算数——外层的 buildUrl 不豁免内层。
    nested_bad = (
        'const HTTP_POST = "POST";\n'
        "function outer(buildUrl: () => string) {\n"
        "  function inner() {\n"
        "    return fetchImpl(buildUrl(), { method: HTTP_POST });\n"
        "  }\n"
        "  return inner;\n"
        "}\n"
    )
    stripped = _strip_comments(nested_bad)
    table, functions = _extract_symbol_table(stripped)
    with pytest.raises(ContractExtractionError, match="buildUrl"):
        _claims_in_file(
            "synthetic.ts", stripped, table, functions, _extract_method_table(stripped)
        )


def test_形状C_形参判据_类型注解与默认值不算形参() -> None:
    """两条反例：类型注解名（`URL`）与默认值引用（`buildUrl`）都不是形参，
    未知构造器必须炸、且报文点名该标识符——不许被裸标识符 findall 静默豁免。"""
    annotation_case = (
        'const HTTP_POST = "POST";\n'
        "function h(u: URL): Promise<Response> {\n"
        "  return fetchImpl(URL(), { method: HTTP_POST });\n"
        "}\n"
    )
    stripped = _strip_comments(annotation_case)
    table, functions = _extract_symbol_table(stripped)
    with pytest.raises(ContractExtractionError, match="URL"):
        _claims_in_file(
            "synthetic.ts", stripped, table, functions, _extract_method_table(stripped)
        )

    default_case = (
        'const HTTP_POST = "POST";\n'
        "function h(x = buildUrl): Promise<Response> {\n"
        "  return fetchImpl(buildUrl(), { method: HTTP_POST });\n"
        "}\n"
    )
    stripped = _strip_comments(default_case)
    table, functions = _extract_symbol_table(stripped)
    with pytest.raises(ContractExtractionError, match="buildUrl"):
        _claims_in_file(
            "synthetic.ts", stripped, table, functions, _extract_method_table(stripped)
        )


def test_剥注释不吃掉_url_里的双斜杠() -> None:
    """朴素 `re.sub("//.*")` 会把 `"http://x"` 咬成 `"http:`，后面全错位。

    本包前端源码里真有这个串（`canvas/constants.ts` 的 `DEFAULT_GATEWAY_URL`），
    所以这不是假设的边界。
    """
    source = 'export const DEFAULT_GATEWAY_URL = "http://127.0.0.1:8001";\n'
    stripped = _strip_comments(source)
    assert '"http://127.0.0.1:8001"' in stripped
    table, _ = _extract_symbol_table(stripped)
    assert table == {"DEFAULT_GATEWAY_URL": "http://127.0.0.1:8001"}


def test_同名符号不同值会当场炸() -> None:
    """全局符号表是"同名即同物"的假设。**假设破了必须炸**，不能悄悄取后一个。

    本仓已经有一对真有重名的：`TEXT_NODE_API_PATH` 在 `canvas/constants.ts` 与
    `editor/constants.ts` 各声明一次——**两个值相同**（都是 `/api/canvas/text-node`），
    所以表是安全的。这条用例钉的是"哪天它们不等了会发生什么"。
    """
    with pytest.raises(ContractExtractionError, match="不同的值"):
        _build_tables(
            {
                "a.ts": 'export const SAME = "/api/one";\n',
                "b.ts": 'export const SAME = "/api/two";\n',
            }
        )


def test_路径参数在两侧归一成同一形状() -> None:
    """归一化的**代价说明**：两边都当"一个参数段"，字面段（`order`）**不会**被误当参数。"""
    assert _normalize("/api/canvas/tags/{tag_id}") == "/api/canvas/tags/{}"
    assert _normalize("/api/canvas/tags/order") == "/api/canvas/tags/order"
    assert _normalize("/files/{requested_path:path}") == "/files/{}"
    assert _normalize("/api/canvas/tags/{}") == "/api/canvas/tags/{}"


# ── 运行时管家 ──────────────────────────────────────────────────────────
#
# 运行时四条；前端 `web/src/runtime/runtimeConstants.ts` 必须先声明同样的字面值。
# 这是**契约层先红**：产品路由与前端常量都未落地时，本用例在两侧都断。
_RUNTIME_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/runtime/comfyui/status"),
    ("POST", "/api/runtime/comfyui/install"),
    ("POST", "/api/runtime/comfyui/start"),
    ("POST", "/api/runtime/comfyui/stop"),
)


def test_运行时四条前后端都声明且后端真挂() -> None:
    operations = _backend_operations()
    missing_backend = [op for op in _RUNTIME_OPERATIONS if op not in operations]
    assert not missing_backend, f"后端路由表缺运行时四条：{missing_backend}"

    sources = _frontend_sources()
    frontend_text = "\n".join(sources.values())
    missing_frontend = [path for _, path in _RUNTIME_OPERATIONS if path not in frontend_text]
    assert not missing_frontend, (
        "前端源码没有声明这些运行时路径（应在 web/src/runtime/runtimeConstants.ts）："
        f"{missing_frontend}"
    )


# ── 参考文本桶的跨侧键名 ────────────────────────────────────────────────
#
# 这一格是"接线了、没通电"的高发点：前端 `references.textPaths`（camelCase，内部
# 参数名）必须落成**线协议**的 `text_paths`（蛇形），后端 DTO 白名单也必须认同一个
# 拼写。任何一侧单独改名，前端会静默剥键（`pickWireBody`）或后端 400
# `property text_paths should not exist`——两种都不在用户视野里。
#
# 判据按**两侧各自的真源**取，不手抄值：
# - 后端＝`server.routers.generation` 的两张 DTO 字段表（装饰器次序即真值）；
# - 前端＝`generationApi.ts` 的 `WIRE_ALLOWED_KEYS`（白名单）与
#   `cardGeneration.ts` 的提交体落点（`body.text_paths`）。
_REFERENCE_TEXT_WIRE_KEY = "text_paths"


def test_参考文本键_前后端同一个拼写() -> None:
    from server.routers.generation import IMAGE_FIELD_CHECKS, VIDEO_FIELD_CHECKS

    backend_keys = {name for name, _kind in (*IMAGE_FIELD_CHECKS, *VIDEO_FIELD_CHECKS)}
    assert _REFERENCE_TEXT_WIRE_KEY in backend_keys, (
        "后端图片/视频 DTO 字段表不再认 "
        f"{_REFERENCE_TEXT_WIRE_KEY!r}：{sorted(backend_keys)}"
    )

    sources = _frontend_sources()
    api_source = _strip_comments(sources["web/src/generation/generationApi.ts"])
    match = re.search(
        r"const WIRE_ALLOWED_KEYS = \[(.*?)\] as const;",
        api_source,
        re.DOTALL,
    )
    assert match is not None, "generationApi.ts 的 WIRE_ALLOWED_KEYS 形状变了，契约对表失去锚点"
    frontend_wire_keys = set(re.findall(r'"([^"]+)"', match.group(1)))
    assert _REFERENCE_TEXT_WIRE_KEY in frontend_wire_keys, (
        "前端 `pickWireBody` 白名单不再放行 "
        f"{_REFERENCE_TEXT_WIRE_KEY!r}（会被静默剥掉）：{sorted(frontend_wire_keys)}"
    )

    card_generation = _strip_comments(sources["web/src/generation/cardGeneration.ts"])
    assert f"body.{_REFERENCE_TEXT_WIRE_KEY}" in card_generation, (
        "cardGeneration.ts 的提交体不再写 "
        f"body.{_REFERENCE_TEXT_WIRE_KEY}——内部 camelCase 与线协议蛇形之间那一跳断了"
    )

    # 线协议只认蛇形：白名单里混进 camelCase 就是两侧各说各话。
    assert "textPaths" not in frontend_wire_keys
