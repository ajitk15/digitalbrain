"""Streaming, tool-using Claude Agent SDK runtime.

The sandbox from `claude_agents` is preserved exactly: an ephemeral config home,
a scrubbed environment, the bundled CLI, no settings sources, no session
persistence. The only additions are an in-process MCP server and partial
messages. An SDK MCP server speaks over an in-memory transport inside this
process, so it adds no filesystem or network reach.

UNVERIFIED AGAINST A LIVE CLI: `TOOL_PREFIX` below. The `mcp__<server>__<tool>`
form is a Claude Code CLI naming convention and appears nowhere in the Python
package, so it could not be confirmed by reading the SDK. If it is wrong the
failure is safe, not dangerous: `permission_mode="dontAsk"` denies anything not
named in `allowed_tools`, so the model simply cannot search and answers from the
seeded evidence alone. Confirm the real name against a live run and fix here.
"""

import asyncio
import contextlib
import json
import os
import tempfile
import uuid
from pathlib import Path

import claude_agent_sdk
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ResultMessage,
    StreamEvent,
    TextBlock,
    create_sdk_mcp_server,
    query,
    tool,
)

from .credentials import HOST_LOGIN_PASSTHROUGH, claude_environment, host_login_enabled
from .prompts import TOOL_INSTRUCTIONS
from .registry import for_scope
from .runtime import ANSWER_TOKENS, evidence_payload, on_caller, recent_turns
from .tools import run_tool
from .usage import Billed, TurnLimit, TurnUsage, checked_answer, claude_turn

SERVER_NAME = "brain"
TOOL_PREFIX = f"mcp__{SERVER_NAME}__"
MAX_TURNS = 4
RUN_TIMEOUT = 120
DRAIN_AFTER_STOP = 10
MAX_BUFFER = 4 * 1024 * 1024
#: What chat is allowed today; a run is allowed exactly the tools it is given.
ALLOWED_TOOLS = [f"{TOOL_PREFIX}{name}" for name in ("search_knowledge", "fetch_source")]

SAFE_ENVIRONMENT = {
    "SYSTEMROOT",
    "WINDIR",
    "PATH",
    "PATHEXT",
    "COMSPEC",
    "TEMP",
    "TMP",
    "LANG",
}


async def _call(spec, scope, args, recorder):
    # On the caller's thread and connection (`on_caller`), as the scripted model
    # runs its tools - which is why no connection is closed here.
    return await on_caller(run_tool)(spec, scope, args, recorder)


def _text(body):
    return {"content": [{"type": "text", "text": body}]}


def bound(spec, scope, recorder, emit):
    """One registry tool as an SDK tool, bound to one application."""
    description, schema = spec.wire("claude")

    @tool(spec.name, description, schema)
    async def handler(args):
        await on_caller(emit)("tool", {"name": spec.name, "detail": spec.shown(args)})
        return _text(await _call(spec, scope, args, recorder))

    return handler


def build_server(scope, recorder, emit, tools=None):
    """An in-process MCP server whose tools are bound to one application."""
    tools = for_scope(scope) if tools is None else tools
    return create_sdk_mcp_server(
        name=SERVER_NAME,
        version="1.0.0",
        tools=[bound(spec, scope, recorder, emit) for spec in tools],
    )


def build_environment(directory, token, max_tokens, request_seconds=30):
    # The CLI gets an empty workspace/settings home; it cannot inherit another
    # application's session or a host credential.
    host_login = host_login_enabled() and not str(token or "").strip()
    keep = SAFE_ENVIRONMENT | (HOST_LOGIN_PASSTHROUGH if host_login else set())
    env = {key: "" for key in os.environ if key.upper() not in keep}
    # An API key and an OAuth token are read from different variables; under host
    # login neither is set and the CLI falls through to the stored session.
    env.update(claude_environment(token))
    env.update(
        {
            "ANTHROPIC_BASE_URL": "https://api.anthropic.com",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_TELEMETRY": "1",
            "CLAUDE_CODE_ENABLE_TELEMETRY": "0",
            "TRACEPARENT": "",
            "TRACESTATE": "",
            "CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(max_tokens),
            "API_TIMEOUT_MS": str(request_seconds * 1000),
            "CLAUDE_CODE_MAX_RETRIES": "0",
        }
    )
    if not host_login:
        # Redirecting these is what makes the stored login unreachable.
        env.update({"CLAUDE_CONFIG_DIR": directory, "HOME": directory, "USERPROFILE": directory})
    return env


def bundled_cli():
    return (
        Path(claude_agent_sdk.__file__).parent
        / "_bundled"
        / ("claude.exe" if os.name == "nt" else "claude")
    )


def build_prompt(question, citations, history):
    return json.dumps(
        {
            "conversation": [
                {"question": turn.question, "answer": turn.answer}
                for turn in recent_turns(history)
            ],
            "question": question,
            "evidence": evidence_payload(citations),
        }
    )


def starts_message(message):
    """Whether a partial message opens a new model turn."""
    event = getattr(message, "event", None)
    return isinstance(event, dict) and event.get("type") == "message_start"


def stream_text(message):
    """Text deltas out of a partial message.

    `StreamEvent.event` is typed `dict[str, Any]` by the SDK and documented only
    as the raw Anthropic stream event, so every access here is defensive.
    """
    event = getattr(message, "event", None)
    if not isinstance(event, dict) or event.get("type") != "content_block_delta":
        return ""
    delta = event.get("delta")
    if not isinstance(delta, dict) or delta.get("type") != "text_delta":
        return ""
    piece = delta.get("text")
    return piece if isinstance(piece, str) else ""


def billed(result):
    """The usage an error result carries, as the run's one `TurnUsage`, or none.

    The CLI ends a failed run - an API error, an output limit - with an error
    result that still says what the run's turns cost, then exits non-zero. Those
    turns were billed; reading the usage is what gives them a receipt. A result
    whose usage cannot be read gives nothing, and the run fails as it did.
    """
    if result is None or not isinstance(getattr(result, "usage", None), dict):
        return []
    try:
        return [claude_turn(f"claude-{uuid.uuid4()}", result.usage, result.num_turns)]
    except ValueError:
        return []


def out_of_turns(result):
    """Whether the CLI's result says the run used every turn it was allowed."""
    return result is not None and getattr(result, "subtype", "") == "error_max_turns"


async def run(
    model,
    question,
    citations,
    token,
    history,
    scope,
    recorder,
    emit,
    cancel=None,
    max_tokens=ANSWER_TOKENS,
    tools=None,
    max_turns=MAX_TURNS,
    instructions=None,
    timeout=None,
    final_only=False,
):
    """Stream one answer, returning (turn usages, answer text).

    `tools` are registry specs (the scope's own when not given); with none, the
    model answers from the evidence it was handed, in one turn. `instructions`
    replace chat's own, and `timeout` its two minutes, for an agent that writes
    more than a chat answer (Code Factory); each request may then take as long.
    `final_only` keeps the text of the last model turn alone: chat shows what the
    model said before each tool call, but an agent asked for JSON is answered by
    its last turn, and the words before it are not part of that answer.
    """
    tools = for_scope(scope) if tools is None else list(tools)
    wall = timeout or RUN_TIMEOUT
    # `emit` is the caller's code and may write to the database: never on this loop.
    say = on_caller(emit)
    with tempfile.TemporaryDirectory(
        prefix="digital-brain-agent-", ignore_cleanup_errors=True
    ) as directory:
        options = ClaudeAgentOptions(
            cli_path=bundled_cli(),
            model=model,
            system_prompt=instructions or TOOL_INSTRUCTIONS,
            tools=[],
            allowed_tools=[f"{TOOL_PREFIX}{spec.name}" for spec in tools],
            permission_mode="dontAsk",
            mcp_servers=(
                {SERVER_NAME: build_server(scope, recorder, emit, tools)} if tools else {}
            ),
            strict_mcp_config=True,
            setting_sources=[],
            skills=[],
            plugins=[],
            cwd=directory,
            env=build_environment(directory, token, max_tokens, timeout or 30),
            max_turns=max_turns if tools else 1,
            max_buffer_size=MAX_BUFFER,
            include_partial_messages=True,
            extra_args={"no-session-persistence": None},
            stderr=lambda line: None,
        )
        pieces = []
        fallback = []
        result = None
        stopped_at = None
        prompt = build_prompt(question, citations, history)
        try:
            async with asyncio.timeout(wall):
                async with contextlib.aclosing(
                    query(prompt=prompt, options=options)
                ) as stream:
                    async for message in stream:
                        if isinstance(message, StreamEvent):
                            if final_only and starts_message(message):
                                pieces.clear()
                            piece = stream_text(message)
                            if piece and stopped_at is None:
                                pieces.append(piece)
                                await say("delta", {"t": piece})
                        elif isinstance(message, AssistantMessage):
                            # A tool call is announced once, by its handler (`bound`),
                            # with what it was asked: announcing the model's request
                            # here too put two notes on a Code Factory run per call.
                            for block in message.content:
                                if isinstance(block, TextBlock) and not pieces:
                                    fallback.append(block.text)
                        elif isinstance(message, ResultMessage):
                            # Keep draining: leaving here strands the CLI subprocess,
                            # which on Windows keeps a handle on the working directory.
                            result = message
                        if cancel is not None and cancel.is_set() and stopped_at is None:
                            # query() offers no interrupt, and leaving early forfeits the
                            # ResultMessage and therefore the usage record. Stop showing
                            # tokens, but keep draining briefly so the call is still billed
                            # honestly.
                            stopped_at = asyncio.get_running_loop().time()
                        if (
                            stopped_at is not None
                            and asyncio.get_running_loop().time() - stopped_at > DRAIN_AFTER_STOP
                        ):
                            break
        except claude_agent_sdk.ProcessError as failure:
            # The CLI ends a run at its turn limit with an error result and then
            # exits non-zero, which the SDK raises after handing over the result.
            # That result carries the run's usage, so it is kept, not lost.
            if not out_of_turns(result):
                # Any other error result too: a live Code Factory run ended in an
                # API error after 16 s of billed turns and left no receipt.
                cost = billed(result)
                if cost:
                    raise Billed(cost, failure) from None
                raise
    stopped = stopped_at is not None
    text = ("".join(pieces) or "".join(fallback)).strip()
    if out_of_turns(result) and not stopped:
        used = claude_turn(f"claude-{uuid.uuid4()}", result.usage, result.num_turns)
        raise TurnLimit([used], text)
    if result is None or result.is_error:
        if not (stopped and text):
            cost = billed(result)
            if cost:
                raise Billed(cost, ValueError("No successful result"))
            raise ValueError("No successful result")
        return [TurnUsage(f"claude-{uuid.uuid4()}", 0, 0)], text
    # One usage for the whole run, summed: it says how many turns it covers.
    usage = claude_turn(f"claude-{uuid.uuid4()}", result.usage, result.num_turns)
    # The streamed text wins when there is more of it than the CLI's summary.
    #
    # `result.result` is the CLI's account of the final assistant message, and a
    # live run showed it arriving as a 206-character fragment of a reply the
    # model had spent 4,187 completion tokens on - the tail of a JSON document,
    # cut mid-word. Every phase that asks for JSON then failed with "did not
    # return usable JSON" while the answer had in fact arrived intact, delta by
    # delta, in `pieces`.
    #
    # Longer rather than "always prefer the stream" because the stream is not
    # always the whole story: with `include_partial_messages` off, or on a turn
    # whose text the SDK does not emit as deltas, `pieces` is empty and the
    # summary is all there is. Taking whichever carries more is right in both
    # directions and needs no flag to say which case we are in.
    summary = result.result if isinstance(result.result, str) else ""
    answer = text if stopped and text else checked_answer(max(text, summary, key=len))
    # Anthropic exposes no transport request ID here, so receipts carry a local run ID.
    return [usage], answer
