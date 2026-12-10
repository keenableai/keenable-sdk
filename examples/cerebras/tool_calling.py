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
MAX_ROUNDS = 8  # stop a model that keeps calling tools

for _ in range(MAX_ROUNDS):
    completion = cerebras.chat.completions.create(
        model=MODEL, messages=messages, tools=TOOLS
    )
    choice = completion.choices[0]
    message = choice.message
    tool_calls = getattr(message, "tool_calls", None)

    if not tool_calls:
        # "stop" is a finished answer; "length" means it was cut off.
        if choice.finish_reason != "stop":
            print(f"[finish_reason: {choice.finish_reason}]")
        print(message.content)
        break

    messages.append(message.model_dump())
    for call in tool_calls:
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
else:
    print(f"[stopped after {MAX_ROUNDS} rounds of tool calls]")
