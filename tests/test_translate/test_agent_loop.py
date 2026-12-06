"""Tests for the LLM agent loop validation and truncation handling."""

from types import SimpleNamespace
from unittest.mock import patch

import httpx
import openai
import pytest

from videocaptioner.core.translate.llm_translator import (
    CONTENT_FILTER_REFUSAL,
    ContentFilteredError,
    LLMTranslator,
)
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


class TestUntranslatedDetection:
    def _translator(self, target=TargetLanguage.SIMPLIFIED_CHINESE) -> LLMTranslator:
        return LLMTranslator(
            thread_num=1,
            batch_num=10,
            target_language=target,
            model="demo",
            custom_prompt="",
            is_reflect=False,
            update_callback=None,
        )

    def test_copied_japanese_is_invalid(self):
        translator = self._translator()
        valid, error = translator._validate_llm_response(
            {"1": "えばいくそこ"}, {"1": "えばいくそこ"}
        )
        assert valid is False
        assert "Untranslated" in error

    def test_translated_text_is_valid(self):
        translator = self._translator()
        valid, _ = translator._validate_llm_response(
            {"1": "我说了啊"}, {"1": "えばいくそこ"}
        )
        assert valid is True

    def test_glossary_term_allowed_to_stay_same(self):
        translator = self._translator()
        translator.glossary = {"えば": "えば"}
        valid, _ = translator._validate_llm_response(
            {"1": "えば"}, {"1": "えば"}
        )
        assert valid is True

    def test_japanese_target_not_flagged(self):
        translator = self._translator(TargetLanguage.JAPANESE)
        valid, _ = translator._validate_llm_response(
            {"1": "えばいくそこ"}, {"1": "えばいくそこ"}
        )
        assert valid is True

    def test_empty_translation_is_invalid(self):
        translator = self._translator()
        valid, _ = translator._validate_llm_response(
            {"1": ""}, {"1": "えばいくそこ"}
        )
        assert valid is False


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

    def test_truncated_with_complete_keys_raises(self):
        translator = _translator()
        with patch(
            "videocaptioner.core.translate.llm_translator.call_llm",
            return_value=_response('{"1": "a", "2": "b"}', finish_reason="length"),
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

    def test_filtered_response_with_complete_json_is_recovered(self):
        translator = _translator()
        content = f'{{"1": "译", "2": "文"}}\n{CONTENT_FILTER_REFUSAL}\n'
        with patch(
            "videocaptioner.core.translate.llm_translator.call_llm",
            return_value=_response(content, finish_reason="content_filter"),
        ) as mocked:
            result = translator._agent_loop("sys", {"1": "x", "2": "y"})
        assert result == {"1": "译", "2": "文"}
        assert mocked.call_count == 1

    def test_filtered_response_with_curly_apostrophe_is_recovered(self):
        translator = _translator()
        content = '{"1": "译", "2": "文"}\nSorry, I can\u2019t respond to this question.\n'
        with patch(
            "videocaptioner.core.translate.llm_translator.call_llm",
            return_value=_response(content, finish_reason="content_filter"),
        ) as mocked:
            result = translator._agent_loop("sys", {"1": "x", "2": "y"})
        assert result == {"1": "译", "2": "文"}
        assert mocked.call_count == 1

    def test_filtered_response_with_truncated_json_fails_immediately(self):
        translator = _translator()
        content = f'{{"1": "译"\n{CONTENT_FILTER_REFUSAL}\n'
        with patch(
            "videocaptioner.core.translate.llm_translator.call_llm",
            return_value=_response(content, finish_reason="content_filter"),
        ) as mocked:
            with pytest.raises(ContentFilteredError, match="blocked"):
                translator._agent_loop("sys", {"1": "x", "2": "y"})
        assert mocked.call_count == 1

    def test_refusal_field_without_filter_reason_fails_immediately(self):
        translator = _translator()
        response = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content='{"1": "译"', refusal="blocked"),
                    finish_reason="stop",
                )
            ]
        )
        with patch(
            "videocaptioner.core.translate.llm_translator.call_llm",
            return_value=response,
        ) as mocked:
            with pytest.raises(ContentFilteredError, match="blocked"):
                translator._agent_loop("sys", {"1": "x", "2": "y"})
        assert mocked.call_count == 1


class TestErrorClassification:
    def test_rate_limit_not_retryable(self):
        request = httpx.Request("POST", "http://localhost/v1/chat/completions")
        response = httpx.Response(429, request=request)
        error = openai.RateLimitError("limited", response=response, body=None)
        translator = _translator()
        assert translator._is_retryable_chunk_error(error) is False

    def test_truncation_error_is_retryable(self):
        translator = _translator()
        assert (
            translator._is_retryable_chunk_error(RuntimeError("truncated")) is True
        )

    def test_content_filtered_error_is_retryable(self):
        translator = _translator()
        assert (
            translator._is_retryable_chunk_error(ContentFilteredError("blocked"))
            is True
        )
