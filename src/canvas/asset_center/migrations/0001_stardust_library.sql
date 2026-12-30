-- Stardust 资产中心库 · v1 初始库结构。
--
-- 用一个事务化迁移直接建出最终结构。库级 pragma（WAL / foreign_keys /
-- busy_timeout）归连接层管理；本文件只负责对象定义。
--
-- 约定：id 一律是 UUIDv7 字符串，时间戳一律是 Unix 毫秒。
-- 资产中心使用全局单库，不设库（library）容器；实体附件的 blob 平铺存放在
-- `attachments/<attachment_id>.<ext>` 路径下。

-- ── entities ────────────────────────────────────────────────────────
-- 实体主表：单表配合 `type` 多态；`description` 存客观描述（参与搜索），
-- 用户私人备注不写入 schema。软删看 `deleted_at`，从回收站清空看 `recycled_at`。
-- `use_count` 是物化出来的计数器，供列表按使用次数排序。
CREATE TABLE entities (
  id             TEXT PRIMARY KEY,
  type           TEXT NOT NULL CHECK (type IN ('character', 'scene', 'style_pack', 'prop', 'custom')),
  name           TEXT NOT NULL,
  description    TEXT NOT NULL DEFAULT '',
  schema_json    TEXT NOT NULL DEFAULT '{}',
  metadata_json  TEXT NOT NULL DEFAULT '{}',
  use_count      INTEGER NOT NULL DEFAULT 0,
  created_at     INTEGER NOT NULL,
  updated_at     INTEGER NOT NULL,
  deleted_at     INTEGER,
  recycled_at    INTEGER,
  embedding      BLOB
);

CREATE INDEX idx_entities_type ON entities(type)
  WHERE deleted_at IS NULL;
CREATE INDEX idx_entities_recycle ON entities(recycled_at)
  WHERE recycled_at IS NOT NULL;
CREATE INDEX idx_entities_use_count ON entities(use_count DESC)
  WHERE deleted_at IS NULL;

-- ── entity_attachments ──────────────────────────────────────────────
-- 实体附件清单：附件直接挂在实体上（不经过版本层），实体删除时级联删除。
-- `original_filename` 保存用户上传时的文件名，参与搜索；
-- `meta_json` 保存每个附件的 caption / tags / prompt。
CREATE TABLE entity_attachments (
  id                 TEXT PRIMARY KEY,
  entity_id          TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
  kind               TEXT NOT NULL CHECK (kind IN ('image', 'video', 'audio', 'text', 'document')),
  blob_path          TEXT NOT NULL,
  original_filename  TEXT NOT NULL,
  byte_size          INTEGER NOT NULL,
  ord                INTEGER NOT NULL DEFAULT 0,
  meta_json          TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX idx_attachments_entity ON entity_attachments(entity_id, ord);

-- ── workspace_entity_refs ───────────────────────────────────────────
-- 工作区对实体的引用（并非实体之间的关系图）。
-- `workspace_path` 存工作区绝对路径；物化目录位于
-- `<ws>/.stardust/materialized-entities/<entity_id>/` 下。
CREATE TABLE workspace_entity_refs (
  workspace_path    TEXT NOT NULL,
  entity_id         TEXT NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
  materialize_path  TEXT NOT NULL,
  materialized_at   INTEGER NOT NULL,
  PRIMARY KEY (workspace_path, entity_id)
);

CREATE INDEX idx_refs_entity ON workspace_entity_refs(entity_id);

-- ── entity_suggestions ──────────────────────────────────────────────
-- Agent 草稿区：Agent 不直接写 entities，只在此处建建议，等用户采纳或驳回。
-- 采纳时，`resolved_entity_id` 指向新建的实体行。
CREATE TABLE entity_suggestions (
  id                    TEXT PRIMARY KEY,
  suggested_json        TEXT NOT NULL,
  source                TEXT NOT NULL CHECK (source IN ('chat', 'batch_ai_onboarding')),
  source_chat_id        TEXT,
  source_agent_call_id  TEXT,
  status                TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'rejected', 'expired')),
  created_at            INTEGER NOT NULL,
  resolved_at           INTEGER,
  resolved_entity_id    TEXT REFERENCES entities(id)
);

CREATE INDEX idx_suggestions_pending ON entity_suggestions(created_at DESC)
  WHERE status = 'pending';
