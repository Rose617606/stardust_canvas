r"""出网代理判定：只从 env 取代理，回环一律直连。

## 病根（跑出来的真行为差）

`httpx.AsyncClient` 的 `trust_env` 缺省 `True`，而 httpx 取环境代理调的是
`urllib.request.getproxies()`——在 Windows 上那是
`getproxies_environment() or getproxies_registry()`：**env 里没有就去翻注册表**，
且**不豁免回环**。后果是核对到的那一发：打向 `127.0.0.1:1`（一个关着的端口）
**没被拒**，而是被送进注册表里那个代理（本机 `127.0.0.1:10808`）→ 代理回 **502**
→ 引擎把它读成"营业性拒绝"（`submit-rejected`），而真相是"根本没连上"
（`transport-failed`）。**同一条路还会把云端请求悄悄送进别人的代理**——那才是大的那头。

## 判定口径

| 判据 | 本模块的行为 |
|---|---|
| 代理来路 | 只看 env；判定为 env 代理时才装代理，`direct` 模式一个代理都不看 |
| 直连模式 | `STARDUST_NETWORK_PROXY_MODE` 严格等于 `direct` ⇒ 代理全不看（豁免照算） |
| 取值顺序 | 大写名优先，空串继续找小写名；`HTTP_PROXY`／`HTTPS_PROXY` 缺失时才兜 `ALL_PROXY` |
| 值归一 | 去首尾空白 → 没协议补 `http://` → 协议必须在支持集合里 |
| 支持的协议 | `http`／`https`；`socks`／`socks5` 不算（见下面"不覆盖面"） |
| 回环豁免 | `127.0.0.1`／`localhost`／`[::1]` 无条件写死 |
| 豁免合并 | env `NO_PROXY` **并上**回环；切开 → 去空 → `*` 短路 → 按小写去重 → 补回环 |
| 不支持的值 | **写一行警告 ＋ 回退直连**（值里凭据先抹掉） |
| 日志抹凭据 | 用户名换 `REDACTED`，口令清空；只动 netloc，不重排整条 URL |

运行期还有两条 undici `EnvHttpProxyAgent` 的口径会影响结果：https 未配置时
跟随 http 那个 agent（两个都没配 ⇒ 直连）；豁免条目先剥前导 `.`／`*.` 再比，
`*` 永不代理。

★ **两处容易判错的细节**：

1. `ALL_PROXY` 兜底用的是**空值合并**语义，不是逻辑或：`HTTP_PROXY` 存在但为空串时
   **不**兜到 `ALL_PROXY`（空串不是缺失）；两个名字都不存在才兜。
   本模块照旧用这个三态（`_read_env_value` 返回的可能是 `None`，也可能是空串）。
2. `STARDUST_RESOLVED_PROXY` 只读来写警告，**不参与配置**——它是桌面端外壳→网关的
   "我把系统代理解析好了"那条通道。见下面"不覆盖面"。

## 覆盖面（本模块管什么）

- `resolve_proxy_settings(env)`：纯函数，判 `kind`（`direct`／`env-proxy`／`unsupported-proxy`）
  与两条代理腿、一份豁免清单。
- `build_proxy_mounts(settings, verify=…)`：翻成 httpx 的 `mounts`——代理那侧两个前缀
  各一个代理传输（https 那一格按上面 undici 的兜底），豁免那侧每条一个 `None`
  （`None`＝直连）。
- `resolve_tls_verify(env)`：`trust_env=False` **顺手关掉**的那两格 SSL env
  （`SSL_CERT_FILE` → `SSL_CERT_DIR` → certifi）按同样优先级补回来。
- 调用点两处：`src/engines/comfyui_client.py` 的 `_client()`（异步）与
  `src/canvas/files_import.py` 的 `_download_client()`（同步）。

## 不覆盖面（别把"测过的"当成"全部"）

| 不纳入的东西 | 为什么不 |
|---|---|
| **桌面端外壳那一层**：把系统代理解析出来、注入子进程 env（模式缺省为自动；`system`／`auto` 时把 `HTTP_PROXY`／`HTTPS_PROXY` 写进子进程 env 并把回环并进 `no_proxy`，解析结果经 `STARDUST_RESOLVED_PROXY` 交给网关） | 本服务**不是**那个外壳的子进程：没有父进程替我们解析系统代理，也没有那个开关面板。只做网关侧"不再翻注册表"这一半；把外壳层也搬进来，等于凭空造一个"读注册表"的口子，正是本文件要关掉的那个。**用户要的是"proxy 只从 env 来"这条口径。** |
| `STARDUST_RESOLVED_PROXY` 那条警告（含 `PROXY host:port`／`DIRECT` 那套文本语法） | 同上：它是桌面端外壳→网关的通道，我们这侧没有任何进程会写它，搬进来是死代码（真读它反而会把别的进程塞的字符串当成代理）。 |
| `socks:`／`socks5:` 两个协议 | 我们这条链上**没有这条腿**：httpx 走 socks 要 `socksio`（本机未装），装了也不是 undici 那套代理。照旧用"用不了就回退直连"的处置，但**记录为分叉**：env 里塞 socks5 到我们这儿＝警告＋直连，到常见实现那儿＝真走 socks5。 |
| 警告时跳过 `DIRECT` 字面量的那一步 | 在"单趟判定"里是**空操作**：该值在归一那趟就已经被判成合法 http 代理（补上 `http://` 后主机名是 `direct`），永远到不了"不支持"那张名单。结果相同，本模块不重复实现。 |
| URL 的**序列化归一化**（补尾斜杠、主机小写、百分号编码） | 我们只做"认得出协议 ＋ 有主机"这一层；后面 httpx 自己会解析一遍。差异只在**畸形值的接受面**上，正常值下两边的代理地址是同一个。 |
| `NO_PROXY` 里带 `://` 的条目（如 `http://x.test:8080/`） | undici **不认**这种条目：它整串当一个主机名，永远比不中。我们按 httpx 认（`all://` 前缀原样交给 `URLPattern`）。这是个**只放宽**的超集：多认一种写法只会多豁免、不会少豁免——不会把本该代理的目标放过去。 |
| `STARDUST_CONNECT_TIMEOUT_MS`／`UNDICI_TIMEOUT_MS` 那两个超时 | 不是代理那一格；本模块超时取 `comfyui_client.DEFAULT_HTTP_TIMEOUT_SECONDS`。 |
| **其它出网点**：`src/canvas/files_import.py` 的 `_download_client()` 那只同步 `httpx.Client` 同样吃注册表代理 | 已纳入：改吃同一份判定（`trust_env=False` ＋ `mounts`（键与豁免结构取自 `build_proxy_mounts`，只把异步传输换成同步的 `httpx.HTTPTransport`）＋ `verify=resolve_tls_verify()`）；用例在 `tests/canvas/test_files_import_proxy.py`。 |

## 一处**有意加宽**的地方

常见实现只在"一个可用的都没有"时报**一次**警告（取第一条），
一个可用、一个不可用时那个不可用的**被静默丢掉**。我们**每次拒绝都报一行**：
配置项存在却用不上正是本文件要杀的那类静默。代价＝日志条数更多，判定结果一致。
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import ssl
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final
from urllib.parse import urlsplit, urlunsplit

import httpx

from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)

# ── 名字与字面量：一个都不许写在函数体里（工程底线 ①）────────────────────

ENV_HTTP_PROXY_UPPER: Final = "HTTP_PROXY"
ENV_HTTP_PROXY_LOWER: Final = "http_proxy"
ENV_HTTPS_PROXY_UPPER: Final = "HTTPS_PROXY"
ENV_HTTPS_PROXY_LOWER: Final = "https_proxy"
ENV_ALL_PROXY_UPPER: Final = "ALL_PROXY"
ENV_ALL_PROXY_LOWER: Final = "all_proxy"
ENV_NO_PROXY_UPPER: Final = "NO_PROXY"
ENV_NO_PROXY_LOWER: Final = "no_proxy"
ENV_NETWORK_PROXY_MODE: Final = "STARDUST_NETWORK_PROXY_MODE"
ENV_SSL_CERT_FILE: Final = "SSL_CERT_FILE"
ENV_SSL_CERT_DIR: Final = "SSL_CERT_DIR"

#: 模式值只认这一个词，且是**严格相等**（不吃大小写、不吃前后空白）。
NETWORK_PROXY_MODE_DIRECT: Final = "direct"

#: 回环三格，**无条件**在豁免里（第三格带方括号）。
LOOPBACK_NO_PROXY_ENTRIES: Final[tuple[str, ...]] = ("127.0.0.1", "localhost", "[::1]")

#: 本服务的出网链真能走的代理协议。`socks:`／`socks5:` 不在其中，原因见模块
#: docstring 的"不覆盖面"表。
SUPPORTED_PROXY_SCHEMES: Final[frozenset[str]] = frozenset({"http", "https"})

#: 认得、但这条链上没有对应传输的两格（用来把日志措辞与"真不认识"分开）。
_SOCKS_SCHEMES: Final[frozenset[str]] = frozenset({"socks", "socks5"})

#: 豁免里的星号＝"一个都不走代理"（一出场整串就只剩它）。
NO_PROXY_BYPASS_ALL: Final = "*"

_REDACTED: Final = "REDACTED"

MOUNT_PATTERN_HTTP: Final = "http://"
MOUNT_PATTERN_HTTPS: Final = "https://"
_ALL_SCHEMES_PREFIX: Final = "all://"
_ANY_HOST_PREFIX: Final = "*"

_REASON_INVALID_URL: Final = "invalid proxy URL"
_REASON_UNSUPPORTED_PROTOCOL: Final = "unsupported protocol"
_REASON_NO_SOCKS_LEG: Final = "这条链上没有这个协议的腿（httpx 要 socksio）"

#: "值里到底带不带协议"：只认 http 这类 scheme 前缀，大小写不敏感。
_SCHEME_PREFIX = re.compile(r"^[a-z][a-z0-9+.\-]*://", re.IGNORECASE)

#: 逗号与空白都算条目分隔符。
_NO_PROXY_SEPARATOR = re.compile(r"[,\s]+")

#: 抹凭据用：解析成功时只动 netloc 的 userinfo，解析失败时扫整串。
_ANY_USERINFO = re.compile(r"//[^/@\s]*@")
_NETLOC_USERINFO = re.compile(r"^[^@]*@")

#: 前导 `.`／`*.` 剥掉：两种写法都算"本域 ＋ 子域"。
_LEADING_DOT_OR_STAR_DOT = re.compile(r"^\*?\.")


class ProxyKind(StrEnum):
    """判定结果三格：`direct`／`env-proxy`／`unsupported-proxy`。"""

    DIRECT = "direct"
    ENV_PROXY = "env-proxy"
    UNSUPPORTED_PROXY = "unsupported-proxy"


@dataclass(frozen=True)
class ProxySettings:
    """一份判定：走哪儿（`kind`）、两条腿各是谁、谁不走（`no_proxy` 条目）。"""

    kind: ProxyKind
    http_proxy: str | None
    https_proxy: str | None
    no_proxy: tuple[str, ...]


@dataclass(frozen=True)
class _NormalizedProxy:
    """规范化一个代理值的返回值。

    返回值是三态：空值那一格**没有** `value`（上报时据此跳过），
    不支持那一格带着**未改动**的值（警告要把它印出来）。
    """

    ok: bool
    value: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class _EnvValue:
    """一个从 env 里读到的值，连同它**是哪个名字**给的（报警时要能指名）。"""

    name: str
    value: str


def _read_env_value(env: Mapping[str, str], upper: str, lower: str) -> _EnvValue | None:
    """按大写名优先、小写名兜底的顺序读一个 env 值。

    Why 不是简单的 `or`：空串也按假处理 ⇒ 继续往下找；两个都不存在时返回 `None`，
    而小写名那一格可能给回空串——这个三态决定了后面是否兜到 `ALL_PROXY`
    （空串**不**兜，缺失才兜）。
    """
    value = env.get(upper)
    if isinstance(value, str) and value != "":
        return _EnvValue(name=upper, value=value)
    other = env.get(lower)
    if isinstance(other, str):
        return _EnvValue(name=lower, value=other)
    return None


def _normalize_proxy_env_value(raw: str | None) -> _NormalizedProxy:
    """去首尾空白 → 没协议补 `http://` → 校验协议是否在支持集合里。

    ★ 与常见实现**有意不同的一处**：协议集合里少了 `socks:`／`socks5:`
    （原因见模块 docstring），并且把它们单列一个理由，好让日志说清"是我们没这条腿"
    而不是"这个值不是代理"。
    """
    value = trim_text(raw) if isinstance(raw, str) else ""
    if not value:
        # 空值不成代理：不带 value、不带理由。
        return _NormalizedProxy(ok=False)
    with_protocol = value if _SCHEME_PREFIX.match(value) else f"http://{value}"
    parts = urlsplit(with_protocol)
    if not parts.scheme or parts.hostname is None:
        # URL 解析失败（无 scheme／无主机名）＝非法代理。
        return _NormalizedProxy(ok=False, value=value, reason=_REASON_INVALID_URL)
    scheme = parts.scheme.lower()
    if scheme not in SUPPORTED_PROXY_SCHEMES:
        reason = (
            _REASON_NO_SOCKS_LEG
            if scheme in _SOCKS_SCHEMES
            else f"{_REASON_UNSUPPORTED_PROTOCOL} {scheme}:"
        )
        return _NormalizedProxy(ok=False, value=value, reason=reason)
    return _NormalizedProxy(ok=True, value=with_protocol)


def _redact_proxy_credentials(raw: str) -> str:
    """抹掉代理 URL 里的凭据：用户名换 `REDACTED`、口令清空。

    Why 是安全那一格：代理 URL 里带口令是常态，而日志是**落到盘上、进到采集里**的东西。
    先试 URL 解析、失败退一条正则；我们两条都留（解析那条只动 netloc，
    **不重排整条 URL**——重排会把 IPv6 方括号、编码这些细节改掉，日志就失真了）。
    """
    parts = urlsplit(raw)
    if parts.scheme and parts.netloc and "@" in parts.netloc:
        netloc = _NETLOC_USERINFO.sub(f"{_REDACTED}@", parts.netloc)
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    return _ANY_USERINFO.sub(f"//{_REDACTED}@", raw)


def _merge_no_proxy_entries(existing: str | None, required: tuple[str, ...]) -> tuple[str, ...]:
    """切开 → 去空 → `*` 短路 → 按小写去重 → 把必带的补进去。"""
    text = existing if isinstance(existing, str) else ""
    entries = [trim_text(part) for part in _NO_PROXY_SEPARATOR.split(text)]
    entries = [entry for entry in entries if entry]
    if NO_PROXY_BYPASS_ALL in entries:
        return (NO_PROXY_BYPASS_ALL,)
    seen = {entry.lower() for entry in entries}
    for entry in required:
        if entry.lower() not in seen:
            entries.append(entry)
            seen.add(entry.lower())
    return tuple(entries)


def resolve_proxy_settings(env: Mapping[str, str] | None = None) -> ProxySettings:
    """判这一次出网该走哪儿。`env` 不给才读 `os.environ`（测试一律显式喂，免串机器的味）。

    ★ 读的时点＝调用那一刻（调用方是 `src/engines/comfyui_client.py` 的 `_client()`，
    即**第一次真发请求**）。与关掉 `trust_env` 之前**同一个时点**：httpx 也是在客户端
    出生时读一次就跑到底。
    """
    environ: Mapping[str, str] = os.environ if env is None else env
    no_proxy_raw = _read_env_value(environ, ENV_NO_PROXY_UPPER, ENV_NO_PROXY_LOWER)
    no_proxy = _merge_no_proxy_entries(
        no_proxy_raw.value if no_proxy_raw else None, LOOPBACK_NO_PROXY_ENTRIES
    )

    if environ.get(ENV_NETWORK_PROXY_MODE) == NETWORK_PROXY_MODE_DIRECT:
        logger.debug("出网代理：模式 %s ⇒ 直连（该模式下 env 里的代理一概不看）", NETWORK_PROXY_MODE_DIRECT)
        return ProxySettings(
            kind=ProxyKind.DIRECT, http_proxy=None, https_proxy=None, no_proxy=no_proxy
        )

    all_proxy = _read_env_value(environ, ENV_ALL_PROXY_UPPER, ENV_ALL_PROXY_LOWER)
    http_raw = _read_env_value(environ, ENV_HTTP_PROXY_UPPER, ENV_HTTP_PROXY_LOWER) or all_proxy
    https_raw = _read_env_value(environ, ENV_HTTPS_PROXY_UPPER, ENV_HTTPS_PROXY_LOWER) or all_proxy
    http_norm = _normalize_proxy_env_value(http_raw.value if http_raw else None)
    https_norm = _normalize_proxy_env_value(https_raw.value if https_raw else None)

    # 逐条报：每次拒绝都报一行，代价是日志更多；加宽口径见模块 docstring。
    rejected = False
    for slot, source, normalized in (
        (ENV_HTTP_PROXY_UPPER, http_raw, http_norm),
        (ENV_HTTPS_PROXY_UPPER, https_raw, https_norm),
    ):
        if normalized.ok or normalized.value is None:
            continue
        rejected = True
        logger.warning(
            "出网代理：%s 这一格的值（来自 %s）用不了——%s；值 %s；回退直连（fallback: direct）",
            slot,
            source.name if source else slot,
            normalized.reason,
            _redact_proxy_credentials(normalized.value),
        )

    if http_norm.ok or https_norm.ok:
        logger.debug(
            "出网代理：走 env 代理（http=%s https=%s 豁免=%s）",
            _redact_proxy_credentials(http_norm.value) if http_norm.value else None,
            _redact_proxy_credentials(https_norm.value) if https_norm.value else None,
            ",".join(no_proxy),
        )
        return ProxySettings(
            kind=ProxyKind.ENV_PROXY,
            http_proxy=http_norm.value if http_norm.ok else None,
            https_proxy=https_norm.value if https_norm.ok else None,
            no_proxy=no_proxy,
        )

    kind = ProxyKind.UNSUPPORTED_PROXY if rejected else ProxyKind.DIRECT
    return ProxySettings(kind=kind, http_proxy=None, https_proxy=None, no_proxy=no_proxy)


def _mount_pattern_for_no_proxy_entry(entry: str) -> str:
    r"""把一条豁免翻成 httpx 的 `URLPattern` 串——口径与 httpx 自己的 env 代理处理一致，
    前导点按 undici `EnvHttpProxyAgent` 的规则。

    三处有意如此：

    1. 前导 `.`／`*.` 先剥掉——undici 把 `.example.com` 与 `*.example.com`
       都当"本域 ＋ 子域"，httpx 那份不剥（`.example.com` 会被它当"只算子域"）。
    2. IPv6 带方括号的写法（本文件的 `LOOPBACK_NO_PROXY_ENTRIES` 里正是 `[::1]`）
       我们认，httpx 那份只认裸 `::1`（`ipaddress.IPv6Address("[::1]")` 抛，于是它
       把 `[::1]` 当域名后缀拼成 `all://*[::1]`，对不上真回环）。
    3. 带 `://` 的条目按 httpx 认（undici 不认 URL 形式的条目）——这是个**只放宽**的
       超集：多认一种写法只会多豁免、不会少豁免。差异见模块 docstring。
    """
    if "://" in entry:
        return entry
    host_entry = _LEADING_DOT_OR_STAR_DOT.sub("", entry)
    bare = (
        host_entry[1:-1]
        if host_entry.startswith("[") and host_entry.endswith("]")
        else host_entry
    )
    try:
        address = ipaddress.ip_address(bare.split("/")[0])
    except ValueError:
        address = None
    if isinstance(address, ipaddress.IPv4Address):
        return f"{_ALL_SCHEMES_PREFIX}{host_entry}"
    if isinstance(address, ipaddress.IPv6Address):
        return f"{_ALL_SCHEMES_PREFIX}[{bare}]"
    if host_entry.lower() == "localhost":
        return f"{_ALL_SCHEMES_PREFIX}{host_entry}"
    return f"{_ALL_SCHEMES_PREFIX}{_ANY_HOST_PREFIX}{host_entry}"


def build_proxy_mounts(
    settings: ProxySettings, *, verify: ssl.SSLContext | bool = True
) -> dict[str, httpx.AsyncHTTPTransport | None]:
    """把判定翻成 httpx 的 `mounts`（键是 pattern，值是传输或 `None`＝直连）。

    Why 只能走 `mounts` 这条缝：httpx 的 `proxy=` 只收一个地址（不再收字典），
    而我们要的是"两条腿各一个代理 ＋ 一堆豁免"；`mounts` 是唯一能同时表达这两件事的入口。
    **不要**传 `transport=`：那是调用方注入传输层的口子，
    引擎那条既有约束（`tests/engines/test_comfyui_client.py` 的惰性建 spy）正靠它。

    ★ https 那一格的兜底按运行期语义，而不是只看配置：undici 的
    `EnvHttpProxyAgent` 在 `HTTPS_PROXY` 为空时把 https 目标交给 http 那个 agent
    ⇒ **只配了 `HTTP_PROXY` 时，https 目标也走它**。两个都没配时两个 agent 都是"直连"，
    与"一个都不装"相同（所以下面空 dict 直接返回）。
    """
    if settings.kind is not ProxyKind.ENV_PROXY or NO_PROXY_BYPASS_ALL in settings.no_proxy:
        # 直连／没有可用代理：一条代理也不要；`*`：整份代理信息作废（见 `NO_PROXY_BYPASS_ALL`）。
        return {}
    mounts: dict[str, httpx.AsyncHTTPTransport | None] = {}
    for pattern, proxy_url in (
        (MOUNT_PATTERN_HTTP, settings.http_proxy),
        (MOUNT_PATTERN_HTTPS, settings.https_proxy or settings.http_proxy),
    ):
        if proxy_url:
            # `verify` 显式带下去：代理那一跳也要用同一套信任链，
            # 否则"直连验了证书、走代理没验"这种东西会静默地存在。
            mounts[pattern] = httpx.AsyncHTTPTransport(proxy=proxy_url, verify=verify)
    for entry in settings.no_proxy:
        mounts[_mount_pattern_for_no_proxy_entry(entry)] = None
    return mounts


def resolve_tls_verify(env: Mapping[str, str] | None = None) -> ssl.SSLContext | bool:
    """`trust_env=False` **顺手关掉**的那两格 SSL env 补回来。

    Why 非补不可：`trust_env` 只有两个作用面——代理（我们要关的那条）与
    `SSL_CERT_FILE`／`SSL_CERT_DIR`（这两格）。不管第二格，就是"顺手把企业自签根证书
    也掐了"，而它的症状是**只在别人机器上**出现的证书错。

    没设那两格时返回 `True`：那时 httpx 的默认分支本来就是 certifi，
    与关掉之前一致——**不**在这里提前把上下文建出来
    （那种开销正是 `_client()` 惰性建要躲的，见它的 docstring）。
    """
    environ: Mapping[str, str] = os.environ if env is None else env
    cert_file = environ.get(ENV_SSL_CERT_FILE)
    if isinstance(cert_file, str) and cert_file:
        return ssl.create_default_context(cafile=cert_file)
    cert_dir = environ.get(ENV_SSL_CERT_DIR)
    if isinstance(cert_dir, str) and cert_dir:
        return ssl.create_default_context(capath=cert_dir)
    return True
