from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import PROJECT_ROOT, ensure_home, home

LOCAL_DOCUMENT_PATH_PREFIX = "/api/ingest/document/"

EMPLOYEES = [
    ("xiaoye", "小叶", "主控与例外干预", "codex_cli", "gpt-5"),
    ("qingcheng", "清澄", "素材降噪与时间戳切片", "gemini", "gemini-2.5-pro"),
    ("mingli", "明理", "苏格拉底追问与反例挑战", "codex_cli", "gpt-5"),
    ("luban", "鲁班", "隔离分支编码执行", "codex_cli", "gpt-5"),
    ("tiemian", "铁面", "异构只读监理与熔断", "gemini", "gemini-2.5-pro"),
]


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, path: Path | None = None):
        ensure_home()
        self.path = path or home() / "core.db"
        self._local = threading.local()
        self.migrate()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _shared_connection(self) -> sqlite3.Connection:
        """Reuse one WAL connection per Database and thread for hot read/write paths.

        Public connect() intentionally keeps returning an independent connection for
        callers that own its lifecycle with closing() or explicit close().
        """
        conn = getattr(self._local, "connection", None)
        if conn is None:
            conn = self.connect()
            self._local.connection = conn
        return conn

    @staticmethod
    def _execute_script(conn: sqlite3.Connection, sql: str) -> None:
        """Execute a migration without executescript's implicit COMMIT.

        sqlite3.complete_statement respects strings/comments, so the schema change and its
        schema_migrations row can commit (or roll back) as one unit.
        """
        buffer = ""
        for line in sql.splitlines(keepends=True):
            buffer += line
            if sqlite3.complete_statement(buffer):
                statement = buffer.strip()
                if statement:
                    conn.execute(statement)
                buffer = ""
        if buffer.strip():
            raise sqlite3.OperationalError("Incomplete SQL migration statement")

    @staticmethod
    def _restore_ingest_dispatch_columns(conn: sqlite3.Connection) -> None:
        """Repair additive v2.3 columns if a later table rebuild omitted them."""
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ingest_jobs'").fetchone():
            return
        columns = {row[1] for row in conn.execute("PRAGMA table_info(ingest_jobs)")}
        if "selected_skill_id" not in columns:
            conn.execute("ALTER TABLE ingest_jobs ADD COLUMN selected_skill_id TEXT REFERENCES skills_registry(id)")
        if "prefix_instruction" not in columns:
            conn.execute("ALTER TABLE ingest_jobs ADD COLUMN prefix_instruction TEXT NOT NULL DEFAULT ''")

    def migrate(self) -> None:
        bundled = Path(__file__).with_name("migrations")
        migrations_dir = bundled if bundled.is_dir() else PROJECT_ROOT / "migrations"
        migrations = sorted(migrations_dir.glob("*.sql"))
        if not migrations:
            raise RuntimeError("找不到 Personal OS 的 SQL 迁移文件")
        conn = self.connect()
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at DATETIME DEFAULT CURRENT_TIMESTAMP)")
            applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
            # 041_decision_tier.sql was renumbered to make room for another
            # independently developed migration. Existing installations have
            # already committed its column and index; record the new alias
            # instead of executing the same schema change a second time.
            renamed_migrations = {"042_decision_tier.sql": "041_decision_tier.sql"}
            if "018_personal_skills.sql" in applied:
                self._restore_ingest_dispatch_columns(conn)
            for file in migrations:
                if file.name in applied:
                    continue
                previous_name = renamed_migrations.get(file.name)
                if previous_name and previous_name in applied:
                    conn.execute("INSERT INTO schema_migrations(version) VALUES (?)", (file.name,))
                    applied.add(file.name)
                    continue
                script = file.read_text(encoding="utf-8")
                disable_foreign_keys = script.startswith("-- personal-os:foreign-keys-off")
                if disable_foreign_keys:
                    # Table rebuilds require this before BEGIN. A full integrity
                    # check below must pass before the migration can commit.
                    conn.execute("PRAGMA foreign_keys=OFF")
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    self._execute_script(conn, script)
                    if disable_foreign_keys and conn.execute("PRAGMA foreign_key_check").fetchall():
                        raise RuntimeError("迁移后的外键完整性检查失败")
                    conn.execute("INSERT INTO schema_migrations(version) VALUES (?)", (file.name,))
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
                finally:
                    if disable_foreign_keys:
                        conn.execute("PRAGMA foreign_keys=ON")
            for employee in EMPLOYEES:
                conn.execute("INSERT OR IGNORE INTO employees(id,name,role,provider,model) VALUES (?,?,?,?,?)", employee)
            os.chmod(self.path, 0o600)
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self._shared_connection()
        depth = getattr(self._local, "transaction_depth", 0)
        savepoint = f"pos_nested_{depth}"
        committed = False
        try:
            conn.execute(f"SAVEPOINT {savepoint}" if depth else "BEGIN IMMEDIATE")
            self._local.transaction_depth = depth + 1
            yield conn
            conn.execute(f"RELEASE SAVEPOINT {savepoint}" if depth else "COMMIT")
            committed = depth == 0
        except Exception:
            if depth:
                conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            elif conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            self._local.transaction_depth = depth
            if committed:
                from .change_events import changes
                changes.publish()

    def fetch(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        conn = self._shared_connection()
        return [dict(row) for row in conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple = ()) -> dict[str, Any] | None:
        rows = self.fetch(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params: tuple = ()) -> None:
        with self.transaction() as conn:
            conn.execute(sql, params)

    WIKI_ENTITIES = {"source", "segment", "cognitive_node", "drill_session", "decision", "guoxue_reflection"}
    LOCAL_ONLY_WIKI_ENTITIES = {"project_asset", "trust_ledger"}
    _WIKI_REFERENCES = {
        "source": "SELECT :entity_id, NULL",
        "segment": "SELECT source_id, NULL FROM segments WHERE id=:entity_id",
        "drill_session": """SELECT g.source_id, NULL FROM drill_sessions d JOIN segments g ON g.id=d.segment_id
                            WHERE d.id=:entity_id""",
        "cognitive_node": "SELECT NULL, :entity_id",
        "decision": """SELECT COALESCE(e.source_id,g.source_id), e.node_id FROM decision_evidences e
                       LEFT JOIN segments g ON g.id=e.segment_id WHERE e.decision_id=:entity_id""",
        "guoxue_reflection": """SELECT NULL, node_id FROM guoxue_reflections WHERE id=:entity_id
                                UNION ALL SELECT NULL, other_node_id FROM guoxue_reflections WHERE id=:entity_id""",
    }

    @staticmethod
    def _from_private_document(conn, entity_type: str, entity_id: str) -> bool:
        references = Database._WIKI_REFERENCES.get(entity_type)
        if references is None:
            return False
        return conn.execute(
            f"""WITH RECURSIVE entity(source_id,node_id) AS ({references}),
                ancestors(id) AS (
                    SELECT node_id FROM entity WHERE node_id IS NOT NULL
                    UNION SELECT e.from_node_id FROM cognitive_edges e JOIN ancestors a ON a.id=e.to_node_id
                ), sources(id) AS (
                    SELECT source_id FROM entity
                    UNION SELECT COALESCE(n.source_id,g.source_id) FROM ancestors a
                    JOIN cognitive_nodes n ON n.id=a.id LEFT JOIN segments g ON g.id=n.segment_id
                )
                SELECT 1 FROM sources s JOIN source_payloads p ON p.source_id=s.id
                WHERE p.source_url LIKE :prefix LIMIT 1""",
            {"entity_id": entity_id, "prefix": LOCAL_DOCUMENT_PATH_PREFIX + "%"},
        ).fetchone() is not None

    def outbox(self, conn: sqlite3.Connection, entity_type: str, entity_id: str, operation: str, payload: dict, target: str | None = None) -> None:
        self.outbox_static(conn, entity_type, entity_id, operation, payload, target)

    @staticmethod
    def outbox_static(conn, entity_type: str, entity_id: str, operation: str, payload: dict, target: str | None = None) -> bool:
        import uuid
        target = target or ("feishu_wiki" if entity_type in Database.WIKI_ENTITIES else "feishu")
        # 项目凭证和信任账本没有公开 Wiki 投影；即使记录被改写也必须失败关闭。
        if target.startswith("feishu") and entity_type in Database.LOCAL_ONLY_WIKI_ENTITIES:
            return False
        if target == "feishu_wiki" and Database._from_private_document(conn, entity_type, entity_id):
            return False
        enriched = dict(payload)
        enriched.setdefault("target", target)
        if target == "feishu_wiki" and not enriched.get("markdown"):
            from .feishu_wiki import archive_document
            document = archive_document(conn, entity_type, entity_id, operation, enriched)
            if document:
                enriched.update(document)
        conn.execute(
            "INSERT INTO sync_outbox(id,entity_type,entity_id,operation,payload_json,target) VALUES (?,?,?,?,?,?)",
            (str(uuid.uuid4()), entity_type, entity_id, operation, json.dumps(enriched, ensure_ascii=False), target),
        )
        return True

    def check_permissions(self) -> dict[str, Any]:
        mode = self.path.stat().st_mode & 0o777
        conn = self.connect()
        try:
            journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            foreign_keys = conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        finally:
            conn.close()
        return {"path": str(self.path), "mode": oct(mode), "valid": mode == 0o600, "journal_mode": journal_mode, "foreign_keys": foreign_keys}
