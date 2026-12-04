"""High-relevance, unread feed projections shared by capsule and Feishu."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from .db import Database, utcnow
from .human_gate import kill_switch_state
from .services.practices import due_practice_summary

HIGH_RELEVANCE_THRESHOLD = 0.35


def high_relevance_count(db: Database) -> int:
    return db.one("SELECT COUNT(*) AS count FROM feed_items WHERE read_at IS NULL AND relevance_score>=?",
                  (HIGH_RELEVANCE_THRESHOLD,))["count"]


def digest_items(db: Database, limit: int = 5) -> list[dict[str, Any]]:
    return db.fetch("""SELECT i.id,i.title,i.url,i.relevance_score,i.relevance_keywords,f.channel_name AS feed_name
        FROM feed_items i JOIN feeds f ON f.id=i.feed_id
        WHERE i.read_at IS NULL AND i.relevance_score>=?
        ORDER BY i.relevance_score DESC,i.published_at DESC,i.created_at DESC,i.id LIMIT ?""",
        (HIGH_RELEVANCE_THRESHOLD, max(1, min(limit, 10))))


class FeedDigestBridge:
    """One real delivery path for manual and scheduled daily intelligence cards."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.db: Database = bridge.db

    def card(self) -> dict:
        items = digest_items(self.db)
        practices = due_practice_summary(self.db, limit=5)
        lines = []
        for index, item in enumerate(items, 1):
            title = " ".join(str(item["title"]).split())[:100]
            try:
                keywords = json.loads(item["relevance_keywords"] or "[]")
            except json.JSONDecodeError:
                keywords = []
            hits = "、".join(str(word) for word in keywords[:4]) or "活跃公理"
            lines.append(f"**{index}. {title}**\n{item['feed_name']} · 相关度 {round(item['relevance_score'] * 100)}% · 命中：{hits}\n[源头直读]({item['url']})")
        content = "\n\n".join(lines) or "当前没有高相关未读情报。本地条目保持原状，未自动标读或沉淀。"
        elements = [{"tag": "markdown", "content": content}]
        if practices["due_practice_count"]:
            reminders = [f"**72 小时实践到期 · {practices['due_practice_count']} 项待人工回填**"]
            for item in practices["due_practices"]:
                label = " ".join(str(item["node_label"]).split())[:60]
                experiment = " ".join(str(item["experiment"]).split())[:160]
                reminders.append(f"- {label}：{experiment}\n  截止 {item['due_at']} · 回到 Personal OS 胶囊记录现实反馈")
            elements.append({"tag": "markdown", "content": "\n".join(reminders)})
        elements.append({"tag": "note", "elements": [{"tag": "plain_text", "content": "情报由你决定是否沉淀；实践只提醒，反馈必须人工提交，不自动判定公理有效"}]})
        card = {"schema": "2.0", "config": {"update_multi": True},
                "header": {"title": {"tag": "plain_text", "content": f"每日高相关情报与实践提醒 · {datetime.now().astimezone().date()}"}},
                "body": {"elements": elements}}
        return {"card": card, "item_ids": [item["id"] for item in items],
                "due_practice_count": practices["due_practice_count"],
                "practice_ids": [item["id"] for item in practices["due_practices"]]}

    def push(self, receive_id: str = "") -> dict:
        import os
        from .config import load_config
        built = self.card()
        if not built["item_ids"] and not built["practice_ids"]:
            return {"state": "empty", "message": "暂无高相关未读情报或到期实践，未发送空卡片", **built}
        target = receive_id or os.environ.get("POS_FEISHU_RECEIVE_ID", "") or str(load_config().get("feishu", {}).get("receive_id") or "")
        if not target:
            return {"state": "not_configured", "message": "缺少 receive_id / POS_FEISHU_RECEIVE_ID；未宣称云端送达", **built}
        result = self.bridge._call(["im", "message", "create", "--receive-id", target, "--msg-type", "interactive",
                                    "--content", json.dumps(built["card"], ensure_ascii=False)])
        return {**result, **built}

    def scheduled(self, now: datetime | None = None) -> dict:
        current = (now or datetime.now().astimezone()).astimezone()
        day = current.date().isoformat()
        if (current.hour, current.minute) < (8, 30):
            return {"state": "not_due", "day": day}
        if kill_switch_state(self.db)["engaged"]:
            return {"state": "suspended", "day": day}
        if self.db.one("SELECT 1 FROM feed_digest_deliveries WHERE day=?", (day,)):
            return {"state": "already_recorded", "day": day}
        result = self.push()
        if result["state"] in {"synced", "failed"}:
            self.db.execute("INSERT OR IGNORE INTO feed_digest_deliveries(day,state,item_ids_json,receipt,created_at) VALUES (?,?,?,?,?)",
                            (day, result["state"], json.dumps(result["item_ids"]), str(result.get("message") or "")[:1000], utcnow()))
        return {**result, "day": day}
