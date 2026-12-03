"""Tests for Faster-Whisper model configuration resolution."""

from videocaptioner.cli.commands import transcribe as transcribe_cmd
from videocaptioner.cli.commands.transcribe import _resolve_faster_whisper_model_dir
from videocaptioner.core.entities import FasterWhisperModelEnum


class TestFasterWhisperModelEnum:
    def test_kotoba_model_is_registered(self):
        model = next(
            (
                member
                for member in FasterWhisperModelEnum
                if member.value == "kotoba-whisper-v2.0-faster"
            ),
            None,
        )
        assert model is FasterWhisperModelEnum.KOTOBA_WHISPER_V2_FASTER


class TestResolveModelDir:
    def test_explicit_config_value_wins(self, monkeypatch, tmp_path):
        monkeypatch.setattr(transcribe_cmd, "MODEL_PATH", tmp_path)
        config = {"transcribe": {"faster_whisper": {"model_dir": "/custom/models"}}}
        assert _resolve_faster_whisper_model_dir(config, "tiny") == "/custom/models"

    def test_project_root_when_model_present(self, monkeypatch, tmp_path):
        monkeypatch.setattr(transcribe_cmd, "MODEL_PATH", tmp_path)
        (tmp_path / "faster-whisper-tiny").mkdir()
        config = {"transcribe": {"faster_whisper": {"model_dir": ""}}}
        assert _resolve_faster_whisper_model_dir(config, "tiny") == str(tmp_path)

    def test_legacy_none_when_model_absent(self, monkeypatch, tmp_path):
        monkeypatch.setattr(transcribe_cmd, "MODEL_PATH", tmp_path)
        config = {"transcribe": {"faster_whisper": {"model_dir": ""}}}
        assert _resolve_faster_whisper_model_dir(config, "tiny") is None

    def test_none_without_model_name(self, monkeypatch, tmp_path):
        monkeypatch.setattr(transcribe_cmd, "MODEL_PATH", tmp_path)
        config = {"transcribe": {"faster_whisper": {"model_dir": ""}}}
        assert _resolve_faster_whisper_model_dir(config, None) is None
