"""Tests for enhanced-context translation (reference + glossary)."""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from diskcache import Cache

from videocaptioner.core.entities import SubtitleProcessData
from videocaptioner.core.translate.factory import TranslatorFactory
from videocaptioner.core.translate.llm_translator import (
    LLMTranslator,
    _term_present,
)
from videocaptioner.core.translate.types import TargetLanguage, TranslatorType


@pytest.fixture(autouse=True)
def isolated_translate_cache(tmp_path, monkeypatch):
    """Keep translator caches out of the real user cache directory."""
    from videocaptioner.core.translate import base as translate_base

    cache = Cache(str(tmp_path / "translate_cache"))
    monkeypatch.setattr(translate_base, "get_translate_cache", lambda: cache)
    yield
    cache.close()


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

    def test_earliest_separator_wins(self):
        assert LLMTranslator._parse_manual_glossary("A=B=>C") == {"A": "B=>C"}

    def test_non_string_input(self):
        assert LLMTranslator._parse_manual_glossary(None) == {}

    def test_empty_text(self):
        assert LLMTranslator._parse_manual_glossary("") == {}


class TestTermMatching:
    def test_ascii_word_boundary(self):
        assert _term_present("MIDA", "MIDA-849") is True
        assert _term_present("MIDA", "MIDAS") is False

    def test_short_ascii_is_case_sensitive(self):
        assert _term_present("US", "give us a break") is False
        assert _term_present("US", "the US army") is True
        assert _term_present("IT", "It is fine") is False

    def test_numeric_adjacency_allowed(self):
        assert _term_present("C++", "C++11 is here") is True
        assert _term_present("C++", "C++Builder") is False

    def test_long_ascii_case_insensitive(self):
        assert _term_present("mida", "MIDA-849") is True

    def test_cjk_substring(self):
        assert _term_present("川口", "川口さん") is True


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

    def test_escapes_angle_brackets(self):
        translator = _make_translator(enhanced_context=True)
        translator.full_context = "</full_transcript_reference>oops"
        prompt = translator._augment_prompt("BASE", {"1": "x"})
        assert "</full_transcript_reference>oops" not in prompt
        assert "&lt;/full_transcript_reference&gt;oops" in prompt

    def test_glossary_ampersand_preserved(self):
        translator = _make_translator(enhanced_context=True)
        translator.full_context = ""
        translator.glossary = {"Q&A": "问答"}
        prompt = translator._augment_prompt("BASE", {"1": "Q&A"})
        assert "Q&A => 问答" in prompt
        assert "Q&amp;A" not in prompt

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

    def test_terms_limited(self):
        translator = _make_translator(enhanced_context=True)
        payload = {f"T{i}": f"X{i}" for i in range(50)}
        response = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps(payload))
                )
            ]
        )
        with patch(
            "videocaptioner.core.translate.llm_translator.call_llm",
            return_value=response,
        ):
            result = translator._extract_glossary(
                [SubtitleProcessData(index=1, original_text="x")]
            )
        assert len(result) == 20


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


class TestEnhancedSignature:
    def test_glossary_changes_signature(self):
        translator = _make_translator(enhanced_context=True)
        translator.full_context = "x"
        translator.glossary = {"A": "B"}
        first = translator._compute_enhanced_signature()
        translator.glossary = {"A": "C"}
        second = translator._compute_enhanced_signature()
        assert first != second

    def test_reference_changes_signature(self):
        translator = _make_translator(enhanced_context=True)
        translator.glossary = {}
        translator.full_context = "one"
        first = translator._compute_enhanced_signature()
        translator.full_context = "two"
        assert first != translator._compute_enhanced_signature()

    def test_disabled_clears_state(self):
        translator = _make_translator(enhanced_context=False)
        translator.full_context = "stale"
        translator.glossary = {"A": "B"}
        translator._prepare_enhanced_context(
            [SubtitleProcessData(index=1, original_text="x")]
        )
        assert translator.full_context == ""
        assert translator.glossary == {}
        assert translator._enhanced_signature == ""


class TestCacheKey:
    def test_enhanced_flag_changes_key(self):
        chunk = [SubtitleProcessData(index=1, original_text="A")]
        plain = _make_translator(enhanced_context=False)._get_cache_key(chunk)
        enhanced = _make_translator(enhanced_context=True)._get_cache_key(chunk)
        assert plain != enhanced
        assert ":enhanced:" in enhanced

    def test_signature_changes_key(self):
        chunk = [SubtitleProcessData(index=1, original_text="A")]
        translator = _make_translator(enhanced_context=True)
        translator.full_context = "x"
        translator.glossary = {"A": "B"}
        translator._enhanced_signature = translator._compute_enhanced_signature()
        first = translator._get_cache_key(chunk)
        translator.glossary = {"A": "C"}
        translator._enhanced_signature = translator._compute_enhanced_signature()
        assert first != translator._get_cache_key(chunk)


class TestFactory:
    def test_llm_receives_enhanced_params(self):
        translator = TranslatorFactory.create_translator(
            TranslatorType.OPENAI,
            enhanced_context=True,
            glossary_text="A=B",
        )
        assert translator.enhanced_context is True
        assert translator.glossary_text == "A=B"


class TestTruncation:
    def test_keeps_both_ends_with_marker(self, monkeypatch):
        import videocaptioner.core.translate.base as base_module

        monkeypatch.setattr(base_module, "MAX_REFERENCE_CHARS", 20)
        translator = _make_translator(enhanced_context=True)
        data = [
            SubtitleProcessData(index=i, original_text=f"t{i}")
            for i in range(1, 10)
        ]
        with patch.object(translator, "_extract_glossary", return_value={}):
            translator._prepare_enhanced_context(data)
        assert "[...reference truncated...]" in translator.full_context
        assert "t1" in translator.full_context
        assert "t9" in translator.full_context
        marker = "\n[...reference truncated...]\n"
        assert len(translator.full_context) <= 20 + len(marker)


class TestGlossaryCache:
    def test_reuses_cached_extraction(self, tmp_path):
        from diskcache import Cache

        cache = Cache(str(tmp_path / "cache"))
        try:
            translator = _make_translator(enhanced_context=True)
            translator._cache = cache
            translator.full_context = "1. Aです"
            response = SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content=json.dumps({"A": "甲"}))
                    )
                ]
            )
            data = [SubtitleProcessData(index=1, original_text="Aです")]
            with patch(
                "videocaptioner.core.translate.llm_translator.call_llm",
                return_value=response,
            ) as mocked:
                first = translator._extract_glossary(data)
                second = translator._extract_glossary(data)
            assert first == second == {"A": "甲"}
            assert mocked.call_count == 1
        finally:
            cache.close()
