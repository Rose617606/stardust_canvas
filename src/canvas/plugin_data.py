"""插件节点的独立 KV。

出网的两条路由（`POST api/canvas/plugin-data` / `plugin-data/read`）是薄包装，
判据全在这里。

## 存储介质（本仓库的取舍）

外部客户端把耐用值存在**工作区 SQLite**（经 assets 域的连接入口取库）的两张表上：
`plugin_node_storage_scopes(node_id, plugin_id, revision, updated_at)` 与
`plugin_node_storage_entries(node_id, storage_key, value_json, value_bytes, updated_at)`。

本仓库没有 SQLite：`vault.json` 是本工作区唯一的资产库文件，且**它是别人的文件**
（本轮不许改）。所以这里换成一个**同工作区下的 JSON 文件**
（`<workspace>/plugin-storage.json`），形状与那两张表一一对应。

**客户端看不见介质**——两条路由的出网体、错误消息、配额数字、键序全部与外部客户端
一致。换掉的只是"值躺在哪个文件的哪一行"。

## 键序：与外部客户端的对象键序对齐（`bucket_keys`）

⚠️ 这是**本条路由独有**的一处本仓库与外部客户端的分叉。

`keys` 那一格按外部客户端的对象键序规则排：**先按升序列出"数组下标样"的键**
（`0`…`2**32-2` 的规范数字串），**再按插入序列出其余键**。
Python 的 `dict` 一律按插入序。于是 `{"b":…, "2":…}` 在外部客户端读到的是
`["2","b"]`、在 Python 里是 `["b","2"]`——**同一个桶，两个客户端读到两种键序**。
`bucket_keys` 就是这一条。

读桶时按 `storage_key` 升序，所以"插入序"那一半本身就是排好序的；
两半拼起来的产物才是外部客户端看到的 `keys`。

## 数字与 JSON 文本（`storage_json_text`）

落盘的是值的紧凑 JSON 文本（`null` 归一之后），配额算的是它的**UTF-8 字节数**。
Python 的 `json.dumps` 与外部客户端的文本写法有三处可观察的差别：

| 输入 | 外部客户端文本 | `json.dumps` |
|---|---|---|
| `1.0` | `"1"` | `"1.0"` |
| `{"b":1,"2":2}` | `{"2":2,"b":1}` | `{"b":1,"2":2}` |
| `1e-7` | `"1e-7"` | `"1e-07"` |

上表前两行由 `storage_json_text` 抹平（整数键序 + 整值浮点写成整数）。

**第三行没抹平**——指数形状的浮点直接用 Python 的写法，字节数可能与外部客户端差
一到两个字节。**这是已知的未对齐项。**
`1e-7` 这种量级要同时出现在**一个插件键的值**里、且客户端据 `totalBytes` 做字节级
判断，才会看出来。

## 这一层的两道防御

`_load` / `_persist` 对"文件坏了"的处理与外部客户端不同：那边是 SQLite，
坏了由驱动抛；这里文件可能被手改。读不成 JSON 时**按空库继续**并记一条 error
（`vault.json` 那一路的处置是 fail closed，但那边是**权威画布数据**，
这里只是插件的缓存值——把它升级成 500 会让一个装过的插件整个用不了）。
写失败向上抛（不能让调用方以为写成功了）。
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import uuid
from pathlib import Path
from typing import Any, Mapping

from canvas import json_finite
from canvas.durable_write import replace_durably

logger = logging.getLogger(__name__)

# ── 配额 ────────────────────────────────────────────────────────────

# 画布节点 `data` 上那个遗留键的名字（判断"这个节点有没有老形状的内嵌桶"就看它）。
PLUGIN_STORAGE_KEY = "pluginStorage"

PLUGIN_STORAGE_MAX_VALUE_BYTES = 256 * 1024
PLUGIN_STORAGE_MAX_TOTAL_BYTES = 1024 * 1024
PLUGIN_STORAGE_MAX_KEYS = 256

COMFYUI_WORKFLOW_DRAFT_STORAGE_KEY = "comfyui.workflow-draft.v1"
COMFYUI_WORKFLOW_DRAFT_MAX_BYTES = 5 * 1024 * 1024
COMFYUI_PLUGIN_STORAGE_MAX_TOTAL_BYTES = (
    COMFYUI_WORKFLOW_DRAFT_MAX_BYTES + PLUGIN_STORAGE_MAX_TOTAL_BYTES
)

# 本仓库的介质（外部客户端侧是 SQLite，见模块头）。
PLUGIN_STORAGE_FILE_NAME = "plugin-storage.json"
PLUGIN_STORAGE_FILE_VERSION = 1

# ── 错误（消息与外部客户端同一句，码是本边界的约定）───────────────────

PLUGIN_NODE_NOT_FOUND_CODE = "PLUGIN_NODE_NOT_FOUND"
PLUGIN_NOT_A_PLUGIN_NODE_CODE = "PLUGIN_NOT_A_PLUGIN_NODE"
PLUGIN_VALUE_NOT_SERIALIZABLE_CODE = "PLUGIN_VALUE_NOT_SERIALIZABLE"
PLUGIN_VALUE_TOO_LARGE_CODE = "PLUGIN_VALUE_TOO_LARGE"
PLUGIN_TOO_MANY_KEYS_CODE = "PLUGIN_TOO_MANY_KEYS"
PLUGIN_TOTAL_TOO_LARGE_CODE = "PLUGIN_TOTAL_TOO_LARGE"

# 两条消息的**后半句**（与那一族同源：外部客户端的异常体里没有 `code` 键，
# 本边界的约定是"错误体必带码"）。
NODE_NOT_FOUND_MESSAGE_PREFIX = "Canvas node not found: "
NOT_A_PLUGIN_NODE_MESSAGE_SUFFIX = (
    " （缺少 data.pluginId）。插件数据只能写入从插件市场"
    "放置的插件节点。"
)
NOT_A_PLUGIN_NODE_READ_MESSAGE_SUFFIX = " （缺少 data.pluginId）。"


class PluginDataError(Exception):
    """插件数据面的拒绝。`status_code` / `code` / `message` 三位一体。

    Why 不走 `canvas.errors.CanvasError`：那个族的 `map_error_to_http` 在
    `server/app.py` 里，本轮**不许改那个文件**；而这一族的状态码只有 400 / 404，
    本地一张小表就够，不必把七条新码塞进别人的映射链。
    """

    def __init__(self, status_code: int, code: str, message: str) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        super().__init__(message)


class PluginStorageCorruptedError(PluginDataError):
    """桶里那一行存着的 JSON 解析不出来（读盘侧按 500 处理）。"""


def plugin_node_not_found_message(node_id: str) -> str:
    """`Canvas node not found: <id>`。**写读两侧同一句。**"""
    return f"{NODE_NOT_FOUND_MESSAGE_PREFIX}{node_id}"


def plugin_storage_missing_plugin_id_message(node_id: str, *, for_read: bool) -> str:
    """`Node is not an installed HTML-plugin node: <id> …`。

    两句话**只差最后一句**（写那条多一句"只能写到插件市场放的节点上"）：
    写侧与读侧各写一份，不合并——
    客户端按"该不该去插件市场装一个"分支，那正是这两句的差别。
    """
    suffix = (
        NOT_A_PLUGIN_NODE_READ_MESSAGE_SUFFIX
        if for_read
        else NOT_A_PLUGIN_NODE_MESSAGE_SUFFIX
    )
    return f"Node is not an installed HTML-plugin node: {node_id}{suffix}"


def plugin_node_not_found_error(node_id: str) -> PluginDataError:
    """404：画布上没有这个节点 id。"""
    return PluginDataError(
        404, PLUGIN_NODE_NOT_FOUND_CODE, plugin_node_not_found_message(node_id)
    )


def plugin_not_a_plugin_node_error(
    node_id: str, *, for_read: bool = False
) -> PluginDataError:
    """400：节点在、但它的 `data.pluginId` 是空的。"""
    return PluginDataError(
        400,
        PLUGIN_NOT_A_PLUGIN_NODE_CODE,
        plugin_storage_missing_plugin_id_message(node_id, for_read=for_read),
    )


# ── 键序与文本形状小工具 ─────────────────────────────────────────────


def bucket_keys(mapping: Mapping[str, Any]) -> list[str]:
    """外部客户端对象键序的键列表。（见模块头那段）

    两半：**升序的数组下标样键**在前，**其余键按插入序**在后。

    "数组下标样"＝ 规范的无前导零十进制串，且值 `< 2**32 - 1`。`"0"` / `"12"` 是；
    `"01"` / `"-1"` / `"1.0"` / `"4294967295"`
    都不是。**注意这是"规范写法"不是"能转成数"**：`" 1"` 与 `"1e0"` 也不是。

    Why 不按数值排序整个表：那会把 `"b"` 排到 `"a"` 前面去。只重排下标样那一段，
    其余保持插入序——两半的规则不同，合成一条就错了。
    """
    indexed: list[tuple[int, str]] = []
    rest: list[str] = []
    for key in mapping:
        if _ARRAY_INDEX_RE.match(key) is not None:
            number = int(key)
            if number < _MAX_ARRAY_INDEX:
                indexed.append((number, key))
                continue
        rest.append(key)
    indexed.sort(key=lambda item: item[0])
    return [key for _, key in indexed] + rest


# 规范十进制串：`0` 或非零开头、之后全是数字。前导零/正负号/小数点一律不匹配。
_ARRAY_INDEX_RE = re.compile(r"^(?:0|[1-9][0-9]*)$")
_MAX_ARRAY_INDEX = 2**32 - 1


def storage_json_text(value: Any) -> str:
    """值的紧凑 JSON 文本（与外部客户端的文本形状对齐）。（见模块头那张表）

    三处刻意的口径：

    - `separators=(",", ":")`——紧凑写法，不插空格；
    - `ensure_ascii=False`——非 ASCII 原样写出去（不是 `\\uXXXX`）；
    - **整值浮点写成整数**——`1.0` 写成 `"1"`。

    ⚠️ 指数形状的浮点**没有**对齐（`1e-7` vs `1e-07`），记录在模块头。
    """
    return json.dumps(
        _storage_number_shape(value), ensure_ascii=False, separators=(",", ":")
    )


def _storage_number_shape(value: Any) -> Any:
    """递归把"整值浮点"换成 `int`，并按外部客户端的对象键序重建对象。

    Why 递归而不是只处理顶层：文本形状是深度优先的，一个嵌在
    `{"a": 1.0}` 里的整值浮点同样是 `"1"`。

    ## 与 `canvas/json_finite.py` 的分工

    "**非有限数写成 `null`**"这条规则的**正本只有一处**：`json_finite.finite_json_number`，
    本函数调它（`tests/canvas/test_json_finite_shared_rule.py` 有交叉断言 + 哨兵钉着）。

    ⚠️ **但递归**那一层本函数**不共用**——它这一路除了同一条规则，还有两件
    **它自己的口径**，不在那条规则里：

    - **整值浮点写成整数**（`1.0` 写成 `"1"`，不是 `"1.0"`）；
    - **按对象键序重建对象**（`bucket_keys`：下标样键升序在前、其余插入序在后）。

    所以它保留自己的走法，只在浮点那一支把值交给 `finite_json_number` 过一道。
    """
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, float):
        # 那条共用规则先过一遍：`Infinity` / `NaN` → `None`
        # （外部客户端把两者写成 `null`，Python 的 `allow_nan=False` 会抛）。
        # Why 判"回来还是不是 float"而不是"是不是 None"：规则**只有一处**，
        # 它将来怎么改写非有限数由它自己说了算（哨兵测试会把这个假设钉住）。
        shaped = json_finite.finite_json_number(value)
        if not isinstance(shaped, float):
            return shaped
        # 整值浮点那一路：`1.0` → `1`。`abs(value) < 1e21` 是那条文本规则的边界
        # （到那之上改用指数写法，不再写整数形状）。
        if value.is_integer() and abs(value) < 1e21:
            return int(value)
        return value
    if isinstance(value, Mapping):
        return {
            key: _storage_number_shape(value[key])
            for key in bucket_keys(value)
        }
    if isinstance(value, (list, tuple)):
        return [_storage_number_shape(item) for item in value]
    return value


def plugin_storage_byte_size(value: Any) -> float:
    """值 → JSON 文本的**字节数**（配额判据）。

    转不出来回 `+inf`（正无穷）——让"算不出来"在下游的
    `> limit` 判据里**必然为真**，而不是悄悄算成 0 放行。
    """
    try:
        text = storage_json_text(value)
    except (TypeError, ValueError):
        return math.inf
    return float(len(text.encode("utf-8")))


def serialize_value(value: Any) -> dict[str, Any]:
    """序列化：`{json, normalized, bytes}`。

    `value ?? null`：`None` 与"键缺席"都序列化成 `null`。

    两处拒绝合成一句：序列化本身抛（如循环引用）与"结果不是字符串"
    抛的是**同一句话**——客户端只需要知道"这个值存不了"。
    """
    try:
        text = storage_json_text(value if value is not None else None)
    except (TypeError, ValueError) as error:
        logger.warning("plugin-data rejected a value that will not serialize: %s", error)
        raise PluginDataError(
            400,
            PLUGIN_VALUE_NOT_SERIALIZABLE_CODE,
            "plugin-data: value is not JSON-serializable",
        ) from error
    if not isinstance(text, str):
        raise PluginDataError(
            400,
            PLUGIN_VALUE_NOT_SERIALIZABLE_CODE,
            "plugin-data: value is not JSON-serializable",
        )
    return {"json": text, "normalized": json.loads(text), "bytes": len(text.encode("utf-8"))}


def value_limit(plugin_id: str, key: str) -> int:
    """单个值的字节上限；comfyui 的工作流草稿放宽到 5MB。"""
    if plugin_id == "comfyui" and key == COMFYUI_WORKFLOW_DRAFT_STORAGE_KEY:
        return COMFYUI_WORKFLOW_DRAFT_MAX_BYTES
    return PLUGIN_STORAGE_MAX_VALUE_BYTES


def total_limit(plugin_id: str, bucket: Mapping[str, Any]) -> int:
    """整桶的字节上限；桶里**已经有**那份草稿时放宽。

    Why 判的是"桶里自有这个键"而不是"值是不是草稿"：放宽的依据是
    "这个桶被当成 comfyui 的画布在用"，一旦草稿键出现过，整桶都按宽的那档算。
    """
    if plugin_id == "comfyui" and COMFYUI_WORKFLOW_DRAFT_STORAGE_KEY in bucket:
        return COMFYUI_PLUGIN_STORAGE_MAX_TOTAL_BYTES
    return PLUGIN_STORAGE_MAX_TOTAL_BYTES


def encode_bucket(
    bucket: Mapping[str, Any], enforce_quota: bool, plugin_id: str
) -> list[dict[str, Any]]:
    """桶 → 一行行待落盘的 `{key, json, bytes}`。

    `enforce_quota` 为假时三条闸全不判——**遗留导入走的就是这条**
    （只有显式打开配额才判，调用方一个选项都不传）。那份老数据是渲染端放进
    canvas.json 的，用今天的配额去拒它，
    只会让一个升级上来的节点**整个打不开**。
    """
    source_entries = list(bucket.items())
    if enforce_quota and len(source_entries) > PLUGIN_STORAGE_MAX_KEYS:
        raise PluginDataError(
            400,
            PLUGIN_TOO_MANY_KEYS_CODE,
            f"plugin-data: too many keys ({len(source_entries)}; limit {PLUGIN_STORAGE_MAX_KEYS})",
        )
    entries: list[dict[str, Any]] = []
    normalized: dict[str, Any] = {}
    for key, value in source_entries:
        encoded = serialize_value(value)
        limit = value_limit(plugin_id, key)
        if enforce_quota and encoded["bytes"] > limit:
            raise PluginDataError(
                400,
                PLUGIN_VALUE_TOO_LARGE_CODE,
                f'plugin-data: value for "{key}" is {encoded["bytes"]} bytes (limit {limit})',
            )
        normalized[key] = encoded["normalized"]
        entries.append(
            {"key": key, "json": encoded["json"], "bytes": encoded["bytes"]}
        )
    if enforce_quota:
        total_bytes = plugin_storage_byte_size(normalized)
        limit = total_limit(plugin_id, normalized)
        if total_bytes > limit:
            raise PluginDataError(
                400,
                PLUGIN_TOTAL_TOO_LARGE_CODE,
                f"plugin-data: total storage {int(total_bytes)} bytes would exceed limit {limit}",
            )
    return entries


def parse_stored_value(node_id: str, key: str, value_json: str) -> Any:
    """存着的那行 JSON → 值；坏了抛。

    Why 坏了要抛而不是当 `null`：把一次数据损坏静默成一个 `null`，客户端会拿它去
    覆盖用户的工作流。外部客户端抛裸错（→ 500），这里保留同一条路。
    """
    try:
        return json.loads(value_json)
    except (TypeError, ValueError) as error:
        logger.error(
            "corrupt plugin storage JSON (node=%s, key=%s)", node_id, key, exc_info=True
        )
        raise PluginStorageCorruptedError(
            500,
            "PLUGIN_STORAGE_CORRUPTED",
            f"Corrupt plugin storage JSON (node={node_id}, key={key}): {error}",
        ) from error


# ── 介质：`<workspace>/plugin-storage.json` ─────────────────────────


class _NodeScope:
    """一个节点的桶。字段名对着外部客户端两张表的列。"""

    __slots__ = ("plugin_id", "revision", "entries")

    def __init__(
        self, plugin_id: str, revision: int, entries: dict[str, str]
    ) -> None:
        self.plugin_id = plugin_id
        self.revision = revision
        # `storage_key → value_json`（原样文本，不解析）。**存文本不存值**：
        # 变更判据比的就是这段文本；存成解析后的值再比会经过一次
        # "我们自己的序列化"，两边都漂。
        self.entries = entries


class PluginStorage:
    """插件数据 KV 服务的 Python 实现。**同一个工作区一个实例**（与 `Vault` 同一处置）。

    Why 实例上带一把内存缓存：写是"读桶 → 改 → 写回"三步，没有缓存的话每次写都要
    重新解析整个文件；而**同一个工作区只能有一个写者**（否则内存副本互相覆盖，
    与 `Vault` docstring 里那句完全一致）。
    """

    def __init__(self, workspace_dir: Path) -> None:
        self._workspace_dir = Path(workspace_dir)
        self._path = self._workspace_dir / PLUGIN_STORAGE_FILE_NAME
        self._scopes: dict[str, _NodeScope] | None = None

    @property
    def path(self) -> Path:
        return self._path

    def _load(self) -> dict[str, _NodeScope]:
        if self._scopes is not None:
            return self._scopes
        scopes: dict[str, _NodeScope] = {}
        try:
            raw = self._path.read_bytes()
        except FileNotFoundError:
            self._scopes = scopes
            return scopes
        except OSError as error:
            # 读不动（权限/占用）：与"文件不在"分开记，但都按空库继续——
            # 见模块头那段"两道防御"。
            logger.error(
                "plugin storage file unreadable at %s: %s", self._path, error, exc_info=True
            )
            self._scopes = scopes
            return scopes
        try:
            parsed = json.loads(raw)
        except ValueError:
            logger.error(
                "plugin storage file is not JSON, starting empty: %s",
                self._path,
                exc_info=True,
            )
            self._scopes = scopes
            return scopes
        nodes = parsed.get("nodes") if isinstance(parsed, Mapping) else None
        if isinstance(nodes, Mapping):
            for node_id, row in nodes.items():
                if not isinstance(row, Mapping):
                    continue
                plugin_id = row.get("pluginId")
                entries = row.get("entries")
                if not isinstance(plugin_id, str) or not isinstance(entries, Mapping):
                    continue
                scopes[node_id] = _NodeScope(
                    plugin_id,
                    _as_int(row.get("revision")),
                    {
                        key: text
                        for key, text in entries.items()
                        if isinstance(text, str)
                    },
                )
        self._scopes = scopes
        return scopes

    def _persist(self) -> None:
        payload = {
            "version": PLUGIN_STORAGE_FILE_VERSION,
            "nodes": {
                node_id: {
                    "pluginId": scope.plugin_id,
                    "revision": scope.revision,
                    "entries": scope.entries,
                }
                for node_id, scope in self._load().items()
            },
        }
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        # 与 `Vault._persist_index` 同一处置：先写临时文件、fsync、再原子改名。
        # 一份被截断的 plugin-storage.json 会让**所有**插件的键一起消失。
        replace_durably(
            self._path,
            lambda handle: handle.write(body),
            tmp_name=f".{os.path.basename(self._path)}.tmp-{uuid.uuid4()}",
        )

    # ── 读 ────────────────────────────────────────────────────────

    def read_bucket(self, node_id: str) -> dict[str, Any]:
        """按 `storage_key` 升序读出一整桶。

        Why 排序是这一层的契约而不是巧合：外部客户端键序的"插入序那一半"直接等于
        它（见模块头）。**Python 侧的 dict 也按这个序插入**，于是 `bucket_keys`
        拿到的那半截才与外部客户端一致。
        """
        scope = self._load().get(node_id)
        if scope is None:
            return {}
        return {
            key: parse_stored_value(node_id, key, scope.entries[key])
            for key in sorted(scope.entries)
        }

    def read(self, node_id: str, plugin_id: str, key: str | None) -> dict[str, Any]:
        """`read`。回 `{nodeId, keys, value?}`。

        三处与外部客户端保持一致：

        - **作用域不在、或插件对不上** → `{nodeId, keys: []}`：一个换了插件的节点
          读到的是空库，不是旧插件留下的值；
        - `keys` 是**全部**键（按 `storage_key` 升序），不是只有一个；
        - `value` 那一键**只在 `key` 给了、且行存在时才写**——行不在时那一键整个消失，
          所以出网体是 `{nodeId, keys}`。**"没这个键"与"没问"在线上长得一样**，
          这是外部客户端的形状。
        """
        scope = self._load().get(node_id)
        if scope is None or scope.plugin_id != plugin_id:
            body: dict[str, Any] = {"nodeId": node_id, "keys": []}
            return body
        keys = sorted(scope.entries)
        body = {"nodeId": node_id, "keys": keys}
        if key is not None:
            text = scope.entries.get(key)
            if text is not None:
                body["value"] = parse_stored_value(node_id, key, text)
        return body

    # ── 写 ────────────────────────────────────────────────────────

    def write(
        self,
        *,
        node_id: str,
        plugin_id: str,
        key: str,
        value: Any = None,
        delete_key: bool = False,
    ) -> dict[str, Any]:
        """`write`。回 `{nodeId, key, keys, totalBytes, revision, changed}`。

        出网体只取前四个（路由那一层剥掉 `revision` / `changed`），**这里六个全回**
        ——外部客户端也是六个，`changed` 是同一个事务里算出来给事件总线用的。

        四条顺序敏感的判据：

        1. **插件名对不上 → 先删掉旧作用域再当新节点建**。
           作用域是"这个节点归哪个插件管"的记录，插件变了它就是过期数据；
        2. **`deleteKey` 那一支一次配额都不判**——删不该被拒；
        3. **键数上限只在"新增一个键"时判**：
           已经 256 个键的桶照常改其中一个；
        4. **`deleteKey` 优先于 `value`**：
           `{key, value: 1, deleteKey: true}` 是**删**，`value` 被忽略。

        Why 全程在一份**副本**上做、成功了才换回内存：外部客户端整段包在一次
        事务里，任一闸抛出就整体回滚——包括开头那句
        "删掉过期作用域"。在原件上改到一半抛掉，会把一次**被拒**写成一次状态变更。
        """
        committed = self._load()
        scopes = dict(committed)
        scope = scopes.get(node_id)
        if scope is not None and scope.plugin_id != plugin_id:
            logger.warning(
                "plugin storage scope for node %s changed plugin (%s -> %s); dropping the old bucket",
                node_id,
                scope.plugin_id,
                plugin_id,
            )
            scope = None
            scopes.pop(node_id, None)
        if scope is None:
            scope = _NodeScope(plugin_id, 0, {})
        else:
            # 桶是可变对象：直接改会隔着一份副本改到已提交的那一份上。
            scope = _NodeScope(scope.plugin_id, scope.revision, dict(scope.entries))
        scopes[node_id] = scope

        bucket = {
            entry_key: parse_stored_value(node_id, entry_key, scope.entries[entry_key])
            for entry_key in sorted(scope.entries)
        }
        changed = False
        if delete_key:
            if key in scope.entries:
                del scope.entries[key]
                bucket.pop(key, None)
                changed = True
        else:
            encoded = serialize_value(value)
            max_value_bytes = value_limit(plugin_id, key)
            if encoded["bytes"] > max_value_bytes:
                raise PluginDataError(
                    400,
                    PLUGIN_VALUE_TOO_LARGE_CODE,
                    f'plugin-data: value for "{key}" is {encoded["bytes"]} bytes (limit {max_value_bytes})',
                )
            if key not in scope.entries and len(scope.entries) >= PLUGIN_STORAGE_MAX_KEYS:
                raise PluginDataError(
                    400,
                    PLUGIN_TOO_MANY_KEYS_CODE,
                    f"plugin-data: too many keys (limit {PLUGIN_STORAGE_MAX_KEYS})",
                )
            previous = scope.entries.get(key)
            bucket[key] = encoded["normalized"]
            total_bytes = plugin_storage_byte_size(bucket)
            max_total_bytes = total_limit(plugin_id, bucket)
            if total_bytes > max_total_bytes:
                raise PluginDataError(
                    400,
                    PLUGIN_TOTAL_TOO_LARGE_CODE,
                    f"plugin-data: total storage {int(total_bytes)} bytes would exceed limit {max_total_bytes}",
                )
            if previous != encoded["json"]:
                scope.entries[key] = encoded["json"]
                changed = True

        revision = scope.revision
        if changed:
            revision += 1
            scope.revision = revision
        self._scopes = scopes
        if changed:
            self._persist()
        keys = bucket_keys(bucket)
        return {
            "nodeId": node_id,
            "key": key,
            "keys": keys,
            "totalBytes": int(plugin_storage_byte_size(bucket)),
            "revision": revision,
            "changed": changed,
        }

    # ── 遗留导入 ──────────────────────────────────────────────────

    def import_legacy(self, buckets: list[dict[str, Any]]) -> int:
        """把 `node.data.pluginStorage` 那袋老数据搬进来。

        **作用域存在就是迁移标记**：搬过一次之后，
        渲染端手里那份旧快照被**整袋忽略**——否则它能把已删掉的键复活。

        三处与外部客户端保持一致：`enforceQuota` 只有显式给 `true` 才算（本路由**不给**）；
        导入行数 > 0 才把 `revision` 加一；插件名对不上时先删旧作用域。

        Why 全程在一份副本上做（与 `write` 同一处置）：外部客户端整批包在一次
        事务里，一个桶序列化不了就整批回滚。
        """
        if not buckets:
            return 0
        scopes = dict(self._load())
        imported = 0
        touched = False
        for legacy in buckets:
            node_id = legacy["nodeId"]
            plugin_id = legacy["pluginId"]
            scope = scopes.get(node_id)
            if scope is not None and scope.plugin_id != plugin_id:
                scopes.pop(node_id, None)
                scope = None
            if scope is not None:
                continue
            entries = encode_bucket(legacy.get("data") or {}, False, plugin_id)
            scope = _NodeScope(plugin_id, 0, {})
            scopes[node_id] = scope
            node_imported = 0
            for entry in entries:
                scope.entries[entry["key"]] = entry["json"]
                node_imported += 1
            if node_imported > 0:
                scope.revision += 1
                imported += node_imported
            touched = True
        self._scopes = scopes
        if touched:
            self._persist()
        return imported


def _as_int(value: Any) -> int:
    """读回来的 `revision`；不是整数就当 0（手改坏的文件不该让整个库读不出来）。"""
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return value
