CREATE TABLE drill_sessions (
    id TEXT PRIMARY KEY,
    segment_id TEXT NOT NULL UNIQUE REFERENCES segments(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE drill_branches (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES drill_sessions(id) ON DELETE CASCADE,
    parent_id TEXT NOT NULL DEFAULT 'root',
    type TEXT CHECK(type IN ('pseudo','mechanism','counterexample')) NOT NULL,
    label TEXT NOT NULL,
    text TEXT NOT NULL,
    status TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_drill_branches_session ON drill_branches(session_id,parent_id,position);
CREATE TABLE wiki_documents (
    id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    node_token TEXT UNIQUE,
    title TEXT NOT NULL,
    markdown TEXT NOT NULL,
    remote_url TEXT,
    remote_revision TEXT,
    remote_updated_at TEXT,
    local_hash TEXT NOT NULL,
    sync_state TEXT CHECK(sync_state IN ('pending','synced','remote_updated','failed')) DEFAULT 'pending',
    last_synced_at TEXT,
    UNIQUE(entity_type,entity_id)
);
CREATE INDEX idx_wiki_documents_entity ON wiki_documents(entity_type,entity_id);
