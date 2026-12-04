CREATE TABLE workflow_templates (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    revision INTEGER NOT NULL DEFAULT 1,
    steps_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE workflow_runs (
    id TEXT PRIMARY KEY,
    template_id TEXT NOT NULL REFERENCES workflow_templates(id),
    template_name TEXT NOT NULL,
    template_revision INTEGER NOT NULL,
    input TEXT NOT NULL,
    request_id TEXT UNIQUE,
    status TEXT NOT NULL CHECK(status IN ('queued','running','awaiting_human','failed','completed')),
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE workflow_run_steps (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
    template_step_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    title TEXT NOT NULL,
    instruction TEXT NOT NULL,
    employee_id TEXT NOT NULL REFERENCES employees(id),
    skill_id TEXT,
    skill_name TEXT,
    skill_version TEXT,
    skill_prompt TEXT,
    model_route_json TEXT,
    human_gate INTEGER NOT NULL CHECK(human_gate IN (0,1)),
    status TEXT NOT NULL CHECK(status IN ('queued','running','awaiting_human','failed','completed')),
    attempt INTEGER NOT NULL DEFAULT 1,
    skill_run_id TEXT REFERENCES skill_runs(id) ON DELETE SET NULL,
    output TEXT,
    handoff_json TEXT,
    receipt_json TEXT,
    context_json TEXT,
    water_level REAL,
    review_reason TEXT,
    error TEXT,
    lease_token TEXT,
    lease_expires_at TEXT,
    UNIQUE(run_id,position)
);

CREATE TABLE workflow_step_reviews (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
    step_id TEXT NOT NULL REFERENCES workflow_run_steps(id) ON DELETE CASCADE,
    attempt INTEGER NOT NULL,
    employee_id TEXT NOT NULL REFERENCES employees(id),
    skill_id TEXT,
    skill_version TEXT,
    skill_run_id TEXT REFERENCES skill_runs(id) ON DELETE SET NULL,
    action TEXT NOT NULL CHECK(action IN ('approve','rework')),
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(step_id,attempt)
);

CREATE INDEX idx_workflow_runs_recent ON workflow_runs(created_at DESC);
CREATE INDEX idx_workflow_step_reviews_skill ON workflow_step_reviews(skill_id,created_at DESC);
