CREATE TABLE cognitive_conflict_reviews (
    id TEXT PRIMARY KEY,
    assessment_key TEXT NOT NULL UNIQUE,
    axiom_id TEXT NOT NULL REFERENCES cognitive_nodes(id) ON DELETE CASCADE,
    replacement_id TEXT REFERENCES cognitive_nodes(id) ON DELETE CASCADE,
    action TEXT NOT NULL CHECK(action IN ('keep','revise','reject')),
    previous_statement TEXT NOT NULL,
    candidate_statement TEXT NOT NULL,
    revision_statement TEXT,
    previous_snapshot_json TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL,
    acted_at TEXT NOT NULL,
    CHECK((action='revise' AND replacement_id IS NOT NULL AND revision_statement IS NOT NULL)
       OR (action!='revise' AND replacement_id IS NULL AND revision_statement IS NULL))
);
CREATE INDEX cognitive_conflict_reviews_axiom ON cognitive_conflict_reviews(axiom_id, acted_at);
CREATE INDEX cognitive_conflict_reviews_replacement ON cognitive_conflict_reviews(replacement_id);
