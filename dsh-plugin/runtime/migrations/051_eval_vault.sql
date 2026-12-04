CREATE TABLE eval_cases (
    id TEXT PRIMARY KEY,
    dataset TEXT NOT NULL CHECK(dataset IN ('train_evolve','dev_select')),
    task TEXT NOT NULL,
    skill_id TEXT,
    input_json TEXT NOT NULL,
    expected_json TEXT NOT NULL,
    assertion_json TEXT NOT NULL,
    source_signal_id TEXT,
    case_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_eval_cases ON eval_cases(dataset,skill_id,task);
CREATE TRIGGER eval_cases_no_update BEFORE UPDATE ON eval_cases BEGIN SELECT RAISE(ABORT,'golden eval cases are immutable'); END;
CREATE TRIGGER eval_cases_no_delete BEFORE DELETE ON eval_cases BEGIN SELECT RAISE(ABORT,'golden eval cases are immutable'); END;

CREATE TABLE skill_contracts (
    id TEXT PRIMARY KEY,
    skill_id TEXT NOT NULL,
    case_id TEXT NOT NULL REFERENCES eval_cases(id),
    required INTEGER NOT NULL DEFAULT 1 CHECK(required IN (0,1)),
    created_at TEXT NOT NULL,
    UNIQUE(skill_id,case_id)
);
CREATE INDEX idx_skill_contracts ON skill_contracts(skill_id,required);
CREATE TRIGGER skill_contracts_no_update BEFORE UPDATE ON skill_contracts BEGIN SELECT RAISE(ABORT,'skill contracts are immutable'); END;
CREATE TRIGGER skill_contracts_no_delete BEFORE DELETE ON skill_contracts BEGIN SELECT RAISE(ABORT,'skill contracts are immutable'); END;

CREATE TABLE eval_runs (
    id TEXT PRIMARY KEY,
    dataset TEXT NOT NULL CHECK(dataset IN ('train_evolve','dev_select','private_holdout')),
    candidate_id TEXT NOT NULL,
    skill_id TEXT,
    score REAL NOT NULL,
    noise_floor REAL,
    net_gain REAL,
    gain_loss_json TEXT NOT NULL DEFAULT '{}',
    cost_json TEXT NOT NULL DEFAULT '{}',
    passed INTEGER NOT NULL DEFAULT 0,
    details_json TEXT NOT NULL DEFAULT '{}',
    run_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_eval_runs ON eval_runs(dataset,candidate_id,created_at DESC);
CREATE TRIGGER eval_runs_no_update BEFORE UPDATE ON eval_runs BEGIN SELECT RAISE(ABORT,'eval runs are append only'); END;
CREATE TRIGGER eval_runs_no_delete BEFORE DELETE ON eval_runs BEGIN SELECT RAISE(ABORT,'eval runs are append only'); END;

CREATE TABLE eval_dataset_seals (
    dataset TEXT PRIMARY KEY CHECK(dataset='private_holdout'),
    dataset_hash TEXT NOT NULL,
    assertion_hash TEXT NOT NULL,
    case_count INTEGER NOT NULL,
    sealed_by TEXT NOT NULL,
    sealed_at TEXT NOT NULL
);
CREATE TRIGGER eval_seal_no_update BEFORE UPDATE ON eval_dataset_seals BEGIN SELECT RAISE(ABORT,'private holdout seal is immutable'); END;
CREATE TRIGGER eval_seal_no_delete BEFORE DELETE ON eval_dataset_seals BEGIN SELECT RAISE(ABORT,'private holdout seal is immutable'); END;
