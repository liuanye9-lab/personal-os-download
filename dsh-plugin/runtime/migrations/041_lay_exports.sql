CREATE TABLE lay_exports (
    export_id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    entity_revision TEXT NOT NULL,
    target_type TEXT NOT NULL,
    source_ref TEXT NOT NULL UNIQUE,
    lay_root TEXT NOT NULL,
    vault_path TEXT NOT NULL,
    proposal_id TEXT,
    expected_hash TEXT,
    canonical_path TEXT,
    state TEXT NOT NULL CHECK(state IN ('staging','staged','approving','exported','failed','needs_reconcile')),
    error_code TEXT,
    error_detail TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(entity_type,entity_id,entity_revision,target_type)
);

CREATE UNIQUE INDEX idx_lay_exports_proposal
ON lay_exports(proposal_id) WHERE proposal_id IS NOT NULL;

CREATE INDEX idx_lay_exports_entity
ON lay_exports(entity_type,entity_id,created_at);
