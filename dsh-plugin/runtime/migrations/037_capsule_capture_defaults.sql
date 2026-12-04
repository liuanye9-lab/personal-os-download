CREATE TABLE IF NOT EXISTS capsule_capture_defaults (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    skill_id TEXT,
    prefix_instruction TEXT NOT NULL DEFAULT '',
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE voice_drafts ADD COLUMN selected_skill_id TEXT;
ALTER TABLE voice_drafts ADD COLUMN prefix_instruction TEXT NOT NULL DEFAULT '';
