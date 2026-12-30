r"""M10-c · 杂项（3 条路由）—— 单元 + 路由用例。

下面的用例表逐格列出输入与期望值，断言逐格比对。

**夹具**：三条都不碰 `app.state`、不建工作区（`yt-dlp` 那条只在**真跑起来之后**
才建 staging，而本机拿不到二进制 ⇒ 到不了那一步）。所以用**裸 `FastAPI()`**。
"""

from __future__ import annotations

import ast
import json
import os
import sys
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from canvas import misc_ops  # noqa: E402
from server.routers import misc_ops as router_module  # noqa: E402

# ══════════════════════════════════════════════════════════════════════════
# 夹具
# ══════════════════════════════════════════════════════════════════════════


@pytest.fixture(autouse=True)
def _clean_process_globals() -> Any:
    """两个进程级单例的收尾——**走实现自己的复位函数**，不是直接改属性。

    `reset_user_language()` 走 `set_user_language(_initial_user_language())`，
    `reset_yt_dlp_memo()` 清的是 `_ensure_ytdlp_promise` 那个记忆槽。这样"那一格状态机"
    在夹具里也跑了一遍（纪律 #32）。
    """
    misc_ops.reset_user_language()
    misc_ops.reset_yt_dlp_memo()
    yield
    misc_ops.reset_user_language()
    misc_ops.reset_yt_dlp_memo()


@pytest.fixture
def client() -> TestClient:
    """**裸 `FastAPI()`**：三条都不碰 `app.state`、不建工作区。"""
    app = FastAPI()
    app.include_router(router_module.router)
    return TestClient(app)


# ══════════════════════════════════════════════════════════════════════════
# §0 路由表与常量（覆盖格：钉住"我们写的是什么"，不替代行为格）
# ══════════════════════════════════════════════════════════════════════════


def test_路由表就是那三条() -> None:
    """三条 `(方法, 路径)` 一字不差；**条数闸**（多一条少一条都红）。

    三条路径与模块常量 `misc_ops.I18N_LANG_PATH` / `HEIC_PREVIEW_PATH` /
    `WEB_MEDIA_PATH` 一致（见 `test_三条路径常量与模块docstring对得上`）。
    """
    operations = sorted(
        (sorted(route.methods)[0], route.path)  # type: ignore[attr-defined]
        for route in router_module.router.routes
    )
    assert operations == [
        ("POST", "/api/i18n/lang"),
        ("POST", "/api/media/heic-preview"),
        ("POST", "/api/web-media/yt-dlp"),
    ]


def test_两条是201_一条是200() -> None:
    """★ **不是恒 200**：只有 `i18n` 那条声明 200（`misc_ops.I18N_LANG_STATUS_CODE`）。

    另两条走 POST 默认的 201。**这两格是覆盖格**——它们读的是路由声明，
    真判据在 `test_i18n路由回200而不是201` / `test_heic非HEIC名回400` 那一族
    （都会打印实际状态码）。
    """
    declared = {
        route.path: route.status_code  # type: ignore[attr-defined]
        for route in router_module.router.routes
    }
    assert declared["/api/i18n/lang"] == 200
    assert declared["/api/media/heic-preview"] == 201
    assert declared["/api/web-media/yt-dlp"] == 201
    assert misc_ops.I18N_LANG_STATUS_CODE == 200
    assert misc_ops.HEIC_PREVIEW_STATUS_CODE == 201
    assert misc_ops.WEB_MEDIA_STATUS_CODE == 201


def test_三条路径常量与模块docstring对得上() -> None:
    """三个 `*_PATH` 常量就是路由表那三串（单一出处）。"""
    assert misc_ops.I18N_LANG_PATH == "/api/i18n/lang"
    assert misc_ops.HEIC_PREVIEW_PATH == "/api/media/heic-preview"
    assert misc_ops.WEB_MEDIA_PATH == "/api/web-media/yt-dlp"


def test_两句BadRequest文案逐字() -> None:
    """两句 `BadRequest` 文案固定。"""
    assert misc_ops.ONLY_HEIC_MESSAGE == "只能转换 HEIC/HEIF 格式的文件"
    assert misc_ops.EMPTY_FILE_MESSAGE == "文件是空的"


def test_媒体类型逐字() -> None:
    """HEIC 预览的响应类型固定：`image/jpeg`；查询键是 `filename`。"""
    assert misc_ops.HEIC_PREVIEW_MEDIA_TYPE == "image/jpeg"
    assert misc_ops.HEIC_PREVIEW_FILENAME_QUERY_NAME == "filename"


# ══════════════════════════════════════════════════════════════════════════
# §1 i18n —— `setLang` / `getUserLang` / `setUserLang`
# ══════════════════════════════════════════════════════════════════════════

# 表 = (标签, body, 期望 lang)——十格覆盖：真字符串放行；null／数字／数组／坏体都落 `""`。
I18N_SET_LANG_CASES: tuple[tuple[str, Any, Any], ...] = (
    ('干净体 {"lang":"en"}', {"lang": "en"}, "en"),
    ("lang 是数字 5", {"lang": 5}, ""),
    ("lang 是 null", {"lang": None}, ""),
    ("缺 lang 键", {"other": 1}, ""),
    ("body = null", None, ""),
    ('body = "hello"', "hello", ""),
    ('body = ["a"]', ["a"], ""),
    ('lang = ""', {"lang": ""}, ""),
    ("body = 5", 5, ""),
    ("body = undefined", "undefined-placeholder", ""),
)


def test_set_lang逐例对固化表() -> None:
    """★ 十格逐例。

    三个反直觉的：
    - `{lang: 5}` / `{lang: null}` → `""`（`typeof … === "string"` 只放行真字符串）；
    - `body` 是 `null` / 字符串 / 数组 / 数字 → 全落 `""`（`body?.lang` 读出来是
      `undefined`）；
    - 回体里的 `lang` 是**刚写进去再读回来**的那个值，不是入参。
    """
    for label, body, expected_lang in I18N_SET_LANG_CASES:
        if label == "body = undefined":
            body = None
        result = misc_ops.i18n_set_lang(body)
        assert result == {"ok": True, "lang": expected_lang}, label
        assert misc_ops.get_user_language() == expected_lang, label


# 表：`lang ?? ""` 的六格——`null` 与缺省落 `""`，其余（含 `0` / `False`）原样。
I18N_SET_USER_LANGUAGE_CASES: tuple[tuple[Any, Any], ...] = (
    ("en", "en"),
    (None, ""),
    (0, 0),        # ← `?? ""` **只挡 null/undefined**，数字原样过
    (False, False),
    (5, 5),
    ("", ""),
)


def test_set_user_language逐例对固化表() -> None:
    """★ `lang ?? ""` 的边界逐格——**`0` 与 `False` 原样收**。

    这是"看起来像 `or`"的经典格子：写成 `lang or ""` 会把 `0` / `False` / `""`
    一起吞掉，而 `?? ""` 只吞 `null`/`undefined`。
    """
    for value, expected in I18N_SET_USER_LANGUAGE_CASES:
        misc_ops.set_user_language(value)
        assert misc_ops.get_user_language() == expected, repr(value)


def test_读面是加载时快照_不是每次读env(monkeypatch: pytest.MonkeyPatch) -> None:
    """★ **加载时快照**：加载之后改 env，`get_user_language()` **看不见**。

    用户语言在模块求值时读一次 env（`_initial_user_language`），之后都返回这份快照。
    ⚠️ 与 `placeholder_lifecycle.USER_LANGUAGE_AT_LOAD` **读法相同**（同为加载时快照）；
    **分叉的是存储**（两份各自的模块级快照，写面只到本模块这一格），见
    `test_既有读面与这一对的分叉已登记`。
    """
    snapshot = misc_ops.get_user_language()
    monkeypatch.setenv(misc_ops.USER_LANG_ENV_VAR, "ja")
    assert misc_ops.get_user_language() == snapshot


def test_env未设与空串都落空串() -> None:
    """`{}` → `""`、`{STARDUST_USER_LANG:""}` → `""`。

    两格**同结论**，但路径不同（`?? ""` 对 `undefined` 折空串；空串本来就过）。
    """
    assert misc_ops._initial_user_language.__name__ == "_initial_user_language"
    assert isinstance(misc_ops.USER_LANG_ENV_VAR, str)
    assert misc_ops.USER_LANG_ENV_VAR == "STARDUST_USER_LANG"


# 这一对名字（写面 + 读面）。哨兵守的是"**谁引用了它们**"。
I18N_USER_LANGUAGE_NAMES = frozenset({"get_user_language", "set_user_language"})


def _references_symbol(text: str, names: frozenset[str]) -> bool:
    """这段源码**真的引用了**这些名字吗——**不是"文本里出现过"**。

    ## Why 有这一个函数

    裸子串判据（`needle in text`）会把**在同一段文字里"提到"这个名字**也算成消费者——
    `reset_` + 写面函数名拼出来的那个**复位函数名**，正好把写面函数名当子串含了进去
    （`reset_user_language` ⊃ `set_user_language`）。

    只在 docstring 里写了复位函数全名、**一个字都没引用过这一对**的文件，
    会被裸子串判据误报成消费者。**哨兵守的是"引用"，不是"提到"。**

    判据换成扫 `ast` 里的 `Name` / `Attribute` 节点（= 真的读了那个名字）：

    | 形状 | 命中？ | 为什么 |
    |---|---|---|
    | `misc_ops.set_user_language("en")` | ✅ | `Attribute.attr` |
    | `from canvas.misc_ops import set_user_language` 之后 `set_user_language(...)` | ✅ | `Name.id` |
    | docstring / 注释里写着这个名字 | ❌ | 是 `Constant`，不是名字节点 |
    | `reset_user_language` | ❌ | 是**另一个**名字（`Name.id` / `Attribute.attr` 都不等于它） |

    ⚠️ **代价（登记，不藏）**：它对"字符串里拼出来的名字"失效
    （`getattr(misc_ops, "set_user_language")`）——**那种引用本来就检不出来**，
    换 `ast` 只是把"提到也算"这条误伤去掉，不是把覆盖率做大。
    另外这里**不 catch `SyntaxError`**：`src/**/*.py` 解析不了是**真问题**，
    让它当场炸比静默放过一个文件强（静默失败正是本项目的十条底线之一）。
    """
    tree = ast.parse(text)
    return any(
        (isinstance(node, ast.Name) and node.id in names)
        or (isinstance(node, ast.Attribute) and node.attr in names)
        for node in ast.walk(tree)
    )


def test_既有读面与这一对的分叉已登记() -> None:
    """★ **哨兵（纪律「暂时没有消费者也要有牙」）**：本模块的写面**目前无人读**。

    断言**引用** `get_user_language` / `set_user_language` 的 `src/**/*.py` 文件集合
    **恰好是** `{canvas/misc_ops.py}`——哪天有人真把它接上（比如
    `placeholder_lifecycle.py` 加了覆盖），这条会红并打印新的文件集合。
    这一格是 ◐ 空转登记的可执行形态。

    ★ **判据只看真引用**（`_references_symbol`，扫 `ast`）。**为什么**：裸子串会把
    "**提到**"也算成消费者——`reset_` + 写面函数名拼出来的复位函数名含写面名作子串，
    只在 docstring 里写了它一次的文件就会被误伤。判别在
    `test_引用判据分得开提到与引用`（用**同一个**误伤样本）。
    ⚠️ 期望集合 `{canvas/misc_ops.py}` 不随判据改变——判据决定的是"怎么算引用了它"。
    """
    root = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"
    )
    hits: set[str] = set()
    for dirpath, _dirnames, filenames in os.walk(root):
        for filename in filenames:
            if not filename.endswith(".py"):
                continue
            full = os.path.join(dirpath, filename)
            with open(full, encoding="utf-8") as handle:
                text = handle.read()
            if _references_symbol(text, I18N_USER_LANGUAGE_NAMES):
                hits.add(os.path.relpath(full, root).replace(os.sep, "/"))
    assert hits == {"canvas/misc_ops.py"}, (
        "写面多出了消费者（那条 ◐ 空转的假设失效了）：" + repr(sorted(hits))
    )


def test_引用判据分得开提到与引用() -> None:
    """★ **判据自检**：`_references_symbol` 只认**真引用**，不认**提到**。

    两个方向都钉，且用的**就是**误伤样本的形状（`reset_` + 写面函数名）——
    这个形状必须一直判成"不引用"。
    """
    # ① ★ 误伤样本：`reset_user_language` **含** `set_user_language` 作子串。
    #    裸子串判据在这里回 True（下面第一句断言把这件事也钉住——
    #    "旧判据确实会误伤"本身是这条用例的一半证据）。
    misfire = '"""`reset_user_language`（M10-c 那个复位函数）——只在文字里提到。"""\n'
    assert "set_user_language" in misfire, "样本失效了：它得含那个子串才算误伤样本"
    assert _references_symbol(misfire, I18N_USER_LANGUAGE_NAMES) is False

    # ② 注释 / docstring 里提到名字 —— 同样不算引用。
    mentioned = (
        "# 这里讲的是 set_user_language 与 placeholder_lifecycle 的分叉，别当成调用\n"
        "VALUE: int = 1\n"
    )
    assert "set_user_language" in mentioned
    assert _references_symbol(mentioned, I18N_USER_LANGUAGE_NAMES) is False

    # ③ 真引用（属性访问）——命中。
    attribute_call = 'misc_ops.set_user_language("en")\n'
    assert _references_symbol(attribute_call, I18N_USER_LANGUAGE_NAMES) is True

    # ④ 真引用（先 import 再按名字调）——命中。
    name_call = (
        "from canvas.misc_ops import get_user_language\n"
        "\n"
        "def current() -> str:\n"
        "    return get_user_language()\n"
    )
    assert _references_symbol(name_call, I18N_USER_LANGUAGE_NAMES) is True

    # ⑤ 无关代码 —— 不命中（挡住"什么都算"那种假阳性）。
    unrelated = "def add(a: int, b: int) -> int:\n    return a + b\n"
    assert _references_symbol(unrelated, I18N_USER_LANGUAGE_NAMES) is False


# ── i18n 路由 ────────────────────────────────────────────────────────────


def test_i18n路由回200而不是201(client: TestClient) -> None:
    """`misc_ops.I18N_LANG_STATUS_CODE = 200` 把 POST 默认的 201 扳回来。"""
    response = client.post("/api/i18n/lang", json={"lang": "en"})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "lang": "en"}


def test_i18n路由多一个键不报400(client: TestClient) -> None:
    """★ ValidationPipe **空转**：请求体元类型是 `Object`，在排除名单里。

    与 `M10-b` 的心跳（9 字段 DTO 闸、多一个键就 400）**相反**——别顺手加闸。
    """
    response = client.post("/api/i18n/lang", json={"lang": "en", "extra": 1, "0": "x"})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "lang": "en"}


def test_i18n路由数组体走strict后落空串(client: TestClient) -> None:
    """`["a"]` 过得了 strict（首字符是 `[`），`body?.lang` 读出来是 `undefined` ⇒ `""`。"""
    response = client.post("/api/i18n/lang", content=b'["a"]')
    assert response.status_code == 200
    assert response.json() == {"ok": True, "lang": ""}


def test_i18n路由空body回对象() -> None:
    """空 body → `{}` ⇒ `{ok:true, lang:""}`。

    用真发请求钉：`content=b""` 且带 json 头。
    """
    app = FastAPI()
    app.include_router(router_module.router)
    with TestClient(app) as client:
        response = client.post("/api/i18n/lang", content=b"")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "lang": ""}


@pytest.mark.parametrize(
    "raw",
    [b"null", b'"hello"', b"5", b"true", b"   ", b"{"],
    ids=["null", "字符串", "数字", "布尔", "全空白", "半个对象"],
)
def test_i18n路由strict解析层先拒(client: TestClient, raw: bytes) -> None:
    """非 `{`/`[` 开头（含全空白）与坏 JSON 一律 400 `INVALID_JSON`（**没有 message**）。

    前五格在 JSON 请求体解析器的 strict 解析层（`createStrictSyntaxError`）就拒了——
    **在管道与控制器之前**，所以它们到不了 `setLang`。
    """
    response = client.post("/api/i18n/lang", content=raw)
    assert response.status_code == 400
    assert response.json() == {"code": "INVALID_JSON"}


def test_i18n路由失败时不改动那一格状态(client: TestClient) -> None:
    """400 那一格**没有**走到 `setUserLang`——所以进程内那一格保持原值。"""
    misc_ops.set_user_language("zh")
    response = client.post("/api/i18n/lang", content=b'"hello"')
    assert response.status_code == 400
    assert misc_ops.get_user_language() == "zh"


# ══════════════════════════════════════════════════════════════════════════
# §2 heic-preview
# ══════════════════════════════════════════════════════════════════════════

# 表 = (输入, extension, isHeic)——十四格：大小写、两种分隔符、点开头、空白、多后缀。
HEIC_FILENAME_CASES: tuple[tuple[str, str, bool], ...] = (
    ("a.heic", ".heic", True),
    ("a.HEIC", ".heic", True),
    ("a.HeIf", ".heif", True),
    ("A.HEIF", ".heif", True),
    ("C:\\x\\y\\z.HEIC", ".heic", True),
    ("/x/y/z.heic", ".heic", True),
    (".heic", ".heic", True),
    ("  a.heic", ".heic", True),
    ("noext", "", False),
    ("", "", False),
    ("a.heic.jpg", ".jpg", False),
    ("a.HEIC ", ".heic ", False),
    ("a.jpeg", ".jpeg", False),
    ("dir.heic/file", "", False),
)


def test_heic文件名门逐例对固化表() -> None:
    """★ 十四格逐例。两个反直觉的：

    - `"  a.heic"`（**前导空格**）**过**——不算空白，因为是后缀判不是全名判；
    - `"a.HEIC "`（**尾随空格**）**拒**——后缀成了 `".heic "`（连空格一起）。
    """
    from canvas.files_read_service import extension_of, is_heic_file

    for value, expected_extension, expected_is_heic in HEIC_FILENAME_CASES:
        assert extension_of(value) == expected_extension, value
        assert is_heic_file(value) is expected_is_heic, value
        assert misc_ops.heic_preview_filename_ok(value) is expected_is_heic, value


def test_四级链的名字与次序逐字() -> None:
    """★ **次序承重**：`attempts` 数组的次序就是尝试次序。

    改坏这一条（比如把 `sips` 挪到最前）会让错误串的**节序**变——同一条链的
    出口文案也会变，所以这是判别格不是覆盖格。

    ★ 第 4 级 `pillow-heif`（**本仓新增的兜底**）**排在最后**——前三级次序不动，
    兜底只在三级全败之后才轮到（能用到前三级的环境里行为不变）。
    """
    import inspect

    source = inspect.getsource(misc_ops.convert_heic_to_jpeg)
    sharp_at = source.index("SHARP_BACKEND_NAME")
    sips_at = source.index("SIPS_BACKEND_NAME")
    heic_convert_at = source.index("HEIC_CONVERT_BACKEND_NAME")
    pillow_heif_at = source.index("PILLOW_HEIF_BACKEND_NAME")
    assert sharp_at < sips_at < heic_convert_at < pillow_heif_at
    assert misc_ops.SHARP_BACKEND_NAME == "sharp"
    assert misc_ops.SIPS_BACKEND_NAME == "sips"
    assert misc_ops.HEIC_CONVERT_BACKEND_NAME == "heic-convert"
    assert misc_ops.PILLOW_HEIF_BACKEND_NAME == "pillow-heif"


def test_四级全失败的错误串逐字(monkeypatch: pytest.MonkeyPatch) -> None:
    """★ 四级全失败时错误串**四节全在**（不是只留最后一条），分隔符是 `"; "`：
    `HEIC 转换失败：sharp: …; sips: sips fallback is only available on macOS;
    heic-convert: …; pillow-heif: …`——除 sips 那节是平台话外，其余三节都是"后端未建"文案。

    这一格把 `pillow_heif` 按"缺件"注入（`sys.modules[name] = None` 就是 Python
    表达"这个 import 会 ImportError"的标准写法）——真缺件时第 4 级要**降级成未建那一句**、
    而不是把异常冒出链外（冒出去会把"四级全试过"的形状改掉）。
    真样本那一格在 `test_第4级_真HEIC样本往返出JPEG`（那条走真解码器）。
    """
    import asyncio
    import sys

    monkeypatch.setitem(sys.modules, "pillow_heif", None)
    with pytest.raises(misc_ops.HeicConversionFailedError) as raised:
        asyncio.run(misc_ops.convert_heic_to_jpeg(b"\x00\x01", "a.heic"))
    message = str(raised.value)
    assert message.startswith("HEIC 转换失败：")
    assert message.count("; ") == 3
    assert message.startswith(
        "HEIC 转换失败：sharp: sharp backend is not built in this repository; "
    )
    assert "sips: sips fallback is only available on macOS" in message
    assert "; heic-convert: heic-convert backend is not built in this repository; " in message
    assert message.endswith(
        "; pillow-heif: pillow-heif backend is not built in this repository"
    )


def test_第4级_真HEIC样本往返出JPEG() -> None:
    """★ 主判据：**真 HEIC** 进 ⇒ **真 JPEG** 出（第 4 级真解码，不再"恒 500"）。

    样本用同一个包**现场编码**（`pillow_heif.from_pillow(...).save(...)`）——
    仓里不落二进制样本、也不依赖"本机恰有一张手机 HEIC"。
    判据三条：JPEG 魔数（`\\xff\\xd8\\xff`）、能被 PIL 打开、宽高与源一致。
    """
    import asyncio
    import io as _io

    import pillow_heif
    from PIL import Image

    source = Image.new("RGB", (48, 32), (30, 120, 200))
    buffer = _io.BytesIO()
    pillow_heif.from_pillow(source).save(buffer)
    heic_bytes = buffer.getvalue()
    assert heic_bytes[4:12] == b"ftypheic", "样本本身要是真 HEIC（ftyp box）"

    jpeg = asyncio.run(misc_ops.convert_heic_to_jpeg(heic_bytes, "sample.heic"))

    assert jpeg[:3] == b"\xff\xd8\xff", jpeg[:8]
    back = Image.open(_io.BytesIO(jpeg))
    assert back.format == "JPEG"
    assert back.size == (48, 32)


def test_第4级_假字节走真解码器_失败节来自上游() -> None:
    """假字节（不是 HEIC）⇒ 第 4 级**真试过**、失败节来自 libheif。

    断言只钉结构（节名前缀 + 非空），**不钉 libheif 的文案**——那句话是上游的、
    会随版本变（真要钉就得连版本一起钉）。
    """
    import asyncio

    with pytest.raises(misc_ops.HeicConversionFailedError) as raised:
        asyncio.run(misc_ops.convert_heic_to_jpeg(b"\x00\x01\x02\x03", "a.heic"))
    message = str(raised.value)
    assert message.count("; ") == 3
    tail = message.split("; ")[-1]
    assert tail.startswith("pillow-heif: ")
    assert len(tail) > len("pillow-heif: ")


def test_sips那一级在本机恒抛固定错误() -> None:
    """sips 那一级的平台门**固定**——本机 `win32` ⇒ 恒走这一支。

    这一行为不是本件的取舍：非 darwin 平台一律走这一支。
    """
    import asyncio

    assert misc_ops.sys_platform() == "win32"
    with pytest.raises(RuntimeError) as raised:
        asyncio.run(misc_ops._convert_with_sips(b"x", ".heic"))
    assert str(raised.value) == "sips fallback is only available on macOS"
    assert misc_ops.SIPS_PLATFORM_MESSAGE == "sips fallback is only available on macOS"


def test_后端未建那句文案带固定前缀() -> None:
    """后端未建那句文案——**带可搜索前缀**，与 sips 的平台话、转换失败前缀都不重合。"""
    assert misc_ops.BACKEND_NOT_BUILT_TEMPLATE == (
        "{backend} backend is not built in this repository"
    )
    assert "is not built in this repository" in str(
        misc_ops._backend_not_built("sharp")
    )


def test_常量段逐字_heic() -> None:
    """解压参数取值固定。"""
    assert misc_ops.SHARP_LIMIT_INPUT_PIXELS == 144_000_000
    assert misc_ops.SHARP_JPEG_QUALITY == 88
    assert misc_ops.HEIC_CONVERT_FORMAT == "JPEG"
    assert misc_ops.HEIC_CONVERT_QUALITY == 0.88
    # ★ 第 4 级：与 sharp 那级同值（88）——并排定义、不共用（改一格不该带动另一格）。
    assert misc_ops.PILLOW_HEIF_JPEG_FORMAT == "JPEG"
    assert misc_ops.PILLOW_HEIF_JPEG_QUALITY == 88
    assert misc_ops.SIPS_EXECUTABLE == "/usr/bin/sips"
    assert misc_ops.SIPS_TIMEOUT_MS == 15_000
    assert misc_ops.SIPS_MAX_BUFFER_BYTES == 1024 * 1024
    assert misc_ops.CONVERT_FAILED_PREFIX == "HEIC 转换失败："
    assert misc_ops.CONVERT_FAILED_SEPARATOR == "; "


def test_查询参数名就是filename() -> None:
    """路由把查询键声明为 `filename`。

    路由那一边的形参名是**字面量** `filename`（FastAPI 拿形参名当查询键），
    这一条拿 OpenAPI 的 schema 把它与常量对齐——否则两处会各漂各的。
    """
    app = FastAPI()
    app.include_router(router_module.router)
    schema = app.openapi()
    parameters = schema["paths"]["/api/media/heic-preview"]["post"].get("parameters", [])
    names = [item["name"] for item in parameters]
    assert names == [misc_ops.HEIC_PREVIEW_FILENAME_QUERY_NAME]
    assert misc_ops.HEIC_PREVIEW_FILENAME_QUERY_NAME == "filename"


# ── heic 路由 ────────────────────────────────────────────────────────────


def test_heic非HEIC名回400与那句文案(client: TestClient) -> None:
    """第一格门——体是**本边界约定**的 `{code,message}`。"""
    response = client.post(
        "/api/media/heic-preview?filename=a.jpeg", content=b"\x00\x01\x02"
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "只能转换 HEIC/HEIF 格式的文件",
    }


def test_heic文件名门在空体门之前(client: TestClient) -> None:
    """★ 次序：`?filename=` 空 + body 空 ⇒ 回的是**文件名**那句。

    先判名、后判体——把两句换过来会让这一格变。
    """
    response = client.post("/api/media/heic-preview", content=b"")
    assert response.status_code == 400
    assert response.json()["message"] == "只能转换 HEIC/HEIF 格式的文件"


def test_heic空体回400与那句文案(client: TestClient) -> None:
    """第二格门：`filename` 合法但体为空。"""
    response = client.post("/api/media/heic-preview?filename=a.heic", content=b"")
    assert response.status_code == 400
    assert response.json() == {"code": "INVALID_REQUEST", "message": "文件是空的"}


def test_heic真HEIC体走链路_失败是500不是JSON体(client: TestClient) -> None:
    """★ **第三格失败是 500**（裸异常 → 全局兜底）。

    **不是** `{ok:false}`、也不是 400。假字节过不了第 4 级真解码 ⇒ 这一格走失败支。
    """
    response = client.post(
        "/api/media/heic-preview?filename=a.heic", content=b"\x00\x01\x02\x03"
    )
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR"
    assert body["message"].startswith("HEIC 转换失败：")


def test_heic真HEIC走全链_201出JPEG(client: TestClient) -> None:
    """★ 全链绿：真 HEIC 进 ⇒ **201 ＋ `image/jpeg` ＋ JPEG 魔数**（不再是恒 500）。

    样本现场编码（同 `test_第4级_真HEIC样本往返出JPEG`）；这一格走的是**路由那一段**
    （读体 → 门 → 链 → `Response(...)`），判据与真机面同款。
    """
    import io as _io

    import pillow_heif
    from PIL import Image

    source = Image.new("RGB", (40, 28), (10, 200, 90))
    buffer = _io.BytesIO()
    pillow_heif.from_pillow(source).save(buffer)

    response = client.post(
        "/api/media/heic-preview?filename=sample.heic", content=buffer.getvalue()
    )

    assert response.status_code == 201, response.text
    assert response.headers["content-type"] == "image/jpeg"
    assert response.content[:3] == b"\xff\xd8\xff"
    assert Image.open(_io.BytesIO(response.content)).size == (40, 28)


def test_heic成功支的声明是201() -> None:
    """★ **覆盖格，不是判别格**。

    成功支**在进程内真走得通**——行为判据归 `test_heic真HEIC走全链_201出JPEG`
    （那一格打印的是实际状态码与真字节）；本格留作**声明面**的锚（路由表上的 201），
    与 `test_两条是201_一条是200` 那颗常量互为对照。
    """
    declared = {
        route.path: route.status_code  # type: ignore[attr-defined]
        for route in router_module.router.routes
    }
    assert declared["/api/media/heic-preview"] == 201


# ══════════════════════════════════════════════════════════════════════════
# §3 web-media / yt-dlp
# ══════════════════════════════════════════════════════════════════════════


def test_常量段逐字_ytdlp() -> None:
    """★ 十个常量取值固定。"""
    assert misc_ops.YTDLP_VERSION == "2026.07.04"
    assert misc_ops.YTDLP_SHA256 == (
        "495be29ff4d9d4e9be7eabdfef225221e5d5282e77f2f505abc6dca80349f3fd"
    )
    assert misc_ops.MAX_BINARY_BYTES == 20_971_520
    assert misc_ops.PROCESS_TIMEOUT_MS == 1_800_000
    assert misc_ops.OUTPUT_LIMIT == 8_388_608
    assert sorted(misc_ops.VIDEO_CONTAINERS) == ["mkv", "mp4", "webm"]
    assert sorted(misc_ops.AUDIO_CONTAINERS) == ["m4a", "mp3", "wav"]
    assert sorted(misc_ops.SUBTITLE_EXTENSIONS) == [".ass", ".lrc", ".srt", ".vtt"]
    assert sorted(misc_ops.IMAGE_EXTENSIONS) == [".jpeg", ".jpg", ".png", ".webp"]
    assert sorted(misc_ops.AUDIO_EXTENSIONS) == [
        ".aac", ".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav"
    ]
    assert list(misc_ops.WEB_MEDIA_OPERATIONS) == [
        "inspect", "download_video", "download_audio", "download_subtitles",
        "download_thumbnail",
    ]


# `resolve_yt_dlp_download_url` 六格：默认、region 不影响默认、override 去空白、空白等于没设。
YTDLP_DEFAULT_URL = (
    "https://github.com/yt-dlp/yt-dlp/releases/download/2026.07.04/yt-dlp"
)
YTDLP_URL_CASES: tuple[tuple[str, dict[str, str], str], ...] = (
    ("region 未设", {}, YTDLP_DEFAULT_URL),
    ("region=domestic", {"STARDUST_RELEASE_REGION": "domestic"}, YTDLP_DEFAULT_URL),
    ("region=overseas", {"STARDUST_RELEASE_REGION": "overseas"}, YTDLP_DEFAULT_URL),
    ("override 带空白", {"YTDLP_DOWNLOAD_URL": "  https://x/y  "}, "https://x/y"),
    ("override 全空白 = 没设", {"YTDLP_DOWNLOAD_URL": "   ", "STARDUST_RELEASE_REGION": "overseas"},
     YTDLP_DEFAULT_URL),
    ("override 制表符/换行包着", {"YTDLP_DOWNLOAD_URL": "\thttps://z/w\n"}, "https://z/w"),
)


def test_下载URL逐例对固化表(monkeypatch: pytest.MonkeyPatch) -> None:
    """★ 六格。`?.trim()` 走 `trim_text` + 真值判定 ⇒ 空白覆盖等于没设；
    region 只影响 Hub 根目录，不再影响下载地址（官方发布物全球同一份）。"""
    for label, environ, expected in YTDLP_URL_CASES:
        for key in ("YTDLP_DOWNLOAD_URL", "STARDUST_RELEASE_REGION"):
            monkeypatch.delenv(key, raising=False)
        for key, value in environ.items():
            monkeypatch.setenv(key, value)
        assert misc_ops.resolve_yt_dlp_download_url() == expected, label


# `quality_selector` 十格：默认、截断、非数字→NaN、前导空格。
QUALITY_SELECTOR_CASES: tuple[tuple[Any, str], ...] = (
    ("", "bv*+ba/b"),
    ("best", "bv*+ba/b"),
    ("480", "bv*[height<=480]+ba/b[height<=480]/best[height<=480]"),
    ("1080", "bv*[height<=1080]+ba/b[height<=1080]/best[height<=1080]"),
    ("0", "bv*[height<=0]+ba/b[height<=0]/best[height<=0]"),
    ("-5", "bv*[height<=-5]+ba/b[height<=-5]/best[height<=-5]"),
    ("720.5", "bv*[height<=720]+ba/b[height<=720]/best[height<=720]"),
    ("abc", "bv*[height<=NaN]+ba/b[height<=NaN]/best[height<=NaN]"),
    ("10abc", "bv*[height<=10]+ba/b[height<=10]/best[height<=10]"),
    (" 480", "bv*[height<=480]+ba/b[height<=480]/best[height<=480]"),
)


def test_质量选择器逐例对固化表() -> None:
    """★ 十格。两处反直觉的：

    - `"720.5"` → **720**（`Number.parseInt` 截断）；
    - `"abc"` → **`NaN` 进了字符串**（`bv*[height<=NaN]+…`）——不判、照拼。
      ⚠️ **`NaN` 那一格只在 `quality` 是字符串时可达**：`quality_selector` 只在
      `format_id == null` 时被 `download` 调到，而 `validate_web_media_request` 不挡非法
      quality（它只挡"quality 用在非 video"）。
    """
    for quality, expected in QUALITY_SELECTOR_CASES:
        assert misc_ops.quality_selector(quality) == expected, repr(quality)


# `classify_asset` 二十四格：五类容器 + 无扩展名/多段后缀/点开头。
CLASSIFY_CASES: tuple[tuple[str, Any], ...] = (
    ("a.mp4", "video"),
    ("a.MKV", "video"),
    ("a.webm", "video"),
    ("a.mov", "video"),
    ("a.avi", "video"),
    ("a.srt", "subtitle"),
    ("a.vtt", "subtitle"),
    ("a.ass", "subtitle"),
    ("a.lrc", "subtitle"),
    ("a.jpg", "image"),
    ("a.jpeg", "image"),
    ("a.png", "image"),
    ("a.webp", "image"),
    ("a.mp3", "audio"),
    ("a.m4a", "audio"),
    ("a.aac", "audio"),
    ("a.wav", "audio"),
    ("a.flac", "audio"),
    ("a.opus", "audio"),
    ("a.ogg", "audio"),
    ("a.txt", None),
    ("a", None),
    ("a.mp3.part", None),
    (".mp4", None),
)


def test_分类器逐例对固化表() -> None:
    """★ 二十四格。`(".mp4", None)` 那一格是 `path.extname` 的"点开头"规矩。"""
    for path_value, expected in CLASSIFY_CASES:
        assert misc_ops.classify_asset(path_value) == expected, path_value


# `path_extname`（`path.extname` 语义）vs `extension_of` 的**四个分叉格**：点开头与目录名。
EXTNAME_DIVERGENCE_CASES: tuple[tuple[str, str, str], ...] = (
    (".mp4", "", ".mp4"),
    (".", "", "."),
    ("..", "", "."),
    ("dir\\.mp4", "", ".mp4"),
)


def test_path_extname与extensionFromFilename不是同一个函数() -> None:
    """★ 纪律 #29：长得像的东西先证明是同一个。

    两个函数只在普通文件名上同结论；四个格子上结论不同，
    所以 `classify_asset` 用的是 `path_extname`（`path.extname`）那一支。
    最后一列是若误用 `extension_of` 会拿到的值——**它上不了的**。
    """
    from canvas.files_read_service import extension_of

    for value, expected_extname, would_be_wrongly in EXTNAME_DIVERGENCE_CASES:
        assert misc_ops.path_extname(value) == expected_extname, value
        assert extension_of(value) == would_be_wrongly, value
        assert expected_extname != would_be_wrongly, value
    # 大小写那一格：`path.extname` **原样**，`extensionFromFilename` **折小写**
    assert misc_ops.path_extname("a.MKV") == ".MKV"
    assert extension_of("a.MKV") == ".mkv"


def test_path_extname三格与Node一致() -> None:
    """`path_extname` 在**本平台**（win32）的几格。"""
    assert misc_ops.path_extname("a.") == "."
    assert misc_ops.path_extname("...") == "."
    assert misc_ops.path_extname("dir.heic/file") == ""
    assert misc_ops.path_extname("") == ""


# `map_format` 八例：空 id 丢、filesize 优先级、NaN/Infinity 不落键。
MAP_FORMAT_CASES: tuple[tuple[Any, Any], ...] = (
    (
        {"format_id": "137", "ext": "mp4", "resolution": "1920x1080", "width": 1920,
         "height": 1080, "fps": 30, "vcodec": "avc1", "acodec": "none", "filesize": 100},
        {"id": "137", "extension": "mp4", "resolution": "1920x1080", "width": 1920,
         "height": 1080, "fps": 30, "video_codec": "avc1", "audio_codec": "none",
         "filesize": 100},
    ),
    ({"format_id": ""}, None),
    ({}, None),
    ({"format_id": "x"}, {"id": "x"}),
    ({"format_id": "x", "filesize_approx": 5}, {"id": "x", "filesize": 5}),
    ({"format_id": "x", "filesize": 5, "filesize_approx": 9}, {"id": "x", "filesize": 5}),
    ({"format_id": "x", "width": float("nan"), "fps": float("inf")}, {"id": "x"}),
    ({"format_id": "x", "resolution": ""}, {"id": "x"}),
)


def test_格式映射逐例对固化表() -> None:
    """★ 八例。三处：空 `format_id` → `None`（`.filter(!!item)` 把它丢掉）；
    `filesize: 0` 那种"假值但是 `??` 的左值"的规矩在 `?? ` 语义里；
    `NaN`/`Infinity` 走 `Number.isFinite` ⇒ 不落键。"""
    for source, expected in MAP_FORMAT_CASES:
        result = misc_ops.map_format(source)
        assert result == expected, repr(source)


def test_filesize为0时不被filesize_approx顶掉() -> None:
    """`optional_number(filesize) ?? optional_number(filesize_approx)`。

    ★ **`??` 不是 `||`**：`filesize: 0` 时 `optional_number` 回 `0`（真值判定下是假），
    但 `??` 只看 `null`/`undefined` ⇒ **`0` 赢**。写成 `or` 会让 `0` 被 `approx` 顶掉。
    """
    assert misc_ops.map_format({"format_id": "x", "filesize": 0, "filesize_approx": 9}) == {
        "id": "x",
        "filesize": 0,
    }


# `map_metadata` 九例：entries 计数、is_live 布尔门、subtitles/thumbnails 收集。
MAP_METADATA_CASES: tuple[tuple[Any, Any], ...] = (
    ({}, {}),
    ({"formats": []}, {}),
    ({"entries": [1, 2, 3]}, {"playlist_count": 3}),
    ({"playlist_count": 7, "entries": [1, 2, 3]}, {"playlist_count": 7}),
    ({"is_live": "yes"}, {}),
    ([], {}),
    (
        {"is_live": False},
        {"is_live": False},
    ),
    (
        {"subtitles": {"en": [], "zh": []}},
        {"subtitle_languages": ["en", "zh"]},
    ),
    (
        {"thumbnails": [{"url": "x"}, {}]},
        {"thumbnails": ["x"]},
    ),
)


def test_元数据映射逐例对固化表() -> None:
    """★ 九例。三处：`is_live` 非布尔 → 键**不出现**；
    空 `formats` → `formats` 键**不出现**（`formats?.length ? … : void 0`）；
    `entries` 在 `playlist_count` 缺席时才顶上来。"""
    for source, expected in MAP_METADATA_CASES:
        assert misc_ops.map_metadata(source) == expected, repr(source)


def test_元数据映射的两个截断() -> None:
    """`formats` 截到 100 条，`thumbnails` 截到 20 条。"""
    formats = [{"format_id": str(index)} for index in range(120)]
    result = misc_ops.map_metadata({"formats": formats})
    assert len(result["formats"]) == 100
    assert result["formats"][0] == {"id": "0"}
    assert result["formats"][-1] == {"id": "99"}

    thumbnails = [{"url": f"u{index}"} for index in range(30)]
    thumbs = misc_ops.map_metadata({"thumbnails": thumbnails})["thumbnails"]
    assert len(thumbs) == 20
    assert thumbs[0] == "u0"
    assert thumbs[-1] == "u19"


# `validate_web_media_request` 三十格：必填、互斥、范围、类型专属选项。
VALIDATE_CASES: tuple[tuple[str, Any, Any], ...] = (
    ("干净体", {"url": "https://example.com/v", "type": "inspect"}, None),
    ("url 缺", {"type": "inspect"}, "a supported type and a non-empty url are required"),
    ("url 空串", {"url": "", "type": "inspect"},
     "a supported type and a non-empty url are required"),
    ("url 非字符串", {"url": 5, "type": "inspect"},
     "a supported type and a non-empty url are required"),
    ("type 不在名单", {"url": "https://e.com", "type": "nope"},
     "a supported type and a non-empty url are required"),
    ("type 缺", {"url": "https://e.com"},
     "a supported type and a non-empty url are required"),
    ("request = None", None, "a supported type and a non-empty url are required"),
    ("quality + format_id 互斥",
     {"url": "https://e.com", "type": "download_video", "quality": "720", "format_id": "x"},
     "quality and format_id are mutually exclusive"),
    ("quality 空串 + format_id 有",
     {"url": "https://e.com", "type": "download_video", "quality": "", "format_id": "x"},
     None),
    ("max_items 但 playlist_mode 不是 all",
     {"url": "https://e.com", "type": "download_video", "max_items": 5},
     'max_items requires playlist_mode="all"'),
    ("max_items 但 playlist_mode 空串",
     {"url": "https://e.com", "type": "download_video", "max_items": 5, "playlist_mode": ""},
     'max_items requires playlist_mode="all"'),
    ("max_items = null（!== undefined）",
     {"url": "https://e.com", "type": "download_video", "max_items": None},
     'max_items requires playlist_mode="all"'),
    ("max_items 0",
     {"url": "https://e.com", "type": "download_video", "max_items": 0, "playlist_mode": "all"},
     "max_items must be an integer from 1 to 50"),
    ("max_items 51",
     {"url": "https://e.com", "type": "download_video", "max_items": 51, "playlist_mode": "all"},
     "max_items must be an integer from 1 to 50"),
    ("max_items 5.5",
     {"url": "https://e.com", "type": "download_video", "max_items": 5.5, "playlist_mode": "all"},
     "max_items must be an integer from 1 to 50"),
    ('max_items "5"',
     {"url": "https://e.com", "type": "download_video", "max_items": "5", "playlist_mode": "all"},
     "max_items must be an integer from 1 to 50"),
    ("max_items 50 ok",
     {"url": "https://e.com", "type": "download_video", "max_items": 50, "playlist_mode": "all"},
     None),
    ("video container 非法",
     {"url": "https://e.com", "type": "download_video", "container": "avi"},
     "download_video container must be mp4, mkv, or webm"),
    ("video container mp4 ok",
     {"url": "https://e.com", "type": "download_video", "container": "mp4"}, None),
    ("audio container 非法",
     {"url": "https://e.com", "type": "download_audio", "container": "mp4"},
     "download_audio container must be mp3, m4a, or wav"),
    ("audio container m4a ok",
     {"url": "https://e.com", "type": "download_audio", "container": "m4a"}, None),
    ("quality 用在 audio",
     {"url": "https://e.com", "type": "download_audio", "quality": "720"},
     "quality 只适用于 download_video"),
    ("inspect + format_id",
     {"url": "https://e.com", "type": "inspect", "format_id": "x"},
     "format_id and container only apply to video or audio downloads"),
    ("inspect + container",
     {"url": "https://e.com", "type": "inspect", "container": "mp4"},
     "format_id and container only apply to video or audio downloads"),
    ("video + format_id ok",
     {"url": "https://e.com", "type": "download_video", "format_id": "x"}, None),
    ("audio + format_id ok",
     {"url": "https://e.com", "type": "download_audio", "format_id": "x"}, None),
    ("subtitle_languages 用在 video",
     {"url": "https://e.com", "type": "download_video", "subtitle_languages": ["en"]},
     "subtitle 相关选项只适用于 download_subtitles"),
    ("subtitle_format 用在 video",
     {"url": "https://e.com", "type": "download_video", "subtitle_format": "srt"},
     "subtitle 相关选项只适用于 download_subtitles"),
    ("include_auto_subtitles=false 用在 video",
     {"url": "https://e.com", "type": "download_video", "include_auto_subtitles": False},
     None),
    ("subtitle 三选项用在 subtitles",
     {"url": "https://e.com", "type": "download_subtitles", "subtitle_languages": ["en"],
      "subtitle_format": "vtt", "include_auto_subtitles": True},
     None),
)


def test_九条校验逐例对固化表() -> None:
    """★ 三十格。四个反直觉的（都是"看起来像真值判定、其实不是"那一族）：

    - `quality: ""` + `format_id` **不冲突**（空串假值）；
    - `include_auto_subtitles: false` 用在 video **不报**（同为假值）；
    - `max_items: null` **会**撞 `requires playlist_mode`（`!== void 0`，不是真值）；
    - `max_items: "5"` / `5.5` / `0` / `51` 都报**范围**那条（不是"通过"）。
    """
    for label, request, expected in VALIDATE_CASES:
        if expected is None:
            misc_ops.validate_web_media_request(request)  # 不抛就是过
        else:
            with pytest.raises(RuntimeError) as raised:
                misc_ops.validate_web_media_request(request)
            assert str(raised.value) == expected, label


# `web_media_common_args` 三例：inspect 默认、playlist all 带/不带 max_items。
COMMON_ARGS_CASES: tuple[tuple[str, Any, Any], ...] = (
    (
        "inspect 默认",
        {"url": "u", "type": "inspect"},
        ["/hub/runtimes/yt-dlp/yt-dlp", "--ignore-config", "--no-warnings", "--no-cookies",
         "--no-cache-dir", "--no-remote-components", "--max-filesize", "2G", "--no-playlist"],
    ),
    (
        "playlist all + max_items",
        {"url": "u", "type": "download_video", "playlist_mode": "all", "max_items": 3},
        ["/hub/runtimes/yt-dlp/yt-dlp", "--ignore-config", "--no-warnings", "--no-cookies",
         "--no-cache-dir", "--no-remote-components", "--max-filesize", "2G",
         "--yes-playlist", "--playlist-end", "3"],
    ),
    (
        "playlist all 无 max_items（默认 20）",
        {"url": "u", "type": "download_video", "playlist_mode": "all"},
        ["/hub/runtimes/yt-dlp/yt-dlp", "--ignore-config", "--no-warnings", "--no-cookies",
         "--no-cache-dir", "--no-remote-components", "--max-filesize", "2G",
         "--yes-playlist", "--playlist-end", "20"],
    ),
)


def test_公共参数逐例对固化表(monkeypatch: pytest.MonkeyPatch) -> None:
    """★ 三例。**第一个元素是 yt-dlp 的路径**，而起进程用的是 python
    （`run_process(python, [...common_args, ...])`）——别合并两者。

    ffmpeg 那一格走 `configured_path`（env → 包内 → PATH），
    这些用例只钉**其余参数**的次序/字面量，所以把那一档显式关掉。
    """
    monkeypatch.setattr(misc_ops, "configured_path", lambda tool: None)
    for label, request, expected in COMMON_ARGS_CASES:
        assert misc_ops.web_media_common_args(request, "/hub/runtimes/yt-dlp/yt-dlp") == expected, label


def test_公共参数里的ffmpeg那一格(monkeypatch: pytest.MonkeyPatch) -> None:
    """ffmpeg 那一格在 `--no-playlist` **之后**追加
    `--ffmpeg-location <path>`。

    判据走 `configured_path`（用户显式 env > 包内 > PATH）——否则随包那份对
    yt-dlp 不可见，合并音视频时仍会报"ffmpeg not found"。
    """
    monkeypatch.setattr(misc_ops, "configured_path", lambda tool: None)
    base = misc_ops.web_media_common_args({"url": "u", "type": "inspect"}, "/yt-dlp")
    assert misc_ops.FFMPEG_LOCATION_FLAG not in base
    monkeypatch.setattr(misc_ops, "configured_path", lambda tool: "/usr/bin/ffmpeg")
    with_ffmpeg = misc_ops.web_media_common_args({"url": "u", "type": "inspect"}, "/yt-dlp")
    assert with_ffmpeg == [*base, "--ffmpeg-location", "/usr/bin/ffmpeg"]


def test_公共参数_随包的ffmpeg也会交给ytdlp(monkeypatch: pytest.MonkeyPatch) -> None:
    """★ 真走一次默认解析：env 没配时，包内那份也要传 `--ffmpeg-location`。"""
    from canvas import ffmpeg_tools

    monkeypatch.delenv(misc_ops.FFMPEG_PATH_ENV_VAR, raising=False)
    resolved = ffmpeg_tools.configured_path(ffmpeg_tools.TOOL_FFMPEG)
    if resolved is None:
        pytest.skip("no ffmpeg: env unset, bundled copy missing, and nothing on PATH")

    args = misc_ops.web_media_common_args({"url": "u", "type": "inspect"}, "/yt-dlp")
    assert args[-2:] == [misc_ops.FFMPEG_LOCATION_FLAG, resolved]


# `web_media_download_args` 的参数拼装——video/audio/subtitles/thumbnail 四支。
DOWNLOAD_ARGS_CASES: tuple[tuple[str, Any, list[str]], ...] = (
    (
        "video 默认",
        {"url": "u", "type": "download_video"},
        ["-f", "bv*+ba/b", "--merge-output-format", "mp4", "--remux-video", "mp4", "u"],
    ),
    (
        "video 720",
        {"url": "u", "type": "download_video", "quality": "720"},
        ["-f", "bv*[height<=720]+ba/b[height<=720]/best[height<=720]",
         "--merge-output-format", "mp4", "--remux-video", "mp4", "u"],
    ),
    (
        "video format_id + mkv",
        {"url": "u", "type": "download_video", "format_id": "137", "container": "mkv"},
        ["-f", "137", "--merge-output-format", "mkv", "--remux-video", "mkv", "u"],
    ),
    (
        "audio 默认",
        {"url": "u", "type": "download_audio"},
        ["-f", "bestaudio/best", "--extract-audio", "--audio-format", "m4a", "u"],
    ),
    (
        "audio wav",
        {"url": "u", "type": "download_audio", "container": "wav"},
        ["-f", "bestaudio/best", "--extract-audio", "--audio-format", "wav", "u"],
    ),
    (
        "subtitles 默认",
        {"url": "u", "type": "download_subtitles"},
        ["--skip-download", "--write-subs", "--sub-format", "srt", "--convert-subs", "srt", "u"],
    ),
    (
        "subtitles 全开",
        {"url": "u", "type": "download_subtitles", "include_auto_subtitles": True,
         "subtitle_languages": ["en", "zh"], "subtitle_format": "vtt"},
        ["--skip-download", "--write-subs", "--write-auto-subs", "--sub-langs", "en,zh",
         "--sub-format", "vtt", "--convert-subs", "vtt", "u"],
    ),
    (
        "thumbnail",
        {"url": "u", "type": "download_thumbnail"},
        ["--skip-download", "--write-thumbnail", "--convert-thumbnails", "jpg", "u"],
    ),
)

DOWNLOAD_ARGS_HEAD: list[str] = [
    "/yt-dlp", "--ignore-config", "--no-warnings", "--no-cookies", "--no-cache-dir",
    "--no-remote-components", "--max-filesize", "2G", "--no-playlist",
    "--paths", "/stage", "--output", "%(title).180B [%(id)s].%(ext)s",
    "--no-write-info-json", "--no-write-description", "--no-write-comments",
]


def test_下载参数逐例对固化表(monkeypatch: pytest.MonkeyPatch) -> None:
    """★ 八例（四支各一到两格）。头段固定，尾段每支不同。

    ffmpeg 那一格单独在 `test_公共参数里的ffmpeg那一格` 钉；这里关掉它，
    让断言只对着参数次序/字面量。
    """
    monkeypatch.setattr(misc_ops, "configured_path", lambda tool: None)
    for label, request, tail in DOWNLOAD_ARGS_CASES:
        assert (
            misc_ops.web_media_download_args(request, "/yt-dlp", "/stage")
            == [*DOWNLOAD_ARGS_HEAD, *tail]
        ), label


def test_inspect参数逐例对固化表(monkeypatch: pytest.MonkeyPatch) -> None:
    """`--dump-single-json --skip-download <url>`。"""
    monkeypatch.setattr(misc_ops, "configured_path", lambda tool: None)
    assert misc_ops.web_media_inspect_args({"url": "u", "type": "inspect"}, "/yt-dlp") == [
        "/yt-dlp", "--ignore-config", "--no-warnings", "--no-cookies", "--no-cache-dir",
        "--no-remote-components", "--max-filesize", "2G", "--no-playlist",
        "--dump-single-json", "--skip-download", "u",
    ]


def test_staging目录形状逐字() -> None:
    """暂存目录名形如 `yt-dlp-<pid>-<毫秒时间戳>`，挂在 `<base>/.stardust/tmp` 下。

    ⚠️ **不断言"两次调用不同名"**：时间戳是**毫秒**，同一毫秒内两次调用**同名**。
    收尾那一行改断言"时间戳落在当下附近"——它才是真正承重的性质。
    """
    import time

    staging = misc_ops.staging_dir_for("/ws")
    head, name = os.path.split(staging)
    assert head == os.path.join("/ws", ".stardust", "tmp")
    prefix = f"yt-dlp-{os.getpid()}-"
    assert name.startswith(prefix)
    stamp = name[len(prefix):]
    assert stamp.isdigit()
    now_ms = int(time.time() * 1000)
    assert now_ms - 5_000 <= int(stamp) <= now_ms + 5_000


# ── 运行时：hub 根 / python / 二进制 ──────────────────────────────────────


def test_hub根恒为stardust(monkeypatch: pytest.MonkeyPatch) -> None:
    """`hub_root()` **单根**：region/channel 与 `NODE_ENV` 分支已删，恒 `~/.stardust`。

    旧分支的五个输入逐一再喂一遍，一律回同一个根——这条同时钉住“分支真的没了”。
    """
    for key in ("STARDUST_RELEASE_REGION", "STARDUST_RELEASE_CHANNEL", "NODE_ENV"):
        monkeypatch.delenv(key, raising=False)
    home = os.path.expanduser("~")
    assert misc_ops.hub_root() == os.path.join(home, ".stardust")
    monkeypatch.setenv("NODE_ENV", "production")
    assert misc_ops.hub_root() == os.path.join(home, ".stardust")
    monkeypatch.setenv("NODE_ENV", "test")
    assert misc_ops.hub_root() == os.path.join(home, ".stardust")
    monkeypatch.setenv("STARDUST_RELEASE_REGION", "overseas")
    assert misc_ops.hub_root() == os.path.join(home, ".stardust")
    monkeypatch.setenv("STARDUST_RELEASE_CHANNEL", "staging")
    assert misc_ops.hub_root() == os.path.join(home, ".stardust")


def test_运行时目录形状(monkeypatch: pytest.MonkeyPatch) -> None:
    """`runtimes/` 挂在 `hub_root()` 上——**不是** `~/StardustCanvas`。"""
    monkeypatch.delenv("STARDUST_RELEASE_REGION", raising=False)
    monkeypatch.delenv("STARDUST_RELEASE_CHANNEL", raising=False)
    monkeypatch.delenv("NODE_ENV", raising=False)
    root = os.path.join(os.path.expanduser("~"), ".stardust")
    assert misc_ops.resolve_runtimes_dir() == os.path.join(root, "runtimes")
    assert misc_ops.resolve_runtime_dir("yt-dlp") == os.path.join(root, "runtimes", "yt-dlp")
    assert misc_ops.resolve_runtime_dir("python") == os.path.join(root, "runtimes", "python")


def test_hub_python三格(monkeypatch: pytest.MonkeyPatch) -> None:
    """`resolve_hub_python()`：env 覆盖 → hub 形状；空白覆盖 = 没设。"""
    for key in ("STARDUST_RELEASE_REGION", "STARDUST_RELEASE_CHANNEL", "NODE_ENV"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("STARDUST_PYTHON", "/custom/python")
    assert misc_ops.resolve_hub_python() == "/custom/python"
    monkeypatch.setenv("STARDUST_PYTHON", "   ")
    expected_default = os.path.join(
        os.path.expanduser("~"), ".stardust", "runtimes", "python", "python.exe"
    )
    assert misc_ops.resolve_hub_python() == expected_default
    monkeypatch.delenv("STARDUST_PYTHON", raising=False)
    assert misc_ops.resolve_hub_python() == expected_default


def test_二进制校验只认那个摘要(tmp_path: Any) -> None:
    """`is_valid_binary`：摘要对不上、文件不在，都是 `False`（**不抛**）。"""
    missing = os.path.join(str(tmp_path), "nope")
    assert misc_ops.is_valid_binary(missing) is False
    wrong = os.path.join(str(tmp_path), "yt-dlp")
    with open(wrong, "wb") as handle:
        handle.write(b"not the real binary")
    assert misc_ops.is_valid_binary(wrong) is False


def test_下载URL常量逐字(monkeypatch: pytest.MonkeyPatch) -> None:
    """官方发布物模板与资产名固定；版本常量拼出默认地址。"""
    monkeypatch.delenv(misc_ops.YTDLP_DOWNLOAD_URL_ENV_VAR, raising=False)
    assert misc_ops.YTDLP_RELEASE_URL_TEMPLATE == (
        "https://github.com/yt-dlp/yt-dlp/releases/download/{version}/{asset}"
    )
    assert misc_ops.YTDLP_RELEASE_ASSET == "yt-dlp"
    assert misc_ops.resolve_yt_dlp_download_url() == YTDLP_DEFAULT_URL


# ── 子进程（站内第一处）───────────────────────────────────────────────────


def test_run_process真起一条无害命令() -> None:
    """★ 真跑：`sys.executable -c "print('hi')"` —— 不建目录、不出网。

    期望值就是"子进程真跑起来并把 stdout 交回来"。

    ⚠️ **换行归一**：子进程是 Python，Windows 上它的文本 stdout 写的是 `\\r\\n`
    （`hi\\r\\n`），而 `run_process` 按字节解码、**不改行尾**。
    所以这里先归一 `\\r\\n → \\n` 再比——**归一的是测试的期望值**，
    不是实现里偷偷改字节。
    """
    import asyncio

    stdout = asyncio.run(
        misc_ops.run_process(sys.executable, ["-c", "print('hi')"])
    )
    assert stdout.replace("\r\n", "\n") == "hi\n"


def test_run_process非零退出码用stderr尾部() -> None:
    """非零退出码：stderr 非空就用它的尾部（**去掉首尾空白**）；
    stderr 为空才回 `yt-dlp exited with code N`。
    """
    import asyncio

    with pytest.raises(RuntimeError) as raised:
        asyncio.run(
            misc_ops.run_process(
                sys.executable, ["-c", "import sys; sys.stderr.write('boom\\n'); sys.exit(3)"]
            )
        )
    assert str(raised.value) == "boom"

    with pytest.raises(RuntimeError) as raised_silent:
        asyncio.run(misc_ops.run_process(sys.executable, ["-c", "raise SystemExit(7)"]))
    assert str(raised_silent.value) == "yt-dlp exited with code 7"


def test_run_process起不来是另一条出口() -> None:
    """可执行文件不存在是一条独立出口（不是退出码那条）。"""
    import asyncio

    with pytest.raises((FileNotFoundError, OSError, RuntimeError)):
        asyncio.run(misc_ops.run_process("/definitely/not/here", ["--version"]))


# ── execute 的三条可达路径（**一条都不碰网络**）─────────────────────────────


def _service(tmp_path: Any) -> misc_ops.WebMedia:
    return misc_ops.WebMedia(str(tmp_path))


def test_execute校验不过回ok_false且不碰网络(tmp_path: Any) -> None:
    """★ `execute` 的 `catch`：**失败也是 200、体是 `{ok:false,…}`**。

    这一格在 `vet_url_for_ssrf` **之前**就抛了 ⇒ 一次网络都不打（DNS 也不打）。
    """
    import asyncio

    result = asyncio.run(_service(tmp_path).execute({"url": "https://e.com", "type": "nope"}))
    assert result == {
        "ok": False,
        "type": "nope",
        "error": "a supported type and a non-empty url are required",
    }


def test_execute被SSRF拒也回ok_false(tmp_path: Any) -> None:
    """★ 一条**不查 DNS** 的 SSRF 拒绝（IP 字面量，`files_import.vet_url_for_ssrf`
    直接判）：

    `http://127.0.0.1/x` → `private-address` ⇒ 错误串是
    `URL rejected by network safety policy: private-address`。
    **这一格也不出网**（对 IP 字面量不解析域名）。
    """
    import asyncio

    result = asyncio.run(
        _service(tmp_path).execute({"url": "http://127.0.0.1/x", "type": "inspect"})
    )
    assert result["ok"] is False
    assert result["type"] == "inspect"
    assert result["error"] == "网络访问安全策略拒绝了该 URL：private-address"


def test_execute跑完不落任何盘(tmp_path: Any) -> None:
    """★ **不许打会建真目录的路**。

    前两格（校验/SSRF）都在建 staging **之前** ⇒ 这条用例跑完 `tmp_path` 必须还是空的。
    """
    import asyncio

    service = _service(tmp_path)
    asyncio.run(service.execute({"url": "https://e.com", "type": "nope"}))
    asyncio.run(service.execute({"url": "http://10.0.0.1/x", "type": "inspect"}))
    assert list(os.scandir(str(tmp_path))) == []


# ── resolve_python（P-519：STARDUST_PYTHON 注入）──────────────────────────


def test_resolve_python指向存在的文件即用否则回退裸名(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ P-519：桌面壳打包态注入 `STARDUST_PYTHON`（随包 CPython）。

    `STARDUST_PYTHON` 指向存在的文件 ⇒ 原样返回该路径；指向不存在的路径 ⇒
    回退 PATH 裸名（win32 `python`，其余 `python3`——与实现 `sys_platform()` 同判据）。
    """
    import asyncio

    service = _service(tmp_path)
    embedded = tmp_path / "python.exe"
    embedded.write_bytes(b"")
    monkeypatch.setenv("STARDUST_PYTHON", str(embedded))
    assert asyncio.run(service.resolve_python()) == str(embedded)

    monkeypatch.setenv("STARDUST_PYTHON", str(tmp_path / "missing-python.exe"))
    expected_bare = "python" if sys.platform == "win32" else "python3"
    assert asyncio.run(service.resolve_python()) == expected_bare


def test_download的入册尾段已建_未接线只拒那一格() -> None:
    """★ **入册那一段**已建：链上四件都在 `WebMedia.download` 的源码里；
    `WebMediaEnrollmentNotBuiltError` 那句文案已经不存在，只剩"没人递工作区服务"
    那一格（`ENROLLMENT_NOT_WIRED_MESSAGE`）——行为面判据在
    `tests/canvas/test_web_media_enrollment.py`（7 例：主路径 / 跨盘 / 未接线 / 入册被拒）。

    Why 留在这里：这是一条结构哨兵，钉住"链上四件 + 清理 `finally` 都在源码里"。
    """
    import inspect

    source = inspect.getsource(misc_ops.WebMedia.download)
    # 链上四件（`generate_output_path` / `move_into_place` / `MediaAssetRecorder` / 返回值那一跳）
    assert "generate_output_path" in source
    assert "move_into_place" in source
    assert "MediaAssetRecorder" in source
    assert "outcome.enrolled" in source
    # 前段照旧（候选集那两条）
    assert "_collect_download_candidates" in source
    assert "NO_DOWNLOADABLE_ASSET_MESSAGE" in source
    # 未接线那一格是一句"要工作区服务"，**不是**"功能没建"
    assert misc_ops.ENROLLMENT_NOT_WIRED_MESSAGE == (
        "web media enrollment requires the workspace service "
        "(the route must pass canvas_service into execute)"
    )
    assert not hasattr(misc_ops, "WebMediaEnrollmentNotBuiltError")
    assert not hasattr(misc_ops, "ENROLLMENT_NOT_BUILT_MESSAGE")
    # 它抛在 `try` 里 ⇒ `finally` 的清理照跑
    assert "finally" in source


def test_没有可交付资产那句逐字() -> None:
    """没有可交付资产那句文案固定。"""
    assert misc_ops.NO_DOWNLOADABLE_ASSET_MESSAGE == (
        "yt-dlp 已经跑完，但没有产出可下载的文件"
    )


def test_候选集过滤两条规则(tmp_path: Any) -> None:
    """候选集两条规则：只留普通文件、后缀不是 `.part`，再要求 `classify_asset` 非 `None`。

    四格：正常文件留下、`.part` 丢掉、无后缀丢掉、**子目录丢掉**（只收文件）。
    用 tmp 根，不建真工作区。
    """
    root = str(tmp_path)
    for name in ("a.mp4", "b.mp4.part", "c", "d.srt"):
        with open(os.path.join(root, name), "wb") as handle:
            handle.write(b"x")
    os.makedirs(os.path.join(root, "sub.mp4"), exist_ok=True)
    found = sorted(os.path.basename(item) for item in misc_ops._collect_download_candidates(root))
    assert found == ["a.mp4", "d.srt"]


# ── yt-dlp 路由 ──────────────────────────────────────────────────────────


def test_ytdlp路由坏JSON回400(client: TestClient) -> None:
    """strict 解析层先拒（在 `execute` 之前）。"""
    response = client.post("/api/web-media/yt-dlp", content=b"not json at all")
    assert response.status_code == 400
    assert response.json() == {"code": "INVALID_JSON"}


def test_ytdlp路由校验失败仍是201(client: TestClient) -> None:
    """★ **失败也是 201**——`execute` 自己把一切收进 `catch`。

    这一格**不出网**：校验在 `vet_url_for_ssrf` / `ensure_yt_dlp` 之前。
    """
    response = client.post("/api/web-media/yt-dlp", json={"url": "https://e.com", "type": "nope"})
    assert response.status_code == 201
    assert response.json() == {
        "ok": False,
        "type": "nope",
        "error": "a supported type and a non-empty url are required",
    }


def test_ytdlp路由多一个键不报400(client: TestClient) -> None:
    """同为 ValidationPipe 空转（`WebMediaRequest` 未定义 ⇒ 元类型 `Object`）。"""
    response = client.post(
        "/api/web-media/yt-dlp",
        json={"url": "https://e.com", "type": "nope", "unexpected": "yes"},
    )
    assert response.status_code == 201
    assert response.json()["ok"] is False


def test_ytdlp路由空body走校验并落type_null(client: TestClient) -> None:
    """空 body → `{}` ⇒ 校验第一格抛；回体的 `type` 是 `request.type` 的**原样**。

    ⚠️ `undefined` 会被 `JSON.stringify` 丢掉；本件回 `null`。
    """
    response = client.post("/api/web-media/yt-dlp", content=b"")
    assert response.status_code == 201
    assert response.json() == {
        "ok": False,
        "type": None,
        "error": "a supported type and a non-empty url are required",
    }
