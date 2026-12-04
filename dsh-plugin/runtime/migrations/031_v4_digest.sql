CREATE TABLE weekly_cognitive_digests (
    id TEXT PRIMARY KEY,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    evidence_start_at TEXT NOT NULL,
    evidence_end_at TEXT NOT NULL,
    evidence_sha256 TEXT NOT NULL,
    insights_json TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    feishu_state TEXT NOT NULL DEFAULT 'ready' CHECK(feishu_state IN ('ready','sending','sent','failed')),
    feishu_claimed_at TEXT,
    feishu_message_id TEXT,
    feishu_error TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(period_start, period_end, evidence_sha256)
);
