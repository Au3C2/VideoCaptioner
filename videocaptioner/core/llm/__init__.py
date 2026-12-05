"""LLM unified client module."""

from .check_llm import check_llm_connection, get_available_models
from .check_whisper import check_whisper_connection
from .client import call_llm, get_llm_client
from .options import (
    REASONING_EFFORT_CHOICES,
    get_llm_options,
    register_llm_options_provider,
    reset_llm_options,
    set_llm_options,
)

__all__ = [
    "call_llm",
    "get_llm_client",
    "check_llm_connection",
    "get_available_models",
    "check_whisper_connection",
    "REASONING_EFFORT_CHOICES",
    "get_llm_options",
    "register_llm_options_provider",
    "reset_llm_options",
    "set_llm_options",
]
