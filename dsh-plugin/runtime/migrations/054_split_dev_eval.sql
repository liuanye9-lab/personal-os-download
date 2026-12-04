CREATE TABLE skill_contracts_v5 (
    id TEXT PRIMARY KEY,
    skill_id TEXT NOT NULL,
    case_id TEXT NOT NULL,
    required INTEGER NOT NULL DEFAULT 1 CHECK(required IN (0,1)),
    created_at TEXT NOT NULL,
    UNIQUE(skill_id,case_id)
);
INSERT INTO skill_contracts_v5(id,skill_id,case_id,required,created_at)
SELECT id,skill_id,case_id,required,created_at FROM skill_contracts;
DROP TABLE skill_contracts;
ALTER TABLE skill_contracts_v5 RENAME TO skill_contracts;
CREATE INDEX idx_skill_contracts ON skill_contracts(skill_id,required);
CREATE TRIGGER skill_contracts_no_update BEFORE UPDATE ON skill_contracts BEGIN SELECT RAISE(ABORT,'skill contracts are immutable'); END;
CREATE TRIGGER skill_contracts_no_delete BEFORE DELETE ON skill_contracts BEGIN SELECT RAISE(ABORT,'skill contracts are immutable'); END;
