from __future__ import annotations

import json
import os
import signal
import threading
from datetime import datetime, timezone
from pathlib import Path
from queue import SimpleQueue
from typing import Callable

import lark_oapi as lark
from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTriggerResponse
from lark_oapi.ws.const import HEADER_TYPE
from lark_oapi.ws.enum import MessageType

from .config import home as default_home
from .feishu import FeishuBridge
from .feishu_capture import FeishuMessageCapture
from .feishu_credentials import feishu_configured, feishu_credentials, safe_error
from .feishu_sdk import _SDKResponder
from .human_gate import HumanGateError
from .observability import log_event
from .services import DomainError, PersonalOS
from .sync_lease import file_lease


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_error(error: Exception | str) -> str:
    return safe_error(error)[:500]


def feishu_ws_set_state(home: Path, state: str, error: str = "", pid: int = 0) -> dict:
    path = home / "feishu_ws.json"
    current = feishu_ws_status(home)
    payload = {"state": state, "updated_at": _now(), "last_event_at": current.get("last_event_at"),
               "last_error": _safe_error(error) if error else None,
               "reconnect_count": current.get("reconnect_count", 0), "pid": pid}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    path.chmod(0o600)
    return payload


def feishu_ws_status(home: Path | None = None) -> dict:
    path = (home or default_home()) / "feishu_ws.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, json.JSONDecodeError):
        saved = {}
    configured = feishu_configured()
    pid = saved.get("pid")
    running = False
    if pid:
        try:
            os.kill(int(pid), 0)
            running = True
        except (OSError, ValueError):
            running = False
    state = saved.get("state", "stopped") if configured else "not_configured"
    if configured and state in {"connecting", "connected", "reconnecting"} and not running:
        state = "stopped"
    return {
        "state": state,
        "credentials_configured": configured,
        "process_running": running,
        "updated_at": saved.get("updated_at"),
        "last_event_at": saved.get("last_event_at"),
        "last_error": saved.get("last_error"),
        "reconnect_count": saved.get("reconnect_count", 0),
        "pid": pid,
    }


def _card_frame_as_event(frame):
    """lark-oapi 1.9 skips CARD frames; its official dispatcher already supports this callback."""
    for header in frame.headers:
        if header.key == HEADER_TYPE and header.value == MessageType.CARD.value:
            header.value = MessageType.EVENT.value
    return frame


class _WSClient(lark.ws.Client):
    def __init__(self, app_id: str, app_secret: str, handler, on_state: Callable[[str, str], None]):
        super().__init__(app_id, app_secret, log_level=lark.LogLevel.CRITICAL, event_handler=handler, auto_reconnect=True)
        self._on_state = on_state
        self.on_reconnecting = lambda: on_state("reconnecting", "")
        self.on_reconnected = lambda: on_state("connected", "")

    async def _handle_data_frame(self, frame):
        await super()._handle_data_frame(_card_frame_as_event(frame))

    async def _connect(self):
        await super()._connect()
        if self._conn is not None:
            self._on_state("connected", "")


class FeishuWebSocketBridge:
    def __init__(self, service: PersonalOS, bridge: FeishuBridge | None = None,
                 responder: Callable[[str, str], dict] | None = None,
                 background: Callable[[Callable[[], None]], None] | None = None,
                 card_responder: Callable[[str, dict], dict] | None = None,
                 audio_loader: Callable[[str, str], tuple[bytes, str]] | None = None,
                 poll_interval: float = 0.5):
        self.bridge = bridge or FeishuBridge(service.db)
        self.responder = responder
        self.card_responder = card_responder
        self._sdk_responder = None
        self.home = service.db.path.parent
        self.status_path = self.home / "feishu_ws.json"
        self._status_lock = threading.Lock()
        self._worker_lock = threading.Lock()
        self._stopping = threading.Event()
        self._work: SimpleQueue[Callable[[], None] | None] = SimpleQueue()
        self._workers: list[threading.Thread] = []
        # Keep the old constructor keyword for local callers; link work now uses the same worker as its receipt.
        self.message_capture = FeishuMessageCapture(service, background or self._schedule, self._reply, self._stopping, audio_loader)

    def _schedule(self, work: Callable[[], None]) -> None:
        with self._worker_lock:
            if self._stopping.is_set():
                return
            if not self._workers:
                for index in range(2):
                    worker = threading.Thread(target=self._run_worker, daemon=True, name=f"pos-feishu-inbox-{index}")
                    self._workers.append(worker)
                    worker.start()
            self._work.put(work)

    def _run_worker(self) -> None:
        while (work := self._work.get()) is not None:
            if self._stopping.is_set():
                return
            try:
                work()
            except Exception as error:
                log_event("feishu_inbox_worker_failed", error_type=type(error).__name__)

    def _stop_workers(self) -> None:
        with self._worker_lock:
            self._stopping.set()
            for _ in self._workers:
                self._work.put(None)
        # Hold the listener lease until current workers are done. The managed
        # runtime can still kill a process stuck in a remote call after its timeout.
        for worker in self._workers:
            worker.join()

    def _state(self, state: str, error: str = "") -> dict:
        with self._status_lock:
            current = feishu_ws_status(self.home)
            reconnects = current.get("reconnect_count", 0) + (1 if state == "reconnecting" else 0)
            payload = {"state": state, "updated_at": _now(), "last_event_at": current.get("last_event_at"),
                       "last_error": _safe_error(error) if error else None, "reconnect_count": reconnects,
                       "pid": os.getpid() if state not in {"not_configured", "stopped", "error"} else 0}
            self.status_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            self.status_path.chmod(0o600)
            return payload

    def _event_received(self) -> None:
        with self._status_lock:
            current = feishu_ws_status(self.home)
            current["last_event_at"] = _now()
            current["updated_at"] = _now()
            self.status_path.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
            self.status_path.chmod(0o600)

    def handle_message(self, event) -> dict:
        self._event_received()
        return self.message_capture.accept(event)

    def _reply(self, message_id: str, text: str, card: dict | None, message_uuid: str) -> None:
        if self._sdk_responder:
            if card is not None:
                self._sdk_responder.reply_card(message_id, card, message_uuid=message_uuid)
            else:
                self._sdk_responder(message_id, text[:3000], message_uuid=message_uuid)
        elif card is not None and self.card_responder:
            self.card_responder(message_id, card)
        elif self.responder:
            self.responder(message_id, text[:3000])

    @staticmethod
    def _card_response(text: str, card: dict | None = None, ok: bool = True) -> P2CardActionTriggerResponse:
        payload = {"toast": {"type": "success" if ok else "error", "content": text}}
        if card:
            payload["card"] = {"type": "raw", "data": card}
        return P2CardActionTriggerResponse(payload)

    def handle_card_action(self, event) -> P2CardActionTriggerResponse:
        self._event_received()
        data = event.event
        value = (data.action.value or {}) if data and data.action else {}
        message_id = data.context.open_message_id if data and data.context else ""
        operator_id = str(getattr(getattr(data, "operator", None), "open_id", "") or "")
        action = tuple(value.get(key, "") for key in ("action_id", "entity_id", "card_type", "action"))
        try:
            signature = self.bridge.sign_action(*action, operator_id)
            result = self.bridge.process_action(*action, message_id=message_id or "", feishu_signature=signature, operator_open_id=operator_id)
            text = "已拍板并回写 Personal OS，按钮已置灰。"
            return self._card_response(text, result.get("card_update"))
        except (HumanGateError, DomainError, KeyError, ValueError) as error:
            return self._card_response(f"操作未执行：{_safe_error(error)}", ok=False)

    def dispatcher(self):
        return lark.EventDispatcherHandler.builder("", "").register_p2_im_message_receive_v1(self.handle_message).register_p2_card_action_trigger(self.handle_card_action).build()

    def listen(self) -> None:
        credentials = feishu_credentials()
        app_id = credentials["app_id"].strip()
        app_secret = credentials["app_secret"].strip()
        if not app_id or not app_secret:
            self._state("not_configured", "缺少 FEISHU_APP_ID / FEISHU_APP_SECRET")
            return
        with file_lease(self.home / "core.db-feishu-inbox.lock") as acquired:
            if not acquired:
                raise DomainError("同一数据目录已经有飞书监听进程")
            self._listen(app_id, app_secret)

    def _listen(self, app_id: str, app_secret: str) -> None:
        if self.responder is None and self.card_responder is None:
            self._sdk_responder = _SDKResponder(app_id, app_secret)
            if self.message_capture.audio_loader is None:
                self.message_capture.audio_loader = self._sdk_responder.load_audio
        previous_sigterm = None
        previous_signal_mask = None
        if threading.current_thread() is threading.main_thread():
            previous_sigterm = signal.signal(signal.SIGTERM, signal.default_int_handler)
            if hasattr(signal, "pthread_sigmask"):
                previous_signal_mask = signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM, signal.SIGINT})
        error_state = False
        try:
            self._state("connecting")
            client = _WSClient(app_id, app_secret, self.dispatcher(), self._state)
            self.message_capture.recover()
            client.start()
        except KeyboardInterrupt:
            pass
        except Exception as error:
            error_state = True
            log_event("feishu_listener_failed", error_type=type(error).__name__)
            self._state("error", f"飞书长连接启动失败（{type(error).__name__}）")
            raise DomainError("飞书长连接启动失败，请查看飞书状态") from None
        finally:
            self._stop_workers()
            if previous_sigterm is not None:
                signal.signal(signal.SIGTERM, previous_sigterm)
            if previous_signal_mask is not None:
                signal.pthread_sigmask(signal.SIG_SETMASK, previous_signal_mask)
            if not error_state:
                self._state("stopped")
