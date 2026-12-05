"""Tests for LLM request options (reasoning effort and structured output)."""

from unittest.mock import MagicMock, patch

import httpx
import openai
import pytest

from videocaptioner.core.llm import client as llm_client
from videocaptioner.core.llm.options import (
    get_llm_options,
    register_llm_options_provider,
    reset_llm_options,
    set_llm_options,
)


@pytest.fixture(autouse=True)
def _reset_options():
    reset_llm_options()
    yield
    reset_llm_options()


def _messages():
    return [
        {"role": "system", "content": "You are helpful."},
        {"role": "user", "content": "hello"},
    ]


class TestOptions:
    def test_defaults(self):
        assert get_llm_options() == ("auto", False)

    def test_static_setter(self):
        set_llm_options(reasoning_effort="high", structured_output=True)
        assert get_llm_options() == ("high", True)

    def test_provider_overrides_static(self):
        set_llm_options(reasoning_effort="high", structured_output=True)
        register_llm_options_provider(lambda: ("low", False))
        assert get_llm_options() == ("low", False)

    def test_broken_provider_falls_back(self):
        set_llm_options(reasoning_effort="medium")
        register_llm_options_provider(lambda: (_ for _ in ()).throw(RuntimeError()))
        assert get_llm_options()[0] == "medium"


class TestJsonInstruction:
    def test_appends_when_missing(self):
        messages = _messages()
        result = llm_client._ensure_json_instruction(messages)
        assert "Respond with a single JSON object." in result[0]["content"]
        # original list is not mutated
        assert messages[0]["content"] == "You are helpful."

    def test_skips_when_json_present(self):
        messages = [
            {"role": "system", "content": "Output JSON only."},
            {"role": "user", "content": "hello"},
        ]
        assert llm_client._ensure_json_instruction(messages) == messages


class TestRequestBuilding:
    def test_reasoning_effort_and_response_format(self):
        fake = MagicMock()
        with patch.object(
            llm_client, "_create_completion", return_value=fake
        ) as create, patch.object(llm_client, "log_llm_response"):
            llm_client._call_llm_api(
                _messages(),
                "demo-model",
                1,
                reasoning_effort="high",
                structured_output=True,
            )
        args = create.call_args.args
        request_kwargs = args[3]
        assert request_kwargs["reasoning_effort"] == "high"
        assert request_kwargs["response_format"] == {"type": "json_object"}
        # Messages passed to the API include the JSON reminder.
        assert "JSON object" in args[0][0]["content"]

    def test_auto_and_disabled_omit_params(self):
        fake = MagicMock()
        with patch.object(
            llm_client, "_create_completion", return_value=fake
        ) as create, patch.object(llm_client, "log_llm_response"):
            llm_client._call_llm_api(
                _messages(), "demo-model", 1, reasoning_effort="auto", structured_output=False
            )
        request_kwargs = create.call_args.args[3]
        assert "reasoning_effort" not in request_kwargs
        assert "response_format" not in request_kwargs

    def test_response_format_rejected_falls_back(self):
        request = httpx.Request("POST", "http://localhost/v1/chat/completions")
        response = httpx.Response(400, request=request)
        error = openai.BadRequestError(
            "unsupported parameter: response_format", response=response, body=None
        )
        fake = MagicMock()
        with patch.object(
            llm_client, "_create_completion", side_effect=[error, fake]
        ) as create, patch.object(llm_client, "log_llm_response"):
            llm_client._call_llm_api(
                _messages(), "demo-model", 1, structured_output=True
            )
        assert create.call_count == 2
        assert "response_format" not in create.call_args.args[3]


class TestCallLLMWrapper:
    def test_passes_effective_options_to_cache(self):
        with patch.object(
            llm_client, "_cached_call_llm", return_value="ok"
        ) as cached:
            set_llm_options(reasoning_effort="low", structured_output=True)
            result = llm_client.call_llm(_messages(), "demo-model", 0.5)
        assert result == "ok"
        assert cached.call_args.args[3] == "low"
        assert cached.call_args.args[4] is True
