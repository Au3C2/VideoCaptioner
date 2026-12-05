"""Runtime options for LLM requests.

These options are process-wide and applied to every ``call_llm`` invocation
(translation, optimization, splitting and glossary extraction). The UI and CLI
register a provider so the latest user configuration is always used.
"""

import threading
from typing import Callable, Optional, Tuple

from videocaptioner.core.utils.logger import setup_logger

logger = setup_logger("llm_options")

DEFAULT_REASONING_EFFORT = "auto"
DEFAULT_STRUCTURED_OUTPUT = False
REASONING_EFFORT_CHOICES = ("auto", "off", "minimal", "low", "medium", "high")

_lock = threading.Lock()
_reasoning_effort: str = DEFAULT_REASONING_EFFORT
_structured_output: bool = DEFAULT_STRUCTURED_OUTPUT
_options_provider: Optional[Callable[[], Tuple[str, bool]]] = None


def register_llm_options_provider(
    provider: Optional[Callable[[], Tuple[str, bool]]],
) -> None:
    """Register a callable returning ``(reasoning_effort, structured_output)``.

    Passing ``None`` removes the provider and falls back to static options.
    """
    global _options_provider
    with _lock:
        _options_provider = provider


def set_llm_options(
    reasoning_effort: Optional[str] = None,
    structured_output: Optional[bool] = None,
) -> None:
    """Set static options (used when no provider is registered)."""
    global _reasoning_effort, _structured_output
    with _lock:
        if reasoning_effort is not None:
            _reasoning_effort = reasoning_effort or DEFAULT_REASONING_EFFORT
        if structured_output is not None:
            _structured_output = bool(structured_output)


def get_llm_options() -> Tuple[str, bool]:
    """Return the effective ``(reasoning_effort, structured_output)``."""
    provider = _options_provider
    if provider is not None:
        try:
            effort, structured = provider()
            return str(effort or DEFAULT_REASONING_EFFORT), bool(structured)
        except Exception:
            # A broken provider must not break LLM calls.
            logger.warning(
                "LLM options provider failed; using static options",
                exc_info=True,
            )
            pass
    with _lock:
        return _reasoning_effort, _structured_output


def reset_llm_options() -> None:
    """Reset options and provider (used by tests)."""
    global _reasoning_effort, _structured_output, _options_provider
    with _lock:
        _reasoning_effort = DEFAULT_REASONING_EFFORT
        _structured_output = DEFAULT_STRUCTURED_OUTPUT
        _options_provider = None
