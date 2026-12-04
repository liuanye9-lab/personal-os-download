CREATE TABLE dataset_assets (
    id TEXT PRIMARY KEY,
    source_kind TEXT NOT NULL CHECK(source_kind IN ('edit_diff','human_axiom','project_review')),
    source_id TEXT NOT NULL,
    source_trace_id TEXT,
    prompt TEXT NOT NULL DEFAULT '',
    rejected TEXT,
    chosen TEXT NOT NULL CHECK(length(trim(chosen)) > 0),
    is_private INTEGER NOT NULL DEFAULT 0 CHECK(is_private IN (0,1)),
    confidence REAL NOT NULL DEFAULT 1 CHECK(confidence BETWEEN 0 AND 1),
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    UNIQUE(source_kind,source_id)
);
CREATE INDEX idx_dataset_assets_export ON dataset_assets(is_private,source_kind,created_at);
CREATE TRIGGER dataset_assets_no_update BEFORE UPDATE ON dataset_assets
BEGIN SELECT RAISE(ABORT,'原始人类数据资产只增不减，禁止覆写'); END;
CREATE TRIGGER dataset_assets_no_delete BEFORE DELETE ON dataset_assets
BEGIN SELECT RAISE(ABORT,'原始人类数据资产只增不减，禁止删除'); END;

CREATE TABLE dataset_exports (
    id TEXT PRIMARY KEY,
    format TEXT NOT NULL CHECK(format IN ('sft','dpo')),
    row_count INTEGER NOT NULL CHECK(row_count >= 0),
    filtered_count INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL,
    path TEXT NOT NULL,
    actor TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TRIGGER dataset_exports_no_update BEFORE UPDATE ON dataset_exports
BEGIN SELECT RAISE(ABORT,'导出审计不可覆写'); END;
CREATE TRIGGER dataset_exports_no_delete BEFORE DELETE ON dataset_exports
BEGIN SELECT RAISE(ABORT,'导出审计不可删除'); END;
