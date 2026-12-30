"""models.py 的运行时表面测试。

Why: TypedDict 在运行时被擦除，models.py 真正可断言的只剩 `empty_canvas()`
与两组 Literal ↔ frozenset 的对应关系。这些必须有落库测试——否则 models.py
只能靠一次性的冒烟命令背书，别人从 diff 里复现不出来。

（`CanvasSaveRequest` 的两条测试已删除：该模型没有消费者，边界直接收请求体。
它钉住的"缺失 ≠ null"陷阱改由 tests/server/test_app.py 在**线上**钉——
`test_客户端没传的字段不会变成_null`。）
"""

from typing import get_args

from canvas import constants as C
from canvas import models as M


def test_empty_canvas_形状与常量同源():
    # Why: version / mode 必须跟着 constants 走，而不是各写一份字面量。
    # 这里断言的是"同源"关系本身——CANVAS_VERSION 换代时它会失败，
    # 写死字面量则不会。
    canvas = M.empty_canvas()
    # Why 先钉字面量再钉具名常量：空画布的默认 mode 是 workflow，
    # 常量层用 `C.EMPTY_CANVAS_MODE`（即 `C.CANVAS_MODE_WORKFLOW`）表达它。
    # `CANVAS_MODES` 按声明顺序排列：`CANVAS_MODES[0]` 拿到的是 `freeform`——
    # **下标**指不出"默认是哪个"，所以这里既钉值、
    # 也钉"值来自具名常量而不是下标"。
    assert canvas["mode"] == "workflow"
    assert canvas["version"] == C.CANVAS_VERSION
    assert canvas["mode"] == C.CANVAS_MODE_WORKFLOW
    assert canvas["nodes"] == []
    assert canvas["edges"] == []
    assert canvas == {
        "version": C.CANVAS_VERSION,
        "mode": C.CANVAS_MODE_WORKFLOW,
        "nodes": [],
        "edges": [],
    }


def test_枚举_Literal_与运行时集合一致():
    # Why: Literal 是静态的、frozenset 是运行时的，两处各写一份就会静默漂移，
    # 后果是"类型检查说合法、运行时被拒"（或反过来）。这里把两者钉在一起，
    # 并回头核对常量全集，堵死 CANVAS_* 常量与业务枚举之间的第三条漂移路径。
    assert frozenset(get_args(M.CanvasMode)) == M.VALID_MODES
    assert frozenset(get_args(M.CanvasNodeType)) == M.VALID_NODE_TYPES
    assert frozenset(get_args(M.SystemMutationReason)) == M.SYSTEM_MUTATION_REASONS
    # `timeline-migration` 没有任何产出点：刻意同时不在类型注解、运行时清单
    # 与 high-blast 豁免清单里（删掉它是为了让三处只列"真会出现"的值，别让
    # 它借道任何一处回来）。
    assert "timeline-migration" not in M.SYSTEM_MUTATION_REASONS
    assert "timeline-migration" not in get_args(M.SystemMutationReason)
    assert "timeline-migration" not in C.HIGH_BLAST_SYSTEM_REASON_ALLOWLIST

    assert M.VALID_MODES == frozenset(C.CANVAS_MODES)
    assert M.VALID_NODE_TYPES == frozenset(C.CANVAS_NODE_TYPES)
