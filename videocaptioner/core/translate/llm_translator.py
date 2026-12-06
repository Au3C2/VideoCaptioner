"""LLM 翻译器（使用 OpenAI）"""

import hashlib
import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

import json_repair
import openai

from videocaptioner.core.llm import call_llm, get_llm_options
from videocaptioner.core.prompts import get_prompt
from videocaptioner.core.translate.base import BaseTranslator, SubtitleProcessData, logger
from videocaptioner.core.translate.types import TargetLanguage
from videocaptioner.core.utils.cache import generate_cache_key

MAX_GLOSSARY_TERMS = 20
MAX_INJECTED_TERMS = 100

# Bump when translation logic changes in a way that invalidates cached output
# (e.g. partial translations previously cached with source-text fallback).
TRANSLATION_CACHE_VERSION = "v3"

# Some gateways append a plain-text refusal as the final line of an otherwise
# valid JSON response. Strip that suffix before parsing.
CONTENT_FILTER_REFUSAL = "Sorry, I can't respond to this question."
_REFUSAL_SUFFIX_RE = re.compile(
    r"(?:\r?\n)?[ \t]*Sorry, I (?:can't|can\u2019t) respond to this question\."
    r"[ \t]*(?:\r?\n)?\Z"
)


class ContentFilteredError(RuntimeError):
    """Raised when the provider blocks or truncates a translation response."""

    is_content_filter = True


def _clean_response_content(content: str) -> str:
    """Remove a trailing provider refusal line before JSON parsing."""
    cleaned = content.strip()
    return _REFUSAL_SUFFIX_RE.sub("", cleaned).strip()


def _clean_term(value: str) -> str:
    """Flatten glossary terms so each entry stays on a single line."""
    return re.sub(r"\s+", " ", value.replace("=>", " ")).strip()


def _escape_xml(text: str) -> str:
    """Fully escape XML-significant characters (for reference text)."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _escape_tags(text: str) -> str:
    """Escape only angle brackets, preserving ampersands in glossary values."""
    return text.replace("<", "&lt;").replace(">", "&gt;")


def _term_present(term: str, text: str) -> bool:
    """Match glossary terms; short ASCII terms match case-sensitively.

    Terms of three characters or fewer (``US``, ``IT``, ``AM``) are matched
    case-sensitively to avoid injecting glossary entries for common words.
    """
    if not term:
        return False
    if term.isascii():
        pattern = rf"(?<![A-Za-z]){re.escape(term)}(?![A-Za-z])"
        flags = 0 if len(term) <= 3 else re.IGNORECASE
        return re.search(pattern, text, flags) is not None
    return term in text


class LLMTranslator(BaseTranslator):
    """LLM 翻译器（OpenAI兼容API）"""

    MAX_STEPS = 3

    def __init__(
        self,
        thread_num: int,
        batch_num: int,
        target_language: TargetLanguage,
        model: str,
        custom_prompt: str,
        is_reflect: bool,
        update_callback: Optional[Callable],
        enhanced_context: bool = False,
        glossary_text: str = "",
    ):
        super().__init__(
            thread_num=thread_num,
            batch_num=batch_num,
            target_language=target_language,
            update_callback=update_callback,
            enhanced_context=enhanced_context,
            glossary_text=glossary_text,
        )

        self.model = model
        self.custom_prompt = custom_prompt
        self.is_reflect = is_reflect

    def _translate_chunk(
        self, subtitle_chunk: List[SubtitleProcessData]
    ) -> List[SubtitleProcessData]:
        """翻译字幕块"""
        logger.debug(
            f"[+]正在翻译字幕: {subtitle_chunk[0].index} - {subtitle_chunk[-1].index}"
        )

        # 转换为字典格式用于API调用
        subtitle_dict = {str(data.index): data.original_text for data in subtitle_chunk}

        # 获取提示词
        if self.is_reflect:
            prompt = get_prompt(
                "translate/reflect",
                target_language=self.target_language,
                custom_prompt=self.custom_prompt,
            )
        else:
            prompt = get_prompt(
                "translate/standard",
                target_language=self.target_language,
                custom_prompt=self.custom_prompt,
            )

        prompt = self._augment_prompt(prompt, subtitle_dict)

        try:
            # 使用agent loop进行翻译，自动验证和修正
            result_dict = self._agent_loop(prompt, subtitle_dict)

            # 处理反思翻译模式的结果
            if self.is_reflect and isinstance(result_dict, dict):
                processed_result = {
                    k: f"{v.get('native_translation', v) if isinstance(v, dict) else v}"
                    for k, v in result_dict.items()
                }
            else:
                processed_result = {k: f"{v}" for k, v in result_dict.items()}

            # 将结果填充回SubtitleProcessData
            for data in subtitle_chunk:
                data.translated_text = processed_result.get(
                    str(data.index), data.original_text
                )
            return subtitle_chunk
        except openai.RateLimitError as e:
            logger.error(f"OpenAI Rate Limit Error: {str(e)}")
            raise
        except openai.AuthenticationError as e:
            logger.error(f"OpenAI Authentication Error: {str(e)}")
            raise
        except openai.NotFoundError as e:
            logger.error(f"OpenAI NotFound Error: {str(e)}")
            raise
        except Exception as e:
            if getattr(e, "is_content_filter", False):
                logger.warning("LLM translation blocked: %s", e)
            else:
                logger.error("LLM translation error: %s", e)
            raise

    def _extract_glossary(
        self, translate_data_list: List[SubtitleProcessData]
    ) -> Dict[str, str]:
        """Extract terminology from the full transcript with one LLM call."""
        if not self.enhanced_context:
            return {}
        full_text = self.full_context or "\n".join(
            f"{item.index}. {item.original_text}" for item in translate_data_list
        )

        # Persist the glossary by transcript hash so repeated runs stay stable.
        cache_key = (
            "glossary:"
            + hashlib.sha256(full_text.encode("utf-8")).hexdigest()
            + f":{self.model}:{self.target_language.value}"
        )
        try:
            cached = self._cache.get(cache_key, default=None)
            if isinstance(cached, dict):
                return {str(source): str(target) for source, target in cached.items()}
        except Exception:
            # A corrupt cache entry should not block extraction.
            pass

        try:
            prompt = get_prompt(
                "translate/glossary", target_language=self.target_language
            )
            response = call_llm(
                messages=[
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": full_text},
                ],
                model=self.model,
                temperature=0,
            )
            parsed = json_repair.loads(response.choices[0].message.content.strip())
            if not isinstance(parsed, dict):
                return {}
            result: Dict[str, str] = {}
            for source, target in list(parsed.items())[:MAX_GLOSSARY_TERMS]:
                source_clean = _clean_term(str(source))
                target_clean = _clean_term(str(target))
                if source_clean and target_clean:
                    result[source_clean] = target_clean
            try:
                self._cache.set(cache_key, result, expire=86400 * 7)
            except Exception:
                pass
            return result
        except Exception as exc:
            logger.warning("Glossary extraction failed: %s", exc)
            return {}

    def _augment_prompt(self, prompt: str, subtitle_dict: Dict[str, str]) -> str:
        """Append full-transcript reference and relevant glossary terms."""
        if not self.enhanced_context:
            return prompt

        parts = [prompt]
        if self.full_context:
            parts.append(
                "<full_transcript_reference>\n"
                f"{_escape_xml(self.full_context)}\n"
                "</full_transcript_reference>\n"
                "The full transcript above is for reference only. Do not translate "
                "or repeat it. Translate only the current batch."
            )
        if self.glossary:
            batch_text = " ".join(subtitle_dict.values())
            relevant = {
                source: target
                for source, target in self.glossary.items()
                if _term_present(source, batch_text)
            }
            if relevant:
                items = list(relevant.items())[:MAX_INJECTED_TERMS]
                lines = "\n".join(
                    f"{_escape_tags(source)} => {_escape_tags(target)}"
                    for source, target in items
                )
                parts.append(
                    "<glossary>\n"
                    f"{lines}\n"
                    "</glossary>\n"
                    "Use these translations for the listed terms."
                )
        if len(parts) > 1:
            parts.append(
                "Output only the JSON object for the current batch, following "
                "the output format above."
            )
        return "\n\n".join(parts)

    def _is_retryable_chunk_error(self, exc: Exception) -> bool:
        """Only truncation/incomplete-output errors benefit from splitting."""
        non_retryable = (
            openai.RateLimitError,
            openai.AuthenticationError,
            openai.PermissionDeniedError,
            openai.NotFoundError,
            openai.APIConnectionError,
        )
        return not isinstance(exc, non_retryable)

    def _agent_loop(
        self, system_prompt: str, subtitle_dict: Dict[str, str]
    ) -> Dict[str, str]:
        """Agent loop翻译字幕块"""
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(subtitle_dict, ensure_ascii=False)},
        ]
        error_message = ""
        # llm 反馈循环
        for _ in range(self.MAX_STEPS):
            response = call_llm(messages=messages, model=self.model)
            choice = response.choices[0]
            finish_reason = getattr(choice, "finish_reason", None)
            refusal = getattr(choice.message, "refusal", None)
            content = _clean_response_content(choice.message.content or "")
            filtered = finish_reason == "content_filter" or bool(refusal)
            block_reason = "content_filter" if finish_reason == "content_filter" else "refusal"

            if finish_reason == "length":
                # Truncated output cannot be fixed by re-prompting; let the
                # caller split the batch into smaller pieces.
                raise RuntimeError(
                    f"LLM response truncated (finish_reason=length) for "
                    f"{len(subtitle_dict)} items"
                )

            try:
                # Filtered responses often contain a partial JSON fragment;
                # strict parsing avoids json_repair turning refusal text into
                # a plausible translation value.
                response_dict = (
                    json.loads(content) if filtered else json_repair.loads(content)
                )
            except Exception as exc:
                if filtered:
                    raise ContentFilteredError(
                        f"LLM response blocked ({block_reason}) for "
                        f"{len(subtitle_dict)} items"
                    ) from exc
                raise

            is_valid, error_message = self._validate_llm_response(
                response_dict, subtitle_dict
            )
            if is_valid:
                return response_dict
            if filtered:
                # A filtered response will not improve on re-prompting; fall
                # back to the caller's split/retry path immediately.
                raise ContentFilteredError(
                    f"LLM response blocked ({block_reason}) for "
                    f"{len(subtitle_dict)} items: {error_message}"
                )
            messages.append(
                {
                    "role": "assistant",
                    "content": json.dumps(response_dict, ensure_ascii=False),
                }
            )
            messages.append(
                {
                    "role": "user",
                    "content": f"Error: {error_message}\n\nFix the errors above and output ONLY a valid JSON dictionary with ALL {len(subtitle_dict)} keys",
                }
            )

        # After MAX_STEPS the result is still invalid; raise so the caller can
        # split the batch instead of silently returning partial output.
        raise RuntimeError(
            f"LLM translation incomplete after {self.MAX_STEPS} attempts: "
            f"{error_message}"
        )

    def _validate_llm_response(
        self, response_dict: Any, subtitle_dict: Dict[str, str]
    ) -> Tuple[bool, str]:
        """验证LLM翻译结果（支持普通和反思模式）

        Returns: (is_valid, error_feedback)
        """
        if not isinstance(response_dict, dict):
            return (
                False,
                f"Output must be a dict, got {type(response_dict).__name__}. Use format: {{'0': 'text', '1': 'text'}}",
            )

        expected_keys = set(subtitle_dict.keys())
        actual_keys = set(response_dict.keys())

        def sort_keys(keys):
            return sorted(keys, key=lambda x: int(x) if x.isdigit() else x)

        # 检查键是否匹配
        if expected_keys != actual_keys:
            missing = expected_keys - actual_keys
            extra = actual_keys - expected_keys
            error_parts = []

            if missing:
                error_parts.append(
                    f"Missing keys {sort_keys(missing)} - you must translate these items"
                )
            if extra:
                error_parts.append(
                    f"Extra keys {sort_keys(extra)} - these keys are not in input, remove them"
                )

            return (False, "; ".join(error_parts))

        # 如果是反思模式，检查嵌套结构
        if self.is_reflect:
            for key, value in response_dict.items():
                if not isinstance(value, dict):
                    return (
                        False,
                        f"Key '{key}': value must be a dict with 'native_translation' field. Got {type(value).__name__}.",
                    )

                if "native_translation" not in value:
                    available_keys = list(value.keys())
                    return (
                        False,
                        f"Key '{key}': missing 'native_translation' field. Found keys: {available_keys}. Must include 'native_translation'.",
                    )

        untranslated = [
            key
            for key, original in subtitle_dict.items()
            if self._looks_untranslated(
                str(original), self._extract_translation(response_dict.get(key))
            )
        ]
        if untranslated:
            return (
                False,
                f"Untranslated keys {sort_keys(untranslated)[:20]} - translate them "
                f"into {self.target_language.value}; do not copy source text",
            )

        return True, ""

    @staticmethod
    def _extract_translation(value: Any) -> str:
        """Extract the translated text from a plain or reflective value."""
        if isinstance(value, dict):
            value = value.get(
                "native_translation", value.get("initial_translation", "")
            )
        return str(value or "").strip()

    def _looks_untranslated(self, original: str, translated: str) -> bool:
        """Detect output that simply copies the source text.

        Only flags source text containing Japanese kana (when the target is
        not Japanese), which is the common failure mode. Names and terms
        intentionally kept identical are excluded via the glossary.
        """
        if not translated:
            return True
        if translated != original:
            return False
        if original in self.glossary:
            return False
        if self.target_language == TargetLanguage.JAPANESE:
            return False
        return len(original) >= 2 and self._has_kana_letter(original)

    @staticmethod
    def _has_kana_letter(text: str) -> bool:
        """True when text contains kana letters (excluding ・ and ー marks)."""
        for char in text:
            code = ord(char)
            if 0x3041 <= code <= 0x3096:  # hiragana letters
                return True
            if 0x30A1 <= code <= 0x30FA:  # katakana letters
                return True
        return False

    def _translate_chunk_single(
        self, subtitle_chunk: List[SubtitleProcessData]
    ) -> List[SubtitleProcessData]:
        """单条翻译模式"""
        single_prompt = get_prompt(
            "translate/single", target_language=self.target_language
        )

        for data in subtitle_chunk:
            try:
                response = call_llm(
                    messages=[
                        {"role": "system", "content": single_prompt},
                        {"role": "user", "content": data.original_text},
                    ],
                    model=self.model,
                    temperature=0.7,
                )
                translated_text = response.choices[0].message.content.strip()
                data.translated_text = translated_text
            except Exception as e:
                logger.error(f"Single item translation failed {data.index}: {str(e)}")

        return subtitle_chunk

    def _get_cache_key(self, chunk: List[SubtitleProcessData]) -> str:
        """生成缓存键"""
        class_name = self.__class__.__name__
        chunk_key = generate_cache_key(chunk)
        lang = self.target_language.value
        model = self.model
        enhanced = ""
        if self.enhanced_context:
            signature = self._enhanced_signature or "empty"
            enhanced = f":enhanced:{signature[:16]}"
        reasoning_effort, structured_output = get_llm_options()
        return (
            f"{class_name}:{TRANSLATION_CACHE_VERSION}:"
            f"{chunk_key}:{lang}:{model}:{reasoning_effort}:"
            f"{int(structured_output)}{enhanced}"
        )
