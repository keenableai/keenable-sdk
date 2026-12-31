"""Type-checked by mypy in CI, never run: the tool exports passed straight to
the provider SDKs, as in the README. Needs the ``providers`` dependency group.
"""

from __future__ import annotations

import anthropic
import openai
from google import genai
from openai.types.chat import ChatCompletionMessageParam

from keenable import (
    ANTHROPIC_TOOLS,
    FETCH_TOOL,
    GEMINI_TOOLS,
    SEARCH_TOOL,
    TOOLS,
    Keenable,
    run_tool_call,
)


def openai_loop(
    client: openai.OpenAI,
    keenable: Keenable,
    messages: list[ChatCompletionMessageParam],
) -> None:
    response = client.chat.completions.create(model="m", messages=messages, tools=TOOLS)
    for call in response.choices[0].message.tool_calls or []:
        if call.type != "function":
            continue
        content = run_tool_call(keenable, call.function.name, call.function.arguments)
        messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
    client.chat.completions.create(
        model="m", messages=messages, tools=[SEARCH_TOOL, FETCH_TOOL]
    )


def anthropic_loop(client: anthropic.Anthropic, keenable: Keenable) -> None:
    response = client.messages.create(
        model="m", max_tokens=1, messages=[], tools=ANTHROPIC_TOOLS
    )
    for block in response.content:
        if block.type == "tool_use":
            run_tool_call(keenable, block.name, block.input)
    client.beta.messages.create(
        model="m", max_tokens=1, messages=[], tools=ANTHROPIC_TOOLS
    )


def gemini_call(client: genai.Client) -> None:
    client.interactions.create(model="m", input="q", tools=GEMINI_TOOLS)
