CREATE TABLE feeds (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL DEFAULT 'rss' CHECK(kind IN ('rss','youtube','podcast')),
    channel_name TEXT NOT NULL,
    avatar_url TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    default_skill_id TEXT REFERENCES skills_registry(id),
    last_fetched_at TEXT,
    enabled BOOLEAN NOT NULL DEFAULT 1,
    last_error TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE feed_items (
    id TEXT PRIMARY KEY,
    feed_id TEXT NOT NULL REFERENCES feeds(id) ON DELETE CASCADE,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    published_at TEXT,
    summary TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    media_url TEXT NOT NULL DEFAULT '',
    read_at TEXT,
    relevance_score REAL NOT NULL DEFAULT 0 CHECK(relevance_score BETWEEN 0 AND 1),
    relevance_keywords TEXT NOT NULL DEFAULT '[]',
    source_id TEXT REFERENCES sources(id),
    extractor TEXT,
    anchors_json TEXT NOT NULL DEFAULT '[]',
    fetched_at TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE(feed_id,external_id),
    UNIQUE(feed_id,url)
);
CREATE INDEX idx_feed_items_feed ON feed_items(feed_id,published_at DESC);
CREATE INDEX idx_feed_items_relevance ON feed_items(relevance_score DESC,published_at DESC);
CREATE INDEX idx_feed_items_source ON feed_items(source_id);
CREATE VIRTUAL TABLE feed_items_fts USING fts5(id UNINDEXED,title,summary,content,tokenize='trigram');
CREATE TRIGGER feed_items_fts_insert AFTER INSERT ON feed_items BEGIN
    INSERT INTO feed_items_fts(id,title,summary,content) VALUES(new.id,new.title,new.summary,new.content);
END;
CREATE TRIGGER feed_items_fts_update AFTER UPDATE OF title,summary,content ON feed_items BEGIN
    DELETE FROM feed_items_fts WHERE id=old.id;
    INSERT INTO feed_items_fts(id,title,summary,content) VALUES(new.id,new.title,new.summary,new.content);
END;
CREATE TRIGGER feed_items_fts_delete AFTER DELETE ON feed_items BEGIN
    DELETE FROM feed_items_fts WHERE id=old.id;
END;
INSERT OR IGNORE INTO feeds(id,url,kind,channel_name,category,enabled) VALUES
('feed-openai','https://openai.com/news/rss.xml','rss','OpenAI News','AI 前沿',0),
('feed-deepmind','https://deepmind.google/blog/rss.xml','rss','Google DeepMind','AI 前沿',0),
('feed-huggingface','https://huggingface.co/blog/feed.xml','rss','Hugging Face Blog','AI 工程',0);
