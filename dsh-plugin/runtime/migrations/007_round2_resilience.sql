-- Round 2: durable retry/backoff and explicit dead-letter state for Feishu sync.
CREATE TABLE sync_outbox_next (
    id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    state TEXT CHECK(state IN ('pending', 'synced', 'failed', 'dead_letter')) DEFAULT 'pending',
    last_error TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    next_retry_at DATETIME,
    dead_lettered_at DATETIME,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    synced_at DATETIME
);
INSERT INTO sync_outbox_next(
    id, entity_type, entity_id, operation, payload_json, state, last_error,
    retry_count, next_retry_at, dead_lettered_at, created_at, synced_at
)
SELECT id, entity_type, entity_id, operation, payload_json, state, last_error,
       0, NULL, NULL, created_at, synced_at
FROM sync_outbox;
DROP TABLE sync_outbox;
ALTER TABLE sync_outbox_next RENAME TO sync_outbox;
CREATE INDEX idx_sync_outbox_retry ON sync_outbox(state, next_retry_at, created_at);

-- Four real context classes; legacy useful rows remain valid and are presented as act.
CREATE TABLE context_segments_next (
    id TEXT PRIMARY KEY,
    employee_id TEXT REFERENCES employees(id) ON DELETE CASCADE,
    kind TEXT CHECK(kind IN ('sys', 'mem', 'act', 'useful', 'waste')) NOT NULL,
    content TEXT NOT NULL,
    token_count INTEGER NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    node_id TEXT REFERENCES cognitive_nodes(id)
);
INSERT INTO context_segments_next(id, employee_id, kind, content, token_count, created_at, node_id)
SELECT id, employee_id, kind, content, token_count, created_at, node_id FROM context_segments;
DROP TABLE context_segments;
ALTER TABLE context_segments_next RENAME TO context_segments;
CREATE INDEX idx_context_segments_node ON context_segments(node_id);
CREATE INDEX idx_context_segments_employee_kind ON context_segments(employee_id, kind);
