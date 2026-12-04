from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .config import load_config
from .human_gate import kill_switch_state
from .observability import log_event

CATEGORIES = {
    "source": "01_深度素材与三层总结", "segment": "01_深度素材与三层总结",
    "cognitive_node": "02_第一性原理与思维导图", "drill_session": "02_第一性原理与思维导图",
    "decision": "03_决策档案与复盘", "guoxue_reflection": "04_每日国学与感悟",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _doc(entity_type: str, title: str, lines: list[str]) -> dict[str, str]:
    return {"title": title or "Personal OS 沉淀", "category": CATEGORIES[entity_type], "markdown": "\n\n".join(lines).strip() + "\n"}


def archive_document(conn, entity_type: str, entity_id: str, operation: str, payload: dict) -> dict[str, str] | None:
    """Render inside the caller's transaction so the mirror includes its latest writes."""
    if payload.get("markdown"):
        return {"title": str(payload.get("title") or "Personal OS 沉淀"), "category": str(payload.get("category") or CATEGORIES.get(entity_type, CATEGORIES["source"])), "markdown": str(payload["markdown"])}
    if entity_type == "source":
        row = conn.execute("SELECT * FROM sources WHERE id=?", (entity_id,)).fetchone()
        if not row:
            return None
        payload_row = conn.execute("SELECT raw_content,distillation_json FROM source_payloads WHERE source_id=?", (entity_id,)).fetchone()
        distillation = json.loads(payload_row["distillation_json"]) if payload_row and payload_row["distillation_json"] else None
        if distillation:
            lines = [f"# {row['title']}", f"领域：{row['domain']}", "## 第一层 · 反常识核心洞察"]
            for index, item in enumerate(distillation.get("insights", []), 1):
                lines.append(f"### {index}. {item['statement']}\n\n因果机制：{item['mechanism']}\n\n关键数据：{item['key_data']}\n\n> 原文证据 `{item['anchor']}`：{item['evidence']}")
            lines.append("## 第二层 · 带锚点逻辑骨架")
            lines += [f"### `{item['anchor']}` {item['title']}\n{item['logic']}" for item in distillation.get("skeleton", [])]
            lines.append(f"## 第三层 · 100% 完整原文 / 逐字稿\n\n{payload_row['raw_content']}")
            return _doc(entity_type, row["title"], lines)
        segments = conn.execute("SELECT * FROM current_segments WHERE source_id=? ORDER BY timecode", (entity_id,)).fetchall()
        lines = [f"# {row['title']}", f"领域：{row['domain']}"]
        lines += [f"## `{item['timecode']}`\n{item['content']}" + (f"\n\n> 人工标红：{item['keyword']}" if item["marked_by_human"] else "") for item in segments]
        return _doc(entity_type, row["title"], lines)
    if entity_type == "segment":
        row = conn.execute("SELECT s.*,src.title AS source_title FROM segments s JOIN sources src ON src.id=s.source_id WHERE s.id=?", (entity_id,)).fetchone()
        if not row:
            return None
        return _doc(entity_type, f"标红 · {row['source_title']}", [f"# 标红 · {row['source_title']}", f"> {row['content']}", f"关键词：{row['keyword'] or payload.get('keyword') or '未填写'}", f"标红状态：{'已标红' if row['marked_by_human'] else '已取消'}"])
    if entity_type == "cognitive_node":
        row = conn.execute("SELECT * FROM cognitive_nodes WHERE id=?", (entity_id,)).fetchone()
        if not row:
            return None
        lines = [f"# {row['label']}", row["axiom"], f"## 失效边界\n{row['failure_boundary'] or '待补全'}", f"状态：{'已撤回' if row['revoked'] else row['kind']} · 置信度：{row['confidence']}%"]
        if row["guoxue_quote"]:
            lines.append(f"## 国学对撞\n{row['guoxue_classic'] or ''}\n\n> {row['guoxue_quote']}")
        return _doc(entity_type, row["label"], lines)
    if entity_type == "drill_session":
        row = conn.execute("SELECT d.*,s.content FROM drill_sessions d JOIN segments s ON s.id=d.segment_id WHERE d.id=?", (entity_id,)).fetchone()
        if not row:
            return None
        branches = conn.execute("SELECT * FROM drill_branches WHERE session_id=? ORDER BY position,created_at", (entity_id,)).fetchall()
        lines = [f"# 思维树 · {row['question']}", f"> {row['content']}", f"## 问题\n{row['question']}"]
        lines += [f"- **{item['label']}**（{item['status']}）：{item['text']}" for item in branches] or ["尚未生成分支"]
        return _doc(entity_type, f"思维树 · {row['question']}", lines)
    if entity_type == "decision":
        row = conn.execute("SELECT * FROM decisions WHERE id=?", (entity_id,)).fetchone()
        if not row:
            return None
        evidence = conn.execute("SELECT evidence_type,summary FROM decision_evidences WHERE decision_id=? ORDER BY evidence_type", (entity_id,)).fetchall()
        lines = [f"# {row['question']}", f"状态：{row['status']} · 把握度：{row['confidence']}%", f"## 拍板\n{row['conclusion'] or '尚未拍板'}", f"## 事前验尸\n{row['premortem'] or '未填写'}"]
        lines += [f"## {item['evidence_type']} 锚点\n{item['summary']}" for item in evidence]
        if row["review_due_at"]:
            lines.append(f"30 天复盘：{row['review_due_at']}")
        return _doc(entity_type, row["question"], lines)
    if entity_type == "guoxue_reflection":
        row = conn.execute("SELECT * FROM guoxue_reflections WHERE id=?", (entity_id,)).fetchone()
        if not row:
            return None
        return _doc(entity_type, f"国学感悟 · {row['classic'] or '每日一课'}", [f"# 国学感悟 · {row['classic'] or '每日一课'}", f"> {row['quote']}", row["reflection"], f"记录时间：{row['created_at']}"])
    return None


class FeishuWikiSync:
    def __init__(self, db=None, bridge=None):
        if db is None:
            from .db import Database
            db = Database()
        self.db, self.bridge = db, bridge
        self._login_cache: tuple[float, bool] | None = None

    def _bridge(self):
        if self.bridge is None:
            from .feishu import FeishuBridge
            self.bridge = FeishuBridge(self.db)
        return self.bridge

    @property
    def native_cli(self) -> bool:
        configured = os.environ.get("POS_FEISHU_CLI") or load_config().get("feishu_cli", "")
        return Path(configured).name.lower() in {"lark-cli", "lark-cli.exe"} or os.environ.get("POS_FEISHU_NATIVE_CLI") == "1"

    @staticmethod
    def _result(response: dict) -> dict:
        value = response.get("result", {})
        return value if isinstance(value, dict) else {}

    def logged_in(self) -> bool:
        if self._login_cache and time.monotonic() - self._login_cache[0] < 60:
            return self._login_cache[1]
        try:
            bridge = self._bridge()
            if not bridge.executable:
                return False
            args = ["wiki", "+space-list", "--as", "user", "--format", "json"] if self.native_cli else ["auth", "status", "--json"]
            response = bridge._call(args)
            logged = response["state"] == "synced" and bool(self._result(response).get("logged_in", True))
        except Exception:
            logged = False
        self._login_cache = (time.monotonic(), logged)
        return logged

    def render(self, entity_type: str, entity_id: str, operation: str, payload: dict) -> dict | None:
        conn = self.db.connect()
        try:
            return archive_document(conn, entity_type, entity_id, operation, payload)
        finally:
            conn.close()

    def push(self, row) -> tuple[dict | None, dict]:
        payload = json.loads(row["payload_json"])
        document = self.render(row["entity_type"], row["entity_id"], row["operation"], payload)
        if document is None:
            return None, {"state": "synced", "result": {"skipped": "local_entity_missing"}}
        mapping = self.db.one("SELECT * FROM feishu_wiki_map WHERE entity_type=? AND entity_id=?", (row["entity_type"], row["entity_id"]))
        content_hash = hashlib.sha256(document["markdown"].encode()).hexdigest()
        if mapping and mapping["content_hash"] == content_hash:
            return document, {"state": "synced", "result": {"unchanged": True, "node_token": mapping["wiki_node_token"]}}
        space_id = load_config().get("feishu", {}).get("wiki_space_id", "")
        document.update({"entity_type": row["entity_type"], "entity_id": row["entity_id"], "operation": row["operation"], "space_id": space_id, "wiki_space_id": space_id, "local_hash": content_hash})
        if mapping:
            document["node_token"] = mapping["wiki_node_token"]
        response = self._native_upsert(document, mapping) if self.native_cli else self._bridge()._call(["wiki", "document", "upsert", "--json", json.dumps(document, ensure_ascii=False)])
        if response.get("state") != "synced":
            return document, response
        result = self._result(response)
        if result.get("skipped") == "deleted_before_initial_sync":
            return document, response
        token = self._token(result) or (mapping["wiki_node_token"] if mapping else "")
        if not token:
            return document, {"state": "failed", "message": "飞书 CLI 未返回 wiki_node_token"}
        self._record(row, document, result, token, content_hash)
        return document, response

    @staticmethod
    def _token(result: dict) -> str:
        data = result.get("data") if isinstance(result.get("data"), dict) else result
        return str(data.get("node_token") or data.get("wiki_node_token") or data.get("document_id") or data.get("obj_token") or "")

    def _record(self, row, document: dict, result: dict, token: str, content_hash: str) -> None:
        now = _now()
        revision = str(result.get("revision", result.get("revision_id", "1")) or "1")
        with self.db.transaction() as conn:
            conn.execute("""INSERT INTO feishu_wiki_map(entity_type,entity_id,wiki_space_id,wiki_node_token,content_hash,synced_at) VALUES (?,?,?,?,?,?)
                ON CONFLICT(entity_type,entity_id) DO UPDATE SET wiki_space_id=excluded.wiki_space_id,wiki_node_token=excluded.wiki_node_token,content_hash=excluded.content_hash,synced_at=excluded.synced_at""",
                (row["entity_type"], row["entity_id"], document["wiki_space_id"], token, content_hash, now))
            conn.execute("""INSERT INTO wiki_documents(id,entity_type,entity_id,node_token,title,markdown,remote_url,remote_revision,remote_updated_at,local_hash,sync_state,last_synced_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(entity_type,entity_id) DO UPDATE SET node_token=excluded.node_token,title=excluded.title,markdown=excluded.markdown,remote_revision=excluded.remote_revision,local_hash=excluded.local_hash,sync_state='synced',last_synced_at=excluded.last_synced_at""",
                (str(uuid.uuid4()), row["entity_type"], row["entity_id"], token, document["title"], document["markdown"], result.get("url"), revision, result.get("updated_at"), content_hash, "synced", now))

    def _category(self, space_id: str, title: str) -> str:
        response = self._bridge()._call(["wiki", "+node-list", "--space-id", space_id, "--as", "user", "--format", "json"])
        result = self._result(response)
        data = result.get("data") if isinstance(result.get("data"), dict) else result
        for item in data.get("items", data.get("nodes", [])):
            if item.get("title") == title:
                return str(item.get("node_token") or item.get("token"))
        created = self._bridge()._call(["wiki", "+node-create", "--space-id", space_id, "--title", title, "--as", "user", "--format", "json"])
        token = self._token(self._result(created))
        if not token:
            raise RuntimeError("无法建立飞书 Wiki 分类目录")
        return token

    def _native_upsert(self, document: dict, mapping) -> dict:
        if mapping:
            return self._bridge()._call(["docs", "+update", "--doc", mapping["wiki_node_token"], "--command", "overwrite", "--doc-format", "markdown", "--content", document["markdown"], "--as", "user", "--format", "json"])
        if document["operation"] == "delete":
            return {"state": "synced", "result": {"skipped": "deleted_before_initial_sync"}}
        parent = self._category(document["wiki_space_id"], document["category"])
        return self._bridge()._call(["docs", "+create", "--title", document["title"], "--doc-format", "markdown", "--content", document["markdown"], "--parent-token", parent, "--as", "user", "--format", "json"])

    def enqueue_all(self) -> int:
        entities = [("source", "SELECT id FROM sources WHERE deleted_at IS NULL"), ("cognitive_node", "SELECT id FROM cognitive_nodes WHERE deleted_at IS NULL"), ("decision", "SELECT id FROM decisions WHERE deleted_at IS NULL"), ("drill_session", "SELECT id FROM drill_sessions"), ("guoxue_reflection", "SELECT id FROM guoxue_reflections WHERE deleted_at IS NULL")]
        queued = 0
        with self.db.transaction() as conn:
            for entity_type, query in entities:
                for item in conn.execute(query).fetchall():
                    queued += self._enqueue(conn, entity_type, item["id"])
            for item in conn.execute("SELECT id FROM segments WHERE marked_by_human=1").fetchall():
                queued += self._enqueue(conn, "segment", item["id"], "human_mark")
        return queued

    @staticmethod
    def _enqueue(conn, entity_type: str, entity_id: str, operation: str = "upsert") -> int:
        if conn.execute("SELECT id FROM sync_outbox WHERE target='feishu_wiki' AND entity_type=? AND entity_id=? AND state IN ('pending','failed')", (entity_type, entity_id)).fetchone():
            return 0
        from .db import Database
        return int(Database.outbox_static(conn, entity_type, entity_id, operation, {}, target="feishu_wiki"))

    def sync(self, all: bool = False, background: bool = False) -> dict:
        if background and kill_switch_state(self.db).get("engaged"):
            log_event("feishu_sync_suspended", reason="kill_switch")
            return {"status": "suspended", "state": "suspended", "reason": "kill_switch", "queued": 0, "synced": 0, "failed": 0}
        queued = self.enqueue_all() if all else 0
        config = load_config()
        if background and str(config.get("feishu_auto_sync", "1")).lower() in {"0", "false", "off"}:
            return {"status": "disabled", "reason": "auto_sync_off", "queued": queued}
        if not config.get("feishu", {}).get("wiki_space_id"):
            return {"status": "disabled", "reason": "wiki_space_id_missing", "queued": queued}
        if not self.logged_in():
            return {"status": "deferred", "reason": "feishu_cli_not_logged_in", "queued": queued}
        return {"status": "completed", "queued": queued, **self._bridge().sync()}

    def status(self) -> dict:
        config = load_config()
        configured = bool(config.get("feishu", {}).get("wiki_space_id"))
        return {"configured": configured, "logged_in": self.logged_in() if configured else False, "recent": self.db.fetch("SELECT entity_type,entity_id,wiki_node_token,synced_at FROM feishu_wiki_map ORDER BY synced_at DESC LIMIT 10")}
