CREATE TABLE project_assets (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL CHECK(length(trim(title)) > 0),
    client_alias TEXT NOT NULL CHECK(length(trim(client_alias)) > 0),
    industry TEXT NOT NULL DEFAULT '',
    value_band TEXT NOT NULL DEFAULT '',
    is_private INTEGER NOT NULL DEFAULT 1 CHECK(is_private IN (0,1)),
    category_id TEXT REFERENCES categories(id),
    why_paid TEXT NOT NULL DEFAULT '',
    real_pain TEXT NOT NULL DEFAULT '',
    solution_actions TEXT NOT NULL DEFAULT '',
    verified_value TEXT NOT NULL DEFAULT '',
    transferable_knowhow TEXT NOT NULL DEFAULT '',
    total_hours REAL NOT NULL DEFAULT 0 CHECK(total_hours >= 0),
    compounding_hours REAL NOT NULL DEFAULT 0 CHECK(compounding_hours >= 0),
    consumptive_hours REAL NOT NULL DEFAULT 0 CHECK(consumptive_hours >= 0),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    deleted_at TEXT,
    CHECK(compounding_hours + consumptive_hours <= total_hours + 0.000000001)
);
CREATE INDEX idx_project_assets_active ON project_assets(deleted_at,created_at);
CREATE INDEX idx_project_assets_category ON project_assets(category_id,deleted_at);
CREATE INDEX idx_project_assets_industry ON project_assets(industry,deleted_at);

CREATE TABLE trust_ledger (
    id TEXT PRIMARY KEY,
    project_asset_id TEXT NOT NULL REFERENCES project_assets(id) ON DELETE CASCADE,
    counterparty_alias TEXT NOT NULL CHECK(length(trim(counterparty_alias)) > 0),
    problem_solved TEXT NOT NULL DEFAULT '',
    promise_kept TEXT NOT NULL DEFAULT '',
    recognized_domain TEXT NOT NULL DEFAULT '',
    is_private INTEGER NOT NULL DEFAULT 1 CHECK(is_private IN (0,1)),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    deleted_at TEXT
);
CREATE INDEX idx_trust_ledger_project ON trust_ledger(project_asset_id,deleted_at);
CREATE INDEX idx_trust_ledger_domain ON trust_ledger(recognized_domain,deleted_at);

ALTER TABLE cognitive_nodes ADD COLUMN project_asset_id TEXT REFERENCES project_assets(id) ON DELETE SET NULL;
CREATE INDEX idx_nodes_project_asset ON cognitive_nodes(project_asset_id,deleted_at);

CREATE VIEW project_asset_search_records AS
SELECT id,client_alias,industry,transferable_knowhow FROM project_assets WHERE deleted_at IS NULL;
CREATE VIRTUAL TABLE project_asset_search_index USING fts5(
    id UNINDEXED,client_alias,industry,transferable_knowhow,tokenize='trigram'
);
INSERT INTO project_asset_search_index(id,client_alias,industry,transferable_knowhow)
SELECT id,client_alias,industry,transferable_knowhow FROM project_asset_search_records;
CREATE TRIGGER project_asset_index_insert AFTER INSERT ON project_assets BEGIN
    INSERT INTO project_asset_search_index(id,client_alias,industry,transferable_knowhow)
    SELECT id,client_alias,industry,transferable_knowhow FROM project_asset_search_records WHERE id=new.id;
END;
CREATE TRIGGER project_asset_index_update AFTER UPDATE OF client_alias,industry,transferable_knowhow,deleted_at ON project_assets BEGIN
    DELETE FROM project_asset_search_index WHERE id=old.id;
    INSERT INTO project_asset_search_index(id,client_alias,industry,transferable_knowhow)
    SELECT id,client_alias,industry,transferable_knowhow FROM project_asset_search_records WHERE id=new.id;
END;
CREATE TRIGGER project_asset_index_delete AFTER DELETE ON project_assets BEGIN
    DELETE FROM project_asset_search_index WHERE id=old.id;
END;

INSERT OR IGNORE INTO skills_registry(
    id,name,display_name,skill_key,bound_ui_action,bound_emp,version,prompt_body,enabled,is_current
) VALUES (
    'skill-project-review-v1','project_business_review','项目 5 问商业复盘','project_business_review',
    'project.review','mingli','1.0.0',
    '逐问引导用户复盘真实项目：客户为什么付费、真实痛点、解决动作、已验证价值、可迁移经验。每次只问一个问题；不得替用户编造成果、客户、金额或复用次数。只处理客户代号、行业标签与量级区间，不索取客户原名、联系人、合同编号或商业机密。AI 只形成候选草稿，入账必须由本人确认。',
    1,1
);
