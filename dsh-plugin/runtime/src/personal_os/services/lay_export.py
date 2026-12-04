from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from pathlib import Path
from urllib.parse import urlencode

from ..db import Database, utcnow
from ..human_gate import assert_not_engaged, audit, require_human
from ..lay_bridge import LayBridge, LayBridgeError
from .base import DomainError

MAX_TITLE = 200
MAX_BODY = 50_000


class LayExportService:
    """One-way, human-approved Personal OS source → Lay knowledge candidate export."""

    def __init__(self, db: Database | None = None):
        self.db = db or Database()
        self._lock = threading.RLock()

    @staticmethod
    def _row(export_id: str) -> str:
        return str(uuid.UUID(export_id))

    def _receipt(self, row: dict) -> dict:
        allowed = (
            "export_id", "entity_type", "entity_id", "entity_revision", "target_type", "source_ref",
            "proposal_id", "expected_hash", "canonical_path", "state", "error_code", "error_detail",
            "created_at", "updated_at",
        )
        result = {key: row.get(key) for key in allowed}
        result["obsidian_url"] = None
        if row.get("state") == "exported" and row.get("canonical_path"):
            try:
                vault = Path(row["vault_path"]).resolve()
                target = (vault / row["canonical_path"]).resolve()
                target.relative_to(vault)
                if target.is_file():
                    result["obsidian_url"] = "obsidian://open?" + urlencode({"path": str(target)})
            except (OSError, ValueError):
                pass
        return result

    def get(self, export_id: str) -> dict:
        row = self.db.one("SELECT * FROM lay_exports WHERE export_id=?", (export_id,))
        if not row:
            raise DomainError("Lay 导出回执不存在")
        return self._receipt(row)

    def list_for_source(self, source_id: str) -> list[dict]:
        rows = self.db.fetch(
            "SELECT * FROM lay_exports WHERE entity_type='source' AND entity_id=? ORDER BY created_at DESC",
            (source_id,),
        )
        return [self._receipt(row) for row in rows]

    def _projection(self, source_id: str) -> dict:
        source = self.db.one(
            """SELECT s.*,p.raw_content,p.source_url AS payload_source_url,p.distillation_json,
                      p.processing_state,p.insight
               FROM sources s LEFT JOIN source_payloads p ON p.source_id=s.id
               WHERE s.id=? AND s.deleted_at IS NULL""",
            (source_id,),
        )
        if not source:
            raise DomainError("Personal OS 素材不存在或已删除")
        title = str(source["title"] or "").strip()
        original = str(source["raw_content"] or "").strip()
        if not title or not original:
            raise DomainError("素材标题与完整原文不能为空")
        if len(title) > MAX_TITLE:
            raise DomainError(f"素材标题超过 Lay 当前 {MAX_TITLE} 字符上限")
        segments = self.db.fetch(
            "SELECT * FROM current_segments WHERE source_id=? ORDER BY timecode,id", (source_id,),
        )
        human = [item for item in segments if item.get("marked_by_human")]
        ai = [item for item in segments if item.get("ai_highlight")]
        try:
            distillation = json.loads(source["distillation_json"]) if source.get("distillation_json") else None
        except (TypeError, ValueError):
            distillation = None
        source_url = str(source.get("payload_source_url") or source.get("source_url") or "").strip()
        lines = [
            f"领域：{source['domain']}",
            f"Personal OS 来源：{source_id}",
            "> 本文本由本人从 Personal OS 单向沉淀；AI 内容仅为参考，不是人工事实。",
        ]
        if source_url:
            lines.append(f"原始链接：{source_url}")
        if distillation:
            lines.append("## AI 参考 · 第一层：反常识核心洞察")
            for index, item in enumerate(distillation.get("insights", []), 1):
                lines.append(
                    f"### {index}. {item.get('statement', '')}\n\n"
                    f"因果机制：{item.get('mechanism', '')}\n\n关键数据：{item.get('key_data', '')}\n\n"
                    f"> 原文证据 `{item.get('anchor', '')}`：{item.get('evidence', '')}"
                )
            lines.append("## AI 参考 · 第二层：带锚点逻辑骨架")
            lines.extend(
                f"### `{item.get('anchor', '')}` {item.get('title', '')}\n{item.get('logic', '')}"
                for item in distillation.get("skeleton", [])
            )
        elif source.get("insight"):
            lines.extend(["## AI 参考 · 总体洞察", str(source["insight"])])
        if human:
            lines.append("## 人工标红")
            lines.extend(
                f"> {item['content']}" + (f"\n\n关键词：{item['keyword']}" if item.get("keyword") else "")
                for item in human
            )
        if ai:
            lines.append("## AI 提纯金句（仅参考）")
            lines.extend(
                f"> {item['content']}" + (f"\n\nAI 理由：{item['ai_highlight_reason']}" if item.get("ai_highlight_reason") else "")
                for item in ai
            )
        lines.extend(["## 完整原文", original])
        body = "\n\n".join(lines).strip()
        if len(body) > MAX_BODY:
            raise DomainError(f"导出正文为 {len(body)} 字符，超过 Lay 当前 {MAX_BODY} 字符上限；未截断、未暂存")
        projection = {
            "schema_version": 1, "source_id": source_id, "title": title, "body": body,
            "source_url": source_url, "distillation_json": source.get("distillation_json") or "",
            "human_segments": [{"id": item["id"], "content": item["content"], "keyword": item.get("keyword") or ""} for item in human],
            "ai_segments": [{"id": item["id"], "content": item["content"], "reason": item.get("ai_highlight_reason") or ""} for item in ai],
        }
        encoded = json.dumps(projection, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return {
            "source_id": source_id, "title": title, "body": body, "revision": "sha256:" + hashlib.sha256(encoded).hexdigest(),
            "privacy": "personal", "target_type": "knowledge", "processing_state": source.get("processing_state") or "missing",
        }

    def preview(self, source_id: str) -> dict:
        result = self._projection(source_id)
        result["exports"] = self.list_for_source(source_id)
        return result

    @staticmethod
    def _error_detail(exc: Exception) -> str:
        return " ".join(str(exc).replace("\x00", "").splitlines()).strip()[:400]

    def _mark_error(self, export_id: str, state: str, exc: LayBridgeError) -> None:
        self.db.execute(
            "UPDATE lay_exports SET state=?,error_code=?,error_detail=?,updated_at=? WHERE export_id=?",
            (state, exc.code, self._error_detail(exc), utcnow(), export_id),
        )

    def _bound_bridge(self, row: dict) -> LayBridge:
        return LayBridge(row["lay_root"], row["vault_path"])

    def _recover_without_id(self, row: dict) -> bool:
        matches = self._bound_bridge(row).find_proposals(
            source_ref=row["source_ref"], revision=row["entity_revision"],
        )
        if len(matches) > 1:
            exc = LayBridgeError("result_unknown", "找到多个同来源 Proposal，已停止；请人工核对")
            self._mark_error(row["export_id"], "needs_reconcile", exc)
            raise exc
        if not matches:
            return False
        match = matches[0]
        if match.get("status") == "approved" and match.get("canonical_path"):
            self.db.execute(
                """UPDATE lay_exports SET proposal_id=?,expected_hash=?,canonical_path=?,state='exported',
                   error_code=NULL,error_detail=NULL,updated_at=? WHERE export_id=?""",
                (match["proposal_id"], match["expected_hash"], match["canonical_path"], utcnow(), row["export_id"]),
            )
        else:
            self.db.execute(
                """UPDATE lay_exports SET proposal_id=?,expected_hash=?,state='staged',error_code=NULL,
                   error_detail=NULL,updated_at=? WHERE export_id=?""",
                (match["proposal_id"], match["expected_hash"], utcnow(), row["export_id"]),
            )
        return True

    def stage(self, source_id: str, expected_revision: str) -> dict:
        with self._lock:
            assert_not_engaged(self.db, "Lay Proposal 暂存")
            projection = self._projection(source_id)
            if projection["revision"] != expected_revision:
                raise DomainError("素材在预览后已变化，请重新生成 Lay 导出预览")
            row = self.db.one(
                """SELECT * FROM lay_exports WHERE entity_type='source' AND entity_id=?
                   AND entity_revision=? AND target_type='knowledge'""",
                (source_id, expected_revision),
            )
            if row and row["state"] in {"staged", "exported"}:
                return self._receipt(row)
            if row and row["state"] == "approving":
                raise LayBridgeError("result_unknown", "该 Proposal 可能正在批准，请先对账，不能重新暂存")
            if row and row["state"] in {"staging", "needs_reconcile"}:
                previous = row["state"]
                if self._recover_without_id(row):
                    return self.get(row["export_id"])
                if previous == "staging":
                    exc = LayBridgeError("result_unknown", "上次暂存结果未知且未找到 Proposal；请对账后由你明确重试")
                    self._mark_error(row["export_id"], "needs_reconcile", exc)
                    raise exc
                # A second explicit stage click after no matching Proposal is the human retry.
            bridge = LayBridge.from_config()
            if row is None:
                export_id = str(uuid.uuid4())
                source_ref = f"personal-os://source/{source_id}/exports/{export_id}"
                now = utcnow()
                try:
                    with self.db.transaction() as conn:
                        conn.execute(
                            """INSERT INTO lay_exports(export_id,entity_type,entity_id,entity_revision,target_type,
                               source_ref,lay_root,vault_path,state,created_at,updated_at)
                               VALUES (?,'source',?,?,'knowledge',?,?,?,'staging',?,?)""",
                            (export_id, source_id, expected_revision, source_ref, str(bridge.root), str(bridge.vault), now, now),
                        )
                except sqlite3.IntegrityError as exc:
                    raise DomainError("同一素材版本的导出正在处理中，请刷新回执") from exc
            else:
                export_id = row["export_id"]
                source_ref = row["source_ref"]
                if str(bridge.root) != row["lay_root"] or str(bridge.vault) != row["vault_path"]:
                    raise DomainError("Lay 连接设置已变化；请先对账旧回执，再创建新素材版本的导出")
                self.db.execute(
                    """UPDATE lay_exports SET state='staging',error_code=NULL,error_detail=NULL,updated_at=?
                       WHERE export_id=?""",
                    (utcnow(), export_id),
                )
            try:
                staged = bridge.stage_capture(
                    title=projection["title"], body=projection["body"],
                    source_ref=source_ref, revision=expected_revision,
                )
            except LayBridgeError as exc:
                state = "failed" if exc.code in {"rejected", "disabled", "not_configured", "invalid_installation"} else "needs_reconcile"
                self._mark_error(export_id, state, exc)
                raise
            self.db.execute(
                """UPDATE lay_exports SET proposal_id=?,expected_hash=?,state='staged',error_code=NULL,
                   error_detail=NULL,updated_at=? WHERE export_id=?""",
                (staged["proposal_id"], staged["expected_hash"], utcnow(), export_id),
            )
            return self.get(export_id)

    def approve(self, export_id: str, expected_hash: str, human_token: str = "") -> dict:
        with self._lock:
            actor = require_human(human_token, "批准 Personal OS 素材写入 Lay Canonical")
            assert_not_engaged(self.db, "Lay Canonical 批准")
            row = self.db.one("SELECT * FROM lay_exports WHERE export_id=?", (export_id,))
            if not row:
                raise DomainError("Lay 导出回执不存在")
            if row["state"] == "exported":
                return self._receipt(row)
            if row["state"] != "staged" or not row.get("proposal_id") or not row.get("expected_hash"):
                raise DomainError("当前导出不在可批准的 staged 状态；请先对账")
            if row["expected_hash"] != expected_hash:
                raise DomainError("界面中的 Proposal 哈希已过期，请重新打开导出回执")
            projection = self._projection(row["entity_id"])
            if projection["revision"] != row["entity_revision"]:
                raise DomainError("素材在 Proposal 暂存后已变化，不能批准旧版本")
            with self.db.transaction() as conn:
                claimed = conn.execute(
                    "UPDATE lay_exports SET state='approving',updated_at=? WHERE export_id=? AND state='staged'",
                    (utcnow(), export_id),
                )
                if claimed.rowcount != 1:
                    raise DomainError("另一个批准操作正在处理中")
            try:
                approved = self._bound_bridge(row).approve_proposal(row["proposal_id"], expected_hash)
            except LayBridgeError as exc:
                self._mark_error(export_id, "needs_reconcile", LayBridgeError(
                    "result_unknown", f"批准结果需要先对账（{exc.code}）：{self._error_detail(exc)}",
                ))
                raise
            with self.db.transaction() as conn:
                conn.execute(
                    """UPDATE lay_exports SET canonical_path=?,state='exported',error_code=NULL,error_detail=NULL,
                       updated_at=? WHERE export_id=?""",
                    (approved["path"], utcnow(), export_id),
                )
                audit(conn, "lay_export_approve", "lay_export", export_id, actor, {
                    "source_id": row["entity_id"], "proposal_id": row["proposal_id"], "revision": row["entity_revision"],
                })
            return self.get(export_id)

    def reconcile(self, export_id: str) -> dict:
        with self._lock:
            assert_not_engaged(self.db, "Lay 导出对账")
            row = self.db.one("SELECT * FROM lay_exports WHERE export_id=?", (export_id,))
            if not row:
                raise DomainError("Lay 导出回执不存在")
            if row["state"] == "exported":
                return self._receipt(row)
            try:
                if not row.get("proposal_id"):
                    if not self._recover_without_id(row):
                        exc = LayBridgeError("result_unknown", "未找到匹配的 Lay Proposal；可由你明确重新暂存")
                        self._mark_error(export_id, "needs_reconcile", exc)
                        raise exc
                    return self.get(export_id)
                proposal = self._bound_bridge(row).show_proposal(row["proposal_id"])
            except LayBridgeError as exc:
                self._mark_error(export_id, "needs_reconcile", exc)
                raise
            if proposal.get("status") == "approved" and proposal.get("canonical_path"):
                self.db.execute(
                    """UPDATE lay_exports SET canonical_path=?,state='exported',error_code=NULL,error_detail=NULL,
                       updated_at=? WHERE export_id=?""",
                    (proposal["canonical_path"], utcnow(), export_id),
                )
            elif proposal.get("status") == "staged":
                self.db.execute(
                    """UPDATE lay_exports SET expected_hash=?,state='staged',error_code=NULL,error_detail=NULL,
                       updated_at=? WHERE export_id=?""",
                    (proposal.get("expected_hash") or row["expected_hash"], utcnow(), export_id),
                )
            elif proposal.get("status") == "withdrawn":
                exc = LayBridgeError("rejected", "Lay Proposal 已撤回，不能批准")
                self._mark_error(export_id, "failed", exc)
            else:
                exc = LayBridgeError("result_unknown", "Lay Proposal 状态不完整，保持待对账")
                self._mark_error(export_id, "needs_reconcile", exc)
                raise exc
            return self.get(export_id)
