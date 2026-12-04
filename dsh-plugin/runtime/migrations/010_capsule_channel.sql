-- personal-os:foreign-keys-off
-- Rebuild the parent table without renaming it, so all child references and
-- existing source ids survive. The migration runner checks every foreign key
-- before committing and restores foreign_keys=ON afterwards.
CREATE TABLE sources_capsule (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    domain TEXT NOT NULL,
    channel TEXT CHECK(channel IN ('feishu', 'web', 'local', 'capsule')),
    state TEXT CHECK(state IN ('todo', 'drilling', 'done', 'cold')),
    daily_quota_date TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    cold_archived_at DATETIME
);
INSERT INTO sources_capsule(id,title,domain,channel,state,daily_quota_date,created_at,cold_archived_at)
SELECT id,title,domain,channel,state,daily_quota_date,created_at,cold_archived_at FROM sources;
DROP TABLE sources;
ALTER TABLE sources_capsule RENAME TO sources;
CREATE INDEX idx_sources_quota ON sources(daily_quota_date, state);
