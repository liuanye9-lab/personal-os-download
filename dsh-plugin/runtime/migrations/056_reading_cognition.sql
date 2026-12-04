ALTER TABLE source_payloads ADD COLUMN media_url TEXT;

CREATE TABLE translation_segments (
    id TEXT PRIMARY KEY,
    owner_type TEXT NOT NULL CHECK(owner_type IN ('source','feed')),
    owner_id TEXT NOT NULL,
    anchor TEXT NOT NULL,
    target_language TEXT NOT NULL CHECK(target_language IN ('zh-CN','en')),
    source_sha256 TEXT NOT NULL,
    source_text TEXT NOT NULL,
    translated_text TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(owner_type,owner_id,anchor,target_language,source_sha256)
);
CREATE INDEX idx_translation_owner ON translation_segments(owner_type,owner_id,target_language);

CREATE TABLE reader_annotations (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    segment_id TEXT REFERENCES segments(id),
    selected_text TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_reader_annotations_source ON reader_annotations(source_id,created_at);

CREATE TABLE feynman_attempts (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    input_mode TEXT NOT NULL CHECK(input_mode IN ('text','voice')),
    transcript TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('completed','failed')),
    feedback_json TEXT,
    model_provider TEXT,
    model_name TEXT,
    error TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_feynman_source ON feynman_attempts(source_id,created_at DESC);

CREATE TABLE practice_commitments (
    id TEXT PRIMARY KEY,
    node_id TEXT NOT NULL REFERENCES cognitive_nodes(id) ON DELETE CASCADE,
    experiment TEXT NOT NULL CHECK(length(experiment) BETWEEN 4 AND 500),
    due_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','completed')),
    outcome TEXT CHECK(outcome IN ('effective','ineffective','inconclusive')),
    feedback TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    CHECK((status='pending' AND completed_at IS NULL AND outcome IS NULL AND feedback IS NULL)
       OR (status='completed' AND completed_at IS NOT NULL AND outcome IS NOT NULL AND feedback IS NOT NULL))
);
CREATE INDEX idx_practice_due ON practice_commitments(status,due_at);
CREATE INDEX idx_practice_node ON practice_commitments(node_id);
