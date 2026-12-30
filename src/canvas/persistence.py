"""哈希去重与原子写。

两条机制方向相反，缺一不可：

- **去重**：整张画布规范化后哈希，与上次落盘相同则整个跳过写入。没有它，每一次
  自动保存都要碰一次磁盘，哪怕用户什么都没改。
- **原子写**：先写临时文件 → fsync → `os.replace` 就位。`os.replace` 在同一文件系统
  内是 OS 级原子操作，所以任何读者看到的要么是完整的历史版本、要么是完整的新版本，
  不存在半截状态。画布就是用户的全部工作产物，半截不是小故障，是全部丢失。

**去重不降低原子写的必要性**：它只减少"写多少次"，而每一次真的落盘都承担完整的风险。

落盘的耐久骨架在 `durable_write`（画布、备份恢复点、留证区共用一份）。
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import json_finite
from .durable_write import replace_durably
from .models import CanvasFile
from .prewrite_normalize import AliasReportState, assert_alias_repair_applied, repair_aliased_origin_nodes
from .prune import prune_canvas_file_for_persist


def _js_json_scalar(value: Any) -> Any:
    """数字标量的落盘口径：**非有限数写成 `null`**。

    ⚠️ **这一条的正本现在在 `canvas/json_finite.py` 的 `finite_json_number`**——本函数是它的
    调用点（之前三处同源实现各写一遍，规则改一处不提醒另两处，也没有交叉断言；
    规则已收成了一处，见那个模块的模块头）。
    留这个名字不是为了兼容，是因为它在本文件里是**这一层**的说法：
    "一个标量落盘时会长什么样"。

    Why 这一条现在才补：非有限数经规范化写成 `null`；这一条在脏 `size` 被默认框
    替换时走不到——修复之后 `NaN` 才第一次能走到写出路径，所以这是那次修复
    **带出来的新面**（记录项）。它不影响任何读路径：本函数只在哈希规范化里
    被调用。
    """
    return json_finite.finite_json_number(value)


def _js_json_value(value: Any) -> Any:
    """递归地把容器里的非有限数换成 `None`，其余原样（**含键序**）。

    正本在 `canvas/json_finite.py` 的 `finite_json_value`——本文件与 `backup` 之前各有一份
    一模一样的递归，现已收成一处的实现。**行为不变**：`dict` / `list` / `tuple` 三支
    与键序的处理不变。
    """
    return json_finite.finite_json_value(value)


def _sort_keys_deep(value: Any) -> str:
    """把 JSON 值递归规范化成**键序无关**的字符串。

    Why 不用 `json.dumps(value, sort_keys=True)`：那个只排当前层的键，嵌套 dict 的键序
    会留在结果里——同一份画布从不同客户端上报（键序不同）就会被判成"变了"。所以这里
    手写递归，逐层排序。

    Why **不**跳过值为 None 的键：哈希是"文档有没有变"的唯一判据，它必须是文档的忠实
    函数。`{"a": null}` 与 `{}` 是两份不同的文档（"字段缺失 ≠ 值为 null"是本项目用
    dict 而非 Pydantic 承载画布的立身理由），若在哈希里把它们折叠成同一个值，一次
    "从缺失改成显式 null"的保存会被判成"没变"而**静默地永不落盘**。
    （在这里用 `if v is not None` 过滤会把上面这一格折叠掉，属实现缺陷。）

    标量那一支过 `_js_json_scalar`：规范化的口径与 `JSON.stringify` 一致——非有限数
    在规范化结果里写成 `null`。哈希值本身不落盘、不出网，所以这一层不影响任何
    可观察行为。
    """
    if value is None or not isinstance(value, (dict, list)):
        return json.dumps(_js_json_scalar(value), ensure_ascii=False, sort_keys=False)
    if isinstance(value, list):
        return "[" + ",".join(_sort_keys_deep(v) for v in value) + "]"
    items = sorted(value.items(), key=lambda kv: kv[0])
    return "{" + ",".join(f"{json.dumps(k)}:{_sort_keys_deep(v)}" for k, v in items) + "}"


def stable_canvas_hash(canvas: CanvasFile) -> str:
    """键序无关的稳定哈希，用于跳过重复写入。

    Why 算的是 **prune 之后**的形状：磁盘上装的就是裁剪后的画布，而"没变"必须与
    "读者会看到的东西"同义。拿未裁剪的内存画布去哈希，等于让同一份磁盘状态对应两个
    哈希值。所以哈希之前先跑 `prune_canvas_file_for_persist`（重指边后裁剪）。

    Why 用 sha256 而不是 FNV-1a：JS 的 JIT 编译 + 字符循环处理短字符串很快，而
    纯 Python 字节循环要慢得多——一张 500 节点画布的哈希约 150 万次解释器循环
    （0.3–1.0 秒），每次保存都要跑一次；Python 对大字符串的 sha256 是 C 实现，
    明显更快。换掉的只是**哈希引擎**，两者都只做去重键，机制不变——仍然是
    "把整张画布按键序规范化后哈希，用于跳过写入判断"。哈希值本身不落盘、
    不出网络、不被任何外部依赖读取，所以换引擎不改变任何可观察行为。
    """
    normalized = _sort_keys_deep(prune_canvas_file_for_persist(canvas))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def atomic_write_json(target_path: Path, payload: Any) -> None:
    """写临时文件 → fsync → `os.replace` 就位。

    Why 这么写才安全：`os.replace` 在同一文件系统内是原子的，所以任何时刻读到的都是
    完整内容，不会读到半截；崩溃也只会留下历史版本或新版本之一。临时文件与目标**同目录**
    是这条保证的前提（跨文件系统的 rename 不是原子操作）。父目录不存在时由
    `replace_durably` 先建出来——否则新工作区的第一次保存会直接
    FileNotFoundError。

    Why 临时文件跟随目标名（`<目标名>.tmp-<uuid8>`）：画布文件所在目录里还可能住着
    别的东西（资产、日志），出问题时一眼能看出这个半截产物属于谁。

    Why 序列化前过 `_js_json_value`：写盘 JSON 的契约是**两空格缩进、键序照写出顺序、
    非有限数写成 `null`**——`NaN` / `±Infinity` 在 JSON 里没有合法表示，直接写
    Python 的这套值会得到**非法 JSON**，读者会读不回来。见 `_js_json_scalar`
    那条 Why。

    Why 还要 `allow_nan=False`：`_js_json_value` 已经把非有限数换掉了，这一句是**兜底**——
    万一将来有别的路径把非有限数送进来，这里**当场抛**（保存失败、盘上仍是上一个完整版本），
    而不是静默写出一份**读不回来的画布**。"写不进去"可以重试，"写坏了"是全部丢失。
    """
    target_path = Path(target_path)
    replace_durably(
        target_path,
        lambda handle: handle.write(
            json.dumps(
                _js_json_value(payload),
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        ),
        tmp_name=f"{target_path.name}.tmp-{uuid.uuid4().hex[:8]}",
    )


@dataclass(frozen=True)
class PersistResult:
    skipped: bool
    hash: str


class CanvasPersistence:
    """一次进程生命周期内记住上次落盘的内容哈希，相同则跳过写入。

    Why 基线挂在实例上而不是模块全局：留着上次哈希的是"这一份画布文件的写者"。
    做成全局，新建的实例就会拿别人的记忆替磁盘做决定——内容恰好等于那份记忆时，
    这次保存永远不落盘，而磁盘上可能什么都没有。
    """

    def __init__(self) -> None:
        self._last_persisted_hash: str | None = None
        # 别名上报状态：repair 与 assert 两个口**共用同一份**——repaired 过的键
        # 不再告警、报过一次的 error 不再刷屏。两个口共用状态，才谈得上"修过
        # 就哑"。
        self._alias_state = AliasReportState()

    def repair_aliased_origin_nodes(self, canvas: CanvasFile, *, source: str | None = None) -> CanvasFile:
        """给"多个非克隆节点共用一个 assetId"打 `meta.cloneOf` 标。

        Why 挂在这里而不是 service：修复与写入口共用同一份上报状态，两者才谈得上
        "修过就哑"。
        """
        return repair_aliased_origin_nodes(canvas, state=self._alias_state, source=source)

    def write(self, target_path: Path, canvas: CanvasFile, *, source: str | None = None) -> PersistResult:
        # ★ 漏斗第一句（在 validate 之前）：任何调用方绕过 repair 直接写，都会在这里
        # 留下一条 error——它要说的是"有人绕过了修复"，而不是"画布非法"。
        # 放到 validate 之后，主语就变成"画布非法"而不是"有人绕过了修复"，
        # 告警就指错了方向。
        assert_alias_repair_applied(canvas, state=self._alias_state, source=source)
        pruned = prune_canvas_file_for_persist(canvas)
        digest = stable_canvas_hash(pruned)

        if digest == self._last_persisted_hash:
            return PersistResult(skipped=True, hash=digest)

        atomic_write_json(target_path, pruned)
        # Why 写成功之后才更新基线：写失败还记下哈希，下一次同内容保存会被跳过，
        # 磁盘上就永远停在没有这份改动的状态。
        self._last_persisted_hash = digest
        return PersistResult(skipped=False, hash=digest)

    def adopt_last_persisted_hash(self, digest: str) -> None:
        """冷加载后按链算出的值对齐基线。

        Why 不能复用 `seed_hash`：链的两分支哈希在"位置归一化改过但没写盘"时取的是
        `hash(parsed)`（**归一化前**那份）——盘上还是归一化前的字节。`seed_hash` 只能
        算"给进去这份"的哈希，表达不了"基线对着另一份"这一格。
        """
        self._last_persisted_hash = digest

    def seed_hash(self, canvas: CanvasFile) -> None:
        """冷加载后对齐基线，避免首写被误判为"没变"。"""
        self._last_persisted_hash = stable_canvas_hash(canvas)

    def clear_hash(self) -> None:
        """丢掉去重基线。

        Why 必须给得出这个入口：基线记的是"上次**我**落盘的内容"。画布文件在外部被
        删掉（或被别的进程改写）之后，这份记忆就不再对应磁盘上的任何东西——此时若
        再来一份哈希与记忆相同的内容，去重会判成"没变"而跳过，**磁盘上就一直没有
        文件**。清空基线之后，下一次同内容保存必须真正落盘；这是去重唯一需要的
        外部失效入口。
        """
        self._last_persisted_hash = None
