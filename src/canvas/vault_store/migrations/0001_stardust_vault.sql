-- Stardust 工作区索引库 · v1 初始库结构。
--
-- 用一个事务化迁移直接建出最终结构：不留历史补丁，也不在中途重建。
-- 连接级 pragma（WAL / foreign_keys / busy_timeout）归 store 管理；本文件只负责对象定义。

-- ── assets ──────────────────────────────────────────────────────────
-- 工作区里每个被索引的文件占一行。`path` 存工作区相对的 POSIX 路径（唯一占位）；
-- `id` 在改名后依旧稳定，画布引用的是它，不是路径。
-- 对账判同依靠 `dev_id` / `inode` / `size` / `mtime_ms` / `quick_hash` 这几列。
-- `candidate_asset_id` 把 missing 行指向对账时发现的疑似替代行；一旦候选行被删，
-- 引擎会清空该指针（`candidate_path` 只是冗余展示字段，随行清理由写入方负责）。
CREATE TABLE assets (
  id                  TEXT PRIMARY KEY,
  path                TEXT NOT NULL UNIQUE,
  status              TEXT NOT NULL DEFAULT 'active',
  size                INTEGER NOT NULL,
  mtime_ms            INTEGER NOT NULL,
  dev_id              INTEGER,
  inode               INTEGER,
  birthtime_ms        INTEGER,
  quick_hash          TEXT,
  full_hash           TEXT,
  width               INTEGER,
  height              INTEGER,
  duration_ms         INTEGER,
  mime_type           TEXT,
  name                TEXT NOT NULL,
  metadata            TEXT,
  created_at          INTEGER NOT NULL,
  updated_at          INTEGER NOT NULL,
  candidate_asset_id  TEXT REFERENCES assets(id) ON DELETE SET NULL,
  candidate_path      TEXT,
  soft_deleted_at     INTEGER
);

CREATE INDEX idx_assets_quick_hash      ON assets(quick_hash);
CREATE INDEX idx_assets_size_quick      ON assets(size, quick_hash);
CREATE INDEX idx_assets_mime_type       ON assets(mime_type);
CREATE INDEX idx_assets_created_at      ON assets(created_at);
CREATE INDEX idx_assets_status          ON assets(status);
CREATE INDEX idx_assets_dev_inode       ON assets(dev_id, inode);
CREATE INDEX idx_assets_status_updated  ON assets(status, updated_at);
CREATE INDEX idx_assets_soft_deleted_at ON assets(soft_deleted_at)
  WHERE soft_deleted_at IS NOT NULL;

-- ── workspace_meta ──────────────────────────────────────────────────
-- 库级键值表：保存索引身份、迁移完成标记、画布标签名册等。
CREATE TABLE workspace_meta (
  key   TEXT PRIMARY KEY,
  value TEXT
);

-- ── reconcile_lock ──────────────────────────────────────────────────
-- 对账的单飞锁：同一时刻仅允许一个网关开启一轮对账。
CREATE TABLE reconcile_lock (
  gateway_id  TEXT NOT NULL PRIMARY KEY,
  started_at  INTEGER NOT NULL
);

-- ── asset_role_defs ─────────────────────────────────────────────────
-- 依赖角色的名册；`asset_dependencies.role` 的外键指向本表，
-- 因此写依赖边之前，角色行必须先入册。
CREATE TABLE asset_role_defs (
  role          TEXT PRIMARY KEY,
  display_name  TEXT NOT NULL,
  description   TEXT,
  deprecated    INTEGER NOT NULL DEFAULT 0,
  created_at    INTEGER NOT NULL
);

-- ── asset_dependencies ──────────────────────────────────────────────
-- 派生血缘：`child_id` 指向产物，`parent_id` 指向输入资产；父输入还可以是一条
-- 实体附件（`parent_attachment_id`，跨库只存 id、不设外键），二者最多填一个。
-- CHECK 会拒绝自引用；`input_index` 用来说明同一角色里的输入位次。
CREATE TABLE asset_dependencies (
  id                    INTEGER PRIMARY KEY AUTOINCREMENT,
  child_id              TEXT NOT NULL,
  parent_id             TEXT,
  parent_attachment_id  TEXT,
  role                  TEXT NOT NULL REFERENCES asset_role_defs(role),
  input_index           INTEGER,
  operation             TEXT,
  metadata              TEXT,
  created_at            INTEGER NOT NULL,

  UNIQUE (child_id, role, input_index),

  CHECK (parent_id IS NULL OR parent_id <> child_id),
  CHECK (parent_id IS NULL OR parent_attachment_id IS NULL),

  FOREIGN KEY (child_id) REFERENCES assets(id) ON DELETE CASCADE,
  FOREIGN KEY (parent_id) REFERENCES assets(id) ON DELETE SET NULL
);

CREATE INDEX idx_deps_parent ON asset_dependencies(parent_id);
CREATE INDEX idx_deps_role   ON asset_dependencies(role);
CREATE INDEX idx_deps_parent_attachment ON asset_dependencies(parent_attachment_id)
  WHERE parent_attachment_id IS NOT NULL;

-- ── plugin_node_storage_* ───────────────────────────────────────────
-- 插件节点的持久 KV：`scopes` 记录节点归属和单调 revision，`entries` 保存 JSON 值；
-- 删掉作用域时，会级联清除该节点下的全部条目。
CREATE TABLE plugin_node_storage_scopes (
  node_id     TEXT PRIMARY KEY,
  plugin_id   TEXT NOT NULL,
  revision    INTEGER NOT NULL DEFAULT 0 CHECK (revision >= 0),
  updated_at  INTEGER NOT NULL CHECK (updated_at >= 0),

  CHECK (length(node_id) > 0),
  CHECK (length(plugin_id) > 0)
);

CREATE INDEX idx_plugin_node_storage_scopes_plugin_id
  ON plugin_node_storage_scopes(plugin_id);
CREATE INDEX idx_plugin_node_storage_scopes_updated_at
  ON plugin_node_storage_scopes(updated_at);

CREATE TABLE plugin_node_storage_entries (
  node_id      TEXT NOT NULL,
  storage_key  TEXT NOT NULL,
  value_json   TEXT NOT NULL CHECK (json_valid(value_json)),
  value_bytes  INTEGER NOT NULL CHECK (value_bytes >= 0),
  updated_at   INTEGER NOT NULL CHECK (updated_at >= 0),

  PRIMARY KEY (node_id, storage_key),
  FOREIGN KEY (node_id) REFERENCES plugin_node_storage_scopes(node_id) ON DELETE CASCADE,

  CHECK (length(storage_key) > 0)
) WITHOUT ROWID;

-- ── text_document_versions ──────────────────────────────────────────
-- 文本文档版本快照的元数据；正文按内容寻址存入工作区内部对象目录，
-- 本表只保存 hash、尺寸和存储状态。
-- 每份文档最多有一个 `origin = 'initial'` 的自动基线（由唯一部分索引兜底）；
-- 资产硬删时版本行会级联删除；软删不会触发。
CREATE TABLE text_document_versions (
  id                        TEXT PRIMARY KEY,
  asset_id                  TEXT NOT NULL,
  seq                       INTEGER NOT NULL CHECK (seq > 0),
  title                     TEXT NOT NULL DEFAULT '',
  note                      TEXT NOT NULL DEFAULT '',
  note_source               TEXT NOT NULL DEFAULT 'manual'
                              CHECK (note_source IN ('manual', 'ai')),

  content_hash              TEXT NOT NULL CHECK (length(content_hash) = 64),
  content_bytes             INTEGER NOT NULL CHECK (content_bytes >= 0),
  stored_bytes              INTEGER NOT NULL CHECK (stored_bytes >= 0),
  codec                     TEXT NOT NULL CHECK (codec IN ('zstd', 'gzip')),
  storage_kind              TEXT NOT NULL DEFAULT 'full'
                              CHECK (storage_kind IN ('full', 'delta')),
  object_state              TEXT NOT NULL DEFAULT 'present'
                              CHECK (object_state IN ('present', 'missing')),

  base_version_id           TEXT,
  origin                    TEXT NOT NULL DEFAULT 'manual'
                              CHECK (origin IN ('initial', 'manual', 'restore', 'agent')),
  restored_from_version_id  TEXT,

  node_id                   TEXT,
  rel_path                  TEXT,

  pinned                    INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
  created_at                INTEGER NOT NULL CHECK (created_at >= 0),

  UNIQUE (asset_id, seq),
  CHECK (length(id) > 0),
  CHECK (length(asset_id) > 0),

  FOREIGN KEY (asset_id) REFERENCES assets(id) ON DELETE CASCADE
);

CREATE INDEX idx_tdv_asset_created ON text_document_versions(asset_id, created_at DESC);
CREATE INDEX idx_tdv_hash ON text_document_versions(content_hash);
CREATE UNIQUE INDEX idx_tdv_one_initial ON text_document_versions(asset_id)
  WHERE origin = 'initial';

-- ── project_asset_anchors ───────────────────────────────────────────
-- 项目资产锚点账本：记录工作区里哪些路径是某资产的硬链接或复制，
-- 供源替换和删除传播使用。同一资产在同一项目文件夹下最多一个锚点。
CREATE TABLE project_asset_anchors (
  anchor_rel_path TEXT PRIMARY KEY,
  asset_id        TEXT NOT NULL,
  project_folder  TEXT NOT NULL,
  source_rel_path TEXT NOT NULL,
  src_ino         INTEGER,
  src_size        INTEGER,
  src_mtime_ms    INTEGER,
  link_mode       TEXT NOT NULL DEFAULT 'hardlink' CHECK (link_mode IN ('hardlink', 'copy')),
  created_at      INTEGER NOT NULL CHECK (created_at >= 0),
  updated_at      INTEGER NOT NULL CHECK (updated_at >= 0),

  CHECK (length(anchor_rel_path) > 0),
  CHECK (length(asset_id) > 0),
  CHECK (length(project_folder) > 0)
);

CREATE UNIQUE INDEX idx_project_asset_anchors_identity
  ON project_asset_anchors(asset_id, project_folder);

-- ── project_asset_reference_snapshots ───────────────────────────────
-- 生成过程消费锚点时留下的稳定引用快照：以锚点路径 + 源内容 hash 定位一行，
-- 每行指向工作区里的一个资产行；资产硬删时快照一并删除。
CREATE TABLE project_asset_reference_snapshots (
  anchor_rel_path  TEXT NOT NULL,
  source_hash      TEXT NOT NULL,
  asset_id         TEXT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
  source_dev_id    INTEGER,
  source_inode     INTEGER,
  source_size      INTEGER NOT NULL CHECK (source_size >= 0),
  source_mtime_ms  INTEGER NOT NULL CHECK (source_mtime_ms >= 0),
  created_at       INTEGER NOT NULL CHECK (created_at >= 0),
  updated_at       INTEGER NOT NULL CHECK (updated_at >= 0),

  PRIMARY KEY (anchor_rel_path, source_hash),
  UNIQUE (asset_id),
  CHECK (length(anchor_rel_path) > 0),
  CHECK (length(source_hash) > 0)
);

CREATE INDEX idx_project_asset_reference_snapshots_anchor_updated
  ON project_asset_reference_snapshots(anchor_rel_path, updated_at DESC);

-- ── chat_model_traces ───────────────────────────────────────────────
-- 模型调用轨迹：每次调用一行，按会话、请求、开始时间归档。
CREATE TABLE chat_model_traces (
  call_id     TEXT PRIMARY KEY,
  session_id  TEXT NOT NULL,
  request_id  TEXT NOT NULL,
  trace_id    TEXT NOT NULL,
  agent       TEXT NOT NULL,
  model_id    TEXT NOT NULL,
  started_at  INTEGER NOT NULL,
  status_code INTEGER NOT NULL
);

CREATE INDEX idx_chat_model_traces_turn
  ON chat_model_traces(session_id, request_id, started_at DESC, call_id);
