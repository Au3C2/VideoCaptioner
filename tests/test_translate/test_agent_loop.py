"""Tests for the LLM agent loop validation and truncation handling."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from videocaptioner.core.translate.llm_translator import LLMTranslator
from videocaptioner.core.translate.types import TargetLanguage


def _translator() -> LLMTranslator:
    return LLMTranslator(
        thread_num=1,
        batch_num=10,
        target_language=TargetLanguage.SIMPLIFIED_CHINESE,
        model="demo",
        custom_prompt="",
        is_reflect=False,
        update_callback=None,
    )


def _response(content: str, finish_reason: str = "stop"):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content),
                finish_reason=finish_reason,
            )
        ]
    )


class TestAgentLoop:
    def test_returns_valid_result(self):
        translator = _translator()
        with patch(
            "videocaptioner.core.translate.llm_translator.call_llm",
            return_value=_response('{"1": "a", "2": "b"}'),
        ):
            result = translator._agent_loop("sys", {"1": "x", "2": "y"})
        assert result == {"1": "a", "2": "b"}

    def test_truncated_response_raises(self):
        translator = _translator()
        with patch(
            "videocaptioner.core.translate.llm_translator.call_llm",
            return_value=_response('{"1": "a"}', finish_reason="length"),
        ):
            with pytest.raises(RuntimeError, match="truncated"):
                translator._agent_loop("sys", {"1": "x", "2": "y"})

    def test_incomplete_result_raises_after_attempts(self):
        translator = _translator()
        with patch(
            "videocaptioner.core.translate.llm_translator.call_llm",
            return_value=_response('{"1": "a"}'),
        ) as mocked:
            with pytest.raises(RuntimeError, match="incomplete"):
                translator._agent_loop("sys", {"1": "x", "2": "y"})
        assert mocked.call_count == translator.MAX_STEPS
