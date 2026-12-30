"""`GET api/canvas` 冷加载归一化链（读面）的行为钉。

覆盖三类行为：

1. **写盘条件**：GET 冷加载会在特定条件下写盘——id 迁移 / 插件存储迁移 / 项目资产
   修复三条件之一为真时写；文本修复是独立写盘点；尺寸清扫「改了才写」。
2. **回滚与授权**：文本修复写盘失败回滚已创建的 fork 资产；链内写盘携带
   `node-id-migration` 的 systemMutationIntent；repoint 删掉的边不进 `removedEdgeIds`。
3. **读面函数的关键分支**：名字修复、指纹、边改指、插件存储迁移失败推迟。

依赖替身与真实实现同构：资产表、插件存储、持久化回调都只实现被链消费的契约。
"""

from itertools import count
from typing import Any, Callable, Mapping

import pytest

from canvas import cold_load, node_size
from canvas.cold_load import (
    ColdLoadHooks,
    cold_load_normalize,
    migrate_legacy_plugin_storage,
    repoint_edges_away_from_hidden_group_subs,
)
from canvas.models import CanvasFile
from canvas.persistence import stable_canvas_hash
from canvas.protocol import derive_edge_id


class FakeAssets:
    """资产依赖的契约替身：get / list / fork / update / remove / 项目资产物化。"""

    def __init__(self, env: Mapping[str, Any]) -> None:
        self.asset_records: dict[str, Any] = dict(env.get("assetRecords", {}))
        self.existing_assets: list[dict[str, Any]] = [
            dict(asset) for asset in env.get("existingAssets", [])
        ]
        self.materialize: dict[str, Any] = dict(env.get("materialize", {}))
        self.fork_counter = 0
        self.removed: list[str] = []

    async def get(self, asset_id: str) -> Any:
        if asset_id in self.asset_records:
            return self.asset_records[asset_id]
        for asset in self.existing_assets:
            if asset.get("id") == asset_id:
                return asset
        return None

    async def list(self) -> list[Any]:
        return [dict(asset) for asset in self.existing_assets]

    async def fork(self, asset_id: str, name: str) -> Any:
        self.fork_counter += 1
        record = {
            "id": f"fork-{self.fork_counter}",
            "name": name,
            "path": f"/assets/{name}",
            "metadata": {},
        }
        self.existing_assets.append(record)
        return record

    async def update(self, asset_id: str, patch: Mapping[str, Any]) -> Any:
        for index, asset in enumerate(self.existing_assets):
            if asset.get("id") == asset_id:
                next_asset = dict(asset)
                if "metadata" in patch:
                    next_asset["metadata"] = {
                        **(asset.get("metadata") or {}),
                        **patch["metadata"],
                    }
                self.existing_assets[index] = next_asset
                return next_asset
        return None

    async def remove(self, asset_id: str) -> None:
        self.removed.append(asset_id)

    async def materialize_project_asset_reference(
        self, anchor_path: str, *, preferred_asset_id: str
    ) -> Any:
        row = self.materialize.get(anchor_path)
        return None if row is None else row

    def to_asset_info_from_row(self, row: Mapping[str, Any]) -> Any:
        return {"id": row["id"]}


class FakePluginStorage:
    """插件存储的契约替身：先记账、再按配置决定抛不抛。"""

    def __init__(self, import_calls: list[Any], fail: bool) -> None:
        self._import_calls = import_calls
        self._fail = fail

    async def import_legacy(
        self, buckets: list[Any], options: Mapping[str, Any] | None = None
    ) -> None:
        self._import_calls.append(buckets)
        if self._fail:
            raise RuntimeError("fake importLegacy failure")


class _ChainFake:
    """链本体的依赖记录器。persist / 钩子全部记账。"""

    def __init__(self, *, env: Mapping[str, Any] | None = None) -> None:
        self.env = dict(env or {})
        self.assets = FakeAssets(self.env)
        self.persisted: list[CanvasFile] = []
        self.aliases: list[tuple[str, str]] = []
        self.asset_changes: list[Mapping[str, Any]] = []
        self.calls: list[str] = []
        self.orphan_marks: list[str] = []
        self.recovery_seen: dict[str, list[Any]] = {}
        self.trusted: dict[str, str] = {}
        self.import_calls: list[Any] = []
        self.plugin_storage = (
            None
            if self.env.get("noPluginStorage")
            else FakePluginStorage(self.import_calls, self.env.get("pluginStorageFail", False))
        )

    async def persist(self, canvas: CanvasFile) -> None:
        self.calls.append("persist")
        self.persisted.append(canvas)

    def hooks(self) -> ColdLoadHooks:
        def record(name: str) -> Callable[..., Any]:
            def push(*args: Any) -> Any:
                self.calls.append(name)
                return None

            return push

        async def expire(canvas: CanvasFile, first: bool, recovery: dict[str, list[Any]]) -> CanvasFile:
            self.calls.append("expire")
            self.recovery_seen["expire"] = [first, recovery]
            return canvas

        async def sweep_slots(canvas: CanvasFile, sink: list[Any]) -> CanvasFile:
            self.calls.append("sweep_slots")
            sink.append("orphan-1")
            return canvas

        async def heal(canvas: CanvasFile) -> CanvasFile:
            self.calls.append("heal")
            return canvas

        return ColdLoadHooks(
            expire_stale_placeholders=expire,
            sweep_stale_loading_slots_on_load=sweep_slots,
            heal_deterministic_rejection_cards_on_load=heal,
            emit_pre_submit_retries=record("pre_submit_retries"),
            emit_receipt_orphans=record("receipt_orphans"),
            emit_refund_rechecks=record("refund_rechecks"),
            emit_legacy_terminal_recheck=record("legacy_terminal"),
            is_first_cold_load=lambda path: self.calls.append("is_first") is None or True,
            mark_orphan_swept=lambda path: self.orphan_marks.append(path),
            record_node_id_alias=lambda old, new: self.aliases.append((old, new)),
            emit_asset_changed=lambda payload: self.asset_changes.append(payload),
        )

    async def run(
        self,
        parsed: CanvasFile,
        *,
        uuid: Callable[[], str] | None = None,
        previous_cached_path: str | None = None,
        previous_last_persisted_hash: str | None = None,
        hooks: ColdLoadHooks | None = None,
        canonicalize_changed: bool = False,
        baseline_holder: dict[str, Any] | None = None,
    ) -> Any:
        counter = count(1)
        built_hooks = hooks if hooks is not None else self.hooks()
        if canonicalize_changed:
            built_hooks = ColdLoadHooks(
                **{
                    **built_hooks.__dict__,
                    "canonicalize_positions": lambda canvas: {
                        "canvas": {**canvas, "positionsCleaned": True},
                        "changed": True,
                    },
                }
            )
        return await cold_load_normalize(
            parsed,
            file_path=self.env.get("canvasPath", "/ws/canvas.json"),
            assets=self.assets,
            persist=self.persist,
            plugin_storage=self.plugin_storage,
            hooks=built_hooks,
            uuid=uuid or (lambda: f"mock-uuid-{next(counter)}"),
            previous_cached_path=previous_cached_path,
            previous_last_persisted_hash=previous_last_persisted_hash,
            trusted=self.trusted,
            baseline_holder=baseline_holder,
        )


def _text_canvas() -> CanvasFile:
    return {
        "version": 1,
        "mode": "workflow",
        "nodes": [
            {"id": "node-1", "type": "text", "assetId": "text-1"},
            {"id": "node-2", "type": "text", "assetId": "text-1"},
        ],
        "edges": [],
    }


def _plain_canvas() -> CanvasFile:
    return {
        "version": 1,
        "mode": "workflow",
        "nodes": [
            {"id": "plain-1", "type": "group"},
            {"id": "img-1", "type": "image", "assetId": "asset-1"},
        ],
        "edges": [{"id": "plain-1->img-1", "source": "plain-1", "target": "img-1", "type": "derivation"}],
    }


async def test_链_文本修复变更_立即写盘():
    """文本身份修复一旦 changed，就**独立于三条件**立即写盘。"""
    fake = _ChainFake(
        env={
            "existingAssets": [
                {"id": "text-1", "name": "笔记.md", "path": "/x/笔记.md", "metadata": {}}
            ]
        }
    )
    result = await fake.run(_text_canvas())
    assert len(fake.persisted) == 1
    assert result.canvas["nodes"][1]["assetId"] == "fork-1"
    assert result.canvas["nodes"][1]["data"]["name"].endswith(".md")


async def test_链_文本修复写盘失败_回滚已创建资产():
    """persist 抛错 → 回滚已创建的 fork 资产 → 原错误再抛。"""
    fake = _ChainFake(
        env={
            "existingAssets": [
                {"id": "text-1", "name": "笔记.md", "path": "/x/笔记.md", "metadata": {}}
            ]
        }
    )

    async def failing_persist(canvas: CanvasFile) -> None:
        raise OSError("disk full")

    fake.persist = failing_persist
    with pytest.raises(OSError, match="disk full"):
        await fake.run(_text_canvas())
    # 回滚 = 把 fork 出来的资产 remove 掉。
    assert "fork-1" in fake.assets.removed


async def test_链_文本修复写盘与回滚双失败_抛ExceptionGroup():
    """写盘与回滚同时失败：抛 ExceptionGroup，内层是回滚自己的 ExceptionGroup。"""
    fake = _ChainFake(
        env={
            "existingAssets": [
                {"id": "text-1", "name": "笔记.md", "path": "/x/笔记.md", "metadata": {}}
            ]
        }
    )

    async def failing_persist(canvas: CanvasFile) -> None:
        raise OSError("disk full")

    async def failing_remove(asset_id: str) -> None:
        raise OSError("remove failed")

    fake.persist = failing_persist
    fake.assets.remove = failing_remove  # type: ignore[assignment]
    with pytest.raises(ExceptionGroup, match="Text identity repair persistence and rollback failed") as group_info:
        await fake.run(_text_canvas())
    sub = group_info.value.exceptions
    assert any("disk full" in str(item) for item in sub)
    # 第二子是回滚自己的 ExceptionGroup：外层消息是链上的那句，
    # 内层消息是 "Failed to roll back Text repair assets"。
    rollback_group = next(
        item for item in sub if isinstance(item, ExceptionGroup)
    )
    assert str(rollback_group.message) == "Failed to roll back Text repair assets"
    assert any("remove failed" in str(item) for item in rollback_group.exceptions)


async def test_链_三条件写盘_id迁移触发():
    """三条件之一（id 迁移）为真 ⇒ 写盘；同时回写别名与 systemMutationIntent。"""
    fake = _ChainFake()
    canvas = _plain_canvas()
    canvas["nodes"].append({"id": "empty-1", "type": "image"})  # 触发 id 迁移
    result = await fake.run(canvas)
    assert "persist" in fake.calls
    # 别名登记：oldId 与 newId 都真值且不同才登记。
    assert ("empty-1", "mock-uuid-1") in fake.aliases
    intent = result.baseline["systemMutationIntent"]
    assert intent["reason"] == "node-id-migration"
    assert intent["removedNodeIds"] == ["empty-1"]
    assert intent["allowHighBlast"] is True
    assert intent["operationId"] == "mock-uuid-2"
    # 基线存的是解析原样。
    assert result.baseline["filePath"] == "/ws/canvas.json"
    assert result.baseline["canvas"] is canvas


async def test_链_三条件写盘_插件存储迁移触发():
    fake = _ChainFake()
    canvas = _plain_canvas()
    canvas["nodes"].append(
        {"id": "f1", "type": "file", "data": {"pluginId": "comfyui", "pluginStorage": {"a": 1}}}
    )
    await fake.run(canvas)
    assert "persist" in fake.calls
    assert len(fake.import_calls) == 1


async def test_链_三条件写盘_项目资产修复触发():
    fake = _ChainFake(
        env={
            "materialize": {
                ".stardust/project-assets/a.png": {
                    "id": "asset-1",
                    "path": "workspace/a.png",
                    "name": "a.png",
                }
            }
        }
    )
    canvas = _plain_canvas()
    canvas["nodes"][1] = {
        "id": "img-1",
        "type": "image",
        "assetId": "asset-1",
        "data": {"path": ".stardust/project-assets/a.png", "name": "old-a.png"},
    }
    await fake.run(canvas)
    assert "persist" in fake.calls
    # 资产变更广播一条。
    assert fake.asset_changes == [
        {"id": "asset-1", "change": "created", "path": "workspace/a.png", "asset": {"id": "asset-1"}}
    ]


async def test_链_三条件都不满足_不写盘():
    # 三个条件全是 false → 一次 persist 都不该有（尺寸清扫也没有候选）。
    fake = _ChainFake()
    await fake.run(_plain_canvas())
    assert "persist" not in fake.calls


async def test_链_写盘基线回写持有者_persist时已带node_id_migration授权():
    """误拒方向：链内写盘时 persist 回调能从持有者读到 systemMutationIntent，
    且 reason 是 "node-id-migration" + allowHighBlast——**不是** E5
    mergeSystemMutationIntent 的默认值 "storage-migration"（那个不在 high-blast
    清单里，可疑大删会被误拒成 409）。

    链把 intent 回写到服务字段 `coldLoadPersistenceBaseline`，persistCanvas 在写盘时
    读同一个字段（`filePath` 相同才取 intent）。
    """
    fake = _ChainFake()
    holder: dict[str, Any] = {}
    seen_in_persist: list[Any] = []
    original_persist = fake.persist

    async def persist_spy(canvas: CanvasFile) -> None:
        # 模拟服务侧 persistCanvas 读字段：此刻字段里必须已有回写的 intent。
        seen_in_persist.append(
            holder.get("coldLoadPersistenceBaseline", {}).get("systemMutationIntent")
        )
        await original_persist(canvas)

    fake.persist = persist_spy
    canvas = _plain_canvas()
    canvas["nodes"].append({"id": "empty-1", "type": "image"})
    await fake.run(canvas, baseline_holder=holder)

    intent = holder["coldLoadPersistenceBaseline"]["systemMutationIntent"]
    assert intent["reason"] == "node-id-migration"
    assert intent["allowHighBlast"] is True
    assert intent["removedNodeIds"] == ["empty-1"]
    # persist 回调执行那一刻就读得到——链内写盘发生在 finally 清理之前。
    assert seen_in_persist == [intent]
    assert holder["coldLoadPersistenceBaseline"]["filePath"] == "/ws/canvas.json"


async def test_链_写盘基线_removedEdgeIds不含repoint删掉的边():
    """误放方向：baseline 的 removedEdgeIds 只差出「迁移改名的边」，不含 repoint
    在归一化那一步就删掉的边（差集基于 step 3 之后的 `beforeNodeIdMigration.edges`）。

    若把 persist 时的差集（normalizedRemovedEdgeIds）拿来自授权，repoint 删边
    那一格会被误认领——应回 409。
    """
    fake = _ChainFake()
    holder: dict[str, Any] = {}
    canvas: CanvasFile = {
        "version": 1,
        "mode": "workflow",
        "nodes": [
            {"id": "n1", "type": "image", "assetId": "asset-1"},
            # h2 / main1 必须带 assetId：asset-backed 却没有 assetId 本身就会触发
            # id 迁移，会抢掉 uuid 编号。
            {"id": "h2", "type": "image", "assetId": "asset-2", "groupId": "g2", "meta": {"hidden": True}},
            {"id": "main1", "type": "image", "assetId": "asset-3", "groupId": "g2"},
            {"id": "empty-1", "type": "image"},
        ],
        "edges": [
            # repoint：h2 改指到 main1 → source == target → 整条删掉。
            {"id": "h2->main1", "source": "h2", "target": "main1", "type": "derivation"},
            # 迁移：empty-1 换 uuid → 边 id 重推，旧 id 进 removedEdgeIds。
            {"id": "empty-1->n1", "source": "empty-1", "target": "n1", "type": "derivation"},
        ],
    }
    result = await fake.run(canvas, baseline_holder=holder)

    intent = holder["coldLoadPersistenceBaseline"]["systemMutationIntent"]
    assert intent["removedEdgeIds"] == ["empty-1->n1"]
    assert "h2->main1" not in intent["removedEdgeIds"]
    # 对照：迁移后的画布上，repoint 删掉的边确实没了（行为自洽）。
    assert result.canvas["edges"] == [
        {
            "id": "mock-uuid-1->n1",
            "source": "mock-uuid-1",
            "target": "n1",
            "type": "derivation",
        }
    ]


async def test_链_位置归一化单改_不写盘():
    # 三条件里**没有** positionCanonicalization.changed——读侧只把归一化后的画布
    # 还给渲染端，不写盘（写侧不在这条链上）。
    fake = _ChainFake()
    result = await fake.run(_plain_canvas(), canonicalize_changed=True)
    assert "persist" not in fake.calls
    assert result.canvas.get("positionsCleaned") is True


async def test_链_尺寸清扫_改了才写盘():
    # 尺寸清扫是链里第三个写盘点，独立于三条件：changedCount > 0 才 persist。
    fake = _ChainFake(
        env={"assetRecords": {"asset-1": {"id": "asset-1", "metadata": {"width": 720, "height": 1280}}}}
    )
    canvas = _plain_canvas()
    canvas["nodes"][1]["size"] = {"width": 350, "height": 350}
    result = await fake.run(canvas)
    assert len(fake.persisted) == 1
    assert result.canvas["nodes"][1]["size"] == {"width": 197, "height": 350}
    assert result.cached_canvas_swept_for_sizes is True


async def test_链_尺寸清扫_没候选不写盘():
    fake = _ChainFake()
    result = await fake.run(_plain_canvas())
    assert "persist" not in fake.calls
    assert result.cached_canvas_swept_for_sizes is True


async def test_链_cached_canvas_swept_for_sizes_有默认尺寸节点为False():
    # 有默认尺寸的媒体节点 ⇒ cachedCanvasSweptForSizes 为 False。
    fake = _ChainFake()
    canvas = _plain_canvas()
    canvas["nodes"][1]["size"] = {"width": 350, "height": 350}
    result = await fake.run(canvas)
    assert result.cached_canvas_swept_for_sizes is False


async def test_链_last_persisted_hash_两分支():
    # lastPersistedHash = 位置变了 && 这次冷加载没写过盘 ? hash(parsed) : hash(canvas)。
    fake = _ChainFake()
    parsed = _plain_canvas()
    # 分支 1：位置变了 && 这次冷加载没写过盘（缓存的路径对不上）→ hash(parsed)。
    result = await fake.run(parsed, canonicalize_changed=True, previous_cached_path="/other/canvas.json")
    assert result.last_persisted_hash == stable_canvas_hash(parsed)
    # 分支 2：位置没变 → hash(canvas)。
    result2 = await fake.run(_plain_canvas())
    assert result2.last_persisted_hash == stable_canvas_hash(result2.canvas)


async def test_链_E8钩子按序调用():
    # 步序：expire → sweepSlots → heal → 尺寸清扫 → firstColdLoad 时
    # pre_submit_retries → markOrphanSwept → 三个广播。
    fake = _ChainFake()
    await fake.run(_plain_canvas())
    assert fake.calls.index("expire") < fake.calls.index("sweep_slots") < fake.calls.index("heal")
    assert "pre_submit_retries" in fake.calls
    assert fake.orphan_marks == ["/ws/canvas.json"]
    assert "receipt_orphans" in fake.calls
    assert "refund_rechecks" in fake.calls
    # recovery 是同一个可变对象在 expire / sweep_slots / 收尾广播之间贯通：
    # expire 拿到的字典，事后能看到 sweep_slots 塞进来的 orphan（引用贯通）。
    assert fake.recovery_seen["expire"][0] is True
    assert fake.recovery_seen["expire"][1]["receiptOrphans"] == ["orphan-1"]


# ── 读面函数的关键分支 ────────────────────────────────────────────────


def test_reconcile_只动默认尺寸_不动用户尺寸():
    # 当前尺寸与类型默认尺寸不同 ⇒ 用户尺寸，不动；等于默认尺寸 ⇒ 按资产比例重算。
    assert node_size.reconcile_node_size("image", {"width": 300, "height": 200}, 1920, 1080) is None
    assert node_size.reconcile_node_size("text", {"width": 350, "height": 500}, 1920, 1080) is None
    assert node_size.reconcile_node_size("image", {"width": 350, "height": 350}, 1920, 1080) == {
        "width": 350,
        "height": 197,
    }


def test_repair_name_复现固定摘要():
    # 修复名 = 原名去扩展 + ` (canvas-<sha256前64>)` + 扩展。
    assert (
        cold_load.repair_name({"name": "笔记.md", "path": "/x/笔记.md"}, "node-1")
        == "笔记 (canvas-35971be6e9bb024a895582fe0e42e04848a86da550aaef0fccbfba86f99f617d).md"
    )


def test_repair_name_win32尾点语义():
    # `win32.parse("README.")` → {name:"README", ext:"."}——结尾的点是扩展名，
    # 不是被剥掉（`ntpath.splitext` 会给 ("README.", "")，差一个点，必须手写）。
    assert cold_load.repair_name({"name": "README."}, "node-1") == (
        "README (canvas-35971be6e9bb024a895582fe0e42e04848a86da550aaef0fccbfba86f99f617d)."
    )


def test_repair_name_unsafe_被拒():
    # `assert_safe_repair_filename` 的安全网。
    with pytest.raises(ValueError, match="Unsafe Text repair filename"):
        cold_load.assert_safe_repair_filename("../evil.md")
    with pytest.raises(ValueError, match="Unsafe Text repair filename"):
        cold_load.assert_safe_repair_filename("a/b.md")


def test_指纹_紧凑JSON():
    # 指纹 = `JSON.stringify([pluginId, data])`——无空白。
    bucket = {"pluginId": "comfyui", "data": {"a": 1}}
    assert cold_load.legacy_plugin_storage_fingerprint(bucket) == '["comfyui",{"a":1}]'


def test_边改指_出处边原样保留():
    # 出处（provenance）边不参与改指。
    edges = [{"id": "n2->n3", "source": "n2", "target": "n3", "type": "derivation"}]
    nodes = [
        {"id": "n2", "type": "image", "assetId": "asset-1"},
        {"id": "n3", "type": "image", "data": {"referenceImageIds": ["asset-1"]}},
    ]
    assert repoint_edges_away_from_hidden_group_subs(edges, nodes, None) == edges


def test_边改指_改指后自环丢弃():
    # 改指后 source == target 的边整条丢弃。
    edges = [{"id": "h2->main1", "source": "h2", "target": "main1", "type": "derivation"}]
    nodes = [
        {"id": "h2", "type": "image", "groupId": "g2", "meta": {"hidden": True}},
        {"id": "main1", "type": "image", "groupId": "g2"},
    ]
    assert repoint_edges_away_from_hidden_group_subs(edges, nodes, None) == []


def test_边改指_改端点重推id():
    # 端点变了 ⇒ 边 id 按新端点重推。
    edges = [{"id": "n1->h1", "source": "n1", "target": "h1", "type": "derivation"}]
    nodes = [
        {"id": "n1", "type": "image"},
        {"id": "h1", "type": "image", "groupId": "g2", "meta": {"hidden": True}},
        {"id": "main1", "type": "image", "groupId": "g2"},
    ]
    [edge] = repoint_edges_away_from_hidden_group_subs(edges, nodes, None)
    assert edge["id"] == derive_edge_id("n1", "main1")
    assert edge["target"] == "main1"


async def test_插件存储迁移_冷加载失败推迟():
    # cold-load 分支 importLegacy 抛错 → 记指纹进 trusted、画布原样保留
    # （changed: false）——迁移失败不丢数据。
    import_calls: list[Any] = []
    trusted: dict[str, str] = {}
    canvas: CanvasFile = {
        "version": 1,
        "mode": "workflow",
        "nodes": [
            {"id": "f1", "type": "file", "data": {"pluginId": "comfyui", "pluginStorage": {"a": 1}}}
        ],
        "edges": [],
    }
    result = await migrate_legacy_plugin_storage(
        canvas,
        plugin_storage=FakePluginStorage(import_calls, fail=True),
        trusted=trusted,
        canvas_path="/ws/canvas.json",
        provenance="cold-load",
    )
    assert result["changed"] is False
    assert result["canvas"] is canvas
    assert trusted == {"/ws/canvas.json\0f1": '["comfyui",{"a":1}]'}
