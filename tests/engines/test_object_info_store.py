r"""说明书缓存（被测件：`src/engines/object_info_store.py` ＋ `comfyui_client.object_info()`）。

## 硬规矩：一个真网络请求都不发

全部走 `httpx.MockTransport`（假执行机）：**不监听真端口、不碰 6006 / 18188 / 8002、
不碰任何云端**（不连网：本文件的全部用例都不发真请求）。`MockTransport` 的 handler 就是本文件的
"执行机"，每条用例自己写它怎么回话，顺带把收到的请求记下来供断言。

## 被测的四个状态

| 态 | 处境 | 出口 |
|---|---|---|
| 一 | 无缓存 ⇒ 现场拉一次并落盘 | 新数据，`stale=False`，盘上多一份记录 |
| 二 | 有缓存 ⇒ 读缓存 | 缓存里的数据，`stale` 照记录；**一个请求都不发** |
| 三 | 拉取失败 ＋ 有旧缓存 ⇒ 降级 | 旧数据，`stale=True`（并且**标到盘上**，后续读也带这个标） |
| 四 | 无缓存 ＋ 拉不到 ⇒ 明确失败 | 抛 `ObjectInfoUnavailableError`（路由层翻 503） |

## 这些期望值的判据

| 这一格 | 判据 |
|---|---|
| 「本节四态」的形状 | 启动拉一次 → 本地存带时间戳 → 面板读缓存 → 失败降级旧缓存 → 无缓存拉不到明确失败 |
| 本地落点 `<工作区>/.stardust/object_info.json` | `.stardust` 这个目录名取本仓既有常量（`canvas/asset_center/materializer.py` 的 `STARDUST_DIR_NAME`） |
| 16MB 上限 | `comfyui_client.MAX_OBJECT_INFO_BYTES` 就是 `16 * 1024 * 1024` |
| 非 2xx / 不是 JSON 对象 ⇒ 抛（不静默） | `comfyui_client` 各方法先 `_http_error` 再抛 |
| 三级兜底（参数 → env → 缺省） | 与 `comfyui_client._resolve_base_url`、`workflow_library._resolve_workflow_dir`、`comfyui_engine._resolve_output_root` 同一种写法 |
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from engines import comfyui_client
from engines.comfyui_client import (
    BASE_URL_ENV_VAR,
    DEFAULT_BASE_URL,
    ComfyUIClient,
    ComfyUIClientError,
    ComfyUIHTTPError,
)
from engines.object_info_store import (
    CACHE_FILE_NAME,
    CACHE_RECORD_VERSION,
    STARDUST_DIR_NAME,
    ObjectInfoStore,
    ObjectInfoUnavailableError,
    WORKSPACE_DIR_ENV_VAR,
)

# ── 假执行机 ────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _clear_comfyui_base_url_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """用例开始前清空 `COMFYUI_BASE_URL`：同进程别的用例可能直接写过 os.environ。

    Why 全局清理：`comfyui_backend.manager` 采纳已运行实例时会把 env 指向
    `18188`（直接写 os.environ，monkeypatch 撤不回）。本文件「客户端默认基址」
    用例按 env 判定，被污染时假红成 `18188 != 6006`。用例内部自己 setenv 的
    场景不受影响（它们在 setup 之后才设置）。
    """
    monkeypatch.delenv(BASE_URL_ENV_VAR, raising=False)


# 一份**说明书**（形状照 `/object_info`：节点类名 → `{input: {required, optional}}`）。
OBJECT_INFO: dict[str, Any] = {
    "KSampler": {
        "input": {
            "required": {
                "seed": ["INT", {"default": 0, "min": 0, "max": 100, "step": 1}],
                "sampler_name": [["euler", "dpmpp_2m"], {"default": "euler"}],
            },
            "optional": {"add_noise": ["BOOLEAN", {"default": True}]},
        }
    }
}

# 老缓存里那一份（值刻意与新拉的那份不同 ⇒ "到底回的是哪一份"一眼可判）。
OLD_OBJECT_INFO: dict[str, Any] = {"Legacy": {"input": {"required": {}}}}


def _response(payload: Any, *, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload)


@pytest.fixture
def machine():
    """假执行机：记下每一发请求，回话由用例给（缺省回一份说明书）。

    Why 记录而不是在 handler 里断言：`httpx.MockTransport` 的 handler 抛出的异常会被
    httpx 包成传输错，断言失败会变成"网络错"的假象（同 `test_comfyui_client.py` 的理由）。
    """
    requests: list[httpx.Request] = []
    answer: dict[str, Callable[[httpx.Request], httpx.Response]] = {
        "handler": lambda request: _response(OBJECT_INFO),
    }
    opened: list[httpx.AsyncClient] = []

    def _client() -> ComfyUIClient:
        def _recording(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return answer["handler"](request)

        http = httpx.AsyncClient(transport=httpx.MockTransport(_recording))
        opened.append(http)
        return ComfyUIClient(http=http)

    yield _client, requests, answer
    # `aclose` 是异步的：这里用一个临时事件循环收掉，免得漏连接池。
    import asyncio

    for http in opened:
        asyncio.run(http.aclose())


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """工作区指向 tmp 下一个空目录：**不碰仓库里任何一个字节**。"""
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv(WORKSPACE_DIR_ENV_VAR, str(root))
    return root


def _cache_file(workspace: Path) -> Path:
    return workspace / STARDUST_DIR_NAME / CACHE_FILE_NAME


def _write_cache(
    workspace: Path,
    *,
    object_info: Any = None,
    fetched_at: Any = "2020-01-01T00:00:00+00:00",
    stale: Any = False,
    version: Any = CACHE_RECORD_VERSION,
    raw: str | None = None,
) -> Path:
    """铺一份**字面量**缓存（不调被测件的写口——那才是它要被证的东西）。"""
    path = _cache_file(workspace)
    path.parent.mkdir(parents=True, exist_ok=True)
    if raw is not None:
        path.write_text(raw, encoding="utf-8")
        return path
    path.write_text(
        json.dumps(
            {
                "version": version,
                "fetched_at": fetched_at,
                "stale": stale,
                "object_info": OLD_OBJECT_INFO if object_info is None else object_info,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


# ══════════════════════════════════════════════════════════════════════
# 〇、落点与常量
# ══════════════════════════════════════════════════════════════════════


def test_缓存落在工作区的_stardust_下(workspace: Path, machine) -> None:
    """`<工作区>/.stardust/object_info.json`——两个名字都不是随手取的（见模块 docstring）。"""
    make_client, _requests, _answer = machine
    store = ObjectInfoStore(client=make_client())
    assert STARDUST_DIR_NAME == ".stardust"
    assert CACHE_FILE_NAME == "object_info.json"
    assert store.cache_path == workspace / ".stardust" / "object_info.json"


def test_缓存读路径目录级_写路径跟写开关(workspace: Path, machine) -> None:
    """读恒为 `.stardust`（单代语义）；其它内部目录不参与读取。"""
    make_client, _requests, _answer = machine
    store = ObjectInfoStore(client=make_client())
    assert store.cache_read_path == workspace / ".stardust" / CACHE_FILE_NAME
    (workspace / ".stardust").mkdir()
    assert store.cache_read_path == workspace / ".stardust" / CACHE_FILE_NAME
    assert store.cache_path == workspace / ".stardust" / CACHE_FILE_NAME


def test_三级兜底_参数与_env_与缺省(workspace: Path, tmp_path: Path) -> None:
    """参数优先于 env；env 是空串/纯空白按「没配」处理（与 `_resolve_base_url` 那族同一种写法）。"""
    explicit = tmp_path / "explicit"
    assert ObjectInfoStore(workspace_root=explicit).cache_path.parent == (
        explicit / ".stardust"
    )
    # env 走 `workspace` 夹具设的那一格
    assert ObjectInfoStore().cache_path == workspace / ".stardust" / CACHE_FILE_NAME


def test_env_是空白串按没配处理(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(WORKSPACE_DIR_ENV_VAR, "   ")
    store = ObjectInfoStore()
    # 缺省是**当前工作目录**（与同族 `comfyui-workflows` / `comfyui-output` 同一条口径）
    assert store.cache_path == Path(".") / ".stardust" / CACHE_FILE_NAME


# ══════════════════════════════════════════════════════════════════════
# 一、客户端新方法（`ComfyUIClient.object_info`）
# ══════════════════════════════════════════════════════════════════════


async def test_客户端打的是裸路径_object_info(machine) -> None:
    """端点 `GET {base}/object_info`——裸路径（本模块 `API_PREFIX` 那一格），不是 `/api/...`。"""
    make_client, requests, _answer = machine
    client = make_client()
    payload = await client.object_info()
    assert payload == OBJECT_INFO
    assert len(requests) == 1, requests
    request = requests[0]
    assert request.method == "GET"
    assert str(request.url) == f"{DEFAULT_BASE_URL}{comfyui_client.API_PREFIX}/object_info"


def test_十六兆上限就是那个数() -> None:
    """上限是 16MB（`comfyui_client.MAX_OBJECT_INFO_BYTES`）。"""
    assert comfyui_client.MAX_OBJECT_INFO_BYTES == 16 * 1024 * 1024
    assert comfyui_client.ENDPOINT_OBJECT_INFO == "/object_info"


async def test_非_2xx_抛带状态码的错(machine) -> None:
    make_client, _requests, answer = machine
    answer["handler"] = lambda request: _response({"error": "boom"}, status=500)
    with pytest.raises(ComfyUIHTTPError) as caught:
        await make_client().object_info()
    assert caught.value.status_code == 500


async def test_超上限的响应体要抛不静默(machine, monkeypatch: pytest.MonkeyPatch) -> None:
    """上限的第二道：**按读到的字节数**过线就抛（把常量调小来咬机制，不去造 16MB 的真体）。

    ★ 这条**特意把 `content-length` 摘掉**：`httpx` 造响应时会自己补一个真实长度的标头，
    留着它的话上面那道**预检**会先炸——于是"按字节数复核"那一道就成了唯一能炸的闸，
    摘掉标头才能只咬它这一道（否则预检先炸，这条用例证明不了复核还在）。
    """
    make_client, _requests, answer = machine
    monkeypatch.setattr(comfyui_client, "MAX_OBJECT_INFO_BYTES", 8)

    def _handler(request: httpx.Request) -> httpx.Response:
        response = httpx.Response(200, content=json.dumps(OBJECT_INFO).encode("utf-8"))
        response.headers.pop("content-length", None)
        return response

    answer["handler"] = _handler
    with pytest.raises(ComfyUIClientError):
        await make_client().object_info()


async def test_声明了超限的_content_length_当场拒(machine, monkeypatch: pytest.MonkeyPatch) -> None:
    """上限的第一道：**content-length 预检**（声明超限就在读体之前拒）。

    ★ 这条的体**故意只有 2 字节**（远在线下）：能炸的因此只剩预检那一道——
    两道闸各自有一条只咬得动自己的用例（与上一条互为对照）。
    体若换成那份大说明书，只关掉预检时它仍然绿：是字节数复核那一半在替它挡，
    所以这里的体必须小到让复核无话可说——预检一响，读体那一步就轮不到它出手。
    """
    make_client, _requests, answer = machine
    monkeypatch.setattr(comfyui_client, "MAX_OBJECT_INFO_BYTES", 8)
    answer["handler"] = lambda request: httpx.Response(
        200, content=b"{}", headers={"content-length": "99999"}
    )
    with pytest.raises(ComfyUIClientError):
        await make_client().object_info()


async def test_回的不是_JSON_对象要抛(machine) -> None:
    """非对象（数组 / 裸字面量）不是说明书——明确抛，不静默回空表。"""
    make_client, _requests, answer = machine
    answer["handler"] = lambda request: httpx.Response(200, text="[1, 2]")
    with pytest.raises(ComfyUIClientError):
        await make_client().object_info()


# ══════════════════════════════════════════════════════════════════════
# 二、缓存四态
# ══════════════════════════════════════════════════════════════════════


async def test_态一_无缓存就现拉一次并落盘(workspace: Path, machine) -> None:
    make_client, requests, _answer = machine
    store = ObjectInfoStore(client=make_client())
    snapshot = await store.read()

    assert snapshot.object_info == OBJECT_INFO
    assert snapshot.stale is False
    assert len(requests) == 1, requests

    written = json.loads(_cache_file(workspace).read_text(encoding="utf-8"))
    assert written["object_info"] == OBJECT_INFO
    assert written["stale"] is False
    assert written["version"] == CACHE_RECORD_VERSION
    # 时间戳是**当场**取的（不是抄旧的）：能解析成 ISO 且带时区偏移
    from datetime import datetime

    assert datetime.fromisoformat(written["fetched_at"]).tzinfo is not None
    assert snapshot.fetched_at == written["fetched_at"]


async def test_态二_有缓存就读缓存_一个请求都不发(workspace: Path, machine) -> None:
    _write_cache(workspace)
    make_client, requests, _answer = machine
    store = ObjectInfoStore(client=make_client())
    snapshot = await store.read()

    assert snapshot.object_info == OLD_OBJECT_INFO
    assert snapshot.fetched_at == "2020-01-01T00:00:00+00:00"
    assert snapshot.stale is False
    assert requests == [], requests


async def test_态二_盘上那份标了过期的照样带出来(workspace: Path, machine) -> None:
    """「标注」是**跟着记录走**的：上一次降级留下的标，后续请求也看得见。"""
    _write_cache(workspace, stale=True)
    make_client, requests, _answer = machine
    snapshot = await ObjectInfoStore(client=make_client()).read()
    assert snapshot.stale is True
    assert snapshot.object_info == OLD_OBJECT_INFO
    assert requests == []


async def test_态三_拉不到但有旧缓存就降级并标过期(workspace: Path, machine) -> None:
    _write_cache(workspace)
    make_client, requests, answer = machine
    answer["handler"] = lambda request: _response({"error": "down"}, status=503)
    store = ObjectInfoStore(client=make_client())

    snapshot = await store.refresh()

    assert snapshot.object_info == OLD_OBJECT_INFO
    assert snapshot.fetched_at == "2020-01-01T00:00:00+00:00"
    assert snapshot.stale is True
    assert len(requests) == 1, requests

    # ★ 「标注过期」是落到**盘上**的：下一次请求（一个新 store）读到的就是这个标
    written = json.loads(_cache_file(workspace).read_text(encoding="utf-8"))
    assert written["stale"] is True
    assert written["object_info"] == OLD_OBJECT_INFO
    again = await ObjectInfoStore(client=make_client()).read()
    assert again.stale is True
    assert again.object_info == OLD_OBJECT_INFO


async def test_态三_连接层的错也认_不挑异常种类(workspace: Path, machine) -> None:
    """「拉取失败」不止非 2xx 一种：连不上也是拉取失败（本方法在边界上收全部异常）。"""
    _write_cache(workspace)
    make_client, _requests, answer = machine

    def _boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    answer["handler"] = _boom
    snapshot = await ObjectInfoStore(client=make_client()).refresh()
    assert snapshot.stale is True
    assert snapshot.object_info == OLD_OBJECT_INFO


async def test_态四_无缓存又拉不到就明确失败(workspace: Path, machine) -> None:
    make_client, requests, answer = machine
    answer["handler"] = lambda request: _response({"error": "down"}, status=503)
    with pytest.raises(ObjectInfoUnavailableError):
        await ObjectInfoStore(client=make_client()).read()
    assert len(requests) == 1, requests
    assert not _cache_file(workspace).exists()


async def test_态四_连接层的错同样明确失败(workspace: Path, machine) -> None:
    # `workspace` 夹具把缓存根钉进 tmp：漏取会回落到 cwd，摸到遗留缓存就
    # 读缓存不出网、什么都不抛（IT-5：该夹具的 env 就是被测的兜底口）。
    make_client, _requests, answer = machine

    def _boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    answer["handler"] = _boom
    with pytest.raises(ObjectInfoUnavailableError):
        await ObjectInfoStore(client=make_client()).read()


async def test_拉成功要把缓存翻新_连过期标一起复位(workspace: Path, machine) -> None:
    _write_cache(workspace, stale=True)
    make_client, requests, _answer = machine
    snapshot = await ObjectInfoStore(client=make_client()).refresh()

    assert snapshot.object_info == OBJECT_INFO
    assert snapshot.stale is False
    assert len(requests) == 1, requests
    written = json.loads(_cache_file(workspace).read_text(encoding="utf-8"))
    assert written["object_info"] == OBJECT_INFO
    assert written["stale"] is False
    assert written["fetched_at"] != "2020-01-01T00:00:00+00:00"


# ══════════════════════════════════════════════════════════════════════
# 三、缓存"读不动"的各格（都走现拉，不是静默回空）
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    "raw",
    [
        "not json at all",
        "[1, 2, 3]",  # 顶层不是对象
        "{}",  # 空对象：没有 object_info 那一格
    ],
)
async def test_缓存坏就当没有缓存(workspace: Path, machine, raw: str) -> None:
    _write_cache(workspace, raw=raw)
    make_client, requests, _answer = machine
    snapshot = await ObjectInfoStore(client=make_client()).read()
    assert snapshot.object_info == OBJECT_INFO  # 现拉那一份
    assert len(requests) == 1, requests


async def test_版本不认就当没有缓存(workspace: Path, machine) -> None:
    _write_cache(workspace, version=99)
    make_client, requests, _answer = machine
    snapshot = await ObjectInfoStore(client=make_client()).read()
    assert snapshot.object_info == OBJECT_INFO
    assert len(requests) == 1, requests


async def test_object_info_不是对象就当没有缓存(workspace: Path, machine) -> None:
    _write_cache(workspace, object_info=["nope"])
    make_client, requests, _answer = machine
    snapshot = await ObjectInfoStore(client=make_client()).read()
    assert snapshot.object_info == OBJECT_INFO
    assert len(requests) == 1, requests


async def test_时间戳不是字符串就当没有缓存(workspace: Path, machine) -> None:
    _write_cache(workspace, fetched_at=None)
    make_client, requests, _answer = machine
    snapshot = await ObjectInfoStore(client=make_client()).read()
    assert snapshot.object_info == OBJECT_INFO
    assert len(requests) == 1, requests


async def test_坏缓存拉不到时_不许拿坏的那份顶数(workspace: Path, machine) -> None:
    """读不动的那一份**不是**"旧缓存"——降级只能是"一份读得出来的旧数据"。"""
    _write_cache(workspace, raw="not json at all")
    make_client, _requests, answer = machine
    answer["handler"] = lambda request: _response({"error": "down"}, status=503)
    with pytest.raises(ObjectInfoUnavailableError):
        await ObjectInfoStore(client=make_client()).read()


# ══════════════════════════════════════════════════════════════════════
# 四、落盘那一格的边界（防御面：写不进去不许把"已经拉到的东西"也弄丢）
# ══════════════════════════════════════════════════════════════════════


async def test_落盘失败也要把拉到的数据交出去(
    workspace: Path, machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """写盘失败是**降级**（每次都重拉），不是把这次已经拿到的数据扔掉。"""
    make_client, requests, _answer = machine
    store = ObjectInfoStore(client=make_client())

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("engines.object_info_store.replace_durably", _boom)
    snapshot = await store.read()
    assert snapshot.object_info == OBJECT_INFO
    assert snapshot.stale is False
    assert len(requests) == 1, requests


async def test_降级那一笔标注写不进去也不许炸(
    workspace: Path, machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_cache(workspace)
    make_client, _requests, answer = machine
    answer["handler"] = lambda request: _response({"error": "down"}, status=503)

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise OSError("read-only fs")

    monkeypatch.setattr("engines.object_info_store.replace_durably", _boom)
    snapshot = await ObjectInfoStore(client=make_client()).refresh()
    assert snapshot.stale is True
    assert snapshot.object_info == OLD_OBJECT_INFO
