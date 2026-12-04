from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from .models import IngestError


@dataclass(frozen=True)
class UrlRoute:
    url: str
    platform: str


_VIDEO_HOSTS = {
    "bilibili.com": "bilibili", "b23.tv": "bilibili",
    "youtube.com": "youtube", "youtu.be": "youtube",
}
_PODCAST_HOSTS = ("podcasts.apple.com", "xiaoyuzhoufm.com", "ximalaya.com")
_AUDIO_SUFFIXES = (".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg")


def _parent_domain(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def classify_url(raw_url: str) -> UrlRoute:
    candidate = raw_url.strip()
    if not candidate:
        raise IngestError("URL 不能为空")
    if "://" not in candidate:
        candidate = f"https://{candidate}"
    parsed = urlsplit(candidate)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise IngestError("仅支持合法的 HTTP(S) 链接")
    if parsed.username or parsed.password:
        raise IngestError("URL 不允许携带账号或密码")
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost"):
        raise IngestError("不允许解析本机回环地址")
    try:
        address = ipaddress.ip_address(host)
        if not address.is_global:
            raise IngestError("不允许解析内网、回环或链路本地地址")
    except ValueError:
        pass
    normalized = urlunsplit((parsed.scheme.lower(), parsed.netloc, parsed.path or "/", parsed.query, ""))
    if _parent_domain(host, "mp.weixin.qq.com"):
        platform = "wechat"
    else:
        platform = next((name for domain, name in _VIDEO_HOSTS.items() if _parent_domain(host, domain)), "")
    if not platform and (any(_parent_domain(host, domain) for domain in _PODCAST_HOSTS) or parsed.path.lower().endswith(_AUDIO_SUFFIXES)):
        platform = "podcast"
    return UrlRoute(normalized, platform or "web")
