CREATE TABLE IF NOT EXISTS categories (
    id TEXT PRIMARY KEY,
    parent_id TEXT REFERENCES categories(id),
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'custom',
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE(parent_id,name)
);
ALTER TABLE sources ADD COLUMN category_id TEXT REFERENCES categories(id);
ALTER TABLE sources ADD COLUMN suggested_category_id TEXT REFERENCES categories(id);
ALTER TABLE cognitive_nodes ADD COLUMN category_id TEXT REFERENCES categories(id);
ALTER TABLE guoxue_reflections ADD COLUMN category_id TEXT REFERENCES categories(id);
CREATE INDEX IF NOT EXISTS idx_categories_parent ON categories(parent_id,sort_order);
CREATE INDEX IF NOT EXISTS idx_sources_category ON sources(category_id);
CREATE INDEX IF NOT EXISTS idx_nodes_category ON cognitive_nodes(category_id);
INSERT OR IGNORE INTO categories(id,parent_id,name,kind,sort_order) VALUES
 ('cat-cognition',NULL,'底层认知','baseline',10),
 ('cat-learning','cat-cognition','学习与输出','baseline',10),
 ('cat-business',NULL,'事业与产品','baseline',20),
 ('cat-personal-os','cat-business','Personal OS','baseline',10),
 ('cat-commerce',NULL,'商业洞察','baseline',30),
 ('cat-wechat','cat-commerce','公众号拆解','baseline',10),
 ('cat-guoxue',NULL,'修身与国学','baseline',40);
