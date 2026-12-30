r"""`files_import` 下载链的出网口径：代理只从 env 取，`trust_env`／`verify`／`mounts` 三格由这里钉住。

## 病根（这里要关掉的那一处）

`import_urls` 那只**同步** `httpx.Client` 的 `trust_env` 缺省是 `True`，
而 httpx 取环境代理调的是 `urllib.request.getproxies()`——在 Windows 上那是
`getproxies_environment() or getproxies_registry()`：**env 里没有就翻注册表**，且
**不豁免回环**。后果：本该是"根本没连上"的一发，
被悄悄送进注册表里那只代理；同一条路还会把云端请求送进别人的代理。

## 钉住的几处

| 这一格 | 判据 |
|---|---|
| 同步 `Client` 收 `mounts=`（值 `BaseTransport \| None`） | `httpx.Client` 的构造参数；`None` 值＝走默认传输 |
| `proxy=` 收不了字典（所以只能走 `mounts`） | `httpx.Client` 的 `proxy=` 只收单个地址，非 str／URL 按 `Proxy` 直接用 |
| 判定与"翻成 mounts"那份口径（只吃 env、回环永不代理、豁免是**并上**不是覆盖） | `src/engines/proxy_policy.py`（判定与豁免规则见该模块 docstring） |
| `trust_env=False` 顺手关掉的两格 SSL env | 补法＝`src/engines/proxy_policy.py` 的 `resolve_tls_verify()` |
| 真 socket 那一头的四颗牙（本机回环桩代理 ＋ 假注册表） | 一次性突变演示脚本（不入本仓） |

## 覆盖面与不覆盖面（#26）

**覆盖面**：那只同步客户端**挂什么**（`trust_env`／`verify`／`mounts` 三格）、
**挂上之后哪一发走哪条腿**（回环直连／非回环交给 env 代理／只配 `HTTP_PROXY` 时 https 跟着走／
豁免里出现 `*` 时一个代理都不装），以及 `import_urls` **真用的是这只客户端**。

**不覆盖面**：

1. **真网**——本文件一个真网络请求都不发（默认传输换成 `MockTransport`；
   "走代理"那一支撞的是回环上关着的端口）。真 socket 那一头在
   一次性突变演示脚本（不入本仓）。
2. **`trust_env` 缺省那一支**（会去翻注册表）——那是"改坏"的样子，只在上面那支探针里跑；
   本文件钉的是"我们这一支不读它"。
3. **App 层**（把系统代理解析出来注入子进程 env 的那一半）不在覆盖面内：
   `src/engines/proxy_policy.py` 的模块 docstring 说明了为什么不做。
"""

from __future__ import annotations

import ssl
from typing import Any

import certifi
import httpx
import pytest

from canvas import files_import
from engines.proxy_policy import (
    ENV_HTTP_PROXY_UPPER,
    ENV_NETWORK_PROXY_MODE,
    ENV_NO_PROXY_UPPER,
    ENV_SSL_CERT_FILE,
    LOOPBACK_NO_PROXY_ENTRIES,
    MOUNT_PATTERN_HTTP,
    MOUNT_PATTERN_HTTPS,
    NETWORK_PROXY_MODE_DIRECT,
    NO_PROXY_BYPASS_ALL,
)

#: 与代理有关的九个 env 名字——本机**真有**系统代理（注册表里那只），
#: 不清干净测试就随机器串味。
_PROXY_ENV_NAMES = (
    "HTTP_PROXY",
    "http_proxy",
    "HTTPS_PROXY",
    "https_proxy",
    "ALL_PROXY",
    "all_proxy",
    "NO_PROXY",
    "no_proxy",
    "STARDUST_NETWORK_PROXY_MODE",
)

#: 回环三格在 mounts 里该长成的键（手写一遍是为了**独立于实现**钉住它；
#: 另有一条用例专钉"这三格与 `proxy_policy.LOOPBACK_NO_PROXY_ENTRIES` 不许漂开"）。
_LOOPBACK_MOUNT_PATTERNS = ("all://127.0.0.1", "all://localhost", "all://[::1]")

#: 关着的端口当靶子：`127.0.0.1` 那格在回环豁免里；`127.0.0.2` 在回环网段
#: 但**不在**豁免表里——"没被豁免"那一支走的就是它（守"不联网"，见模块 docstring）。
_CLOSED_LOOPBACK_URL = "http://127.0.0.1:1/photo.png"
_CLOSED_NEARBY_URL = "http://127.0.0.2:9/photo.png"


@pytest.fixture
def clean_proxy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """把代理有关的 env 全摘掉——本机真有系统代理，不摘就随机器串味。"""
    for name in _PROXY_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


class _ClientSpyLog:
    """记账：每次构造的 kwargs、落到**默认传输**上的请求（走代理的那一发记不到）。"""

    def __init__(self) -> None:
        self.kwargs: list[dict[str, Any]] = []
        self.requests: list[httpx.Request] = []
        self.clients: list[httpx.Client] = []


@pytest.fixture
def client_spy(monkeypatch: pytest.MonkeyPatch):
    """把 `httpx.Client` 换成记账工厂（**返回的仍是真客户端**，只把默认传输换成
    `MockTransport`——不监听任何真端口）。

    Why 记 kwargs 而不只看行为：mounts 里那份代理**要撞上真 socket 才看得见**，
    而本文件的硬规矩是"一个真网络请求都不发"；真 socket 那一头在
    一次性突变演示脚本（不入本仓）的回环桩代理（四颗牙在那儿逐个弄坏）。
    """
    log = _ClientSpyLog()
    real_client = httpx.Client

    def _spy(*args: Any, **kwargs: Any) -> httpx.Client:
        log.kwargs.append(dict(kwargs))

        def _handler(request: httpx.Request) -> httpx.Response:
            log.requests.append(request)
            return httpx.Response(200, content=b"downloaded-bytes")

        client = real_client(*args, transport=httpx.MockTransport(_handler), **kwargs)
        log.clients.append(client)
        return client

    monkeypatch.setattr(httpx, "Client", _spy)
    yield log
    for client in log.clients:
        client.close()


def _mounts_of(kwargs: dict[str, Any]) -> dict[str, Any]:
    """从记账的 kwargs 里取那份 mounts；缺了当场红得直白一点。"""
    assert "mounts" in kwargs, "构造时没带 mounts——代理那一格等于交回给 httpx 自己了"
    return kwargs["mounts"]


def _get_with_download_client(url: str) -> str:
    """用**生产那只**客户端打一发，把结果或异常压成一个短标签。"""
    with files_import._download_client() as client:
        try:
            response = client.get(url, timeout=2.0)
        except Exception as error:  # noqa: BLE001——牙要看的正是"它算哪一类错"
            return type(error).__name__
        return f"HTTP {response.status_code}"


# ── 1. 挂什么（三格：trust_env／verify／mounts）──────────────────────────


def test_下载客户端_trust_env关掉_代理由我们装(
    clean_proxy_env, client_spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`trust_env=False`（httpx 那条读 env／注册表的路整条关掉）＋ `mounts`（我们自己摆）。

    ★ 两颗钉子分开钉：`trust_env` 管"httpx 自己那条路关没关"，`mounts` 管"我们这条路口径对不对"。
    只钉前者防不住"关掉了但没补上 env 代理"（那是把代理整个丢掉的一刀切）。
    """
    monkeypatch.setenv(ENV_HTTP_PROXY_UPPER, "http://127.0.0.1:1")

    with files_import._download_client():
        pass

    assert len(client_spy.kwargs) == 1
    kwargs = client_spy.kwargs[0]
    assert kwargs["trust_env"] is False
    assert kwargs["follow_redirects"] is True
    assert kwargs["timeout"] == 60.0  # 逐 URL 那一发会另给 timeout，这格是兜底
    assert set(_mounts_of(kwargs)) == {
        MOUNT_PATTERN_HTTP,
        MOUNT_PATTERN_HTTPS,
        *_LOOPBACK_MOUNT_PATTERNS,
    }


def test_httpx那条读env或注册表的路没被走(
    clean_proxy_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """钉机制：httpx 自己那条取代理的路（`httpx._utils.getproxies`）一旦被走就当场炸。

    Why 这一条**不套 spy**：spy 会塞 `transport=`，而 httpx 的 `allow_env_proxies`
    是 `trust_env and transport is None`——塞了 transport 之后
    **哪怕 `trust_env` 是 True 它也不读代理**，这条牙就成了覆盖格、咬不住。
    不套 spy 时它是判别格：`trust_env` 一被翻回 True，`getproxies` 当场被调 ⇒ 炸。

    Why 在测试里碰一个私有名字：没有公开口子能钉到"httpx 会不会自己去读 env／注册表"；
    哪天 httpx 改名了，`monkeypatch.setattr` 会当场 `AttributeError`——红得比漏网好。
    """
    import httpx._utils as httpx_utils

    def _boom() -> dict[str, str]:
        raise AssertionError("httpx 去读 env／注册表代理了——代理只该由 proxy_policy 决定")

    monkeypatch.setenv(ENV_HTTP_PROXY_UPPER, "http://127.0.0.1:1")
    monkeypatch.setattr(httpx_utils, "getproxies", _boom)

    # 回环上关着的端口：不炸即通过（这一发必然是 ConnectError——与代理无关）
    assert _get_with_download_client(_CLOSED_LOOPBACK_URL) in {
        "ConnectError",
        "ConnectTimeout",
    }


def test_SSL两格_trust_env关掉时要补回来(
    clean_proxy_env, client_spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`trust_env=False` 顺手关掉的 `SSL_CERT_FILE`／`SSL_CERT_DIR` 必须补回。

    改坏了会怎么红：把 `verify=resolve_tls_verify()` 去掉（或写成 `True`），
    企业自签根证书那一格就静默消失——症状是**只在别人机器上**出现的证书错。
    """
    monkeypatch.setenv(ENV_SSL_CERT_FILE, certifi.where())

    with files_import._download_client():
        pass

    assert isinstance(client_spy.kwargs[0]["verify"], ssl.SSLContext)


def test_回环三格_与判定小件里那份不许漂开() -> None:
    """手写的那三格与生产常量必须完全一致——漂开的表现是"豁免挂在一个永远不匹配的键上"。"""
    assert _LOOPBACK_MOUNT_PATTERNS == tuple(
        f"all://{entry}" for entry in LOOPBACK_NO_PROXY_ENTRIES
    )


# ── 2. 挂上之后，哪一发走哪条腿 ─────────────────────────────────────────


def test_回环目标_落默认传输不走代理(
    clean_proxy_env, client_spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """env 里配了代理，打 `127.0.0.1` 也**不许**走它。

    绿：豁免那格是 `None` ⇒ httpx 用默认传输（＝spy 那个 MockTransport，记得到请求）。
    改坏了会怎么红（把豁免去掉）：`http://` 那一格赢 ⇒ 去连代理（那个关着的回环端口）
    ⇒ `ConnectError`，且这里一条请求都收不到。
    """
    monkeypatch.setenv(ENV_HTTP_PROXY_UPPER, "http://127.0.0.1:1")

    assert _get_with_download_client(_CLOSED_LOOPBACK_URL) == "HTTP 200"
    assert [request.url.host for request in client_spy.requests] == ["127.0.0.1"]


def test_非回环目标_交给env代理(
    clean_proxy_env, client_spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """另一半：env 里配了代理，非回环目标该走它（`trust_env=False` 不是把代理整个关掉）。

    绿：`http://` 那一格赢 ⇒ 去连"代理"（那个关着的回环端口）⇒ `ConnectError`，
    且**默认传输一个请求都没收到**。
    改坏了会怎么红（env 代理被丢掉）：那一发落到默认传输上 ⇒ MockTransport 回 200 ⇒ 不抛。
    """
    monkeypatch.setenv(ENV_HTTP_PROXY_UPPER, "http://127.0.0.1:1")

    assert _get_with_download_client(_CLOSED_NEARBY_URL) in {"ConnectError", "ConnectTimeout"}
    assert client_spy.requests == []


def test_只配HTTP_PROXY_https那格也走它(
    clean_proxy_env, client_spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """https 没配 ⇒ 跟着 http 兜。

    改坏了会怎么红（把 https 那格的兜底拆掉）：这一发落到默认传输上 ⇒ MockTransport 回 200。
    """
    monkeypatch.setenv(ENV_HTTP_PROXY_UPPER, "http://127.0.0.1:1")

    assert _get_with_download_client("https://127.0.0.2:9/a.png") in {
        "ConnectError",
        "ConnectTimeout",
    }
    assert client_spy.requests == []


def test_豁免里出现星号_一个代理都不装(
    clean_proxy_env, client_spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`NO_PROXY=*` ⇒ 整份代理信息作废（判定那一层的口径，这里钉"接线没把它吃掉"）。"""
    monkeypatch.setenv(ENV_HTTP_PROXY_UPPER, "http://127.0.0.1:1")
    monkeypatch.setenv(ENV_NO_PROXY_UPPER, NO_PROXY_BYPASS_ALL)

    with files_import._download_client():
        pass

    assert _mounts_of(client_spy.kwargs[0]) == {}


def test_直接模式_一个代理都不看(
    clean_proxy_env, client_spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`STARDUST_NETWORK_PROXY_MODE=direct` ⇒ env 里配了代理也直连。"""
    monkeypatch.setenv(ENV_HTTP_PROXY_UPPER, "http://127.0.0.1:1")
    monkeypatch.setenv(ENV_NETWORK_PROXY_MODE, NETWORK_PROXY_MODE_DIRECT)

    with files_import._download_client():
        pass

    assert _mounts_of(client_spy.kwargs[0]) == {}


# ── 3. 接线：`import_urls` 用的就是这只客户端 ───────────────────────────


def test_import_urls_用的就是这只客户端(
    clean_proxy_env, client_spy, monkeypatch: pytest.MonkeyPatch
) -> None:
    """钉接线本身：`import_urls` 造客户端那一行必须走 `_download_client()`。

    改坏了会怎么红：谁把那一行改回 `httpx.Client(timeout=60.0, follow_redirects=True)`
    （不带这三格），这里当场红。
    """
    monkeypatch.setenv(ENV_HTTP_PROXY_UPPER, "http://127.0.0.1:1")

    body = files_import.import_urls([], "", None)

    assert body == {"ok": True, "imported": []}
    assert len(client_spy.kwargs) == 1
    kwargs = client_spy.kwargs[0]
    assert kwargs["trust_env"] is False
    assert set(_mounts_of(kwargs)) == {
        MOUNT_PATTERN_HTTP,
        MOUNT_PATTERN_HTTPS,
        *_LOOPBACK_MOUNT_PATTERNS,
    }
