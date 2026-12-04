from __future__ import annotations

import json
import os
from urllib.parse import urlencode, urlsplit, urlunsplit

import lark_oapi as lark
from lark_oapi.api.im.v1 import (
    CreateMessageRequest, CreateMessageRequestBody, GetMessageResourceRequest,
    ReplyMessageRequest, ReplyMessageRequestBody,
)

from .feishu_credentials import feishu_credentials, safe_error
from .services import DomainError


def workbench_button(label: str, query: dict[str, str]) -> dict | None:
    try:
        base = urlsplit(os.environ.get("POS_WORKBENCH_URL", "").strip())
    except ValueError:
        return None
    if base.scheme not in {"http", "https"} or not base.hostname or base.username or base.password:
        return None
    url = urlunsplit((base.scheme, base.netloc, base.path.rstrip("/") + "/", urlencode(query), ""))
    return {"tag": "button", "text": {"tag": "plain_text", "content": label[:45] or "查看记录"},
            "behaviors": [{"type": "open_url", "default_url": url}]}


class _SDKResponder:
    def __init__(self, app_id: str, app_secret: str):
        self.client = lark.Client.builder().app_id(app_id).app_secret(app_secret).log_level(lark.LogLevel.CRITICAL).build()

    def __call__(self, message_id: str, text: str, *, message_uuid: str | None = None) -> dict:
        return self._reply(message_id, "text", {"text": text}, message_uuid)

    def reply_card(self, message_id: str, card: dict, *, message_uuid: str | None = None) -> dict:
        return self._reply(message_id, "interactive", card, message_uuid)

    def _reply(self, message_id: str, kind: str, payload: dict, message_uuid: str | None) -> dict:
        body = ReplyMessageRequestBody.builder().msg_type(kind).content(json.dumps(payload, ensure_ascii=False))
        if message_uuid:
            body.uuid(message_uuid)
        request = ReplyMessageRequest.builder().message_id(message_id).request_body(body.build()).build()
        response = self.client.im.v1.message.reply(request)
        if not response.success():
            raise RuntimeError(safe_error(f"飞书回复失败：{response.code} {response.msg}"))
        return {"message_id": response.data.message_id}

    def send_card(self, receive_id: str, card: dict, *, message_uuid: str | None = None) -> dict:
        body = (CreateMessageRequestBody.builder().receive_id(receive_id).msg_type("interactive")
                .content(json.dumps(card, ensure_ascii=False)))
        if message_uuid:
            body.uuid(message_uuid)
        request = (CreateMessageRequest.builder()
                   .receive_id_type("chat_id" if receive_id.startswith("oc_") else "open_id")
                   .request_body(body.build()).build())
        response = self.client.im.v1.message.create(request)
        if not response.success():
            raise RuntimeError(safe_error(f"飞书卡片发送失败：{response.code} {response.msg}"))
        return {"state": "sent", "message_id": response.data.message_id}

    def load_audio(self, message_id: str, file_key: str) -> tuple[bytes, str]:
        request = GetMessageResourceRequest.builder().message_id(message_id).file_key(file_key).type("file").build()
        response = self.client.im.v1.message_resource.get(request)
        if not response.success() or response.file is None:
            raise RuntimeError(safe_error(f"飞书语音下载失败：{response.code} {response.msg}"))
        data = response.file.read(25 * 1024 * 1024 + 1)
        return data, response.file_name or "voice.ogg"


def send_test_message(receive_id: str) -> dict:
    target = receive_id.strip()
    if not target:
        raise DomainError("测试消息需要 Receive ID")
    credentials = feishu_credentials()
    if not credentials["app_id"] or not credentials["app_secret"]:
        raise DomainError("请先保存飞书 App ID / App Secret")
    card = {"schema": "2.0", "header": {"title": {"tag": "plain_text", "content": "Personal OS 通道测试"}},
            "body": {"elements": [{"tag": "markdown", "content": "手机消息、总结卡片与本地服务配置已完成联通。\n这是一条主动测试消息，不代表收到了手机事件。"}]}}
    return _SDKResponder(credentials["app_id"], credentials["app_secret"]).send_card(target, card)
