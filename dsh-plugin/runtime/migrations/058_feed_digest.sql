CREATE INDEX idx_feed_items_unread_relevance ON feed_items(read_at,relevance_score DESC);
CREATE TABLE feed_digest_deliveries (
    day TEXT PRIMARY KEY,
    state TEXT NOT NULL CHECK(state IN ('synced','failed')),
    item_ids_json TEXT NOT NULL,
    receipt TEXT,
    created_at TEXT NOT NULL
);
