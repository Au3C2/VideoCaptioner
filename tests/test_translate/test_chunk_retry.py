"""Tests for batch-splitting retry on translation failures."""

import pytest
from diskcache import Cache

from videocaptioner.core.entities import SubtitleProcessData
from videocaptioner.core.translate.base import BaseTranslator
from videocaptioner.core.translate.llm_translator import ContentFilteredError
from videocaptioner.core.translate.types import TargetLanguage


@pytest.fixture(autouse=True)
def isolated_translate_cache(tmp_path, monkeypatch):
    from videocaptioner.core.translate import base as translate_base

    cache = Cache(str(tmp_path / "translate_cache"))
    monkeypatch.setattr(translate_base, "get_translate_cache", lambda: cache)
    yield
    cache.close()


class FakeTranslator(BaseTranslator):
    """Translator that fails for chunks larger than ``max_ok_size``."""

    def __init__(self, max_ok_size: int):
        super().__init__(
            thread_num=1,
            batch_num=10,
            target_language=TargetLanguage.SIMPLIFIED_CHINESE,
            update_callback=None,
        )
        self.max_ok_size = max_ok_size
        self.calls = []

    def _translate_chunk(self, chunk):
        self.calls.append(len(chunk))
        if len(chunk) > self.max_ok_size:
            raise RuntimeError("chunk too large")
        for item in chunk:
            item.translated_text = item.original_text.upper()
        return chunk


def _chunk(size: int):
    return [
        SubtitleProcessData(index=i, original_text=f"t{i}")
        for i in range(1, size + 1)
    ]


class SelectiveFailTranslator(FakeTranslator):
    """Translator that only fails when the chunk contains item 17."""

    def __init__(self):
        super().__init__(max_ok_size=10**9)

    def _translate_chunk(self, chunk):
        self.calls.append(len(chunk))
        if any(item.index == 17 for item in chunk):
            raise RuntimeError("item 17 fails")
        for item in chunk:
            item.translated_text = item.original_text.upper()
        return chunk


class ContentFilteredTranslator(FakeTranslator):
    """Translator that raises ContentFilteredError until single items."""

    def __init__(self):
        super().__init__(max_ok_size=1)

    def _translate_chunk(self, chunk):
        self.calls.append(len(chunk))
        if len(chunk) > 1:
            raise ContentFilteredError("blocked")
        for item in chunk:
            item.translated_text = item.original_text.upper()
        return chunk


class TestSplitRetry:
    def test_splits_until_success(self):
        translator = FakeTranslator(max_ok_size=2)
        result = translator._safe_translate_chunk(_chunk(4))
        assert len(result) == 4
        assert all(item.translated_text for item in result)
        assert translator.calls == [4, 2, 2]

    def test_single_item_failure_returns_untranslated(self):
        translator = FakeTranslator(max_ok_size=0)
        result = translator._safe_translate_chunk(_chunk(2))
        assert len(result) == 2
        assert all(not item.translated_text for item in result)

    def test_partial_success_is_kept(self):
        translator = SelectiveFailTranslator()
        result = translator._safe_translate_chunk(_chunk(20))
        failed = [item.index for item in result if not item.translated_text]
        assert failed == [17]

    def test_content_filtered_error_splits_to_single_items(self):
        translator = ContentFilteredTranslator()
        result = translator._safe_translate_chunk(_chunk(2))
        assert translator.calls == [2, 1, 1]
        assert all(item.translated_text for item in result)

    def test_successful_subchunks_are_cached(self):
        first = FakeTranslator(max_ok_size=2)
        first._safe_translate_chunk(_chunk(4))

        second = FakeTranslator(max_ok_size=2)
        second._cache = first._cache
        second._safe_translate_chunk(_chunk(4))

        # The oversized top-level chunk is retried, but both halves hit cache.
        assert second.calls == [4]

    def test_no_split_when_stopped(self):
        translator = FakeTranslator(max_ok_size=2)
        translator.is_running = False
        with pytest.raises(RuntimeError):
            translator._safe_translate_chunk(_chunk(4))
        assert translator.calls == [4]
