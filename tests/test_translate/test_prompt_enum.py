"""Tests for prompt template variable rendering."""

from videocaptioner.core.prompts import get_prompt
from videocaptioner.core.translate.types import TargetLanguage


class TestPromptEnumRendering:
    def test_target_language_enum_renders_value(self):
        prompt = get_prompt(
            "translate/standard",
            target_language=TargetLanguage.SIMPLIFIED_CHINESE,
            custom_prompt="",
        )
        assert "简体中文" in prompt
        assert "TargetLanguage." not in prompt
