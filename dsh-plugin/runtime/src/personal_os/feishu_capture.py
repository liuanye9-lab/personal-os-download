from __future__ import annotations

import json
from dataclasses import dataclass
from functools import partial
from io import BytesIO
from threading import Event

from .db import utcnow
from .feishu_inbox import MAX_ATTEMPTS, FeishuInbox
from .feishu_mobile import audio_file_key, find_source, single_http_url, summary_card, voice_draft_reply
from .observability import log_event
from .services import DomainError, PersonalOS
from .services.ingest import UrlIngestionManager
from .services.voice import VoiceService


@dataclass
class CaptureReceipt:
    state: str
    text: str
    card: dict | None = None
    source_id: str | None = None
    voice_draft_id: str | None = None
    error: str | None = None


class FeishuMessageCapture:
    def __init__(self, service: PersonalOS, schedule, reply, stopping: Event, audio_loader=None):
        self.service = service
        self.inbox = FeishuInbox(service.db)
        self.schedule = schedule
        self.reply = reply
        self.stopping = stopping
        self.audio_loader = audio_loader

    def accept(self, event) -> dict:
        data = event.event
        message = data.message if data else None
        kind = message.message_type if message else ""
        if not message or kind not in {"text", "audio"} or (data.sender and data.sender.sender_type not in (None, "user")):
            return {"state": "ignored", "reason": "only_user_text_or_audio"}
        message_id = message.message_id
        event_id = (event.header.event_id if event.header else "") or message_id
        if not message_id:
            return {"state": "ignored", "reason": "missing_message_id"}

        if kind == "audio":
            try:
                content = audio_file_key(message.content or "")
            except DomainError:
                content = ""
        else:
            try:
                content = json.loads(message.content or "{}").get("text", "")
            except (json.JSONDecodeError, AttributeError):
                content = ""
            if not isinstance(content, str) or not content.strip():
                return {"state": "ignored", "reason": "empty_text"}
            content = content.strip()
            if single_http_url(content):
                kind = "link"

        entry = self.inbox.accept(event_id, message_id, kind, content)
        if not entry:
            return {"state": "duplicate", "event_id": event_id}
        result = {"state": entry["state"], "event_id": event_id}
        if kind == "text":
            try:
                source_id = self._capture_text(entry)
            except Exception as error:
                failure = "文字暂未完成入库，请在工作台核对原文后重试。"
                log_event("feishu_capture_failed", event_id=event_id, error_type=type(error).__name__)
                self._deliver(entry, CaptureReceipt("capture_failed", failure, error=failure))
                return {**result, "state": "capture_failed"}
            result.update(state="captured", source_id=source_id)
        self.schedule(partial(self._process, event_id))
        return result

    def recover(self) -> None:
        for entry in self.inbox.pending():
            if not all(entry[key] for key in ("asset_id", "message_id", "capture_type")) or entry["capture_input"] is None:
                error = "旧版手机事件没有可恢复的投递信息。请先核对工作台已有的原文或草稿，再决定是否重发。"
                self.inbox.finish(entry["id"], "recovery_unavailable", error)
            else:
                self.schedule(partial(self._process, entry["id"]))

    def _process(self, event_id: str) -> None:
        if self.stopping.is_set():
            return
        entry = self.inbox.begin(event_id)
        if not entry:
            return
        if entry["attempts"] >= MAX_ATTEMPTS:
            self._exhausted(entry)
            return
        capture = {"text": self._text, "link": self._link, "audio": self._audio}[entry["capture_type"]]
        try:
            receipt = capture(entry)
        except Exception as error:
            state, failure = {
                "text": ("process_failed", "文字处理失败，请在工作台查看原文与处理状态。"),
                "link": ("ingest_failed", "链接处理失败，请在工作台查看解析任务。"),
                "audio": ("voice_failed", "语音处理失败，请在工作台查看草稿或在飞书重新发送。"),
            }[entry["capture_type"]]
            log_event("feishu_capture_failed", event_id=event_id, error_type=type(error).__name__)
            receipt = self._interrupted(entry, state, failure)
        self._deliver(entry, receipt)

    def _capture_text(self, entry: dict) -> str:
        source_id = entry["asset_id"]
        existing = self.service.db.one("SELECT deleted_at FROM sources WHERE id=?", (source_id,))
        if existing is None:
            if entry["source_id"]:
                raise DomainError("已入库的原文不再可用")
            text = entry["capture_input"]
            self.service.capture_source(text.splitlines()[0][:80], "飞书快捕", channel="feishu", content=text,
                                        defer_segmentation=True, source_id=source_id, **self.service.default_dispatch())
        elif existing["deleted_at"]:
            raise DomainError("原文已移入回收箱")
        self.inbox.captured(entry["id"], source_id)
        return source_id

    def _release_text_attempt(self, entry: dict) -> None:
        if entry["asset_attempt"]:
            self.service.db.execute(
                """UPDATE source_payloads SET processing_state='failed',error=?,updated_at=?
                   WHERE source_id=? AND processing_state='processing' AND updated_at=?""",
                ("飞书监听中断了提炼，可继续处理原文", utcnow(), entry["asset_id"], entry["asset_attempt"]),
            )

    def _text(self, entry: dict) -> CaptureReceipt:
        source_id = self._capture_text(entry)
        self._release_text_attempt(entry)

        def record_claim(conn, attempt):
            conn.execute("UPDATE feishu_events SET asset_attempt=? WHERE id=?", (attempt, entry["id"]))

        processed = self.service.process_capture(source_id, on_claim=record_claim)
        if processed["state"] != "ready":
            return CaptureReceipt("process_failed", "原文已入库，工作台仍在处理。", source_id=source_id,
                                  error="原文已由其他操作占用，请在工作台检查处理状态")
        source = find_source(self.service, source_id)
        insight = source.get("insight") or "已提纯，暂无整体洞察。"
        references = len(source["ai_references"])
        text = f"清澄已完成\n\n整体洞察：{insight}\n\n已生成 {len(source['segments'])} 段原文切片，其中 {references} 段为 AI 参考高亮。"
        return CaptureReceipt("ready", text, summary_card(source), source_id=source_id)

    def _link(self, entry: dict) -> CaptureReceipt:
        manager = UrlIngestionManager(self.service, background=lambda work: work())
        job_id = entry["asset_id"]
        if self.service.db.one("SELECT id FROM ingest_jobs WHERE id=?", (job_id,)):
            job = manager.resume_inbox_job(job_id)
        else:
            job = manager.submit(entry["capture_input"], **self.service.default_dispatch(), job_id=job_id)
        source_id = job.get("source_id")
        source = find_source(self.service, source_id) if source_id else None
        if job["status"] != "ready" or source is None:
            error = "链接解析未完成，请在工作台查看任务详情或重试。"
            return CaptureReceipt("ingest_failed", error, summary_card(source, failed=True, error=error) if source else None,
                                  source_id=source_id, error=error)
        statements = [item["statement"] for item in (source.get("distillation") or {}).get("insights", [])]
        return CaptureReceipt("ready", "三层总结已完成。\n\n" + "\n".join(statements), summary_card(source), source_id=source_id)

    def _audio(self, entry: dict) -> CaptureReceipt:
        voice = VoiceService(self.service)
        draft_id = entry["asset_id"]
        draft = voice.resume_inbox_draft(draft_id)
        if draft is None:
            if self.audio_loader is None:
                raise DomainError("飞书语音下载器未配置")
            if not entry["capture_input"]:
                raise DomainError("飞书语音消息缺少有效资源")
            audio, filename = self.audio_loader(entry["message_id"], entry["capture_input"])
            saved = self.service.db.one("SELECT id FROM voice_drafts WHERE id=?", (draft_id,))
            dispatch = {} if saved else self.service.default_dispatch()
            draft = voice.ingest(BytesIO(audio), filename or "voice.ogg", "feishu", **dispatch, draft_id=draft_id)
        text, card = voice_draft_reply(draft)
        state = "voice_review_ready" if draft["status"] in {"ready", "confirmed"} else "voice_failed"
        return CaptureReceipt(state, text, card, voice_draft_id=draft_id,
                              error="语音处理失败，请查看草稿状态" if state == "voice_failed" else None)

    def _interrupted(self, entry: dict, state: str, error: str) -> CaptureReceipt:
        source_id = None
        voice_draft_id = None
        if entry["capture_type"] == "text":
            self._release_text_attempt(entry)
        elif entry["capture_type"] == "link":
            source_id = UrlIngestionManager(self.service).interrupt_inbox_job(entry["asset_id"])
        elif entry["capture_type"] == "audio":
            if self.service.db.one("SELECT id FROM voice_drafts WHERE id=?", (entry["asset_id"],)):
                voice_draft_id = entry["asset_id"]
                self.service.db.execute("UPDATE voice_drafts SET status='failed',error=? WHERE id=? AND status='processing'",
                                        (error, voice_draft_id))
        return CaptureReceipt(state, error, source_id=source_id, voice_draft_id=voice_draft_id, error=error)

    def _exhausted(self, entry: dict) -> None:
        error = "飞书投递多次被中断。已落盘资产仍可核对，请在工作台查看。"
        self._deliver(entry, self._interrupted(entry, "recovery_exhausted", error))

    def _deliver(self, entry: dict, receipt: CaptureReceipt) -> None:
        if self.stopping.is_set():
            return
        state, error = receipt.state, receipt.error
        try:
            self.reply(entry["message_id"], receipt.text, receipt.card, entry["asset_id"])
        except Exception as exc:
            state, error = "reply_failed", "本地处理已结束，飞书回复未获确认。请在工作台查看。"
            log_event("feishu_reply_failed", event_id=entry["id"], error_type=type(exc).__name__)
        self.inbox.finish(entry["id"], state, error, source_id=receipt.source_id, voice_draft_id=receipt.voice_draft_id)
        log_event("feishu_message_processed", event_id=entry["id"], state=state)
