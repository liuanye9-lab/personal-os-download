CREATE TABLE rsi_proposals (
    id TEXT PRIMARY KEY,
    skill_id TEXT NOT NULL REFERENCES skills_registry(id) ON DELETE CASCADE,
    employee_id TEXT NOT NULL REFERENCES employees(id),
    base_version_number TEXT NOT NULL,
    base_fingerprint TEXT NOT NULL,
    evidence_fingerprint TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    proposed_prompt TEXT NOT NULL,
    rationale TEXT NOT NULL,
    diff TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'proposed' CHECK(status IN ('proposed','approved')),
    created_at TEXT NOT NULL,
    approved_at TEXT,
    approved_version_id TEXT UNIQUE REFERENCES skills_registry(id) ON DELETE CASCADE,
    UNIQUE(skill_id,evidence_fingerprint),
    CHECK((status='proposed' AND approved_at IS NULL AND approved_version_id IS NULL)
       OR (status='approved' AND approved_at IS NOT NULL AND approved_version_id IS NOT NULL))
);

CREATE INDEX idx_rsi_proposals_created ON rsi_proposals(created_at DESC);
CREATE INDEX idx_skill_runs_entity ON skill_runs(entity_id);

ALTER TABLE rsi_experiments ADD COLUMN evidence_scope TEXT NOT NULL DEFAULT 'legacy_connectivity';
ALTER TABLE rsi_experiments ADD COLUMN promoted_version_id TEXT REFERENCES skills_registry(id) ON DELETE SET NULL;

UPDATE rsi_experiments SET promoted_version_id=(
    SELECT s.id FROM skills_registry s
    WHERE s.prev_version_id=rsi_experiments.skill_id AND s.version=rsi_experiments.candidate_version
      AND s.prompt_body=rsi_experiments.candidate_prompt
    ORDER BY s.rowid LIMIT 1
) WHERE status='promoted';
