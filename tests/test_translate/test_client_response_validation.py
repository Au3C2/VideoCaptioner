"""Tests for LLM response validation in the client layer."""

from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest

from videocaptioner.core.llm.client import _cached_call_llm


def _call() -> object:
    return _cached_call_llm(
        messages=[{"role": "user", "content": uuid4().hex}],
        model="demo",
        temperature=0,
        reasoning_effort="auto",
        structured_output=False,
    )


def _response(content: str | None, finish_reason: str) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content),
                finish_reason=finish_reason,
            )
        ]
    )


def test_empty_content_with_content_filter_is_allowed() -> None:
    response = _response(None, "content_filter")
    with patch("videocaptioner.core.llm.client._call_llm_api", return_value=response):
        assert _call() is response


def test_empty_content_with_length_is_allowed() -> None:
    response = _response(None, "length")
    with patch("videocaptioner.core.llm.client._call_llm_api", return_value=response):
        assert _call() is response


def test_empty_content_with_stop_is_rejected() -> None:
    response = _response(None, "stop")
    with patch("videocaptioner.core.llm.client._call_llm_api", return_value=response):
        with pytest.raises(ValueError, match="empty choices or content"):
            _call()
