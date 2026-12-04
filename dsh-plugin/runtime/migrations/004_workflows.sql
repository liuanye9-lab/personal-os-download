CREATE TABLE source_payloads (
    source_id TEXT PRIMARY KEY REFERENCES sources(id) ON DELETE CASCADE,
    raw_content TEXT NOT NULL DEFAULT '',
    processing_state TEXT CHECK(processing_state IN ('pending','processing','ready','failed')) DEFAULT 'pending',
    processor TEXT NOT NULL DEFAULT 'qingcheng',
    skill_version TEXT,
    error TEXT,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE skill_runs (
    id TEXT PRIMARY KEY,
    skill_name TEXT NOT NULL,
    employee_id TEXT REFERENCES employees(id),
    entity_id TEXT NOT NULL,
    mode TEXT CHECK(mode IN ('skill_local','model')) NOT NULL,
    provider TEXT,
    model TEXT,
    status TEXT CHECK(status IN ('completed','fallback','failed')) NOT NULL,
    prompt_sha256 TEXT NOT NULL,
    output_json TEXT,
    error TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE sentinel_watches (
    id TEXT PRIMARY KEY,
    decision_id TEXT UNIQUE REFERENCES decisions(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    due_at DATETIME NOT NULL,
    target TEXT NOT NULL,
    state TEXT CHECK(state IN ('active','cancelled','fired','error')) DEFAULT 'active',
    sidecar_path TEXT NOT NULL,
    last_error TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE sentinel_fires (
    id TEXT PRIMARY KEY,
    watch_id TEXT REFERENCES sentinel_watches(id) ON DELETE CASCADE,
    decision_id TEXT REFERENCES decisions(id) ON DELETE CASCADE,
    payload_json TEXT NOT NULL,
    card_state TEXT NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE drill_sessions ADD COLUMN skill_name TEXT NOT NULL DEFAULT 'mingli';
ALTER TABLE drill_sessions ADD COLUMN skill_version TEXT;
ALTER TABLE drill_sessions ADD COLUMN model_used BOOLEAN NOT NULL DEFAULT 0;
ALTER TABLE drill_sessions ADD COLUMN model_provider TEXT;
ALTER TABLE drill_sessions ADD COLUMN model_name TEXT;
ALTER TABLE drill_sessions ADD COLUMN model_status TEXT NOT NULL DEFAULT 'skill_local';
ALTER TABLE drill_sessions ADD COLUMN model_error TEXT;
