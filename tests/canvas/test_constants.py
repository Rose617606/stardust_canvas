from canvas import constants as C


# Why: 这些数值是护栏的判据阈值，这里逐个钉成字面量。
# 任何一个被"顺手调优"，护栏的放行/拦截行为就会变，所以断言必须写整值。
def test_shrink_guard_阈值():
    assert C.SHRINK_GUARD_MIN_NODES == 10
    assert C.SHRINK_GUARD_RATIO == 0.5


def test_备份与隔离区上限():
    assert C.MAX_BACKUPS == 10
    assert C.MAX_BACKUP_BYTES == 100 * 1024 * 1024
    assert C.MAX_QUARANTINED_SNAPSHOTS == 5
    assert C.MAX_QUARANTINE_BYTES == 50 * 1024 * 1024
    assert C.STALE_BACKUP_TEMP_AGE_MS == 24 * 60 * 60 * 1000


def test_目录名与临时前缀():
    assert C.BACKUP_DIR_NAME == "canvas-backups"
    assert C.QUARANTINE_DIR_NAME == "rejected"
    assert C.BACKUP_TEMP_PREFIXES == (".tmp-copy-", ".tmp-canvas-backup-")


def test_画布版本与组层级():
    assert C.CANVAS_VERSION == 1
    assert C.GROUP_Z_INDEX == -100


def test_性能红线():
    assert C.MAX_REQUEST_BODY_BYTES == 16 * 1024 * 1024
    assert C.SLOW_SAVE_WARN_MS == 3000
    assert C.SLOW_LOCK_WAIT_WARN_MS == 1000


def test_mode_全集只有两个():
    assert C.CANVAS_MODES == ("freeform", "workflow")


def test_mode_具名常量与空画布默认():
    # Why 钉这两个名字：`empty_canvas()` 的默认值必须写成具名常量
    # `CANVAS_MODE_WORKFLOW`，而不按 `CANVAS_MODES[0]` 的元组位置取值。
    # 断言 `EMPTY_CANVAS_MODE is CANVAS_MODE_WORKFLOW` 钉的是**指向**：以后谁把它改成
    # 另一个具名常量，这里会失败并逼出一次显式决定，而不是又靠位置说话。
    assert C.CANVAS_MODE_FREEFORM == "freeform"
    assert C.CANVAS_MODE_WORKFLOW == "workflow"
    assert C.EMPTY_CANVAS_MODE is C.CANVAS_MODE_WORKFLOW


def test_节点类型全集九个_资产支撑型五个():
    # Why: 断言整条元组而非 len()——只数个数的话，"images" 写错成单数
    # 或者漏掉一个补一个，个数不变、测试照样绿。
    assert C.CANVAS_NODE_TYPES == (
        "image",
        "video",
        "audio",
        "text",
        "file",
        "placeholder",
        "table",
        "group",
        "sticker",
    )
    assert C.ASSET_BACKED_TYPES == ("image", "video", "audio", "text", "file")


def test_边类型只有_derivation():
    assert C.DERIVATION_EDGE_TYPE == "derivation"


def test_投影字段表_18_条_其中停剪_6_条():
    """键表来自共享 JSON（`src/canvas/asset_projected_data_keys.json`）。

    Why 钉整条元组而不只数个数：`prompt` 与 `model_id` 谁被"顺手"改回 `true`，
    用户写的提示词/任务卡就会在保存时消失（P-283/P-286）。
    """
    assert C.ASSET_PROJECTED_DATA_KEY_TABLE and len(C.ASSET_PROJECTED_DATA_KEY_TABLE) == 18
    assert tuple(entry["key"] for entry in C.ASSET_PROJECTED_DATA_KEY_TABLE) == (
        "prompt",
        "description",
        "model",
        "model_id",
        "params",
        "backend",
        "source_tool",
        "cloudTraceId",
        "cloudTaskId",
        "providerTaskId",
        "time",
        "width",
        "height",
        "referenceImageIds",
        "referenceVideoIds",
        "referenceAudioIds",
        "voiceId",
        "lyrics",
    )
    assert C.ASSET_PROJECTED_DATA_KEYS == (
        "description",
        "model",
        "backend",
        "source_tool",
        "cloudTraceId",
        "cloudTaskId",
        "providerTaskId",
        "time",
        "width",
        "height",
        "voiceId",
        "lyrics",
    )


def test_旧多图遗留键保留历史拼写错误_histroy():
    # Why: 遗留键里存的拼写就是 `histroy`。改成"正确"拼写 `history` 会让按老键写下的画布读不到，所以键表按实际拼写钉死。
    assert C.RETIRED_MULTI_IMAGE_DATA_KEYS == (
        "imageIds",
        "primaryImageIndex",
        "imageStatuses",
        "imageErrors",
        "history",
        "activeHistoryIndex",
        "histroy",
    )


def test_瞬时键与冗余对应键():
    assert C.TRANSIENT_DATA_KEYS == ("textRevision", "tableRevision", "assetMissing")
    assert C.REDUNDANT_MIRROR_DATA_KEYS == ("assetId", "cloneOf")


def test_服务端拥有字段():
    assert C.SERVER_OWNER_DATA_KEYS == (
        "generationAttemptId",
        "cloudTaskId",
        "cloudTraceId",
        "providerTaskId",
        "generationTaskReceipt",
        "retryPayload",
        "refundStatus",
        "refundedCredits",
        "refundRecheckedAt",
    )
    # Why 守卫表是**七个键、四个状态**：`errorReason` / `generationStartedAt` /
    # `estimatedRemainingWait*` 是排障要用的，`queue_paused` 更是在途生成的一种状态：
    # 漏了它，**排队中的节点**会被渲染端的旧快照覆写（而它并不属于
    # `ERROR_STATUSES` 那三态——那是另一个概念）。
    assert C.GUARDED_GENERATION_STATUSES == (
        "error",
        "recoverable_error",
        "status_unknown",
        "queue_paused",
    )
    assert C.GUARDED_GENERATION_DATA_KEYS == (
        "status",
        "error",
        "errorMessage",
        "errorReason",
        "generationStartedAt",
        "estimatedRemainingWaitSeconds",
        "estimatedRemainingWaitMinutes",
    )


def test_错误状态全集():
    assert C.ERROR_STATUSES == ("error", "recoverable_error", "status_unknown")


def test_第一道闸_issue_上限():
    # Why: 校验最多只收集 5 条 issue 就收手——调用方只需要"被拒 +
    # 大致原因"，而一份彻底损坏的画布能产出成千上万条。与其余常量一样，
    # 唯一定义处在 constants.py，validate.py 只导入。
    assert C.MAX_ISSUES == 5
