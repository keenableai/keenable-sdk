"""Type-only checks for the tool exports, run by CI's mypy step (not pytest).

The mirrors hold the keys each provider requires, with the same literal
types, so a widened ``type`` or a renamed key fails mypy. The provider SDKs'
own TypedDicts also have optional keys (``cache_control`` and others), which
mypy will not match against these exports without a cast.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal, TypedDict

from keenable import ANTHROPIC_TOOLS, GEMINI_TOOLS, TOOLS
from keenable.tools import JSONValue


class _InputSchema(TypedDict):
    type: Literal["object"]
    properties: dict[str, dict[str, JSONValue]]
    required: list[str]


class _AnthropicTool(TypedDict):
    name: str
    description: str
    input_schema: _InputSchema


class _GeminiFunctionTool(TypedDict):
    type: Literal["function"]
    name: str
    description: str
    parameters: _InputSchema


class _OpenAIFunction(TypedDict):
    name: str
    description: str
    parameters: _InputSchema


class _OpenAITool(TypedDict):
    type: Literal["function"]
    function: _OpenAIFunction


def _anthropic_create(tools: Iterable[_AnthropicTool]) -> None: ...


def _gemini_create(tools: Iterable[_GeminiFunctionTool]) -> None: ...


def _openai_create(tools: Iterable[_OpenAITool]) -> None: ...


_anthropic_create(ANTHROPIC_TOOLS)
_gemini_create(GEMINI_TOOLS)
_openai_create(TOOLS)

# Swapped formats must not type-check; an unused ignore fails mypy --strict.
_anthropic_create(GEMINI_TOOLS)  # type: ignore[arg-type]
_gemini_create(ANTHROPIC_TOOLS)  # type: ignore[arg-type]
