ALTER TABLE sources ADD COLUMN deleted_at TEXT;
ALTER TABLE cognitive_nodes ADD COLUMN deleted_at TEXT;
ALTER TABLE decisions ADD COLUMN deleted_at TEXT;
ALTER TABLE guoxue_reflections ADD COLUMN deleted_at TEXT;
ALTER TABLE skills_registry ADD COLUMN deleted_at TEXT;
CREATE TABLE IF NOT EXISTS trash (
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    snapshot_json TEXT NOT NULL,
    deleted_at TEXT NOT NULL,
    PRIMARY KEY(entity_type,entity_id)
);
CREATE INDEX IF NOT EXISTS idx_trash_deleted ON trash(deleted_at DESC);
CREATE INDEX IF NOT EXISTS idx_sources_deleted ON sources(deleted_at);
CREATE INDEX IF NOT EXISTS idx_nodes_deleted ON cognitive_nodes(deleted_at);
CREATE INDEX IF NOT EXISTS idx_decisions_deleted ON decisions(deleted_at);
CREATE INDEX IF NOT EXISTS idx_reflections_deleted ON guoxue_reflections(deleted_at);
CREATE INDEX IF NOT EXISTS idx_skills_deleted ON skills_registry(deleted_at);
