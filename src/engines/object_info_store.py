r"""说明书缓存 —— 执行机那份 `/object_info`（节点声明表）的**本地那一份**。

## 这一件解决什么

参数草稿（"这条配方有哪些旋钮可以拧"）要两样东西：**工作流的提交格式**（旋钮的现值）
与**执行机的节点说明书**（每个旋钮的类型/枚举/范围/步长）。前者在本机盘上，后者**只在
执行机那台**——而 ComfyUI 永远在显卡那台机器上（账 398：进程拆不开，本地另跑一套节点集
会翻车），所以本仓每次都要跨网去取一份 16MB 级的东西。

`/object_info` 是现问现答的：每调一次就真拉一次，**没有任何缓存**。本仓是**远端跨网**，
按那个用法就是把 16MB 重复搬过隧道——账 398 因此拍了 **a′**：

> 服务启动后台拉一次 object_info → 本地存（带时间戳）｜面板请求读本地缓存｜
> 拉取失败降级旧缓存（标注过期）｜无缓存且拉不到 ⇒ A2 明确失败。

## 四个状态（本模块的公开面就围着它转）

★★ **先说清"谁走得到哪一格"**：

| 态 | 处境 | **谁走得到** | 出口 |
|---|---|---|---|
| 一 | 无缓存（或缓存读不动） | `read()` | 现场拉一次 → 成功就落盘并交出去 |
| 二 | 有缓存 | `read()` | 直接交缓存那一份；**一个请求都不发** |
| 三 | 拉取失败 ＋ 盘上有一份**读得出来**的旧缓存 | **只有 `refresh()`** | 交旧的那一份 ＋ `stale=True`，**不抛** |
| 四 | 拉取失败 ＋ 没有可用的旧缓存 | `read()` 与 `refresh()` 都走得到 | 抛 `ObjectInfoUnavailableError`（路由层翻 503） |

**Why 态三在 `read()` 上不可达**（照实说，不圆）：`read()` **只在缓存读不动时才拉**——
而那时盘上那份恰好是**读不出来**的，按本模块的口径它**不是**可降级的旧缓存（拿一份坏数据
顶上比明确失败坏得多）⇒ 那一跳只会落到态四。降级的真实入口因此是 **`refresh()`**：
账 398 的"服务启动后台拉一次"（挂点归接线包 / 部署件，见下面「三个挂点后置」第 1 条）。
★ 但**面板那一跳照样看得见降级标**：那个标是**落在盘上**的（见下），态二读出来的
`stale` 就是它。

★ **态三的"标注"是落到盘上的**（账 398 的"标注过期"）：一次失败的刷新会把
`stale: true` 写回那份记录，于是**后续**每一个读缓存的请求都带着这个标——
"这份数据没能刷新成功"这件事于是不会随那次请求一起消失。下一次拉成功时它复位。

## 三个"挂点后置"

1. **启动后台拉一次**：本模块只给 `refresh()` 这个口，**挂点归接线包 / 部署件**；
   v1 的落点是"首请求触发"（缓存不在 ⇒ `read()` 自己拉一次并落盘，见态一）。
   ★ 这一条同时是**态三（降级）可达性的前提**：挂点没接上之前，没有任何一跳会
   "在有旧缓存的前提下尝试刷新" ⇒ 降级那格**只在单元测试与将来的启动挂点上发生**。
2. **进程内并发去重**：本模块不做（每次请求各建一个 store，没有共享的锁位）——
   同时在起的那几发会各拉各的。
3. **时效（多旧算旧）**：本模块**不按时间判新鲜度**——缓存能读就用（面板请求优先读
   缓存）；`fetched_at` 是**记录与可观测**用的，不参与判定。

## 落点

`<工作区>/.stardust/object_info.json`。工作区根三级兜底：
构造参数 → 环境变量 `COMFYUI_WORKSPACE_DIR` → **当前工作目录**——最后一格与同族
（`workflow_library` 的 `comfyui-workflows`、`comfyui_engine` 的 `comfyui-output`）
同一条口径：引擎层的缺省落点都相对"本仓进程的工作目录"，真工作区由部署件指进来。
`.stardust` 这个目录名用本仓既有常量（`materializer.py` 的 `STARDUST_DIR_NAME`）。

## 契约要点

- **四态与"标注过期"**：账 398（用户拍板）定下的公开面，上面的表就是它的全部出口。
- **缓存落点**：`<工作区>/.stardust/object_info.json`，工作区根按上面三级兜底。
- **拉取的形状**：`comfyui_client.object_info()` 走执行机的 `/object_info`，一次一份
  16MB 级的节点声明表；拉不到就明确失败，**不降级成空表**（空表等于告诉用户"这台机器
  一个节点都没有"，那是静默失败里最难查的一种）。
- **抗崩落盘**：同目录临时文件 ＋ 换名 ＋ fsync，走本仓共用件 `durable_write` 的
  `replace_durably`（`src/canvas/durable_write.py`）。
- **三级兜底**：空串 / 纯空白按"没配"并告警，写法与 `comfyui_client` 的
  `_resolve_base_url` 同族，见 `_resolve_workspace_root`。

## 本模块**不做**什么

不发 `/prompt`、不碰画布、不判"这份说明书够不够用"（那是装配层按节点逐个查的事）、
不做多执行机的分桶（一台机器一份缓存；`COMFYUI_BASE_URL` 换机器时要换工作区或清缓存）。
"""

from __future__ import annotations

from canvas import internal_storage

import json
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

from canvas.durable_write import replace_durably

from engines.comfyui_client import ComfyUIClient

logger = logging.getLogger(__name__)

# ── 落点 ────────────────────────────────────────────────────────────────

# 工作区根的环境变量名（三级兜底中间那一格）。名字是**本模块定的**：调用方只约定
# 一个"<工作区>"，没约定它从哪儿来。
WORKSPACE_DIR_ENV_VAR: Final = "COMFYUI_WORKSPACE_DIR"

# `.stardust` 这个目录名用本仓既有常量（`materializer.py` 的 `STARDUST_DIR_NAME`）：
# 它是"本产品自己的内务目录"，本来就不该让用户看见。
STARDUST_DIR_NAME: Final = internal_storage.WRITE_INTERNAL_DIR_NAME
CACHE_FILE_NAME: Final = "object_info.json"

# ── 那条记录的形状（字段名是本模块定的，见模块 docstring）──────────────────

# 版本号：形状将来若变，旧记录**读不动就当没有**（走现拉），而不是硬解一半。
CACHE_RECORD_VERSION: Final = 1

KEY_VERSION: Final = "version"
KEY_FETCHED_AT: Final = "fetched_at"
KEY_STALE: Final = "stale"
KEY_OBJECT_INFO: Final = "object_info"

# 临时文件名前缀：与目标同目录（`replace_durably` 自己保证），名字带随机段避免两发撞车。
TMP_NAME_PREFIX: Final = ".tmp-"


@dataclass(frozen=True)
class ObjectInfoSnapshot:
    """一次读/拉的结果：**说明书本体 ＋ 它是哪来的 ＋ 它可不可信**。

    - `object_info`：`/object_info` 解出来的那个对象（节点类名 → `{input: {…}}`）；
    - `fetched_at`：这一份**实际取到**的时刻（ISO 8601，带时区）——降级时它还是
      **旧那一份**的时刻，不是这次尝试的时刻；
    - `stale`：`True` 表示"这一份没能刷新成功"（上一次刷新失败留下的标，或本次降级）。
      ★ 用它的那一层要把这个标**带出去**（响应里带 stale 标注）。
    """

    object_info: Mapping[str, Any]
    fetched_at: str
    stale: bool


class ObjectInfoUnavailableError(RuntimeError):
    """拉不到说明书、而且盘上**没有可用的旧缓存**可降级（态四）。

    调用方的处置是**明确失败**（路由层翻 503）——不是回一份空表：空表等于告诉用户
    "这台机器一个节点都没有"，那是静默失败里最难查的一种；拉不到就明确失败，不回空表。
    """

    def __init__(self, reason: str) -> None:
        super().__init__(f"取不到 ComfyUI 说明书（/object_info）：{reason}")
        self.reason = reason


@dataclass(frozen=True)
class _CacheRecord:
    """盘上那条记录（**已经过了形状校验**的那一份）。"""

    object_info: Mapping[str, Any]
    fetched_at: str
    stale: bool


class ObjectInfoStore:
    """说明书缓存：读策略 ＋ 落盘（拉取本身走 `comfyui_client.object_info()`）。

    `client` 是注入点：测试塞一个带 `httpx.MockTransport` 的客户端（**不发真请求**）；
    不给就现造一个（`ComfyUIClient()`——它自己是惰性建连接的，这里不花钱）。
    """

    def __init__(
        self,
        *,
        workspace_root: Path | str | None = None,
        client: ComfyUIClient | None = None,
    ) -> None:
        self.workspace_root = _resolve_workspace_root(workspace_root)
        self._client = client if client is not None else ComfyUIClient()

    # ── 落点 ────────────────────────────────────────────────────────────

    @property
    def cache_path(self) -> Path:
        """那条记录的**写**落点：跟当前写开关。"""
        return internal_storage.internal_subpath(
            self.workspace_root, CACHE_FILE_NAME, for_write=True
        )

    @property
    def cache_read_path(self) -> Path:
        """那条记录的**读**路径：目录级（新目录存在只读新，否则旧）。"""
        return internal_storage.internal_subpath(self.workspace_root, CACHE_FILE_NAME)

    # ── 读口（面板走这一条）──────────────────────────────────────────────

    async def read(self) -> ObjectInfoSnapshot:
        """**面板请求那一条**：缓存能读就读缓存；读不到就现拉一次并落盘。

        ★ 这里**不按时效判新鲜度**（见模块 docstring 的「三个挂点后置」第 3 条）：
        只要那份记录读得动就用它——"这一份是不是刚拉的"由 `fetched_at` 与 `stale` 两格
        照实说出去，不由这一层替调用方猜一个过期阈值。

        缓存读不动（文件不在 / 不是 JSON / 形状不认）⇒ 走 `refresh()`；那时若拉取也失败，
        降级**不适用**（"读不出来的那一份"不是旧缓存）⇒ 照实抛（态四）。
        """
        record = self._read_record()
        if record is not None:
            return ObjectInfoSnapshot(
                object_info=record.object_info, fetched_at=record.fetched_at, stale=record.stale
            )
        return await self.refresh()

    # ── 拉口（启动挂点 / 部署件走这一条，v1 里 read 也会调它）───────────────

    async def refresh(self) -> ObjectInfoSnapshot:
        """拉一次并落盘。

        - 成功 ⇒ 覆盖记录（`stale` 复位 `False`、`fetched_at` 换成这一刻）并交出去；
        - 失败 ＋ 有一份**读得出来**的旧记录 ⇒ 把 `stale: true` 标回盘上，交旧的那一份
          （**不抛**——账 398 的降级那一格：面板照答，只是带标）；
        - 失败 ＋ 没有可用的旧记录 ⇒ 抛 `ObjectInfoUnavailableError`。

        ★ 拉取失败**不动旧记录的数据**（`object_info` 与 `fetched_at` 原样留着）——
          降级要降的是"这次没刷新成功"，不是"把手里那份扔了"。
        """
        try:
            object_info = await self._client.object_info()
        except Exception as error:  # noqa: BLE001 —— 边界：一切"没拉到"都走这同一条降级链
            # Why 收 `Exception` 而不是只收 `ComfyUIClientError`：连不上（`httpx.ConnectError`）、
            # 超时、TLS 之类根本不是本模块的异常类，而**它们在用户眼里都是"拉不到"**。
            # 收窄了就会有一条路绕过降级、直接炸到路由层去（那正是掷硬币）。
            logger.error("取说明书失败：%s", error, exc_info=True)
            old = self._read_record()
            if old is None:
                raise ObjectInfoUnavailableError(str(error)) from error
            logger.warning(
                "降级用旧缓存（fetched_at=%s）并标注过期：本次没能从执行机刷新说明书",
                old.fetched_at,
            )
            self._write_record(
                object_info=old.object_info, fetched_at=old.fetched_at, stale=True
            )
            return ObjectInfoSnapshot(
                object_info=old.object_info, fetched_at=old.fetched_at, stale=True
            )

        fetched_at = _now_iso()
        self._write_record(object_info=object_info, fetched_at=fetched_at, stale=False)
        return ObjectInfoSnapshot(object_info=object_info, fetched_at=fetched_at, stale=False)

    # ── 盘面 ────────────────────────────────────────────────────────────

    def _read_record(self) -> _CacheRecord | None:
        """把盘上那条记录读出来；**读不动一律回 `None`**（各格都已留痕，不是静默）。

        "读不动"的六格：文件不在、读盘抛错、不是 UTF-8、不是 JSON、顶层不是对象、
        记录形状不认（版本 / `object_info` / `fetched_at` 三格任一处不对）。
        ★ `stale` 那一格**宽容**（不是 `True` 就当 `False`）：它是本模块自己写的标，
          旧记录里没有它也照样能读——少一个键不该让整份缓存作废。
        """
        path = self.cache_read_path
        if not path.is_file():
            logger.info("说明书缓存不在（%s）——按「无缓存」处理，去执行机现拉一次", path)
            return None
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            logger.warning("说明书缓存读不出来（%s）：%s——按「无缓存」处理", path, error)
            return None
        try:
            payload = json.loads(text)
        except ValueError as error:
            logger.warning("说明书缓存不是合法 JSON（%s）：%s——按「无缓存」处理", path, error)
            return None
        if not isinstance(payload, Mapping):
            logger.warning(
                "说明书缓存的顶层不是对象（%s），实际是 %s——按「无缓存」处理",
                path,
                type(payload).__name__,
            )
            return None
        version = payload.get(KEY_VERSION)
        if version != CACHE_RECORD_VERSION:
            logger.warning(
                "说明书缓存的版本不认（%s）：%r（本件只认 %r）——按「无缓存」处理",
                path,
                version,
                CACHE_RECORD_VERSION,
            )
            return None
        object_info = payload.get(KEY_OBJECT_INFO)
        if not isinstance(object_info, Mapping):
            logger.warning(
                "说明书缓存里那一格不是对象（%s），实际是 %s——按「无缓存」处理",
                path,
                type(object_info).__name__,
            )
            return None
        fetched_at = payload.get(KEY_FETCHED_AT)
        if not isinstance(fetched_at, str) or not fetched_at:
            logger.warning(
                "说明书缓存里没有可用的时间戳（%s）：%r——按「无缓存」处理", path, fetched_at
            )
            return None
        return _CacheRecord(
            object_info=object_info,
            fetched_at=fetched_at,
            stale=payload.get(KEY_STALE) is True,
        )

    def _write_record(
        self, *, object_info: Mapping[str, Any], fetched_at: str, stale: bool
    ) -> None:
        """落盘。**写不进去只告警、不抛**。

        Why 不炸：写盘失败不是"拉不到"（数据已经在手上、这一发答得出来），把它做成失败
        等于因为一块坏盘把一次能答的请求打成 503。代价是"每次都重拉"——那是降级，不是错，
        而且盘上那份旧记录也**不动**（`replace_durably` 失败时就地回滚临时文件）。
        """
        record = {
            KEY_VERSION: CACHE_RECORD_VERSION,
            KEY_FETCHED_AT: fetched_at,
            KEY_STALE: stale,
            KEY_OBJECT_INFO: object_info,
        }
        # 紧凑分隔（`JSON.stringify` 那一格）；`backslashreplace` 兜孤代理：`json.dumps`
        # 配 `ensure_ascii=False` 会把孤代理原样写出来，而 UTF-8 编不出它 ⇒ 整个写盘炸。
        # 转义成 `\ud800` 之后**读回来还是同一个字符**（JSON 转义就是这么定义的）。
        # 同样的处置在 `src/server/routers/comfyui_workflows.py` 的 `_json_response` 里也有。
        body = json.dumps(
            record, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8", errors="backslashreplace")
        try:
            replace_durably(
                self.cache_path,
                lambda handle: handle.write(body),
                tmp_name=f"{TMP_NAME_PREFIX}{uuid4().hex[:8]}",
            )
        except BaseException as error:  # noqa: BLE001 —— 连 KeyboardInterrupt 一起收：见下
            # ★ 收 `BaseException` 与 `replace_durably` 自己那条口径一致（它收 BaseException
            # 是为了收走半截临时文件）；而这里"写盘失败"对**一个 HTTP 请求**来说永远不该
            # 是致命错——它已经被键盘打断，再往上抛只会把话说不完。
            logger.warning("说明书缓存写不进去（%s）：%s——本次照常作答，下次再拉", self.cache_path, error)


# ── 纯函数（可在测试里单独钉）────────────────────────────────────────────


def _resolve_workspace_root(explicit: Path | str | None) -> Path:
    """工作区根三级兜底：参数 → env `COMFYUI_WORKSPACE_DIR` → 当前工作目录。

    写法照同族两处（`comfyui_client._resolve_base_url`、`workflow_library._resolve_workflow_dir`）：
    空串 / 纯空白**按"没配"处理**并告警——它几乎总是"配置项存在但没填"的产物，
    当成"工作区就是空路径"会拼出一个跟配置毫无关系的落点。

    ⚠ 这里不用 `str.strip()`：本仓有一条扫全 `src/` 的机械闸禁止无参 `.strip()`
    （`tests/canvas/test_bare_strip_call_sites.py`）；判"空 / 纯空白"用不上它。
    """
    candidates: tuple[tuple[Path | str | None, str], ...] = (
        (explicit, "参数 workspace_root"),
        (os.environ.get(WORKSPACE_DIR_ENV_VAR), f"环境变量 {WORKSPACE_DIR_ENV_VAR}"),
    )
    for value, origin in candidates:
        if value is None:
            continue
        text = value if isinstance(value, str) else str(value)
        if not text or text.isspace():
            logger.warning("%s 是空串/纯空白，按「没配」处理，继续往下找", origin)
            continue
        return Path(value)
    # Why 缺省是当前目录而不是某个具名子目录：本仓引擎层的缺省落点都是"相对进程工作目录"
    # （`comfyui-workflows` / `comfyui-output`），工作区就是那个根。
    return Path(".")


def _now_iso() -> str:
    """这一份取到的时刻（ISO 8601、带 UTC 时区偏移）。

    Why 带时区：这份记录会被别的机器/别的进程读（部署件、排查），而本地时间在**没有时区**
    的情况下是个说不清的时刻（"2026-09-30 12:00"是哪个 12 点？）。
    """
    return datetime.now(timezone.utc).isoformat()


__all__ = [
    "CACHE_FILE_NAME",
    "CACHE_RECORD_VERSION",
    "STARDUST_DIR_NAME",
    "KEY_FETCHED_AT",
    "KEY_OBJECT_INFO",
    "KEY_STALE",
    "KEY_VERSION",
    "TMP_NAME_PREFIX",
    "WORKSPACE_DIR_ENV_VAR",
    "ObjectInfoSnapshot",
    "ObjectInfoStore",
    "ObjectInfoUnavailableError",
]
