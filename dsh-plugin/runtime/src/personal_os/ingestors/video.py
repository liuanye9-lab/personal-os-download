from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

import yt_dlp

from .media import ffmpeg_executable
from .models import IngestError, IngestedDocument
from .subtitles import extract_cc, merge_transcript_segments
from .transcribe import transcribe_audio


class VideoIngestor:
    def ingest(self, url: str, platform: str) -> IngestedDocument:
        warnings: list[str] = []
        info = self._probe(url)
        try:
            segments = extract_cc(info)
        except IngestError as exc:
            warnings.append(str(exc))
            segments = []
        extractor = "yt-dlp+cc"
        if not segments:
            audio = self._download_audio(url)
            try:
                segments = transcribe_audio(audio)
            finally:
                shutil.rmtree(audio.parent, ignore_errors=True)
            extractor = "yt-dlp+local-asr"
        segments = merge_transcript_segments(segments)
        if not segments:
            raise IngestError("VIDEO_TRANSCRIPT_EMPTY：字幕与本地语音转写均未产生文本")
        return IngestedDocument(
            url=url, platform=platform, title=str(info.get("title") or url),
            text="\n".join(item.text for item in segments), segments=segments,
            extractor=extractor, warnings=warnings,
            metadata={"duration": info.get("duration"), "uploader": info.get("uploader"), "webpage_url": info.get("webpage_url")},
        )

    @staticmethod
    def _probe(url: str) -> dict[str, Any]:
        options = {"quiet": True, "no_warnings": True, "skip_download": True, "socket_timeout": 35, "noplaylist": True}
        try:
            with yt_dlp.YoutubeDL(options) as downloader:
                info = downloader.extract_info(url, download=False)
            if not isinstance(info, dict):
                raise IngestError("VIDEO_PROBE_EMPTY：平台未返回媒体信息")
            return info
        except IngestError:
            raise
        except Exception as exc:
            raise IngestError(f"VIDEO_PROBE_FAILED：视频信息读取失败：{str(exc)[:500]}") from exc

    @staticmethod
    def _download_audio(url: str) -> Path:
        ffmpeg = ffmpeg_executable()
        if not ffmpeg:
            raise IngestError("FFMPEG_UNAVAILABLE：视频无字幕；安装 ffmpeg 或 ASR 依赖后才能进行本地转写")
        directory = Path(tempfile.mkdtemp(prefix="pos-ingest-"))
        options = {
            "quiet": True, "no_warnings": True, "noplaylist": True, "format": "bestaudio/best",
            "outtmpl": str(directory / "audio.%(ext)s"), "ffmpeg_location": ffmpeg,
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "wav"}],
        }
        try:
            with yt_dlp.YoutubeDL(options) as downloader:
                downloader.download([url])
            files = list(directory.glob("*.wav"))
            if not files:
                raise IngestError("AUDIO_DOWNLOAD_EMPTY：未生成可转写音频")
            return files[0]
        except IngestError:
            raise
        except Exception as exc:
            raise IngestError(f"AUDIO_DOWNLOAD_FAILED：音频下载失败：{str(exc)[:500]}") from exc
