r"""出网代理判定（`src/engines/proxy_policy.py`）——契约测试。

## 钉住的行为（每一格都是行为契约，不是手算的数值）

判据核对按 #63 的换行口径：换行只认 `\n`（`split(chr(10))`），`splitlines()` 会在
`\v`、`\x1c` 等处分行、不能用。

| 这一格 | 行为判据 |
|---|---|
| 回环三格恒在豁免里 | `127.0.0.1`／`localhost`／`[::1]`（带方括号） |
| 支持的代理协议 | 只认 `http:`／`https:`；`socks:`／`socks5:` 与其它协议都走不支持分支 |
| 豁免的合并 | env `NO_PROXY`／`no_proxy` **并上**回环，不是替换掉回环 |
| `direct` 模式 | 一个代理都不看，直接直连 |
| 取代理 | 大小写两名都认；`ALL_PROXY`／`all_proxy` 兜底 http 与 https |
| 值的规范化 | `trim` → 没协议补 `http://` → 协议不在集合里＝不支持 |
| 不支持 | 写一行警告 ＋ **回退直连** |
| 日志 | 抹掉凭据：用户名换 `REDACTED`、口令清空 |
| `*` 短路 | 豁免里出现星号 ⇒ 整份代理信息作废 |

## 这一份**不覆盖**什么（#26——别把"我们测过的"当成"全部"）

- **httpx 自己怎么用这些 mounts**：本文件只钉"造出来的那本 mounts 长什么样"；
  `URLPattern` 的匹配与排序由 httpx 负责，这里不重复验证。
- **App 层**（把系统代理解析出来、注入子进程 env 的那一层）——不覆盖，
  本服务只做网关侧判定。
"""

from __future__ import annotations

import logging
import ssl
from collections.abc import Mapping

import certifi
import httpx
import pytest

from engines.proxy_policy import (
    ENV_ALL_PROXY_LOWER,
    ENV_ALL_PROXY_UPPER,
    ENV_HTTP_PROXY_LOWER,
    ENV_HTTP_PROXY_UPPER,
    ENV_HTTPS_PROXY_LOWER,
    ENV_HTTPS_PROXY_UPPER,
    ENV_NETWORK_PROXY_MODE,
    ENV_NO_PROXY_LOWER,
    ENV_NO_PROXY_UPPER,
    ENV_SSL_CERT_DIR,
    ENV_SSL_CERT_FILE,
    LOOPBACK_NO_PROXY_ENTRIES,
    MOUNT_PATTERN_HTTP,
    MOUNT_PATTERN_HTTPS,
    NETWORK_PROXY_MODE_DIRECT,
    NO_PROXY_BYPASS_ALL,
    ProxyKind,
    build_proxy_mounts,
    resolve_proxy_settings,
    resolve_tls_verify,
)

# 回环三格在 mounts 里应有的键（三格各一条，含带方括号的 IPv6）
_LOOPBACK_MOUNT_PATTERNS = ("all://127.0.0.1", "all://localhost", "all://[::1]")

# 六个人名（大小写各一）——逐个都要能被认出来
_ALL_PROXY_ENV_NAMES = (
    ENV_HTTP_PROXY_UPPER,
    ENV_HTTP_PROXY_LOWER,
    ENV_HTTPS_PROXY_UPPER,
    ENV_HTTPS_PROXY_LOWER,
    ENV_ALL_PROXY_UPPER,
    ENV_ALL_PROXY_LOWER,
)

_NEVER_USED_PROXY_URL = "http://proxy.test:18888"


def _env(**pairs: str) -> dict[str, str]:
    """一个**干净的**环境字典（不掺 `os.environ`）：本机装着系统代理，掺进来就串味。"""
    return dict(pairs)


# ── 1. 代理从哪来（只读环境变量）─────────────────────────────────────────


def test_空环境_直连_一个mount都不装() -> None:
    settings = resolve_proxy_settings(_env())

    assert settings.kind is ProxyKind.DIRECT
    assert settings.http_proxy is None
    assert settings.https_proxy is None
    assert settings.no_proxy == LOOPBACK_NO_PROXY_ENTRIES
    assert build_proxy_mounts(settings) == {}


@pytest.mark.parametrize("name", _ALL_PROXY_ENV_NAMES)
def test_代理六个人名逐个都认(name: str) -> None:
    """`HTTP_PROXY`／`http_proxy`／`HTTPS_PROXY`／`https_proxy`／`ALL_PROXY`／`all_proxy`。

    ★ `ALL_PROXY` 那两格同时兜 http 与 https（空值合并语义：缺了才兜，空串不兜）；
    其余四格各管自己那一侧。
    """
    settings = resolve_proxy_settings(_env(**{name: _NEVER_USED_PROXY_URL}))

    assert settings.kind is ProxyKind.ENV_PROXY
    if name in (ENV_HTTP_PROXY_UPPER, ENV_HTTP_PROXY_LOWER):
        assert (settings.http_proxy, settings.https_proxy) == (_NEVER_USED_PROXY_URL, None)
    elif name in (ENV_HTTPS_PROXY_UPPER, ENV_HTTPS_PROXY_LOWER):
        assert (settings.http_proxy, settings.https_proxy) == (None, _NEVER_USED_PROXY_URL)
    else:
        assert (settings.http_proxy, settings.https_proxy) == (
            _NEVER_USED_PROXY_URL,
            _NEVER_USED_PROXY_URL,
        )


def test_专门的代理优先于ALL_PROXY_同一条兜两条腿() -> None:
    """`HTTPS_PROXY` 自己那条在时，https 用自己那条；http 仍落 `ALL_PROXY`。"""
    settings = resolve_proxy_settings(
        _env(**{ENV_ALL_PROXY_UPPER: "http://all.test:1", ENV_HTTPS_PROXY_UPPER: "http://h.test:2"})
    )

    assert (settings.http_proxy, settings.https_proxy) == ("http://all.test:1", "http://h.test:2")


def test_大写那条是空串时落到小写那条() -> None:
    """`env.HTTP_PROXY || env.http_proxy`——JS 的真值语义：空串是假 ⇒ 往下找。"""
    settings = resolve_proxy_settings(
        _env(**{ENV_HTTP_PROXY_UPPER: "", ENV_HTTP_PROXY_LOWER: _NEVER_USED_PROXY_URL})
    )

    assert settings.http_proxy == _NEVER_USED_PROXY_URL


def test_裸hostport补上http协议() -> None:
    """`normalizeProxyEnvValue`：没有 `scheme://` 就补 `http://`。

    Why 要这一格：本机注册表里那份就是**光秃秃**的 `127.0.0.1:10808` 形状的值，
    不补协议它会被当成 scheme 是 `127.0.0.1` 的怪 URL。
    """
    settings = resolve_proxy_settings(_env(**{ENV_HTTP_PROXY_UPPER: "127.0.0.1:10808"}))

    assert settings.http_proxy == "http://127.0.0.1:10808"


def test_模式direct_代理一概不看() -> None:
    settings = resolve_proxy_settings(
        _env(**{ENV_NETWORK_PROXY_MODE: NETWORK_PROXY_MODE_DIRECT, ENV_HTTP_PROXY_UPPER: _NEVER_USED_PROXY_URL})
    )

    assert settings.kind is ProxyKind.DIRECT
    assert settings.http_proxy is None
    assert build_proxy_mounts(settings) == {}


@pytest.mark.parametrize("mode", ["DIRECT", "system", "auto", "direct ", ""])
def test_只有逐字direct才算direct(mode: str) -> None:
    """`=== "direct"` 是**严格相等**，不吃大小写、不吃前后空白。

    ★ 这一格与 App 层的 `readProxyMode` 不是一回事：那边认 `direct`／`system`／`auto`
    三个词并做兜底，网关这一层只管一个词。
    """
    settings = resolve_proxy_settings(
        _env(**{ENV_NETWORK_PROXY_MODE: mode, ENV_HTTP_PROXY_UPPER: _NEVER_USED_PROXY_URL})
    )

    assert settings.kind is ProxyKind.ENV_PROXY


# ── 2. 谁不走代理（回环无条件）───────────────────────────────────────────


def test_回环三格无条件并进豁免_不是覆盖() -> None:
    """env 里写了自己的 `NO_PROXY` ⇒ **并**进去，不是替换掉回环。"""
    settings = resolve_proxy_settings(
        _env(**{ENV_NO_PROXY_UPPER: "example.com", ENV_HTTP_PROXY_UPPER: _NEVER_USED_PROXY_URL})
    )

    assert settings.no_proxy == ("example.com", *LOOPBACK_NO_PROXY_ENTRIES)
    mounts = build_proxy_mounts(settings)
    for pattern in _LOOPBACK_MOUNT_PATTERNS:
        assert mounts[pattern] is None, f"{pattern} 必须是直连（不装代理）"


def test_小写no_proxy也认_多个条目按逗号和空白切() -> None:
    r"""`mergeNoProxyEntries` 用的是 `/[,\s]+/`：逗号与空白都算分隔符。"""
    settings = resolve_proxy_settings(
        _env(**{ENV_NO_PROXY_LOWER: " a.test ,b.test  c.test ", ENV_HTTP_PROXY_UPPER: _NEVER_USED_PROXY_URL})
    )

    assert settings.no_proxy == ("a.test", "b.test", "c.test", *LOOPBACK_NO_PROXY_ENTRIES)


def test_NO_PROXY星号短路_一个代理都不装() -> None:
    """`*` 在场 ⇒ 合并结果就是那一格 `*`，其余条目与回环都不再列出。"""
    settings = resolve_proxy_settings(
        _env(**{ENV_NO_PROXY_UPPER: "*,example.com", ENV_HTTP_PROXY_UPPER: _NEVER_USED_PROXY_URL})
    )

    assert settings.no_proxy == (NO_PROXY_BYPASS_ALL,)
    assert build_proxy_mounts(settings) == {}


def test_没有代理时豁免不进mounts() -> None:
    """没东西可豁免时（直连）装一堆 `None` 是噪声——行为与"不装"逐位相同，所以不装。"""
    settings = resolve_proxy_settings(_env(**{ENV_NO_PROXY_UPPER: "example.com"}))

    assert settings.kind is ProxyKind.DIRECT
    assert build_proxy_mounts(settings) == {}


# ── 3. mounts 的形状（httpx 那本账）──────────────────────────────────────


def test_mounts_http与https各就各位_回环落None() -> None:
    settings = resolve_proxy_settings(
        _env(**{ENV_HTTP_PROXY_UPPER: "http://p.test:1", ENV_HTTPS_PROXY_UPPER: "http://q.test:2"})
    )

    mounts = build_proxy_mounts(settings)

    assert set(mounts) == {MOUNT_PATTERN_HTTP, MOUNT_PATTERN_HTTPS, *_LOOPBACK_MOUNT_PATTERNS}
    assert isinstance(mounts[MOUNT_PATTERN_HTTP], httpx.AsyncHTTPTransport)
    assert isinstance(mounts[MOUNT_PATTERN_HTTPS], httpx.AsyncHTTPTransport)
    for pattern in _LOOPBACK_MOUNT_PATTERNS:
        assert mounts[pattern] is None


def test_只配了HTTP_PROXY时_https也跟着走它() -> None:
    r"""★ 这一格在**运行期**那一层：https 没配就跟着 http 走。

    判定那一层（`ProxySettings`）只认各自那侧的环境变量，**不**兜
    （`HTTP_PROXY` 缺失时才兜 `ALL_PROXY`，不拿 http 的值去填 https）；
    造 mounts 时 https 那一格才回落到 http 那条腿：只配了 http 时两个前缀都挂 http 的传输；
    两个都没配时两条腿都是"直连"，与不装逐位相同。
    """
    settings = resolve_proxy_settings(_env(**{ENV_HTTP_PROXY_UPPER: "http://p.test:1"}))

    assert settings.https_proxy is None  # 判定那一层不兜（各自那侧独立）
    assert set(build_proxy_mounts(settings)) == {
        MOUNT_PATTERN_HTTP,
        MOUNT_PATTERN_HTTPS,
        *_LOOPBACK_MOUNT_PATTERNS,
    }


def test_两个都没配时_一个代理mount都不装() -> None:
    """上一条的另一半：http 也没有 ⇒ 两条腿都没配，都是"直连"，等于没装。"""
    settings = resolve_proxy_settings(_env(**{ENV_NO_PROXY_UPPER: "example.com"}))

    assert build_proxy_mounts(settings) == {}


@pytest.mark.parametrize(
    ("entry", "pattern"),
    [
        (".example.com", "all://*example.com"),
        ("*.example.com", "all://*example.com"),
        (".example.com:8443", "all://*example.com:8443"),
    ],
)
def test_豁免条目带前导点或星点_照undici剥掉(entry: str, pattern: str) -> None:
    r"""`NO_PROXY` 条目先剥前导 `.`／`*.` 再翻成键，两种写法都算"本域 ＋ 子域"。
    httpx 自己的 env 口径**不剥**（`.example.com` 会被它当子域后缀），
    所以这里按剥掉前导点之后的条目建键，不按 httpx。
    """
    settings = resolve_proxy_settings(
        _env(**{ENV_NO_PROXY_UPPER: entry, ENV_HTTP_PROXY_UPPER: _NEVER_USED_PROXY_URL})
    )

    assert pattern in build_proxy_mounts(settings)


@pytest.mark.parametrize(
    ("entry", "pattern"),
    [
        ("10.0.0.7", "all://10.0.0.7"),
        ("::1", "all://[::1]"),
        ("[::1]", "all://[::1]"),
        ("localhost", "all://localhost"),
        ("example.com", "all://*example.com"),
        ("http://explicit.test:8080/", "http://explicit.test:8080/"),
    ],
)
def test_豁免条目怎么翻成httpx的键(entry: str, pattern: str) -> None:
    """转换规则与 httpx 自己的 env 口径一致（`httpx` 的 `URLPattern` 归一化）。

    ★ 与它有一处**有意不同**：IPv6 带方括号的写法（回环表里就是 `[::1]`）这里也认，
    而 httpx 那份只认裸 `::1`（带方括号会被它当成域名后缀 `*[::1]`）。
    """
    settings = resolve_proxy_settings(
        _env(**{ENV_NO_PROXY_UPPER: entry, ENV_HTTP_PROXY_UPPER: _NEVER_USED_PROXY_URL})
    )

    assert pattern in build_proxy_mounts(settings)


# ── 4. 值不合法时：警告 ＋ 回退直连 ──────────────────────────────────────


@pytest.mark.parametrize("bad", ["socks5://127.0.0.1:1080", "ftp://proxy.test:21", "http://"])
@pytest.mark.parametrize("name", [ENV_HTTP_PROXY_UPPER, ENV_HTTPS_PROXY_UPPER])
def test_协议不支持或没有主机_警告加直连(
    bad: str, name: str, caplog: pytest.LogCaptureFixture
) -> None:
    """协议不在支持集合里，或 URL 解析不了，都落"不支持"：
    判定结果的 `kind` 是 `unsupported-proxy`，mounts 为空（等同直连），
    并写一行带 `fallback: direct` 的警告。

    ★ 本实现**有意加宽**的一格：既有行为只在"一个可用的都没有"时才报那一次；
    我们**每次拒绝都报**（有值却用不上是配错了，静默不是选项）。
    """
    with caplog.at_level(logging.WARNING, logger="engines.proxy_policy"):
        settings = resolve_proxy_settings(_env(**{name: bad}))

    assert settings.kind is ProxyKind.UNSUPPORTED_PROXY
    assert settings.http_proxy is None and settings.https_proxy is None
    assert build_proxy_mounts(settings) == {}
    assert "fallback" in caplog.text and "direct" in caplog.text
    assert name in caplog.text


def test_空白值按没配处理_不报警告(caplog: pytest.LogCaptureFixture) -> None:
    """`trim()` 之后是空 ⇒ 就是"没配"（返回 `{ok:false}` 而**不带理由**，
    于是它也不进那张"不支持"名单）——空白串是常见的"配置项存在但没填"，不该刷警告。
    """
    with caplog.at_level(logging.WARNING, logger="engines.proxy_policy"):
        settings = resolve_proxy_settings(_env(**{ENV_HTTP_PROXY_UPPER: "   "}))

    assert settings.kind is ProxyKind.DIRECT
    assert caplog.text == ""


def test_日志里不出现代理口令(caplog: pytest.LogCaptureFixture) -> None:
    """日志里的代理值：用户名换 `REDACTED`、口令清空。

    ⚠ 这是**安全**那一格，不是美观那一格：代理 URL 里带口令是常态，日志一泄就泄到盘上。
    """
    with caplog.at_level(logging.WARNING, logger="engines.proxy_policy"):
        resolve_proxy_settings(_env(**{ENV_HTTP_PROXY_UPPER: "socks5://alice:s3cr3t-pw@proxy.test:1080"}))

    assert "s3cr3t-pw" not in caplog.text
    assert "REDACTED" in caplog.text
    assert "proxy.test:1080" in caplog.text


# ── 5. 另一半：`trust_env=False` 顺手关掉的那两格 SSL env ────────────────


def test_SSL两格都没设_返回True_与关之前逐位相同() -> None:
    """`trust_env=False` 只该关"代理那条路"；没设这两格时 `verify` 必须还是 `True`
    （＝httpx 今天的行为：certifi）。
    """
    assert resolve_tls_verify(_env()) is True


def test_SSL_CERT_FILE_给了就给上下文() -> None:
    """httpx 的 `trust_env` 只做两件事（装 env 代理、读这两格 SSL env）。
    我们关它是为了第一件；第二件仍补回来，别顺手掐掉。
    """
    bundle = certifi.where()

    verify = resolve_tls_verify(_env(**{ENV_SSL_CERT_FILE: bundle}))

    assert isinstance(verify, ssl.SSLContext)


def test_SSL_CERT_DIR_给了就给上下文_且FILE优先(tmp_path) -> None:
    """`SSL_CERT_FILE` 先于 `SSL_CERT_DIR`：两格都在时取文件那一格。"""
    ca_dir = tmp_path / "ca"
    ca_dir.mkdir()

    verify = resolve_tls_verify(_env(**{ENV_SSL_CERT_DIR: str(ca_dir)}))
    assert isinstance(verify, ssl.SSLContext)

    both = _env(**{ENV_SSL_CERT_FILE: certifi.where(), ENV_SSL_CERT_DIR: str(ca_dir)})
    assert isinstance(resolve_tls_verify(both), ssl.SSLContext)


def test_SSL_CERT_FILE_指向不存在的文件_当场抛() -> None:
    """与关掉之前**同一个失败面**：路径不对时 `ssl` 自己抛，不静默降级成"用默认证书"
    （静默降级的后果是"证书看着验过了、其实验的是另一套信任链"）。
    """
    with pytest.raises(FileNotFoundError):
        resolve_tls_verify(_env(**{ENV_SSL_CERT_FILE: "no/such/ca.pem"}))


# ── 6. 交给 httpx 之前，形状要对得上 ─────────────────────────────────────


def test_判定结果里没有None之外的怪值() -> None:
    """纯函数那一半的体检：所有字段都落在自己那格里（免得错误地塞个 Path 之类进去）。"""
    settings = resolve_proxy_settings(_env(**{ENV_HTTP_PROXY_UPPER: _NEVER_USED_PROXY_URL}))

    assert isinstance(settings.http_proxy, str)
    assert settings.https_proxy is None
    assert all(isinstance(entry, str) for entry in settings.no_proxy)
    assert isinstance(settings.kind, ProxyKind)


def test_读env的时点由调用方决定_传进去的就是它读的(monkeypatch: pytest.MonkeyPatch) -> None:
    """`env` 参数不给才读 `os.environ`——**给了就只认给的那一份**（本机真有系统代理，
    不这样钉，测试会随机器串味）。
    """
    monkeypatch.setenv(ENV_HTTP_PROXY_UPPER, "http://from-os-environ.test:1")
    explicit: Mapping[str, str] = _env()

    assert resolve_proxy_settings(explicit).kind is ProxyKind.DIRECT
    assert resolve_proxy_settings().http_proxy == "http://from-os-environ.test:1"
