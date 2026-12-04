CREATE TABLE memory_items (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL CHECK(scope IN ('personal','project','workflow')),
    scope_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL CHECK(kind IN ('fact','preference','lesson')),
    memory_key TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    normalized_hash TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_until TEXT,
    learned_at TEXT NOT NULL,
    source_trace_id TEXT,
    helpful_count INTEGER NOT NULL DEFAULT 0,
    harmful_count INTEGER NOT NULL DEFAULT 0,
    is_private INTEGER NOT NULL DEFAULT 1 CHECK(is_private IN (0,1)),
    deleted_at TEXT
);
CREATE INDEX idx_memory_scope ON memory_items(scope,scope_id,kind,memory_key,valid_until);
CREATE INDEX idx_memory_trace ON memory_items(source_trace_id);
CREATE VIRTUAL TABLE memory_fts USING fts5(content, content='memory_items', content_rowid='rowid', tokenize='unicode61');
CREATE TRIGGER memory_fts_insert AFTER INSERT ON memory_items BEGIN
    INSERT INTO memory_fts(rowid,content) VALUES (new.rowid,new.content);
END;
CREATE TRIGGER memory_fts_delete AFTER DELETE ON memory_items BEGIN
    INSERT INTO memory_fts(memory_fts,rowid,content) VALUES('delete',old.rowid,old.content);
END;
CREATE TRIGGER memory_fts_update AFTER UPDATE ON memory_items BEGIN
    INSERT INTO memory_fts(memory_fts,rowid,content) VALUES('delete',old.rowid,old.content);
    INSERT INTO memory_fts(rowid,content) VALUES (new.rowid,new.content);
END;

CREATE TABLE memory_tombstones (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    scope_id TEXT NOT NULL DEFAULT '',
    pattern TEXT NOT NULL,
    normalized_pattern TEXT NOT NULL,
    source_memory_id TEXT,
    reason TEXT NOT NULL DEFAULT 'user_forget',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_tombstone_scope ON memory_tombstones(scope,scope_id);

CREATE TABLE memory_quarantine (
    id TEXT PRIMARY KEY,
    stage TEXT NOT NULL CHECK(stage IN ('write','read')),
    scope TEXT NOT NULL,
    scope_id TEXT NOT NULL DEFAULT '',
    kind TEXT,
    content TEXT NOT NULL,
    reason TEXT NOT NULL,
    review_status TEXT NOT NULL DEFAULT 'pending' CHECK(review_status IN ('pending','approved','rejected')),
    created_at TEXT NOT NULL,
    reviewed_at TEXT
);
CREATE INDEX idx_memory_quarantine ON memory_quarantine(review_status,created_at DESC);

CREATE TABLE memory_dream_runs (
    id TEXT PRIMARY KEY,
    automatic INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    status TEXT NOT NULL,
    deduped INTEGER NOT NULL DEFAULT 0,
    decayed INTEGER NOT NULL DEFAULT 0,
    tombstoned INTEGER NOT NULL DEFAULT 0,
    details_json TEXT NOT NULL DEFAULT '{}'
);
