ALTER TABLE skills_registry ADD COLUMN display_name TEXT;
ALTER TABLE skills_registry ADD COLUMN skill_key TEXT;
ALTER TABLE skills_registry ADD COLUMN is_current BOOLEAN NOT NULL DEFAULT 1;
UPDATE skills_registry SET display_name=name, skill_key=name WHERE skill_key IS NULL;

INSERT OR IGNORE INTO skills_registry(id,name,display_name,skill_key,bound_ui_action,bound_emp,version,prompt_body,enabled,is_current) VALUES
('skill-qingcheng-v1','qingcheng','清澄三层提纯','qingcheng','ingest.url','qingcheng','1.0.0','负责字幕降噪、3–5 段核心候选与带时间戳切分。完整保留原文；AI 高亮仅作参考，严禁写入人工标红。',1,1),
('skill-mingli-v1','mingli','明理刨根问底','mingli','drill.peel','mingli','1.0.0','每次只问一个苏格拉底问题，提供伪原因、真机制候选与失效边界反例。最终公理措辞必须由用户确认入网。',1,1),
('skill-wechat-deep-v1','wechat_deep_read','公众号深度拆解','wechat_deep_read','ingest.url','qingcheng','1.0.0','面向公众号长文：区分事实、作者观点与推演；提炼核心论证链、证据缺口、可迁移方法和失效边界。保留完整原文，不伪造引句。',1,1),
('skill-guoxue-daily-v1','guoxue_daily','每日国学定锚','guoxue_daily','guoxue.daily','qingcheng','1.0.0','按自然日结合近七天真实笔记与公理选择当天唯一国学原句；解释必须连接真实经历，不随机跳变，不编造出处。',1,1);

CREATE INDEX idx_skills_registry_current ON skills_registry(is_current,enabled,skill_key);
ALTER TABLE skill_runs ADD COLUMN skill_id TEXT REFERENCES skills_registry(id);
ALTER TABLE skill_runs ADD COLUMN skill_version TEXT;
ALTER TABLE skill_runs ADD COLUMN prefix_instruction TEXT NOT NULL DEFAULT '';
ALTER TABLE source_payloads ADD COLUMN selected_skill_id TEXT REFERENCES skills_registry(id);
ALTER TABLE source_payloads ADD COLUMN prefix_instruction TEXT NOT NULL DEFAULT '';
ALTER TABLE drill_sessions ADD COLUMN selected_skill_id TEXT REFERENCES skills_registry(id);
ALTER TABLE drill_sessions ADD COLUMN prefix_instruction TEXT NOT NULL DEFAULT '';
ALTER TABLE ingest_jobs ADD COLUMN selected_skill_id TEXT REFERENCES skills_registry(id);
ALTER TABLE ingest_jobs ADD COLUMN prefix_instruction TEXT NOT NULL DEFAULT '';
