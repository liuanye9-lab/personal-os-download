ALTER TABLE sync_outbox ADD COLUMN target TEXT NOT NULL DEFAULT 'feishu';

CREATE TABLE feishu_wiki_map (
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    wiki_space_id TEXT NOT NULL,
    wiki_node_token TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    synced_at TEXT NOT NULL,
    PRIMARY KEY (entity_type, entity_id)
);
CREATE INDEX idx_feishu_wiki_map_token ON feishu_wiki_map(wiki_node_token);
CREATE INDEX idx_outbox_target_due ON sync_outbox(target, state, next_retry_at);

CREATE TABLE guoxue_reflections (
    id TEXT PRIMARY KEY,
    node_id TEXT REFERENCES cognitive_nodes(id),
    other_node_id TEXT REFERENCES cognitive_nodes(id),
    classic TEXT NOT NULL DEFAULT '',
    quote TEXT NOT NULL DEFAULT '',
    reflection TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

UPDATE sync_outbox SET target='feishu_wiki'
WHERE entity_type IN ('source','segment','cognitive_node','drill_session','decision','guoxue_reflection');
