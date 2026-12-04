CREATE TABLE gepa_runs (
    id TEXT PRIMARY KEY,
    skill_id TEXT NOT NULL REFERENCES skills_registry(id),
    contract_key TEXT NOT NULL,
    schedule_key TEXT,
    status TEXT NOT NULL CHECK(status IN ('queued','running','insufficient_data','no_winner','gate_rejected','blocked_single_family','audit_rejected','awaiting_human','completed','failed')),
    candidate_count INTEGER NOT NULL CHECK(candidate_count BETWEEN 2 AND 4),
    budget_json TEXT NOT NULL,
    baseline_dev_json TEXT,
    pareto_frontier_json TEXT NOT NULL DEFAULT '[]',
    winner_candidate_id TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT
);
CREATE UNIQUE INDEX idx_gepa_active_skill ON gepa_runs(skill_id) WHERE status IN ('queued','running');
CREATE UNIQUE INDEX idx_gepa_weekly_skill ON gepa_runs(skill_id,schedule_key) WHERE schedule_key IS NOT NULL;
CREATE INDEX idx_gepa_runs_created ON gepa_runs(created_at DESC);

CREATE TABLE gepa_candidates (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES gepa_runs(id),
    skill_id TEXT NOT NULL REFERENCES skills_registry(id),
    base_version_id TEXT NOT NULL,
    base_fingerprint TEXT NOT NULL,
    base_prompt TEXT NOT NULL,
    proposed_prompt TEXT NOT NULL,
    rationale TEXT NOT NULL,
    diff TEXT NOT NULL,
    generation_provider TEXT NOT NULL,
    generation_model TEXT NOT NULL,
    generation_route TEXT,
    generation_family TEXT NOT NULL,
    generation_trace_id TEXT,
    dev_metrics_json TEXT,
    gate_json TEXT,
    status TEXT NOT NULL CHECK(status IN ('generated','dev_rejected','dominated','selected','gate_rejected','blocked_single_family','audit_rejected','awaiting_human','approved','rejected','rolled_back')),
    approved_version_id TEXT REFERENCES skills_registry(id),
    rollback_version_id TEXT REFERENCES skills_registry(id),
    created_at TEXT NOT NULL,
    approved_at TEXT,
    rolled_back_at TEXT
);
CREATE INDEX idx_gepa_candidates_skill ON gepa_candidates(skill_id,created_at DESC);
CREATE INDEX idx_gepa_candidates_run ON gepa_candidates(run_id,created_at);

CREATE TABLE gepa_audits (
    id TEXT PRIMARY KEY,
    candidate_id TEXT NOT NULL UNIQUE REFERENCES gepa_candidates(id),
    generation_family TEXT NOT NULL,
    critic_provider TEXT NOT NULL,
    critic_model TEXT NOT NULL,
    critic_route TEXT,
    critic_family TEXT NOT NULL,
    verdict TEXT NOT NULL CHECK(verdict IN ('PASS','FAIL','BLOCKED')),
    report_json TEXT NOT NULL,
    raw_report TEXT NOT NULL,
    single_family_warning INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TRIGGER gepa_audits_no_update BEFORE UPDATE ON gepa_audits BEGIN
    SELECT RAISE(ABORT,'GEPA audit is immutable');
END;
CREATE TRIGGER gepa_audits_no_delete BEFORE DELETE ON gepa_audits BEGIN
    SELECT RAISE(ABORT,'GEPA audit is immutable');
END;
