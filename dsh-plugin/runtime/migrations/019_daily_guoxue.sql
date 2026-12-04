CREATE TABLE IF NOT EXISTS guoxue_daily (
    day TEXT PRIMARY KEY,
    quote_id TEXT NOT NULL,
    classic TEXT NOT NULL,
    quote TEXT NOT NULL,
    bridge TEXT NOT NULL,
    reason TEXT NOT NULL,
    context_node_id TEXT,
    context_snapshot_json TEXT NOT NULL DEFAULT '{}',
    skill_id TEXT,
    skill_version TEXT,
    prefix_instruction TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    FOREIGN KEY(context_node_id) REFERENCES cognitive_nodes(id)
);
CREATE INDEX IF NOT EXISTS idx_guoxue_daily_created ON guoxue_daily(created_at DESC);
