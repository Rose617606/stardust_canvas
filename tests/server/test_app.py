"""最小 HTTP 接口的行为契约。

判据一律落在**线上看得见的东西**上：状态码 **加** 契约错误码字符串（只断状态码的话，
客户端拿到的理由是错的而用例照样绿），以及权威文件的字节、"这次请求碰没碰过服务层"。

本文件钉住的五条契约：

1. **边界走原始 body**（不经 pydantic）——缺字段的 body 那一格钉住形状判定只有一处
   （归第一道闸），`test_客户端没传的字段不会变成_null` 钉住 `model_dump()` 那个陷阱
   在线上不成立。
2. **superseded 与 skipped 是两个意思**——`test_同序号的第二次保存被丢弃_不是内容未变`
   （被丢弃：响应带 `superseded:true` + `revision`）对照 `test_内容未变_不是被丢弃`
   （未变：响应只有 `ok`，与正常保存同形）。
   ⚠️ `skipped` **不出网**——保存响应只有 `{"ok":true}` 与
   `{"ok":true,"superseded":true,"revision":N}` 两种形状。
   所以"内容未变"与"正常保存"在**线上**不可分，两者的区分落在服务层，
   由 tests/canvas/test_service.py::test_内容未变_判为未变且不通知 钉住。
3. **解析层自己的失败**——非法 JSON / 超长整数字面量 / 深嵌套三条都在这里回 400，
   因为 `json.loads` 在两道闸看到内容之前就抛了。
4. **并发读**——HTTP 层只管"读路由走不走服务层"；跨一次保存的读串行化钉在
   tests/canvas/test_service.py（那是它真正发生的地方）。
5. **body 上限**——`test_413_在读取_body_之前就拒绝` 数的是"应用从传输层拉过几个 body
   分片"（0 个才算没被读进内存），`test_上限取自常量模块_不就地重声明` 与
   `test_上限_比较符是严格大于_且阈值可被替换` 钉住常量来源与比较符。
"""

import json
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable

import pytest
from fastapi.testclient import TestClient

import server.app as server_app
from canvas import constants as constants_module
from canvas import models as models_module
from canvas.errors import (
    CanvasDestructiveSaveRejectedError,
    CanvasInvalidSaveRejectedError,
    CanvasStaleVersionRejectedError,
    CanvasWriterFenceRequiredError,
    WorkspaceIdentityMismatchError,
)
from canvas.models import CanvasFile, CanvasNode
from canvas.vault_store import VaultStore
from server.app import create_app, map_error_to_http

# 写入序列号头：**线上名字**。测试里写死字面量——
# 从 server.app 导入的话，改名会跟着一起改，合约就没人守着了。
REVISION_HEADER = "x-stardust-canvas-writer-revision"

# 版本凭证的两根头（**我方延伸**，裁定 #18／#21①）——**线上名字**，同样写死字面量：
# 从 `server.app` 导入的话，改名会跟着一起改，合约就没人守着了。
CANVAS_VERSION_HEADER = "x-stardust-canvas-version"
CANVAS_BASE_VERSION_HEADER = "x-stardust-canvas-base-version"

# 写者栅栏的另外两根头与两个环境变量：**线上名字**。
# 同样是写死字面量，理由同上。
WORKSPACE_INSTANCE_HEADER = "x-stardust-workspace-instance"
WORKSPACE_GENERATION_HEADER = "x-stardust-workspace-generation"
WORKSPACE_INSTANCE_ENV = "STARDUST_WORKSPACE_INSTANCE_ID"
WORKSPACE_GENERATION_ENV = "STARDUST_WORKSPACE_GENERATION"
# 第三把锁：身份守卫的总开关。**本实现不读它**——写成常量只为让下面那条
# "与 CLAIM 无关"的用例有个具名输入，不是为了给它建实现。
WORKSPACE_CLAIM_ENV = "STARDUST_WORKSPACE_CLAIM"

# 栅栏在场时的固定"工作区身份"：环境变量与三根头必须给同一对值，比对才通过
# （`src/server/app.py` 的 `_parse_canvas_writer_fence`）。
FENCE_INSTANCE = "workspace-instance-a"
FENCE_GENERATION = "1"


def _fence_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """把两个环境变量配成"栅栏在场"。"""
    monkeypatch.setenv(WORKSPACE_INSTANCE_ENV, FENCE_INSTANCE)
    monkeypatch.setenv(WORKSPACE_GENERATION_ENV, FENCE_GENERATION)


def _fence_headers(revision: str = "1") -> dict[str, str]:
    """三根头全对的那一组（instance / generation / revision）。"""
    return {
        WORKSPACE_INSTANCE_HEADER: FENCE_INSTANCE,
        WORKSPACE_GENERATION_HEADER: FENCE_GENERATION,
        REVISION_HEADER: revision,
    }


def _version_headers(client: TestClient) -> dict[str, str]:
    """领一张当刻的版本凭证：`GET /api/canvas` 的响应头（裁定 #18／#21①）。

    整份保存（`POST /api/canvas`）必须把它带回来——**缺凭证一律拒**。
    """
    version = client.get("/api/canvas").headers[CANVAS_VERSION_HEADER]
    return {CANVAS_BASE_VERSION_HEADER: version}


def _post_canvas(
    client: TestClient, payload: Any, *, headers: dict[str, str] | None = None
) -> Any:
    """整份保存（**带回一张当刻的版本凭证**）——本文件里"正常保存"的统一写法。

    Why 单开这一口：凭证是 2026-10-11（裁定 #18／#21①）加上的硬前置，散在二十多个
    调用点上各写一遍"先 GET 再带回来"，迟早有一处漏。**测缺凭证/陈旧凭证那几格除外**
    ——那几格必须裸发（`client.post(…)`），否则测的就不是它们了。
    """
    return client.post(
        "/api/canvas", json=payload, headers={**(headers or {}), **_version_headers(client)}
    )


def _nodes(count: int) -> list[CanvasNode]:
    return [
        {"id": f"n{i}", "type": "image", "positions": {"freeform": {"x": float(i), "y": 0.0}}}
        for i in range(count)
    ]


def _canvas(nodes: list[CanvasNode]) -> CanvasFile:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []}


def _canvas_file(tmp_path: Path) -> Path:
    return tmp_path / "canvas.json"


def _open_workspace_once(tmp_path: Path) -> None:
    """把工作区"开过一次"（建出索引库）：换底 P6 之后，
    「**历史画布**（`canvas.json` 不是 `{"nodes": [...]}`——坏字节 / 目录 / `{}` 都算）
    ＋ 没有索引 ＋ 没有旧 `vault.json`」会被开库前段闸判 `historical-index-missing`
    **拒启**（`src/canvas/vault_store/recovery.py` 的 `preflight_index_files`）。
    下面几条用例要测的是**画布层**对"坏文件 / 读不出来的文件"的处置，所以先把库开出来
    （闸走"库在"那一支、不看画布）。Why 不改用 `create_app` 顺手建：那几条用例的判据
    正是"建 app 之后盘上的字节"，夹具多写一行盘就多一处要解释的东西。
    """
    VaultStore.open(tmp_path).close()


def _persisted(tmp_path: Path) -> dict[str, Any]:
    """权威文件此刻的内容（判"被拒的保存有没有碰过权威"时的唯一判据）。"""
    return json.loads(_canvas_file(tmp_path).read_text(encoding="utf-8"))


def _json_body_of_exact_size(size: int) -> bytes:
    """造一个**正好 size 字节**的合法画布 JSON（用 pad 字段配平）。

    Why 必须正好：上限那条用例判的是比较符是 `>` 还是 `>=`，差一个字节就分不出来了。
    """
    payload = {"version": 1, "mode": "freeform", "nodes": [], "edges": [], "pad": ""}
    base = len(json.dumps(payload))
    assert size >= base, f"{size} 字节装不下一个最小画布（至少 {base}）"
    payload["pad"] = "x" * (size - base)
    body = json.dumps(payload).encode("utf-8")
    assert len(body) == size
    return body


class BodyPullSpy:
    """包住 ASGI app，数**应用有没有从传输层拉过 body 分片**。

    Why 需要它：413 的判据若只是"状态码是 413"，那么"先把 16MB 读进内存、再发现超限"
    的实现照样绿——而这条上限存在的全部意义就是别把那 16MB 读进内存。
    """

    def __init__(self, app: Callable[..., Awaitable[None]]) -> None:
        self.app = app
        self.request_message_count = 0

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[[], Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        async def counting_receive() -> dict[str, Any]:
            message = await receive()
            if message["type"] == "http.request":
                self.request_message_count += 1
            return message

        await self.app(scope, counting_receive, send)


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(_canvas_file(tmp_path)))


# ── 错误映射（四类契约错误 + 兜底）────────────────────────────────


def test_结构非法_映射到_409():
    # Why 码串以字面量写死：`_CODE` 只是变量名的一部分，**值**里没有这个后缀；
    # 测试自己写死 `CANVAS_INVALID_SAVE_REJECTED`，改名时才会红。
    status, code = map_error_to_http(CanvasInvalidSaveRejectedError([]))
    assert (status, code) == (409, "CANVAS_INVALID_SAVE_REJECTED")


def test_删除未举证_映射到_409():
    status, code = map_error_to_http(
        CanvasDestructiveSaveRejectedError(50, 20, [], [], "missing_deletion_evidence")
    )
    assert (status, code) == (409, "CANVAS_DESTRUCTIVE_SAVE_REJECTED")


def test_陈旧凭证_映射到_409():
    # 版本凭证（我方延伸，裁定 #18／#21①）：这个码不属于前面四类契约错误，
    # 所以它进的是本边界的 `{code, message}` 兜底体（不是那组带
    # `statusCode`/`error` 的对象字面量）。
    status, code = map_error_to_http(
        CanvasStaleVersionRejectedError(
            reason="stale_version", provided_version="old", expected_version="new"
        )
    )
    assert (status, code) == (409, "CANVAS_STALE_VERSION_REJECTED")


def test_身份不符_映射到_409():
    status, code = map_error_to_http(WorkspaceIdentityMismatchError())
    assert (status, code) == (409, "WORKSPACE_IDENTITY_MISMATCH")


def test_身份缺失_映射到_428():
    status, code = map_error_to_http(CanvasWriterFenceRequiredError())
    assert (status, code) == (428, "CANVAS_WRITER_FENCE_REQUIRED")


def test_未知错误_映射到_500():
    # Why 错误码也一并断言：兜底若给出 500 却带着某个业务码（或反过来），客户端会把
    # 一次内部故障读成一次"你的画布结构非法"。
    assert map_error_to_http(RuntimeError("boom")) == (500, "INTERNAL_ERROR")


# ── 两条路由的主路径 ────────────────────────────────────────────


def test_GET_空工作区返回空画布(client: TestClient):
    response = client.get("/api/canvas")
    assert response.status_code == 200
    # mode 是 **workflow**：文件不存在（ENOENT）时的线上响应就是这一份。
    # 节点 positions 按 mode 分键，mode 读错就取错那套坐标。
    assert response.json() == {"version": 1, "mode": "workflow", "nodes": [], "edges": []}


def test_POST_保存后_GET_能读回(client: TestClient):
    # 201 是这条 POST 的线上状态码：路由没有覆盖状态码，POST 的默认值就是
    # 201（CREATED）。
    assert _post_canvas(client, _canvas(_nodes(3))).status_code == 201
    assert len(client.get("/api/canvas").json()["nodes"]) == 3


def test_保存成功的响应体就是_ok(client: TestClient):
    """保存响应只有两种形状，**成功这一种就是 `{ok:true}`**。

    正常落盘时响应只有 `ok`；`superseded` / `skipped` 在这一格都**不该出现**：
    前者只在被去重时才带出来，后者是纯服务端内部信息，从不出网。
    """
    response = _post_canvas(client, _canvas(_nodes(3)))
    assert response.json() == {"ok": True}


def test_空工作区保存空画布_磁盘上真的出现文件(tmp_path: Path):
    """还没有 canvas.json 的工作区，POST 一张空画布 → **盘上必须真的建出文件**。

    Why 这条要端到端（修复轮 1）：ENOENT 冷加载曾经顺手把空画布的哈希 seed 进持久化
    去重基线，于是这次保存被判成"盘上已经就是这份内容"而整个跳过——响应一切正常，
    目录里什么都没有（"用户以为建了工程、实际上什么都没有"）。
    判据只能是**磁盘上的字节**：状态码与响应体在这条路径上都是绿的。
    """
    canvas_file = _canvas_file(tmp_path)
    client = TestClient(create_app(canvas_file))

    response = _post_canvas(
        client, {"version": 1, "mode": "workflow", "nodes": [], "edges": []}
    )

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert canvas_file.exists(), "保存成功了，磁盘上却没有画布文件"
    assert _persisted(tmp_path) == {"version": 1, "mode": "workflow", "nodes": [], "edges": []}


def test_未知路径_返回_404(client: TestClient):
    assert client.get("/api/nope").status_code == 404


def test_GET_走服务层_而不是自己读盘(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """读必须经 `Canvas.get_canvas`（那是与写入串行化的入口）。

    Why 钉这条：路由自己读文件、或绕到服务里不取锁的私有加载函数上，都能通过
    "GET 拿得到画布"的常规断言——但那正是"跨越一次保存的读把过期快照装成缓存"
    这个缺陷的入口。
    """
    app = create_app(_canvas_file(tmp_path))
    client = TestClient(app)
    service = app.state.canvas_service
    calls: list[str] = []
    real_get_canvas = service.get_canvas

    async def spy() -> CanvasFile:
        calls.append("get_canvas")
        return await real_get_canvas()

    monkeypatch.setattr(service, "get_canvas", spy)

    assert client.get("/api/canvas").status_code == 200
    assert calls == ["get_canvas"]


def test_坏文件的画布_GET_不崩_先留证再给空画布(tmp_path: Path):
    """盘上的文件读不成画布时，客户端拿到的是空画布，而**坏字节先被留了一份**。

    Why 钉在 HTTP 层：这是客户端会看到的最反直觉的一格——文件坏了，读回来却是
    "空工作区"（不是错误）。它的安全前提正是留证成功（留不下来时冷加载 fail closed
    直接抛，见下一条），所以两者必须一起被看见。
    """
    canvas_file = _canvas_file(tmp_path)
    _open_workspace_once(tmp_path)
    corrupt_bytes = b"{ this is not json"
    canvas_file.write_bytes(corrupt_bytes)

    client = TestClient(create_app(canvas_file))
    response = client.get("/api/canvas")

    assert response.status_code == 200
    assert response.json() == {"version": 1, "mode": "workflow", "nodes": [], "edges": []}
    preserved = list((tmp_path / "canvas-backups").glob("*-corrupt.json"))
    assert len(preserved) == 1, "坏字节没被留下来"
    assert preserved[0].read_bytes() == corrupt_bytes, "留下来的不是坏字节本身"


def test_画布读不出来时_GET_回_500_且带错误码(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    """IO 层面的"读不出来"必须是 500 + 我们的错误码，而不是一个裸 500。

    Why 用目录当画布路径：冷加载读盘失败按设计**拒绝**退化成空画布（退化成空画布
    会把既有数据覆盖掉），于是它把 OSError 抛出来——HTTP 层必须接住它，否则客户端
    拿到的是框架的裸 500（body 里没有错误码，日志里也不一定有人看）。
    """
    canvas_file = _canvas_file(tmp_path)
    _open_workspace_once(tmp_path)
    canvas_file.mkdir()

    client = TestClient(create_app(canvas_file))
    with caplog.at_level(logging.ERROR, logger="server.app"):
        response = client.get("/api/canvas")

    assert response.status_code == 500
    assert response.json()["code"] == "CANVAS_UNREADABLE"
    # Why 断言日志：状态码测得出，"服务端有没有留痕"测不出——而后者正是排障时唯一的
    # 线索（禁止静默失败）。
    assert [record for record in caplog.records if record.exc_info], "500 必须带堆栈"


def test_保存时画布读不出来_回_500_且带错误码(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    """写路径的同一个失败（读盘读不出来）走的是错误**映射**那条兜底。

    Why 它是兜底分支在线上唯一可达的入口：前四条契约错误各有自己的抛点，而"意外的
    失败"只有这一条真实路径——不测它，`map_error_to_http` 的 500 就只在单测里活着。
    """
    canvas_file = _canvas_file(tmp_path)
    _open_workspace_once(tmp_path)
    canvas_file.mkdir()

    client = TestClient(create_app(canvas_file))
    with caplog.at_level(logging.ERROR, logger="server.app"):
        response = client.post("/api/canvas", json=_canvas(_nodes(1)))

    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert [record for record in caplog.records if record.exc_info], "500 必须带堆栈"


# ── 两道闸在 HTTP 上的样子 ──────────────────────────────────────


def test_大删无举证_返回_409_且权威文件不变(client: TestClient, tmp_path: Path):
    _post_canvas(client, _canvas(_nodes(50)))
    authority = _canvas_file(tmp_path).read_text(encoding="utf-8")

    response = _post_canvas(client, _canvas(_nodes(20)))

    assert response.status_code == 409
    # 错误体就是被抛出的那个对象（object 参数**原样返回**），所以抛什么对象，
    # 体就是什么。
    #
    # ⚠️ 这里曾经断的是 `"missing_deletion_evidence" in response.json()["message"]`，
    # 理由写着"reason 就在 message 里"。**那句话对了一半**：
    # `reason` 的取值范围确实对，**位置放错了**——
    # `reason` 是**顶层独立键**（给机器分支用的），`message` 是给人看的固定句。
    # 把它格式化进句子之后，客户端只能去 `message` 里做子串匹配。
    # **测试断言的是那个埋法，所以它一直绿**：实现与测试同错，谁也没红。
    assert response.json() == {
        "statusCode": 409,
        "error": "Conflict",
        "code": "CANVAS_DESTRUCTIVE_SAVE_REJECTED",
        "reason": "missing_deletion_evidence",
        "message": (
            "画布保存被拒绝：图元素在未获授权的"
            "删除操作下消失。"
        ),
        "currentNodeCount": 50,
        "incomingNodeCount": 20,
    }
    assert _canvas_file(tmp_path).read_text(encoding="utf-8") == authority
    # 被拒的候选要留证（rejected/ 出现候选，权威原封不动）
    assert len(list((tmp_path / "canvas-backups" / "rejected").glob("*.json"))) == 1


def test_POST_带_deletionIntent_放行(client: TestClient, tmp_path: Path):
    _post_canvas(client, _canvas(_nodes(50)))
    removed = [n["id"] for n in _nodes(50)[20:]]

    payload = {
        **_canvas(_nodes(20)),
        "deletionIntent": {
            "version": 1,
            "operationId": "op-1",
            "removedNodeIds": removed,
            "highBlastConfirmed": True,
        },
    }
    response = _post_canvas(client, payload)

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert len(_persisted(tmp_path)["nodes"]) == 20
    # 命令字段不是画布内容：举证落进画布文件就是把一次操作的凭据变成持久数据。
    assert "deletionIntent" not in _persisted(tmp_path)
    # 已确认的大删：覆盖前先留恢复点
    assert len(list((tmp_path / "canvas-backups").glob("*.json"))) >= 1


def test_形状不合格的_deletionIntent_原样下传_并记名被丢弃(
    client: TestClient, caplog: pytest.LogCaptureFixture
):
    """边界**不**给举证做归一化：形状不合格的举证要原样交到 `shrink_guard` 手上。

    Why 这条值一条用例：`shrink_guard` 对不合格的举证会记一条**指名**警告（"它不是对象"
    对"removedNodeIds 不是字符串数组"是两种修法），而"没提交举证"是不记日志的。
    边界若顺手把非对象举证改成 `None`（一行 `isinstance` 的"清理"），全部常规用例照样
    绿，而那条诊断从"举证被丢弃（为什么）"退化成"根本没提交"——**排障方向被指错**，
    且边界上唯一的非对象举证覆盖也随之消失。
    """
    _post_canvas(client, _canvas(_nodes(50)))

    payload = {**_canvas(_nodes(20)), "deletionIntent": "yes"}
    with caplog.at_level(logging.WARNING, logger="canvas.shrink_guard"):
        response = _post_canvas(client, payload)

    assert response.status_code == 409
    # 与上一条同源：`reason` 是**顶层键**，不在 `message` 句子里。
    # 本用例是多加一条"证明 reason 没被埋回去"的钉子——举证被丢弃这件事，
    # 机器要靠顶层 `reason` 分辨，人要靠下面那条 `shrink_guard` 警告。
    assert response.json()["code"] == "CANVAS_DESTRUCTIVE_SAVE_REJECTED"
    assert response.json()["reason"] == "missing_deletion_evidence"
    messages = [record.getMessage() for record in caplog.records]
    assert any(
        "deletionIntent discarded" in message
        and "not an object" in message
        and "no deletion evidence" in message
        for message in messages
    ), f"举证被丢弃必须按验收条件记名，实际日志：{messages}"


def test_缺字段的_body_在裁剪那格抛_500_同格(client: TestClient):
    """JSON 合法但不是一份画布（缺 nodes）→ **500**，而不是 422。

    Why 这条就是"边界走原始 body"的证据：换成在入口用 pydantic 收请求体，缺 nodes 的
    body 会先被模型拦下变成 **422**（一个本边界没有的码），而形状判定会同时存在于两处
    （入口模型 + 第一道闸），两份口径迟早漂移。validate.py 的 docstring 正是按
    "原始 body、不经模型"写的。

    **2026-09-21 终审 ①A 之后这一格从 409 改成 500**：裁剪排在结构闸**之前**
    （顺序是 canonicalize → prune → 结构闸），缺 nodes 时在 `.map` 上抛 TypeError
    （prune 的 `_require_array`，见 `src/canvas/prune.py`），出口为 500。
    判据是**字面等价优先于观测等价**：同一输入走同一条失败路径。
    """
    response = client.post("/api/canvas", json={"version": 1, "mode": "freeform"})

    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"


# 字符串 / null / 数字这 3 格的契约出口是 **400**：body 的 strict JSON 解析闸跑在
# 路由与校验管道**之前**——按首字符判定，`"` / `n` / `1` 不在 `{`/`[` 里就抛
# SyntaxError，被包成 `entity.parse.failed` 的 400；框架层的异常映射再兜一道
# `SyntaxError → BadRequest`——两条路都落在 **400**。
#
# ⚠️ 本实现**还没走到这一格**：`/api/canvas` 的读体在**处理器层**
# （`src/server/app.py` 的 `save_canvas`），那里只做 `json.loads(raw)`、**没有 strict 闸**；
# `null` / `5` / `"x"` 都是合法 JSON、解析成功，原语一路穿到裁剪层才在 `.get` 上抛
# → **500**。所以这 3 格挂 `xfail(strict=True)`：断言写**契约口径（400）**，
# 当前实现满足不了 → 记成 xfail（会计数，不算绿）。
# **app.py 补上 strict 闸的那天这 3 格会 XPASS → `strict=True` 当场判红**，
# 逼人回来把标记摘掉、让 400 变成常驻硬钉子（非严格 xfail 修好后只会是一个
# 不会喊的 XPASS）。
_原语_body_缺strict闸 = pytest.mark.xfail(
    strict=True,
    reason=(
        "期望 400（请求体解析器 strict 解析；上游服务的 SyntaxError 映射）；"
        "我方 server/app.py 的 save_canvas 只做 json.loads、没有 strict 闸 → 500。"
        "补闸后本标记会 XPASS，届时摘掉标记、让 400 成为常驻断言。"
    ),
)


@pytest.mark.parametrize(
    "body, expected_status",
    [
        # `[` 在 strict 的放行名单里，会进控制器、在后面那层抛 → 500。
        pytest.param(b"[]", 500, id="array"),
        pytest.param(b'"just a string"', 400, marks=_原语_body_缺strict闸, id="string"),
        pytest.param(b"null", 400, marks=_原语_body_缺strict闸, id="null"),
        pytest.param(b"123", 400, marks=_原语_body_缺strict闸, id="number"),
    ],
)
def test_非对象_body_的四格出口固定(
    client: TestClient, body: bytes, expected_status: int
):
    """`json.loads` 的产物可以是数组 / 字符串 / null / 数字——边界不许在这里崩。

    Why 四种都测，且用原始 content 发（`json=None` 在 httpx 里等于"没有 body"）：
    边界上有一处按对象取键（拆 deletionIntent），对数组和 null 都会抛
    （AttributeError/TypeError）——那会把一次本该 409 的坏结构变成 500，
    而"坏结构"正是这条边界最常见的外部输入。

    ★ **2026-09-22 订正**：上一版把这四格**一律**写成 500，
    并附注"这四种在契约里同为 500"。**那对三格是错的**：`null` / `"x"` / `5` 是合法
    JSON，但首字符不是 `{`/`[`——它们由**中间件层**的 strict JSON 闸
    （`entity.parse.failed`）直接 400 挡下，**根本到不了控制器**，裁剪那一串压根没跑。
    只有 `[]` 那格 strict 放行、才轮到后面那层抛 500。

    **「中间件层 400」与「处理器层 500」是两件事，别混**：上一版是照着本实现
    （`src/server/app.py` 只 `json.loads`、无 strict 闸）反推出来的期望值，于是把错
    行为钉成了对（期望值只能来自契约，不能从实现反推）。本轮把断言改回契约口径；
    实现那一侧缺的闸**不在本包边界内**（`src/server/app.py`）。
    """
    response = client.post(
        "/api/canvas", content=body, headers={"content-type": "application/json"}
    )

    assert response.status_code == expected_status
    if expected_status == 500:
        # 只有走到**处理器层**的那格才断言错误体，且它是本仓库的统一错误体。
        # （400 那三格的 **body 形状**未核——那一层出什么形状本包没核过，
        # 所以这里不判它。）
        assert response.json()["code"] == "INTERNAL_ERROR"


def test_客户端没传的字段不会变成_null(client: TestClient, tmp_path: Path):
    """**缺失 ≠ null**，在线上也必须成立。

    Why 这条是"边界不用 pydantic 收 body"的直接判据（Task 1 那条已知陷阱）：
    `CanvasSaveRequest.model_dump()` 会把客户端没传的 `hiddenAssetIds` 序列化成显式
    null，于是"没传"经过一次边界就变成了"值是 null"——盘上会凭空多出一个键，而
    `stable_canvas_hash` 认得出这是两份不同的文档。
    """
    payload = {**_canvas(_nodes(1))}
    assert "hiddenAssetIds" not in payload

    assert _post_canvas(client, payload).status_code == 201
    assert "hiddenAssetIds" not in _persisted(tmp_path)


def test_显式_null_是_409_不是另一份文档(client: TestClient):
    """**修复轮 5 订正**——原来这条（在上一支用例里）断言 `hiddenAssetIds: null` 回 201
    并原样落盘，理由是"显式 null 是另一份文档，不能被折叠成缺失"。

    **那个理由用错了地方。** "缺失 ≠ null"管的是**我们的内存表示**（所以画布用 dict
    不用 Pydantic），不是**我们收什么**。线上契约只接受**缺键**——
    显式 null 直接不合格，回 409。

    这条与上一条合起来才是完整的口径：**缺键照收、null 拒收**。两者都是"缺失 ≠ null"
    的推论，方向相反而已。
    """
    payload = {**_canvas(_nodes(1)), "hiddenAssetIds": None}

    response = client.post("/api/canvas", json=payload)

    assert response.status_code == 409
    assert response.json()["code"] == "CANVAS_INVALID_SAVE_REJECTED"


def test_models_里不再有_HTTP_边界模型():
    """`CanvasSaveRequest` 已按二选一删掉（边界走原始 body）。

    Why 钉一条"东西不存在"：声明了却无消费者的模型正是记过账的死机制，
    而这个项目为它付过两次账。将来真需要它（30+ 条接口整体接上线时）就删掉这条测试，
    但那必须是一次**有消费者的**重新引入。
    """
    assert not hasattr(models_module, "CanvasSaveRequest")


# ── fence：被丢弃的写 vs 内容未变 ───────────────────────────────


def test_同序号的第二次保存被丢弃_不是内容未变(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """被去重的那次保存是**没发生**——响应里带 `superseded:true` 和**当前序号**。

    这条同时钉三件事：
    - **服务实例跨请求复用**（fence 与缓存都在实例上）。每次请求新建一个服务，序号
      记忆就是空的——第二次保存会被受理并覆盖盘上内容，这条随即变红。
    - **被丢弃的写照样回 201**：它走的是正常返回（不是异常），所以吃到 POST
      的默认状态码；只有两道闸的拒绝才走异常 → 409。
    - **`revision` 必须带回来**：被去重时响应里带当前水位
      （`{ superseded: true, revision: N }`）。
      客户端拿它对齐序号——否则它会在同一个序号上被自己的上一次尝试反复挡住。

    ⚠️ 前置条件是**栅栏在场**（2026-09-21 补）：写序号的准入只在栅栏存在时发生
    （`src/server/app.py` 的 `_parse_canvas_writer_fence`）——环境变量没配时整套 fence
    根本不建，序号头不单独生效（`test_环境变量没配_栅栏整体跳过_不拒请求`）。
    """
    _fence_env(monkeypatch)
    first = _canvas(_nodes(3))
    second = _canvas(_nodes(4))
    same_headers = _fence_headers("7")

    accepted = _post_canvas(client, first, headers=same_headers)
    assert accepted.json() == {"ok": True}

    dropped = _post_canvas(client, second, headers=same_headers)

    assert dropped.status_code == 201
    assert dropped.json() == {"ok": True, "superseded": True, "revision": 7}
    assert len(_persisted(tmp_path)["nodes"]) == 3, "被丢弃的保存碰到了盘"


def test_被拒的保存也推进水位_回的是水位而不是提交值(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    """`revision` 回的是 fence 的**当前水位**，不是客户端刚提交的那个数。

    构造：先写一次 5（persisted=seen=5），再提交一个**会被第一道闸拒掉**的 10
    （被拒**也**消耗序号 → seen=10、persisted 仍是 5），最后提交 7：
    `7 <= persisted(5)` 不成立 → 落到 `7 <= seen(10)` → 回 **highestSeen=10**。
    若实现回的是 `persisted`（5）或客户端提交值（7），这条会红——而客户端照 5 或 7
    重试，就还会被同一个水位挡回去。

    前置条件同样是**栅栏在场**（同上一条的 Why）。
    """
    _fence_env(monkeypatch)
    _post_canvas(client, _canvas(_nodes(3)), headers=_fence_headers("5"))

    # 被拒的那一次用**重复 id**（第一道闸 409）——终审 ①A 之后，缺 nodes 的 body 在
    # 裁剪那格就抛 500（同一出口），到不了第一道闸，不能再当"被拒"的样本。
    rejected = _post_canvas(
        client,
        _canvas([_nodes(1)[0], _nodes(1)[0]]),
        headers=_fence_headers("10"),
    )
    assert rejected.status_code == 409

    dropped = _post_canvas(client, _canvas(_nodes(4)), headers=_fence_headers("7"))

    assert dropped.json() == {"ok": True, "superseded": True, "revision": 10}


def test_内容未变_不是被丢弃(client: TestClient, tmp_path: Path):
    """内容未变的保存，**响应与正常保存同形**——线上区分不出"未变"。

    修复轮 1 之前这条断的是 `skipped:True`（这个字段不出网，见
    `test_保存成功的响应体就是_ok`）。"盘上已经就是这份内容"留在服务端内部，
    客户端只看到 `{ok:true}`：它需要的只是"这次保存被受理了"。
    "未变"与"正常落盘"的分野因此落在服务层，由
    tests/canvas/test_service.py::test_内容未变_判为未变且不通知 钉住。
    """
    payload = _canvas(_nodes(3))

    assert _post_canvas(client, payload).json() == {"ok": True}
    assert _post_canvas(client, payload).json() == {"ok": True}
    assert len(_persisted(tmp_path)["nodes"]) == 3


@pytest.mark.parametrize(
    "revision_value",
    [
        "0",  # 序号解析把它当"没给序号"；栅栏在场时"没给" → 428
        "-3",  # 同理：序号解析永远不可能返回负数
        "  ",  # 全空白：`!value?.trim()` → 没给
        "not-a-number",  # Number("not-a-number") 是 NaN → 没给
        "9007199254740992",  # 2**53：读得出来，但 `Number.isSafeInteger` 为假 → 没给
    ],
    ids=["zero", "negative", "blank", "not-a-number", "above-safe-integer"],
)
def test_栅栏在场_读不出来的序号回_428_不落地(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, revision_value: str
):
    """栅栏在场时，`revision === void 0` → **428** `CANVAS_WRITER_FENCE_REQUIRED`。

    Why（修复轮 1 的坑换了个格子）：序号解析（`src/server/app.py` 的
    `_parse_revision`）的口径是：空/全空白 → 没给；`Number()` 后必须是正的
    安全整数，否则 → 没给。**永远不可能返回 0 或负数**——栅栏在场时这个返回值紧接着
    被判成 `revision === void 0` → 428。早期实现把 `int("0")` 收成 0 交给
    fence，`0 <= highestPersisted(0)` 立刻成立，第一次保存就被静默 superseded。
    现在 revision 从栅栏解析出来：读不出来就是 428，**根本到不了水位**。

    反向那一半（环境变量没配 → 序号头不生效、放行）钉在
    `test_环境变量没配_栅栏整体跳过_不拒请求` 与 `test_写序号头读不出来时按缺失处理`。
    """
    _fence_env(monkeypatch)

    response = client.post(
        "/api/canvas",
        json=_canvas(_nodes(3)),
        headers=_fence_headers(revision=revision_value),
    )

    assert response.status_code == 428
    assert response.json()["code"] == "CANVAS_WRITER_FENCE_REQUIRED"
    assert not _canvas_file(tmp_path).exists(), "被拒的请求不该碰权威文件"


def test_序号头只含_BOM_时要收下_不许当成没给():
    """★ `!value?.trim()` 走的是 **JS 的 trim**，`Number(value)`
    走的是 **ToNumber**——两者跳的空白是同一集（StrWhiteSpace，25 个码位，**含 BOM**）。

    `REVISION_HEADER: "\\ufeff12"` → `Number` 得 12 → **收下**（保存照做）；
    照 `strip()` 走则 `int("\\ufeff12")` 抛 → 判成"没给序号" → **这次保存被静默丢掉**
    （与上面那条 `0` 的后果同一条链：水位判据是 `revision <= highestPersisted`）。
    """
    assert server_app._parse_revision("﻿12") == 12


def test_序号头带_NEL_时是_NaN_不许收下():
    """反方向：`U+0085` **不在** StrWhiteSpace 里 → `Number("\\u008512")` 是 NaN
    → `Number.isSafeInteger(NaN)` 假 → 判成"没给序号"。

    照 `strip()` + `int()` 走会收成 12（Python 的 `int()` 自己把 NEL 当空白跳掉）
    ——那是一个契约**不认**的序号，收下它就等于让客户端多推进一次水位。
    """
    assert server_app._parse_revision("\u008512") is None


@pytest.mark.parametrize(
    "raw, expected",
    [
        # `Number()` 认，早期实现（`int(text)`）读不出来
        ("1e3", 1000),
        ("1E3", 1000),
        ("0x1F", 31),
        ("0b10", 2),
        ("0o17", 15),
        ("1.", 1),
        # `Number()` **不认**，早期实现却收下（PEP 515 的下划线）
        ("1_0", None),
        ("1_000", None),
        # 形状对但值不是正的安全整数
        ("1.5", None),
        ("1e400", None),
        ("Infinity", None),
    ],
    ids=[
        "exponent", "exponent-upper", "hex", "binary", "octal", "trailing-dot",
        "underscore", "underscore-thousands", "fraction", "overflow", "infinity",
    ],
)
def test_写序号按_Number_口径_非十进制与指数与下划线(raw: str, expected: int | None):
    """★ `const parsed = Number(value)`——照 `int(text)` 走**两个方向都不对**。

    期望值按 **ECMA-262 的 `Number()` 口径**，不是手算：请求期栅栏的序号解析
    与启动闸的 generation 解析对字符串输入字面等价（"两个不同函数"这件事在这一层
    不产生差别）；39 条输入表的对照结果（2026-09-21 14:38/14:39）：

    | | 结果 |
    |---|---|
    | 两处解析**互相**分歧 | **0 例 / 39** |
    | 修前：本实现 vs `Number()` | **22 条不一致**（11 个输入 × 两处解析） |
    | 修后：本实现 vs `Number()` | **0 条** |

    | 输入 | `Number()` | 早期 `int()` 实现 | 线上后果 |
    |---|---|---|---|
    | `"1e3"` / `"0x1F"` / `"0b10"` | `1000` / `31` / `2` | **读不出来 → 当没给** | 序号被**静默丢掉** |
    | `"1_0"` / `"1_000"` | **`NaN` → 当没给** | `10` / `1000` | **收下契约不认的序号**，水位被推高 |

    反方向那一半更贵：`admit` 的第一条判据是 `revision <= highestPersisted`，
    收下一个虚高的序号 = 此后真实的保存**全被当"过期"丢掉**。
    """
    assert server_app._parse_revision(raw) == expected


def test_数值端口_Number语义也就是_trim_text_加残留判():
    """`_js_number` 与 `_parse_revision` 共用一个"按 JS 跳空白"的口径。

    三格（`Number(...)` 的口径）：

    | 输入 | `Number()` | 照 `strip()`/内建走 |
    |---|---|---|
    | `"\\ufeff"` | `0` | `float("\\ufeff")` 抛 → 400 |
    | `"\\ufeff12"` | `12` | 抛 → 400 |
    | `"\\u008512"` | `NaN` → 拒绝 | `float()` 跳 NEL → 12 → 收下 |

    前两格是 `trim_text` 的活，第三格**光换 `trim_text` 不够**：它按 JS 的口径不去 NEL，
    紧接着 `int()` / `float()` 又自己把 NEL 吞掉——所以两个端口都要过
    `_js_number_text` 的残留判。
    """
    assert server_app._js_number("﻿") == 0.0
    assert server_app._js_number("﻿12") == 12.0
    assert server_app._js_number("\u008512") is None
    assert server_app._js_number("\u001c12") is None
    # 正常格照旧
    assert server_app._js_number(" 800 ") == 800.0
    assert server_app._js_number("0x10") == 16.0


def test_数值端口_三个非十进制前缀_与_Number_同格():
    """`Number()` 认的进制前缀**不止 `0x`**——早期实现只认 `0x`，两个方向都不对。

    期望值按 `Number()` 的口径（下表）：

    | 输入 | `Number(...)` | 早期实现 |
    |---|---|---|
    | `"0x10"` | `16` | `16` ✓ |
    | `"0b10"` / `"0o17"` | `2` / `15` | **`NaN`**（**本实现在更严的一侧**：契约 200、本实现 400） |
    | `"0B10"` / `"0O17"` / `"0X1F"` | `2` / `15` / `31` | 同上（前缀大小写都认） |
    | `"-0b10"` / `"+0o17"` / `"-0x1f"` | `NaN` / `NaN` / `NaN` | `NaN` / `NaN` / **`-31`**（**早期实现更宽**） |
    | `"0b2"` / `"0o8"` / `"0x"` / `"0b"` / `"0o"` | `NaN` | `NaN` ✓ |
    | `"0x1_0"`（`int()` 收下划线） | `NaN` | `NaN` ✓ |
    | `"0x" + "F"*400` / `"0b" + "1"*2000` | `Infinity` | **崩**（`float(int)` 抛 `OverflowError`） |

    最后一行是"**它回 Infinity、我们崩**"那一类：
    JS 的 `StringToNumber` 把超出双精度的值舍成 `Infinity`，而 `float(int)` 直接抛。

    ⚠️ 符号那三格是**同一支代码**带出来的第二个方向：ECMA-262 的
    `NonDecimalIntegerLiteral` 里没有 `Sign`，所以这三个前缀**不带符号**
    （同一类：看着像"剥个符号再判"，实际 `Number()` 根本不收）。
    """
    assert server_app._js_number("0b10") == 2.0
    assert server_app._js_number("0o17") == 15.0
    assert server_app._js_number("0x10") == 16.0
    # 前缀大小写都认（`.lower()` 那一步）
    assert server_app._js_number("0B10") == 2.0
    assert server_app._js_number("0O17") == 15.0
    assert server_app._js_number("0X1F") == 31.0
    # 带符号的非十进制字面量在 `Number()` 里**就是 NaN**（Sign 只属于十进制那一支）
    assert server_app._js_number("-0b10") is None
    assert server_app._js_number("+0o17") is None
    assert server_app._js_number("-0x1f") is None
    # 数字不合法 / 前缀后面空着 → NaN
    for bad in ("0b2", "0o8", "0b", "0x", "0b10.5", "0b10abc", "0o1e1", "0X"):
        assert server_app._js_number(bad) is None, bad
    # `int()` 的两个宽松（下划线、符号）不许从这一支漏进来
    assert server_app._js_number("0x1_0") is None
    assert server_app._js_number("0x+1") is None
    # 超双精度的字面量：`Number()` 回 Infinity，本实现回 inf（不是崩、也不是 None）
    assert server_app._js_number("0x" + "F" * 400) == float("inf")
    assert server_app._js_number("0b" + "1" * 2000) == float("inf")
    # 十进制那一支的溢出**本来就是 inf**（`float("1e400")` 不抛）——两条出口对齐
    assert server_app._js_number("1e400") == float("inf")


def test_数值端口_十进制半边也照_Number_的形状表判():
    """同一支代码的**第二格**：`float()` 比 `Number()` 宽松，两处都在十进制半边。

    按 `Number()` 的口径：

    | 输入 | `float()` | `Number()` |
    |---|---|---|
    | `"1_000"` | `1000.0` | **`NaN`**（下划线是 Python 的 PEP 515，JS 不认） |
    | `"infinity"` / `"inf"` / `"nan"` | `±inf` / `NaN` | **`NaN`**（`Number` 只认 `Infinity`，大小写敏感） |
    | `".5"` / `"1."` / `"+1e-3"` | `0.5` / `1.0` / `0.001` | 同 ✓ |

    ⚠️ **第一行在线上看得见**：`?limit=1_000` 早期实现回 200（真的按 1000 切页），
    契约是 400——与 `0b10` 那一格是**同一支代码**带出来的，所以同一笔修掉。
    第二行看不见（±inf / NaN 在下游 `is_integer()`、区间判里同一个出口 400），
    形状闸顺手一起收了。

    形状表的出处是 `src/canvas/group_ops.py` 的 `_JS_NUMBER_RE`（那边 `_js_to_number`
    做的是同一件事），本文件**没有第二份正则**。
    """
    assert server_app._js_number("1_000") is None
    assert server_app._js_number("1_0.5") is None
    assert server_app._js_number("infinity") is None
    assert server_app._js_number("inf") is None
    assert server_app._js_number("nan") is None
    # `Number()` 认的那几个拼法照旧
    assert server_app._js_number("Infinity") == float("inf")
    assert server_app._js_number("-Infinity") == float("-inf")
    assert server_app._js_number("NaN") is None  # `Number()` 也是 NaN——同一结果
    assert server_app._js_number(".5") == 0.5
    assert server_app._js_number("1.") == 1.0
    assert server_app._js_number("+1e-3") == 0.001


def test_超出安全整数范围的序号不推进水位(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """`Number.isSafeInteger` 的上界也是序号口径的一部分。

    栅栏在场时，2**53 这种"读得出来但没法安全比较"的数在 `_parse_revision`
    里就是 undefined → 428（钉在 `test_栅栏在场_读不出来的序号回_428_不落地`），
    **根本到不了水位**。这一格补的是"被 428 拒掉之后，合法序号照常放行"——
    早期实现把 2**53 记成巨大水位，此后任何真实序号（7）都会被它挡住：
    那是"第一次保存之后再也没法存"的另一种写法。
    """
    _fence_env(monkeypatch)

    rejected = _post_canvas(
        client, _canvas(_nodes(3)), headers=_fence_headers("9007199254740992")  # 2**53
    )
    assert rejected.status_code == 428

    later = _post_canvas(client, _canvas(_nodes(4)), headers=_fence_headers("7"))

    assert later.json() == {"ok": True}, "水位被一个契约外的序号顶上去了"
    assert len(_persisted(tmp_path)["nodes"]) == 4


def test_写序号头读不出来时按缺失处理(client: TestClient, tmp_path: Path):
    """环境变量没配（栅栏不在场）时，一个不是数字的 revision 头 = 没有序号 → 放行。

    Why 钉住这个方向：栅栏早退分支的后果——环境变量没配时整套 fence 根本不建，
    序号头**不单独生效**（栅栏不在场时序号不参与准入）。读不出来
    时若改成 400，一个头被写坏的客户端就再也存不了画布——而它并没有过期。
    ⚠️ 栅栏**在场**时同一输入是 428（`test_栅栏在场_读不出来的序号回_428_不落地`）。
    """
    response = _post_canvas(
        client, _canvas(_nodes(3)), headers={REVISION_HEADER: "not-a-number"}
    )

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert len(_persisted(tmp_path)["nodes"]) == 3


# ── 版本凭证（我方延伸，裁定 #18／#21①）──────────────────────────
#
# 场景：陈旧页把整份旧文档写回，把服务端已删的节点"复活"（加侧无闸——`shrink_guard`
# 只算 disk∖incoming）。机制：载入领凭证（GET 响应头 `x-stardust-canvas-version`）／
# 整份保存带回（请求头 `x-stardust-canvas-base-version`）／不符或缺失即拒（409 族）。
# 凭证的值＝盘上内容的稳定哈希（`service.canvas_version`）；换了字节必换，没换不换。


def _version_canvas(count: int) -> CanvasFile:
    """版本凭证那一节用的种子画布：**带 `assetId` 的图节点**。

    Why 不用 `_nodes`：冷加载链会给"asset 支撑型却没有 assetId"的节点做 id 迁移
    （换 uuid＋回填 assetId，`cold_load.node_needs_migration`）——那一格会换掉 id，
    而下面几条用例判的正是 **id 集合**（删一个、陈旧页写回三个）。带 assetId 之后
    迁移不触发，判据只在"盘上少了哪一个"。
    """
    return _canvas(
        [
            {
                "id": f"n{index}",
                "type": "image",
                "assetId": f"asset-{index}",
                "positions": {"freeform": {"x": float(index), "y": 0.0}},
            }
            for index in range(count)
        ]
    )


def test_GET_画布换发版本凭证头(client: TestClient):
    """读面换发凭证（响应头）——整份保存要把它带回来。

    判据钉在"同一份盘面给同一张凭证"上，不钉字面量：凭证是盘上内容的哈希，
    值本身不该被测试写死。
    """
    first = client.get("/api/canvas").headers.get(CANVAS_VERSION_HEADER)

    assert first, "GET /api/canvas 必须换发版本凭证头"
    assert client.get("/api/canvas").headers.get(CANVAS_VERSION_HEADER) == first


def test_缺版本凭证的整份保存_409_且盘上不动(client: TestClient, tmp_path: Path):
    """★ **缺凭证一律拒**：修复上线后，跑历史版本前端的陈旧页根本不带凭证。

    这一格就是四卡那次写回的页族（21:22 载入、手里是 21:17 那版前端的页）。
    判据落在权威文件的字节上：被拒时连文件都不该建出来。
    """
    response = client.post("/api/canvas", json=_version_canvas(3))

    assert response.status_code == 409
    assert response.json()["code"] == "CANVAS_STALE_VERSION_REJECTED"
    assert not _canvas_file(tmp_path).exists(), "被拒的保存建出了权威文件"


def test_凭证相符的保存_201_且响应换发新凭证(client: TestClient):
    version = client.get("/api/canvas").headers[CANVAS_VERSION_HEADER]

    saved = client.post(
        "/api/canvas",
        json=_version_canvas(3),
        headers={CANVAS_BASE_VERSION_HEADER: version},
    )

    assert saved.status_code == 201
    assert saved.json() == {"ok": True}
    issued = saved.headers.get(CANVAS_VERSION_HEADER)
    assert issued and issued != version, "被受理的写必须换发新凭证"
    assert client.get("/api/canvas").headers[CANVAS_VERSION_HEADER] == issued


def test_陈旧页整份写回_已删卡不复活(client: TestClient, tmp_path: Path):
    """★ #18 的线上形状：载入领凭证 → 服务端删卡（逐卡口）→ 陈旧页整份写回。

    删除走 `nodes/delete`——按裁定它**不加**凭证（它是写方，不是整份覆盖方）。
    此后新旧两版正式分叉：页手里那张凭证作废，而它要写回的图**多**了东西
    （入站有、磁盘没有）——这一向在过去**没有任何闸**，四卡复活走的就是它。
    """
    page_version = client.get("/api/canvas").headers[CANVAS_VERSION_HEADER]
    seeded = client.post(
        "/api/canvas",
        json=_version_canvas(3),
        headers={CANVAS_BASE_VERSION_HEADER: page_version},
    )
    assert seeded.status_code == 201
    deleted = client.post("/api/canvas/nodes/delete", json={"nodeIds": ["n2"]})
    assert deleted.status_code == 201
    assert [node["id"] for node in _persisted(tmp_path)["nodes"]] == ["n0", "n1"]

    stale = client.post(
        "/api/canvas",
        json=_version_canvas(3),
        headers={CANVAS_BASE_VERSION_HEADER: page_version},
    )

    assert stale.status_code == 409
    assert stale.json()["code"] == "CANVAS_STALE_VERSION_REJECTED"
    # 复活那一向的判据：盘上仍是 2 节点，陈旧页手里的第 3 个节点没有被写回。
    assert [node["id"] for node in _persisted(tmp_path)["nodes"]] == ["n0", "n1"]


def test_陈旧凭证的拒绝也留证(client: TestClient, tmp_path: Path):
    """被拒的候选进隔离区（`src/canvas/service.py` 的 `Canvas._quarantine_candidate`），权威原封不动。"""
    page_version = client.get("/api/canvas").headers[CANVAS_VERSION_HEADER]
    client.post(
        "/api/canvas",
        json=_version_canvas(3),
        headers={CANVAS_BASE_VERSION_HEADER: page_version},
    )
    client.post("/api/canvas/nodes/delete", json={"nodeIds": ["n2"]})

    response = client.post(
        "/api/canvas",
        json=_version_canvas(3),
        headers={CANVAS_BASE_VERSION_HEADER: page_version},
    )

    assert response.status_code == 409
    rejected = list((tmp_path / "canvas-backups" / "rejected").glob("*.json"))
    assert len(rejected) == 1
    assert len(json.loads(rejected[0].read_text(encoding="utf-8"))["nodes"]) == 3
    assert len(_persisted(tmp_path)["nodes"]) == 2


def test_凭证不符但入站与盘上等价_放行(client: TestClient, tmp_path: Path):
    """no-op 例外：入站（归一化/裁剪之后）与盘上**等价** ⇒ 无覆盖风险（走既有
    `skipped`），不因凭证陈旧而拒。

    ⚠️ 诚实登记：靠真实客户端走不到这一格——凭证就是内容哈希，"内容等价"必然
    "凭证等价"。它是裁决语义的一部分（"拒"的理由是**会覆盖**，不是"字面不等"），
    所以按服务层的口径钉住（服务层那条同义用例在 `tests/canvas/test_service.py`）。
    """
    version = client.get("/api/canvas").headers[CANVAS_VERSION_HEADER]
    seeds = client.post(
        "/api/canvas",
        json=_version_canvas(3),
        headers={CANVAS_BASE_VERSION_HEADER: version},
    )
    assert seeds.status_code == 201

    response = client.post(
        "/api/canvas",
        json=_version_canvas(3),
        headers={CANVAS_BASE_VERSION_HEADER: "not-the-current-version"},
    )

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert len(_persisted(tmp_path)["nodes"]) == 3


def test_栅栏去重的响应不带新凭证(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """分工：fence 管"同一客户端自己的次序去重"，凭证管"陈旧页不许覆盖"。

    被 fence 去重那一支连盘都没读（`replace_canvas` 的准入门在冷加载之前）⇒
    响应**不带**新凭证：客户端保持手里那张——"没有新凭证"不等于"凭证作废"。
    """
    _fence_env(monkeypatch)
    version = client.get("/api/canvas").headers[CANVAS_VERSION_HEADER]
    headers = {**_fence_headers("7"), CANVAS_BASE_VERSION_HEADER: version}
    accepted = client.post("/api/canvas", json=_version_canvas(3), headers=headers)
    assert accepted.status_code == 201

    dropped = client.post("/api/canvas", json=_version_canvas(4), headers=headers)

    assert dropped.status_code == 201
    assert dropped.json() == {"ok": True, "superseded": True, "revision": 7}
    assert dropped.headers.get(CANVAS_VERSION_HEADER) is None


# ── 写者栅栏（428/409）：`_parse_canvas_writer_fence` 的发出条件 ────────
#
# 错误体形状由 `tests/server/test_http_errors.py` 钉过；这一节钉的是
# **什么时候抛**——整套错误类/映射/`writer=` 参数此前全在、全绿、线上永远走不到
# （终审 ①B）。


def test_环境变量没配_栅栏整体跳过_不拒请求(client: TestClient, tmp_path: Path):
    """★ 早退分支：两个环境变量没配时**整体静默跳过**（不是拒绝请求）。

    判据是 `!expectedInstance || expectedGeneration === void 0`：任一不成立就返回
    `None`，路由据此放行。把它做成"一律 428"是最贵的错法——此时三根头读都不读，
    给一堆垃圾头也照存。
    """
    response = _post_canvas(
        client,
        _canvas(_nodes(3)),
        headers={
            WORKSPACE_INSTANCE_HEADER: "whatever-instance",
            WORKSPACE_GENERATION_HEADER: "not-a-number",
            REVISION_HEADER: "not-a-number",
        },
    )

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert len(_persisted(tmp_path)["nodes"]) == 3


@pytest.mark.parametrize(
    "env_overrides",
    [
        {WORKSPACE_GENERATION_ENV: FENCE_GENERATION},  # instance 没配
        {WORKSPACE_INSTANCE_ENV: FENCE_INSTANCE},  # generation 没配
        {WORKSPACE_INSTANCE_ENV: FENCE_INSTANCE, WORKSPACE_GENERATION_ENV: "abc"},  # 不是正整数
        {WORKSPACE_INSTANCE_ENV: "   ", WORKSPACE_GENERATION_ENV: FENCE_GENERATION},  # trim 后为空
        {WORKSPACE_INSTANCE_ENV: FENCE_INSTANCE, WORKSPACE_GENERATION_ENV: "0"},  # 0 不是正整数
    ],
    ids=["no-instance", "no-generation", "generation-not-int", "instance-blank", "generation-zero"],
)
def test_环境变量只配一半_栅栏整体跳过(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env_overrides: dict[str, str]
):
    """早退判据的每一半：`!expectedInstance || expectedGeneration === void 0`——
    任何一半不成立都跳过，三根头给全了也不启用。
    """
    for key, value in env_overrides.items():
        monkeypatch.setenv(key, value)

    response = _post_canvas(client, _canvas(_nodes(3)), headers=_fence_headers())

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert len(_persisted(tmp_path)["nodes"]) == 3


@pytest.mark.parametrize(
    "missing_header",
    [WORKSPACE_INSTANCE_HEADER, WORKSPACE_GENERATION_HEADER, REVISION_HEADER],
    ids=["instance", "generation", "revision"],
)
def test_栅栏在场_缺一根头_回_428(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing_header: str
):
    """第一条判据：`!instanceId || generation === void 0 || revision === void 0`
    → 428 `CANVAS_WRITER_FENCE_REQUIRED`。**只有环境变量配齐时
    三根头才被要求**；缺任何一根都到不了比对那一格。
    """
    _fence_env(monkeypatch)
    headers = _fence_headers()
    del headers[missing_header]

    response = client.post("/api/canvas", json=_canvas(_nodes(3)), headers=headers)

    assert response.status_code == 428
    assert response.json()["code"] == "CANVAS_WRITER_FENCE_REQUIRED"
    assert response.json()["error"] == "Precondition Required"
    assert response.json()["message"] == "必须提供画布写入方的绑定与修订号。"
    assert not _canvas_file(tmp_path).exists(), "被拒的请求不该碰权威文件"


def test_栅栏在场_instance_不符_回_409(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """第二条判据的前半：`instanceId !== expectedInstance` → 409
    `WORKSPACE_IDENTITY_MISMATCH`——三根头都在、都读得出来，
    但身份对不上（写者属于过期的运行时）。
    """
    _fence_env(monkeypatch)
    headers = _fence_headers()
    headers[WORKSPACE_INSTANCE_HEADER] = "some-other-instance"

    response = client.post("/api/canvas", json=_canvas(_nodes(3)), headers=headers)

    assert response.status_code == 409
    assert response.json()["code"] == "WORKSPACE_IDENTITY_MISMATCH"
    assert response.json()["error"] == "Conflict"
    assert response.json()["message"] == "该画布写入方属于一个已失效的工作区运行时。"
    assert not _canvas_file(tmp_path).exists(), "被拒的请求不该碰权威文件"


def test_栅栏在场_generation_不符_回_409(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """第二条判据的后半：`generation !== expectedGeneration` → 409（同一码、同一句）。"""
    _fence_env(monkeypatch)
    headers = _fence_headers()
    headers[WORKSPACE_GENERATION_HEADER] = "2"

    response = client.post("/api/canvas", json=_canvas(_nodes(3)), headers=headers)

    assert response.status_code == 409
    assert response.json()["code"] == "WORKSPACE_IDENTITY_MISMATCH"
    assert not _canvas_file(tmp_path).exists(), "被拒的请求不该碰权威文件"


# ── parse_canvas_writer_fence：函数本体（单元级） ─────────────────


def test_parse_canvas_writer_fence_环境没配_返回_None(
    monkeypatch: pytest.MonkeyPatch,
):
    """早退分支返回 None（不是抛）——路由据此"不拒请求、序号头不生效"。"""
    monkeypatch.delenv(WORKSPACE_INSTANCE_ENV, raising=False)
    monkeypatch.delenv(WORKSPACE_GENERATION_ENV, raising=False)

    fence = server_app._parse_canvas_writer_fence(
        writer_instance="i-a", writer_generation="1", writer_revision="1"
    )

    assert fence is None


def test_parse_canvas_writer_fence_三键齐全(monkeypatch: pytest.MonkeyPatch):
    """全绿时返回 `{instanceId, generation, revision}` 三键。"""
    _fence_env(monkeypatch)

    fence = server_app._parse_canvas_writer_fence(
        writer_instance=FENCE_INSTANCE, writer_generation="1", writer_revision="7"
    )

    assert fence is not None
    assert fence.instance_id == FENCE_INSTANCE
    assert fence.generation == 1
    assert fence.revision == 7


def test_parse_canvas_writer_fence_instance_两侧都按_JS_trim(
    monkeypatch: pytest.MonkeyPatch,
):
    """两侧都是 `.trim()`（环境变量与头）——**JS 的 trim**：
    U+0085（NEL）不在 JS 那 25 个码位里。
    照 Python `.strip()` 走会把 env 端的 NEL 剥掉、比对通过——两种 trim 在此分叉。
    """
    monkeypatch.setenv(WORKSPACE_INSTANCE_ENV, " \u0085" + FENCE_INSTANCE + " ")
    monkeypatch.setenv(WORKSPACE_GENERATION_ENV, FENCE_GENERATION)

    # env 端 JS-trim 后是 "\u0085workspace-instance-a"（NEL 留下来了）≠ 头 → 409
    with pytest.raises(WorkspaceIdentityMismatchError):
        server_app._parse_canvas_writer_fence(
            writer_instance=FENCE_INSTANCE, writer_generation="1", writer_revision="1"
        )

    # 头给与 env 字面一致的那一串 → 通过（JS trim 把两端的空格去掉，NEL 两边都留）
    fence = server_app._parse_canvas_writer_fence(
        writer_instance="\u0085" + FENCE_INSTANCE, writer_generation="1", writer_revision="1"
    )
    assert fence is not None
    assert fence.instance_id == "\u0085" + FENCE_INSTANCE


# ── 启动闸：身份寿命「半配即拒」（`_assert_workspace_identity_lifetime_configured`）──
#
# ⚠️ 这条判据**不在请求路径上**。同一个输入走 `_parse_canvas_writer_fence` 是**早退**
# （上一节钉的正是它），走 app 工厂的**构造期**才是**拒绝启动**。所以这一节的
# 判据是 `create_app(...)` 抛不抛，不是请求回几——两处判据不同、后果也不同。
#
# 半配的定义：`hasLifetimeInput` 问的是"这个 env **在不在**"（`!== void 0`），
# **空串也算在**；登记过一半、而完整的那一对又没配齐，就拒绝启动。

# 文案**整条写死**（不切成两段拼接，也不从 server.app 导入）：与实现各自独立写一遍，
# 实现那边少一个空格这条用例才红得起来。
PARTIAL_MESSAGE = "Workspace gateway identity lifetime is partially configured; refusing to start fail-open."


def _clear_fence_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """把两个 env 清干净。这一节的**输入**是"在不在"，不能让宿主环境的残留值掺进来。"""
    monkeypatch.delenv(WORKSPACE_INSTANCE_ENV, raising=False)
    monkeypatch.delenv(WORKSPACE_GENERATION_ENV, raising=False)


def test_启动闸_两个都不配_不拒启动_请求期照常早退(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """① 都不配：`hasLifetimeInput` 为假 → **不抛**；请求期仍是早退。

    Why 这一格必须有：漏掉 `hasLifetimeInput` 那一半（写成"缺任一即拒"）会让**默认部署
    起不来**——契约对"一个都没登记"是放过的。请求期那一半一并跑，是因为启动闸若把
    "都不配"也拒了，这一格的请求走不到。
    """
    _clear_fence_env(monkeypatch)

    client = TestClient(create_app(_canvas_file(tmp_path)))  # 不该抛

    response = _post_canvas(client, _canvas(_nodes(3)), headers=_fence_headers())

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert len(_persisted(tmp_path)["nodes"]) == 3


def test_启动闸_两个都配齐_不拒启动(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """④ 配齐：不抛。与①是一对——只钉①的话，把判据写**反**（配齐才拒）也会全绿。"""
    _clear_fence_env(monkeypatch)
    _fence_env(monkeypatch)

    create_app(_canvas_file(tmp_path))


@pytest.mark.parametrize(
    "env_overrides",
    [
        {WORKSPACE_GENERATION_ENV: FENCE_GENERATION},  # 只配 generation
        {WORKSPACE_INSTANCE_ENV: FENCE_INSTANCE},  # 只配 instance
    ],
    ids=["only-generation", "only-instance"],
)
def test_启动闸_只配一个_拒绝启动(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env_overrides: dict[str, str]
):
    """② 只配一个 → 抛（`!expectedInstance || expectedGeneration === void 0`）。"""
    _clear_fence_env(monkeypatch)
    for key, value in env_overrides.items():
        monkeypatch.setenv(key, value)

    with pytest.raises(server_app.WorkspaceIdentityPartiallyConfiguredError) as raised:
        create_app(_canvas_file(tmp_path))

    assert str(raised.value) == PARTIAL_MESSAGE


@pytest.mark.parametrize(
    "env_overrides",
    [
        {WORKSPACE_INSTANCE_ENV: ""},  # 名字登记上了、值还空着（部署平台的常规中间态）
        {WORKSPACE_INSTANCE_ENV: "", WORKSPACE_GENERATION_ENV: FENCE_GENERATION},
        {WORKSPACE_INSTANCE_ENV: FENCE_INSTANCE, WORKSPACE_GENERATION_ENV: ""},
        {WORKSPACE_INSTANCE_ENV: "   "},  # 不是空串，但 JS trim 后为空 = 契约的"没配"
    ],
    ids=["instance-empty-only", "instance-empty", "generation-empty", "instance-blank"],
)
def test_启动闸_配空串_拒绝启动(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env_overrides: dict[str, str]
):
    """③ **空串也算"配了一半"**——`hasLifetimeInput` 用 `!== void 0`，
    `""` 不等于 `undefined`，所以"登记了但空着"**穿过**"不配"那一格、掉进"半配"这一格。

    这一格是"不配就整体关闭"那句话漏掉的：同一份环境，按"都不配"处理 → 起得来、
    栅栏静默关闭；按契约处理 → **起不来**。第一行 id（只登记 instance、值为空）是
    部署平台上最常发生的那个中间态。
    """
    _clear_fence_env(monkeypatch)
    for key, value in env_overrides.items():
        monkeypatch.setenv(key, value)

    with pytest.raises(server_app.WorkspaceIdentityPartiallyConfiguredError) as raised:
        create_app(_canvas_file(tmp_path))

    assert str(raised.value) == PARTIAL_MESSAGE


@pytest.mark.parametrize(
    "generation", ["abc", "0", "-1"], ids=["not-a-number", "zero", "negative"]
)
def test_启动闸_generation_不是正安全整数_拒绝启动(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, generation: str
):
    """启动闸的 generation 解析回 `undefined` 的另两种形态：读不出来、以及
    **读得出来但不是正的安全整数**（`0` / 负数 / 超 2^53）。判据是
    `Number.isSafeInteger(parsed) && parsed > 0`——"给了个 0"在这一格里等于"没给"。
    """
    _clear_fence_env(monkeypatch)
    monkeypatch.setenv(WORKSPACE_INSTANCE_ENV, FENCE_INSTANCE)
    monkeypatch.setenv(WORKSPACE_GENERATION_ENV, generation)

    with pytest.raises(server_app.WorkspaceIdentityPartiallyConfiguredError) as raised:
        create_app(_canvas_file(tmp_path))

    assert str(raised.value) == PARTIAL_MESSAGE


@pytest.mark.parametrize(
    "claim_value", [None, "workspace-claim-a"], ids=["claim-absent", "claim-set"]
)
def test_启动闸_只看栅栏那一对_不看_CLAIM(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, claim_value: str | None
):
    """`STARDUST_WORKSPACE_*` 是**两把锁**（见本文件顶部常量声明），别当成"两个 env"：

    - `STARDUST_WORKSPACE_CLAIM` = **整个身份守卫的开关**——没配时守卫层对
      每条请求直接短路放行。本仓库没有那层中间件，这个 env 我们既不读也不实现。
    - `STARDUST_WORKSPACE_INSTANCE_ID` + `STARDUST_WORKSPACE_GENERATION` = **写者栅栏**那一对，
      才是这条启动闸判的东西。

    Why 要钉这一条：构造期抛点在 CLAIM 那个短路**之前**——
    **CLAIM 配不配，半配都照样抛**。把两把锁读成一把，很容易顺手加一句"CLAIM 没配
    就整条跳过"，那就把抛点一起跳掉了。
    两臂都跑：`claim-absent` 是那个反直觉的方向；`claim-set` 是它的反面（别把 CLAIM
    **配了**也当成"守卫关着"）。
    """
    _clear_fence_env(monkeypatch)
    if claim_value is None:
        monkeypatch.delenv(WORKSPACE_CLAIM_ENV, raising=False)  # 守卫总开关：没配
    else:
        monkeypatch.setenv(WORKSPACE_CLAIM_ENV, claim_value)
    monkeypatch.setenv(WORKSPACE_INSTANCE_ENV, FENCE_INSTANCE)  # 只配一个 = 半配

    with pytest.raises(server_app.WorkspaceIdentityPartiallyConfiguredError) as raised:
        create_app(_canvas_file(tmp_path))

    assert str(raised.value) == PARTIAL_MESSAGE


# ── 解析层：gates 帮不上忙的那三种输入 ──────────────────────────


@pytest.mark.parametrize(
    "body",
    [
        b"   ",  # 空白：**不是**零长度，请求体解析器会真的去解析它并失败
        b"{ not json at all",
        b'{"n": ' + b"9" * 5000 + b"}",  # 超过 int_max_str_digits（默认 4300）
        b"[" * 200_000 + b"]" * 200_000,  # 深嵌套：json.loads 自己抛 RecursionError
    ],
    ids=["whitespace-only", "malformed", "huge-integer", "deep-nesting"],
)
def test_解析不了的_body_回_400_且不碰权威(
    client: TestClient, tmp_path: Path, caplog: pytest.LogCaptureFixture, body: bytes
):
    """`json.loads` 的失败形态都在这里被接住（两道闸看不到它们）。

    Why 四种一起：空白与畸形 JSON 抛 `JSONDecodeError`，超长整数字面量抛 `ValueError`，
    深嵌套抛 `RecursionError`——后两种**不是** `JSONDecodeError`，只兜它的实现会把
    它们变成 500。状态码取 400：body 不是能解析的 JSON（请求体解析器对解析失败
    也是 400）。

    ⚠️ **零长度 body 不在这一组**（它是 500，见下一条）：请求体解析器对零长度有
    明确的特判（零长度直接给 `{}`），零长度因此
    根本不走解析失败那条路。空白字符的 body `length` 是 3、**真的**解析失败，所以它
    留在这里——两者必须分开。
    """
    with caplog.at_level(logging.WARNING, logger="server.app"):
        response = client.post(
            "/api/canvas", content=body, headers={"content-type": "application/json"}
        )

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_JSON"
    assert not _canvas_file(tmp_path).exists(), "解析都没过，权威文件不该被创建"
    # Why 断言留了一条 warning（而不是 error）：被拒是客户端该改输入，不是服务端故障；
    # 混成 error 会让真正的故障被淹掉，而完全不记则违反"禁止静默失败"。
    assert [
        record for record in caplog.records if "not valid JSON" in record.getMessage()
    ], "解析失败必须留一条日志"


def test_空_body_同格_500(client: TestClient, tmp_path: Path):
    """零长度 body → `{}` → **500**，而不是 400 或 409。

    **期望值按契约确定**：缺 nodes 时在 `.map` 上抛
    `TypeError: Cannot read properties of undefined (reading 'map')`——整份保存第一句
    就抛，根本走不到第一道闸，出口 500。修复轮 1 的"`{}` → 第一道闸 → 409"是
    把**旧次序**当成了契约（当时结构闸在裁剪之前）；终审 ①A 把裁剪挪到闸前，
    我们同一出口：prune 的 `_require_array`（`src/canvas/prune.py`）抛 TypeError → 500。
    """
    response = client.post(
        "/api/canvas", content=b"", headers={"content-type": "application/json"}
    )

    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert not _canvas_file(tmp_path).exists(), "被拒的候选不该碰权威文件"


# ── body 上限（413）──────────────────────────────────────────────


def test_超过_16MB_的_body_返回_413(client: TestClient, tmp_path: Path):
    payload = json.dumps(
        {"version": 1, "mode": "freeform", "nodes": [], "edges": [], "pad": "x" * (17 * 1024 * 1024)}
    )
    response = client.post(
        "/api/canvas", content=payload, headers={"content-type": "application/json"}
    )

    assert response.status_code == 413
    assert response.json()["code"] == "PAYLOAD_TOO_LARGE"
    assert not _canvas_file(tmp_path).exists()


def test_413_在读取_body_之前就拒绝(tmp_path: Path):
    """超限时**一个 body 分片都不许从传输层拉下来**。

    Why 这样断：`status_code == 413` 只能证明"最后报错了"。先把 17MB 收进内存再发现
    超限的实现同样是 413——而这条上限的全部意义就是别把它收进内存（请求体解析器
    的上限也是这个用途）。
    """
    app = create_app(_canvas_file(tmp_path))
    spy = BodyPullSpy(app)
    client = TestClient(spy)
    payload = json.dumps(
        {"version": 1, "mode": "freeform", "nodes": [], "edges": [], "pad": "x" * (17 * 1024 * 1024)}
    )

    response = client.post(
        "/api/canvas", content=payload, headers={"content-type": "application/json"}
    )

    assert response.status_code == 413
    assert spy.request_message_count == 0, "413 之前 body 已经被拉进内存了"

    # 反证：同一个 spy 在链上时，一次合法保存**会**被记到——否则上面那句只是
    # "spy 从来没生效"。
    assert _post_canvas(client, _canvas(_nodes(1))).status_code == 201
    assert spy.request_message_count >= 1


def test_超长数字的_content_length_不崩():
    """全数字、但长到 `int()` 自己会抛的头（> `int_max_str_digits`，默认 4300）不许把
    中间件打成 500。

    Why 可达：真实 HTTP 栈里这种头会被协议层先拒掉，但 ASGI 直连（测试、内嵌）构得出来
    ——与 `_parse_revision` 是同一个坑，处理也必须是同一个（读不出来 → 按"没有这个头"，
    由读闸兜底），否则两个相邻的 `int()` 一个防一个不防。
    """
    assert server_app._declared_body_size_exceeds_limit("9" * 5000) is False


def test_上限取自常量模块_不就地重声明():
    """接线钉子：就地写 `16 * 1024 * 1024` 会让"常量唯一定义处"这句注释变成假话。

    Why 必须与下面两条**一起**看：那两条 monkeypatch 的是**边界模块里的那个名字**，
    它们证明"函数读的是模块全局、不是内联字面量"，但一个**就地写死的模块级影子变量**
    也照样跟着 monkeypatch 走（测试与缺陷一起搬家）。真正把"值来自 constants"钉死的
    是这一条 identity——它是本文件里唯一引用 `canvas.constants` 的地方。
    """
    assert server_app.MAX_REQUEST_BODY_BYTES is constants_module.MAX_REQUEST_BODY_BYTES


def test_上限判定函数_读的是模块里的名字_不是内联字面量(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """头闸与读闸必须用**同一个**阈值来源（都读 `MAX_REQUEST_BODY_BYTES`）。

    Why 直接测这个纯函数、而不是只看端到端：两条闸都能产出 413，所以"头闸把值写死成
    16MB 字面量"这种漂移会被读闸掩盖——端到端照样绿，而两条闸从此各按各的上限判
    （改常量时一条跟着走、一条不跟，客户端会在两个大小之间被"莫名其妙"地拒掉）。
    """
    monkeypatch.setattr(server_app, "MAX_REQUEST_BODY_BYTES", 100)
    assert server_app._declared_body_size_exceeds_limit("100") is False
    assert server_app._declared_body_size_exceeds_limit("101") is True


def test_没有_content_length_的超限_body_也返回_413(tmp_path: Path):
    """分块传输（没有 `content-length`）时，上限照样生效。

    Why 必须有这条：只按头判断的实现，对 chunked 请求是**完全不用**这个上限的
    ——body 会被整个读进内存（这正是 16MB 上限要防的事）。分块请求在 ASGI 下不带
    content-length，头那道闸看不见它。
    """
    client = TestClient(create_app(_canvas_file(tmp_path)))
    oversized = b"x" * (server_app.MAX_REQUEST_BODY_BYTES + 1)

    response = client.post(
        "/api/canvas",
        content=iter([oversized]),
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 413
    assert response.json()["code"] == "PAYLOAD_TOO_LARGE"
    assert not _canvas_file(tmp_path).exists()


def test_读闸的上限也来自同一个来源_且是严格大于(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """分块传输下（头闸看不见），**读闸自己**的阈值同样必须跟着那个来源走。

    Why 单开一条：头闸会用它的阈值把超限请求挡在前面，所以"读闸把上限内联成 16MB
    字面量"这个缺陷在别的用例里全被掩盖（`test_上限_比较符是…` 那条问的是头闸，
    分块那条又只发 16MB+1——两条都不经过读闸的阈值）。这里把阈值改成 100，并且**只**
    发不带 `content-length` 的请求：能给出 413 的只剩读闸，它的阈值若不跟着走，
    101 字节的 body 会一路走到两道闸（→ 200/409 而不是 413）。
    """
    monkeypatch.setattr(server_app, "MAX_REQUEST_BODY_BYTES", 100)
    client = TestClient(create_app(_canvas_file(tmp_path)))
    chunked = {"content-type": "application/json"}

    at_limit = client.post(
        "/api/canvas",
        content=iter([_json_body_of_exact_size(100)]),
        headers={**chunked, **_version_headers(client)},
    )
    assert at_limit.status_code == 201, "正好等于上限的分块 body 不该被拒"

    over_limit = client.post(
        "/api/canvas", content=iter([_json_body_of_exact_size(101)]), headers=chunked
    )
    assert over_limit.status_code == 413
    assert over_limit.json()["code"] == "PAYLOAD_TOO_LARGE"


def test_上限_比较符是严格大于_且阈值可被替换(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """上限的比较符是 `>`（不是 `>=`），且阈值读的是模块里的那个名字。

    Why 把阈值改成 100 再测：一次 17MB 的用例能证明"大的会被拒"，但它证明不了
    "刚好等于上限的会被放行"（`>=` 同样能让它绿），也证明不了函数没有内联字面量
    ——内联的实现对这次替换毫无反应，两处断言都会红。
    """
    monkeypatch.setattr(server_app, "MAX_REQUEST_BODY_BYTES", 100)
    client = TestClient(create_app(_canvas_file(tmp_path)))

    at_limit = client.post(
        "/api/canvas",
        content=_json_body_of_exact_size(100),
        headers={"content-type": "application/json", **_version_headers(client)},
    )
    assert at_limit.status_code == 201, "正好等于上限的 body 不该被拒"

    over_limit = client.post(
        "/api/canvas",
        content=_json_body_of_exact_size(101),
        headers={"content-type": "application/json"},
    )
    assert over_limit.status_code == 413
    assert over_limit.json()["code"] == "PAYLOAD_TOO_LARGE"


# ── 恢复编排的 lifespan 装配（G-02 4-A）────────────────────────────────


def test_恢复编排_缺省不启_纯工厂语义不变(tmp_path: Path) -> None:
    with TestClient(create_app(_canvas_file(tmp_path))) as client:
        assert getattr(client.app.state, "generation_recovery", None) is None


def test_恢复编排_开启时lifespan起服务并接上回执钩子(tmp_path: Path) -> None:
    from engines.generation_receipt_recovery import ReceiptRecovery
    from engines.generation_recovery import GenerationRecovery

    with TestClient(create_app(_canvas_file(tmp_path), generation_recovery=True)) as client:
        app = client.app
        recovery = app.state.generation_recovery
        receipt_recovery = app.state.receipt_recovery
        assert isinstance(recovery, GenerationRecovery)
        assert isinstance(receipt_recovery, ReceiptRecovery)
        assert recovery.is_running is True
        assert receipt_recovery.is_running is True
        assert (
            app.state.canvas_service._receipt_orphan_handler
            == receipt_recovery.handle_receipt_orphans
        )
    # 退场那一半已经停过：不该留下还会写盘的后台服务。
    assert recovery.is_running is False
    assert receipt_recovery.is_running is False
