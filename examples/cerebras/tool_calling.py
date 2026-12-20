"""Let a Cerebras model decide when to search the web, via tool calling.

    pip install keenable cerebras_cloud_sdk
    export CEREBRAS_API_KEY="..."
    export KEENABLE_API_KEY="..."
    python tool_calling.py
"""

import os

from cerebras.cloud.sdk import Cerebras

from keenable import TOOLS, Keenable, KeenableError, run_tool_call, tool_error_result

MODEL = "gpt-oss-120b"
QUESTION = "What did Cerebras announce most recently, and when?"

keenable = Keenable(api_key=os.environ.get("KEENABLE_API_KEY"))
cerebras = Cerebras(api_key=os.environ.get("CEREBRAS_API_KEY"))

messages = [
    {
        "role": "system",
        "content": (
            "You are a research assistant. Use the web tools whenever the "
            "answer depends on recent information, and cite the URLs you used."
        ),
    },
    {"role": "user", "content": QUESTION},
]

# TOOLS holds OpenAI-compatible definitions for keenable_search and
# keenable_fetch, so they go straight into the request.
MAX_TOOL_ROUNDS = 8  # stop a model that keeps calling tools

for round_ in range(MAX_TOOL_ROUNDS + 1):
    # After the last tool round, ask once more with tool_choice "none", so the
    # model answers from what its tool calls found.
    tool_choice = "auto" if round_ < MAX_TOOL_ROUNDS else "none"
    completion = cerebras.chat.completions.create(
        model=MODEL, messages=messages, tools=TOOLS, tool_choice=tool_choice
    )
    choice = completion.choices[0]
    message = choice.message

    # Any finish but "stop" or "tool_calls", such as "length", means the turn
    # was cut off: a tool call in it may be half written, so run none of them.
    finished = choice.finish_reason in ("stop", "tool_calls")
    if not finished or not message.tool_calls or tool_choice == "none":
        if not finished:
            print(f"[finish_reason: {choice.finish_reason}]")
        print(message.content)
        break

    messages.append(message.model_dump())
    for call in message.tool_calls:
        try:
            output = run_tool_call(
                keenable, call.function.name, call.function.arguments
            )
        except KeenableError as exc:
            # Hand the failure to the model with its code and whether a retry
            # can help, so it can retry, fix its arguments or try another source.
            output = tool_error_result(exc)

        messages.append(
            {"role": "tool", "tool_call_id": call.id, "content": output}
        )
