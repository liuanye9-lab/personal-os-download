ALTER TABLE capsule_capture_defaults ADD COLUMN default_panel TEXT NOT NULL DEFAULT 'capture'
    CHECK(default_panel IN ('capture','agents','pulse','hub'));
