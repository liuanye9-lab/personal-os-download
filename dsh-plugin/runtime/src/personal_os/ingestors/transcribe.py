from __future__ import annotations

import importlib.util
import os
import subprocess
from pathlib import Path
from typing import Literal

from .models import IngestError, TranscriptSegment


def _segments(items: list[dict]) -> list[TranscriptSegment]:
    return [TranscriptSegment(float(item.get("start", 0)), float(item["end"]) if item.get("end") is not None else None,
                              str(item.get("text", "")).strip())
            for item in items if str(item.get("text", "")).strip()]


def _mlx_model() -> str:
    model = os.environ.get("POS_MLX_WHISPER_MODEL", "mlx-community/whisper-small-mlx")
    if Path(model).is_dir():
        return model
    from huggingface_hub import try_to_load_from_cache
    files = ("config.json", "weights.safetensors", "weights.npz")
    config, safetensors, npz = (try_to_load_from_cache(model, name) for name in files)
    if isinstance(config, str) and any(isinstance(weights, str) for weights in (safetensors, npz)):
        return str(Path(config).parent)
    return model


def _mlx(path: Path, *, max_seconds: int | None = None) -> list[TranscriptSegment]:
    import mlx_whisper
    from .media import activate_ffmpeg, ffmpeg_executable
    audio = str(path)
    if max_seconds is None:
        if not activate_ffmpeg():
            raise IngestError("FFMPEG_UNAVAILABLE：mlx-whisper 需要 FFmpeg")
    else:
        import numpy as np
        decoder = ffmpeg_executable()
        if not decoder:
            raise IngestError("FFMPEG_UNAVAILABLE：mlx-whisper 需要 FFmpeg")
        sample_rate = 16000
        command = [decoder, "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe", "-i", str(path),
                   "-t", str(max_seconds + 1), "-vn", "-f", "s16le", "-ac", "1", "-ar", str(sample_rate), "pipe:1"]
        try:
            pcm = subprocess.run(command, capture_output=True, check=True, timeout=60).stdout
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise IngestError("FFMPEG_FAILED：无法解码上传的音频") from exc
        if not pcm:
            raise IngestError("FFMPEG_EMPTY：音频中没有可解码的声音")
        if len(pcm) > max_seconds * sample_rate * 2:
            raise IngestError(f"语音片段不能超过 {max_seconds} 秒")
        audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    result = mlx_whisper.transcribe(audio, path_or_hf_repo=_mlx_model())
    return _segments(result.get("segments", []))


def _faster(path: Path) -> list[TranscriptSegment]:
    from faster_whisper import WhisperModel
    model = WhisperModel(os.environ.get("POS_WHISPER_MODEL", "small"), device="auto", compute_type="auto")
    items, _ = model.transcribe(str(path), vad_filter=True)
    return _segments([{"start": item.start, "end": item.end, "text": item.text} for item in items])


def _funasr(path: Path) -> list[TranscriptSegment]:
    from funasr import AutoModel
    model = AutoModel(model="iic/SenseVoiceSmall", vad_model="fsmn-vad", disable_update=True)
    result = model.generate(input=str(path), language="auto", use_itn=True, merge_vad=True)
    segments: list[TranscriptSegment] = []
    for item in result or []:
        text = str(item.get("text", "")).strip()
        timestamps = item.get("timestamp") or []
        if text and timestamps:
            for start_end in timestamps:
                if isinstance(start_end, (list, tuple)) and len(start_end) == 2:
                    segments.append(TranscriptSegment(float(start_end[0]) / 1000, float(start_end[1]) / 1000, text))
        elif text:
            segments.append(TranscriptSegment(0, None, text))
    return segments


def transcribe_audio(path: str | Path, *, engine: Literal["mlx-whisper"] | None = None,
                     max_seconds: int | None = None) -> list[TranscriptSegment]:
    audio = Path(path)
    if not audio.is_file():
        raise IngestError("ASR_INPUT_MISSING：音频文件不存在")
    if engine == "mlx-whisper":
        if not importlib.util.find_spec("mlx_whisper"):
            raise IngestError("ASR_UNAVAILABLE：语音分流需要安装 mlx-whisper")
        try:
            segments = _mlx(audio, max_seconds=max_seconds)
        except IngestError:
            raise
        except Exception as exc:
            raise IngestError(f"ASR_FAILED：mlx-whisper 无法完成转写（{type(exc).__name__}）") from exc
        if not segments:
            raise IngestError("ASR_EMPTY：mlx-whisper 未识别出文字")
        return segments
    engines = []
    if importlib.util.find_spec("funasr"):
        engines.append(("FunASR SenseVoiceSmall", _funasr))
    if importlib.util.find_spec("mlx_whisper"):
        engines.append(("mlx-whisper", _mlx))
    if importlib.util.find_spec("faster_whisper"):
        engines.append(("faster-whisper", _faster))
    if not engines:
        raise IngestError("ASR_UNAVAILABLE：视频无可用字幕，且未安装 FunASR、mlx-whisper 或 faster-whisper")
    errors: list[str] = []
    for name, engine in engines:
        try:
            segments = engine(audio)
            if segments:
                return segments
            errors.append(f"{name} 未返回文本")
        except Exception as exc:
            errors.append(f"{name}: {str(exc)[:240]}")
    raise IngestError("ASR_FAILED：本地语音转写失败；" + "；".join(errors))
