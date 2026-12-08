import hashlib
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from videocaptioner.config import MODEL_PATH

from ..utils.logger import setup_logger
from .asr_data import ASRData, ASRDataSeg
from .base import BaseASR
from .status import ASRStatus

logger = setup_logger("faster_whisper")


# Repository id used when a short model name is not found locally.
MODEL_REPO_IDS = {
    "kotoba-whisper-v2.0-faster": "kotoba-tech/kotoba-whisper-v2.0-faster",
}

# Process-wide model cache so batch jobs reuse the loaded CTranslate2 model
# instead of reloading it (and reallocating GPU memory) for every file.
_MODEL_CACHE: Dict[Tuple[str, str, str], Any] = {}
_MODEL_CACHE_LOCK = threading.Lock()
_MODEL_CACHE_MAX = 1


def _get_or_create_model(model_path: str, device: str, compute_type: str) -> Any:
    """Return a cached WhisperModel for the given path/device/compute type."""
    key = (model_path, device, compute_type)
    with _MODEL_CACHE_LOCK:
        cached = _MODEL_CACHE.get(key)
        if cached is not None:
            logger.info(
                "ASR model cache hit: %s device=%s compute=%s",
                model_path,
                device,
                compute_type,
            )
            return cached
        from faster_whisper import WhisperModel

        logger.info(
            "ASR model cache miss, loading: %s device=%s compute=%s",
            model_path,
            device,
            compute_type,
        )
        model = WhisperModel(model_path, device=device, compute_type=compute_type)
        if len(_MODEL_CACHE) >= _MODEL_CACHE_MAX:
            _MODEL_CACHE.clear()
        _MODEL_CACHE[key] = model
        return model


def clear_model_cache() -> None:
    """Release cached models (used by tests and explicit cleanup)."""
    with _MODEL_CACHE_LOCK:
        models = list(_MODEL_CACHE.values())
        _MODEL_CACHE.clear()
    # CTranslate2 frees native buffers when the model is garbage collected.
    del models


def _decode_audio_to_float32(audio_path: Path) -> Any:
    """Decode an audio file to 16 kHz mono float32 samples using ffmpeg.

    faster-whisper's PyAV-based decoder is excluded from the desktop bundle to
    avoid shipping a second FFmpeg stack next to the bundled ffmpeg binary.
    ffmpeg performs the same conversion, and WhisperModel.transcribe() accepts
    the resulting array directly.
    """
    import numpy as np

    cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(audio_path),
        # Match PyAV's container.decode(audio=0) stream selection.
        "-map",
        "0:a:0",
        "-vn",
        "-f",
        "f32le",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-",
    ]
    creationflags = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    )
    try:
        result = subprocess.run(
            cmd, capture_output=True, creationflags=creationflags, check=False
        )
    except FileNotFoundError as exc:
        raise RuntimeError(
            "ffmpeg not found; install ffmpeg or use the packaged desktop build"
        ) from exc
    if result.returncode != 0:
        detail = (result.stderr or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg failed to decode audio: {detail}")
    # copy() keeps the samples writable; faster-whisper may normalize in place.
    return np.frombuffer(result.stdout, dtype=np.float32).copy()


def _format_timestamp(seconds: float) -> str:
    """Format seconds as an SRT timestamp."""
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int(round((seconds - int(seconds)) * 1000))
    if millis == 1000:
        millis = 0
        secs += 1
    if secs == 60:
        secs = 0
        minutes += 1
    if minutes == 60:
        minutes = 0
        hours += 1
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _split_segment_text(text: str, max_width: int) -> List[str]:
    """Split a long segment into lines, preferring punctuation boundaries."""
    if len(text) <= max_width:
        return [text]
    parts: List[str] = []
    current = ""
    for char in text:
        current += char
        if len(current) >= max_width and char in "，。！？；、,.!?;: ":
            parts.append(current.strip())
            current = ""
    if current.strip():
        parts.append(current.strip())
    # If punctuation produced no split, fall back to a hard character split.
    if len(parts) == 1 and len(parts[0]) > max_width:
        parts = [
            text[i : i + max_width].strip() for i in range(0, len(text), max_width)
        ]
    return [p for p in parts if p]


class FasterWhisperASR(BaseASR):
    """Faster-Whisper local ASR implementation.

    Runs a local CTranslate2 Whisper model through the Python faster-whisper
    API. Supports CPU/CUDA acceleration and both standard and distilled models.
    """

    def __init__(
        self,
        audio_input: Union[str, bytes],
        faster_whisper_program: str,
        whisper_model: str,
        model_dir: str,
        language: str = "zh",
        device: str = "cpu",
        output_dir: Optional[str] = None,
        output_format: str = "srt",
        use_cache: bool = False,
        need_word_time_stamp: bool = False,
        # VAD 相关参数
        vad_filter: bool = True,
        vad_threshold: float = 0.4,
        vad_method: str = "",  # https://github.com/Purfview/whisper-standalone-win/discussions/231
        # 音频处理
        ff_mdx_kim2: bool = False,
        # 文本处理参数
        one_word: int = 0,
        sentence: bool = False,
        max_line_width: int = 100,
        max_line_count: int = 1,
        max_comma: int = 20,
        max_comma_cent: int = 50,
        prompt: Optional[str] = None,
    ):
        super().__init__(audio_input, use_cache)

        # Resolve the model location. If a directory named
        # "faster-whisper-<model>" exists under the model root, use it;
        # otherwise fall back to the name itself so faster-whisper can
        # resolve it as a Hugging Face repo id.
        self.model_name = whisper_model
        model_root = Path(model_dir) if model_dir else MODEL_PATH
        candidate = model_root / f"faster-whisper-{whisper_model}"
        if candidate.is_dir():
            self.local_model_path = str(candidate)
        elif Path(whisper_model).is_dir():
            self.local_model_path = whisper_model
        else:
            # Fall back to the known Hugging Face repo id when available.
            self.local_model_path = MODEL_REPO_IDS.get(whisper_model, whisper_model)

        # Attach to the model so the model can be loaded lazily on first run.
        self.model = None
        self.need_word_time_stamp = need_word_time_stamp
        self.language = language
        self.device = device
        self.output_dir = output_dir
        self.output_format = output_format

        # VAD 参数
        self.vad_filter = vad_filter
        self.vad_threshold = vad_threshold
        self.vad_method = vad_method

        # 音频处理参数
        self.ff_mdx_kim2 = ff_mdx_kim2

        # 文本处理参数
        self.one_word = one_word
        self.sentence = sentence
        self.max_line_width = max_line_width
        self.max_line_count = max_line_count
        self.max_comma = max_comma
        self.max_comma_cent = max_comma_cent
        self.prompt = prompt

        self.process = None

        # 断句宽度：仅当调用方未显式指定（使用默认值 100）时按语言设定。
        if max_line_width == 100:
            self.max_line_width = 30 if self.language in ["zh", "ja", "ko"] else 90

        # 断句选项
        if self.need_word_time_stamp:
            self.one_word = 1
        else:
            self.one_word = 0
            self.sentence = True

    def _make_segments(self, resp_data: str) -> List[ASRDataSeg]:
        asr_data = ASRData.from_srt(resp_data)

        # 幻觉文本关键词列表
        hallucination_keywords = [
            "请不吝点赞 订阅 转发",
            "打赏支持明镜",
        ]
        # 过滤掉音乐标记和幻觉文本
        filtered_segments = []
        for seg in asr_data.segments:
            text = seg.text.strip()

            # 跳过音乐标记
            if text.startswith(("【", "[", "(", "（")):
                continue

            # 跳过包含幻觉关键词的文本
            if any(keyword in text for keyword in hallucination_keywords):
                continue

            filtered_segments.append(seg)

        return filtered_segments

    def _load_model(self) -> Any:
        """Load the CTranslate2 model, reusing the process-wide cache."""
        if self.model is None:
            device = self.device
            compute_type = "float16" if self.device == "cuda" else "int8"
            self.model = _get_or_create_model(
                self.local_model_path, device, compute_type
            )
        return self.model

    def _run(
        self, callback: Optional[Callable[[int, str], None]] = None, **kwargs: Any
    ) -> str:
        if callback is None:

            def callback(x, y):
                pass

        if self.ff_mdx_kim2:
            logger.warning(
                "Vocal extraction (ff_mdx_kim2) is not supported by the Python "
                "faster-whisper backend; ignoring it."
            )
        if self.vad_filter and self.vad_method:
            logger.warning(
                "Custom VAD method '%s' is not supported by the Python "
                "faster-whisper backend; using the built-in Silero VAD.",
                self.vad_method,
            )

        with tempfile.TemporaryDirectory() as temp_path:
            wav_path = Path(temp_path) / "audio.wav"
            if isinstance(self.audio_input, str):
                shutil.copy2(self.audio_input, wav_path)
            elif self.file_binary:
                wav_path.write_bytes(self.file_binary)
            else:
                raise ValueError("No audio data available")

            callback(*ASRStatus.TRANSCRIBING.with_progress(5))
            model = self._load_model()
            audio = _decode_audio_to_float32(wav_path)

            vad_parameters = None
            if self.vad_filter:
                vad_parameters = {"threshold": self.vad_threshold}

            segments, info = model.transcribe(
                audio,
                language=self.language or None,
                vad_filter=self.vad_filter,
                vad_parameters=vad_parameters,
                word_timestamps=self.need_word_time_stamp,
                initial_prompt=self.prompt or None,
                # Distilled models such as kotoba-whisper recommend disabling
                # conditioning on previous text to avoid hallucination loops.
                condition_on_previous_text=False,
            )

            srt_lines: List[str] = []
            index = 1
            for segment in segments:
                if self.need_word_time_stamp and getattr(segment, "words", None):
                    for word in segment.words:
                        srt_lines.append(
                            f"{index}\n{_format_timestamp(word.start)} --> "
                            f"{_format_timestamp(word.end)}\n{word.word.strip()}\n"
                        )
                        index += 1
                else:
                    text = segment.text.strip()
                    if self.sentence and text:
                        text_lines = _split_segment_text(text, self.max_line_width)
                    else:
                        text_lines = [text]
                    duration = segment.end - segment.start
                    for j, line in enumerate(text_lines):
                        seg_start = segment.start + duration * j / len(text_lines)
                        seg_end = segment.start + duration * (j + 1) / len(text_lines)
                        srt_lines.append(
                            f"{index}\n{_format_timestamp(seg_start)} --> "
                            f"{_format_timestamp(seg_end)}\n{line}\n"
                        )
                        index += 1
                if info.duration:
                    progress = min(95, int(5 + (segment.end / info.duration) * 90))
                    callback(progress, f"{progress}%")

            callback(*ASRStatus.COMPLETED.callback_tuple())
            return "\n".join(srt_lines)

    def _get_key(self) -> str:
        """Generate the cache key."""
        key = "|".join(
            [
                self.local_model_path,
                self.language or "",
                self.device,
                str(self.vad_filter),
                f"{self.vad_threshold:.2f}",
                self.prompt or "",
                str(self.need_word_time_stamp),
                str(self.sentence),
                str(self.max_line_width),
            ]
        )
        cmd_hash = hashlib.md5(key.encode()).hexdigest()
        return f"{self.crc32_hex}-{cmd_hash}"
