r"""M1-a · @提及文件搜索 —— `MentionSearch`。

连同它依赖的 `scoreMatch`/`subsequenceScore`/`classifyKind`/`composeMatchers`
与 `ignore` 包（`import_ignore.default`）。

## 行为要点

1. **缓存**：`getOrScanCache`——TTL 30s、最多 8 个条目、满时
   淘汰**最旧插入**的那条；命中**不**刷新插入序（JS `Map.get` 不动序，Python
   `dict.get` 同理）。键 = **原始** workspace 字符串（`getOrScan` 直接传原始串，
   不是 `path.resolve` 之后的值——两个不同拼法指同一目录 = 两条缓存）。
2. **遍历**：深度 ≤8、文件 ≤5000（超限 `truncated`）、
   `ALWAYS_EXCLUDED_DIRS` 整棵跳过、符号链接不跟；每级 `.gitignore` 与父级
   **OR 合成**（`composeMatchers`），判的是**根相对路径**
   （目录带尾 `/`）——嵌套 `.gitignore` 里以 `/` 开头的 pattern 也锚在根，
   这是本模块的合成形状，保持不"修"。
3. **排序**：空查询 = mtime 降序（stat 失败按 0）+ `path` 平序；有查询 = score
   降序 + `path` 平序。平分走 `localeCompare`——本模块用码位序，大小写混排
   会差（记录为已知差异；用例用小写名）。
4. **mtime**：`Math.floor(stat.mtimeMs)`——**整数毫秒**；
   stat 失败 → 键**整个不出现**（`undefined` 被 `JSON.stringify` 丢掉）。
5. **截断 flag**：`truncated` 恒随结果出。

## gitignore 匹配器：`ignore` 的等价实现

本模块的 `GitIgnoreMatcher` 以 `ignore` 包的判据为准（`import_ignore.default()`
无参工厂 = `ignorecase: true`），**整份对齐**（REPLACERS 流水线 + `_testOne` 的
negative-rule 跳跃逻辑 + `_t` 的父目录先判递归），而不是"手写一个 gitignore
子集"——否则那个包的尾空白反斜杠转义 / `**` / 区间表那些角落全都会各漂一点。

**证据**：`tests/fixtures/gitignore_truth_table.json` 是用**同一套解析语义的真跑产物**
对同一批 (pattern, path) 生成的布尔真值表，`test_mention_search.py`
逐格核对。行为以它为准，本实现与它不一致就是错。
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import stat as stat_module
import time
from typing import Any, Callable

from canvas import internal_storage
from canvas.files_read_service import classify_kind
from canvas.value_semantics import trim_text
# Why 借这一支：Node 在 Windows 上把一切 reparse point 判成 symbolic link，
# Python 的 `S_ISLNK` 只认前者——`scanProjectAssets` 的 `anchorStat.isSymbolicLink()`
# 要的是 Node 语义，upload_commit 已经把这个等价物做对并测过
# （含 `mklink /J` 联结实弹），另写一份迟早分叉。
from canvas.upload_commit import _is_symlink_stat

logger = logging.getLogger(__name__)

# ── 常量（名字与值固定）───────────────────────────────────────────────

ALWAYS_EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        "node_modules",
        "dist",
        "build",
        ".git",
        ".next",
        ".turbo",
        *internal_storage.INTERNAL_DIR_NAMES,
    }
)
MAX_DEPTH = 8
MAX_FILES = 5000
DEFAULT_LIMIT = 50
MAX_LIMIT = 100
CACHE_TTL_MS = 30000
MAX_CACHE_ENTRIES = 8


# ── 打分 ──────────────────────────────────────────────────────────────

def subsequence_score(target: str, query: str) -> int:
    """`subsequenceScore`：子序列匹配打分。"""
    target_lower = target.lower()
    query_lower = query.lower()
    if len(query_lower) == 0:
        return 0
    if len(query_lower) > len(target_lower):
        return 0
    target_index = 0
    query_index = 0
    score = 0
    last_match_index = -2
    skipped = 0
    while target_index < len(target_lower) and query_index < len(query_lower):
        if target_lower[target_index] == query_lower[query_index]:
            score += 10
            if target_index == 0:
                score += 5
            if target_index > 0:
                previous = target_lower[target_index - 1]
                if previous in ("/", "-", "_", "."):
                    score += 3
            if target_index == last_match_index + 1:
                score += 2
            last_match_index = target_index
            query_index += 1
        else:
            skipped += 1
        target_index += 1
    if query_index < len(query_lower):
        return 0
    return score - skipped


def score_match(target: str, query: str) -> int:
    """`scoreMatch`：全路径分 + basename 分（非负）。"""
    if not query:
        return 0
    path_score = subsequence_score(target, query)
    if path_score <= 0:
        return 0
    last_slash = target.rfind("/")
    basename = target[last_slash + 1 :] if last_slash >= 0 else target
    base_score = subsequence_score(basename, query)
    return path_score + max(0, base_score)


def to_posix(path_text: str) -> str:
    """`toPosix2`：Windows 分隔符 → `/`。"""
    return path_text.replace(os.sep, "/") if os.sep != "/" else path_text


# ── gitignore 匹配器：ignore 的等价实现 ──────────────────────────

# 以下 REPLACERS 流水线按 `ignore` 包的同名规则逐条实现。
# JS 的 String.replace 对全局正则逐处替换、replacer 拿到的 match 是**当前累计串**
# 上的匹配（prev.reduce 形状）；Python 的 re.sub 同形。
# 每条 replacer 都用函数形式，绕开 Python 替换串里反斜杠的转义歧义。

_REGEX_TEST_BLANK_LINE = re.compile(r"^\s+$")
_REGEX_INVALID_TRAILING_BACKSLASH = re.compile(r"(?:[^\\]|^)\\$")
_REGEX_REPLACE_LEADING_EXCAPED_EXCLAMATION = re.compile(r"^\\!")
_REGEX_REPLACE_LEADING_EXCAPED_HASH = re.compile(r"^\\#")

# 3.2 节「区间表」：区间表 `([0-z])-([0-z])` 无序区间（如 z-a）在 gitignore 里合法、
# 在正则里致命——剔除成空。
_REGEX_REGEXP_RANGE = re.compile(r"([0-z])-([0-z])")


def _sanitize_range(match: re.Match[str]) -> str:
    start, end = match.group(1), match.group(2)
    return match.group(0) if ord(start) <= ord(end) else ""


def _clean_range_backslash(slashes: str) -> str:
    return slashes[: len(slashes) - len(slashes) % 2]


def _replacer_escape_metacharacters(match: re.Match[str]) -> str:
    return "\\" + match.group(0)


def _replacer_question_mark(_match: re.Match[str]) -> str:
    return "[^/]"


def _replacer_slash(_match: re.Match[str]) -> str:
    return "\\/"


def _replacer_leading_globstar(_match: re.Match[str]) -> str:
    return "^(?:.*\\/)?"


def _replacer_trailing_whitespace(match: re.Match[str]) -> str:
    group1, group2 = match.group(1), match.group(2)
    return group1 + (" " if group2.startswith("\\") else "")


def _replacer_backslash_space(match: re.Match[str]) -> str:
    group1 = match.group(1)
    return group1[: len(group1) - len(group1) % 2] + " "


def _replacer_starting(pattern: str, match: re.Match[str]) -> str:
    # 判据：pattern 里没有非末位的 `/` ⇒ `(?:^|\\/)`；否则 `^`（闭包拿原 pattern）。
    return "(?:^|\\/)" if not re.search(r"\/(?!$)", pattern) else "^"


def _replacer_two_globstars(match: re.Match[str]) -> str:
    # `index.js` 里判前导注释长度的那一句：`index + 6 < str.length`——`\/\*\*` 是 6 个字符，
    # 后面还有东西 = `/**/` 情形（零或多个目录），否则是尾 `/**`（目录内一切）。
    if match.start() + 6 < len(match.string):
        return "(?:\\/[^\\/]+)*"
    return "\\/.+"


def _replacer_intermediate_wildcards(match: re.Match[str]) -> str:
    prefix, stars = match.group(1), match.group(2)
    unescaped = stars.replace("\\*", "[^\\/]*")
    return prefix + unescaped


def _replacer_unescape_before_meta(match: re.Match[str]) -> str:
    return "\\"


def _replacer_unescape_double(_match: re.Match[str]) -> str:
    return "\\"


def _replacer_range(match: re.Match[str]) -> str:
    lead_escape, range_body, end_escape, close = (
        match.group(1),
        match.group(2),
        match.group(3),
        match.group(4),
    )
    if lead_escape == "\\":
        return f"\\[{range_body}{_clean_range_backslash(end_escape)}{close}"
    if close == "]":
        if len(end_escape) % 2 == 0:
            return f"[{_REGEX_REGEXP_RANGE.sub(_sanitize_range, range_body)}{end_escape}]"
        return "[]"
    return "[]"


def _replacer_ending(match: re.Match[str]) -> str:
    text = match.group(0)
    if text.endswith("/"):
        return text + "$"
    return text + "(?=$|\\/$)"


def _replacer_trailing_wildcard(match: re.Match[str]) -> str:
    prefix = match.group(1) or ""
    if prefix:
        # `^` 或 `\/` 打头：`/*` 不许匹配空、`abc/*` 不许匹配 `abc/`。
        return f"{prefix}[^/]+(?=$|\\/$)"
    return "[^/]*(?=$|\\/$)"


# `index.js` 的规则替换表：REPLACERS 的 (正则, replacer) 对，**次序承重**。
_REPLACERS: list[tuple[re.Pattern[str], Any]] = [
    (re.compile(r"^﻿"), lambda _match: ""),
    (re.compile(r"((?:\\\\)*?)(\\?\s+)$"), _replacer_trailing_whitespace),
    (re.compile(r"(\\+?)\s"), _replacer_backslash_space),
    (re.compile(r"[\\$.|*+(){^]"), _replacer_escape_metacharacters),
    (re.compile(r"(?!\\)\?"), _replacer_question_mark),
    (re.compile(r"^\/"), lambda _match: "^"),
    (re.compile(r"\/"), _replacer_slash),
    (re.compile(r"^\^*\\\*\\\*\\\/"), _replacer_leading_globstar),
    (re.compile(r"^(?=[^^])"), None),  # 占位：需要原 pattern，make_regex 里特判
    (re.compile(r"\\\/\\\*\\\*(?=\\\/|$)"), _replacer_two_globstars),
    (re.compile(r"(^|[^\\]+)(\\\*)+(?=.+)"), _replacer_intermediate_wildcards),
    (re.compile(r"\\\\\\(?=[$.|*+(){^])"), _replacer_unescape_before_meta),
    (re.compile(r"\\\\"), _replacer_unescape_double),
    (re.compile(r"(\\)?\[([^\]/]*?)(\\*)($|\])"), _replacer_range),
    (re.compile(r"(?:[^*])$"), _replacer_ending),
    (re.compile(r"(\^|\\\/)?\\\*$"), _replacer_trailing_wildcard),
]

_REGEX_CACHE: dict[str, re.Pattern[str]] = {}


def _make_regex(pattern: str) -> re.Pattern[str]:
    """`index.js` 里把 pattern 编译成正则的那一步（带忽略大小写参数）。"""
    cached = _REGEX_CACHE.get(pattern)
    if cached is not None:
        return cached
    source = pattern
    for index, (matcher, replacer) in enumerate(_REPLACERS):
        if index == 8:
            # `starting` 那一条的 replacer 要读**原 pattern**（`index.js` 里处理起始锚点的那一段
            # 的 `this`），其余 replacer 只读 match。
            source = matcher.sub(lambda match: _replacer_starting(pattern, match), source)
            continue
        source = matcher.sub(replacer, source)
    compiled = re.compile(source, re.IGNORECASE)
    _REGEX_CACHE[pattern] = compiled
    return compiled


class _IgnoreRule:
    """`index.js` 的忽略规则对象。"""

    def __init__(
        self, origin: str, pattern: str, negative: bool, regex: re.Pattern[str]
    ) -> None:
        self.origin = origin
        self.pattern = pattern
        self.negative = negative
        self.regex = regex


class GitIgnoreMatcher:
    """`ignore` 工厂的无参默认实例（`ignorecase: true`）的等价实现。

    判据 `ignores(path)`：整份 `_testOne`（negative-rule 跳跃逻辑，index.js
    的单条忽略判定）+ 父目录链判定（父目录先判、被忽略的父目录下不可再取回）。
    """

    def __init__(self) -> None:
        self._rules: list[_IgnoreRule] = []
        self._cache: dict[str, tuple[bool, bool]] = {}

    def _check_pattern(self, pattern: Any) -> bool:
        r"""`index.js` 的假值规则判定：**假值**（空串）/纯空白/坏尾反斜杠/`#` 开头
        → 不是规则。头一个 `pattern &&` 是承重的：空行 `""` 是假值——放进流水线
        会生成 `(?:^|\/)` 那种"匹配一切"的正则（这里踩过，真跑抓出）。"""
        return bool(
            pattern
            and isinstance(pattern, str)
            and not _REGEX_TEST_BLANK_LINE.match(pattern)
            and not _REGEX_INVALID_TRAILING_BACKSLASH.search(pattern)
            and not pattern.startswith("#")
        )

    def _create_rule(self, pattern: str) -> _IgnoreRule:
        r"""index.js：`!` 前缀 = 取回规则；`\!`/`\#` 逃逸解回。"""
        origin = pattern
        negative = False
        if pattern.startswith("!"):
            negative = True
            pattern = pattern[1:]
        pattern = _REGEX_REPLACE_LEADING_EXCAPED_EXCLAMATION.sub("!", pattern)
        pattern = _REGEX_REPLACE_LEADING_EXCAPED_HASH.sub("#", pattern)
        return _IgnoreRule(origin, pattern, negative, _make_regex(pattern))

    def add(self, text: str) -> "GitIgnoreMatcher":
        """`index.js` 的规则挂载：按 CRLF/LF 切行、逐条挂规则；挂了新规则才清缓存。"""
        added = False
        for line in re.split(r"\r?\n", text):
            if self._check_pattern(line):
                self._rules.append(self._create_rule(line))
                added = True
        if added:
            self._cache = {}
        return self

    def _test_one(self, path: str, check_unignored: bool) -> tuple[bool, bool]:
        """`index.js` 的忽略/取回两表：`(ignored, unignored)`。"""
        ignored = False
        unignored = False
        for rule in self._rules:
            negative = rule.negative
            if (unignored == negative and ignored != unignored) or (
                negative and not ignored and not unignored and not check_unignored
            ):
                continue
            if rule.regex.search(path) is not None:
                ignored = not negative
                unignored = negative
        return ignored, unignored

    def _t(
        self,
        path: str,
        check_unignored: bool,
        slices: list[str] | None,
    ) -> tuple[bool, bool]:
        """`index.js` 的父目录继承规则：父目录链先判；父被忽略则子继承（不可取回）。"""
        if path in self._cache:
            return self._cache[path]
        if slices is None:
            slices = path.split("/")
        slices.pop()
        if not slices:
            result = self._test_one(path, check_unignored)
            self._cache[path] = result
            return result
        parent = self._t("/".join(slices) + "/", check_unignored, slices)
        result = parent if parent[0] else self._test_one(path, check_unignored)
        self._cache[path] = result
        return result

    def ignores(self, path: str) -> bool:
        """本类 `ignores` 的判据。"""
        return self._t(path, False, None)[0]


def _load_gitignore(root: str) -> GitIgnoreMatcher:
    """`loadGitignore`：根 `.gitignore` 缺失/读不出 → 空匹配器。"""
    matcher = GitIgnoreMatcher()
    try:
        with open(os.path.join(root, ".gitignore"), encoding="utf-8") as handle:
            matcher.add(handle.read())
    except OSError:
        pass
    return matcher


def _extend_ignore(parent: GitIgnoreMatcher, directory: str) -> GitIgnoreMatcher:
    """`extendIgnore`：目录级 `.gitignore` 与父级 OR 合成；
    没有/空 → 原样回父级（**同一个实例**，调用方可按身份判等）。"""
    try:
        with open(os.path.join(directory, ".gitignore"), encoding="utf-8") as handle:
            local_text = handle.read()
    except OSError:
        return parent
    # `!local.trim()` 的空白集走 `trim_text`。
    if not trim_text(local_text):
        return parent
    local_matcher = GitIgnoreMatcher().add(local_text)
    return _ComposedMatcher(parent, local_matcher)


class _ComposedMatcher:
    """`composeMatchers`：两个匹配器的 OR。只实现
    `walk` 用到的那一个方法（`ignores`）——其余五个方法在职责上只是 no-op 壳，
    服务体一个都不调，不实现。"""

    def __init__(self, first: GitIgnoreMatcher, second: GitIgnoreMatcher) -> None:
        self._first = first
        self._second = second

    def ignores(self, path: str) -> bool:
        return self._first.ignores(path) or self._second.ignores(path)


# ── 搜索服务 ────────────────────────────────────────────────────────────

Entry = dict[str, Any]
"""扫描条目：`{scannedAt, files: [{name, path}], root, truncated}`。"""


class MentionSearch:
    """`MentionSearch`。

    实例 = 一张 8 条目的 LRU 缓存。路由层用模块级单例
    （`get_mention_search_service()`）；测试各自建新实例。
    """

    def __init__(self) -> None:
        self.cache: dict[str, Entry] = {}
        self.project_asset_cache: dict[str, Entry] = {}

    async def search(
        self,
        workspace: str,
        query: str | None,
        limit: int | float | None,
        is_aborted: Callable[[], Any] | None = None,
    ) -> dict[str, Any]:
        """`search`。`is_aborted` 是**可 await** 的（路由层给
        `request.is_disconnected`，是个协程）。"""
        capped_limit = max(1, min(int(limit) if limit else DEFAULT_LIMIT, MAX_LIMIT))
        entry = await self._get_or_scan(workspace, is_aborted)
        return await self._search_entry(entry, query or "", capped_limit, True, is_aborted)

    async def _search_entry(
        self,
        entry: Entry,
        query: str,
        capped_limit: int,
        match_relative_path: bool,
        is_aborted: Callable[[], Any] | None = None,
    ) -> dict[str, Any]:
        """`searchEntry`。"""
        # `query.trim()` 是 **JS 的 trim**（白名单窄于 Python strip），
        # 用 `trim_text`（机械闸：裸 strip 每一处都要核空白集判据）。
        trimmed = trim_text(query)
        if not trimmed:
            files_with_mtime: list[dict[str, Any]] = []
            # Why 整批：逐个 stat 是循环 I/O；一次线程跳转拿全，别一个文件开一次线程。
            stat_results = await asyncio.to_thread(
                lambda: [
                    _stat_or_none(os.path.join(entry["root"], file["path"]))
                    for file in entry["files"]
                ]
            )
            for file, stat_result in zip(entry["files"], stat_results):
                item = dict(file)
                if stat_result is not None:
                    item["mtimeMs"] = stat_result.st_mtime_ns // 1_000_000
                files_with_mtime.append(item)
            files_with_mtime.sort(key=lambda item: (-(item.get("mtimeMs") or 0), item["path"]))
            selected_files = files_with_mtime[:capped_limit]
        else:
            scored: list[tuple[dict[str, Any], int]] = []
            for file in entry["files"]:
                score = score_match(
                    file["path"] if match_relative_path else file["name"], trimmed
                )
                if score > 0:
                    scored.append((file, score))
            scored.sort(key=lambda pair: (-pair[1], pair[0]["path"]))
            selected_files = [
                {**file, "score": score}
                for file, score in scored[:capped_limit]
            ]
        items: list[dict[str, Any]] = []
        # Why 整批：这里同样在循环里 stat；一次线程跳转，别一个文件开一次线程。
        stat_results = await asyncio.to_thread(
            lambda: [
                None
                if "mtimeMs" in file
                else _stat_or_none(os.path.join(entry["root"], file["path"]))
                for file in selected_files
            ]
        )
        for file, stat_result in zip(selected_files, stat_results):
            item: dict[str, Any] = {
                "name": file["name"],
                "path": file["path"],
                "kind": classify_kind(file["name"]),
            }
            if "score" in file:
                item["score"] = file["score"]
            mtime_ms = file.get("mtimeMs")
            if mtime_ms is None and stat_result is not None:
                mtime_ms = stat_result.st_mtime_ns // 1_000_000
            if mtime_ms is not None:
                item["mtimeMs"] = mtime_ms
            items.append(item)
        return {"items": items, "truncated": entry["truncated"]}

    async def _get_or_scan(
        self, workspace: str, is_aborted: Callable[[], Any] | None
    ) -> Entry:
        """`getOrScan`：键 = 原始 workspace 串（不 resolve）。"""
        return await self._get_or_scan_cache(
            self.cache, workspace, lambda: self._scan_workspace(workspace, is_aborted)
        )

    def invalidate_project_assets(self, workspace: str) -> None:
        r"""`invalidateProjectAssets`：锚点变更后丢掉缓存的
        项目资产目录清单。键 = `path.resolve(workspace)`（与 `_get_or_scan_project_assets`
        同一个键），所以换一种拼法（`ws\.`）也删得掉同一条。"""
        self.project_asset_cache.pop(os.path.abspath(workspace), None)

    async def search_project_assets(
        self,
        workspace: str,
        query: str | None,
        limit: int | float | None,
        is_aborted: Callable[[], Any] | None = None,
    ) -> dict[str, Any]:
        """`searchProjectAssets`。

        Why 缓存与普通搜索**分开**：项目搜索不能挤掉常规
        file-search 条目——`project_asset_cache` 是一张独立的表。
        `matchRelativePath=false`：对**文件名**打分（锚点路径的目录段不是搜索面）。
        """
        capped_limit = max(1, min(int(limit) if limit else DEFAULT_LIMIT, MAX_LIMIT))
        entry = await self._get_or_scan_project_assets(workspace, is_aborted)
        return await self._search_entry(entry, query or "", capped_limit, False, is_aborted)

    async def _get_or_scan_project_assets(
        self, workspace: str, is_aborted: Callable[[], Any] | None
    ) -> Entry:
        """`getOrScanProjectAssets`：键 = `path.resolve(workspace)`。"""
        root = os.path.abspath(workspace)
        return await self._get_or_scan_cache(
            self.project_asset_cache,
            root,
            lambda: self._scan_project_assets(root, is_aborted),
        )

    async def _scan_project_assets(
        self, root: str, is_aborted: Callable[[], Any] | None
    ) -> Entry:
        """`scanProjectAssets`。

        只列 `<root>/.stardust/project-assets/` 里的**普通文件**（`Dirent.isFile()`
        不跟符号链接），跳过 `.tmp-relink`（`atomicRelink` 的临时名）。
        目录缺失 / 不是目录 / 是符号链接 → **空 entry**（不是报错——没锚定过
        的工作区是正常状态）。
        """
        anchor_path = internal_storage.internal_subpath(root, "project-assets")
        anchor_dir = str(anchor_path)
        anchor_relative = os.path.relpath(anchor_dir, root).replace(os.sep, "/")

        def _empty_entry() -> Entry:
            return {"scannedAt": _now_ms(), "files": [], "root": root, "truncated": False}

        if is_aborted is not None and await is_aborted():
            return _empty_entry()
        try:
            anchor_stat = os.lstat(anchor_dir)
            if not stat_module.S_ISDIR(anchor_stat.st_mode) or _is_symlink_stat(
                anchor_stat
            ):
                return _empty_entry()
        except OSError as error:
            if not isinstance(error, FileNotFoundError):
                logger.debug(
                    "project-asset-mention-search: failed to stat %s: %s",
                    anchor_dir,
                    error,
                )
            return _empty_entry()
        try:
            # Why: scandir 会真读盘，整批挪线程（先 list 收完再回事件循环）。
            entries = await asyncio.to_thread(lambda: list(os.scandir(anchor_dir)))
        except OSError as error:
            logger.debug(
                "project-asset-mention-search: failed to read %s: %s", anchor_dir, error
            )
            return _empty_entry()
        files: list[dict[str, str]] = []
        # Why 整批：循环里逐个 to_thread 会变成 N 次线程跳转；一次收全。
        is_files = await asyncio.to_thread(
            lambda: [
                entry.is_file(follow_symlinks=False) for entry in entries
            ]
        )
        for index, entry in enumerate(entries):
            if is_aborted is not None and await is_aborted():
                return _empty_entry()
            if (
                not is_files[index]
                or entry.name.endswith(".tmp-relink")
            ):
                continue
            files.append(
                {"name": entry.name, "path": f"{anchor_relative}/{entry.name}"}
            )
        return {"scannedAt": _now_ms(), "files": files, "root": root, "truncated": False}

    async def _get_or_scan_cache(
        self, cache: dict[str, Entry], key: str, scan: Callable[[], Any]
    ) -> Entry:
        """`getOrScanCache`。"""
        cached = cache.get(key)
        if cached is not None and _now_ms() - cached["scannedAt"] < CACHE_TTL_MS:
            return cached
        fresh = await scan()
        # 淘汰规则：**已存在的键**（哪怕过期）不触发淘汰；
        # 淘汰的是最旧**插入**的键（`keys().next()`）。
        if key not in cache and len(cache) >= MAX_CACHE_ENTRIES:
            oldest_key = next(iter(cache))
            cache.pop(oldest_key, None)
        cache[key] = fresh
        return fresh

    async def _scan_workspace(
        self, workspace: str, is_aborted: Callable[[], Any] | None
    ) -> Entry:
        """`scanWorkspace`。"""
        root = os.path.abspath(workspace)
        root_ignore = await asyncio.to_thread(_load_gitignore, root)
        files: list[dict[str, str]] = []
        truncated_ref = {"value": False}
        await self._walk(root, root, 0, root_ignore, files, truncated_ref, is_aborted)
        return {
            "scannedAt": _now_ms(),
            "files": files,
            "root": root,
            "truncated": truncated_ref["value"],
        }

    async def _walk(
        self,
        root: str,
        directory: str,
        depth: int,
        matcher: Any,
        out: list[dict[str, str]],
        truncated_ref: dict[str, bool],
        is_aborted: Callable[[], Any] | None,
    ) -> None:
        """`walk`。

        中止检查的粒度：进函数、每 readdir 前、**每个条目**之前
        ——中止时已收集的文件照常进结果（**部分结果**照常返回，还会被缓存）。
        FastAPI 侧 `is_aborted` = `request.is_disconnected`。
        """
        if is_aborted is not None and await is_aborted():
            return
        if len(out) >= MAX_FILES:
            truncated_ref["value"] = True
            return
        if depth > MAX_DEPTH:
            truncated_ref["value"] = True
            return
        try:
            # Why: scandir 会真读盘，整批挪线程（先 list 收完再回事件循环）。
            entries = await asyncio.to_thread(lambda: list(os.scandir(directory)))
        except OSError as error:
            logger.debug("mention-search: failed to read %s: %s", directory, error)
            return
        local_matcher = await asyncio.to_thread(_extend_ignore, matcher, directory)
        # Why: 循环里逐个 to_thread 会变成 N 次线程跳转；整批 stat 一次挪线程。
        entry_flags = await asyncio.to_thread(
            lambda: [
                (
                    entry.is_dir(follow_symlinks=False),
                    entry.is_file(follow_symlinks=False),
                )
                for entry in entries
            ]
        )
        is_dirs = [flag[0] for flag in entry_flags]
        is_files = [flag[1] for flag in entry_flags]
        for index, entry in enumerate(entries):
            if is_aborted is not None and await is_aborted():
                return
            if len(out) >= MAX_FILES:
                truncated_ref["value"] = True
                return
            name = entry.name
            if name in ALWAYS_EXCLUDED_DIRS:
                continue
            if entry.is_symlink():
                continue
            absolute = os.path.join(directory, name)
            relative = to_posix(os.path.relpath(absolute, root))
            if relative.startswith(".."):
                continue
            check_path = f"{relative}/" if is_dirs[index] else relative
            if relative and matcher_is_ignored(local_matcher, check_path):
                continue
            if is_dirs[index]:
                await self._walk(
                    root, absolute, depth + 1, local_matcher, out, truncated_ref, is_aborted
                )
            elif is_files[index]:
                out.append({"name": name, "path": relative})
        return None


def matcher_is_ignored(matcher: Any, path: str) -> bool:
    """`localMatcher.ignores(checkPath)` 的调用壳。

    Why 单独一层：`localMatcher` 可能是 `GitIgnoreMatcher` 或 `_ComposedMatcher`，
    两者都有 `ignores`——但合成匹配器是五个 no-op 壳 + 一个真 `ignores`，
    调用点只用 `ignores`，这里也一样。
    """
    return bool(matcher.ignores(path))


def _stat_or_none(path: str) -> os.stat_result | None:
    try:
        return os.stat(path)
    except OSError:
        return None


def _now_ms() -> int:
    return int(time.time() * 1000)


_service_instance: MentionSearch | None = None


def get_mention_search_service() -> MentionSearch:
    """路由层用的进程级单例。"""
    global _service_instance
    if _service_instance is None:
        _service_instance = MentionSearch()
    return _service_instance


__all__ = [
    "ALWAYS_EXCLUDED_DIRS",
    "CACHE_TTL_MS",
    "DEFAULT_LIMIT",
    "MAX_CACHE_ENTRIES",
    "MAX_DEPTH",
    "MAX_FILES",
    "MAX_LIMIT",
    "GitIgnoreMatcher",
    "MentionSearch",
    "get_mention_search_service",
    "score_match",
    "subsequence_score",
    "to_posix",
]
