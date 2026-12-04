-- AI reference highlights are advisory only and are deliberately separate from marked_by_human.
ALTER TABLE segments ADD COLUMN ai_highlight BOOLEAN NOT NULL DEFAULT 0;
ALTER TABLE segments ADD COLUMN ai_highlight_score REAL NOT NULL DEFAULT 0;
ALTER TABLE segments ADD COLUMN ai_highlight_reason TEXT;
CREATE INDEX idx_segments_ai_reference ON segments(source_id, ai_highlight, ai_highlight_score);
