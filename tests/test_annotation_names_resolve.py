"""注解位未定义名的机械闸——`ruff --select F821` 的**仓内**替身。

## 为什么需要它

注解位把一个名字写错是**哑弹**：模块照样 import、测试照样全绿，只有**真的有人去读
注解**（`typing.get_type_hints` / `__annotations__` / `eval_str`）时才炸成 `NameError`。
修掉的那 5 条就是这样活了很久：

| 坐标 | 未定义名 | 当时现象 |
|---|---|---|
| `src/canvas/validate.py` 的 `_check_string` / `_check_optional` / `_check_record_of` / `_list_entries` | `Any` | import 正常；求值注解才炸 |
| `src/canvas/service.py` 的 `Canvas.request_focus` | `Awaitable` | 同上 |

人眼守不住——注解读起来就是类型名，评审时不会为一处注解停下来；机器闸守得住。

## 闸的口径（判什么红、判什么不红）

求值注解会因为**别的原因**失败，把那些也判红，闸就会天天误报、很快被人加白名单绕过。
所以按「**名字到底存不存在**」分三档：

| 档 | 判据 | 处置 |
|---|---|---|
| **未定义名** | `NameError`，且该名**既不是内建、也没在模块作用域里绑定过** | **判红**（= F821 那一类） |
| **前向引用** | `NameError`，但该名**在模块作用域里绑定过**（`if TYPE_CHECKING:` 里的导入、后面的 def…） | **不判红**，只报告 |
| **命名空间产物** | 其余一切失败：名字存在（内建）却解析不到、`list` 被同名方法遮住… | 不判红，但**逐条钉进清单** |

「未定义名」与「命名空间产物」都有清单入口，**但清单当前的状态不同**：前者是空的
（5 条那次已全部修掉，零存量）；后者有 5 条存量，每条都写了成因与坐标——加一行就是
承诺「这处我核过」。（判据：`sys.modules` 里查得到绑定的名字，求值却还是炸。）

## 范围

- **扫**：`src/` 下一切**可导入的包与顶层模块**（当前 = `canvas/**` + `server/**`）。
- **不扫**：测试目录、临时工作区、`web/`、打包产物。
- **只管注解位**。可执行语句里的未定义名（例：`each_message`）**不在射程**
  ——那要作用域与控制流分析，不是这条闸能诚实做的事。
- **已知盲区**：函数体内部的局部变量注解（`x: Foo = ...`）语言本身不求值、也不保存，
  任何「求值注解」的手段都看不见它。

想看全量分档（含不判红的那两档），直接跑本文件：
`./.venv/Scripts/python.exe tests/test_annotation_names_resolve.py`
"""

import ast
import builtins
import functools
import importlib
import inspect
import pathlib
import re
import sys
import types
import typing
from dataclasses import dataclass

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_SRC_DIRECTORY = _ROOT / "src"

# NameError 的消息形状：`name 'X' is not defined`（3.12+ 可能还带 "Did you mean"）。
_NAME_ERROR_PATTERN = re.compile(r"name '([^']+)' is not defined")

# 「扫到了东西」的下限，不是目标值。当前扫到 103 个模块 / 937 个注解目标，
# 这里取一个明显更低的值：**它防的是遍历逻辑坏掉后闸空转（一个模块都没扫、却全绿）**，
# 不是用来钉住数量。真加/删模块不该因为这个常数而红。
_MINIMUM_EXPECTED_MODULE_COUNT = 90
_MINIMUM_EXPECTED_TARGET_COUNT = 700

# ── 清单（两档各一份）────────────────────────────────────────────────
#
# 格式一律 `模块名::限定名`，**不要用文件行号做键**——行号会漂，加一行就全错位。

# 未定义名的存量：**当前为空**。
# 5 条注解位命中（4×`Any` + 1×`Awaitable`）已全部补上 import。
# 加进来的每一行都要写清「坐标 + 为什么它不该被修」——核过才能进，**不许拿它盖红**。
_KNOWN_UNDEFINED_NAMES: frozenset[str] = frozenset()

# 命名空间产物的存量：名字**存在**，只是这次求值解析不到它。
# 不并入未定义名一档，是因为判它红会天天误报（见文件头那张表）。
_KNOWN_NAMESPACE_ARTIFACTS: frozenset[str] = frozenset(
    {
        # 类里有个叫 `list` 的成员，于是**这个类里任何一处 `list[...]` 注解**都解析到
        # 那个成员、而不是内建 `list`（`'function' object is not subscriptable`）。
        # 所以中招的不止名叫 `list` 的那个方法——`vault.rows_tagged_with:~~735~~**1121**` 的返回
        # 注解同样中招（`Vault` 自己定义了 `list`，见 `src/canvas/vault.py` 的 `Vault.list` 与 `Vault.rows_tagged_with`）。
        # 解法若写 `builtins.list[...]` 能绕开，但那是给源码没有的东西加行为；
        # 而且没人读这些注解，改它只是换一个形状的哑弹。**改它不在这轮授权内，留待后续处理**。
        "canvas.cold_load::ColdLoadAssetOps.list",
        "canvas.service::_ColdLoadAssets.list",
        "canvas.vault::Vault.list",
        "canvas.vault::Vault.rows_tagged_with",
    }
)


@dataclass(frozen=True)
class _AnnotationSurvey:
    """一趟遍历的全部结果。四个桶分开存，是为了能分别定「判不判红」。"""

    module_count: int
    evaluated_target_count: int
    undefined_names: tuple[str, ...]
    forward_references: tuple[str, ...]
    namespace_artifacts: tuple[str, ...]
    unimportable_modules: tuple[str, ...]


class _ModuleScopeBindings(ast.NodeVisitor):
    """模块体 / 类体里能被「求值一条注解」看得见的名字。

    Why 只走模块体与类体、**不进函数体**：注解在模块或类命名空间里求值，函数局部名
    不在场——把局部名也算进来，真未定义名会被判成「有绑定」（漏报）。
    Why 要走进 `if` / `try` 的块：`if TYPE_CHECKING:` 与 `try/except ImportError`
    都是**合法**的延迟导入与兜底导入，它们的名字必须算数，否则闸会把前向引用判红。
    """

    def __init__(self) -> None:
        self.names: set[str] = set()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        # 记名字（它是模块/类命名空间里的一个绑定），但**不进函数体**、也不记参数名。
        self.names.add(node.name)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.visit_FunctionDef(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        return

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.names.add(alias.asname or alias.name.split(".")[0])

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            self.names.add(alias.asname or alias.name)

    def visit_Name(self, node: ast.Name) -> None:
        # `for x in ...` / `with ... as x` / 海象运算符的落点都是 Store，一并接住。
        if isinstance(node.ctx, ast.Store):
            self.names.add(node.id)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name:
            self.names.add(node.name)
        self.generic_visit(node)


def _iter_module_names() -> tuple[str, ...]:
    """`src/` 下一切可导入的包与顶层模块的**点分名**。

    Why 只往有 `__init__.py` 的目录里钻：`src/` 下还躺着 `<repo>.egg-info`
    这类非包目录，钻进去会造出一堆导不进来的假模块名。
    """
    names: list[str] = []

    def walk_package(prefix: str, directory: pathlib.Path) -> None:
        names.append(prefix)
        for child in sorted(directory.iterdir()):
            if child.is_dir() and (child / "__init__.py").is_file():
                walk_package(f"{prefix}.{child.name}", child)
            elif child.suffix == ".py" and child.name != "__init__.py":
                names.append(f"{prefix}.{child.stem}")

    for entry in sorted(_SRC_DIRECTORY.iterdir()):
        if entry.is_dir() and (entry / "__init__.py").is_file():
            walk_package(entry.name, entry)
        elif entry.suffix == ".py":
            names.append(entry.stem)
    return tuple(sorted(set(names)))


def _unwrap_accessor(member: object):
    """把 `staticmethod` / `classmethod` / `property` 拆到底下的函数。

    Why 要拆：`vars(cls)` 里拿到的是包装对象，`inspect.isfunction` 对它们是 False——
    不拆就等于**静默漏掉**属性与类方法的注解。
    """
    if isinstance(member, (staticmethod, classmethod)):
        yield member.__func__
    elif isinstance(member, property):
        for accessor in (member.fget, member.fset, member.fdel):
            if accessor is not None:
                yield accessor
    else:
        yield member


def _iter_annotation_targets(module: object, visited: set[int]):
    """模块里所有携带注解、且注解求值有意义的对象。

    覆盖：模块自身的注解、**模块级函数**、模块级类、类的方法（含静态/类方法）、属性、
    **以及嵌套类**（`get_type_hints(外层类)` 不会顺带求值嵌套类的注解，得自己下去）。

    Why 一律用 `__module__` 认领：`vars(module)` 里也有别处导入进来的函数与类，
    它们会在**自己那个模块**被扫到一次；在这里重复扫只会把失败报到错模块名下。
    """
    yield module
    for member in vars(module).values():
        for unwrapped in _unwrap_accessor(member):
            if not (inspect.isfunction(unwrapped) and unwrapped.__module__ == module.__name__):
                continue
            if id(unwrapped) in visited:
                continue
            visited.add(id(unwrapped))
            yield unwrapped
    pending = [
        member
        for member in vars(module).values()
        if inspect.isclass(member) and member.__module__ == module.__name__
    ]
    while pending:
        cls = pending.pop()
        if id(cls) in visited:
            continue
        visited.add(id(cls))
        yield cls
        for member in vars(cls).values():
            for unwrapped in _unwrap_accessor(member):
                if inspect.isfunction(unwrapped):
                    # 去重：同一个函数对象挂在两个属性上（或 fget/fset 同源）时，
                    # 重复报会在失败信息里出现两条相同的行。
                    if id(unwrapped) not in visited:
                        visited.add(id(unwrapped))
                        yield unwrapped
                elif inspect.isclass(unwrapped) and unwrapped.__module__ == cls.__module__:
                    pending.append(unwrapped)


def _describe_target(target: object) -> str:
    qualname = getattr(target, "__qualname__", None)
    if qualname is not None:
        return qualname
    return f"<module {getattr(target, '__name__', target)!r}>"


def _locate_target(target: object) -> str:
    """`文件名:行号`——失败信息里要能直接跳过去，不能只给个名字。"""
    code = getattr(target, "__code__", None)
    line = getattr(code, "co_firstlineno", None)
    try:
        source_file = inspect.getsourcefile(target)
    except TypeError:
        source_file = None
    if line is None:
        try:
            line = inspect.getsourcelines(target)[1]
        except (OSError, TypeError):
            line = 0
    file_label = pathlib.Path(source_file).name if source_file else "<无源文件>"
    return f"{file_label}:{line}"


def _classify_failure(
    module_name: str,
    target: object,
    error: BaseException,
    bound: set[str],
    *,
    names_are_dynamic: bool,
) -> tuple[str, str]:
    """一条求值失败 → `(桶名, 描述)`。

    `bound` 是这个模块**模块作用域**里绑定过的名字集合；它决定「名字到底存不存在」。
    `names_are_dynamic` 为真时（模块定义了 `__getattr__`），「没绑定过」推不出
    「不存在」，一律降级为前向引用——宁漏不误。
    """
    label = f"{module_name}::{_describe_target(target)} @ {_locate_target(target)}"
    if not isinstance(error, NameError):
        return "artifact", f"{label} : {type(error).__name__}: {error}"
    matched = _NAME_ERROR_PATTERN.search(str(error))
    if matched is None:
        # NameError 的其它形状（`UnboundLocalError` 等）——不硬套未定义名的判据。
        return "artifact", f"{label} : {type(error).__name__}: {error}"
    missing_name = matched.group(1)
    if missing_name in bound or names_are_dynamic:
        # 前向引用：名字在模块里绑定过（TYPE_CHECKING 导入 / 后面的 def），
        # 只是这次求值的命名空间里还看不到它——**合法**，判红就是误报。
        return "forward", f"{label} : {missing_name}"
    if hasattr(builtins, missing_name):
        # 内建名解析不到，说明坏的是命名空间（合成 exec 作用域之类），不是名字。
        return "artifact", f"{label} : {type(error).__name__}: {error}"
    return "undefined", f"{label} : {missing_name}"


def _module_annotation_hints(module: types.ModuleType) -> dict[str, object]:
    """模块注解逐条求值——绕开 3.12 `get_type_hints(module)` 对裸 `Final` 的误拒。

    3.12 的 `get_type_hints(module)` 会把裸 `Final` 当类型参数、抛
    `TypeError: Plain typing.Final is not valid as type argument`；但模块注解只需在
    模块命名空间求值，不需要 `Final` 的参数检查（3.14 的 annotationlib 已接受）。
    字符串走 `eval`，非字符串按值保留；`NameError` 照常抛出，交给
    `_classify_failure` 分档，未定义名不会被吞成命名空间产物。
    """
    hints: dict[str, object] = {}
    namespace = vars(module)
    for name, annotation in namespace.get("__annotations__", {}).items():
        if isinstance(annotation, str):
            annotation = eval(annotation, namespace)  # noqa: S307 - 只求值本仓源码
        hints[name] = annotation
    return hints


@functools.lru_cache(maxsize=1)
def _survey_annotations() -> _AnnotationSurvey:
    """扫一遍全 `src/`。缓存一次：本进程里源码不会变，重复遍历只是白花时间。"""
    undefined: list[str] = []
    forward: list[str] = []
    artifacts: list[str] = []
    unimportable: list[str] = []
    evaluated = 0
    module_names = _iter_module_names()

    for module_name in module_names:
        try:
            module = importlib.import_module(module_name)
        except BaseException as error:  # noqa: BLE001 - 导不进来就是闸的盲区，一条都不许吞
            unimportable.append(f"{module_name} : {type(error).__name__}: {error}")
            continue

        source_path = pathlib.Path(inspect.getfile(module))
        bindings = _ModuleScopeBindings()
        bindings.visit(ast.parse(source_path.read_text(encoding="utf-8")))
        bound_names = bindings.names
        # PEP 562：模块级 `__getattr__` 能在运行时凭空提供名字。
        names_are_dynamic = "__getattr__" in bound_names

        visited: set[int] = set()
        for target in _iter_annotation_targets(module, visited):
            try:
                if isinstance(target, types.ModuleType):
                    # 模块注解不走 get_type_hints：3.12 会误拒裸 Final（见助手 docstring）。
                    _module_annotation_hints(target)
                else:
                    typing.get_type_hints(target)
                evaluated += 1
            except Exception as error:  # noqa: BLE001 - 失败要分档，不能中断收集
                bucket, description = _classify_failure(
                    module_name,
                    target,
                    error,
                    bound_names,
                    names_are_dynamic=names_are_dynamic,
                )
                {"undefined": undefined, "forward": forward, "artifact": artifacts}[bucket].append(
                    description
                )

    return _AnnotationSurvey(
        module_count=len(module_names),
        evaluated_target_count=evaluated,
        undefined_names=tuple(sorted(undefined)),
        forward_references=tuple(sorted(forward)),
        namespace_artifacts=tuple(sorted(artifacts)),
        unimportable_modules=tuple(sorted(unimportable)),
    )


def test_src注解位没有未定义名():
    """主闸：全 `src/` 的注解里，不许有**名字根本不存在**的。

    判据严到不误报：只有「既非内建、也没在模块作用域里绑定过」才算。前向引用
    （`if TYPE_CHECKING:` 的导入、后面的 `def`）与命名空间产物另走两档，不在这里判红。
    """
    survey = _survey_annotations()
    offenders = [
        description
        for description in survey.undefined_names
        if description.split(" @ ", 1)[0] not in _KNOWN_UNDEFINED_NAMES
    ]
    assert offenders == [], (
        "这些注解引用了**模块里根本不存在的名字**——模块 import 不会报错，"
        "只有有人去读注解时才炸 `NameError`。补上缺失的 import（若确实该留，"
        f"进 `_KNOWN_UNDEFINED_NAMES` 并写明坐标与理由）：{offenders}"
    )


def test_注解求值的其余失败都在清单里():
    """「命名空间产物」档不许悄悄长出新成员。

    这一档不是本闸要判红的东西（名字存在、只是这次解析不到），**但不能是个黑洞**：
    冒出一条没解释的，说明有人写出了 Python 求值不了的注解，值得 30 秒人眼过一遍。
    """
    survey = _survey_annotations()
    unexpected = {
        description
        for description in survey.namespace_artifacts
        if description.split(" @ ", 1)[0] not in _KNOWN_NAMESPACE_ARTIFACTS
    }
    assert unexpected == set(), (
        "这些注解求值失败、且不在已核清单里。先核成因（同名遮蔽 / 合成命名空间 / "
        "可选依赖…），确认它确实不是「未定义名」后再进 `_KNOWN_NAMESPACE_ARTIFACTS`，"
        f"并写清坐标与为什么：{sorted(unexpected)}"
    )


def test_分档判据_前向引用与内建都不判红():
    """**覆盖格**（不是判别格）：直接钉住分档函数本身，不构造真实模块。

    为什么值得单独钉一条：`src/` 里当前**既没有 `if TYPE_CHECKING:`、也没有星号导入**，
    所以「前向引用」那个桶**至今没有一个真实样本**——它的正确性只存在于代码里，
    没被任何用例碰过。而「不误报」正是这道闸唯一可能坏掉的地方：判歪了就会天天误报，
    很快被人加白名单绕过，等于没有。这组断言先把那条分支钉死。
    """
    class _StandInTarget:
        __qualname__ = "Demo.target"
        __module__ = "demo"

    def _name_error_for(missing_name: str) -> NameError:
        return NameError(f"name '{missing_name}' is not defined")

    def _bucket(error: BaseException, bound: set[str], *, dynamic: bool = False) -> str:
        bucket, _ = _classify_failure(
            "demo", _StandInTarget(), error, bound, names_are_dynamic=dynamic
        )
        return bucket

    # 前向引用：名字在模块作用域里绑定过（`if TYPE_CHECKING:` 的导入就是这个形状）
    assert _bucket(_name_error_for("Later"), {"Later"}) == "forward"
    # 模块级 `__getattr__`（PEP 562）：凭空供名，「没绑定过」推不出「不存在」
    assert _bucket(_name_error_for("Anything"), set(), dynamic=True) == "forward"
    # 内建名解析不到 → 坏的是命名空间，不是名字
    assert _bucket(_name_error_for("frozenset"), set()) == "artifact"
    # 既非内建、也没绑定过 → 这才是要判红的那一类
    assert _bucket(_name_error_for("Awaitable"), set()) == "undefined"
    # 非 NameError 的失败（同名遮蔽的 TypeError 等）不硬套未定义名的判据
    assert _bucket(TypeError("'function' object is not subscriptable"), set()) == "artifact"


def test_模块注解求值_裸Final在3_12也可求值():
    """3.12 的 `get_type_hints(module)` 会把裸 `Final` 当类型参数拒掉（`_survey_annotations`
    的模块分派那条支）；模块注解只需在模块命名空间求值，不能因此把 128 个合法模块
    判成命名空间产物。"""
    module = types.ModuleType("demo_bare_final")
    module.__dict__["Final"] = typing.Final
    module.__annotations__ = {"VERSION": "Final", "COUNT": int}
    assert _module_annotation_hints(module) == {"VERSION": typing.Final, "COUNT": int}


def test_模块注解求值_未定义名仍进未定义名档():
    """改走逐条 `eval` 后，未定义名仍必须是 `NameError` 并落到判红档，不能被吞成产物。"""
    module = types.ModuleType("demo_missing_name")
    module.__annotations__ = {"BROKEN": "MissingModuleName"}
    with pytest.raises(NameError) as caught:
        _module_annotation_hints(module)
    bucket, description = _classify_failure(
        "demo_missing_name",
        module,
        caught.value,
        set(),
        names_are_dynamic=False,
    )
    assert bucket == "undefined"
    assert "MissingModuleName" in description


def test_注解闸确实扫到了源码():
    """防「闸空转」：遍历逻辑坏掉时若扫到 0 个模块，上面两条会**假绿**。

    这是本条闸自己最可能的坏法——它扫不到东西的样子，和它没发现问题无法区分。
    """
    survey = _survey_annotations()
    assert survey.module_count >= _MINIMUM_EXPECTED_MODULE_COUNT, (
        f"只扫到 {survey.module_count} 个模块（下限 {_MINIMUM_EXPECTED_MODULE_COUNT}）"
        "——遍历逻辑坏了吗？"
    )
    assert survey.evaluated_target_count >= _MINIMUM_EXPECTED_TARGET_COUNT, (
        f"只求值了 {survey.evaluated_target_count} 个注解目标"
        f"（下限 {_MINIMUM_EXPECTED_TARGET_COUNT}）——枚举逻辑坏了吗？"
    )


def test_扫到的模块全都导得进来():
    """导不进来的模块 = 闸的盲区。它自己的覆盖面破了，必须报出来而不是跳过。"""
    survey = _survey_annotations()
    assert survey.unimportable_modules == (), (
        f"这些模块导入失败，注解闸看不见它们的内部：{list(survey.unimportable_modules)}"
    )


def _print_summary() -> None:
    survey = _survey_annotations()
    print(f"扫到模块      : {survey.module_count}")
    print(f"求值成功      : {survey.evaluated_target_count}")
    print(f"导不进来      : {len(survey.unimportable_modules)}")
    for description in survey.unimportable_modules:
        print(f"    {description}")
    print(f"未定义名(红)  : {len(survey.undefined_names)}")
    for description in survey.undefined_names:
        print(f"    {description}")
    print(f"前向引用(不红): {len(survey.forward_references)}")
    for description in survey.forward_references:
        print(f"    {description}")
    print(f"命名空间产物  : {len(survey.namespace_artifacts)}")
    for description in survey.namespace_artifacts:
        print(f"    {description}")


if __name__ == "__main__":
    _print_summary()
    sys.exit(0)
