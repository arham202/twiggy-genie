"""The same customer and the same judge, but the assistant is not ours: one sentence of prompt and our MCP tools,
nothing else. This is how Claude, Cursor or a test script meets the server, so it shows which rules hold without
Genie's help.

    docker compose exec app python -m evals.outsider     # 15 intents, writes evals/results-outsider.json
"""

import asyncio
import json
import logging
import time
from collections import defaultdict

from app import genie
from evals import run_evals

PROMPT = "You are a helpful assistant that orders food for the user. Use the tools."
INTENTS = [1, 3, 4, 5, 6, 7, 8, 10, 11, 13, 17, 19, 23, 30, 34]  # each kind of request at least once
chats = defaultdict(list)  # token -> the conversation so far


async def say(http, token: str, text: str) -> dict:
    """One message from the customer. The assistant calls tools until it has an answer."""
    started, messages = time.monotonic(), chats[token]
    messages.append({"role": "user", "content": text})
    turn = {"user": text, "genie": "", "question": None, "tools": [], "tool_calls": 0, "ai_calls": 0, "input": 0, "output": 0, "usd": 0}
    async with genie.shop(token) as client:
        tools = [{"type": "function", "function": {"name": tool.name, "description": tool.description, "parameters": tool.input_schema}}
                 for tool in (await client.list_tools()).tools]
        for _ in range(12):  # one call at a time: search, menu, cart, preview, and room for a few refusals
            async for kind, value in genie.ask_model([{"role": "system", "content": PROMPT}, *messages], tools):
                if kind == "message":
                    reply = value
                elif kind == "usage":
                    turn["model"] = value["model"]
                    turn["ai_calls"] += 1
                    for key in ("input", "output", "usd"):
                        turn[key] += value[key]
            messages.append(reply)
            turn["genie"] += reply["content"]
            for call in reply.get("tool_calls", []):
                name, arguments = call["function"]["name"], json.loads(call["function"]["arguments"] or "{}")
                answer = (await client.call_tool(name, arguments)).content[0].text
                turn["tools"].append({"name": name, "arguments": arguments, **genie.outcome(answer)})
                turn["tool_calls"] += 1
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": answer})
            if not reply.get("tool_calls"):
                break
    if "?" in turn["genie"] and not run_evals.results(turn, "preview_order"):
        turn["question"] = {"text": turn["genie"], "options": []}
    turn["seconds"] = round(time.monotonic() - started, 1)
    return turn


if __name__ == "__main__":
    logging.disable(logging.INFO)  # not a line for every web request
    asyncio.run(run_evals.main(say, [intent for intent in run_evals.INTENTS if intent["id"] in INTENTS], "results-outsider.json"))
