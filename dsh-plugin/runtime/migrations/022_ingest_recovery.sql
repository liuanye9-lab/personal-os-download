-- personal-os:foreign-keys-off
CREATE TABLE ingest_jobs_v22 (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    platform TEXT NOT NULL,
    source_id TEXT REFERENCES sources(id),
    status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','extracting','distilling','ready','failed','interrupted')),
    stage TEXT NOT NULL DEFAULT '等待后台解析',
    progress INTEGER NOT NULL DEFAULT 0 CHECK(progress BETWEEN 0 AND 100),
    warnings_json TEXT NOT NULL DEFAULT '[]',
    error TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    completed_at TEXT,
    selected_skill_id TEXT REFERENCES skills_registry(id),
    prefix_instruction TEXT NOT NULL DEFAULT ''
);
INSERT INTO ingest_jobs_v22 SELECT id,url,platform,source_id,status,stage,progress,warnings_json,error,
    created_at,updated_at,completed_at,selected_skill_id,prefix_instruction FROM ingest_jobs;
DROP TABLE ingest_jobs;
ALTER TABLE ingest_jobs_v22 RENAME TO ingest_jobs;
CREATE INDEX idx_ingest_jobs_url ON ingest_jobs(url, created_at DESC);
CREATE INDEX idx_ingest_jobs_status ON ingest_jobs(status, updated_at DESC);
