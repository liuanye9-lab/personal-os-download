CREATE TABLE IF NOT EXISTS ingest_jobs (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    platform TEXT NOT NULL,
    source_id TEXT REFERENCES sources(id),
    status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','extracting','distilling','ready','failed')),
    stage TEXT NOT NULL DEFAULT '等待后台解析',
    progress INTEGER NOT NULL DEFAULT 0 CHECK(progress BETWEEN 0 AND 100),
    warnings_json TEXT NOT NULL DEFAULT '[]',
    error TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_ingest_jobs_url ON ingest_jobs(url, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ingest_jobs_status ON ingest_jobs(status, updated_at DESC);
ALTER TABLE source_payloads ADD COLUMN raw_sha256 TEXT;
ALTER TABLE source_payloads ADD COLUMN source_url TEXT;
ALTER TABLE source_payloads ADD COLUMN media_kind TEXT;
ALTER TABLE source_payloads ADD COLUMN distillation_json TEXT;
ALTER TABLE source_payloads ADD COLUMN extractor TEXT;
ALTER TABLE source_payloads ADD COLUMN extraction_warning TEXT NOT NULL DEFAULT '[]';
