from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import subprocess
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import load_config
from .db import Database, utcnow
from .feishu_wiki import FeishuWikiSync
from .human_gate import HumanGateError, audit, verify_human_token
from .observability import log_event
from .services import DomainError, PersonalOS
from .sync_lease import feishu_sync_lease
from .rsi import RsiRunner


BUTTONS = {
    "knowhow": [("confirm", "确认入库并同步多维表格"), ("desktop", "留待桌面深挖"), ("ignore", "忽略")],
    "decision": [("verify", "✓ 验证有效"), ("falsify", "× 标记证伪入止损库"), ("defer", "延期 15 天")],
    "circuit": [("takeover", "人工接管"), ("exempt", "豁免并放行"), ("abort", "中止任务")],
    "rsi": [("promote", "转正生效"), ("archive", "保留在多分支档案"), ("reject", "拒绝")],
}
CARD_NONCE_TTL = timedelta(days=7)


class FeishuBridge:
    def __init__(self, db: Database | None = None):
        self.db = db or Database()
        self.os = PersonalOS(self.db)

    @property
    def executable(self) -> str | None:
        configured = os.environ.get("POS_FEISHU_CLI") or load_config().get("feishu_cli")
        return shutil.which(configured) if configured else None

    def _call(self, args: list[str]) -> dict:
        if not self.executable:
            return {"state": "not_configured", "message": "未配置飞书 CLI；本地数据已保留，未宣称云端成功"}
        result = subprocess.run([self.executable, *args], text=True, capture_output=True, check=False)
        if result.returncode:
            log_event("feishu_cli_failed", command=" ".join(args[:2]), returncode=result.returncode, error=result.stderr.strip()[:800])
            return {"state": "failed", "message": result.stderr.strip()}
        try:
            return {"state": "synced", "result": json.loads(result.stdout)}
        except json.JSONDecodeError:
            return {"state": "synced", "result": result.stdout.strip()}

    def card(self, card_type: str, entity_id: str) -> dict:
        if card_type not in BUTTONS:
            raise DomainError("未知卡片类型")
        entity = self._entity(card_type, entity_id)
        elements = [{"tag": "markdown", "content": self._card_text(card_type, entity)}]
        actions = []
        expires = (datetime.now(timezone.utc) + CARD_NONCE_TTL).isoformat()
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM card_action_nonces WHERE expires_at < ?", (utcnow(),))
            for action, label in BUTTONS[card_type]:
                # Server-issued, single-use, expiring button token. process_action only accepts these.
                action_id = f"{card_type}:{entity_id}:{action}:{uuid.uuid4().hex}"
                conn.execute("INSERT INTO card_action_nonces(action_id,card_type,entity_id,action,expires_at) VALUES (?,?,?,?,?)", (action_id, card_type, entity_id, action, expires))
                actions.append({
                    "tag": "button", "text": {"tag": "plain_text", "content": label}, "type": "primary" if action in ("confirm", "verify", "promote") else "default",
                    "value": {"action_id": action_id, "entity_id": entity_id, "card_type": card_type, "action": action},
                })
        elements.append({"tag": "action", "actions": actions})
        titles = {"knowhow": "认知增量确认", "decision": "30 天决策回访校准", "circuit": "铁面 2 次熔断审批", "rsi": "每周 RSI 进化转正"}
        return {"schema": "2.0", "config": {"update_multi": True}, "header": {"title": {"tag": "plain_text", "content": titles[card_type]}}, "body": {"elements": elements}}

    def daily_card(self, day: str) -> dict:
        row = self.db.one("SELECT day,classic,quote,bridge,reason FROM guoxue_daily WHERE day=?", (day,))
        if not row:
            raise DomainError("今日国学定锚不存在，请先生成当天定锚")
        text = f"**《{row['classic']}》**\n\n> {row['quote']}\n\n{row['bridge']}\n\n定锚理由：{row['reason']}"
        return {"schema": "2.0", "config": {"update_multi": True},
                "header": {"title": {"tag": "plain_text", "content": f"每日国学 · {day}"}},
                "body": {"elements": [{"tag": "markdown", "content": text},
                                      {"tag": "note", "elements": [{"tag": "plain_text", "content": "回到 Personal OS 写下你的真实经历与思考"}]}]}}

    def push_daily(self, day: str, receive_id: str = "") -> dict:
        card = self.daily_card(day)
        target = receive_id or os.environ.get("POS_FEISHU_RECEIVE_ID", "") or str(load_config().get("feishu", {}).get("receive_id") or "")
        if not target:
            return {"state": "not_configured", "message": "缺少 receive_id / POS_FEISHU_RECEIVE_ID", "card": card}
        result = self._call(["im", "message", "create", "--receive-id", target, "--msg-type", "interactive", "--content", json.dumps(card, ensure_ascii=False)])
        result["card"] = card
        return result

    def _entity(self, card_type: str, entity_id: str) -> dict:
        table = {"knowhow": "cognitive_nodes", "decision": "decisions", "circuit": "agent_tasks", "rsi": "rsi_experiments"}[card_type]
        entity = self.db.one(f"SELECT * FROM {table} WHERE id=?", (entity_id,))
        if not entity:
            raise DomainError("卡片实体不存在")
        return entity

    @staticmethod
    def _card_text(card_type: str, entity: dict) -> str:
        if card_type == "knowhow":
            return f"**{entity['label']}**\n{entity['axiom']}\n\n失效边界：{entity.get('failure_boundary') or '待补全'}"
        if card_type == "decision":
            return f"**{entity['question']}**\n当年预期：{entity.get('premortem') or '未填写'}\n预测把握度：{entity['confidence']}%\n拍板：{entity['conclusion']}"
        if card_type == "circuit":
            return f"连续阻断：{entity['review_strikes']} 次\n\nDiff 摘要：\n{entity.get('diff_snapshot') or '无'}"
        return f"历史候选：{entity['candidate_version']}\n连通性与红线回归报告（未评估 Skill 效果）：{entity['report_path']}"

    def push_card(self, card_type: str, entity_id: str, receive_id: str = "") -> dict:
        card = self.card(card_type, entity_id)
        target = receive_id or os.environ.get("POS_FEISHU_RECEIVE_ID", "") or str(load_config().get("feishu", {}).get("receive_id") or "")
        if not target:
            return {"state": "not_configured", "message": "缺少 receive_id / POS_FEISHU_RECEIVE_ID", "card": card}
        result = self._call(["im", "message", "create", "--receive-id", target, "--msg-type", "interactive", "--content", json.dumps(card, ensure_ascii=False)])
        result["card"] = card
        return result

    @staticmethod
    def _verification_secret() -> str:
        return os.environ.get("FEISHU_VERIFICATION_TOKEN", "") or str(load_config().get("feishu", {}).get("verification_token", ""))

    @staticmethod
    def _require_card_operator(operator_open_id: str) -> None:
        saved = load_config().get("feishu", {})
        allowed = (os.environ.get("POS_FEISHU_OPERATOR_OPEN_ID") or os.environ.get("POS_FEISHU_RECEIVE_ID")
                   or str(saved.get("receive_id") or "")).strip()
        if not allowed.startswith("ou_") or not hmac.compare_digest(allowed.encode(), operator_open_id.encode()):
            raise HumanGateError("飞书卡片操作者未获得本人授权，请在工作台确认")

    def sign_action(self, action_id: str, entity_id: str, card_type: str, action: str, operator_open_id: str) -> str:
        """Sign a card action for the authorized operator reported by the Feishu WS channel."""
        self._require_card_operator(operator_open_id)
        secret = self._verification_secret()
        if not secret:
            raise HumanGateError("未配置 FEISHU_VERIFICATION_TOKEN，拒绝执行卡片动作")
        payload = f"{action_id}|{entity_id}|{card_type}|{action}|{operator_open_id}".encode()
        return hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()

    def _verify_feishu_signature(self, signature: str, action_id: str, entity_id: str, card_type: str, action: str, operator_open_id: str) -> str:
        if not signature:
            log_event("feishu_signature_rejected", reason="missing_token_or_signature", action_id=action_id)
            raise HumanGateError("卡片回调缺少人工令牌，且未配置飞书 verification_token 验签")
        digest = self.sign_action(action_id, entity_id, card_type, action, operator_open_id)
        if not hmac.compare_digest(digest, signature):
            log_event("feishu_signature_rejected", reason="digest_mismatch", action_id=action_id)
            raise HumanGateError("飞书回调验签失败")
        log_event("feishu_signature_verified", action_id=action_id, card_type=card_type, action=action)
        return "feishu_callback"

    @staticmethod
    def _updated_card(card_type: str, entity_id: str, action_id: str, action: str) -> dict:
        expected = dict(BUTTONS[card_type])
        buttons = [{"tag": "button", "text": {"tag": "plain_text", "content": label}, "type": "default", "disabled": True,
                    "value": {"action_id": action_id, "entity_id": entity_id, "card_type": card_type, "action": name}} for name, label in BUTTONS[card_type]]
        return {"schema": "2.0", "config": {"update_multi": True}, "body": {"elements": [
            {"tag": "markdown", "content": f"已由你拍板：**{expected[action]}**（按钮已置灰）"},
            {"tag": "action", "actions": buttons},
        ]}}

    def process_action(self, action_id: str, entity_id: str, card_type: str, action: str, message_id: str = "", human_token: str = "",
                       feishu_signature: str = "", operator_open_id: str = "") -> dict:
        actor = "human_token" if verify_human_token(human_token) else self._verify_feishu_signature(
            feishu_signature, action_id, entity_id, card_type, action, operator_open_id,
        )
        existing = self.db.one("SELECT * FROM card_actions WHERE action_id=?", (action_id,))
        if existing:
            if (existing["card_type"], existing["entity_id"], existing["action"]) != (card_type, entity_id, action):
                raise HumanGateError("重复卡片请求与原裁决不一致")
            return {"idempotent": True, "action_id": action_id, "result": dict(existing),
                    "card_update": self._updated_card(existing["card_type"], existing["entity_id"], action_id, existing["action"])}
        # 1) The action_id must be a button token this server issued for exactly this entity/action, unused and unexpired.
        nonce = self.db.one("SELECT * FROM card_action_nonces WHERE action_id=?", (action_id,))
        now = datetime.now(timezone.utc)
        if not nonce or nonce["used_at"] or (nonce["card_type"], nonce["entity_id"], nonce["action"]) != (card_type, entity_id, action) or datetime.fromisoformat(nonce["expires_at"]) < now:
            raise HumanGateError("卡片动作无效：action_id 不是本服务签发的按钮令牌，或已过期/已使用")
        expected = dict(BUTTONS[card_type])
        if action not in expected:
            raise DomainError("按钮动作与卡片类型不匹配")
        if card_type == "decision":
            # A Feishu-signed click is the human acting from their phone; the bridge vouches with the local token.
            token = human_token if actor == "human_token" else self.os.human_token()
            self.os.review_decision(entity_id, action, human_token=token)
        elif card_type == "circuit":
            status = {"takeover": "in_review", "exempt": "passed", "abort": "blocked_circuit"}[action]
            self.db.execute("UPDATE agent_tasks SET status=? WHERE id=?", (status, entity_id))
        elif card_type == "rsi":
            if action == "promote":
                token = human_token if actor == "human_token" else self.os.human_token()
                RsiRunner(self.db).promote(entity_id, human_token=token)
            elif action == "reject":
                self.db.execute("UPDATE rsi_experiments SET status='rejected' WHERE id=?", (entity_id,))
        with self.db.transaction() as conn:
            conn.execute("UPDATE card_action_nonces SET used_at=? WHERE action_id=?", (utcnow(), action_id))
            conn.execute("INSERT INTO card_actions(action_id,entity_id,card_type,action,actor,message_id) VALUES (?,?,?,?,?,?)", (action_id, entity_id, card_type, action, actor, message_id))
            meta = {"operator_open_id": operator_open_id} if actor == "feishu_callback" else None
            audit(conn, f"card_{card_type}_{action}", card_type, entity_id, {"actor": actor, "at": now.isoformat()}, meta)
            self.db.outbox(conn, "card", message_id or action_id, "update", {"message_id": message_id, "text": f"已由你于 {now.strftime('%H:%M')} 拍板：{expected[action]}", "buttons_disabled": True})
        updated_card = self._updated_card(card_type, entity_id, action_id, action)
        remote = self._call(["im", "message", "patch", "--message-id", message_id, "--content", json.dumps(updated_card, ensure_ascii=False)]) if message_id else {"state": "local_only"}
        return {"idempotent": False, "action": action, "actor": actor, "local": "recorded", "card_update": updated_card, "remote": remote}

    def _record_sync_failure(self, row: dict, error: str) -> str:
        """Persist one real failed attempt with bounded exponential backoff."""
        config = load_config()
        max_attempts = max(1, int(config.get("outbox_max_attempts", 5)))
        base_seconds = max(1, int(config.get("outbox_retry_base_seconds", 60)))
        retries = int(row.get("retry_count") or 0) + 1
        now = datetime.now(timezone.utc)
        if retries >= max_attempts:
            state = "dead_letter"
            next_retry = None
            dead_lettered_at = now.isoformat()
        else:
            state = "pending"
            delay = min(3600, base_seconds * (2 ** min(retries - 1, 10)))
            next_retry = (now + timedelta(seconds=delay)).isoformat()
            dead_lettered_at = None
        self.db.execute(
            "UPDATE sync_outbox SET state=?,retry_count=?,next_retry_at=?,dead_lettered_at=?,last_error=? WHERE id=?",
            (state, retries, next_retry, dead_lettered_at, error[:1600] or "飞书同步失败", row["id"]),
        )
        log_event("outbox_retry_scheduled" if state == "pending" else "outbox_dead_letter", outbox_id=row["id"], entity_type=row["entity_type"], entity_id=row["entity_id"], retry_count=retries, next_retry_at=next_retry, error=error[:800])
        return state

    def sync(self) -> dict:
        with feishu_sync_lease() as acquired:
            if not acquired:
                return {"state": "busy", "status": "deferred", "message": "另一个飞书同步正在执行；本轮未读取或外发 Outbox", "synced": 0, "failed": 0}
            return self._sync_with_lease()

    def _sync_with_lease(self) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        rows = self.db.fetch(
            "SELECT * FROM sync_outbox WHERE state IN ('pending','failed') AND (next_retry_at IS NULL OR next_retry_at<=?) ORDER BY created_at",
            (now,),
        )
        outstanding = self.db.one("SELECT COUNT(*) count FROM sync_outbox WHERE state IN ('pending','failed')")["count"]
        dead_letter = self.db.one("SELECT COUNT(*) count FROM sync_outbox WHERE state='dead_letter'")["count"]
        if not self.executable:
            return {"state": "not_configured", "pending": outstanding, "synced": 0, "failed": 0, "deferred": 0, "dead_letter": dead_letter, "bitable": {"synced": 0}, "wiki": {"pushed": 0, "pulled": 0}}
        synced = failed = deferred = bitable_synced = 0
        wiki_pushed = 0
        wiki_sync = FeishuWikiSync(self.db, self)
        for row in rows:
            if row["entity_type"] == "decision_card":
                pushed = self.push_card("decision", row["entity_id"])
                if pushed["state"] == "not_configured":
                    deferred += 1
                    continue
                success = pushed["state"] == "synced"
                bitable = {"state": "not_applicable"}
            elif row.get("target") == "feishu_wiki" and row["entity_type"] in ("drill_session", "guoxue_reflection"):
                bitable = {"state": "not_applicable"}
                pushed = {"state": "not_applicable"}
                success = True
            else:
                bitable = self._call(["bitable", "record", "upsert", "--json", row["payload_json"]])
                pushed = {"state": "not_applicable"}
                success = bitable["state"] == "synced"
            if row.get("target") == "feishu_wiki":
                try:
                    document, wiki = wiki_sync.push(row)
                except Exception as exc:
                    document, wiki = None, {"state": "failed", "message": f"{type(exc).__name__}: {exc}"}
            else:
                document = self._wiki_document(row)
                wiki = self._call(["wiki", "document", "upsert", "--json", json.dumps(document, ensure_ascii=False)]) if document else {"state": "not_applicable"}
            success = success and wiki["state"] in ("synced", "not_applicable")
            if success:
                synced_at = datetime.now(timezone.utc).isoformat()
                self.db.execute("UPDATE sync_outbox SET state='synced',synced_at=?,last_error=NULL,next_retry_at=NULL,dead_lettered_at=NULL WHERE id=?", (synced_at, row["id"]))
                if document:
                    if row.get("target") != "feishu_wiki":
                        self._record_wiki(document, wiki, synced_at)
                    wiki_pushed += 1
                synced += 1
                if bitable["state"] == "synced":
                    bitable_synced += 1
                log_event("outbox_synced", outbox_id=row["id"], entity_type=row["entity_type"], entity_id=row["entity_id"], retry_count=row.get("retry_count") or 0)
            else:
                errors = [item.get("message", "未知错误") for item in (bitable, wiki, pushed) if item.get("state") == "failed"]
                self._record_sync_failure(row, "; ".join(errors) or "飞书同步未完成")
                failed += 1
        pulled = {"state": "not_applicable", "pulled": 0} if wiki_sync.native_cli else self._pull_wiki()
        counts = self.db.one("SELECT SUM(CASE WHEN state IN ('pending','failed') THEN 1 ELSE 0 END) pending,SUM(CASE WHEN state='dead_letter' THEN 1 ELSE 0 END) dead_letter,SUM(CASE WHEN state='pending' AND next_retry_at IS NOT NULL THEN 1 ELSE 0 END) retrying FROM sync_outbox")
        result = {
            "state": "partial" if failed or pulled["state"] == "failed" else "completed",
            "pending": counts["pending"] or 0,
            "retrying": counts["retrying"] or 0,
            "dead_letter": counts["dead_letter"] or 0,
            "synced": synced,
            "failed": failed,
            "deferred": deferred,
            "bitable": {"synced": bitable_synced},
            "wiki": {"pushed": wiki_pushed, **pulled},
        }
        log_event("feishu_sync_finished", state=result["state"], synced=synced, failed=failed, deferred=deferred, pending=result["pending"], dead_letter=result["dead_letter"])
        return result

    def _wiki_document(self, row: dict) -> dict | None:
        entity_type, entity_id = row["entity_type"], row["entity_id"]
        if entity_type == "source":
            entity = self.db.one("SELECT * FROM sources WHERE id=?", (entity_id,))
            if not entity:
                return None
            segments = self.db.fetch("SELECT * FROM current_segments WHERE source_id=? ORDER BY timecode", (entity_id,))
            body = "\n\n".join(f"`{s['timecode']}` {s['content']}" + (f"\n\n> 人工标红：{s['keyword']}" if s["marked_by_human"] else "") for s in segments)
            title, markdown = entity["title"], f"# {entity['title']}\n\n领域：{entity['domain']}\n\n{body}"
        elif entity_type == "cognitive_node":
            entity = self.db.one("SELECT * FROM cognitive_nodes WHERE id=?", (entity_id,))
            if not entity:
                return None
            title = entity["label"]
            markdown = f"# {entity['label']}\n\n{entity['axiom']}\n\n## 失效边界\n\n{entity['failure_boundary'] or '待补全'}\n\n状态：{'已撤回' if entity['revoked'] else '有效'}"
        elif entity_type == "decision":
            entity = self.os.get_decision(entity_id)
            title = entity["question"]
            evidence = "\n".join(f"- {item['evidence_type']}：{item['summary']}" for item in entity["evidences"])
            markdown = f"# {entity['question']}\n\n拍板：{entity['conclusion']}\n\n把握度：{entity['confidence']}%\n\n事前验尸：{entity['premortem'] or '未填写'}\n\n## 事实锚点\n\n{evidence}"
        else:
            return None
        config = load_config().get("feishu", {})
        return {
            "entity_type": entity_type,
            "entity_id": entity_id,
            "operation": row["operation"],
            "space_id": config.get("wiki_space_id", ""),
            "title": title,
            "markdown": markdown,
            "local_hash": hashlib.sha256(markdown.encode()).hexdigest(),
        }

    def _record_wiki(self, document: dict, result: dict, synced_at: str) -> None:
        remote = result.get("result") if isinstance(result.get("result"), dict) else {}
        remote_doc = remote.get("document", remote)
        self.db.execute(
            """INSERT INTO wiki_documents(id,entity_type,entity_id,node_token,title,markdown,remote_url,remote_revision,remote_updated_at,local_hash,sync_state,last_synced_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(entity_type,entity_id) DO UPDATE SET node_token=excluded.node_token,title=excluded.title,markdown=excluded.markdown,remote_url=excluded.remote_url,remote_revision=excluded.remote_revision,remote_updated_at=excluded.remote_updated_at,local_hash=excluded.local_hash,sync_state='synced',last_synced_at=excluded.last_synced_at""",
            (str(uuid.uuid4()), document["entity_type"], document["entity_id"], remote_doc.get("node_token"), document["title"], document["markdown"], remote_doc.get("url"), str(remote_doc.get("revision", "")), remote_doc.get("updated_at"), document["local_hash"], "synced", synced_at),
        )

    def _pull_wiki(self) -> dict:
        cursor = self.db.one("SELECT MAX(last_synced_at) value FROM wiki_documents")["value"] or ""
        config = load_config().get("feishu", {})
        result = self._call(["wiki", "document", "pull", "--json", json.dumps({"space_id": config.get("wiki_space_id", ""), "since": cursor})])
        if result["state"] != "synced":
            return {"state": "failed", "pulled": 0, "message": result.get("message", "Wiki 拉取失败")}
        payload = result.get("result")
        documents = payload.get("documents", []) if isinstance(payload, dict) else payload if isinstance(payload, list) else []
        pulled = 0
        for document in documents:
            token = str(document.get("node_token", "")).strip()
            if not token:
                continue
            markdown = str(document.get("markdown", document.get("content", "")))
            entity_type = str(document.get("entity_type", "wiki_remote"))
            entity_id = str(document.get("entity_id", token))
            now = datetime.now(timezone.utc).isoformat()
            # Remote edits are indexed for review; they never overwrite Human-Only approved axioms automatically.
            self.db.execute(
                """INSERT INTO wiki_documents(id,entity_type,entity_id,node_token,title,markdown,remote_url,remote_revision,remote_updated_at,local_hash,sync_state,last_synced_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(entity_type,entity_id) DO UPDATE SET node_token=excluded.node_token,title=excluded.title,markdown=excluded.markdown,remote_url=excluded.remote_url,remote_revision=excluded.remote_revision,remote_updated_at=excluded.remote_updated_at,local_hash=excluded.local_hash,sync_state='remote_updated',last_synced_at=excluded.last_synced_at""",
                (str(uuid.uuid4()), entity_type, entity_id, token, str(document.get("title", "飞书 Wiki 文档")), markdown, document.get("url"), str(document.get("revision", "")), document.get("updated_at"), hashlib.sha256(markdown.encode()).hexdigest(), "remote_updated", now),
            )
            safe_name = "remote-" + hashlib.sha256(token.encode()).hexdigest()[:20]
            self.os.store.write("wiki", safe_name, document, markdown)
            pulled += 1
        if pulled:
            self.os.store.snapshot("pull Feishu Wiki documents")
        return {"state": "synced", "pulled": pulled}
