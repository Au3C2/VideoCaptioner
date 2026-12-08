"""Tests for the Python-backed Faster-Whisper ASR implementation."""

import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from diskcache import Cache
from pydub import AudioSegment

from videocaptioner.core.asr.faster_whisper import (
    FasterWhisperASR,
    _decode_audio_to_float32,
    _format_timestamp,
)


@pytest.fixture(autouse=True)
def isolated_asr_cache(tmp_path, monkeypatch):
    """Keep ASR cache writes out of the real user cache directory."""
    cache = Cache(str(tmp_path / "asr_cache"))
    monkeypatch.setattr(
        "videocaptioner.core.asr.base.get_asr_cache", lambda: cache
    )
    yield
    cache.close()


@pytest.fixture(autouse=True)
def _clear_model_cache():
    """Reset the process-wide model cache between tests."""
    from videocaptioner.core.asr.faster_whisper import clear_model_cache

    clear_model_cache()
    yield
    clear_model_cache()


def _silence_wav(path: Path) -> None:
    """Write a short silent WAV file to avoid ffmpeg decode warnings."""
    AudioSegment.silent(duration=100).export(path, format="wav")


class TestFormatTimestamp:
    def test_zero(self):
        assert _format_timestamp(0.0) == "00:00:00,000"

    def test_milliseconds_and_hours(self):
        assert _format_timestamp(3661.5) == "01:01:01,500"

    def test_second_rollover(self):
        assert _format_timestamp(59.9999) == "00:01:00,000"


class TestDecodeAudio:
    @pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
    def test_resamples_to_16k_mono_float32(self, tmp_path):
        audio = tmp_path / "a.wav"
        AudioSegment.silent(duration=500, frame_rate=44100).export(
            audio, format="wav"
        )

        samples = _decode_audio_to_float32(audio)

        assert samples.dtype == np.float32
        assert samples.ndim == 1
        assert samples.flags.writeable
        assert abs(len(samples) / 16000 - 0.5) < 0.05

    @pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(RuntimeError, match="ffmpeg failed to decode audio"):
            _decode_audio_to_float32(tmp_path / "missing.wav")

    def test_missing_ffmpeg_raises(self, tmp_path, monkeypatch):
        def _raise(*args, **kwargs):
            del args, kwargs
            raise FileNotFoundError("ffmpeg")

        monkeypatch.setattr(
            "videocaptioner.core.asr.faster_whisper.subprocess.run", _raise
        )
        with pytest.raises(RuntimeError, match="ffmpeg not found"):
            _decode_audio_to_float32(tmp_path / "a.wav")


class TestModelPathResolution:
    def test_uses_downloaded_model_dir(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            "videocaptioner.core.asr.faster_whisper.MODEL_PATH", tmp_path
        )
        audio = tmp_path / "a.wav"
        _silence_wav(audio)
        (tmp_path / "faster-whisper-tiny").mkdir()
        asr = FasterWhisperASR(
            audio_input=str(audio),
            faster_whisper_program="",
            whisper_model="tiny",
            model_dir=str(tmp_path),
        )
        assert asr.local_model_path == str(tmp_path / "faster-whisper-tiny")

    def test_falls_back_to_repo_id(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            "videocaptioner.core.asr.faster_whisper.MODEL_PATH", tmp_path
        )
        audio = tmp_path / "a.wav"
        _silence_wav(audio)
        asr = FasterWhisperASR(
            audio_input=str(audio),
            faster_whisper_program="",
            whisper_model="kotoba-whisper-v2.0-faster",
            model_dir=str(tmp_path),
        )
        assert asr.local_model_path == "kotoba-tech/kotoba-whisper-v2.0-faster"


class TestRunWithMockModel:
    @pytest.fixture(autouse=True)
    def _stub_audio_decode(self, monkeypatch):
        """Keep mock-model tests independent of a system ffmpeg binary."""
        monkeypatch.setattr(
            "videocaptioner.core.asr.faster_whisper._decode_audio_to_float32",
            lambda path: np.zeros(1600, dtype=np.float32),
        )

    def test_run_produces_srt(self, tmp_path, monkeypatch):
        fake_audio = tmp_path / "a.wav"
        _silence_wav(fake_audio)

        class FakeModel:
            def transcribe(self, audio, **kwargs):
                assert isinstance(audio, np.ndarray)
                assert audio.dtype == np.float32
                assert audio.ndim == 1
                segments = [
                    SimpleNamespace(start=0.0, end=1.5, text=" hello "),
                    SimpleNamespace(start=1.5, end=3.0, text="world"),
                ]
                info = SimpleNamespace(duration=3.0)
                return iter(segments), info

        monkeypatch.setattr(FasterWhisperASR, "_load_model", lambda self: FakeModel())
        asr = FasterWhisperASR(
            audio_input=str(fake_audio),
            faster_whisper_program="",
            whisper_model="tiny",
            model_dir=str(tmp_path),
        )
        srt = asr.run()
        assert len(srt.segments) == 2
        assert srt.segments[0].text == "hello"
        assert srt.segments[1].text == "world"

    def test_word_timestamps(self, tmp_path, monkeypatch):
        audio = tmp_path / "a.wav"
        _silence_wav(audio)

        class FakeModel:
            def transcribe(self, audio_path, **kwargs):
                assert kwargs["word_timestamps"] is True
                word1 = SimpleNamespace(start=0.0, end=0.5, word="hello ")
                word2 = SimpleNamespace(start=0.5, end=1.0, word="world")
                seg = SimpleNamespace(
                    start=0.0, end=1.0, text="hello world", words=[word1, word2]
                )
                return iter([seg]), SimpleNamespace(duration=1.0)

        monkeypatch.setattr(FasterWhisperASR, "_load_model", lambda self: FakeModel())
        asr = FasterWhisperASR(
            audio_input=str(audio),
            faster_whisper_program="",
            whisper_model="tiny",
            model_dir=str(tmp_path),
            need_word_time_stamp=True,
        )
        srt = asr.run()
        assert len(srt.segments) == 2
        assert srt.segments[0].text == "hello"
        assert srt.segments[1].text == "world"

    def test_vad_parameters_passed(self, tmp_path, monkeypatch):
        audio = tmp_path / "a.wav"
        _silence_wav(audio)
        captured = {}

        class FakeModel:
            def transcribe(self, audio_path, **kwargs):
                captured.update(kwargs)
                seg = SimpleNamespace(start=0.0, end=1.0, text="hi")
                return iter([seg]), SimpleNamespace(duration=1.0)

        monkeypatch.setattr(FasterWhisperASR, "_load_model", lambda self: FakeModel())
        asr = FasterWhisperASR(
            audio_input=str(audio),
            faster_whisper_program="",
            whisper_model="tiny",
            model_dir=str(tmp_path),
            vad_filter=True,
            vad_threshold=0.6,
            language="ja",
            prompt="prompt",
        )
        asr.run()
        assert captured["vad_filter"] is True
        assert captured["vad_parameters"] == {"threshold": 0.6}
        assert captured["language"] == "ja"
        assert captured["initial_prompt"] == "prompt"

    def test_sentence_splitting(self, tmp_path, monkeypatch):
        audio = tmp_path / "a.wav"
        _silence_wav(audio)

        class FakeModel:
            def transcribe(self, audio_path, **kwargs):
                seg = SimpleNamespace(start=0.0, end=2.0, text="aaaa，bbbb。cccc")
                return iter([seg]), SimpleNamespace(duration=2.0)

        monkeypatch.setattr(FasterWhisperASR, "_load_model", lambda self: FakeModel())
        asr = FasterWhisperASR(
            audio_input=str(audio),
            faster_whisper_program="",
            whisper_model="tiny",
            model_dir=str(tmp_path),
            sentence=True,
            max_line_width=5,
        )
        asr.need_word_time_stamp = False
        asr.max_line_width = 5
        srt = asr.run()
        assert len(srt.segments) == 3
        assert srt.segments[0].text == "aaaa，"
        assert srt.segments[1].text == "bbbb。"
        assert srt.segments[2].text == "cccc"


class TestLoadModel:
    def test_device_mapping(self, tmp_path, monkeypatch):
        captured = {}

        class FakeWhisperModel:
            def __init__(self, path, device, compute_type):
                captured["device"] = device
                captured["compute_type"] = compute_type

        monkeypatch.setitem(
            sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=FakeWhisperModel)
        )
        audio = tmp_path / "a.wav"
        _silence_wav(audio)

        for device, expected_device, expected_compute in [
            ("cuda", "cuda", "float16"),
            ("cpu", "cpu", "int8"),
            ("auto", "auto", "int8"),
        ]:
            asr = FasterWhisperASR(
                audio_input=str(audio),
                faster_whisper_program="",
                whisper_model="tiny",
                model_dir=str(tmp_path),
                device=device,
            )
            asr._load_model()
            assert captured["device"] == expected_device
            assert captured["compute_type"] == expected_compute

    def test_model_is_reused_across_instances(self, tmp_path, monkeypatch):
        created = []

        class FakeWhisperModel:
            def __init__(self, path, device, compute_type):
                created.append((path, device, compute_type))

        monkeypatch.setitem(
            sys.modules,
            "faster_whisper",
            SimpleNamespace(WhisperModel=FakeWhisperModel),
        )
        audio = tmp_path / "a.wav"
        _silence_wav(audio)

        first = FasterWhisperASR(
            audio_input=str(audio),
            faster_whisper_program="",
            whisper_model="tiny",
            model_dir=str(tmp_path),
            device="cpu",
        )
        second = FasterWhisperASR(
            audio_input=str(audio),
            faster_whisper_program="",
            whisper_model="tiny",
            model_dir=str(tmp_path),
            device="cpu",
        )
        assert first._load_model() is second._load_model()
        assert len(created) == 1
