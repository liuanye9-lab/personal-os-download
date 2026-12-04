CREATE TABLE interaction_traces (
    trace_id TEXT PRIMARY KEY,
    operation TEXT NOT NULL,
    object_type TEXT NOT NULL DEFAULT '',
    object_id TEXT NOT NULL DEFAULT '',
    prompt_version TEXT NOT NULL,
    skill_id TEXT,
    skill_version TEXT,
    model_provider TEXT NOT NULL,
    model_name TEXT NOT NULL,
    latency_ms INTEGER NOT NULL,
    token_usage_json TEXT NOT NULL,
    prompt_sha256 TEXT NOT NULL,
    output_sha256 TEXT,
    status TEXT NOT NULL CHECK(status IN ('completed','failed')),
    error_type TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_traces_object ON interaction_traces(object_type,object_id,created_at DESC);
CREATE INDEX idx_traces_skill ON interaction_traces(skill_id,skill_version,created_at DESC);

CREATE TABLE implicit_signals (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('edit_diff','adopt_copy','retry_abandon','reason_tag')),
    object_type TEXT NOT NULL,
    object_id TEXT NOT NULL,
    trace_id TEXT,
    reason_tag TEXT,
    payload_json TEXT NOT NULL,
    is_private INTEGER NOT NULL DEFAULT 0 CHECK(is_private IN (0,1)),
    created_at TEXT NOT NULL
);
CREATE INDEX idx_signals_object ON implicit_signals(object_type,object_id,created_at);
CREATE INDEX idx_signals_kind ON implicit_signals(kind,created_at DESC);
CREATE INDEX idx_signals_trace ON implicit_signals(trace_id);
