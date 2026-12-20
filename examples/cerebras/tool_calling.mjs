/**
 * Let a Cerebras model decide when to search the web, via tool calling.
 *
 *   npm install keenable @cerebras/cerebras_cloud_sdk
 *   export CEREBRAS_API_KEY="..."
 *   export KEENABLE_API_KEY="..."
 *   node tool_calling.mjs
 */

import Cerebras from '@cerebras/cerebras_cloud_sdk';
import { Keenable, TOOLS, runToolCall, toolErrorResult } from 'keenable';

const MODEL = 'gpt-oss-120b';
const QUESTION = 'What did Cerebras announce most recently, and when?';

const keenable = new Keenable({ apiKey: process.env['KEENABLE_API_KEY'] });
const cerebras = new Cerebras({ apiKey: process.env['CEREBRAS_API_KEY'] });

/** @typedef {{ role: 'system' | 'user', content: string }} TextMessage */
/** @typedef {{ role: 'assistant', content?: string | null, tool_calls?: unknown[] }} AssistantMessage */
/** @typedef {{ role: 'tool', tool_call_id: string, content: string }} ToolMessage */

// The conversation grows with assistant and tool messages as the model works.
/** @type {Array<TextMessage | AssistantMessage | ToolMessage>} */
const messages = [
  {
    role: 'system',
    content:
      'You are a research assistant. Use the web tools whenever the answer ' +
      'depends on recent information, and cite the URLs you used.',
  },
  { role: 'user', content: QUESTION },
];

// TOOLS holds OpenAI-compatible definitions for keenable_search and
// keenable_fetch, so they go straight into the request.
const MAX_TOOL_ROUNDS = 8; // stop a model that keeps calling tools

for (let round = 0; round <= MAX_TOOL_ROUNDS; round++) {
  // After the last tool round, ask once more with tool_choice "none", so the
  // model answers from what its tool calls found.
  const toolChoice = round < MAX_TOOL_ROUNDS ? 'auto' : 'none';
  const completion = await cerebras.chat.completions.create({
    model: MODEL,
    messages,
    tools: TOOLS,
    tool_choice: toolChoice,
  });
  const choice = completion.choices[0];
  const message = choice.message;

  // Any finish but "stop" or "tool_calls", such as "length", means the turn
  // was cut off: a tool call in it may be half written, so run none of them.
  const finished = choice.finish_reason === 'stop' || choice.finish_reason === 'tool_calls';
  if (!finished || !message.tool_calls?.length || toolChoice === 'none') {
    if (!finished) console.log(`[finish_reason: ${choice.finish_reason}]`);
    console.log(message.content);
    break;
  }

  messages.push(message);
  for (const call of message.tool_calls ?? []) {
    let output;
    try {
      output = await runToolCall(keenable, call.function.name, call.function.arguments);
    } catch (error) {
      // Hand the failure to the model with its code and whether a retry can
      // help, so it can retry, fix its arguments or try another source.
      output = toolErrorResult(error);
    }

    messages.push({ role: 'tool', tool_call_id: call.id, content: output });
  }
}
