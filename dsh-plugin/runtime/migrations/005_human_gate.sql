ALTER TABLE context_segments ADD COLUMN node_id TEXT REFERENCES cognitive_nodes(id);
CREATE INDEX idx_context_segments_node ON context_segments(node_id);
CREATE TABLE card_action_nonces (
    action_id TEXT PRIMARY KEY,
    card_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    action TEXT NOT NULL,
    issued_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    expires_at DATETIME NOT NULL,
    used_at DATETIME
);
CREATE TABLE kill_switch (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    engaged BOOLEAN NOT NULL DEFAULT 0,
    reason TEXT,
    engaged_at DATETIME,
    engaged_by TEXT
);
CREATE TABLE human_actions (
    id TEXT PRIMARY KEY,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    acted_at DATETIME NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX idx_human_actions_entity ON human_actions(entity_type, entity_id);
