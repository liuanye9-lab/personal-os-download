from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
import uuid
from pathlib import Path
from typing import Any

from ..config import home
from ..db import Database, utcnow
from ..human_gate import audit, require_human
from .base import DomainError

_SECRET = re.compile(
    r"(?i)(bearer\s+\S+|sk-[a-z0-9_-]{8,}|cli_[a-z0-9_-]{8,}|xox[baprs]-\S+|"
    r"(?:password|passwd|api[_-]?key|secret|authorization)\s*[:=]\s*\S+)"
)
_PRIVATE_FIELD = re.compile(r"(?i)(trust_ledger|counterparty_alias|client_alias|promise_kept)")
_EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
_PHONE = re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _substantive(text: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKC", text)
                   if not char.isspace() and unicodedata.category(char)[0] not in {"P", "Z", "C"})


def _safe_text(value: Any, limit: int = 100_000) -> str:
    text = str(value or "").strip()
    if not text or len(text) > limit or "\x00" in text:
        raise DomainError("数据资产文本为空、含控制符或超过长度上限")
    return text


class DatasetVault:
    """Append-only human evidence. Export is a filtered view, never a mutation of anchors."""

    def __init__(self, db: Database):
        self.db = db

    def archive(self) -> dict[str, int]:
        counts = {"edit_diff": 0, "human_axiom": 0, "project_review": 0}
        with self.db.transaction() as conn:
            signals = conn.execute(
                """SELECT s.* FROM implicit_signals s
                   LEFT JOIN dataset_assets a ON a.source_kind='edit_diff' AND a.source_id=s.id
                   WHERE s.kind='edit_diff' AND a.id IS NULL ORDER BY s.created_at,s.id"""
            ).fetchall()
            for row in signals:
                payload = json.loads(row["payload_json"])
                rejected = _safe_text(payload.get("rejected"))
                chosen = _safe_text(payload.get("chosen"))
                if _substantive(rejected) == _substantive(chosen):
                    continue
                counts["edit_diff"] += self._insert(
                    conn, "edit_diff", row["id"], row["trace_id"],
                    str(payload.get("prompt") or "请根据人工编辑偏好输出最终版本"),
                    rejected, chosen, bool(row["is_private"]), 1.0,
                    {"object_type": row["object_type"], "object_id": row["object_id"]}, row["created_at"],
                )
            axioms = conn.execute(
                """SELECT n.*,h.id AS action_id,h.acted_at FROM cognitive_nodes n
                   JOIN human_actions h ON h.entity_type='cognitive_node' AND h.entity_id=n.id
                   LEFT JOIN dataset_assets a ON a.source_kind='human_axiom' AND a.source_id=h.id
                   WHERE h.action='create_cognitive_node' AND h.actor='human_token' AND a.id IS NULL"""
            ).fetchall()
            for row in axioms:
                chosen = _safe_text(row["axiom"])
                private = bool(row["project_asset_id"]) if "project_asset_id" in row.keys() else False
                counts["human_axiom"] += self._insert(
                    conn, "human_axiom", row["action_id"], None,
                    f"请准确保留这条人工确认公理：{row['label']}", None, chosen, private, 1.0,
                    {"node_id": row["id"], "human_edit_ratio": row["human_edit_ratio"]}, row["acted_at"],
                )
            projects = conn.execute(
                """SELECT p.*,h.id AS action_id,h.acted_at FROM project_assets p
                   JOIN human_actions h ON h.entity_type='project_asset' AND h.entity_id=p.id
                   LEFT JOIN dataset_assets a ON a.source_kind='project_review' AND a.source_id=h.id
                   WHERE h.action='project_asset_commit' AND h.actor='human_token' AND a.id IS NULL"""
            ).fetchall()
            for row in projects:
                counts["project_review"] += self._insert(
                    conn, "project_review", row["action_id"], None,
                    "请根据项目 5 问复盘总结可迁移经验", None, _safe_text(row["transferable_knowhow"]),
                    True, 1.0, {"project_asset_id": row["id"]}, row["acted_at"],
                )
        return {**counts, "archived": sum(counts.values())}

    @staticmethod
    def _insert(conn, kind: str, source_id: str, trace_id: str | None, prompt: str,
                rejected: str | None, chosen: str, private: bool, confidence: float,
                metadata: dict, created_at: str) -> int:
        cursor = conn.execute(
            """INSERT OR IGNORE INTO dataset_assets(id,source_kind,source_id,source_trace_id,prompt,rejected,
               chosen,is_private,confidence,metadata_json,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (str(uuid.uuid4()), kind, source_id, trace_id, prompt[:100_000], rejected, chosen,
             int(private), confidence, json.dumps(metadata, ensure_ascii=False), created_at or utcnow()),
        )
        return max(0, cursor.rowcount)

    def summary(self) -> dict[str, Any]:
        rows = self.db.fetch(
            "SELECT source_kind,is_private,COUNT(*) AS count FROM dataset_assets GROUP BY source_kind,is_private"
        )
        return {"total": sum(row["count"] for row in rows), "breakdown": rows,
                "exports": self.db.fetch("SELECT id,format,row_count,filtered_count,sha256,path,created_at FROM dataset_exports ORDER BY created_at DESC LIMIT 10"),
                "policy": "append_only_human_anchors"}

    def export_jsonl(self, fmt: str, human_token: str | None) -> dict[str, Any]:
        if fmt not in {"sft", "dpo"}:
            raise DomainError("导出格式仅支持 sft 或 dpo")
        actor = require_human(human_token, "导出脱敏人类数据资产 JSONL")
        rows = self.db.fetch(
            "SELECT * FROM dataset_assets WHERE is_private=0 AND source_kind IN ('edit_diff','human_axiom') ORDER BY created_at,id"
        )
        records, filtered = [], 0
        for row in rows:
            record = self._record(row, fmt)
            if record is None:
                filtered += 1
            else:
                records.append(record)
        payload = "".join(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n" for record in records)
        export_id = str(uuid.uuid4())
        directory = home() / "dataset-exports"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
        path = directory / f"{export_id}.{fmt}.jsonl"
        with path.open("x", encoding="utf-8") as handle:
            handle.write(payload)
        os.chmod(path, 0o600)
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO dataset_exports(id,format,row_count,filtered_count,sha256,path,actor,created_at) VALUES (?,?,?,?,?,?,?,?)",
                (export_id, fmt, len(records), filtered, digest, str(path), actor["actor"], utcnow()),
            )
            audit(conn, "dataset_export", "dataset", export_id, actor,
                  {"format": fmt, "row_count": len(records), "filtered_count": filtered, "sha256": digest})
        return {"id": export_id, "format": fmt, "row_count": len(records), "filtered_count": filtered,
                "sha256": digest, "path": str(path), "private_excluded": True}

    @staticmethod
    def _record(row: dict, fmt: str) -> dict | None:
        texts = [row["prompt"], row["chosen"]] + ([row["rejected"]] if row["rejected"] else [])
        if any(_PRIVATE_FIELD.search(text) for text in texts):
            return None
        # Fail closed on credentials: private rows are already excluded; suspicious public rows are not exported.
        if any(_SECRET.search(text) for text in texts):
            return None
        clean = [_EMAIL.sub("[redacted-email]", _PHONE.sub("[redacted-phone]", text)) for text in texts]
        prompt, chosen = clean[0], clean[1]
        if fmt == "dpo":
            if len(clean) < 3 or _substantive(clean[2]) == _substantive(chosen):
                return None
            return {"prompt": prompt, "chosen": chosen, "rejected": clean[2]}
        return {"messages": [
            {"role": "system", "content": "只依据人工确认的资产回答，不编造事实或凭证。"},
            {"role": "user", "content": prompt}, {"role": "assistant", "content": chosen},
        ]}
