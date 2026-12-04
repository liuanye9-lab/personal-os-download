ALTER TABLE segments ADD COLUMN retired_at DATETIME;

CREATE VIEW current_segments AS
SELECT * FROM segments WHERE retired_at IS NULL;

CREATE INDEX idx_decision_evidences_segment ON decision_evidences(segment_id) WHERE segment_id IS NOT NULL;
CREATE INDEX idx_cognitive_nodes_segment ON cognitive_nodes(segment_id) WHERE segment_id IS NOT NULL;
