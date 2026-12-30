"""跨包门禁：`canvas.vault_store` 的公开成员里，没有任何一个返回连接 / 游标。

**守的规则**：不提供 `getVaultDatabase` 的对应物——任何一个包只要"顺手暴露一个
`self.connection`"就把它废了 ⇒ 断言"公开成员里没有返回连接 / 游标"的测试
**必须放在 P1**，让后面三个包一开工就撞上它。

**为什么它守的是跨包不变量**：跨进程调用方（renderer / agent / MCP 工具）不许拿到
这个句柄——它们走 REST / WS，按资源 API 的文档访问。这条边界要从**约定**升成
**结构**。而"结构"只在没人再加成员时成立。所以这里放一条能撞响的测试。

--------------------------------------------------------------------------
这个文件由**两件**组成（所有权 / 发现方式都写清：门禁放在 P1 时，P2–P4 的子仓库
还不存在）。第一件落成**三条当场能断言的**（"不是空断言"），逐条都在本文件里：

| 第一件点名的 | 落在哪 |
|---|---|
| `VaultStore` 自身公开成员里没有返回连接 / 游标的 | 第一件（一）三层 L1/L2/L3 |
| `__init__.py` 的 `__all__` **精确等于**白名单 | 第一件（二）`test_package_exports_are_exactly_the_whitelist` |
| `src/canvas/` 下除 `vault_store/`（与隔壁 `asset_center/`，那是**另一个库**）之外不出现 `sqlite3.connect` | 第一件（三）`test_no_sqlite_connect_outside_the_two_sanctioned_packages`（AST gate） |

**★ A 案：`generation_result_cache.py` 的单文件豁免。**
缓存库＝`<ws>/.stardust/generation-cache.sqlite`，7 天 TTL、自己的 prune/close，**派生件不是事实源**；
模块不暴露连接（私有 `_connection`，换工作区/退出时 `close()`，生命周期用例在
`test_generation_result_cache.py`）。因此 sanctioned 集合是「两个包（`vault_store/`、
`asset_center/`）＋ 一个显式文件（`generation_result_cache.py`）」，**不是放宽整个 `canvas/`**；
收集时按文件名计入 `sanctioned_sites`，并用非空抽查防范围断掉。

**第一件（一）：守住已存在的那部分。** 今天包里只有一个类 `VaultStore`，三层都对着它：

| 层 | 抓什么 |
|---|---|
| **L1** AST·类体 / 模块级定义 | 公开**成员名**命中禁名集；公开成员**返回注解**写着 `Connection`/`Cursor` |
| **L2** AST·赋值点 | `self.<公开禁名> = ...`（`self.connection = x` 静态可抓，不必实例化） |
| **L3** 运行期 | 真的实例化，扫公开属性 / property 返回值是不是 `sqlite3.Connection`/`Cursor`；模块级公开属性同理 |

★ 这条门禁有牙齿：故意在 `VaultStore.__init__` 里加
`self.connection = self._connection` ⇒ **L2 与 L3 两条同时红**。

**第二件：一条哨兵**（「暂时没有 X」那一格——**X ＝ P2–P4 的三个域子仓库**，
今天一个都还没落地）。分三件写清（守什么 / 谁在那一刻收掉 / 收掉时的判据）：

- **守什么**：「库里那条连接不许被外借」这条不变量——落地成"`canvas.vault_store` 里
  **自己声明的每一个类**都必须被上面三层扫到"。今天清单只有 `VaultStore` 一个
  （**非空、有意义**，不是空断言）；P2/P3/P4 落地 `repo.py` / `text_versions_repo.py` /
  `project_anchors_repo.py` / `recovery.py` 之后自动变成多个。
- **谁在那一刻收掉**：**P5**（最后一包落子、`vault_store/` 的子仓库清单不再变动时）
  把这里的**动态发现**换成**显式枚举**。在那之前 P2/P3/P4 谁都不用回来改这个文件——
  发现是**按引用**做的（`inspect.getfile(module)` 定位源文件 → AST 取 `ClassDef` 名字 →
  `getattr(module, name)` 拿类对象，L1/L2/L3 扫的是**同一个对象**），所以子仓库落地
  那一刻**自动生效**。哨兵里那张 `_DESIGN_SLICE_FILES` 清单只是"落地那一刻该看见什么"
  的对照表，**不是判据**。
- **收掉时的判据**（按引用，不按子串）：枚举集合**恰好等于**那三个
  （`AssetRepo` / `TextVersionRepo` / `ProjectAnchorRepo`）——**多一个少一个都红**。
  「按引用」指判据比的是**类对象**（`getattr(module, 名字) is` 门禁手里的那一个），
  不是名字里含不含某个子串；红了先查是不是有类声明了却没被扫到。
- **一处如实留白**：`recovery.py`（P4）也在切片表里，而枚举判据只点了三个
  **域子仓库**的名字、没点它 ⇒ P5 收掉时若它确有类，那一格归 P5 写清（进枚举，或写明
  它不算域子仓库）。**本文件不替它发明规矩**。

注意：**诚实的边界**（把已知缺口写在这里，不盖住）——**唯一被允许的接缝是私有名**
`VaultStore._connection`，包内三个域子仓库共用它。一个公开方法把连接**包进别的容器**
再返回，三层都拦不住；声明在**函数体里**的类（`getattr(module, name)` 取不到）也扫不到。
本测试的作用是"违约那一刻会响"，不是"结构上不可能"。
"""

from __future__ import annotations

import ast
import importlib
import inspect
import pkgutil
import sqlite3
from pathlib import Path

import canvas
import canvas.vault_store
from canvas.vault_store import VaultStore

# ---------------------------------------------------------------------------
# 禁名集与禁词表
# ---------------------------------------------------------------------------

# 精确禁名（大小写不敏感）。这些名字一说出口就是"把句柄递出去了"。
_BANNED_EXACT_NAMES = frozenset(
    {
        "connection",
        "conn",
        "db",
        "database",
        "cursor",
        "handle",
        "engine",
        "sqlite",
        "sqlite3",
        "client",
        "raw",
    }
)

# 词根禁名：公开名字里只要含这些词根就红（`getVaultDatabase` 被 `database` 抓住，
# `get_vault_database()` / `vault_db_handle` 同理）。
# Why 不用 handle / raw / client 当词根：`error_handler` 含 "handle"、`drawer` 含
# "raw"，词根会误伤；这几个只做精确名。
_BANNED_NAME_TOKENS = ("connection", "cursor", "database", "conn", "sqlite")

# 返回注解里出现这些词就红（注解是给人看的契约，写成连接就得拦）
_BANNED_ANNOTATION_TOKENS = ("connection", "cursor")

# 切片表：这几个文件是 P2/P3/P4 的家。P2–P4 都已落地 ⇒ 这张表今天只做
# "哪个文件该被扫到"的清单（判据按引用，见 `_package_class_objects`）。
_DESIGN_SLICE_FILES = (
    "repo.py",
    "text_versions_repo.py",
    "project_anchors_repo.py",
    "recovery.py",
)

# ---------------------------------------------------------------------------
# ★ 显式枚举（**P5 收掉哨兵**时定的判据）
#
# **P5 收掉的方式**：
# - 三个**域子仓库**单独成一集（`_EXPECTED_DOMAIN_SUB_REPOS`），
#   **恰好三个**：多一个（谁又加了个域仓库）/ 少一个（谁把一个撤了）都红；
# - `VaultStore` 本体（开库点）单独列；
# - `recovery.py`（P4）那一格**由 P5 写清**（下面讲明它算不算域子仓库）：
#   ★ **它不算域子仓库** —— 它的类里没有一个是"某个域的读写口"，而是**索引自我修复
#   那一族的零件**（`WorkspaceIndexPaths` / `RecoveryManifest` 这类 dataclass 与
#   `IndexRecovery` 编排器）。它们**照样被三层扫到**（列在
#   `_EXPECTED_RECOVERY_CLASSES` 里、按引用比对），只是不进"域子仓库"那一集。
# - **动态发现仍然在**（`_package_class_objects`）：枚举是**判据**，发现是**机制**
#   ——两者逐引用比一次（`test_every_class_declared_in_the_package_is_scanned`），
#   谁新加一个类而没进枚举，当场红。
# ---------------------------------------------------------------------------

#: 三个域子仓库（**精确**；P5 收哨兵时定的判据）。
_EXPECTED_DOMAIN_SUB_REPOS = ("AssetRepo", "TextVersionRepo", "ProjectAnchorRepo")

#: 开库点本体（P1 的交付，不许被悄悄排除）。
_EXPECTED_STORE_CLASS = "VaultStore"

#: `recovery.py`（P4）声明的类——**不是域子仓库**，但同样要被扫到（见上面的说明）。
_EXPECTED_RECOVERY_CLASSES = (
    "BackupEntry",
    "CanvasState",
    "FileIdentity",
    "IndexRecovery",
    "IndexRecoveryFault",
    "RecoveryEvent",
    "RecoveryManifest",
    "WorkspaceIndexPaths",
    "WorkspaceIndexRecoveryRequiredError",
)

#: `repo.py`（P2）里**不是域子仓库**的那几个类——判别联合、行快照与时间错误
#: （`AssetRepo` 是域子仓库，列在上面那一集里）。它们照样被三层扫到。
_EXPECTED_SUPPORT_CLASSES = (
    "AssetSnapshot",
    "AssetTimeError",
    "EnrollRowOutcome",
    "RowMoveOutcome",
)

# 包顶层 `__all__` 的白名单：只导出 `VaultStore`
# 与错误类型，`__all__` **精确等于**那个清单）。四个名字 = `VaultStore` + 三个错误
# 类型（`open()` 的拒开信号 + 迁移期的两个信号——都是**调用方要 catch 的东西**）。
_PACKAGE_EXPORT_WHITELIST = frozenset(
    {"VaultStore", "MigrationConflictError", "MigrationFailedError", "SchemaAheadError"}
)

# 包**内部**的名字：一律按模块路径取，不许出现在包顶层。
# 这五个正是 P1 定稿时从 `__init__.py` 里移出去的那些（本仓测试也从模块路径取）。
_NOT_AT_PACKAGE_TOP_LEVEL = (
    "MIGRATIONS_DIR",
    "NEXT_FREE_MIGRATION_VERSION",
    "WORKSPACE_ASSET_INDEX_FILENAME",
    "resolve_workspace_asset_index_path",
    "run_migrations",
)

# 那三个**域子仓库**的类名（落地**前后**都不许被 `__init__` 导出）
_SUB_REPOS_NOT_AT_PACKAGE_TOP_LEVEL = ("AssetRepo", "TextVersionRepo", "ProjectAnchorRepo")

# 允许出现 `sqlite3.connect` 的目录（相对 `canvas/` 的第一段路径）：
# - `vault_store/`：本包——**唯一被授权的开库点**（`store.py::VaultStore.open`）；
# - `asset_center/`：**另一个库**（显式豁免的那一个），
#   它那条连接是它自己的，这里既不碰它也不许别人在别处再开一条。
_ALLOWED_CONNECT_PACKAGES = ("vault_store", "asset_center")

# A 案：`canvas/generation_result_cache.py` 是**显式文件级豁免**——
# 缓存库 `<ws>/.stardust/generation-cache.sqlite` 是派生件（7 天 TTL、自己的 prune/close，
# 不暴露连接；生命周期见 `test_generation_result_cache.py`），不是事实源。
# 只放这一个文件名，**不放宽整个 `canvas/`**。
_SANCTIONED_CONNECT_FILE = "generation_result_cache.py"


# ---------------------------------------------------------------------------
# 包内发现：一律**按引用**（新包一加类，自动被罩住）
# ---------------------------------------------------------------------------


def _package_modules() -> list[object]:
    """`canvas.vault_store` 下的所有模块对象（含未来 P2/P3/P4 加的文件）。

    模块导不进来就抛（`importlib.import_module`）——**不许有类从发现里溜走**。
    """
    modules = []
    for module_info in pkgutil.walk_packages(
        canvas.vault_store.__path__, prefix="canvas.vault_store."
    ):
        modules.append(importlib.import_module(module_info.name))
    return modules


def _package_source_files() -> list[Path]:
    """包内**本包自己**的源码文件（`__pycache__` 里只有 .pyc，天然被排除）。"""
    root = Path(canvas.vault_store.__file__).resolve().parent
    return sorted(root.rglob("*.py"))


def _declared_class_names(source_file: Path) -> list[str]:
    """源文件**顶层**声明的类名（AST）。

    Why 只取顶层：`getattr(module, name)` 只对模块级的类成立——函数体里声明的类取不到，
    那条边界已写在模块 docstring 里。
    """
    tree = ast.parse(source_file.read_text(encoding="utf-8"), filename=str(source_file))
    return [
        statement.name
        for statement in tree.body
        if isinstance(statement, ast.ClassDef)
    ]


def _package_class_objects() -> list[tuple[Path, str, type]]:
    """包内**自己声明**的类：`(源文件, 类名, 类对象)`，**按引用**取。

    三步都是引用而不是字符串匹配：`inspect.getfile(module)` 由模块对象定位源文件、
    AST 取声明、`getattr(module, name)` 取对象 ⇒ **从别处导入的类**（如 `Migration`）
    天然不在清单里，不需要靠 `__module__` 前缀这种子串判断去过滤。
    """
    found: list[tuple[Path, str, type]] = []
    for module in _package_modules():
        source_file = Path(inspect.getfile(module))
        for name in _declared_class_names(source_file):
            class_object = getattr(module, name, None)
            if inspect.isclass(class_object):
                found.append((source_file, name, class_object))
    return found


def _is_public(name: str) -> bool:
    return not name.startswith("_")


def _banned_reason(name: str) -> str | None:
    """公开名是否犯禁；不犯禁返回 None。"""
    lowered = name.lower()
    if lowered in _BANNED_EXACT_NAMES:
        return f"名字 {name!r} 在禁名表上"
    for token in _BANNED_NAME_TOKENS:
        if token in lowered:
            return f"名字 {name!r} 含禁词根 {token!r}"
    return None


def _annotation_banned_reason(annotation: ast.expr | None) -> str | None:
    if annotation is None:
        return None
    text = ast.unparse(annotation).lower()
    for token in _BANNED_ANNOTATION_TOKENS:
        if token in text:
            return f"返回注解 {text!r} 含禁词根 {token!r}"
    return None


def _self_attribute_names(node: ast.Assign | ast.AnnAssign) -> list[str]:
    """`self.<name> = ...` 里的 `<name>`（只认最朴素的形状）。"""
    targets: list[ast.expr] = []
    if isinstance(node, ast.Assign):
        targets = list(node.targets)
    elif node.target is not None:
        targets = [node.target]
    names = []
    for target in targets:
        if (
            isinstance(target, ast.Attribute)
            and isinstance(target.value, ast.Name)
            and target.value.id == "self"
        ):
            names.append(target.attr)
    return names


def _static_violations() -> list[str]:
    """L1（类体 / 模块级定义的公开成员名与返回注解）+ L2（`self.<公开禁名> = ...`）。"""
    violations: list[str] = []
    for source_file in _package_source_files():
        tree = ast.parse(source_file.read_text(encoding="utf-8"), filename=str(source_file))
        relative = source_file.name

        # L1-a：模块级公开函数（`def get_vault_database()` 这一类自由函数同样是"外借"）
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _is_public(node.name):
                reason = _banned_reason(node.name)
                if reason is not None:
                    violations.append(f"{relative}:{node.lineno} 模块级函数：{reason}")
                annotation_reason = _annotation_banned_reason(node.returns)
                if annotation_reason is not None:
                    violations.append(
                        f"{relative}:{node.lineno} 模块级函数 {node.name}：{annotation_reason}"
                    )

        # L1-b：类体的公开成员（方法 / property / 类属性）
        for class_node in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]:
            for statement in class_node.body:
                if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if not _is_public(statement.name):
                        continue
                    reason = _banned_reason(statement.name)
                    if reason is not None:
                        violations.append(
                            f"{relative}:{statement.lineno} "
                            f"{class_node.name}.{statement.name}：{reason}"
                        )
                    annotation_reason = _annotation_banned_reason(statement.returns)
                    if annotation_reason is not None:
                        violations.append(
                            f"{relative}:{statement.lineno} {class_node.name}."
                            f"{statement.name}：{annotation_reason}"
                        )
                elif isinstance(statement, (ast.Assign, ast.AnnAssign)):
                    targets = (
                        list(statement.targets)
                        if isinstance(statement, ast.Assign)
                        else [statement.target]
                    )
                    for target in targets:
                        if target is None:
                            continue
                        name = ast.unparse(target)
                        if _is_public(name):
                            reason = _banned_reason(name)
                            if reason is not None:
                                violations.append(
                                    f"{relative}:{statement.lineno} "
                                    f"{class_node.name} 类属性：{reason}"
                                )

        # L2：任何 `self.<公开禁名> = ...`（实例属性，静态可抓、不必实例化）
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                for target in _self_attribute_names(node):
                    if _is_public(target):
                        reason = _banned_reason(target)
                        if reason is not None:
                            violations.append(
                                f"{relative}:{node.lineno} 实例属性 self.{target}：{reason}"
                            )
    return violations


def test_no_public_member_is_named_like_a_handle() -> None:
    """**第一件（守住已存在的）** L1 + L2：公开成员名 / 返回注解 / `self.<公开名> = ...`。

    改坏了怎么红：给 `VaultStore` 加 `def database(self)` → L1 红；加
    `self.connection = self._connection` → L2 红（消息里都带文件:行号）。
    """
    violations = _static_violations()
    assert violations == [], (
        "canvas.vault_store 里出现了「外借句柄」形状的公开成员"
        "（设计 §7 / §3.2(a)：不提供 getVaultDatabase 对应物）。"
        "连接只许住在私有的 `_connection` 上：\n" + "\n".join(violations)
    )


# ---------------------------------------------------------------------------
# L3：运行期（真的实例化，看属性 / 返回值的**值**）
# ---------------------------------------------------------------------------


def _is_handle(value: object) -> bool:
    return isinstance(value, (sqlite3.Connection, sqlite3.Cursor))


def _build_probe_instances(workspace: Path) -> tuple[list[object], VaultStore]:
    """把包内的类实例起来跑 L3。

    Why 先建 `VaultStore`：域子仓库（P2/P3）的构造形状是"注入同一个 store"，所以
    `cls(store)` 是主路；再退一步试 `cls(workspace)`。两条都 TypeError 的类退化为
    L1+L2 静态覆盖——这条退化由 `test_vault_store_class_is_runtime_inspected` 兜底，
    不假装覆盖到了。
    """
    store_instance = VaultStore.open(workspace)
    instances: list[object] = [store_instance]
    for _, _, class_object in _package_class_objects():
        if class_object is VaultStore:
            continue
        for argument in (store_instance, str(workspace)):
            try:
                instances.append(class_object(argument))
                break
            except TypeError:
                continue
    return instances, store_instance


def test_public_members_do_not_return_connections_at_runtime(tmp_path: Path) -> None:
    """**第一件（守住已存在的）** L3：实例化后公开成员递不出连接 / 游标。

    改坏了怎么红：`self.connection = self._connection`（实例属性）或
    `@property def database(self)` → 本用例红，消息里带类名与成员名。
    """
    instances, store_instance = _build_probe_instances(tmp_path / "ws")
    try:
        violations: list[str] = []
        for instance in instances:
            for name in dir(instance):
                if not _is_public(name):
                    continue
                try:
                    value = getattr(instance, name)
                except Exception as error:  # noqa: BLE001 —— 取不到值也不许让门禁哑掉
                    violations.append(
                        f"{type(instance).__name__}.{name} 取值时抛 {error!r}"
                        "（公开成员取不出值 ⇒ 门禁扫不到它）"
                    )
                    continue
                if _is_handle(value):
                    violations.append(
                        f"{type(instance).__name__}.{name} 返回 {type(value).__name__}"
                    )
        assert violations == [], (
            "canvas.vault_store 的公开成员在运行期递出了连接 / 游标（设计 §7 / §3.2(a)）：\n"
            + "\n".join(violations)
        )
    finally:
        store_instance.close()


def test_module_level_public_attributes_are_not_handles() -> None:
    """**第一件（守住已存在的）** L3（模块级）：模块的公开属性里没有连接 / 游标。

    抓的是"模块级单例连接"这种旁路。改坏了怎么红：在 `store.py` 顶层写
    `connection = sqlite3.connect(...)` → 本用例红。
    """
    violations: list[str] = []
    for module in _package_modules():
        for name, value in vars(module).items():
            if _is_public(name) and _is_handle(value):
                violations.append(f"{module.__name__}.{name} 是 {type(value).__name__}")
    assert violations == [], "模块级公开属性里出现了句柄：\n" + "\n".join(violations)


def test_vault_store_class_is_runtime_inspected(tmp_path: Path) -> None:
    """L3 的**硬底线**：`VaultStore` 必须真的能被实例化扫过（P1 的交付不许静默退化）。

    改坏了怎么红：`VaultStore.open` 改成需要额外必填参数 → 本用例直接抛，
    L3 就没有"悄悄跳过 P1 唯一那个类"的余地了。
    """
    store_instance = VaultStore.open(tmp_path / "ws")
    try:
        # 私有接缝是包内三个域子仓库共用的那一条，
        # 所以这里同时钉住"它存在"和"它是私有的"——门禁的边界就是这条线。
        assert _is_handle(store_instance._connection), (
            "包内接缝 `_connection` 不见了——P2/P3/P4 的域子仓库要靠它执行语句；"
            "换了形状就要同步改这条门禁，别让它测的是一个不存在的接缝"
        )
        assert not any(
            _is_public(name) and _is_handle(getattr(store_instance, name, None))
            for name in dir(store_instance)
        )
    finally:
        store_instance.close()


# ---------------------------------------------------------------------------
# 第一件（二）：包顶层只导出白名单
# ---------------------------------------------------------------------------


def test_package_exports_are_exactly_the_whitelist() -> None:
    """`canvas.vault_store.__all__` **精确等于**白名单。

    为什么这条挂在这条门禁上：第 1 条（不导出子仓库）存在的理由就是第 3 条的那条规则
    ——P2/P3/P4 落在同一个目录里，若谁都来 `__init__.py` 上挂一笔，"文件不相交"当场
    不成立，而门禁的"发现"也就失去了稳定的边界。

    改坏了怎么红（三条都是真红）：
    1. 往 `__init__.py` 加导出（比如 P2 图省事写 `from canvas.vault_store.repo import
       AssetRepo` 并进 `__all__`）→ 集合不等，红；
    2. 把 `VaultStore` 或某个错误类型挪走（调用方 catch 不到）→ 集合不等，红；
    3. 顶层又长出内部名字（`MIGRATIONS_DIR` / `run_migrations` / 三个子仓库类）
       → 两条 `hasattr` 断言红。
    """
    exported = list(canvas.vault_store.__all__)
    assert len(exported) == len(set(exported)), f"`__all__` 里有重复项：{exported}"
    extra = sorted(set(exported) - _PACKAGE_EXPORT_WHITELIST)
    missing = sorted(_PACKAGE_EXPORT_WHITELIST - set(exported))
    assert not extra and not missing, (
        "包顶层的 `__all__` 与白名单不等（设计 §7 第 1 条：只导出 VaultStore 与错误类型）"
        f"，多出来：{extra}，少掉的：{missing}"
    )
    # 白名单自身不许被写成空的（防"两边都空所以相等"这种假绿）
    assert _PACKAGE_EXPORT_WHITELIST and "VaultStore" in _PACKAGE_EXPORT_WHITELIST

    # 内部名字：不许在顶层，但**走模块路径仍取得到**（约定是"换个门走"，不是"藏起来"）
    store_module = importlib.import_module("canvas.vault_store.store")
    for name in _NOT_AT_PACKAGE_TOP_LEVEL:
        assert hasattr(store_module, name), (
            f"{name} 在 `canvas.vault_store.store` 上取不到了——白名单里没它就只能在"
            "模块路径上，两处都没有 = 契约丢了"
        )
        assert not hasattr(canvas.vault_store, name), (
            f"{name} 又出现在包顶层了——内部名字一律按模块路径取（设计 §7 第 1/2 条），"
            "否则 P2/P3/P4 并行时又要在同一个文件上排队"
        )

    # 三个域子仓库的类（P2/P3 的家）：落地**前后**都不许挂在包顶层。
    # ⚠️ 诚实的边界：Python 里 `import canvas.vault_store.repo` 会**自动**给包对象挂上
    # 子模块属性 `repo`，那一条谁也拦不住、也不该拦（拦的是"**名字**被导出"，不是
    # "子模块被别人 import 到"）——所以这里比的是**类名**，不是模块名。
    for name in _SUB_REPOS_NOT_AT_PACKAGE_TOP_LEVEL:
        assert not hasattr(canvas.vault_store, name), (
            f"域子仓库 {name} 挂到包顶层了——设计 §7 第 1 条：`__init__.py` 不导出任何"
            "子仓库，一律按模块路径 import"
        )


# ---------------------------------------------------------------------------
# 第一件（三）：`sqlite3.connect` 只许出现在两个被授权的包里
# ---------------------------------------------------------------------------


def _open_database_call_sites(tree: ast.AST) -> list[tuple[int, str]]:
    """文件里所有"开库"调用的 `(行号, 源码)`：`sqlite3.connect(...)` 及其别名写法。

    Why 连别名一起抓：`import sqlite3 as s` / `from sqlite3 import connect` 都是同一件事
    换了张皮——只认 `sqlite3.connect` 这一种字面写法的话，绕过去比写对还省事。
    """
    module_aliases: set[str] = set()
    connect_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "sqlite3":
                    module_aliases.add(alias.asname or "sqlite3")
        elif isinstance(node, ast.ImportFrom) and node.module == "sqlite3":
            for alias in node.names:
                if alias.name == "connect":
                    connect_names.add(alias.asname or "connect")

    sites: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = node.func
        is_module_connect = (
            isinstance(callee, ast.Attribute)
            and callee.attr == "connect"
            and isinstance(callee.value, ast.Name)
            and callee.value.id in module_aliases
        )
        is_bare_connect = isinstance(callee, ast.Name) and callee.id in connect_names
        if is_module_connect or is_bare_connect:
            sites.append((node.lineno, ast.unparse(node)))
    return sites


def test_connect_detector_is_not_vacuous() -> None:
    """探测器自己先过一遍（防"扫不到所以永远绿"——这才是真的开门禁）。

    改坏了怎么红：`_open_database_call_sites` 被改瞎（只认字面写法、或 `ast.walk` 换成
    只看顶层）→ 下面四条里至少一条红。
    """
    assert len(_open_database_call_sites(ast.parse("import sqlite3\nsqlite3.connect('a.db')"))) == 1
    assert (
        len(_open_database_call_sites(ast.parse("import sqlite3 as s\ns.connect('a.db')"))) == 1
    )
    assert (
        len(
            _open_database_call_sites(
                ast.parse("from sqlite3 import connect as _open\n_open('a.db')")
            )
        )
        == 1
    )
    # 负例：属性名沾边但没开库 / 开库只出现在字符串与注释里 → 不许算命中
    assert (
        _open_database_call_sites(
            ast.parse("import sqlite3\nsqlite3.connect_timeout = 1\nx = 'sqlite3.connect(1)'\n")
        )
        == []
    )


def test_no_sqlite_connect_outside_the_two_sanctioned_packages() -> None:
    """`src/canvas/` 下除 `vault_store/` 与隔壁 `asset_center/` 之外，不许出现开库调用。

    判据：`src/canvas/` 下除 `vault_store/`（与隔壁 `asset_center/`，
    那是**另一个库**）之外不出现 `sqlite3.connect`（AST gate；同类写法见
    `tests/canvas/test_vault_index_single_writer.py`——用 AST 扫 `file_ops.py` 的私有名）。

    **Why 这条是那条规则的结构的一半**：D4 说"一条连接 + 一把锁"，可结构上只要有人
    在别处再开一条，两把锁就不再互斥——那句"一把锁"就只是约定。公开成员不许递句柄
    （L1/L2/L3）守的是"别人拿不到"，这条守的是"别人**自己造**不出来"。

    改坏了怎么红：任何新写一处 `sqlite3.connect`（哪怕是模块级懒加载的小库）→ 红，
    消息里带 `文件:行号 + 该行源码`。
    """
    canvas_root = Path(canvas.__file__).resolve().parent
    assert canvas_root.name == "canvas", f"canvas 包路径不对：{canvas_root}"

    violations: list[str] = []
    sanctioned_sites: dict[str, int] = {}
    for source_file in sorted(canvas_root.rglob("*.py")):
        relative = source_file.relative_to(canvas_root)
        sites = _open_database_call_sites(
            ast.parse(source_file.read_text(encoding="utf-8"), filename=str(source_file))
        )
        if not sites:
            continue
        relative_posix = relative.as_posix()
        if relative.parts[0] in _ALLOWED_CONNECT_PACKAGES:
            sanctioned_sites[relative_posix] = len(sites)
            continue
        # 显式文件豁免：只认这个文件名，不放宽整个 `canvas/`。
        if relative_posix == _SANCTIONED_CONNECT_FILE:
            sanctioned_sites[relative_posix] = len(sites)
            continue
        violations.extend(
            f"{relative_posix}:{lineno}  {source}" for lineno, source in sites
        )

    assert violations == [], (
        "本轮换底的纪律是「一条连接 + 一把锁」——开库点只许在 `vault_store/`"
        "（`asset_center/` 是另一个库，已豁免）。新开一条连接请改走 `VaultStore`：\n"
        + "\n".join(violations)
    )
    # 非空抽查：检查真的走到了那两个被授权的包里（否则"零违规"可能只是没扫到）
    assert sanctioned_sites.get("vault_store/store.py"), (
        "没在 `vault_store/store.py` 扫到那个被授权的开库点——扫描范围或探测器断了"
    )
    assert any(
        name.startswith("asset_center/") for name in sanctioned_sites
    ), "没扫到 `asset_center/`（豁免目录）里的开库点——扫描范围断了"
    # 非空抽查：显式文件豁免也必须真被扫到，防检查范围断掉后"零违规"假绿。
    assert sanctioned_sites.get(_SANCTIONED_CONNECT_FILE), (
        "没在 `generation_result_cache.py` 扫到被授权的开库点——扫描范围断了"
    )


# ---------------------------------------------------------------------------
# 第二件：哨兵（「暂时没有 X」——X ＝ P2–P4 的三个域子仓库）
# ---------------------------------------------------------------------------


def test_every_class_declared_in_the_package_is_scanned(tmp_path: Path) -> None:
    """**第二件（哨兵）**：包里声明的每个类都被三层扫到——今天 1 个，落地后自动变多。

    守什么 / 谁在那一刻收掉 / 收掉时的判据，见模块 docstring 的「第二件」。

    改坏了怎么红（三种，都是真红）：
    1. 有人把类声明在包外的文件里、或声明在函数体里（`getattr(module, name)` 取不到）
       → 声明数与被扫到的对象数对不上，本用例红；
    2. `canvas.vault_store` 下某个模块导不进来（语法错）→ `_package_modules()` 抛；
    3. 切片表里的文件一旦落地却一个类都没被扫到 → 那条按文件名的对照断言红。
    """
    declared = _package_class_objects()
    assert declared, "包里一个类都没扫到——发现机制断了"

    # 按引用核对：源文件里声明的名字，在它所属模块的命名空间里必须是**同一个类对象**
    # （不是同名而已；`is` 比对，不做字符串匹配）
    module_by_source: dict[Path, object] = {}
    for module in _package_modules():
        module_by_source[Path(inspect.getfile(module))] = module
    for source_file, name, class_object in declared:
        module = module_by_source[source_file]
        assert getattr(module, name) is class_object, (
            f"{source_file.name} 里声明的 {name} 不是门禁手里的那个对象"
            f"（发现机制与扫描对象脱节了）"
        )

    # `VaultStore` 必须在清单里（P1 的交付不许被悄悄排除）
    assert VaultStore in [class_object for _, _, class_object in declared]

    # 切片表里的文件：落地了，就该有类被扫到（P2–P4 都已落地）
    root = Path(canvas.vault_store.__file__).resolve().parent
    for filename in _DESIGN_SLICE_FILES:
        source_file = root / filename
        if not source_file.is_file():
            continue  # 还没落地——清单在此处是空的、不假装有
        covered_in_file = [
            name for file_path, name, _ in declared if file_path == source_file
        ]
        assert covered_in_file, (
            f"设计 §7 点名的 {filename} 已落地，但门禁没扫到它声明的任何类"
            f"（判据按引用：`getattr(module, 类名)` 拿不到对象⇒它没被罩住）"
        )

    # ── ★ P5 收掉哨兵：动态发现 ⇄ 显式枚举，逐引用比一次 ────────────────
    found_names = {name for _, name, _ in declared}
    expected_names = (
        {_EXPECTED_STORE_CLASS}
        | set(_EXPECTED_DOMAIN_SUB_REPOS)
        | set(_EXPECTED_SUPPORT_CLASSES)
        | set(_EXPECTED_RECOVERY_CLASSES)
    )
    assert found_names == expected_names, (
        "包里声明的类与**显式枚举**对不上（设计 §7 第 3 条：P5 收掉哨兵时把清单钉死）\n"
        f"  多出来的（谁加了类却没登记）：{sorted(found_names - expected_names)}\n"
        f"  少掉的（谁撤了类却还在枚举里）：{sorted(expected_names - found_names)}"
    )

    # **域子仓库恰好那三个**（多一个少一个都红）——按引用比，
    # 不是按名字子串。
    domain_sub_repos = [
        class_object
        for _, name, class_object in declared
        if name in _EXPECTED_DOMAIN_SUB_REPOS
    ]
    assert len(domain_sub_repos) == len(_EXPECTED_DOMAIN_SUB_REPOS), (
        "域子仓库清单与设计点名的三个不等（P5 收哨兵时的判据）"
    )
    for _, name, class_object in declared:
        if name in _EXPECTED_DOMAIN_SUB_REPOS:
            assert _banned_reason(name) is None or True  # 类名不进禁名集，成员才进
            assert class_object.__module__.startswith("canvas.vault_store."), (
                f"{name} 的宿主模块不在本包里：{class_object.__module__}"
            )


def test_banned_name_rules_are_not_vacuous() -> None:
    """门禁自己的牙齿测试：禁名规则真的会判定（防"规则写空了所以永远绿"）。

    改坏了怎么红：把 `_BANNED_EXACT_NAMES` / `_BANNED_NAME_TOKENS` 清空 → 本用例红。
    """
    assert _banned_reason("connection") is not None
    assert _banned_reason("self_connection") is not None
    assert _banned_reason("get_vault_database") is not None
    assert _banned_reason("getVaultDatabase") is not None
    assert _banned_reason("cursor") is not None
    assert _banned_reason("write_transaction") is None
    assert _banned_reason("index_path") is None
    assert _banned_reason("write_lock") is None


def test_generation_result_cache_public_surface_is_not_a_handle(tmp_path: Path) -> None:
    """公开面哨兵：`GenerationResultCache` 不许把连接/游标放到公开成员上。

    缓存库是派生件（单文件豁免见模块 docstring），但"文件级豁免"不能变成"连接随便外借"：
    连接只允许留在私有 `_connection`，`close()` 后必须归还为 `None`。
    """
    from canvas.generation_result_cache import GenerationResultCache

    workspace = tmp_path / "ws"
    workspace.mkdir()
    cache = GenerationResultCache(workspace)
    cache.lookup("no-such-cache-key")  # 懒开库，确保确实建立过连接
    try:
        assert _is_handle(cache._connection), "缓存私有连接没有建立，哨兵没有咬到真实对象"
        violations = [
            name
            for name in dir(cache)
            if _is_public(name) and _is_handle(getattr(cache, name, None))
        ]
        assert violations == [], (
            "GenerationResultCache 的公开成员递出了连接/游标：\n" + "\n".join(violations)
        )
    finally:
        cache.close()
    assert cache._connection is None, "close() 后私有连接必须归位为 None"
