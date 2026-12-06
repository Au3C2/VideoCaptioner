"""Unified LLM client for the application."""

import os
import threading
from typing import Any, List, Optional
from urllib.parse import urlparse, urlunparse

import openai
from openai import OpenAI
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_random_exponential,
)

from videocaptioner.core.utils.cache import get_llm_cache, memoize
from videocaptioner.core.utils.logger import setup_logger

from .options import get_llm_options
from .request_logger import create_logging_http_client, log_llm_response

_global_client: Optional[OpenAI] = None
_client_lock = threading.Lock()

logger = setup_logger("llm_client")


def normalize_base_url(base_url: str) -> str:
    """Normalize API base URL by ensuring /v1 suffix when needed."""
    url = base_url.strip()
    parsed = urlparse(url)
    path = parsed.path.rstrip("/")

    if not path:
        path = "/v1"

    normalized = urlunparse(
        (
            parsed.scheme,
            parsed.netloc,
            path,
            parsed.params,
            parsed.query,
            parsed.fragment,
        )
    )

    return normalized


def get_llm_client() -> OpenAI:
    """Get global LLM client instance (thread-safe singleton)."""
    global _global_client

    if _global_client is None:
        with _client_lock:
            if _global_client is None:
                base_url = os.getenv("OPENAI_BASE_URL", "").strip()
                base_url = normalize_base_url(base_url)
                api_key = os.getenv("OPENAI_API_KEY", "").strip()

                if not base_url or not api_key:
                    raise ValueError(
                        "OPENAI_BASE_URL and OPENAI_API_KEY environment variables must be set"
                    )

                _global_client = OpenAI(
                    base_url=base_url,
                    api_key=api_key,
                    http_client=create_logging_http_client(),
                )

    return _global_client


def before_sleep_log(retry_state: RetryCallState) -> None:
    logger.warning(
        "Rate Limit Error, sleeping and retrying... Please lower your thread concurrency or use better OpenAI API."
    )


def _messages_request_json(messages: List[dict]) -> bool:
    """Return True when the system prompt explicitly asks for JSON output.

    Only the system prompt is inspected: user content may legitimately contain
    the word "json" (e.g. a technical tutorial) without requiring JSON output.
    """
    for message in messages:
        if message.get("role") == "system":
            return "json" in str(message.get("content", "")).lower()
    return False


def _create_completion(
    messages: List[dict], model: str, temperature: float, request_kwargs: dict
) -> Any:
    client = get_llm_client()
    return client.chat.completions.create(
        model=model,
        messages=messages,  # pyright: ignore[reportArgumentType]
        temperature=temperature,
        **request_kwargs,
    )


@retry(
    stop=stop_after_attempt(10),
    wait=wait_random_exponential(multiplier=1, min=5, max=60),
    retry=retry_if_exception_type(openai.RateLimitError),
    before_sleep=before_sleep_log,
)
def _call_llm_api(
    messages: List[dict],
    model: str,
    temperature: float = 1,
    reasoning_effort: str = "auto",
    structured_output: bool = False,
    **kwargs: Any,
) -> Any:
    """实际调用 LLM API（带重试）"""
    request_kwargs = dict(kwargs)
    if reasoning_effort == "off":
        # Non-standard fields must go through extra_body for the OpenAI SDK.
        request_kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
    elif reasoning_effort and reasoning_effort != "auto":
        request_kwargs["reasoning_effort"] = reasoning_effort

    # Structured output only applies to JSON-oriented prompts. Plain-text tasks
    # such as sentence splitting keep their original output format.
    if structured_output and _messages_request_json(messages):
        request_kwargs["response_format"] = {"type": "json_object"}

    max_attempts = 3
    response = None
    for attempt in range(max_attempts):
        try:
            response = _create_completion(
                messages, model, temperature, request_kwargs
            )
            break
        except openai.APIStatusError as exc:
            # Some OpenAI-compatible servers reject these optional parameters.
            text = str(exc).lower()
            dropped = False
            if "response_format" in request_kwargs and any(
                marker in text
                for marker in ("response_format", "response format", "json_object")
            ):
                request_kwargs.pop("response_format")
                logger.warning(
                    "Server rejected response_format; retrying without it"
                )
                dropped = True
            extra_body = request_kwargs.get("extra_body")
            if (
                isinstance(extra_body, dict)
                and "thinking" in extra_body
                and any(
                    marker in text
                    for marker in (
                        "thinking",
                        "thought",
                        "extra inputs",
                        "unexpected",
                        "not permitted",
                    )
                )
            ):
                request_kwargs.pop("extra_body")
                logger.warning("Server rejected 'thinking'; retrying without it")
                dropped = True
            if "reasoning_effort" in request_kwargs and any(
                marker in text
                for marker in (
                    "reasoning_effort",
                    "reasoning effort",
                    "reasoning.effort",
                )
            ):
                request_kwargs.pop("reasoning_effort")
                logger.warning(
                    "Server rejected reasoning_effort; retrying without it"
                )
                dropped = True
            if not dropped or attempt == max_attempts - 1:
                raise
    if response is None:
        raise RuntimeError("LLM request failed")

    # 记录响应内容
    log_llm_response(response)
    _validate_response(response)

    return response


def _validate_response(response: Any) -> None:
    """Reject unusable responses before they enter the memoized cache."""
    if not (response and getattr(response, "choices", None)):
        raise ValueError("Invalid OpenAI API response: empty choices")

    choice = response.choices[0]
    finish_reason = getattr(choice, "finish_reason", None)
    message = getattr(choice, "message", None)
    refusal = getattr(message, "refusal", None) if message else None
    if not message or not (
        getattr(message, "content", None)
        or refusal
        or finish_reason in ("content_filter", "length")
    ):
        raise ValueError("Invalid OpenAI API response: empty choices or content")


@memoize(get_llm_cache(), expire=3600, typed=True)
def _cached_call_llm(
    messages: List[dict],
    model: str,
    temperature: float,
    reasoning_effort: str,
    structured_output: bool,
    **kwargs: Any,
) -> Any:
    """Cached LLM call; options are part of the cache key."""
    return _call_llm_api(
        messages,
        model,
        temperature,
        reasoning_effort=reasoning_effort,
        structured_output=structured_output,
        **kwargs,
    )


def call_llm(
    messages: List[dict],
    model: str,
    temperature: float = 1,
    **kwargs: Any,
) -> Any:
    """Call LLM API with automatic caching and configured request options."""
    reasoning_effort, structured_output = get_llm_options()
    return _cached_call_llm(
        messages,
        model,
        temperature,
        reasoning_effort,
        structured_output,
        **kwargs,
    )
