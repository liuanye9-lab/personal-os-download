CREATE TABLE weekly_digest_deliveries (
    report_id TEXT NOT NULL REFERENCES weekly_cognitive_digests(id) ON DELETE CASCADE,
    target_key TEXT NOT NULL,
    target_label TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('sending','sent','failed')),
    claim_id TEXT NOT NULL,
    claimed_at TEXT NOT NULL,
    message_id TEXT,
    error TEXT,
    PRIMARY KEY(report_id, target_key)
);
