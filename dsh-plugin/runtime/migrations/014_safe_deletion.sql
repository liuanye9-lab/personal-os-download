-- personal-os:foreign-keys-off
CREATE TABLE decisions_next (
    id TEXT PRIMARY KEY,
    question TEXT NOT NULL,
    mood_state TEXT CHECK(mood_state IN ('心流', '平稳', '焦躁')),
    blind_guess TEXT,
    conclusion TEXT,
    premortem TEXT,
    status TEXT CHECK(status IN ('tracking', 'verified', 'falsified', 'archived')),
    confidence INTEGER CHECK(confidence BETWEEN 0 AND 100),
    review_due_at DATETIME,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    archived_at TEXT,
    archive_reason TEXT
);
INSERT INTO decisions_next(id,question,mood_state,blind_guess,conclusion,premortem,status,confidence,review_due_at,created_at,archived_at,archive_reason)
SELECT id,question,mood_state,blind_guess,conclusion,premortem,status,confidence,review_due_at,created_at,NULL,NULL FROM decisions;
DROP TABLE decisions;
ALTER TABLE decisions_next RENAME TO decisions;
CREATE INDEX idx_decisions_review ON decisions(review_due_at, status);
