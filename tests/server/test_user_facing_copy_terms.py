"""P-142 红测：用户可见文案禁用开发术语，必须写中文人话。

## 用户反馈

> 「这个也是问题 **前端显示要让人看懂**」
> 「名字要 kebab case 又是什么？？？」

## 覆盖的两面

1. **memory 路由的错误体**——用户直接看到的那句（名称校验两道判据）；
2. **归档面板文案**——`web/src/archive/archiveConstants.ts` 里导出的用户可见常量。

## 判据

- `DEVELOPER_TERMS`（开发术语黑名单）在用户可见串里**一个都不许出现**；
- 用户可见串必须含中文（不允许整段英文开发话）。

匹配前先**归一化**，同义改写也要命中：小写、`-`／`_`／`/`／`.`／`—` 统一成
空格、折叠空白；再比一遍"去空格紧凑形"（`kebab case` / `kebab-case` /
`kebab_case` / `kebab/case` / `kebab.case` / `kebab—case` / `kebabcase` 都算
同一个术语；`path-traversal`、`auto stripped` 同理）。术语表同时收语义变体：
`dash-case`、`hyphen-separated`、`slug`、`短横线命名`、`令牌无效`。

## 覆盖边界（别把注释/日志算进用户可见面）

- memory 这一面**走真实 HTTP 响应**（`TestClient`），不扫源码——注释与日志天然不在内；
- 归档这一面**反向枚举** `archiveConstants.ts` 里**所有** `export const … =` 的
  字符串导出（双引号／单引号／反引号都认），只对 `_API_PATH` / `_KEY` / `_CODE`
  这类**显式非 UI 后缀**豁免；源码注释、类型名、接口路径常量都不算。

## 当前红点

`_validate_name` 的 `(kebab-case, 1-64 chars)` 与 `_assert_controller_name` 的
`(lowercase kebab-case; type prefix like "user_" auto-stripped)` 直接透出。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

import pytest

from tests.server.test_memory_routes import _client, _write_body

# 开发术语黑名单：点名的四类 ＋ 同句里的 `auto-stripped`，再加语义/写法变体
# （`dash-case` / `hyphen-separated` / `slug` / `kebab.case` / `kebab—case` /
# 中文术语 `短横线命名` / `令牌无效`）。匹配前统一归一化，见 `_normalise_text`。
DEVELOPER_TERMS: Final[tuple[str, ...]] = (
    "kebab-case",
    "kebab.case",
    "kebab—case",
    "dash-case",
    "hyphen-separated",
    "slug",
    "path traversal",
    "json",
    "token",
    "auto-stripped",
    "短横线命名",
    "令牌无效",
)

CJK_RE = re.compile(r"[一-鿿]")

ARCHIVE_CONSTANTS_PATH = (
    Path(__file__).resolve().parents[2] / "web" / "src" / "archive" / "archiveConstants.ts"
)

# 反向枚举：所有 `export const NAME = "…" | '…' | `…`;` 的字符串值。
_STRING_EXPORT_RE: Final[re.Pattern[str]] = re.compile(
    r"export\s+const\s+(?P<name>[A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*"
    r'(?:"(?P<double>(?:[^"\\]|\\.)*)"'
    r"|'(?P<single>(?:[^'\\]|\\.)*)'"
    r"|`(?P<template>(?:[^`\\]|\\.)*)`)"
    r"\s*;",
    re.DOTALL,
)

# 显式非 UI 后缀：程序用常量，不进用户可见面。
_NON_UI_SUFFIXES: Final[tuple[str, ...]] = ("_API_PATH", "_KEY", "_CODE")

# 术语归一化：`-`／`_`／`/`／`.`／`—` 一律当分隔符
# （`kebab-case` ≡ `kebab case` ≡ `kebab/case` ≡ `kebab.case` ≡ `kebab—case`）。
_TERM_SEPARATOR_RE: Final[re.Pattern[str]] = re.compile(r"[-_/.—]+")
_WHITESPACE_RE: Final[re.Pattern[str]] = re.compile(r"\s+")


def _normalise_text(text: str) -> tuple[str, str]:
    """归一化两型：`(分隔写法, 去空格紧凑写法)`。

    - `kebab-case` → (`"kebab case"`, `"kebabcase"`)
    - `kebab.case` / `kebab—case` → 同上
    - `path-traversal` → (`"path traversal"`, `"pathtraversal"`)
    - `auto stripped` → (`"auto stripped"`, `"autostripped"`)

    Why 再比紧凑形：用户/实现可能把分隔符整个省掉（`kebabcase`）——只比带空格的
    形态会漏掉这一类同义改写。
    """
    spaced = _WHITESPACE_RE.sub(
        " ", _TERM_SEPARATOR_RE.sub(" ", text.lower())
    ).strip()
    return spaced, spaced.replace(" ", "")


def _term_violations(label: str, text: str) -> list[str]:
    """回该串命中的开发术语（归一化后比较，同义改写同样命中）。"""
    spaced_text, compact_text = _normalise_text(text)
    violations: list[str] = []
    seen_terms: set[str] = set()
    for term in DEVELOPER_TERMS:
        spaced_term, compact_term = _normalise_text(term)
        # `kebab-case` / `kebab.case` / `kebab—case` 归一化后是同一个术语，
        # 只报一次，避免同一处刷三条重复违规。
        if spaced_term in seen_terms:
            continue
        seen_terms.add(spaced_term)
        if spaced_term in spaced_text or compact_term in compact_text:
            violations.append(f"{label}: 含开发术语 {term!r} → {text!r}")
    return violations


def _archive_user_copy() -> dict[str, str]:
    """反向枚举 `archiveConstants.ts` 里所有字符串导出（注释天然不在内）。

    Why 反向枚举：正向白名单后缀会漏掉新加的 UI 常量（新增一种后缀就静默不扫）。
    这里默认"所有导出字符串都是 UI"，只对显式非 UI 后缀（`_API_PATH` / `_KEY` /
    `_CODE`）豁免——漏扫比误扫更危险。
    """
    source = ARCHIVE_CONSTANTS_PATH.read_text(encoding="utf-8")
    copies: dict[str, str] = {}
    for match in _STRING_EXPORT_RE.finditer(source):
        name = match.group("name")
        if name.endswith(_NON_UI_SUFFIXES):
            continue
        value = match.group("double")
        if value is None:
            value = match.group("single")
        if value is None:
            value = match.group("template")
        copies[name] = value
    return copies


def test_记忆名称校验错误体_不出现开发术语且是中文(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """两道判据（控制器 ↦ store）的 400 消息都必须是人话。

    取四条真响应：写／读／删各覆盖两道判据的命中格（`Alpha` ↦ 控制器，
    `a_b` ↦ store——控制器收 `_`、store 不收）。
    """
    client, _hub_dir, _project_dir = _client(tmp_path, monkeypatch)

    responses = {
        "POST /api/memory name=Alpha（控制器尺子）": client.post(
            "/api/memory", json=_write_body(name="Alpha")
        ),
        "POST /api/memory name=a_b（store 尺子）": client.post(
            "/api/memory", json=_write_body(name="a_b")
        ),
        "GET /api/memory/user/Alpha（控制器尺子）": client.get(
            "/api/memory/user/Alpha"
        ),
        "DELETE /api/memory/user/a_b（store 尺子）": client.delete(
            "/api/memory/user/a_b"
        ),
    }

    violations: list[str] = []
    for label, response in responses.items():
        assert response.status_code == 400, f"{label}: 期望 400，实际 {response.status_code}"
        message = response.json().get("message")
        assert isinstance(message, str) and message, f"{label}: 错误体缺 message"
        violations.extend(_term_violations(label, message))
        if not CJK_RE.search(message):
            violations.append(f"{label}: 缺中文人话 → {message!r}")

    assert violations == [], "\n".join(violations)


def test_归档面板用户可见文案_不出现开发术语且是中文() -> None:
    """归档面板的**所有字符串导出**全部过黑名单。

    先断言扫到了 UI 串（否则文件改名或正则失灵会让这个测试假绿）；再用
    "逐条无术语"把每一串钉住，不设条数门槛（门槛会掩盖新增常量没被扫到）。
    """
    copies = _archive_user_copy()

    assert copies, (
        f"归档面板一个字符串导出都没扫到（检查 {ARCHIVE_CONSTANTS_PATH} 与正则）"
    )

    violations: list[str] = []
    for name, text in sorted(copies.items()):
        violations.extend(_term_violations(name, text))
        if not CJK_RE.search(text):
            violations.append(f"{name}: 缺中文人话 → {text!r}")

    assert violations == [], "\n".join(violations)


def test_术语匹配_同义改写也要命中() -> None:
    """黑名单的牙口：分隔符换写法、大小写、整个省掉分隔符、语义变体，都算命中。

    只断当前字面（`kebab-case`）的话，把消息改成 `kebab case`／`kebab.case`／
    `dash-case`／`短横线命名` 就能绕过——那正是本测试要堵的假绿。
    """
    variants = (
        "kebab-case",
        "Kebab-Case",
        "kebab case",
        "kebab_case",
        "kebab/case",
        "kebab.case",
        "kebab—case",
        "kebabcase",
        "dash-case",
        "dash case",
        "hyphen-separated",
        "hyphen separated",
        "slug",
        "slugified name",
        "path traversal",
        "path-traversal",
        "path_traversal",
        "path/traversal",
        "path.traversal",
        "pathtraversal",
        "auto-stripped",
        "auto stripped",
        "auto_stripped",
        "autostripped",
        "JSON",
        "json",
        "token",
        "短横线命名",
        "令牌无效",
    )
    for text in variants:
        assert _term_violations("probe", text) != [], f"同义改写漏网：{text!r}"

    # 反面对照：中文人话（含用户可见的示例名）不许被误伤。
    clean = "名称只能用小写字母、数字和短横线，例如 my-notes"
    assert _term_violations("probe", clean) == []
