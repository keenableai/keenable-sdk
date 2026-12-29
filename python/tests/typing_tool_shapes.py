"""Type-only checks for the tool shapes, run by CI's mypy step (not pytest).

The exports are typed ``Any`` so they fit any provider SDK's ``tools=``
(``tests/typing/provider_tools.py`` checks that). The typed lists they are
built from must keep the keys each provider requires, with the same literal
types, so a widened ``type`` or a renamed key fails mypy here.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal, TypedDict

from keenable import (
    ANTHROPIC_TOOLS,
    GEMINI_TOOLS,
    TOOLS,
    AnthropicToolDefinition,
    GeminiToolDefinition,
    ToolDefinition,
)
from keenable.tools import JSONValue, _anthropic_tools, _gemini_tools, _tools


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


_anthropic_create(_anthropic_tools)
_gemini_create(_gemini_tools)
_openai_create(_tools)

# Swapped formats must not type-check; an unused ignore fails mypy --strict.
_anthropic_create(_gemini_tools)  # type: ignore[arg-type]
_gemini_create(_anthropic_tools)  # type: ignore[arg-type]

# A caller who wants an entry's keys checked annotates it with its shape.
openai_tools: list[ToolDefinition] = TOOLS
anthropic_tools: list[AnthropicToolDefinition] = ANTHROPIC_TOOLS
gemini_tools: list[GeminiToolDefinition] = GEMINI_TOOLS
