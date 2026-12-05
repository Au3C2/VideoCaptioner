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


JSON_MESSAGES = [
    {"role": "system", "content": "Translate the subtitles and output a JSON object."},
    {"role": "user", "content": '{"1": "hello"}'},
]

PLAIN_MESSAGES = [
    {"role": "system", "content": "Split sentences, separate them with <br>."},
    {"role": "user", "content": "hello world"},
]


def _bad_request(message: str) -> openai.BadRequestError:
    request = httpx.Request("POST", "http://localhost/v1/chat/completions")
    response = httpx.Response(400, request=request)
    return openai.BadRequestError(message, response=response, body=None)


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
        register_llm_options_provider(
            lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        )
        assert get_llm_options()[0] == "medium"


class TestJsonDetection:
    def test_detects_json_prompt(self):
        assert llm_client._messages_request_json(JSON_MESSAGES) is True

    def test_detects_uppercase_json(self):
        assert (
            llm_client._messages_request_json(
                [{"role": "system", "content": "Return JSON only."}]
            )
            is True
        )

    def test_plain_text_prompt(self):
        assert llm_client._messages_request_json(PLAIN_MESSAGES) is False

    def test_user_text_mentioning_json_is_ignored(self):
        messages = [
            {"role": "system", "content": "Split sentences, separate with <br>."},
            {"role": "user", "content": "This line talks about JSON format."},
        ]
        assert llm_client._messages_request_json(messages) is False


class TestRequestBuilding:
    def test_reasoning_effort_and_response_format(self):
        fake = MagicMock()
        with patch.object(
            llm_client, "_create_completion", return_value=fake
        ) as create, patch.object(llm_client, "log_llm_response"):
            llm_client._call_llm_api(
                JSON_MESSAGES,
                "demo-model",
                1,
                reasoning_effort="high",
                structured_output=True,
            )
        request_kwargs = create.call_args.args[3]
        assert request_kwargs["reasoning_effort"] == "high"
        assert request_kwargs["response_format"] == {"type": "json_object"}
        # Messages are not mutated.
        assert "json" not in PLAIN_MESSAGES[0]["content"].lower()

    def test_plain_text_task_skips_response_format(self):
        fake = MagicMock()
        with patch.object(
            llm_client, "_create_completion", return_value=fake
        ) as create, patch.object(llm_client, "log_llm_response"):
            llm_client._call_llm_api(
                PLAIN_MESSAGES,
                "demo-model",
                1,
                reasoning_effort="high",
                structured_output=True,
            )
        request_kwargs = create.call_args.args[3]
        assert "response_format" not in request_kwargs
        assert request_kwargs["reasoning_effort"] == "high"

    def test_auto_and_disabled_omit_params(self):
        fake = MagicMock()
        with patch.object(
            llm_client, "_create_completion", return_value=fake
        ) as create, patch.object(llm_client, "log_llm_response"):
            llm_client._call_llm_api(
                JSON_MESSAGES,
                "demo-model",
                1,
                reasoning_effort="auto",
                structured_output=False,
            )
        request_kwargs = create.call_args.args[3]
        assert "reasoning_effort" not in request_kwargs
        assert "response_format" not in request_kwargs

    def test_off_sends_thinking_disabled(self):
        fake = MagicMock()
        with patch.object(
            llm_client, "_create_completion", return_value=fake
        ) as create, patch.object(llm_client, "log_llm_response"):
            llm_client._call_llm_api(
                PLAIN_MESSAGES, "demo-model", 1, reasoning_effort="off"
            )
        request_kwargs = create.call_args.args[3]
        assert request_kwargs["extra_body"] == {"thinking": {"type": "disabled"}}
        assert "reasoning_effort" not in request_kwargs

    def test_thinking_rejected_falls_back(self):
        error = _bad_request("Unrecognized request argument supplied: thinking")
        fake = MagicMock()
        with patch.object(
            llm_client, "_create_completion", side_effect=[error, fake]
        ) as create, patch.object(llm_client, "log_llm_response"):
            llm_client._call_llm_api(
                PLAIN_MESSAGES, "demo-model", 1, reasoning_effort="off"
            )
        assert create.call_count == 2
        assert "extra_body" not in create.call_args.args[3]

    def test_response_format_rejected_falls_back(self):
        error = _bad_request("unsupported parameter: response_format")
        fake = MagicMock()
        with patch.object(
            llm_client, "_create_completion", side_effect=[error, fake]
        ) as create, patch.object(llm_client, "log_llm_response"):
            llm_client._call_llm_api(
                JSON_MESSAGES, "demo-model", 1, structured_output=True
            )
        assert create.call_count == 2
        assert "response_format" not in create.call_args.args[3]

    def test_reasoning_effort_rejected_falls_back(self):
        error = _bad_request("unsupported parameter: reasoning_effort")
        fake = MagicMock()
        with patch.object(
            llm_client, "_create_completion", side_effect=[error, fake]
        ) as create, patch.object(llm_client, "log_llm_response"):
            llm_client._call_llm_api(
                PLAIN_MESSAGES, "demo-model", 1, reasoning_effort="high"
            )
        assert create.call_count == 2
        assert "reasoning_effort" not in create.call_args.args[3]

    def test_other_bad_request_propagates(self):
        error = _bad_request("invalid api key")
        with patch.object(
            llm_client, "_create_completion", side_effect=error
        ), patch.object(llm_client, "log_llm_response"):
            with pytest.raises(openai.BadRequestError):
                llm_client._call_llm_api(
                    JSON_MESSAGES, "demo-model", 1, structured_output=True
                )


class TestCallLLMWrapper:
    def test_passes_effective_options_to_cache(self):
        with patch.object(
            llm_client, "_cached_call_llm", return_value="ok"
        ) as cached:
            set_llm_options(reasoning_effort="low", structured_output=True)
            result = llm_client.call_llm(JSON_MESSAGES, "demo-model", 0.5)
        assert result == "ok"
        assert cached.call_args.args[3] == "low"
        assert cached.call_args.args[4] is True
