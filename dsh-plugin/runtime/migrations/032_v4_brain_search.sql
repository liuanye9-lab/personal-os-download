CREATE VIEW brain_active_records AS
SELECT 'source' AS kind, s.id, s.title, COALESCE(p.raw_content, '') AS body,
       s.state AS status, s.created_at, s.category_id
FROM sources s LEFT JOIN source_payloads p ON p.source_id = s.id
WHERE s.deleted_at IS NULL
UNION ALL
SELECT 'axiom', id, label,
       axiom || CASE WHEN NULLIF(failure_boundary, '') IS NULL THEN '' ELSE char(10) || failure_boundary END,
       kind, created_at, category_id
FROM cognitive_nodes
WHERE deleted_at IS NULL AND COALESCE(revoked, 0) = 0
UNION ALL
SELECT 'decision', id, question,
       COALESCE(conclusion, '') || CASE WHEN NULLIF(premortem, '') IS NULL THEN '' ELSE char(10) || premortem END,
       status, created_at, NULL
FROM decisions
WHERE deleted_at IS NULL;

CREATE VIRTUAL TABLE brain_search_index USING fts5(kind UNINDEXED, id UNINDEXED, title, body, tokenize='trigram');

INSERT INTO brain_search_index(kind,id,title,body)
SELECT kind,id,title,body FROM brain_active_records;

CREATE TRIGGER brain_index_source_insert AFTER INSERT ON sources BEGIN
    INSERT INTO brain_search_index(kind,id,title,body)
    SELECT kind,id,title,body FROM brain_active_records WHERE kind='source' AND id=new.id;
END;

CREATE TRIGGER brain_index_source_update AFTER UPDATE OF title,deleted_at ON sources BEGIN
    DELETE FROM brain_search_index WHERE kind='source' AND id=old.id;
    INSERT INTO brain_search_index(kind,id,title,body)
    SELECT kind,id,title,body FROM brain_active_records WHERE kind='source' AND id=new.id;
END;

CREATE TRIGGER brain_index_source_delete AFTER DELETE ON sources BEGIN
    DELETE FROM brain_search_index WHERE kind='source' AND id=old.id;
END;

CREATE TRIGGER brain_index_payload_insert AFTER INSERT ON source_payloads BEGIN
    DELETE FROM brain_search_index WHERE kind='source' AND id=new.source_id;
    INSERT INTO brain_search_index(kind,id,title,body)
    SELECT kind,id,title,body FROM brain_active_records WHERE kind='source' AND id=new.source_id;
END;

CREATE TRIGGER brain_index_payload_update AFTER UPDATE OF raw_content ON source_payloads BEGIN
    DELETE FROM brain_search_index WHERE kind='source' AND id=old.source_id;
    INSERT INTO brain_search_index(kind,id,title,body)
    SELECT kind,id,title,body FROM brain_active_records WHERE kind='source' AND id=new.source_id;
END;

CREATE TRIGGER brain_index_payload_delete AFTER DELETE ON source_payloads BEGIN
    DELETE FROM brain_search_index WHERE kind='source' AND id=old.source_id;
    INSERT INTO brain_search_index(kind,id,title,body)
    SELECT kind,id,title,body FROM brain_active_records WHERE kind='source' AND id=old.source_id;
END;

CREATE TRIGGER brain_index_axiom_insert AFTER INSERT ON cognitive_nodes BEGIN
    INSERT INTO brain_search_index(kind,id,title,body)
    SELECT kind,id,title,body FROM brain_active_records WHERE kind='axiom' AND id=new.id;
END;

CREATE TRIGGER brain_index_axiom_update AFTER UPDATE OF label,axiom,failure_boundary,revoked,deleted_at ON cognitive_nodes BEGIN
    DELETE FROM brain_search_index WHERE kind='axiom' AND id=old.id;
    INSERT INTO brain_search_index(kind,id,title,body)
    SELECT kind,id,title,body FROM brain_active_records WHERE kind='axiom' AND id=new.id;
END;

CREATE TRIGGER brain_index_axiom_delete AFTER DELETE ON cognitive_nodes BEGIN
    DELETE FROM brain_search_index WHERE kind='axiom' AND id=old.id;
END;

CREATE TRIGGER brain_index_decision_insert AFTER INSERT ON decisions BEGIN
    INSERT INTO brain_search_index(kind,id,title,body)
    SELECT kind,id,title,body FROM brain_active_records WHERE kind='decision' AND id=new.id;
END;

CREATE TRIGGER brain_index_decision_update AFTER UPDATE OF question,conclusion,premortem,deleted_at ON decisions BEGIN
    DELETE FROM brain_search_index WHERE kind='decision' AND id=old.id;
    INSERT INTO brain_search_index(kind,id,title,body)
    SELECT kind,id,title,body FROM brain_active_records WHERE kind='decision' AND id=new.id;
END;

CREATE TRIGGER brain_index_decision_delete AFTER DELETE ON decisions BEGIN
    DELETE FROM brain_search_index WHERE kind='decision' AND id=old.id;
END;
