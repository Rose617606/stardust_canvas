"""「生成闭环 · placeholder 两条」的测试。

路由：`POST /api/canvas/placeholder`（201）、`POST /api/canvas/placeholder/fail`（204）。
服务层：`canvas.placeholder_lifecycle`。

## 期望值

- 纯函数：期望值来自比对表（176 行 `label -> value`；本仓实现已逐行对齐，剩余差异只是
  JSON 序列化的引号 vs 裸输出）。
- 路由层：状态码、DTO 约束、结构化 400 体、控制器的三个写死值（`trace = void 0` 等）
  按路由契约钉住；注释只写字段与行为。
"""

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.generation_lifecycle import claimed_placeholder_slot_ids
from canvas.placeholder_lifecycle import (
    UNDEFINED,
    build_generation_refund_patch,
    build_retry_payload_from_placeholder,
    can_apply_generation_attempt,
    compose_prompt_with_reference_text,
    find_canvas_nodes_by_asset_id,
    find_stale_error_placeholders,
    first_incoming_source_node_id,
    get_draft_map,
    get_placeholder_failure_skip_reason,
    is_informative_failure_message,
    is_retry_media_kind,
    looks_like_model_concurrency_limit,
    materialize_generation_references_locked,
    preview_for_card_error_log,
    read_draft,
    read_string,
    read_string_array,
    read_string_record,
    resolve_canvas_node_id,
    resolve_retry_model,
    sanitize_canvas_failure_message,
    update_placeholder_data,
)

# `_UNAVAILABLE` = JS 的 `undefined`。**测 `===` 那一族必须用它**，不能用 `None`
# （`None` 在那边是 `null`，而 `undefined === null` 为假）。
from canvas.placeholder_lifecycle import _UNAVAILABLE as U
from canvas.vault import Vault
from server.app import create_app
from server.routers.generation import router


@pytest.fixture
def client(tmp_path: Path):
    """**只走 `create_app`——不在这里 `include_router`。**

    ## Why 这里**没有** `app.include_router(router)`

    注册是**调度员**的活，而且**已经做完了**：`src/server/app.py` 的 `create_app` 有

    ```python
    from server.routers.generation import router as generation_router   # 3033
    app.include_router(generation_router)                               # 3038
    ```

    本文件这四条路由挂在 `generation.py` 那个**模块级 `router`** 上
    （`router = APIRouter()`，只有一处，`src/server/routers/generation.py` 的 `router`），所以那一行注册的是
    **整个 router 对象**——包不包我这四条，与"新加两条路由"无关。

    ⚠️ **这个夹具原先自己又 `include_router` 了一遍**，于是"`app.py` 到底注册没注册"
    这件事**被盖住了**：就算 `create_app` 一行都不注册，当时的 240 条用例照样全绿。
    （`include_router` 调两次不会报错——同一个路径注册两遍，**先匹配上的那个赢**，
    所以那个夹具测的是"我自己的接线对不对"，不是"注册到底生效没有"。）

    现在它只 `create_app`。**四条路由里少注册一条，本文件就会红一片**——
    这正是要的。
    """
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _seed(client: TestClient, canvas: dict) -> None:
    # 整份保存要带回版本凭证（我方延伸，裁定 #18／#21①）：缺凭证一律拒。
    version = client.get("/api/canvas").headers["x-stardust-canvas-version"]
    response = client.post(
        "/api/canvas", json=canvas, headers={"x-stardust-canvas-base-version": version}
    )
    assert response.status_code == 201, response.text


# ── 注册：本文件的两条是**靠 `app.py` 那一行**生效的，不是靠夹具 ──────
#
# 调度员要的是"注册到底生效没有"这一格。上面那个夹具已经不自己接线了，
# 所以**本文件所有 HTTP 用例都在替这一格作证**；下面三条是把它**明写出来**，
# 免得哪天有人"顺手"把夹具改回带 `include_router` 而没人发现。

_ROUTE_METHOD_PATHS: tuple[tuple[str, str], ...] = (
    ("post", "/api/canvas/generation/reconcile"),
    ("post", "/api/canvas/placeholder"),
    ("post", "/api/canvas/placeholder/fail"),
    ("post", "/api/canvas/placeholder/cleanup"),
)


def test_create_app_自己就把这四条路由注册好了(client: TestClient):
    """`src/server/app.py` 的 `create_app` 的 `include_router(generation_router)` 覆盖的是**整个 router**。

    判据取 OpenAPI 的路径表——它是 FastAPI 从**真的挂上去的路由**生成出来的，
    比"我 import 了哪个对象"更接近"线上能不能打到"。
    """
    paths = client.app.openapi()["paths"]
    for method, path in _ROUTE_METHOD_PATHS:
        assert path in paths, f"{path} 没被注册"
        assert method in paths[path], f"{path} 上没有 {method}"


def test_两条新路由挂在那个被_app_py_import_的_router_对象上():
    """链条的另一半：`src/server/app.py` 的 `create_app` import 的是**这个** `router` 对象。

    没有这一句，上面那条断言的因果就少一环——万一本文件某条路由是**新起了一个
    `APIRouter()`**（没被 `app.py` import 的那个），用例会红，但**红的样子看起来
    像是"注册坏了"**，而真相是"那条路由根本没挂在被注册的对象上"。
    """
    from server.routers import generation

    paths = {getattr(route, "path", None) for route in generation.router.routes}
    assert "/api/canvas/placeholder" in paths
    assert "/api/canvas/placeholder/fail" in paths


def _flatten_route_paths(routes: Any) -> list[str]:
    """把 `app.router.routes` 摊平成路径表，**钻进 `include_router` 那一层**。

    ⚠️ 这个版本的 FastAPI 把 `include_router` 加进来的东西包成一个
    `_IncludedRouter`（它**没有 `.path`**，只有一个 `original_router`）。
    只扫顶层的话，那三个被 include 的模块**一条路径都数不到**——第一版就是这么
    红的（`/api/canvas/generation/reconcile 注册了 0 遍`）。

    它是库的内部形状，不是我们的契约；所以这里**只用于"数一数有没有重复"**这件
    与形状无关的事，认不出来就退回"数不到"（那时用例会红，方向是对的）。
    """
    found: list[str] = []
    for route in routes:
        path = getattr(route, "path", None)
        if isinstance(path, str):
            found.append(path)
            continue
        inner = getattr(route, "original_router", None)
        if inner is not None:
            found.extend(_flatten_route_paths(inner.routes))
    return found


def test_路径表里没有重复注册(client: TestClient):
    """反向对照：夹具改成只走 `create_app` 之后，每条路径**只出现一次**。

    ⚠️ 原先那个夹具自己又 `include_router(router)` 了一遍，于是同一个路径被注册
    **两遍**——FastAPI **不报错**（先匹配上的那个赢），所以这件事当时是**看不见的**。
    这一条把"夹具真的没再自己接线"钉成一个可观察量。
    """
    paths = _flatten_route_paths(client.app.router.routes)
    for _, path in _ROUTE_METHOD_PATHS:
        assert paths.count(path) == 1, f"{path} 注册了 {paths.count(path)} 遍"


def test_placeholder_靠_app_py_的注册就是_201(client: TestClient):
    """**端到端一条**：不经过任何本文件的接线，`POST api/canvas/placeholder` 回 201。"""
    _seed_source(client)
    response = client.post("/api/canvas/placeholder", json=_placeholder_body())
    assert response.status_code == 201, response.text
    assert list(response.json().keys()) == ["placeholderId"]


def test_fail_靠_app_py_的注册就是_204(client: TestClient):
    """同一个证明的第二条：`POST api/canvas/placeholder/fail` 回 204 且**没有响应体**。"""
    _seed_placeholder(client)
    response = client.post("/api/canvas/placeholder/fail", json=_fail_body())
    assert response.status_code == 204, response.text
    assert response.content == b""


def _canvas_path(client: TestClient) -> Path:
    return Path(client.app.state.canvas_service._canvas_path)  # noqa: SLF001 — 夹具取路径


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_canvas(client: TestClient) -> dict:
    return json.loads(_canvas_path(client).read_text(encoding="utf-8"))


def _node(canvas: dict, node_id: str) -> dict | None:
    return next((n for n in canvas["nodes"] if n.get("id") == node_id), None)


# ══════════════════════════════════════════════════════════════════
# 纯函数：期望值来自比对表
# ══════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("boom", True),
        ("success", False),
        ("SUCCESS", False),
        ("succeeded", False),
        ("ok", False),
        ("none", False),
        ("null", False),
        ("0", False),
        ("  ok  ", False),
        # ⚠️ 这三格是 `trim_text` 的存在理由（§0.3.3 第 12 条）：
        #   U+FEFF 在 `trim_text` 的空白集里 → 修剪后成 "0" → **不算**信息量；
        #   U+0085 / U+001C-001F **不在**那张空白集里 → 原样留下 → 算信息量。
        ("\ufeff0", False),
        ("\u0085ok", True),
        ("\u001c0", True),
        ("", True),
        ("success!", True),
    ],
)
def test_有信息量的失败消息(message: str, expected: bool):
    assert is_informative_failure_message(message) is expected


@pytest.mark.parametrize(
    ("message", "language", "expected"),
    [
        ("boom", "", "boom"),
        ("0", "", "Generation didn't finish. Please try again."),
        # ⚠️ 全空白**算有信息量**（trim 之后是空串，不在那五个 token 里）——
        # 所以它原样出网，不是兜底那句。
        ("  ", "", "  "),
        ("\ufeff0", "", "Generation didn't finish. Please try again."),
        ("0", "zh", "生成失败，请重试"),
        ("0", "zh-Hans", "生成失败，请重试"),
        ("0", "en", "Generation didn't finish. Please try again."),
    ],
)
def test_洗净失败消息(message: str, language: str, expected: str):
    assert sanitize_canvas_failure_message(message, language) == expected


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("model_rate_limit", True),
        ("MODEL_RATE_LIMIT", True),  # 走**小写化之后**的串
        ("Model Rate Limit", True),
        ("模型并发上限", True),
        ("模型并发限制", True),
        ("模型任务重试", True),
        ("前一个任务完成，请重新提交任务", True),
        ("模型 并发 上限", True),
        # ⚠️ 下面两格钉"&& 比 || 紧"：单有"模型"+"上限"不算，单有"并发"+"限制"也不算。
        ("模型上限", False),
        ("并发限制", False),
        ("x", False),
    ],
)
def test_像模型并发上限(message: str, expected: bool):
    assert looks_like_model_concurrency_limit(message) is expected


@pytest.mark.parametrize(
    ("value", "expected"), [("image", True), ("audio", True), ("text", False), ("IMAGE", False)]
)
def test_可重试的媒体种类(value: Any, expected: bool):
    assert is_retry_media_kind(value) is expected


@pytest.mark.parametrize("value", [U, None, 1, {}, []])
def test_可重试的媒体种类_非字符串一律为假(value: Any):
    assert is_retry_media_kind(value) is False


@pytest.mark.parametrize(
    ("value", "expected"),
    [("", None), ("a", "a"), (0, None), (None, None), (U, None), ([], None), ({}, None)],
)
def test_读字符串(value: Any, expected: Any):
    assert read_string(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (["a", 1, None, "b"], ["a", "b"]),
        ([], []),
        ("x", []),
        (U, []),
        ([[], {}], []),
    ],
)
def test_读字符串数组(value: Any, expected: list):
    assert read_string_array(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ({"a": "1", "b": 2, "c": None}, {"a": "1"}),
        ({}, {}),
        ([], None),
        ("", None),
        (0, None),
        (None, None),
        (U, None),
        ({"a": []}, {}),
    ],
)
def test_读字符串记录(value: Any, expected: Any):
    assert read_string_record(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [({}, {}), ([], None), ("x", None), (0, None), ("", None), (None, None), (U, None)],
)
def test_读草稿对象(value: Any, expected: Any):
    assert read_draft(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ({"popoverDraft": {"i2i": {"prompt": "p"}}}, {"i2i": {"prompt": "p"}}),
        ({"popoverDraft": None}, {}),
        ({"popoverDraft": []}, {}),
        ({}, {}),
    ],
)
def test_取草稿表(value: Any, expected: dict):
    assert get_draft_map(value) == expected


PREAMBLE = (
    "Text within <reference_text> serves as background material only. "
    "Treat <user_prompt> as the main instruction."
)
SECTION = f"{PREAMBLE}\n\n<reference_text>\nref\n</reference_text>"


@pytest.mark.parametrize(
    ("reference", "prompt", "expected"),
    [
        ("ref", "prompt", f"{SECTION}\n\n<user_prompt>\nprompt\n</user_prompt>"),
        ("", "prompt", "prompt"),
        ("   ", "prompt", "prompt"),
        # ⚠️ 提示词为空时**参考正文兼作 `<user_prompt>`**（主指令位不能缺）——恒拼两段。
        ("ref", "", f"{SECTION}\n\n<user_prompt>\nref\n</user_prompt>"),
        ("ref", "  ", f"{SECTION}\n\n<user_prompt>\nref\n</user_prompt>"),
        ("  ref  ", "  p  ", f"{SECTION}\n\n<user_prompt>\np\n</user_prompt>"),
        # ⚠️ U+FEFF 是 JS 的空白 → 参考段被判空。
        ("\ufeff", "p", "p"),
        # ⚠️ U+0085 **不是** JS 的空白 → 它进得了 `<user_prompt>` 那一段。
        (
            "r",
            "\u0085",
            f"{PREAMBLE}\n\n<reference_text>\nr\n</reference_text>"
            "\n\n<user_prompt>\n\u0085\n</user_prompt>",
        ),
    ],
)
def test_拼参考文本(reference: str, prompt: str, expected: str):
    assert compose_prompt_with_reference_text(reference, prompt) == expected


def test_拼参考文本_幂等():
    once = compose_prompt_with_reference_text("ref", "画猫")
    assert compose_prompt_with_reference_text("ref", once) == once
    once_empty = compose_prompt_with_reference_text("ref", "")
    assert compose_prompt_with_reference_text("ref", once_empty) == once_empty


def test_拼参考文本_存量套娃两层_剥到不动点归一为单层():
    l1 = SECTION
    l2 = f"{SECTION}\n\n<user_prompt>\n{l1}\n</user_prompt>"
    expected = compose_prompt_with_reference_text("ref", "")
    assert compose_prompt_with_reference_text("ref", l2) == expected
    assert compose_prompt_with_reference_text("ref", l1) == expected


def test_拼参考文本_旧式只回参考段_参考正文当原提示词():
    # 旧契约「prompt 为空只回参考段」的写回值：剥壳后参考正文当原 prompt。
    expected = (
        f"{PREAMBLE}\n\n<reference_text>\n新参考\n</reference_text>"
        "\n\n<user_prompt>\nref\n</user_prompt>"
    )
    assert compose_prompt_with_reference_text("新参考", SECTION) == expected


def test_拼参考文本_前导句形状无关_非现行单行句仍剥():
    # 历史前导句（b4b 前，已改写成现行句）为非现行单行句、满足同一形状；
    # 此处用合成的非原句单行双标签 head 代表，不抄旧句原文。
    legacy = (
        "Legacy preamble mentioning <reference_text> and <user_prompt>.\n\n"
        "<reference_text>\nref\n</reference_text>"
    )
    assert compose_prompt_with_reference_text("ref", legacy) == compose_prompt_with_reference_text(
        "ref", ""
    )


def test_拼参考文本_非shape不剥():
    not_shapes = [
        # a. head 多行
        "Line one\nLine two <reference_text> <user_prompt>\n\n<reference_text>\nREF\n</reference_text>",
        # b. 缺闭标签
        "Preamble <reference_text> <user_prompt>\n\n<reference_text>\nREF",
        # c. head 缺标签（无 <user_prompt>）
        "Preamble about <reference_text> only.\n\n<reference_text>\nREF\n</reference_text>",
        # d. 无 head（marker 在 index 0）
        "\n\n<reference_text>\nREF\n</reference_text>",
    ]
    for s in not_shapes:
        # 参考为空 ⇒ 返回「剥后的 prompt」：若误剥就会变，这里钉原样。
        assert compose_prompt_with_reference_text("", s) == s


# ── `canApplyGenerationAttempt` / `getPlaceholderFailureSkipReason` ──
# 这十二条是实跑表里那两列逐行搬过来的。⚠️ `U` 是 **`undefined`**，`None` 是 `null`
# —— 这两个值在 `===` 那一族里会分岔，所以下面**两种都用了**。

_ATTEMPT_CASES: list[tuple[str, Any, Any, Any]] = [
    ("null-node", None, U, U),
    ("no-key-undef-arg", {"type": "placeholder", "data": {"status": "generating"}}, U, U),
    (
        "null-in-data",
        {"type": "placeholder", "data": {"status": "generating", "generationAttemptId": None}},
        U,
        U,
    ),
    (
        "a-arg-a",
        {"type": "placeholder", "data": {"status": "generating", "generationAttemptId": "a"}},
        "a",
        U,
    ),
    (
        "a-arg-b",
        {"type": "placeholder", "data": {"status": "generating", "generationAttemptId": "a"}},
        "b",
        U,
    ),
    ("image-inflight", {"type": "image", "data": {"status": "generating"}}, U, U),
    ("image-inflight-a", {"type": "image", "data": {"status": "generating"}}, "a", U),
    ("image-inflight-legacy", {"type": "image", "data": {"status": "generating"}}, "legacy:x", U),
    ("text-node", {"type": "text", "data": {"status": "generating"}}, U, U),
    ("image-notinflight", {"type": "image", "data": {"status": "error"}}, U, U),
    (
        "cloudtask-mismatch",
        {"type": "image", "data": {"status": "generating", "cloudTaskId": "t1"}},
        U,
        "t2",
    ),
    (
        "cloudtask-match",
        {"type": "image", "data": {"status": "generating", "cloudTaskId": "t1"}},
        U,
        "t1",
    ),
]

_CAN_APPLY = {
    "null-node": False,
    "no-key-undef-arg": True,
    "null-in-data": False,
    "a-arg-a": True,
    "a-arg-b": False,
    "image-inflight": True,
    "image-inflight-a": False,
    "image-inflight-legacy": True,
    "text-node": True,
    "image-notinflight": True,
    "cloudtask-mismatch": True,
    "cloudtask-match": True,
}

_SKIP_REASON = {
    "null-node": None,
    "no-key-undef-arg": None,
    "null-in-data": None,
    "a-arg-a": None,
    "a-arg-b": "stale_attempt",
    "image-inflight": None,
    "image-inflight-a": "stale_attempt",
    "image-inflight-legacy": None,
    "text-node": "already_upgraded",
    "image-notinflight": "already_upgraded",
    "cloudtask-mismatch": "stale_task",
    "cloudtask-match": None,
}


@pytest.mark.parametrize(("name", "node", "attempt", "cloud_task"), _ATTEMPT_CASES)
def test_能不能应用这次尝试(name: str, node: Any, attempt: Any, cloud_task: Any):
    assert can_apply_generation_attempt(node, attempt, cloud_task) is _CAN_APPLY[name]


@pytest.mark.parametrize(("name", "node", "attempt", "cloud_task"), _ATTEMPT_CASES)
def test_跳过理由(name: str, node: Any, attempt: Any, cloud_task: Any):
    # 注意实参次序：skip 的第二个参数是 **cloudTaskId**，第三个才是 attemptId。
    assert get_placeholder_failure_skip_reason(node, cloud_task, attempt) == _SKIP_REASON[name]


def test_跳过理由_节点不在时不算跳过():
    """⚠️ 第一句是 `if (!targetNode) return void 0;`——**不是** `"not_found"`。

    节点不在走到的是 `updatePlaceholderData` 那句空清单早退（那里才叫 not_found）。
    """
    assert get_placeholder_failure_skip_reason(None, U, U) is None


def test_非在途节点不可应用生成尝试():
    """走 placeholder 分支时，in-flight 是最后一道闸，不能在非在途节点上放行。

    两个节点的 data 都不带 generationAttemptId，且传入非 legacy 的 "a"：
    identity 不等、scope 由 placeholder 放行，最终必须由 in-flight 判据决定。
    """
    not_in_flight = {"type": "placeholder", "data": {"status": "error"}}
    in_flight = {"type": "placeholder", "data": {"status": "generating"}}

    assert can_apply_generation_attempt(not_in_flight, "a", U) is False
    assert can_apply_generation_attempt(in_flight, "a", U) is True


# ── `buildGenerationRefundPatch` / `updatePlaceholderData` ──────────


@pytest.mark.parametrize(
    ("billing", "expected"),
    [
        (U, {}),
        (None, {}),
        ({}, {}),
        ({"refundStatus": "pending", "refundedCredits": 5}, {"refundStatus": "pending"}),
        (
            {"refundStatus": "refunded", "refundedCredits": 5},
            {"refundStatus": "refunded", "refundedCredits": 5},
        ),
        ({"refundStatus": "refunded"}, {"refundStatus": "refunded"}),
        (5, {}),
        ("x", {}),
    ],
)
def test_退款补丁_三个键恒在但值可能被丢掉(billing: Any, expected: dict):
    """⚠️ 键**恒在**（三个），值 `undefined` 的那些由 `JSON.stringify` 丢掉。

    这个函数回的是"带 `UNDEFINED` 值的三键体"，`update_placeholder_data` 才把
    `UNDEFINED` 兑现成"删键"。所以这里断的是**兑现之后**的净效果。
    """
    patch = build_generation_refund_patch(billing)
    assert list(patch.keys()) == ["refundStatus", "refundedCredits", "refundRecheckedAt"]
    assert {k: v for k, v in patch.items() if v is not UNDEFINED} == expected


def test_退款补丁_抹掉上一轮那条横幅():
    """终局失败拿不到计费证据时，必须把**上一轮**的状态抹掉。

    `{...existing.data, ...patch}` + `JSON.stringify` 的净效果就是删掉这三个键——
    **不是**写成 `null`（写成 `null` 会让前端把"没有状态"读成"状态是空"）。
    """
    canvas = {
        "mode": "freeform",
        "nodes": [
            {
                "id": "p",
                "type": "placeholder",
                "data": {
                    "status": "generating",
                    "refundStatus": "pending",
                    "refundedCredits": 3,
                    "refundRecheckedAt": "t",
                },
            }
        ],
        "edges": [],
    }
    out = update_placeholder_data(canvas, "p", build_generation_refund_patch(U))
    assert out["updatedNodes"][0]["data"] == {"status": "generating"}


def test_更新占位数据_浅合并_没提到的键留着():
    canvas = {
        "mode": "freeform",
        "nodes": [{"id": "p", "type": "placeholder", "data": {"status": "generating", "keep": 1}}],
        "edges": [],
    }
    out = update_placeholder_data(canvas, "p", {"status": "error"})
    assert out["updatedNodes"][0]["data"] == {"status": "error", "keep": 1}


def test_更新占位数据_找不到时回同一份画布与空清单():
    canvas = {"mode": "freeform", "nodes": [{"id": "p", "type": "placeholder"}], "edges": []}
    out = update_placeholder_data(canvas, "zzz", {})
    assert out["canvas"] is canvas
    assert out["updatedNodes"] == []


def test_更新占位数据_键序照_JS_对象展开():
    """更新按 JS 对象展开语义——**已有键保持原位**，新键追加在后面。"""
    canvas = {
        "mode": "freeform",
        "nodes": [{"id": "p", "type": "placeholder", "data": {"status": "generating", "keep": 1}}],
        "edges": [],
    }
    out = update_placeholder_data(canvas, "p", {"status": "error", "errorMessage": "boom"})
    assert list(out["updatedNodes"][0]["data"].keys()) == ["status", "keep", "errorMessage"]


def test_更新占位数据_节点没有数据袋时补丁成为它的全部():
    canvas = {"mode": "f", "nodes": [{"id": "a", "type": "image"}], "edges": []}
    out = update_placeholder_data(canvas, "a", {"status": "error"})
    assert out["canvas"]["nodes"][0] == {"id": "a", "type": "image", "data": {"status": "error"}}


# ── `findStaleErrorPlaceholders` ────────────────────────────────────


def _stale_fixture() -> dict:
    return {
        "mode": "freeform",
        "nodes": [
            {"id": "p1", "type": "placeholder", "data": {"status": "error", "prompt": "same"}},
            {"id": "p2", "type": "placeholder", "data": {"status": "recoverable_error", "prompt": "same"}},
            {"id": "p3", "type": "placeholder", "data": {"status": "error", "prompt": "other"}},
            {"id": "p4", "type": "image", "data": {"status": "error", "prompt": "same"}},
            {"id": "p5", "type": "placeholder", "data": {"status": "error", "prompt": "same"}},
        ],
        "edges": [
            {"id": "e1", "source": "src", "target": "p1"},
            {"id": "e2", "source": "src", "target": "p2"},
            {"id": "e3", "source": "src", "target": "p3"},
            {"id": "e4", "source": "src", "target": "p4"},
            {"id": "e5", "source": "other", "target": "p5"},
        ],
    }


def test_陈旧错误卡_四条判据缺一不可():
    """p2 状态不对、p3 提示词不对、p4 类型不对、p5 来源不对——**只剩 p1**。"""
    assert find_stale_error_placeholders(_stale_fixture(), "src", "same") == ["p1"]


def test_陈旧错误卡_没有出边时回空表():
    fixture = _stale_fixture()
    assert find_stale_error_placeholders({"nodes": fixture["nodes"], "edges": []}, "src", "same") == []


def test_陈旧错误卡_两边都没提示词也算相等():
    """两边都缺省时相等。"""
    canvas = {
        "nodes": [{"id": "x", "type": "placeholder", "data": {"status": "error"}}],
        "edges": [{"source": "s", "target": "x"}],
    }
    assert find_stale_error_placeholders(canvas, "s", None) == ["x"]


def test_陈旧错误卡_只扫_error_不扫另两套状态集():
    """`recoverable_error` / `status_unknown` / `queue_paused` **都不算**。"""
    canvas = {
        "nodes": [
            {"id": "a", "type": "placeholder", "data": {"status": "recoverable_error", "prompt": "p"}},
            {"id": "b", "type": "placeholder", "data": {"status": "status_unknown", "prompt": "p"}},
            {"id": "c", "type": "placeholder", "data": {"status": "queue_paused", "prompt": "p"}},
        ],
        "edges": [{"source": "s", "target": i} for i in ("a", "b", "c")],
    }
    assert find_stale_error_placeholders(canvas, "s", "p") == []


# ── `findCanvasNodesByAssetId` / `resolveCanvasNodeId` ──────────────


def _asset_canvas() -> dict:
    return {
        "nodes": [
            {"id": "n1", "assetId": "A1"},
            {"id": "n2", "data": {"assetId": "A1"}},
            {"id": "A1"},
            {"id": "n4", "assetId": "A9"},
        ],
        "edges": [],
    }


def test_按资产找节点_三支判据都算():
    """`node.assetId` / `data.assetId` / **节点 id 里编出来的 assetId**（第三支兜底）。"""
    assert [n["id"] for n in find_canvas_nodes_by_asset_id(_asset_canvas(), "A1")] == ["n1", "n2", "A1"]


def test_按资产找节点_空资产_id_回空表():
    """`if (!assetId) return [];`——JS 真值，`""` 不算。"""
    assert find_canvas_nodes_by_asset_id(_asset_canvas(), "") == []


@pytest.mark.parametrize(
    ("identity", "expected"), [("n1", "n1"), ("A1", "A1"), ("A9", "n4"), ("zzz", None), ("", None)]
)
def test_解析画布节点_id(identity: str, expected: str | None):
    assert resolve_canvas_node_id(_asset_canvas(), identity) == expected


def test_解析画布节点_id_资产对应有歧义就放弃():
    """`matches.length !== 1` → `undefined`——**不挑第一个**。"""
    canvas = {"nodes": [{"id": "n1", "assetId": "A1"}, {"id": "n2", "assetId": "A1"}], "edges": []}
    assert resolve_canvas_node_id(canvas, "A1") is None


def test_第一条入边_自环不算():
    canvas = {
        "nodes": [],
        "edges": [
            {"source": "s", "target": "p"},
            {"source": "p", "target": "p"},
            {"source": "t", "target": "p"},
        ],
    }
    assert first_incoming_source_node_id(canvas, "p") == "s"


def test_第一条入边_只有自环时没有():
    assert first_incoming_source_node_id({"nodes": [], "edges": [{"source": "p", "target": "p"}]}, "p") is None


# ── `resolveRetryModel` / `buildRetryPayloadFromPlaceholder` ────────

_POOL = [
    {"id": "M1", "model_name": "mn1", "name": "n1", "publicToken": "tok1", "backend": "be1"},
    {"id": "M2", "model_name": "mn2", "backend": "be2"},
]


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        # `model_id` 显式那一支：名册里没有也照样回（`explicit` 那个短路不查名册），
        # 但 `backend` 的兜底取不到 → **这个键缺席**（不是 `null`）。
        ({"model_id": "M9"}, {"modelId": "M9"}),
        ({"model_id": "M9", "backend": "b9"}, {"modelId": "M9", "backend": "b9"}),
        ({"model_id": "M1"}, {"modelId": "M1", "backend": "be1"}),
        # `model` 那一支：四个键**都要查**（`id` / `model_name` / `name` / `publicToken`）。
        # 漏掉 `model_name` 是实跑比对当场抓到的 bug，下面四行防它回归。
        ({"model": "mn1"}, {"modelId": "M1", "backend": "be1"}),
        ({"model": "n1"}, {"modelId": "M1", "backend": "be1"}),
        ({"model": "tok1"}, {"modelId": "M1", "backend": "be1"}),
        ({"model": "mn2"}, {"modelId": "M2", "backend": "be2"}),
        ({"model": "zzz"}, None),
        ({}, None),
        ({"model": ""}, None),
        ({"model_id": None, "model": "mn1"}, {"modelId": "M1", "backend": "be1"}),
        ({"model_id": "", "model": "mn1"}, {"modelId": "M1", "backend": "be1"}),
    ],
)
def test_解析重试用的模型(data: dict, expected: dict | None):
    assert resolve_retry_model(data, "image", _POOL) == expected


def test_解析重试用的模型_没喂池时只有_model_id_那条路走得通():
    """不喂池（默认 `()`）时的形状——`model` 那条路恒回 `None`。

    ⚠️ 这**不是**"名册缺席"（名册已经接上了，见
    `test_fail_隐式并发重试载荷_经真实路由字节一致`）——它说的是
    **`resolve_retry_model` 这个纯函数自己的默认值**：不喂池就没得查。
    留着它是为了钉住"路只挂在池上"这件事：`model_id` 那支靠 `explicit` 短路、
    **不查池**也能定 modelId（只有 `backend` 的兜底取不到）。
    """
    assert resolve_retry_model({"model": "mn1"}, "image") is None
    assert resolve_retry_model({"model_id": "M1"}, "image") == {"modelId": "M1"}


# ── `modelPoolForRetryKind`：**投影过的池，不是裸表** ────────────────
#
# ⚠️ 同一族里有两套池，形状不同：一套用**裸表**，一套用**两区域投影 + stripRegion**。

# 两处只差一个 `stripRegion`——而它删掉的四个键里**有 `publicToken`**。


def test_名册池_两区域投影_重复项与删键():
    from canvas import model_registries as registries
    from canvas.placeholder_lifecycle import model_pool_for_retry_kind

    pool = model_pool_for_retry_kind(registries.MODEL_REGISTRIES, "image")
    table = registries.IMAGE_MODELS
    # 没标 region 的模型两个区域各出现一次 → 池比表长
    assert len(pool) > len(table)
    # 四个"只在某个区域里认"的键都被 stripRegion 删掉
    for entry in pool:
        for key in ("region", "seriesId", "publicToken", "selectionAliases"):
            assert key not in entry, f"stripRegion 该删掉 {key}"
    # 其余键原样留着（`backend` 就是待会儿要用的那一个）
    assert all("backend" in entry or "backend" not in entry for entry in pool)


def test_名册池_只有_image_那支排序():
    """`sortImageModelsForDisplay` 只挂在 image 那一条链上——video / audio 不排。

    真表当前没有 id 落在 `IMAGE_MODEL_DISPLAY_ORDER` 里，排序在读数上不可观测；
    这里用**合成表**钉住那一支：`g-image-2` 排在表尾也必须被排到 pool 最前。
    """
    from canvas.placeholder_lifecycle import model_pool_for_retry_kind

    pool = model_pool_for_retry_kind(
        {"image": [{"id": "other"}, {"id": "g-image-2"}]}, "image"
    )
    assert pool[0]["id"] == "g-image-2"


def test_名册池_三选一的_else_支是_audio():
    """`kind === "image" ? … : kind === "video" ? … : getAudioModels`——**else 是 audio**。

    不是“认不出来就空表”。保持该判据，别改成更“合理”的那一版。
    """
    from canvas import model_registries as registries
    from canvas.placeholder_lifecycle import model_pool_for_retry_kind

    assert model_pool_for_retry_kind(registries.MODEL_REGISTRIES, "text") == model_pool_for_retry_kind(
        registries.MODEL_REGISTRIES, "audio"
    )
    assert model_pool_for_retry_kind(registries.MODEL_REGISTRIES, None) == model_pool_for_retry_kind(
        registries.MODEL_REGISTRIES, "audio"
    )


def test_名册池_publicToken_那一支在投影池里永远匹配不上():
    """⚠️ **这一条是"池形状"的活分叉，实测出来的**。

    | 喂什么池 | `{model: "gpt_image_2"}` |
    |---|---|
    | 投影池 | **`None`**——`stripRegion` 把 `publicToken` 删了 |
    | 裸表 | `{"modelId":"gpt-image-2","backend":"openai"}` |

    所以"把裸表当池喂进去"会**多出一支能匹配上**，而那一支在投影池上是死的。
    `resolve_retry_model` 的第三支（`m.publicToken === rawModel`）保留该判据，
    它在 unit 层是对的（池里真有 `publicToken` 时命中）——
    错的是**喂裸表**，不是那个函数。
    """
    from canvas import model_registries as registries
    from canvas.placeholder_lifecycle import model_pool_for_retry_kind

    pool = model_pool_for_retry_kind(registries.MODEL_REGISTRIES, "image")
    assert resolve_retry_model({"model": "gpt_image_2"}, "image", pool) is None
    assert resolve_retry_model({"model": "gpt_image_2"}, "image", registries.IMAGE_MODELS) == {
        "modelId": "gpt-image-2",
        "backend": "openai",
    }
    # 同一张模型的**上游名**在两种池里都命中（`model_name` 没被 stripRegion 删）
    assert resolve_retry_model({"model": "gpt-image-2"}, "image", pool) == {
        "modelId": "gpt-image-2",
        "backend": "openai",
    }


_RETRY_CANVAS = {
    "mode": "f",
    "nodes": [],
    "edges": [{"source": "src", "target": "p"}, {"source": "p", "target": "p"}],
}
_REF_FULL = {"imagePaths": ["ri"], "videoPaths": ["rv"], "audioPaths": ["ra"], "textPaths": ["rt"]}
_REF_EMPTY = {"imagePaths": [], "videoPaths": [], "audioPaths": [], "textPaths": []}
_BASE = {"sourceNodeId": "src", "prompt": "", "modelId": "M1", "params": {}, "backend": "be1"}


def test_重试载荷_图片形状():
    assert build_retry_payload_from_placeholder(
        _RETRY_CANVAS, "p", {"model": "mn1"}, "image", _REF_FULL, _POOL
    ) == {**_BASE, "kind": "image", "imagePaths": ["ri"], "textPaths": ["rt"]}


def test_重试载荷_视频形状():
    assert build_retry_payload_from_placeholder(
        _RETRY_CANVAS, "p", {"model": "mn1"}, "video", _REF_FULL, _POOL
    ) == {
        **_BASE,
        "kind": "video",
        "imagePaths": ["ri"],
        "videoPaths": ["rv"],
        "audioPaths": ["ra"],
        "textPaths": ["rt"],
    }


def test_重试载荷_音频形状():
    assert build_retry_payload_from_placeholder(
        _RETRY_CANVAS, "p", {"model": "mn1"}, "audio", _REF_FULL, _POOL
    ) == {**_BASE, "kind": "audio", "imagePaths": ["ri"], "audioPaths": ["ra"], "textPaths": ["rt"]}


def test_重试载荷_音频空参考时不写那两个键():
    """⚠️ audio 那一支的空数组判据与 image / video **相反**：非空才写这个键。"""
    assert build_retry_payload_from_placeholder(
        _RETRY_CANVAS, "p", {"model": "mn1"}, "audio", _REF_EMPTY, _POOL
    ) == {**_BASE, "kind": "audio", "textPaths": []}


def test_重试载荷_图片空参考要写空表():
    payload = build_retry_payload_from_placeholder(
        _RETRY_CANVAS, "p", {"model": "mn1"}, "image", _REF_EMPTY, _POOL
    )
    assert payload is not None
    assert payload["imagePaths"] == []
    assert payload["textPaths"] == []


def test_重试载荷_缺来源或缺模型都不产():
    assert (
        build_retry_payload_from_placeholder(
            {"nodes": [], "edges": []}, "p", {"model": "mn1"}, "image", _REF_FULL, _POOL
        )
        is None
    )
    assert build_retry_payload_from_placeholder(_RETRY_CANVAS, "p", {}, "image", _REF_FULL, _POOL) is None


def test_重试载荷_草稿优先于节点数据():
    data = {
        "model": "mn1",
        "popoverDraft": {
            "i2i": {
                "prompt": "dp",
                "modelId": "M2",
                "imagePaths": ["di"],
                "textPaths": ["dt"],
                "params": {"a": "1"},
            }
        },
    }
    assert build_retry_payload_from_placeholder(_RETRY_CANVAS, "p", data, "image", _REF_FULL, _POOL) == {
        "sourceNodeId": "src",
        "prompt": "dp",
        "modelId": "M2",
        "params": {"a": "1"},
        "backend": "be1",
        "kind": "image",
        "imagePaths": ["di"],
        "textPaths": ["dt"],
    }


def test_重试载荷_草稿的空_textPaths_也照用():
    """`Array.isArray(draft?.textPaths)` → **是数组就用**，哪怕空表。"""
    data = {"model": "mn1", "popoverDraft": {"i2i": {"textPaths": []}}}
    payload = build_retry_payload_from_placeholder(_RETRY_CANVAS, "p", data, "image", _REF_FULL, _POOL)
    assert payload is not None and payload["textPaths"] == []


# ── `previewForCardErrorLog` ────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"),
    [("", "<none>"), (None, "<none>"), (U, "<none>"), ("  a   b  ", "a b"), ("a\nb", "a b")],
)
def test_日志预览(value: Any, expected: str):
    assert preview_for_card_error_log(value) == expected


def test_日志预览_截到_120_个码元():
    assert preview_for_card_error_log("x" * 130) == "x" * 120 + "..."


def test_日志预览_在_FEFF_这一格也要字节一致():
    """⚠️ 这一格曾经有过实现差异：期望回空串，第一版回了原字符。

    正确做法是两步：先压空白再 `.trim()`；第一版只做了前一半，
    而且 Python 的 `\\s` **不含 `U+FEFF`**——于是那个字符原样留着。

    修法不是再写一份
    `trim_text` 去掉的正是 `U+FEFF`，与正则漏掉的那一半**正好互补**。
    机械闸 `test_bare_strip_call_sites` 抓的也是这一处。

    > 教训：**换掉那个显眼的函数不等于换掉了那条语义**——"哪些空白算空白"这一条
    > 同时住在两处（正则里一处、`strip` 里一处），只改显眼的那一处不够。
    """
    assert preview_for_card_error_log("\ufeff") == ""


# ══════════════════════════════════════════════════════════════════
# HTTP 层：POST api/canvas/placeholder（201）
# ══════════════════════════════════════════════════════════════════


def _placeholder_body(**overrides: Any) -> dict:
    body = {"sourceNodeId": "img", "prompt": "p", "model": "m"}
    body.update(overrides)
    return body


def _seed_source(client: TestClient) -> None:
    _seed(
        client,
        {
            "version": 1,
            "mode": "freeform",
            "nodes": [{"id": "img", "type": "image", "positions": {}}],
            "edges": [],
        },
    )


def test_placeholder_回_201(client: TestClient):
    """`@Post("placeholder")` **没有** `@HttpCode` ⇒ 上游服务默认 `CREATED`。"""
    _seed_source(client)
    response = client.post("/api/canvas/placeholder", json=_placeholder_body())
    assert response.status_code == 201, response.text


def test_placeholder_出网体只有一个键(client: TestClient):
    _seed_source(client)
    response = client.post("/api/canvas/placeholder", json=_placeholder_body())
    assert list(response.json().keys()) == ["placeholderId"]


def test_placeholder_卡片真的落盘了(client: TestClient):
    _seed_source(client)
    placeholder_id = client.post("/api/canvas/placeholder", json=_placeholder_body()).json()["placeholderId"]
    node = _node(_read_canvas(client), placeholder_id)
    assert node is not None
    assert node["type"] == "placeholder"
    assert node["data"]["status"] == "generating"
    assert node["data"]["prompt"] == "p"
    assert node["data"]["model"] == "m"


def test_placeholder_generating_要种下计时起点(client: TestClient):
    _seed_source(client)
    placeholder_id = client.post("/api/canvas/placeholder", json=_placeholder_body()).json()["placeholderId"]
    data = _node(_read_canvas(client), placeholder_id)["data"]
    assert data["generationStartedAt"] == data["createdAt"]


def test_placeholder_要连一条派生边回来源(client: TestClient):
    _seed_source(client)
    placeholder_id = client.post("/api/canvas/placeholder", json=_placeholder_body()).json()["placeholderId"]
    edges = _read_canvas(client)["edges"]
    assert any(e["source"] == "img" and e["target"] == placeholder_id for e in edges)


def test_placeholder_空串的_mediaType_不写进节点(client: TestClient):
    """控制器是 `...body.mediaType ? {mediaType} : {}`——**JS 真值**，空串不传下去。"""
    _seed_source(client)
    placeholder_id = client.post(
        "/api/canvas/placeholder", json=_placeholder_body(mediaType="")
    ).json()["placeholderId"]
    assert "mediaType" not in _node(_read_canvas(client), placeholder_id)["data"]


def test_placeholder_给了_mediaType_要写进去(client: TestClient):
    _seed_source(client)
    placeholder_id = client.post(
        "/api/canvas/placeholder", json=_placeholder_body(mediaType="image")
    ).json()["placeholderId"]
    assert _node(_read_canvas(client), placeholder_id)["data"]["mediaType"] == "image"


def test_placeholder_会扫掉同源同提示词上的旧红卡(client: TestClient):
    """重试场景：旧红卡与新建卡在**同一次画布写**里完成。"""
    _seed(
        client,
        {
            "version": 1,
            "mode": "freeform",
            "nodes": [
                {"id": "img", "type": "image", "positions": {}},
                {
                    "id": "old",
                    "type": "placeholder",
                    "positions": {},
                    "data": {"status": "error", "prompt": "p"},
                },
            ],
            "edges": [{"id": "e-old", "source": "img", "target": "old", "type": "derivation"}],
        },
    )
    client.post("/api/canvas/placeholder", json=_placeholder_body())
    canvas = _read_canvas(client)
    assert _node(canvas, "old") is None
    assert not any(e["id"] == "e-old" for e in canvas["edges"])


def test_placeholder_别的提示词上的红卡不动(client: TestClient):
    _seed(
        client,
        {
            "version": 1,
            "mode": "freeform",
            "nodes": [
                {"id": "img", "type": "image", "positions": {}},
                {
                    "id": "keep",
                    "type": "placeholder",
                    "positions": {},
                    "data": {"status": "error", "prompt": "别的"},
                },
            ],
            "edges": [{"id": "e-keep", "source": "img", "target": "keep", "type": "derivation"}],
        },
    )
    client.post("/api/canvas/placeholder", json=_placeholder_body())
    assert _node(_read_canvas(client), "keep") is not None


def test_placeholder_来源找不到_回结构化五个键(client: TestClient):
    """`PLACEHOLDER_SOURCE_NOT_FOUND`——**不是** `{code, message}`。"""
    _seed(client, {"version": 1, "mode": "freeform", "nodes": [], "edges": []})
    response = client.post("/api/canvas/placeholder", json=_placeholder_body(sourceNodeId="nope"))
    assert response.status_code == 400, response.text
    assert list(response.json().keys()) == [
        "code",
        "message",
        "sourceNodeId",
        "referenceAssetIds",
        "candidateNodeIds",
    ]
    assert response.json()["code"] == "PLACEHOLDER_SOURCE_NOT_FOUND"


def test_placeholder_来源找不到时一个字都不落盘(client: TestClient):
    _seed(client, {"version": 1, "mode": "freeform", "nodes": [], "edges": []})
    before = _digest(_canvas_path(client))
    client.post("/api/canvas/placeholder", json=_placeholder_body(sourceNodeId="nope"))
    assert _digest(_canvas_path(client)) == before


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("sourceNodeId", None),
        ("sourceNodeId", 1),
        ("sourceNodeId", ""),
        ("prompt", None),
        ("prompt", []),
        ("prompt", ""),
        ("model", None),
        ("model", {}),
        ("model", ""),
    ],
)
def test_placeholder_必填字段不合契约回_400(client: TestClient, field: str, value: Any):
    response = client.post("/api/canvas/placeholder", json=_placeholder_body(**{field: value}))
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "INVALID_REQUEST"


def test_placeholder_缺掉必填字段也回_400(client: TestClient):
    response = client.post("/api/canvas/placeholder", json={"prompt": "p", "model": "m"})
    assert response.status_code == 400


@pytest.mark.parametrize(("field", "value"), [("mediaType", 1), ("aspectRatio", [])])
def test_placeholder_可选字段给了非字符串回_400(client: TestClient, field: str, value: Any):
    response = client.post("/api/canvas/placeholder", json=_placeholder_body(**{field: value}))
    assert response.status_code == 400, response.text


@pytest.mark.parametrize(
    ("field", "value"), [("mediaType", None), ("aspectRatio", None), ("mediaType", "")]
)
def test_placeholder_可选字段_null_与空串都放行(client: TestClient, field: str, value: Any):
    """`@IsOptional()` 跳过 `null`；`@IsString()` 对空串为真。两格都合法。"""
    _seed_source(client)
    assert (
        client.post("/api/canvas/placeholder", json=_placeholder_body(**{field: value})).status_code
        == 201
    )


def test_placeholder_未知字段回_400(client: TestClient):
    """全局 `ValidationPipe` 的 `forbidNonWhitelisted`。"""
    response = client.post("/api/canvas/placeholder", json=_placeholder_body(foo=1))
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "property foo should not exist"


@pytest.mark.parametrize("name", ["toString", "prototype", "__proto__", "constructor", "valueOf"])
def test_placeholder_原型链那十三个名字不算未知字段(client: TestClient, name: str):
    """两条机制合起来那 13 个：查表读到原型链 / 校验前被 `delete`。**有意保留，不是漏判。**"""
    _seed_source(client)
    response = client.post("/api/canvas/placeholder", json=_placeholder_body(**{name: 1}))
    assert response.status_code == 201, response.text


def test_placeholder_body_不是对象也回_400(client: TestClient):
    assert client.post("/api/canvas/placeholder", json=[]).status_code == 400


def test_placeholder_空_body_回_400(client: TestClient):
    response = client.post("/api/canvas/placeholder", content=b"")
    assert response.status_code == 400
    assert response.json()["message"] == "sourceNodeId must be a non-empty string"


def test_placeholder_非法_JSON_回_400(client: TestClient):
    response = client.post("/api/canvas/placeholder", content=b"{not json")
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_JSON"


# ══════════════════════════════════════════════════════════════════
# HTTP 层：POST api/canvas/placeholder/fail（204）
# ══════════════════════════════════════════════════════════════════


def _fail_body(**overrides: Any) -> dict:
    body = {"placeholderId": "p", "errorMessage": "boom"}
    body.update(overrides)
    return body


def _seed_placeholder(client: TestClient, node_data: dict | None = None) -> None:
    _seed(
        client,
        {
            "version": 1,
            "mode": "freeform",
            "nodes": [
                {"id": "img", "type": "image", "positions": {}},
                {
                    "id": "p",
                    "type": "placeholder",
                    "positions": {"freeform": {"x": 0, "y": 0}},
                    "data": node_data if node_data is not None else {"status": "generating", "prompt": "pp"},
                },
            ],
            "edges": [{"id": "e-p", "source": "img", "target": "p", "type": "derivation"}],
        },
    )


def test_fail_回_204(client: TestClient):
    """`@HttpCode(204)` 是**显式覆盖**，不是默认值。"""
    _seed_placeholder(client)
    assert client.post("/api/canvas/placeholder/fail", json=_fail_body()).status_code == 204


def test_fail_没有响应体_不是空对象(client: TestClient):
    """控制器 `await` 完就结束，服务方法也没有返回值——`b""`，不是 `b"{}"`。"""
    _seed_placeholder(client)
    response = client.post("/api/canvas/placeholder/fail", json=_fail_body())
    assert response.content == b""


def test_fail_翻成错误态并写下文案(client: TestClient):
    _seed_placeholder(client)
    client.post("/api/canvas/placeholder/fail", json=_fail_body())
    data = _node(_read_canvas(client), "p")["data"]
    assert data["status"] == "error"
    assert data["errorMessage"] == "boom"


def test_fail_要抹掉上一轮的退款横幅(client: TestClient):
    _seed_placeholder(
        client,
        {"status": "generating", "refundStatus": "pending", "refundedCredits": 3, "refundRecheckedAt": "t"},
    )
    client.post("/api/canvas/placeholder/fail", json=_fail_body())
    data = _node(_read_canvas(client), "p")["data"]
    assert "refundStatus" not in data
    assert "refundedCredits" not in data
    assert "refundRecheckedAt" not in data


def test_fail_服务端给的成功标记要换成兜底文案(client: TestClient):
    """`"0"` 是 `NON_FAILURE_ERROR_TOKENS` 之一——**不进**用户看得见的那个字段。"""
    _seed_placeholder(client)
    client.post("/api/canvas/placeholder/fail", json=_fail_body(errorMessage="0"))
    assert _node(_read_canvas(client), "p")["data"]["errorMessage"] == "Generation didn't finish. Please try again."


def test_fail_中文语言下兜底文案是中文(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    # ★ 语言读面是**加载时快照**；`setenv`
    # 在 import 之后不再生效（2026-09-24 订正：早期版本这里 `setenv` 管用，是因为当时
    # 那条读面每次读 env——这正是本用例要区分的两种形状。
    from canvas import placeholder_lifecycle

    monkeypatch.setattr(placeholder_lifecycle, "USER_LANGUAGE_AT_LOAD", "zh")
    _seed_placeholder(client)
    client.post("/api/canvas/placeholder/fail", json=_fail_body(errorMessage="0"))
    assert _node(_read_canvas(client), "p")["data"]["errorMessage"] == "生成失败，请重试"


def test_fail_写_errorReason(client: TestClient):
    _seed_placeholder(client)
    client.post("/api/canvas/placeholder/fail", json=_fail_body(errorReason="content_policy_violation"))
    assert _node(_read_canvas(client), "p")["data"]["errorReason"] == "content_policy_violation"


def test_fail_写_retryPayload(client: TestClient):
    _seed_placeholder(client)
    client.post("/api/canvas/placeholder/fail", json=_fail_body(retryPayload={"kind": "image"}))
    assert _node(_read_canvas(client), "p")["data"]["retryPayload"] == {"kind": "image"}


def test_fail_不写_trace_那两个键(client: TestClient):
    """控制器把 `trace` **写死成 `void 0`**——`cloudTraceId` 永不出现。"""
    _seed_placeholder(client)
    client.post("/api/canvas/placeholder/fail", json=_fail_body())
    data = _node(_read_canvas(client), "p")["data"]
    assert "cloudTraceId" not in data and "cloudTaskId" not in data


def test_fail_id_找不到是_204_且权威文件一个字节都不动(client: TestClient):
    """幂等：`getPlaceholderFailureSkipReason` 不算跳过，落到空清单早退。"""
    _seed_placeholder(client)
    before = _digest(_canvas_path(client))
    response = client.post("/api/canvas/placeholder/fail", json=_fail_body(placeholderId="nope"))
    assert response.status_code == 204
    assert _digest(_canvas_path(client)) == before


def test_fail_对已经翻过错的占位符再来一次_仍是_204(client: TestClient):
    """`targetNode.type === Placeholder` 那一句让它**永远不**因"不在途"被跳过。"""
    _seed_placeholder(client)
    client.post("/api/canvas/placeholder/fail", json=_fail_body())
    assert client.post("/api/canvas/placeholder/fail", json=_fail_body()).status_code == 204


def test_fail_对不在途的真实图片节点_跳过且不动文件(client: TestClient):
    """`already_upgraded`：节点不是占位符、又不在途 → 跳过，不翻它的状态。"""
    _seed(
        client,
        {
            "version": 1,
            "mode": "freeform",
            "nodes": [{"id": "img", "type": "image", "positions": {}, "data": {"status": "done"}}],
            "edges": [],
        },
    )
    before = _digest(_canvas_path(client))
    response = client.post("/api/canvas/placeholder/fail", json=_fail_body(placeholderId="img"))
    assert response.status_code == 204
    assert _digest(_canvas_path(client)) == before


def test_fail_对在途的真实图片节点_照常翻错(client: TestClient):
    """在途的 image 节点也会被翻成错误态（它是"生成中的空卡"那一类）。"""
    _seed(
        client,
        {
            "version": 1,
            "mode": "freeform",
            "nodes": [{"id": "img", "type": "image", "positions": {}, "data": {"status": "generating"}}],
            "edges": [],
        },
    )
    client.post("/api/canvas/placeholder/fail", json=_fail_body(placeholderId="img"))
    assert _node(_read_canvas(client), "img")["data"]["status"] == "error"


def test_fail_已有图的在途卡_失败口不清旧资产(client: TestClient):
    """真失败口补牙：翻错时旧图必须留在卡上。

    路由级已有的失败用例是"引擎抛错"那条路（执行器只写 execution，不调本口），
    挡不住有人把清资产的逻辑塞进 `fail_placeholder`。这里用一张**在途但已有
    assetId/data.path 的图片卡**直接打本口：状态必须翻成 error，而旧资产引用、
    节点数与边必须原样；入口换成真失败口，尺子同
    `test_generate_routes.py::test_已有媒体卡_生成失败_旧资产不动`。
    """
    _seed(
        client,
        {
            "version": 1,
            "mode": "freeform",
            "nodes": [
                {
                    "id": "img",
                    "type": "image",
                    "positions": {},
                    "assetId": "asset-old",
                    "data": {
                        "status": "generating",
                        "name": "旧图",
                        "path": "output_files/old.png",
                        "prompt": "keep",
                    },
                },
                {"id": "other", "type": "image", "positions": {}},
            ],
            "edges": [
                {"id": "e-old", "source": "other", "target": "img", "type": "derivation"}
            ],
        },
    )
    before = _read_canvas(client)
    before_node = _node(before, "img")
    assert before_node is not None

    response = client.post(
        "/api/canvas/placeholder/fail", json=_fail_body(placeholderId="img")
    )
    assert response.status_code == 204, response.text

    after = _read_canvas(client)
    after_node = _node(after, "img")
    assert after_node is not None
    # 先证明这一口真的跑了，避免"被跳过所以资产当然没动"的假绿。
    assert after_node["data"]["status"] == "error"
    assert after_node["data"]["errorMessage"] == "boom"
    assert after_node.get("assetId") == before_node.get("assetId") == "asset-old"
    assert after_node["data"].get("path") == before_node["data"].get("path") == "output_files/old.png"
    assert len(after["nodes"]) == len(before["nodes"])
    assert after["edges"] == before["edges"]


def test_fail_认领过的槽位要把卡挪走(client: TestClient):
    """`claimedPlaceholderSlotIds.delete(id)` 回**真**时才挪卡。

    ⚠️ JS 的 `Set.delete` 回布尔（"本来在不在"），Python 的 `set.discard` 回 `None`
    ——所以这一位是我们自己量的（`_delete_claimed_slot`）。
    """
    _seed_placeholder(client)
    claimed_placeholder_slot_ids(client.app.state.canvas_service).add("p")
    client.post("/api/canvas/placeholder/fail", json=_fail_body())
    node = _node(_read_canvas(client), "p")
    assert node is not None
    assert node["positions"]["freeform"] != {"x": 0, "y": 0}


def test_fail_认领过的槽位那一条记录要被清掉(client: TestClient):
    _seed_placeholder(client)
    slots = claimed_placeholder_slot_ids(client.app.state.canvas_service)
    slots.add("p")
    client.post("/api/canvas/placeholder/fail", json=_fail_body())
    assert "p" not in slots


def test_fail_没认领过就不挪卡(client: TestClient):
    _seed_placeholder(client)
    client.post("/api/canvas/placeholder/fail", json=_fail_body())
    assert _node(_read_canvas(client), "p")["positions"]["freeform"] == {"x": 0, "y": 0}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("placeholderId", None),
        ("placeholderId", 1),
        ("placeholderId", ""),
        ("errorMessage", None),
        ("errorMessage", []),
        ("errorMessage", ""),
    ],
)
def test_fail_必填字段不合契约回_400(client: TestClient, field: str, value: Any):
    response = client.post("/api/canvas/placeholder/fail", json=_fail_body(**{field: value}))
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "INVALID_REQUEST"


def test_fail_errorReason_给了非字符串回_400(client: TestClient):
    assert client.post("/api/canvas/placeholder/fail", json=_fail_body(errorReason=1)).status_code == 400


def test_fail_errorReason_是_null_放行(client: TestClient):
    """`@IsOptional()` 跳过 `null`。"""
    _seed_placeholder(client)
    assert client.post("/api/canvas/placeholder/fail", json=_fail_body(errorReason=None)).status_code == 204


@pytest.mark.parametrize("payload", [5, "x", [], {"any": "thing"}, None])
def test_fail_retryPayload_没有任何形状约束(client: TestClient, payload: Any):
    """`@IsOptional()` 是**唯一**挂在它上面的装饰器——加约束就是加契约里没有的 400。"""
    _seed_placeholder(client)
    assert (
        client.post("/api/canvas/placeholder/fail", json=_fail_body(retryPayload=payload)).status_code
        == 204
    )


def test_fail_未知字段回_400(client: TestClient):
    response = client.post("/api/canvas/placeholder/fail", json=_fail_body(foo=1))
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "property foo should not exist"


@pytest.mark.parametrize("name", ["toString", "prototype", "__proto__", "constructor", "valueOf"])
def test_fail_原型链那十三个名字不算未知字段(client: TestClient, name: str):
    """同一份 `PROTOTYPE_BLIND_KEYS`——两条路由共用它，别以为只有一条享受这个例外。"""
    _seed_placeholder(client)
    response = client.post("/api/canvas/placeholder/fail", json=_fail_body(**{name: 1}))
    assert response.status_code == 204, response.text


def test_reconcile_没有_DTO_所以未知字段不是闸而是放行(client: TestClient):
    """⚠️ **这一条是"没有闸"那一侧的证据，别当漏了。**

    那条路由的装饰器块里**根本没有参数装饰器**，`design:paramtypes` 是**空表**
    （没有任何可校验的参数类型）。

    而全局 `ValidationPipe` 的第一句就把这种情况放走：
    `if (!metatype || !this.toValidate(metadata)) return value;`）。**管道整段跳过，
    白名单从来没有运行过。**

    > 本文件四条路由，只有这一条**不该**有闸。判据是**逐条 sed 那个装饰器块**，
    > 不是"同一个文件里别的路由有，它也该有"——那正是"从一个推另一个"。
    """
    _seed(client, {"version": 1, "mode": "freeform", "nodes": [], "edges": []})
    response = client.post("/api/canvas/generation/reconcile", json={"foo": 1, "bar": 2})
    assert response.status_code == 201, response.text


def test_fail_空串的_errorReason_配上空对象_retryPayload_仍然算给了_options(client: TestClient):
    """控制器那句是 `body.errorReason || body.retryPayload`——**JS 真值**。

    `"" || {}` 在 JS 里是 `{}`（真值），所以 `options` **会**被给出去，
    于是 `errorOptions.errorReason` 是 `""`（假值）→ **不写这个键**；
    `retryPayload` 是 `{}`（真值）→ **写**。
    """
    _seed_placeholder(client)
    client.post("/api/canvas/placeholder/fail", json=_fail_body(errorReason="", retryPayload={}))
    data = _node(_read_canvas(client), "p")["data"]
    assert "errorReason" not in data
    assert data["retryPayload"] == {}


def test_fail_两个都是假值时不给_options(client: TestClient):
    """`"" || 0` 是假 → `options` 是 `undefined`（服务层那一整段走默认）。"""
    _seed_placeholder(client)
    client.post("/api/canvas/placeholder/fail", json=_fail_body(errorReason="", retryPayload=0))
    data = _node(_read_canvas(client), "p")["data"]
    assert "errorReason" not in data and "retryPayload" not in data


def _write_vault(tmp_path: Path, rows: dict[str, dict]) -> None:
    """把资产行种进**库**（画布同目录下的 `.stardust/index.sqlite`）。

    ★2026-09-25 存储换底改写：原来是手写 `vault.json`。Why 直接种行而不是走某条
    API：本仓库**没有**写资产行的 HTTP 面（`vault.create_text_asset` /
    `enroll_asset` 都是内部口子）——`Vault.insert_row_and_persist` 就是那个内部口子。
    必须在**任何请求之前**种完：那是"请求到来时库里已经有这一行"的同一个形状。
    """
    vault = Vault(tmp_path)
    for row in rows.values():
        assert vault.insert_row_and_persist(row), f"夹具行没插进去：{row!r}"


def test_fail_隐式并发重试载荷_经真实路由字节一致(
    client: TestClient, tmp_path: Path
):
    """**这一条是那条接线的判据。**

    名册落地之前，`fail_placeholder` 的 `model_pool` 默认空表、路由什么都没传，
    于是这一整条链**一个键都产不出**——`data.errorReason` 与 `data.retryPayload`
    两个键在我们这一侧**根本不存在**，但载荷契约要求产得出来。

    下面的期望值来自比对表（第 5.1 节那张表），**字节一致**搬过来，

    八键的**键序**也是契约的：`sourceNodeId, prompt, modelId, params, backend, kind,
    imagePaths, textPaths`。

    `backend: "openai"` 就是名册里 `gpt-image-2` 那一条——所以这一条同时证明
    "池真的接上了"，而不只是"函数能跑"。
    """
    _write_vault(
        tmp_path,
        {
            "a-src": {
                "id": "a-src",
                "path": "img/src.png",
                "type": "image",
                "name": "src.png",
                "time": "2026-09-21T00:00:00.000Z",
                "fileSize": 0,
                "quick_hash": "x",
                "metadata": {},
            }
        },
    )
    _seed(
        client,
        {
            "version": 1,
            "mode": "freeform",
            "nodes": [
                {"id": "img", "type": "image", "assetId": "a-src", "positions": {}},
                {
                    "id": "p1",
                    "type": "placeholder",
                    "positions": {"freeform": {"x": 0, "y": 0}},
                    "data": {
                        "status": "generating",
                        "prompt": "p",
                        "model": "gpt-image-2",
                        "mediaType": "image",
                    },
                },
            ],
            "edges": [{"id": "e", "source": "img", "target": "p1", "type": "derivation"}],
        },
    )

    response = client.post(
        "/api/canvas/placeholder/fail",
        json={"placeholderId": "p1", "errorMessage": "model_rate_limit exceeded"},
    )
    assert response.status_code == 204, response.text

    data = _node(_read_canvas(client), "p1")["data"]
    assert data["errorReason"] == "concurrency_limit"
    assert data["retryPayload"] == {
        "sourceNodeId": "img",
        "prompt": "p",
        "modelId": "gpt-image-2",
        "params": {},
        "backend": "openai",
        "kind": "image",
        "imagePaths": ["img/src.png"],
        "textPaths": [],
    }
    # 键序也是契约的（`assert == dict` 不比次序，所以单独钉一遍）
    assert list(data["retryPayload"].keys()) == [
        "sourceNodeId",
        "prompt",
        "modelId",
        "params",
        "backend",
        "kind",
        "imagePaths",
        "textPaths",
    ]


def test_fail_显式_errorReason_时不去查名册(client: TestClient):
    """`options2?.errorReason ? void 0 : await …`——显式给了就**短路**。

    所以这一格即使名册接上了，也不该产出 `retryPayload`。
    """
    _seed_placeholder(client)
    client.post(
        "/api/canvas/placeholder/fail",
        json={
            "placeholderId": "p",
            "errorMessage": "model_rate_limit exceeded",
            "errorReason": "content_policy_violation",
        },
    )
    data = _node(_read_canvas(client), "p")["data"]
    assert data["errorReason"] == "content_policy_violation"
    assert "retryPayload" not in data


def test_fail_错误文本不像并发上限时不产出载荷(client: TestClient):
    _seed_placeholder(client)
    client.post("/api/canvas/placeholder/fail", json=_fail_body(errorMessage="boom"))
    data = _node(_read_canvas(client), "p")["data"]
    assert "errorReason" not in data and "retryPayload" not in data


def test_fail_空_body_回_400(client: TestClient):
    response = client.post("/api/canvas/placeholder/fail", content=b"")
    assert response.status_code == 400
    assert response.json()["message"] == "placeholderId must be a non-empty string"


def test_cleanup_未知字段回_400(client: TestClient):
    """⚠️ 这一格**最早是漏的**（`placeholder/cleanup` 只判了两条约束）。

    全局管道对**带 DTO 的路由**一律跑白名单，
    所以 `{"placeholderId":"p","foo":1}` 该回 400。同一个结论在两处一真一假，
    而**假的那一处正是被推广出来的**——本包把它补齐（报告第 4 栏登记了改动）。
    """
    response = client.post("/api/canvas/placeholder/cleanup", json={"placeholderId": "p", "foo": 1})
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "property foo should not exist"


def test_cleanup_合规体照常回_204(client: TestClient):
    _seed_placeholder(client)
    assert client.post("/api/canvas/placeholder/cleanup", json={"placeholderId": "p"}).status_code == 204


# ══════════════════════════════════════════════════════════════════
# 引用物化（`materializeGenerationReferencesLocked`）
# ══════════════════════════════════════════════════════════════════


class _StubVault:
    """最小资产库替身：只要 `get`。"""

    def __init__(self, rows: dict[str, dict]) -> None:
        self._rows = rows

    def get(self, asset_id: Any) -> dict | None:
        return self._rows.get(asset_id)


class _StubService:
    def __init__(self, rows: dict[str, dict]) -> None:
        self.vault = _StubVault(rows)
        self.workspace_dir = Path(".")


def _empty_canvas() -> dict:
    return {"version": 1, "mode": "freeform", "nodes": [], "edges": []}


@pytest.mark.anyio
async def test_物化_给没上画布的资产建一个正式节点():
    service = _StubService(
        {
            "A1": {
                "id": "A1",
                "type": "image",
                "path": "a.png",
                "name": "a.png",
                "metadata": {"width": 800, "height": 600},
            }
        }
    )
    out = await materialize_generation_references_locked(service, _empty_canvas(), ["A1"])
    assert len(out["addedNodes"]) == 1
    node = out["addedNodes"][0]
    assert node["type"] == "image"
    assert node["assetId"] == "A1"
    assert node["data"]["path"] == "a.png"
    assert node["data"]["width"] == 800
    assert out["referenceNodeIds"] == [node["id"]]


@pytest.mark.anyio
async def test_物化_已经在画布上的资产不重复建():
    canvas = {
        "version": 1,
        "mode": "freeform",
        "nodes": [{"id": "n1", "type": "image", "assetId": "A1", "meta": {}}],
        "edges": [],
    }
    service = _StubService({"A1": {"id": "A1", "type": "image"}})
    out = await materialize_generation_references_locked(service, canvas, ["A1"])
    assert out["addedNodes"] == []
    assert out["referenceNodeIds"] == ["n1"]
    assert out["canvas"]["nodes"] == canvas["nodes"]


@pytest.mark.anyio
async def test_物化_查不到资产时跳过且给不出去():
    out = await materialize_generation_references_locked(_StubService({}), _empty_canvas(), ["missing"])
    assert out["addedNodes"] == []
    assert out["referenceNodeIds"] == []
    assert out["materialized"] == []


@pytest.mark.parametrize("asset_type", ["text", "file", "sticker"])
@pytest.mark.anyio
async def test_物化_只认_图_视频_音频三种类型(asset_type: str):
    service = _StubService({"A1": {"id": "A1", "type": asset_type, "path": "a"}})
    out = await materialize_generation_references_locked(service, _empty_canvas(), ["A1"])
    assert out["addedNodes"] == []


@pytest.mark.anyio
async def test_物化_去重与去假值():
    """`[...new Set(assetIds.filter(Boolean))]`——⚠️ `filter(Boolean)` 是 JS 真值。"""
    service = _StubService({"A1": {"id": "A1", "type": "image", "path": "a"}})
    out = await materialize_generation_references_locked(service, _empty_canvas(), ["A1", "A1", None, ""])
    assert len(out["addedNodes"]) == 1


@pytest.mark.anyio
async def test_物化_解掉的资产要从_hiddenAssetIds_里删掉():
    canvas = {"version": 1, "mode": "freeform", "nodes": [], "edges": [], "hiddenAssetIds": ["A1", "A2"]}
    service = _StubService({"A1": {"id": "A1", "type": "image", "path": "a"}})
    out = await materialize_generation_references_locked(service, canvas, ["A1"])
    assert out["canvas"]["hiddenAssetIds"] == ["A2"]


@pytest.mark.anyio
async def test_物化_hiddenAssetIds_删空时整个键消失():
    """解构 rest 的语义是**删键**，不是留一个 `[]`。"""
    canvas = {"version": 1, "mode": "freeform", "nodes": [], "edges": [], "hiddenAssetIds": ["A1"]}
    service = _StubService({"A1": {"id": "A1", "type": "image", "path": "a"}})
    out = await materialize_generation_references_locked(service, canvas, ["A1"])
    assert "hiddenAssetIds" not in out["canvas"]


@pytest.mark.anyio
async def test_物化_同一个资产两次调用_第二次不再建():
    """幂等那一半：第二次靠 `findCanvasNodesByAssetId` 认重。"""
    service = _StubService({"A1": {"id": "A1", "type": "image", "path": "a"}})
    first = await materialize_generation_references_locked(service, _empty_canvas(), ["A1"])
    second = await materialize_generation_references_locked(service, first["canvas"], ["A1"])
    assert second["addedNodes"] == []
    assert len(second["canvas"]["nodes"]) == 1
