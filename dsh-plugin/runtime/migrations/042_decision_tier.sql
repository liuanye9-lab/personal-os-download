ALTER TABLE decisions ADD COLUMN tier TEXT NOT NULL DEFAULT 'major' CHECK(tier IN ('light','major'));
CREATE INDEX idx_decisions_tier_created ON decisions(tier,created_at DESC);
