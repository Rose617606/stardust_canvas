"""运行期配置：画布基址、会话头、超时。

## Why 环境变量而不是配置文件

MCP 服务器由客户端 agent 按 stdio 拉起，工作目录、用户、进程树都归客户端管
——配置文件是"在哪"的问题，环境变量是"谁拉的谁知道"的答案。

## 四个变量

| 变量 | 缺省 | 说明 |
|---|---|---|
| `STARDUST_CANVAS_BASE_URL` | `http://127.0.0.1:8001` | 画布网关基址。8001 是本仓既成事实（`server/entry.py::DEFAULT_PORT`，前端默认网关与 vite 代理都指它） |
| `STARDUST_CANVAS_SESSION_ID` | 无 | `canvas_group_recent_outputs` 的 `x-session-id` 头。**没有就不发这个头**——路由对缺头的处置见 `recent_outputs.py` 模块头那张表，不是错误 |
| `STARDUST_CANVAS_TIMEOUT_SECONDS` | 30 | 单请求总超时。写路由要落盘、分组要算布局，30s 对"本机网关"是宽裕值；超时可调而不是写死 |
| `STARDUST_CANVAS_TRUST_ENV` | `0` | 认不认**系统代理**（httpx 的 `trust_env`）。见下面那一段——**缺省不认** |

`STARDUST_` 前缀照本仓既有环境变量（`STARDUST_WEB_DIST_DIR` / `STARDUST_WORKSPACE_INSTANCE_ID`）。

## 为什么缺省 `trust_env=0`（**本机核对，不是推的**）

httpx 的 `trust_env` 缺省是 `True`：它经 `urllib.request.getproxies()` 读**系统代理**，
在 Windows 上就是注册表里那份 Internet Settings。本机核对：

```
getproxies() -> {'http': 'http://127.0.0.1:10808', 'https': ...}   # 一个本地代理客户端

trust_env=True  127.0.0.1:8001 -> 200  （响应头带 proxy-connection: keep-alive ⇒ 走了代理）
trust_env=True  127.0.0.1:9    -> 503 （代理编的，不是"连不上"）
trust_env=False 127.0.0.1:8001 -> 200  （无 proxy-connection ⇒ 直连）
trust_env=False 127.0.0.1:9    -> ConnectError WinError 10061（真正的"连不上"）
```

三件事因此成立，一件都不可接受：

1. **画布流量（含正文）会绕道第三方的代理进程**——那是个与本项目无关的网络工具；
2. 代理一旦不在或改了规则，**本机网关明明活着也连不上**，而错误文案会指向代理（排障跑偏）；
3. "连不上"会被代理编成 `503`，与"网关自己回了 503"分不开（同族坑：本仓
   `fetch代理env坑` 记过代理/直连混用的两次翻车）。

⇒ 面向**本机**网关的客户端不该认系统代理，缺省直连。真要经过代理（基址指向远端、
或本机确实在代理后面）时显式 `STARDUST_CANVAS_TRUST_ENV=1`。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Final

from mcp_server.text_norm import ascii_trim

# 画布网关基址（`server/entry.py::DEFAULT_HOST` + `DEFAULT_PORT`）。
CANVAS_BASE_URL_ENV: Final = "STARDUST_CANVAS_BASE_URL"
DEFAULT_CANVAS_BASE_URL: Final = "http://127.0.0.1:8001"

# 会话 id：`canvas_group_recent_outputs` 从**请求头**取它（本仓
# `routers/small_routes.py` 的 `SESSION_ID_HEADER` 是同一个头名）。
CANVAS_SESSION_ID_ENV: Final = "STARDUST_CANVAS_SESSION_ID"
SESSION_ID_HEADER: Final = "x-session-id"

# 单请求总超时（秒）。
CANVAS_TIMEOUT_ENV: Final = "STARDUST_CANVAS_TIMEOUT_SECONDS"
DEFAULT_TIMEOUT_SECONDS: Final = 30.0

# 认不认系统代理（httpx 的 `trust_env`）。**缺省不认**，理由见模块 docstring。
CANVAS_TRUST_ENV_ENV: Final = "STARDUST_CANVAS_TRUST_ENV"
DEFAULT_TRUST_ENV: Final = False

# 环境变量里"是"的那些写法（都小写比对；不认识的值报错，见 `_read_trust_env`）。
TRUTHY_TEXT_VALUES: Final = frozenset({"1", "true", "yes", "on"})
FALSY_TEXT_VALUES: Final = frozenset({"0", "false", "no", "off"})

# 画布网关在**本机**，连接几乎瞬时；连接超时给短一点，好让"服务器没起"这件事
# 立刻以一条可读错误回到 agent 面前，而不是陪着读超时一起等 30 秒。
DEFAULT_CONNECT_TIMEOUT_SECONDS: Final = 5.0


def _read_timeout() -> float:
    """读 `STARDUST_CANVAS_TIMEOUT_SECONDS`。

    Why 非法值 **报错而不是回落缺省**：一个拼错的超时值（`30s`）静默变成 30 秒，
    调用方以为配上了、其实没配上——这是"静默失败"（工程规范第 7 条）。启动期喊出来，
    让客户端看见。
    """
    raw = os.environ.get(CANVAS_TIMEOUT_ENV)
    # 环境变量是**我们自己的**输入（没有要对应的外部语义），所以按 ASCII 空白去两端
    # （`ascii_trim`），不套用更宽泛的空白集——理由见 `mcp_server.text_norm` 模块 docstring。
    if raw is None or ascii_trim(raw) == "":
        return DEFAULT_TIMEOUT_SECONDS
    try:
        value = float(raw)
    except ValueError as error:
        raise ValueError(f"{CANVAS_TIMEOUT_ENV} 不是数字：{raw!r}") from error
    if value <= 0:
        raise ValueError(f"{CANVAS_TIMEOUT_ENV} 必须为正数，实读 {value!r}")
    return value


def _read_trust_env() -> bool:
    """读 `STARDUST_CANVAS_TRUST_ENV`（缺省 `False`）。

    Why 不认识的值**报错而不是当假**：`STARDUST_CANVAS_TRUST_ENV=flase` 静默当成"不认",
    调用方以为配上了、其实没配上（与 `_read_timeout` 同一条口径）。写错名字是排障黑名单，
    不值当为它省一次启动期报错。
    """
    raw = os.environ.get(CANVAS_TRUST_ENV_ENV)
    if raw is None or ascii_trim(raw) == "":
        return DEFAULT_TRUST_ENV
    lowered = ascii_trim(raw).lower()
    if lowered in TRUTHY_TEXT_VALUES:
        return True
    if lowered in FALSY_TEXT_VALUES:
        return False
    raise ValueError(
        f"{CANVAS_TRUST_ENV_ENV} 只认 {sorted(TRUTHY_TEXT_VALUES | FALSY_TEXT_VALUES)}，实读 {raw!r}"
    )


@dataclass(frozen=True)
class CanvasServerConfig:
    """连画布网关要的四样（基址 / 会话 id / 超时 / 认不认系统代理）。"""

    base_url: str = DEFAULT_CANVAS_BASE_URL
    session_id: str | None = None
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    trust_env: bool = DEFAULT_TRUST_ENV

    @classmethod
    def from_env(cls) -> "CanvasServerConfig":
        """从环境变量读一份（缺省见模块 docstring 那张表）。"""
        base_url = ascii_trim(os.environ.get(CANVAS_BASE_URL_ENV, ""))
        session_id = ascii_trim(os.environ.get(CANVAS_SESSION_ID_ENV, ""))
        return cls(
            base_url=base_url or DEFAULT_CANVAS_BASE_URL,
            # 空串与"没配"同义（`x-session-id: ""` 与没有这个头对路由是两回事，
            # 而 `""` 只会让分组退化到"这条会话从没产出过"——不是调用方要的）。
            session_id=session_id or None,
            timeout_seconds=_read_timeout(),
            trust_env=_read_trust_env(),
        )


__all__ = [
    "CANVAS_BASE_URL_ENV",
    "CANVAS_SESSION_ID_ENV",
    "CANVAS_TIMEOUT_ENV",
    "CANVAS_TRUST_ENV_ENV",
    "CanvasServerConfig",
    "DEFAULT_CANVAS_BASE_URL",
    "DEFAULT_CONNECT_TIMEOUT_SECONDS",
    "DEFAULT_TIMEOUT_SECONDS",
    "DEFAULT_TRUST_ENV",
    "FALSY_TEXT_VALUES",
    "SESSION_ID_HEADER",
    "TRUTHY_TEXT_VALUES",
]
