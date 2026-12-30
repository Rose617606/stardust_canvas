r"""`client.py` 的**整张**路径常量表 ↔ 真路由表（补测 #2，`test_client_and_errors` 那条的替身）。

## 为什么另起一个文件，而不是"扩写"原来那条

原来那条叫 `test_client_and_errors.py::test_路径常量与真路由一致`，读名字像是"整张
工具-路由表对账"，**实际只请求了 `group_recent_outputs` 一条**，再加一句"某个常量在
注册表里"。这正是 #1 漏网的结构原因：`EMBED_AUDIO_PATH` 改成 `/embed-audio-x` 时，
工具侧（假 client）与路由侧各自绿，而这条"对账"根本没走到它。

本次补测的**硬性要求**是"收工只许有新增测试文件、不许改已跟踪文件"，所以**没有原地改**
那条（它仍**保持**留在 `test_client_and_errors.py` 里），而是把真正的对账搬到这里：
覆盖更全、名字不再撒谎。两条用例并存不冲突——本文件的判据严格覆盖前者的。

## 判据（三层，缺一层都会漏）

1. **枚举**：`client.py` 里全部 `*_PATH`（单值）与 `*_PATHS`（映射的每个值）
   ——新加的路由常量**自动**进这张表，不需要有人记得补用例；
2. **逐个探真路由**：每个常量发一次**真 HTTP 请求**（真 `create_app`、真路由表），
   断言**不是 404**（405 ＋ `Allow` 头 = 该路径在真路由表里；404 = 没有这条路由）；
3. **白名单必须显式**：确实不是路由的常量要**列进** `NON_ROUTE_PATH_CONSTANTS` 里并
   写理由；白名单里的名字必须**真存在**（防陈旧条目把一条早已改名的常量"永久豁免"）。

## 覆盖边界（写清楚，别夸大）

- 本测试对的是**路径**。HTTP 方法对不对（client 用 POST、路由注册成 GET）**不在**本测试
  的判据里——要把方法也钉住就得解析 client 源码里每个 `_request(...)` 的实参，
  而那层解析比它要防的事故更脆。方法面目前由各工具自己的用例覆盖（打错方法同样是
  404/405 落在回执里）。
- 没有"抽样"：79 个常量一个不落（`*_PATHS` 的每个值也各算一条）。唯一的展开是
  `DEPENDENCY_LINEAGE_PATH`——它的 `{direction}` 在 FastAPI 里是**三条独立路由**，
  三条各探一次（见 `PATH_CONSTANT_EXPANSIONS`）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

import httpx

#: 路由里的路径参数（`{asset_id}` 这种）统一换成一个探针段。**只换一段、不换多段**：
#: 本仓的路径参数都是单段（没有 `{x:path}` 转换器），换出来的仍是一条合法路径。
_PATH_PARAMETER = re.compile(r"\{[^}]+\}")
_PROBE_SEGMENT = "probe-id"

#: **不是路由**的路径常量（显式白名单；每条必须带理由）。
#:
#: 目前**为空**——client 的 79 个 `*_PATH` / `*_PATHS` 字面量**全部**落在真路由上
#: （逐个探过）。将来若有常量指向外部服务（例如某个上游 API 基址）而不是本网关，
#: **在这里列明并写清为什么它不是路由**；不列明就必须被探到。
NON_ROUTE_PATH_CONSTANTS: dict[str, str] = {}

#: **模板不是一条注册路径**的那些常量：路由把最后一段拆成了枚举（FastAPI 里是
#: 三条独立路由，不是一条带 `{direction}` 的动态路由）。这里显式展开成真值再探，
#: 不用"跳过"糊过去——三条各自都要有路由。
PATH_CONSTANT_EXPANSIONS: dict[str, tuple[str, ...]] = {
    "DEPENDENCY_LINEAGE_PATH": (
        "/api/dependencies/{asset_id}/upstream",
        "/api/dependencies/{asset_id}/downstream",
        "/api/dependencies/{asset_id}/inputs",
    ),
}

#: 探针下限：常量表被枚举坏（比如名字改了后缀）时，用例要**红**而不是"零条全过"。
MINIMUM_PATH_CONSTANT_COUNT = 70

#: 探针用的方法：**故意不是任何一条路由的真方法**。
#:
#: Why 不发真方法：六十多条路由里有一半是 POST，空体发过去会**真执行**
#: （装模型、删资产、起 ffmpeg）——那是事故，不是测试。Starlette 对"路径匹配上、
#: 方法不支持"的处置是 **405 ＋ `Allow` 头**，对"路径不存在"是 **404**；两者在
#: 路由匹配那一层就分开，**一个处理函数都不会进**。所以这仍然是一次真 HTTP 往返
#: （真 ASGI app、真路由表），只是不付副作用。
_PROBE_METHOD = "TRACE"


def _path_constants() -> dict[str, str]:
    """client 里全部路径字面量：`*_PATH` 单值 ＋ `*_PATHS` 映射的每个值。"""
    from mcp_server import client as client_module

    found: dict[str, str] = {}
    for name, value in vars(client_module).items():
        if name.endswith("_PATH") and isinstance(value, str):
            found[name] = value
        elif name.endswith("_PATHS") and isinstance(value, Mapping):
            for key, path in value.items():
                if isinstance(path, str):
                    found[f"{name}[{key}]"] = path
    return found


def _probe_paths(name: str, template: str) -> tuple[str, ...]:
    """一个常量要探哪些**具体**路径（占位符换成探针段）。"""
    expanded = PATH_CONSTANT_EXPANSIONS.get(name, (template,))
    return tuple(_PATH_PARAMETER.sub(_PROBE_SEGMENT, path) for path in expanded)


async def test_路径常量与真路由一致(tmp_path: Path) -> None:
    """改坏它：**任何一个** `*_PATH` 抄错/改名 —— 那一条真路由回 404，红在这条。

    （已证**事实**：`EMBED_AUDIO_PATH` → `/api/edit/embed-audio-x` 时，原族用例 0 红；
    这一条会点名 `EMBED_AUDIO_PATH → TRACE /api/edit/embed-audio-x 回 404`。）
    """
    from server.app import create_app

    constants = _path_constants()
    assert len(constants) >= MINIMUM_PATH_CONSTANT_COUNT, (
        f"只枚举到 {len(constants)} 个路径常量：枚举规则可能坏了（`*_PATH` / "
        "`*_PATHS` 的命名后缀变了？），此时下面会「零条全过」——先修枚举再谈绿。"
    )
    stale_allowlist = sorted(set(NON_ROUTE_PATH_CONSTANTS) - set(constants))
    assert stale_allowlist == [], (
        f"白名单里有已经不存在的常量名：{stale_allowlist}"
        "（陈旧条目会把一条真常量永久豁免掉）"
    )

    app = create_app(tmp_path / "canvas.json")
    missing: list[str] = []
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://probe") as probe:
        for name, template in sorted(constants.items()):
            if name in NON_ROUTE_PATH_CONSTANTS:
                continue
            for path in _probe_paths(name, template):
                response = await probe.request(_PROBE_METHOD, path)
                if response.status_code == 404:
                    missing.append(
                        f"{name} → {_PROBE_METHOD} {path} 回 404"
                        f"（常量值 {template!r}；真路由里没有这条路径）"
                    )
                else:
                    assert response.status_code == 405, (
                        f"{name} 的探针回了 {response.status_code}，预期 405"
                        f"（{_PROBE_METHOD} 不是任何路由的方法）：{path}"
                    )
                    assert response.headers.get("allow"), (
                        f"{name} 的 405 没带 `Allow` 头：{path}——分不清是路由拒绝"
                        "方法，还是某个兜底在应答"
                    )

    assert missing == [], "下面这些路径常量在真路由表里对不上：\n" + "\n".join(missing)


__all__: list[str] = []
