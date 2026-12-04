PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE sources (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    domain TEXT NOT NULL,
    channel TEXT CHECK(channel IN ('feishu', 'web', 'local')),
    state TEXT CHECK(state IN ('todo', 'drilling', 'done', 'cold')),
    daily_quota_date TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    cold_archived_at DATETIME
);
CREATE TABLE segments (
    id TEXT PRIMARY KEY,
    source_id TEXT REFERENCES sources(id) ON DELETE CASCADE,
    timecode TEXT NOT NULL,
    content TEXT NOT NULL,
    marked_by_human BOOLEAN DEFAULT 0,
    keyword TEXT,
    marked_at DATETIME
);
CREATE TABLE cognitive_nodes (
    id TEXT PRIMARY KEY,
    quadrant TEXT CHECK(quadrant IN ('left', 'right', 'top')),
    label TEXT NOT NULL,
    kind TEXT CHECK(kind IN ('hypothesis', 'verified', 'delta')),
    axiom TEXT NOT NULL,
    failure_boundary TEXT,
    confidence INTEGER CHECK(confidence BETWEEN 0 AND 100),
    cited_count INTEGER DEFAULT 0,
    human_edit_ratio REAL DEFAULT 0.0,
    source_id TEXT REFERENCES sources(id),
    segment_id TEXT REFERENCES segments(id),
    guoxue_classic TEXT,
    guoxue_quote TEXT,
    revoked BOOLEAN DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    last_verified_at DATETIME
);
CREATE TABLE cognitive_edges (
    id TEXT PRIMARY KEY,
    from_node_id TEXT REFERENCES cognitive_nodes(id) ON DELETE CASCADE,
    to_node_id TEXT REFERENCES cognitive_nodes(id) ON DELETE CASCADE,
    relation_type TEXT CHECK(relation_type IN ('peel', 'collide', 'guoxue')),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE decisions (
    id TEXT PRIMARY KEY,
    question TEXT NOT NULL,
    mood_state TEXT CHECK(mood_state IN ('心流', '平稳', '焦躁')),
    blind_guess TEXT,
    conclusion TEXT,
    premortem TEXT,
    status TEXT CHECK(status IN ('tracking', 'verified', 'falsified')),
    confidence INTEGER CHECK(confidence BETWEEN 0 AND 100),
    review_due_at DATETIME,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE decision_evidences (
    id TEXT PRIMARY KEY,
    decision_id TEXT REFERENCES decisions(id) ON DELETE CASCADE,
    evidence_type TEXT CHECK(evidence_type IN ('fact', 'axiom', 'guoxue')),
    node_id TEXT REFERENCES cognitive_nodes(id),
    source_id TEXT REFERENCES sources(id),
    segment_id TEXT REFERENCES segments(id),
    summary TEXT NOT NULL
);
CREATE TABLE agent_tasks (
    id TEXT PRIMARY KEY,
    assigned_emp TEXT CHECK(assigned_emp IN ('xiaoye', 'qingcheng', 'mingli', 'luban', 'tiemian')),
    execution_plane TEXT CHECK(execution_plane IN ('cloud', 'local')),
    status TEXT CHECK(status IN ('queued_for_local', 'running', 'in_review', 'blocked_circuit', 'passed')),
    lease_expires_at DATETIME,
    idempotency_key TEXT UNIQUE NOT NULL,
    review_strikes INTEGER DEFAULT 0,
    diff_snapshot TEXT,
    cost_usd REAL DEFAULT 0.0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE skills_registry (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    bound_ui_action TEXT NOT NULL,
    bound_emp TEXT CHECK(bound_emp IN ('xiaoye', 'qingcheng', 'mingli', 'luban', 'tiemian')),
    version TEXT NOT NULL,
    prompt_body TEXT NOT NULL,
    eval_pass_rate REAL DEFAULT 0.0,
    enabled BOOLEAN DEFAULT 1,
    prev_version_id TEXT REFERENCES skills_registry(id)
);
CREATE INDEX idx_sources_quota ON sources(daily_quota_date, state);
CREATE INDEX idx_segments_source ON segments(source_id);
CREATE INDEX idx_nodes_source ON cognitive_nodes(source_id, segment_id);
CREATE INDEX idx_decisions_review ON decisions(review_due_at, status);
