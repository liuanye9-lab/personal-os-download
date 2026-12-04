from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field, replace
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from .models import IngestError, IngestedDocument, SourceUnit

FORMATS = {".pdf": "pdf", ".epub": "epub", ".txt": "txt", ".md": "markdown", ".markdown": "markdown"}
MEDIA_TYPES = {"pdf": "application/pdf", "epub": "application/epub+zip", "txt": "text/plain", "markdown": "text/markdown"}
MAX_UPLOAD = 32 * 1024**2
MAX_TEXT = 900_000
MAX_UNIT = 5_000
MAX_BATCH = 24_000
MAX_PAGES = 1500
MAX_ARCHIVE_MEMBERS = 4096
MAX_ARCHIVE_BYTES = 80 * 1024**2
MAX_MEMBER_BYTES = 6 * 1024**2
MAX_PDF_STREAM = 6 * 1024**2


@dataclass
class UploadedDocument(IngestedDocument):
    anchored_units: list[SourceUnit] = field(default_factory=list)

    def units(self) -> list[SourceUnit]:
        return self.anchored_units

    def batches(self):
        batch, size = [], 0
        for unit in self.anchored_units:
            unit_size = len(unit.text) + len(unit.anchor) + 4
            if batch and size + unit_size > MAX_BATCH:
                yield replace(self, text="", anchored_units=batch)
                batch, size = [], 0
            batch.append(unit)
            size += unit_size
        if batch:
            yield replace(self, text="", anchored_units=batch)


def upload_format(filename: str) -> tuple[str, str]:
    leaf = filename.replace("\\", "/").rsplit("/", 1)[-1]
    format = FORMATS.get(Path(leaf).suffix.lower())
    if not format:
        raise IngestError("仅支持 PDF、EPUB、TXT 和 Markdown 文档")
    clean = "".join(char for char in Path(leaf).stem if char.isprintable()).strip()
    return clean[:180] or "本地文档", format


def _chunks(raw: str) -> list[str]:
    chunks, start = [], 0
    while len(raw) - start > MAX_UNIT:
        end = start + MAX_UNIT
        nearby = start + MAX_UNIT * 3 // 4
        boundary = max(raw.rfind(sep, nearby, end) for sep in ("\n\n", "\n", "。", "！", "？", ". ", "! ", "? ", " "))
        if boundary >= nearby:
            end = boundary + 1
        value = raw[start:end].strip()
        if value:
            chunks.append(value)
        start = end
    last = raw[start:].strip()
    if last:
        chunks.append(last)
    return chunks


def _sections(parts: list[tuple[str, str]]) -> list[SourceUnit]:
    units = []
    for anchor, text in parts:
        chunks = _chunks(text)
        if len(chunks) == 1:
            units.append(SourceUnit(anchor, chunks[0]))
        else:
            units.extend(SourceUnit(f"{anchor}.{index:03d}", block) for index, block in enumerate(chunks, 1))
    return units


def _pdf(path: Path) -> tuple[list[tuple[str, str]], list[str]]:
    parts, blank = [], []
    # Passing a file stream avoids duplicating the entire upload in PdfReader.
    with path.open("rb") as stream:
        reader = PdfReader(stream)
        if reader.is_encrypted:
            raise IngestError("PDF 已加密，请上传可读取文本的未加密副本")
        page_count = len(reader.pages)
        if page_count > MAX_PAGES:
            raise IngestError(f"PDF 超过 {MAX_PAGES} 页，请分卷上传")
        width = max(3, len(str(page_count)))
        total = 0
        for page_number, page in enumerate(reader.pages, 1):
            anchor = f"P{page_number:0{width}d}"
            contents = page.get_contents()
            if contents is not None and len(contents.get_data()) > MAX_PDF_STREAM:
                raise IngestError(f"{anchor} 页面内容过大，无法安全提取")
            text = page.extract_text()
            total += len(text)
            if total > MAX_TEXT:
                raise IngestError("提取正文超过处理上限，请分卷上传")
            parts.append((anchor, text))
            if not text.strip():
                blank.append(anchor)
    if not parts or len(blank) == len(parts):
        raise IngestError("PDF 未找到可提取文本，可能是扫描图片，请先进行 OCR")
    warnings = [f"{len(blank)} 页没有可提取文本，可能是扫描页（{', '.join(blank[:8])}）；原件仍完整保留。"] if blank else []
    return parts, warnings


class _ChapterText(HTMLParser):
    blocks = {"article", "aside", "blockquote", "br", "div", "dt", "dd", "figcaption", "h1", "h2", "h3",
              "h4", "h5", "h6", "hr", "li", "main", "p", "pre", "section", "table", "tr"}
    hidden = {"head", "script", "style", "svg", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.suppressed: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.suppressed.append(tag)
        if not self.suppressed and tag in self.blocks:
            self.parts.append("\n")
        if not self.suppressed and tag in {"td", "th"}:
            self.parts.append("\t")
        if not self.suppressed and tag == "img":
            alt = dict(attrs).get("alt")
            if alt:
                self.parts.append(alt)

    def handle_endtag(self, tag):
        if self.suppressed and tag == self.suppressed[-1]:
            self.suppressed.pop()
        if not self.suppressed and tag in self.blocks:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.suppressed:
            self.parts.append(data)

    def text(self) -> str:
        return re.sub(r"\n(?:[ \t]*\n){2,}", "\n\n", "".join(self.parts)).strip()


def _members(archive: ZipFile) -> dict:
    infos = archive.infolist()
    if len(infos) > MAX_ARCHIVE_MEMBERS or sum(member.file_size for member in infos) > MAX_ARCHIVE_BYTES:
        raise IngestError("EPUB 压缩包内容超过安全处理上限")
    members = {info.filename: info for info in infos}
    if len(members) != len(infos):
        raise IngestError("EPUB 包含重复文件路径")
    return members


def _read_member(archive: ZipFile, members: dict, name: str) -> bytes:
    entry = members.get(name)
    if entry is None or entry.is_dir():
        raise IngestError("EPUB 缺少书脊引用的章节或配置文件")
    if entry.file_size > MAX_MEMBER_BYTES or entry.flag_bits & 1:
        raise IngestError("EPUB 含过大的章节或已加密文件")
    with archive.open(entry) as reader:
        data = reader.read(MAX_MEMBER_BYTES + 1)
    if len(data) > MAX_MEMBER_BYTES:
        raise IngestError("EPUB 章节解压后超过安全处理上限")
    return data


def _member_path(base: str, value: str) -> str:
    url = urlsplit(value)
    decoded = unquote(url.path)
    normalized = posixpath.normpath(posixpath.join(base, decoded))
    if url.scheme or url.netloc or decoded.startswith("/") or "\\" in decoded or "\0" in decoded:
        raise IngestError("EPUB 含非本地章节路径")
    if normalized == ".." or normalized.startswith("../") or normalized == ".":
        raise IngestError("EPUB 章节路径超出压缩包")
    return normalized


def _decode(body: bytes) -> str:
    if body.startswith((b"\xff\xfe", b"\xfe\xff")):
        return body.decode("utf-16")
    return body.decode("utf-8-sig")


def _epub(path: Path) -> tuple[list[tuple[str, str]], list[str]]:
    with ZipFile(path) as archive:
        members = _members(archive)
        container = fromstring(_read_member(archive, members, "META-INF/container.xml"))
        rootfile_path = next((item.get("full-path") for item in container.iter()
                              if item.tag.rsplit("}", 1)[-1] == "rootfile" and item.get("full-path")), None)
        if not rootfile_path:
            raise IngestError("EPUB 缺少有效的 OPF 配置")
        opf_path = _member_path("", rootfile_path)
        package = fromstring(_read_member(archive, members, opf_path))
        base = posixpath.dirname(opf_path)
        manifest = {item.get("id"): item for item in package.iter() if item.tag.rsplit("}", 1)[-1] == "item"}
        spine = [item for item in package.iter() if item.tag.rsplit("}", 1)[-1] == "itemref"]
        if len(spine) > MAX_PAGES:
            raise IngestError(f"EPUB 超过 {MAX_PAGES} 章，请分卷上传")
        width = max(3, len(str(len(spine))))
        parts, total_chars, total_bytes = [], 0, 0
        for index, item in enumerate(spine, 1):
            chapter = manifest.get(item.get("idref"))
            if chapter is None or not chapter.get("href"):
                raise IngestError("EPUB 书脊存在无效章节引用")
            target = _member_path(base, chapter.get("href"))
            if chapter.get("media-type") not in {"application/xhtml+xml", "text/html"}:
                raise IngestError(f"EPUB 第 {index} 章没有可读取的 XHTML 或 HTML 正文")
            body = _read_member(archive, members, target)
            total_bytes += len(body)
            if total_bytes > MAX_ARCHIVE_BYTES:
                raise IngestError("EPUB 书脊正文超过安全处理上限")
            parser = _ChapterText()
            parser.feed(_decode(body))
            parser.close()
            text = parser.text()
            total_chars += len(text)
            if total_chars > MAX_TEXT:
                raise IngestError("提取正文超过处理上限，请分卷上传")
            parts.append((f"Ch.{index:0{width}d}", text))
    return parts, []


def extract_document(path: Path, title: str, format: str) -> UploadedDocument:
    extractor = {"pdf": "pypdf", "epub": "epub-spine", "txt": "text", "markdown": "markdown"}[format]
    try:
        if format == "pdf":
            parts, warnings = _pdf(path)
        elif format == "epub":
            parts, warnings = _epub(path)
        else:
            text = _decode(path.read_bytes())
            headings = [match.start() for match in re.finditer(r"(?m)^#{1,6}[ \t]+\S", text)] if format == "markdown" else []
            borders = sorted({0, *headings, len(text)})
            prefix = "Ch." if headings else "P"
            width = max(3, len(str(len(borders) - 1)))
            parts = [(f"{prefix}{index:0{width}d}", text[start:end])
                     for index, (start, end) in enumerate(zip(borders, borders[1:]), 1)]
            warnings = []
    except UnicodeDecodeError as error:
        raise IngestError("文档文本无法解码，请转换为 UTF-8 或带 BOM 的 UTF-16") from error
    except IngestError:
        raise
    except (BadZipFile, DefusedXmlException, ParseError, PdfReadError, OSError, RuntimeError, ValueError) as error:
        raise IngestError("无法安全提取文档文本，文件可能损坏或包含不受支持的结构") from error
    full_text = "\n\n".join(text for _, text in parts) if format in {"pdf", "epub"} else text
    if len(full_text) > MAX_TEXT:
        raise IngestError("提取正文超过处理上限，请分卷上传")
    if not full_text.strip() or "\0" in full_text:
        raise IngestError("文档没有可提取的纯文本内容")
    return UploadedDocument("", format, title, full_text, extractor=extractor,
                            warnings=warnings, anchored_units=_sections(parts))
