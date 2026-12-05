"""Tests for enhanced-context translation (reference + glossary)."""

import json
from types import SimpleNamespace
from unittest.mock import patch

from videocaptioner.core.entities import SubtitleProcessData
from videocaptioner.core.translate.llm_translator import LLMTranslator
from videocaptioner.core.translate.types import TargetLanguage


def _make_translator(**kwargs) -> LLMTranslator:
    params = dict(
        thread_num=1,
        batch_num=2,
        target_language=TargetLanguage.SIMPLIFIED_CHINESE,
        model="demo",
        custom_prompt="",
        is_reflect=False,
        update_callback=None,
    )
    params.update(kwargs)
    return LLMTranslator(**params)


class TestManualGlossaryParsing:
    def test_supports_multiple_separators(self):
        text = "A=B\nC => D\nE\tF\n# comment\n\ninvalid"
        assert LLMTranslator._parse_manual_glossary(text) == {
            "A": "B",
            "C": "D",
            "E": "F",
        }

    def test_empty_text(self):
        assert LLMTranslator._parse_manual_glossary("") == {}


class TestPromptAugmentation:
    def test_disabled_returns_unchanged(self):
        translator = _make_translator(enhanced_context=False)
        assert translator._augment_prompt("BASE", {"1": "x"}) == "BASE"

    def test_includes_reference_and_hit_terms_only(self):
        translator = _make_translator(enhanced_context=True)
        translator.full_context = "1. foo\n2. bar"
        translator.glossary = {"foo": "FOO", "bar": "BAR", "unused": "X"}
        prompt = translator._augment_prompt("BASE", {"1": "foo only"})
        assert "<full_transcript_reference>" in prompt
        assert "foo => FOO" in prompt
        assert "bar => BAR" not in prompt
        assert "unused" not in prompt

    def test_no_reference_when_empty(self):
        translator = _make_translator(enhanced_context=True)
        translator.full_context = ""
        translator.glossary = {}
        assert translator._augment_prompt("BASE", {"1": "x"}) == "BASE"


class TestGlossaryExtraction:
    def test_extracts_via_llm(self):
        translator = _make_translator(enhanced_context=True)
        response = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps({"A": "甲"}))
                )
            ]
        )
        with patch(
            "videocaptioner.core.translate.llm_translator.call_llm",
            return_value=response,
        ):
            result = translator._extract_glossary(
                [SubtitleProcessData(index=1, original_text="Aです")]
            )
        assert result == {"A": "甲"}

    def test_disabled_returns_empty(self):
        translator = _make_translator(enhanced_context=False)
        assert (
            translator._extract_glossary(
                [SubtitleProcessData(index=1, original_text="A")]
            )
            == {}
        )

    def test_failure_returns_empty(self):
        translator = _make_translator(enhanced_context=True)
        with patch(
            "videocaptioner.core.translate.llm_translator.call_llm",
            side_effect=RuntimeError("boom"),
        ):
            assert (
                translator._extract_glossary(
                    [SubtitleProcessData(index=1, original_text="A")]
                )
                == {}
            )


class TestGlossaryMerge:
    def test_manual_overrides_auto(self):
        translator = _make_translator(
            enhanced_context=True, glossary_text="A=manual"
        )
        response = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps({"A": "auto", "B": "乙"}))
                )
            ]
        )
        with patch(
            "videocaptioner.core.translate.llm_translator.call_llm",
            return_value=response,
        ):
            translator._prepare_enhanced_context(
                [SubtitleProcessData(index=1, original_text="A B")]
            )
        assert translator.glossary["A"] == "manual"
        assert translator.glossary["B"] == "乙"


class TestCacheKey:
    def test_enhanced_flag_changes_key(self):
        chunk = [SubtitleProcessData(index=1, original_text="A")]
        plain = _make_translator(enhanced_context=False)._get_cache_key(chunk)
        enhanced = _make_translator(
            enhanced_context=True, glossary_text="A=B"
        )._get_cache_key(chunk)
        assert plain != enhanced
        assert ":enhanced:" in enhanced
