"""Tests for LLM response validation in the client layer."""

from types import SimpleNamespace

import pytest

from videocaptioner.core.llm.client import _validate_response


def _response(
    content: str | None, finish_reason: str, refusal: str | None = None
) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content, refusal=refusal),
                finish_reason=finish_reason,
            )
        ]
    )


def test_empty_content_with_content_filter_is_allowed() -> None:
    _validate_response(_response(None, "content_filter"))


def test_empty_content_with_length_is_allowed() -> None:
    _validate_response(_response(None, "length"))


def test_refusal_without_content_is_allowed() -> None:
    _validate_response(_response(None, "stop", refusal="blocked"))


def test_empty_content_with_stop_is_rejected() -> None:
    with pytest.raises(ValueError, match="empty choices or content"):
        _validate_response(_response(None, "stop"))


def test_call_llm_api_validates_before_return(monkeypatch) -> None:
    from videocaptioner.core.llm import client

    response = _response("ok", "stop")
    validated = []
    monkeypatch.setattr(client, "_create_completion", lambda *a, **k: response)
    monkeypatch.setattr(client, "log_llm_response", lambda r: None)
    monkeypatch.setattr(client, "_validate_response", lambda r: validated.append(r))

    client._call_llm_api([{"role": "user", "content": "x"}], "demo", 0)

    assert validated == [response]
