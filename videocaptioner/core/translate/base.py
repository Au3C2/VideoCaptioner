"""翻译器基类"""

import atexit
import hashlib
import json
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Dict, List, Optional

from videocaptioner.core.asr.asr_data import ASRData, ASRDataSeg
from videocaptioner.core.entities import SubtitleProcessData
from videocaptioner.core.translate.types import TargetLanguage
from videocaptioner.core.utils.cache import generate_cache_key, get_translate_cache
from videocaptioner.core.utils.logger import setup_logger

logger = setup_logger("subtitle_translator")

# Upper bound for the read-only transcript reference injected into each batch.
# Keeps requests within model context windows for high-text-volume videos.
MAX_REFERENCE_CHARS = 30000
MAX_MANUAL_GLOSSARY_TERMS = 200


class BaseTranslator(ABC):
    """翻译器基类"""

    def __init__(
        self,
        thread_num: int,
        batch_num: int,
        target_language: TargetLanguage,
        update_callback: Optional[Callable],
        enhanced_context: bool = False,
        glossary_text: str = "",
    ):
        self.thread_num = thread_num
        self.batch_num = batch_num
        self.target_language = target_language
        self.is_running = True
        self.update_callback = update_callback
        self.executor = None
        self._cache = get_translate_cache()

        # Enhanced-context state (full transcript reference + glossary).
        self.enhanced_context = enhanced_context
        self.glossary_text = glossary_text or ""
        self.full_context = ""
        self.glossary: Dict[str, str] = {}
        self._enhanced_signature = ""

        if batch_num > 30:
            logger.warning(
                "Translation batch size %d is large; model responses may be "
                "truncated. Consider 10-20.",
                batch_num,
            )

        self._init_thread_pool()

    def _init_thread_pool(self):
        """初始化线程池"""
        self.executor = ThreadPoolExecutor(max_workers=self.thread_num)
        atexit.register(self.stop)

    def translate_subtitle(self, subtitle_data: ASRData) -> ASRData:
        """翻译字幕文件"""
        try:
            asr_data = subtitle_data

            # 将ASRData转换为SubtitleProcessData列表
            translate_data_list = [
                SubtitleProcessData(index=i, original_text=seg.text)
                for i, seg in enumerate(asr_data.segments, 1)
            ]

            # 准备增强上下文（全文参考 + 术语表）
            self._prepare_enhanced_context(translate_data_list)

            # 分批处理字幕
            chunks = self._split_chunks(translate_data_list)

            # 多线程翻译
            translated_list = self._parallel_translate(chunks)

            # 设置Subtitle segment的翻译文本
            new_segments = self._set_segments_translated_text(
                asr_data.segments, translated_list
            )

            return ASRData(new_segments)
        except Exception as e:
            logger.error(f"Translation failed: {str(e)}")
            raise RuntimeError(f"Translation failed: {str(e)}")

    def _prepare_enhanced_context(
        self, translate_data_list: List[SubtitleProcessData]
    ) -> None:
        """Build the full-transcript reference and glossary when enabled."""
        if not self.enhanced_context:
            self.full_context = ""
            self.glossary = {}
            self._enhanced_signature = ""
            return

        reference = "\n".join(
            f"{item.index}. {item.original_text}" for item in translate_data_list
        )
        original_length = len(reference)
        if original_length > MAX_REFERENCE_CHARS:
            # Keep both ends so late batches still see nearby context; align
            # cuts to line boundaries and mark the omission explicitly.
            half = MAX_REFERENCE_CHARS // 2
            head = reference[:half]
            tail = reference[-half:]
            head = head.rsplit("\n", 1)[0] if "\n" in head else head
            tail = tail.split("\n", 1)[-1] if "\n" in tail else tail
            reference = f"{head}\n[...reference truncated...]\n{tail}"
            logger.warning(
                "Transcript reference truncated from %d to %d chars",
                original_length,
                len(reference),
            )
        self.full_context = reference

        self.glossary = self._parse_manual_glossary(self.glossary_text)
        # Manual entries take precedence over auto-extracted ones.
        for source, target in self._extract_glossary(translate_data_list).items():
            self.glossary.setdefault(source, target)

        self._enhanced_signature = self._compute_enhanced_signature()
        logger.info(
            "Enhanced context enabled: %d glossary terms, %d chars reference",
            len(self.glossary),
            len(self.full_context),
        )

    def _compute_enhanced_signature(self) -> str:
        """Hash the effective reference and glossary for cache invalidation."""
        payload = json.dumps(
            {
                "context": self.full_context,
                "glossary": sorted(self.glossary.items()),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _parse_manual_glossary(text: str) -> Dict[str, str]:
        """Parse a user-maintained glossary (one ``source=target`` per line)."""
        glossary: Dict[str, str] = {}
        if not isinstance(text, str):
            return glossary
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            positions = [
                (line.find(separator), separator)
                for separator in ("=>", "=", "\t")
                if line.find(separator) >= 0
            ]
            if not positions:
                continue
            index, separator = min(positions, key=lambda item: item[0])
            source = line[:index].strip()
            target = line[index + len(separator) :].strip()
            if source and target:
                glossary[source] = target
                if len(glossary) >= MAX_MANUAL_GLOSSARY_TERMS:
                    logger.warning(
                        "Manual glossary truncated at %d terms",
                        MAX_MANUAL_GLOSSARY_TERMS,
                    )
                    break
        return glossary

    def _extract_glossary(
        self, translate_data_list: List[SubtitleProcessData]
    ) -> Dict[str, str]:
        """Auto-extract terminology from the full transcript (LLM subclasses)."""
        return {}

    def _split_chunks(
        self, translate_data_list: List[SubtitleProcessData]
    ) -> List[List[SubtitleProcessData]]:
        """将字幕分割成块"""
        return [
            translate_data_list[i : i + self.batch_num]
            for i in range(0, len(translate_data_list), self.batch_num)
        ]

    def _parallel_translate(
        self, chunks: List[List[SubtitleProcessData]]
    ) -> List[SubtitleProcessData]:
        """并行翻译All块"""
        future_to_chunk = {}
        translated_list = []
        failed_count = 0
        total_segments = sum(len(c) for c in chunks)

        for chunk in chunks:
            future = self.executor.submit(self._safe_translate_chunk, chunk)
            future_to_chunk[future] = chunk

        for future in as_completed(future_to_chunk):
            if not self.is_running:
                break
            try:
                result = future.result()
                translated_list.extend(result)
                # Successful sub-batches may still contain untranslated items.
                failed_count += sum(
                    1 for item in result if not (item.translated_text or "").strip()
                )
            except Exception as e:
                if getattr(e, "is_content_filter", False):
                    logger.warning("Translation chunk blocked: %s", e)
                else:
                    logger.error(f"Translation chunk failed: {e}")
                failed_count += len(future_to_chunk[future])
                translated_list.extend(future_to_chunk[future])

        # Raise if all or most translations failed
        if failed_count > 0 and total_segments > 0:
            fail_rate = failed_count / total_segments
            if fail_rate >= 0.5:
                raise RuntimeError(
                    f"Translation failed: {failed_count}/{total_segments} segments failed "
                    f"({fail_rate:.0%}). Check your API key and network connection."
                )
            elif failed_count > 0:
                logger.warning(f"Translation partially failed: {failed_count}/{total_segments} segments")

        return translated_list

    def _get_cache_key(self, chunk: List[SubtitleProcessData]) -> str:
        """生成缓存键"""
        class_name = self.__class__.__name__
        chunk_key = generate_cache_key(chunk)
        lang = self.target_language.value
        return f"{class_name}:{chunk_key}:{lang}"

    def _safe_translate_chunk(
        self, chunk: List[SubtitleProcessData]
    ) -> List[SubtitleProcessData]:
        """Translate a chunk with cache and batch-splitting retry."""
        try:
            return self._translate_chunk_cached(chunk)
        except Exception as e:
            logger.exception(f"Translation failed: {str(e)}")
            raise

    def _is_retryable_chunk_error(self, exc: Exception) -> bool:
        """Whether splitting the chunk could recover from this error."""
        return True

    def _translate_chunk_cached(
        self, chunk: List[SubtitleProcessData]
    ) -> List[SubtitleProcessData]:
        """Cached translation; on recoverable failure, split the chunk.

        A failing batch is recursively halved until it succeeds or reaches a
        single item. Successful sub-batches are cached individually and the
        rest of the task keeps going, so one bad line cannot fail the whole
        video.
        """
        cache_key = self._get_cache_key(chunk)
        try:
            cached_result = self._cache.get(cache_key, default=None)
        except Exception:
            # Graceful degradation: corrupted cache (e.g. old pickle from app→videocaptioner rename)
            cached_result = None
            self._cache.delete(cache_key)
        if cached_result is not None:
            return cached_result

        try:
            result = self._translate_chunk(chunk)
        except Exception as exc:
            if not self._is_retryable_chunk_error(exc):
                raise
            if len(chunk) <= 1:
                # Keep the single item untranslated; sibling batches continue.
                logger.warning(
                    "Translation item %d failed: %s", chunk[0].index, exc
                )
                return list(chunk)
            if not self.is_running:
                raise
            logger.warning(
                "Translation chunk of %d items failed (%s); splitting into "
                "smaller batches",
                len(chunk),
                exc,
            )
            mid = len(chunk) // 2
            left = (
                self._translate_chunk_cached(chunk[:mid])
                if self.is_running
                else chunk[:mid]
            )
            right = (
                self._translate_chunk_cached(chunk[mid:])
                if self.is_running
                else chunk[mid:]
            )
            return left + right

        if self.update_callback:
            self.update_callback(result)

        self._cache.set(cache_key, result, expire=86400 * 7)
        return result

    @staticmethod
    def _set_segments_translated_text(
        original_segments: List[ASRDataSeg], translated_list: List[SubtitleProcessData]
    ) -> List[ASRDataSeg]:
        """设置Subtitle segment的翻译文本"""
        # 创建索引到翻译文本的映射
        translation_map = {data.index: data.translated_text for data in translated_list}

        for i, seg in enumerate(original_segments, 1):
            if i not in translation_map:
                logger.error(f"Subtitle segment {i} has no translation")
                continue
            seg.translated_text = translation_map[i]

        return original_segments

    @abstractmethod
    def _translate_chunk(
        self, subtitle_chunk: List[SubtitleProcessData]
    ) -> List[SubtitleProcessData]:
        """翻译字幕块"""
        pass

    def stop(self):
        """停止翻译器"""
        if not self.is_running:
            return

        self.is_running = False
        if hasattr(self, "executor") and self.executor is not None:
            try:
                self.executor.shutdown(wait=False, cancel_futures=True)
            except Exception as e:
                logger.error(f"Error closing thread pool: {str(e)}")
            finally:
                self.executor = None
