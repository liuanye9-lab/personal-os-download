ALTER TABLE feishu_events ADD COLUMN message_id TEXT;
ALTER TABLE feishu_events ADD COLUMN capture_type TEXT CHECK(capture_type IN ('text','link','audio'));
ALTER TABLE feishu_events ADD COLUMN capture_input TEXT;
ALTER TABLE feishu_events ADD COLUMN asset_id TEXT;
ALTER TABLE feishu_events ADD COLUMN asset_attempt TEXT;
ALTER TABLE feishu_events ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;

CREATE UNIQUE INDEX idx_feishu_message_id ON feishu_events(message_id) WHERE message_id IS NOT NULL;
CREATE INDEX idx_feishu_inbox_asset ON feishu_events(asset_id) WHERE asset_id IS NOT NULL;
