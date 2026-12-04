from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
from pathlib import Path

from ..config import home
from .base import DomainError

_SCHEMA = """CREATE TABLE IF NOT EXISTS eval_cases (
    id TEXT PRIMARY KEY, task TEXT NOT NULL, skill_id TEXT, input_json TEXT NOT NULL,
    expected_json TEXT NOT NULL, assertion_json TEXT NOT NULL, case_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
)"""


def canonical_case(case: dict) -> dict:
    return {"id": case["id"], "task": case["task"], "skill_id": case.get("skill_id"),
            "input": case["input"], "expected": case["expected"], "assertion": case["assertion"]}


def case_hash(case: dict) -> str:
    return hashlib.sha256(json.dumps(canonical_case(case), ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def dataset_hash(cases: list[dict]) -> str:
    canonical = [canonical_case(case) for case in sorted(cases, key=lambda item: item["id"])]
    return hashlib.sha256(json.dumps(canonical, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


class PrivateHoldout:
    """Separate SQLite file; callers receive aggregates, never private prompts or output logs."""

    def __init__(self, path: Path | None = None):
        self.path = path or home() / "eval-private" / "holdout.db"

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.path.parent, 0o700)
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(_SCHEMA)
        if self.path.exists():
            os.chmod(self.path, 0o600)
        return conn

    def seal(self, cases: list[dict], created_at: str) -> str:
        if not cases:
            raise DomainError("私有验收集不能为空")
        ids = [case["id"] for case in cases]
        if len(ids) != len(set(ids)):
            raise DomainError("私有验收集 case id 重复")
        with self._connect() as conn:
            if conn.execute("SELECT COUNT(*) FROM eval_cases").fetchone()[0]:
                raise DomainError("private_holdout 已冻结，禁止覆写或追加")
            for case in cases:
                conn.execute("""INSERT INTO eval_cases(id,task,skill_id,input_json,expected_json,assertion_json,case_hash,created_at)
                    VALUES (?,?,?,?,?,?,?,?)""", (case["id"], case["task"], case.get("skill_id"),
                    json.dumps(case["input"], ensure_ascii=False), json.dumps(case["expected"], ensure_ascii=False),
                    json.dumps(case["assertion"], ensure_ascii=False), case_hash(case), created_at))
        return dataset_hash(cases)

    @staticmethod
    def _cases(conn: sqlite3.Connection) -> list[dict]:
        rows = conn.execute("SELECT * FROM eval_cases ORDER BY id").fetchall()
        return [{"id": row["id"], "task": row["task"], "skill_id": row["skill_id"],
                 "input": json.loads(row["input_json"]), "expected": json.loads(row["expected_json"]),
                 "assertion": json.loads(row["assertion_json"])} for row in rows]

    def verify(self, expected_dataset_hash: str) -> int:
        with self._connect() as conn:
            cases = self._cases(conn)
        if not cases or not hmac.compare_digest(dataset_hash(cases), expected_dataset_hash):
            raise DomainError("private_holdout SHA-256 校验失败：冻结验收集已被篡改")
        return len(cases)

    def verified_cases(self, expected_dataset_hash: str) -> list[dict]:
        self.verify(expected_dataset_hash)
        with self._connect() as conn:
            return self._cases(conn)


class DevSelectionStore:
    """Independent development database; the core DB capability cannot read candidate-selection cases."""

    def __init__(self, path: Path | None = None):
        self.path = path or home() / "eval-dev" / "select.db"

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.path.parent, 0o700)
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""CREATE TABLE IF NOT EXISTS eval_cases(
            id TEXT PRIMARY KEY,task TEXT NOT NULL,skill_id TEXT,input_json TEXT NOT NULL,
            expected_json TEXT NOT NULL,assertion_json TEXT NOT NULL,source_signal_id TEXT,
            case_hash TEXT NOT NULL UNIQUE,created_at TEXT NOT NULL)""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS dev_cases_no_update BEFORE UPDATE ON eval_cases
            BEGIN SELECT RAISE(ABORT,'dev_select cases are immutable'); END""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS dev_cases_no_delete BEFORE DELETE ON eval_cases
            BEGIN SELECT RAISE(ABORT,'dev_select cases are immutable'); END""")
        os.chmod(self.path, 0o600)
        return conn

    def add(self, case: dict, source_signal_id: str | None, digest: str, created_at: str) -> None:
        with self._connect() as conn:
            conn.execute("""INSERT INTO eval_cases(id,task,skill_id,input_json,expected_json,assertion_json,
                source_signal_id,case_hash,created_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                (case["id"], case["task"], case.get("skill_id"), json.dumps(case["input"], ensure_ascii=False),
                 json.dumps(case["expected"], ensure_ascii=False), json.dumps(case["assertion"], ensure_ascii=False),
                 source_signal_id, digest, created_at))

    def get(self, case_id: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM eval_cases WHERE id=?", (case_id,)).fetchone()
        return self._parse(row) if row else None

    def cases(self, skill_id: str | None = None) -> list[dict]:
        sql = "SELECT * FROM eval_cases"
        params = ()
        if skill_id is not None:
            sql += " WHERE skill_id=?"
            params = (skill_id,)
        with self._connect() as conn:
            rows = conn.execute(sql + " ORDER BY created_at,id", params).fetchall()
        return [self._parse(row) for row in rows]

    def count(self) -> int:
        with self._connect() as conn:
            return conn.execute("SELECT COUNT(*) FROM eval_cases").fetchone()[0]

    @staticmethod
    def _parse(row: sqlite3.Row) -> dict:
        return {"id": row["id"], "dataset": "dev_select", "task": row["task"], "skill_id": row["skill_id"],
                "input": json.loads(row["input_json"]), "expected": json.loads(row["expected_json"]),
                "assertion": json.loads(row["assertion_json"]), "source_signal_id": row["source_signal_id"],
                "case_hash": row["case_hash"], "created_at": row["created_at"]}
