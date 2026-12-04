ALTER TABLE workflow_run_steps ADD COLUMN depends_on_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE workflow_run_steps ADD COLUMN on_rework_target TEXT;
ALTER TABLE workflow_run_steps ADD COLUMN max_auto_loops INTEGER NOT NULL DEFAULT 0;
ALTER TABLE workflow_run_steps ADD COLUMN auto_loop_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE workflow_run_steps ADD COLUMN tools_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE workflow_run_steps ADD COLUMN tool_inputs_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE workflow_run_steps ADD COLUMN tool_receipts_json TEXT NOT NULL DEFAULT '[]';
ALTER TABLE workflow_run_steps ADD COLUMN review_json TEXT;

UPDATE workflow_run_steps SET depends_on_json=json_array((
    SELECT previous.template_step_id FROM workflow_run_steps previous
    WHERE previous.run_id=workflow_run_steps.run_id AND previous.position=workflow_run_steps.position-1
)) WHERE position>0;

CREATE TABLE workflow_blackboard (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
    step_id TEXT REFERENCES workflow_run_steps(id) ON DELETE SET NULL,
    kind TEXT NOT NULL,
    content_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_workflow_blackboard_run ON workflow_blackboard(run_id,created_at,id);
