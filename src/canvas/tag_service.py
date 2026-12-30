"""标签名册的**服务层**：CAS + 改一处名册 + 存一次盘。

服务六条路由（本文件四条，另两条在别处）。判据在 `tag_registry` 里，这一层只做三件事：

1. **取当前名册**（缺就种子化并落盘）；
2. **跑一次改动**（改动自己带 CAS 与逐条拒绝）；
3. **把新名册整份落盘**——一次 `replace_durably`，成功与失败都是整册级别的。

## 为什么"每次改都 +1"而不是逐条 CRUD

名册是一份**带 `revision` 的整体**（`mutateRegistry` 的 `{...registry,
revision: registry.revision + 1, tags: changed.tags}`）。客户端
拿到 revision、改完带回来，对不上就吃 409。逐条 CRUD 做不到这件事：两个客户端
同时改两个不同的标签，谁都看不见谁把整份名册覆盖了。

## 全是同步的（**不 `await`**）

四个方法没有一处让出事件循环，所以"读 → 算 → 写"在事件循环里天然是原子的
——并发的那两条请求不可能在半路插进来。这不是省事：`Vault` 带着内存状态，
一进 `to_thread` 就有两个线程同时改同一份内存的风险（`service.py` 里
"建资产这一句不走 `asyncio.to_thread`"那条注释是同一个理由）。

⚠️ 一条**已知的**外部可见反例，写在 `reorder_tags` 的 docstring 里：排序的**应答**
是入参顺序，而**下一次读**会把颜色与关键字**重新归组**。这两处输出本来就不一致，
别试图对齐。
"""

import logging
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence
from uuid import uuid4

from .value_semantics import trim_text
from .tag_registry import (
    CANVAS_TAG_COLOR_NOT_APPLICABLE_CODE,
    CANVAS_TAG_COLOR_NOT_APPLICABLE_MESSAGE,
    CANVAS_TAG_COLOR_NOT_DELETABLE_CODE,
    CANVAS_TAG_COLOR_NOT_DELETABLE_MESSAGE,
    CANVAS_TAG_COLOR_UNSUPPORTED_CODE,
    CANVAS_TAG_COLOR_UNSUPPORTED_MESSAGE,
    CANVAS_TAG_FIELDS_REQUIRED_CODE,
    CANVAS_TAG_FIELDS_REQUIRED_MESSAGE,
    CANVAS_TAG_NAME_REQUIRED_CODE,
    CANVAS_TAG_NAME_REQUIRED_MESSAGE,
    CANVAS_TAG_NAME_TOO_LONG_CODE,
    CANVAS_TAG_NAME_TOO_LONG_MESSAGE,
    CANVAS_TAG_ORDER_INCOMPLETE_CODE,
    CANVAS_TAG_ORDER_INCOMPLETE_MESSAGE,
    KEYWORD_TAG_ID_PREFIX,
    ORDER_MODE_CUSTOM,
    CanvasTagDuplicateNameError,
    CanvasTagNotFoundError,
    CanvasTagRegistryNotInitializedError,
    CanvasTagRequestRejectedError,
    CanvasTagRevisionConflictError,
    get_canvas_tag_known_names,
    is_canvas_color_tag,
    is_canvas_tag_color,
    is_valid_canvas_tag_order,
    order_canvas_tags_by_default_color,
    parse_persisted_registry,
    seed_tag_registry,
    validate_canvas_tag_name,
)
from .vault import TAG_IDS_METADATA_KEY, Vault, metadata_tag_ids, parse_metadata

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TagDeletion:
    """删一个标签的三样产出。

    `updated_assets` 是 **`{id, tagIds}`** 的列表，**不是整行**：调用方要的是"这些行
    现在挂着哪些标签"（渲染端拿它就地刷新那几个节点）。另有一份 `updatedRows`
    （整行 + `updated_at`）**不出网**，只喂事件总线——而那条广播在本仓库没有对应物，
    所以那一份也不搬。
    """

    registry: dict[str, Any]
    affected_asset_ids: list[str]
    updated_assets: list[dict[str, Any]]


@dataclass(frozen=True)
class TagMutation:
    """一次改动的两样产出：**新名册**与**被改的那一条**。

    `mutateRegistry` 回的正是 `{registry, tag}`，控制器的
    `POST` / `PATCH` 直接把这两样摊进出网体。做成一个对象而不是二元组：两个字段
    都可能是 dict，"第 0 个是名册"这种约定迟早会被读反。
    """

    registry: dict[str, Any]
    # 排序那一格没有"被改的那一条"（回的是 `{registry}`）。
    tag: dict[str, Any] | None


def _assert_revision(registry: Mapping[str, Any], revision: Any) -> None:
    """CAS。（`assertRevision`）

    相等就放行；不等抛 **409 且带上服务端此刻的 revision**——客户端拿它重试
    （先刷新再重放）。这里**没有**"大于才拒"这类优化：判据是等值，多一个方向
    就多一种客户端猜不到的拒绝。
    """
    if registry.get("revision") == revision:
        return
    raise CanvasTagRevisionConflictError(int(registry.get("revision", 0)))


def _assert_unique_name(
    registry: Mapping[str, Any], name: str, exclude_id: str | None = None
) -> None:
    """重名判据。（`assertUniqueName`）

    比的是**已知名**而不是 `name` 字段（`get_canvas_tag_known_names`）：没有名字的
    预置色标签认的是 i18n 回退名（人物 / 场景 / …）。不这么判的话，"人物"这个
    关键字标签能和 `color:red` 并存，名册里就出现了两个叫"人物"的东西。

    `exclude_id` 是"改成自己现在的名字"那一格——不算撞名（那里传的正是 id）。
    """
    for tag in registry.get("tags", []):
        if exclude_id is not None and tag.get("id") == exclude_id:
            continue
        if name in get_canvas_tag_known_names(tag):
            raise CanvasTagDuplicateNameError(str(tag.get("id")))


def _validate_name(value: str) -> str:
    """名字校验；**回 trim 之后的那一份**。（`validateName`）

    回的是 trimmed——调用方拿它当新的 `name` 存。存"两侧带空白"的名字会让
    `assertUniqueName` 的等值判（`" A" != "A"`）漏掉重名。
    """
    invalid = validate_canvas_tag_name(value)
    if invalid == "required":
        raise CanvasTagRequestRejectedError(
            CANVAS_TAG_NAME_REQUIRED_CODE, CANVAS_TAG_NAME_REQUIRED_MESSAGE
        )
    if invalid == "too-long":
        raise CanvasTagRequestRejectedError(
            CANVAS_TAG_NAME_TOO_LONG_CODE, CANVAS_TAG_NAME_TOO_LONG_MESSAGE
        )
    # 回体用的是 `trim_text` 之后的那一份。
    # 回的就是 trim 之后的那一份。`\ufeff` 会先被判 `required`（400），
    # 而 `\u0085abc` **原样存**、`strip()` 会存成 `"abc"`（同一次改名两个答案）。
    return trim_text(value)


class CanvasTags:
    """一个工作区的标签名册：唯一写者（`Vault` 是它的存储面）。

    单写者前提与 `Vault` / `Canvas` 同一句话：这个实例是名册的唯一写者，
    没有外部写者，所以不做乐观锁以外的任何并发控制。
    """

    def __init__(self, vault: Vault) -> None:
        self._vault = vault

    def rebind(self, vault: Vault) -> None:
        """就地换资产库（画布工作区切换用；**同一个对象**）。

        Why 必须"就地换"、不能"换一个新对象"：
        `create_app` 里**六条 tag 路由**（`GET tag-registry`／`POST tags`／`PATCH tags/{id}`／
        `PUT tags/order`／`GET tags/{id}/impact`／`DELETE tags/{id}`）用的是**闭包捕获的
        本地 `tags`**，`app.state.canvas_tags_service` 那一个键**没有任何消费者读**
        （全仓 grep：只有赋值、清单、换绑三处）。原来的写法"换绑 `app.state` 一个新对象"
        对真实消费者是**空转**——而 `Canvas.rebind` 已经把旧库关掉
        （`store.close()`）⇒ 六条路由攥着**已关闭的库**，一刀切下去全断：
        `sqlite3.ProgrammingError: Cannot operate on a closed database`，且**切回原格
        也不恢复**（一坏到底）。

        就地换之后闭包那条读法与 `app.state` 那条读法**一起走**——与
        `Canvas.rebind` 同一款治法（同一个病、同一个药，见它的 docstring）。

        本对象的全部可变状态就是 `_vault` 这一格，所以这一跳就是"换那一格"。
        """
        self._vault = vault

    # ── 读（`getRegistry`）───────────────────────────────────────

    def get_registry(self) -> dict[str, Any]:
        """当前名册；**没有就种子化并落盘**。（`getRegistry`）

        三句：读 `workspace_meta` → 有就解析；没有就进写锁，**再读一次**，
        还是没有就从**工作区外面**的 `hubRoot()/canvas/tag-registry.json` 迁移一次，
        然后 `INSERT OR IGNORE` 落盘、再把落下去的读回来。

        **三处取舍**：

        1. **二次读省掉了。** 写锁里那句防的是"I/O 期间别的写者插进来"；
           本实现这条路**全同步**、中间没有让出点，二次读恒等于第一次（删掉一个空转，
           不是删掉一道闸）。
        2. **迁移没有对应物。** 工作区外面那份 `canvas-tag-registry.json` 在本实现不存在
           （`resolveCanvasTagRegistryFile`），所以 `migrated` 就是
           种子——"那个文件 ENOENT 时回种子"是同一个结果。
        3. **落盘用的是整份 `vault.json` 替换**，不是往 KV 表里 `INSERT OR IGNORE`。

        最后**把写下去的读回来再出网**（读回来再出网是自检的一部分）：
        顺带是一次自检——种子的形状必须过得了 `parse_persisted_registry`，
        过不了就该当场 500，而不是把一份存进去又读不出来的东西发给客户端。
        """
        raw = self._vault.canvas_tags()
        if raw is not None:
            return parse_persisted_registry(raw)
        self._vault.set_canvas_tags(seed_tag_registry())
        return self.read_registry()

    def read_registry(self) -> dict[str, Any]:
        """**严格**读：没有那一行就 500。（`readRegistry`）

        与 `get_registry` 的分工：`get_registry` 会**种子化**，
        这个只读、缺了就抛 `CanvasTagRegistryNotInitializedError`。

        ⚠️ **本文件这四条路由都走 `get_registry`，到不了这一格**；到得了它的是
        `deleteTag` / `updateAssetTags` 那几条直接 `readRegistry(db)` 的路。
        留着它是为了那三条，不是因为本文件用得上。
        """
        raw = self._vault.canvas_tags()
        if raw is None:
            raise CanvasTagRegistryNotInitializedError(
                "Canvas tag registry is not initialized"
            )
        return parse_persisted_registry(raw)

    # ── 建（`createTag`）──────────────────────────────────────────

    def create_tag(self, *, name: str, revision: int) -> TagMutation:
        """建一个**关键字**标签。（`createTag`）

        ⚠️ **`kind:"keyword"` 那道闸不在这一层**：服务层本可以再判一次，
        但它**到不了**——`CreateCanvasTagDto.kind` 上挂着
        `@IsIn(["keyword"])`，全局 `ValidationPipe`
        在进控制器之前就把它拒了。所以那道闸落在**边界层**
        （`server/app.py` 的 `_extract_create_tag_request`），消息用固定那一句。
        **这里不再重复判一次**——重复判只会让人以为服务层也守得住。

        `orderMode === "default"` 时整册按默认色序重排：
        新建的关键字标签落在七个预置色之后。`custom` 时追加在**末尾**——用户
        排过的序不因为建了一个标签就重排。
        """
        def change(registry: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
            _assert_revision(registry, revision)
            validated_name = _validate_name(name)
            _assert_unique_name(registry, validated_name)
            tag: dict[str, Any] = {
                # `keyword:${randomUUID()}`。形状与 `crypto.randomUUID()`
                # 一致（8-4-4-4-12 小写十六进制），换一个实现就换了 id 的形状。
                "id": f"{KEYWORD_TAG_ID_PREFIX}{uuid4()}",
                "kind": "keyword",
                "name": validated_name,
            }
            tags = [*registry["tags"], tag]
            if registry["orderMode"] == "default":
                tags = order_canvas_tags_by_default_color(tags)
            return tags, tag

        return self._mutate(change)

    # ── 改（`updateTag`）─────────────────────────────────────────

    def update_tag(
        self,
        tag_id: str,
        *,
        revision: int,
        name: str | None = None,
        color: str | None = None,
    ) -> TagMutation:
        """改一条标签的名字或颜色。（`updateTag`）

        `name` / `color` 的 `None` 表示**这个字段没给**（不是"给了 null"）：
        DTO 上两个字段都挂着 `@ValidateIf(v => v !== undefined)`，显式 `null`
        过不了 `@IsString()`，在边界层就是 400。所以到得了这一层的只有"字符串"
        与"没给"两种。

        判据的**顺序**是承重的：

        1. CAS → 409；
        2. 找标签 → 404；
        3. 两个字段都没给 → 400；
        4. 名字校验 → 400（**只在给了名字时**）；
        5. 重名 → 409（**只在给了名字时**，且排除自己）；
        6. 给关键字标签改色 → 400；
        7. 颜色不在调色板里（**只在颜色标签上**）→ 400。

        第 3 排在 4、5 之前，第 5 排在 6 之前——反过来的话，"既没名字又改色"
        会先吃 400 而不是"字段必填"，"撞名 + 给关键字改色"会先吃颜色的 400。

        `legacyNameKey`：**给了名字就清掉**。留着它，读回来的
        `name` 会被 i18n 名字盖回去（渲染端按 `legacyNameKey` 解析），"改名"等于没改。
        """
        def change(registry: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
            _assert_revision(registry, revision)
            current = _find_tag(registry, tag_id)
            if name is None and color is None:
                raise CanvasTagRequestRejectedError(
                    CANVAS_TAG_FIELDS_REQUIRED_CODE, CANVAS_TAG_FIELDS_REQUIRED_MESSAGE
                )
            # `request.name === void 0 ? current.name : this.validateName(...)`——
            # 没给名字时**原样取用**存储里那一份（可能根本没有这个键）。
            next_name = current.get("name") if name is None else _validate_name(name)
            if name is not None:
                _assert_unique_name(registry, next_name, exclude_id=tag_id)
            if color is not None and not is_canvas_color_tag(current):
                raise CanvasTagRequestRejectedError(
                    CANVAS_TAG_COLOR_NOT_APPLICABLE_CODE,
                    CANVAS_TAG_COLOR_NOT_APPLICABLE_MESSAGE,
                )
            next_color = current.get("color") if color is None else color
            if current["kind"] == "color" and (
                not isinstance(next_color, str) or not is_canvas_tag_color(next_color)
            ):
                raise CanvasTagRequestRejectedError(
                    CANVAS_TAG_COLOR_UNSUPPORTED_CODE, CANVAS_TAG_COLOR_UNSUPPORTED_MESSAGE
                )
            tag: dict[str, Any] = {"id": current["id"], "kind": current["kind"]}
            if current["kind"] == "color":
                tag["color"] = next_color
            if next_name is not None:
                tag["name"] = next_name
            legacy_name_key = current.get("legacyNameKey") if name is None else None
            if legacy_name_key is not None:
                tag["legacyNameKey"] = legacy_name_key
            tags = [tag if candidate["id"] == tag_id else candidate for candidate in registry["tags"]]
            if registry["orderMode"] == "default":
                tags = order_canvas_tags_by_default_color(tags)
            return tags, tag

        return self._mutate(change)

    # ── 排序（`reorderTags`）─────────────────────────────────────

    def reorder_tags(self, tag_ids: Sequence[str], *, revision: int) -> dict[str, Any]:
        """整册按入参重排，并把 `orderMode` 置成 `custom`。（`reorderTags`）

        入参必须是**当前全部标签的一个排列**（`isValidCanvasTagOrder`）
        ——写下去的 `tags` 是 `tagIds.map(id => byId.get(id))`，一个不认识的 id 会往
        名册里塞一个空、一个漏掉的 id 会让那条标签从名册里**消失**。

        ⚠️ **应答与下一次读不是同一份顺序，这是有意的**：这里回的是内存里那份
        （入参顺序），而**读**那一层走 `normalizeV2Registry`，`custom` 序会按
        "颜色在前、补回来的预置色居中、关键字在后"**重新归组**。
        把一个关键字排在两个颜色中间：应答是那个顺序，下一次 GET 不是。
        **不要"修"成一致**——应答是给发起方看的回执，读是给渲染端看的名册。
        """
        def change(registry: dict[str, Any]) -> tuple[list[dict[str, Any]], None]:
            _assert_revision(registry, revision)
            if not is_valid_canvas_tag_order(list(tag_ids), registry):
                raise CanvasTagRequestRejectedError(
                    CANVAS_TAG_ORDER_INCOMPLETE_CODE, CANVAS_TAG_ORDER_INCOMPLETE_MESSAGE
                )
            by_id = {tag["id"]: tag for tag in registry["tags"]}
            return [by_id[tag_id] for tag_id in tag_ids], None

        return self._mutate(change, order_mode=ORDER_MODE_CUSTOM).registry

    # ── 归属（`getTaggedAssetIds`）────────────────────────────────

    def tagged_asset_ids(self, tag_id: str) -> list[str]:
        """打了这个标签的资产 id。（`getTaggedAssetIds`）

        三句的次序承重：先 `get_registry()`（会种子化，不是 500）→ `_find_tag`（404）
        → 取行 id。**"这个标签是谁"比"有哪些资产打了它"先判**。所以
        `GET tags/:id/impact` 与 `DELETE tags/:id` 在"id 不认识"这一格上都是 **404**，
        而不是"0 个资产"（把打错的 id 报成"影响 0 个地方"，用户会以为删得安全）。

        ⚠️ 第一句是 `get_registry()` 而**不是** `read_registry()`：名册缺失时它**种子化**，
        不是 500。
        """
        registry = self.get_registry()
        _find_tag(registry, tag_id)
        return [row["id"] for row in self._vault.rows_tagged_with(tag_id)]

    # ── 删标签（`deleteTag`）─────────────────────────────────────

    def delete_tag(self, tag_id: str, *, revision: int) -> TagDeletion:
        """删一个标签，**并把归属从每个相关资产行上剥掉**。（`deleteTag`）

        这是六条里**唯一写两处**的一条，也是"名册并进 `vault.json`"那次改判的起因：
        如果这两处拆成两份存储，物理上做不到一起成功或一起失败。
        本实现落在 `Vault.commit_changes`——**一次 `replace_durably`**。

        判据的**顺序**是承重的：

        1. `read_registry()`（严格读）；
        2. CAS → 409；
        3. 标签不存在 → 404；
        4. **颜色标签删不掉 → 400**；
        5. 找行 → 逐行剥掉那个 id → 写新名册 → **一次落盘**。

        第 4 排在剥行之前：颜色标签是七个预置色，**渲染端按 `legacyNameKey` 认它们**。
        删掉一条，"人物"这个色在画布里就没有名字了——而它是
        预置语义，不是用户数据。

        剥的细节：
        `tagIds` 里**所有**该 id 的副本都去掉（不是去掉一个）；去掉之后**一个不剩时把
        `tagIds` 这个键整个删掉**（`delete metadata.tagIds`），不是留一个 `[]`
        ——留空数组意味着"这条打过标签、但一个都不剩"，与"没打过"是两句话。

        回执里的 `updated_assets` 是 **`{id, tagIds}`**——`tagIds` 是**剥过之后**那一份。
        """
        self.get_registry()
        registry = self.read_registry()
        _assert_revision(registry, revision)
        tag = _find_tag(registry, tag_id)
        if tag["kind"] == "color":
            raise CanvasTagRequestRejectedError(
                CANVAS_TAG_COLOR_NOT_DELETABLE_CODE,
                CANVAS_TAG_COLOR_NOT_DELETABLE_MESSAGE,
            )
        updated_rows: list[dict[str, Any]] = []
        updated_assets: list[dict[str, Any]] = []
        for row in self._vault.rows_tagged_with(tag_id):
            metadata = parse_metadata(row.get("metadata"))
            if metadata is None:
                # 防御：`rows_tagged_with` 已经滤掉读不成对象的行，所以这一格到不了。
                # 留着这一句是防御——真到了
                # 这里，"跳过这一行"也比"把它当空元数据写回去"安全。
                logger.warning(
                    "skipping asset row %s while deleting tag %s: metadata is unreadable",
                    row.get("id"),
                    tag_id,
                )
                continue
            remaining = [
                candidate
                for candidate in metadata_tag_ids(metadata)
                if candidate != tag_id
            ]
            if remaining:
                metadata[TAG_IDS_METADATA_KEY] = remaining
            else:
                metadata.pop(TAG_IDS_METADATA_KEY, None)
            updated_rows.append({**row, "metadata": metadata})
            updated_assets.append({"id": row["id"], "tagIds": remaining})

        next_registry = {
            **registry,
            "revision": registry["revision"] + 1,
            "tags": [
                candidate for candidate in registry["tags"] if candidate["id"] != tag["id"]
            ],
        }
        # **一次落盘**：名册 + N 行一起成功或一起失败。
        self._vault.commit_changes(updated_rows, next_registry)
        return TagDeletion(
            registry=next_registry,
            affected_asset_ids=[asset["id"] for asset in updated_assets],
            updated_assets=updated_assets,
        )

    # ── 改动的统一形状（`mutateRegistry`）────────────────────────

    def _mutate(
        self,
        change: Callable[
            [dict[str, Any]], tuple[list[dict[str, Any]], dict[str, Any] | None]
        ],
        *,
        order_mode: str | None = None,
    ) -> TagMutation:
        """读 → 算 → 写，**一次落盘**。（`mutateRegistry`）

        流程：先 `get_registry()`（确保名册存在）→ 严格读 → `change` →
        新名册（revision + 1）→ 写回。

        **`get_registry()` 那一句不能省**：省掉之后，一个还没建过名册的工作区上
        第一次 `POST` 会撞上 `read_registry` 的 500（"is not initialized"），
        而客户端根本没有别的办法把名册建出来（建名册的唯一入口就是这四个路由）。
        `get_registry()` 在事务**外面**——与改动本身分开。

        **改动与落盘是一个整体**：`change` 抛就什么都不写；`set_canvas_tags` 抛就把
        内存撤回去（`Vault` 那一侧负责）。没有"改了一半"的中间态。
        """
        self.get_registry()
        registry = self.read_registry()
        tags, tag = change(registry)
        next_registry = {**registry, "revision": registry["revision"] + 1, "tags": tags}
        if order_mode is not None:
            next_registry["orderMode"] = order_mode
        self._vault.set_canvas_tags(next_registry)
        return TagMutation(registry=next_registry, tag=tag)


def _find_tag(registry: Mapping[str, Any], tag_id: str) -> dict[str, Any]:
    """按 id 找一条标签；找不到 404。（`assertTagExists`）

    返回的是**库里那一份引用**（不是副本）：调用方只读它，写出去的是新造的一个 dict。
    """
    for candidate in registry.get("tags", []):
        if candidate.get("id") == tag_id:
            return candidate
    raise CanvasTagNotFoundError(tag_id)


__all__ = [
    "CanvasTags",
    "TagDeletion",
    "TagMutation",
]
