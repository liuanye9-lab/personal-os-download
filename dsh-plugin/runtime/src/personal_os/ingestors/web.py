from __future__ import annotations

import html as html_lib
import re
from typing import Callable

import httpx
import trafilatura
from markdownify import markdownify

from .guards import is_suspect
from .markdown_proxy import MarkdownProxy
from .models import IngestError, IngestedDocument
from .router import classify_url


class WebIngestor:
    def __init__(self, fetcher: Callable[[str], str] | None = None,
                 renderer: Callable[[str], tuple[str, str | None]] | None = None,
                 proxy: MarkdownProxy | None = None):
        self.fetcher = fetcher or self._fetch
        self.renderer = renderer or self._render
        self.proxy = proxy or MarkdownProxy.from_config()

    def ingest(self, url: str, platform: str = "web") -> IngestedDocument:
        classify_url(url)
        warnings: list[str] = []
        title, text = "", ""
        try:
            title, text = self._extract(self.fetcher(url), url)
        except IngestError as exc:
            warnings.append(str(exc))
        if len(text) < 160 or self._is_suspect(text):
            rendered, warning = self.renderer(url)
            if warning:
                warnings.append(warning)
            if rendered:
                rendered_title, rendered_text = self._extract(rendered, url)
                if not self._is_suspect(rendered_text) and (self._is_suspect(text) or len(rendered_text) > len(text)):
                    title, text = rendered_title or title, rendered_text
        if len(text) < 160 or self._is_suspect(text):
            try:
                document = self.proxy.extract(url)
                document.platform = platform
                document.warnings = warnings + document.warnings
                return document
            except IngestError as exc:
                warnings.append(str(exc))
        if self._is_suspect(text):
            raise IngestError("WEB_CONTENT_SUSPECT：命中反爬、验证码或回退提示页，未将该页面作为原文蒸馏；" + "；".join(warnings))
        if not text.strip():
            raise IngestError("WEB_CONTENT_EMPTY：未提取到正文；静态、动态渲染与 Markdown 代理均未成功；" + "；".join(warnings))
        return IngestedDocument(
            url=url, platform=platform, title=title or url, text=text.strip(),
            extractor="trafilatura+markdownify", warnings=warnings,
        )

    @staticmethod
    def _is_suspect(text: str) -> bool:
        return is_suspect(text)

    @staticmethod
    def _fetch(url: str) -> str:
        from urllib.parse import urljoin

        headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131 Safari/537.36"}
        try:
            with httpx.Client(headers=headers, follow_redirects=False, timeout=35) as client:
                current = url
                for redirect_count in range(6):
                    response = client.get(current)
                    if response.status_code not in {301, 302, 303, 307, 308}:
                        response.raise_for_status()
                        return response.text
                    if redirect_count == 5 or not response.headers.get("location"):
                        raise IngestError("WEB_FETCH_FAILED：重定向次数过多或缺少目标地址")
                    current = classify_url(urljoin(current, response.headers["location"])).url
                raise IngestError("WEB_FETCH_FAILED：网页重定向未结束")
        except httpx.HTTPError as exc:
            raise IngestError(f"WEB_FETCH_FAILED：网页请求失败：{exc}") from exc

    @staticmethod
    def _extract(document: str, url: str) -> tuple[str, str]:
        metadata = trafilatura.extract_metadata(document)
        title = metadata.title if metadata and metadata.title else ""
        extracted_html = trafilatura.extract(
            document, url=url, output_format="html", include_comments=False,
            include_tables=True, favor_recall=True,
        )
        if extracted_html:
            text = markdownify(extracted_html, heading_style="ATX").strip()
        else:
            text = (trafilatura.extract(document, url=url, output_format="txt", favor_recall=True) or "").strip()
        if len(text) < 80:
            cleaned = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1\s*>", "", document)
            fallback = markdownify(cleaned, heading_style="ATX", strip=["nav"]).strip()
            if len(fallback) > len(text):
                text = fallback
        if not title:
            match = re.search(r"(?is)<title[^>]*>(.*?)</title>", document)
            title = html_lib.unescape(re.sub(r"\s+", " ", match.group(1)).strip()) if match else ""
        return title.strip(), re.sub(r"\n{3,}", "\n\n", text).strip()

    @staticmethod
    def _render(url: str) -> tuple[str, str | None]:
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                try:
                    page = browser.new_page()
                    page.goto(url, wait_until="domcontentloaded", timeout=35_000)
                    page.wait_for_timeout(1_200)
                    return page.content(), None
                finally:
                    browser.close()
        except ImportError:
            return "", "PLAYWRIGHT_UNAVAILABLE：未安装可选渲染器，已使用静态正文提取"
        except Exception as exc:
            return "", f"PLAYWRIGHT_DEGRADED：动态渲染不可用，已使用静态正文提取：{str(exc)[:300]}"
