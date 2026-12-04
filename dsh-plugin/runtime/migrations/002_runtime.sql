CREATE TABLE sync_outbox (
    id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    state TEXT CHECK(state IN ('pending', 'synced', 'failed')) DEFAULT 'pending',
    last_error TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    synced_at DATETIME
);
CREATE TABLE employees (
    id TEXT PRIMARY KEY CHECK(id IN ('xiaoye', 'qingcheng', 'mingli', 'luban', 'tiemian')),
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    monthly_budget_usd REAL NOT NULL DEFAULT 20,
    spent_usd REAL NOT NULL DEFAULT 0,
    auto_downgrade BOOLEAN NOT NULL DEFAULT 1,
    context_limit INTEGER NOT NULL DEFAULT 100000
);
CREATE TABLE context_segments (
    id TEXT PRIMARY KEY,
    employee_id TEXT REFERENCES employees(id) ON DELETE CASCADE,
    kind TEXT CHECK(kind IN ('useful', 'waste')) NOT NULL,
    content TEXT NOT NULL,
    token_count INTEGER NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE card_actions (
    action_id TEXT PRIMARY KEY,
    entity_id TEXT NOT NULL,
    card_type TEXT NOT NULL,
    action TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT 'human',
    message_id TEXT,
    processed_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE thought_parking (
    id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    status TEXT CHECK(status IN ('parked', 'handed_off')) DEFAULT 'parked',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE rsi_experiments (
    id TEXT PRIMARY KEY,
    skill_id TEXT REFERENCES skills_registry(id),
    candidate_version TEXT NOT NULL,
    candidate_prompt TEXT NOT NULL,
    baseline_pass_rate REAL NOT NULL,
    candidate_pass_rate REAL NOT NULL,
    status TEXT CHECK(status IN ('archive', 'promoted', 'rejected')) DEFAULT 'archive',
    report_path TEXT NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
