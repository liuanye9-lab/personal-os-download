CREATE TABLE voice_drafts (
    id TEXT PRIMARY KEY,
    channel TEXT NOT NULL CHECK(channel IN ('web', 'capsule', 'feishu')),
    transcript TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK(status IN ('processing', 'ready', 'failed', 'confirmed')),
    error TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE voice_candidates (
    id TEXT PRIMARY KEY,
    draft_id TEXT NOT NULL REFERENCES voice_drafts(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('note', 'drill_candidate', 'task_draft')),
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    employee_id TEXT REFERENCES employees(id),
    confirmed_at TEXT,
    source_id TEXT,
    task_id TEXT,
    UNIQUE(draft_id, position)
);

CREATE INDEX idx_voice_drafts_created ON voice_drafts(created_at DESC);

ALTER TABLE feishu_events ADD COLUMN voice_draft_id TEXT REFERENCES voice_drafts(id) ON DELETE SET NULL;
