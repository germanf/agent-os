"""Opencode backend — https://opencode.ai (v2 server API).

Supports two execution modes:
1. HTTP / SDK mode (primary): communicates with `opencode serve` v2 via session/event API
2. Subprocess mode (fallback): calls `opencode run --format json` CLI directly
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import httpx
from loguru import logger

from dashboard.agents.opencode_agent import (
    OPCODE_API_URL,
    OPCODE_SERVER_PORT,
    auth,
    get_assistant_text,
    is_server_available,
    resolve_session,
    server_env,
    wait_for_assistant_reply,
)

from .protocol import ChatBackend, Done, NormalizedEvent, TextDelta, ToolUse

_EVENT_TYPES = (
    "session.text.delta",
    "session.tool.called",
    "session.idle",
    "session.execution.failed",
    "session.execution.succeeded",
)


class OpencodeBackend(ChatBackend):
    name = "opencode"

    @property
    def executable(self) -> str:
        return "opencode"

    def validate_available(self) -> bool:
        return is_server_available()

    def _proxy_env(self, proxy_url: str) -> dict[str, str]:
        return {}

    def proxy_env(self) -> dict[str, str]:
        """Forward the v2 server password to the CLI subprocess."""
        env = server_env()
        return {"OPENCODE_PASSWORD": env["OPENCODE_PASSWORD"]} if env.get("OPENCODE_PASSWORD") else {}

    def build_command(
        self,
        message: str,
        session_id: str,
        first: bool,
        project: dict | None = None,
        file_paths: list[str] | None = None,
        context_dirs: list[str] | None = None,
        mcp_manifest: str | None = None,
    ) -> list[str]:
        instructions = (project or {}).get("system_prompt") or ""
        if mcp_manifest:
            instructions = f"{instructions}\n\n{mcp_manifest}" if instructions else mcp_manifest
        preamble = [p for p in (instructions, *(f"Context directory: {d}" for d in (context_dirs or []))) if p]
        if file_paths:
            preamble.append("Attached files: " + ", ".join(file_paths))
        prompt = "\n\n".join(preamble) + "\n\n" + message if preamble else message
        # v2 `opencode run` has no --instructions/--add-dir flags, and session IDs must start with "ses".
        return ["opencode", "run", prompt, "--format", "json", "--server", OPCODE_API_URL]

    def parse_line(self, raw_line: str) -> NormalizedEvent | None:
        if not raw_line or raw_line.isspace():
            return None
        try:
            evt = json.loads(raw_line)
        except (json.JSONDecodeError, TypeError):
            return None

        event_type = evt.get("type")
        part = evt.get("part") or {}

        if event_type == "text":
            content = part.get("text", evt.get("content", ""))
            return TextDelta(content=content) if content else None

        if event_type == "tool_use" or part.get("type") == "tool-call":
            return ToolUse(
                id=part.get("id", evt.get("id", "")),
                name=part.get("name", evt.get("name", "tool")),
                input=part.get("input") or evt.get("input") or {},
            )

        if event_type == "result" or (event_type == "step_finish" and part.get("reason") == "stop"):
            return Done()

        return None

    async def stream_chat(
        self,
        message: str,
        session_id: str,
        first: bool,
        project: dict | None = None,
        file_paths: list[str] | None = None,
        context_dirs: list[str] | None = None,
        mcp_manifest: str | None = None,
    ) -> AsyncIterator[NormalizedEvent]:
        if not is_server_available():
            logger.warning(
                "opencode v2 server not available at {} (run `opencode serve --port {}` and set OPENCODE_PASSWORD)",
                OPCODE_API_URL,
                OPCODE_SERVER_PORT,
            )
            return

        system_prompt = (project or {}).get("system_prompt") if project else ""
        if mcp_manifest:
            system_prompt = f"{system_prompt}\n\n{mcp_manifest}" if system_prompt else mcp_manifest
        preamble = [p for p in (system_prompt, *(f"Context directory: {d}" for d in (context_dirs or []))) if p]
        if file_paths:
            preamble.append("Attached files:\n" + "\n".join(f"- {fp}" for fp in file_paths))
        prompt_text = "\n\n".join(preamble) + "\n\n" + message if preamble else message

        events_url = f"{OPCODE_API_URL}/api/event"
        async with httpx.AsyncClient(base_url=OPCODE_API_URL, auth=auth(), timeout=httpx.Timeout(300.0)) as client:
            sid = await resolve_session(client, session_id, fresh=first)
            # Subscribe before prompting so early text deltas are not missed.
            params = [("types", event_type) for event_type in _EVENT_TYPES]
            done_event = asyncio.Event()

            async def wait_for_reply(prompt_created: float):
                try:
                    await wait_for_assistant_reply(client, sid, prompt_created)
                finally:
                    done_event.set()

            async with client.stream("GET", events_url, params=params) as events:
                prompt_resp = await client.post(f"/api/session/{sid}/prompt", json={"text": prompt_text})
                prompt_resp.raise_for_status()
                prompt_created = float((prompt_resp.json().get("data", {}).get("time") or {}).get("created") or 0)
                line_queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=256)

                async def pump_sse():
                    try:
                        async for raw in events.aiter_lines():
                            await line_queue.put(raw)
                    except (httpx.HTTPError, asyncio.CancelledError):
                        pass
                    finally:
                        line_queue.put_nowait(None)

                waiter = asyncio.create_task(wait_for_reply(prompt_created))
                pump = asyncio.create_task(pump_sse())
                got_text = False
                try:
                    while True:
                        try:
                            raw = await asyncio.wait_for(line_queue.get(), timeout=0.4)
                        except TimeoutError:
                            if done_event.is_set():
                                break
                            continue
                        if raw is None:
                            break
                        line = raw.strip()
                        if not line or line.startswith(":") or not line.startswith("data: "):
                            continue
                        try:
                            evt = json.loads(line[6:])
                        except json.JSONDecodeError:
                            continue
                        data = evt.get("data") or {}
                        if data.get("sessionID") != sid:
                            continue
                        event_type = evt.get("type")
                        if event_type == "session.text.delta":
                            delta = data.get("delta", "")
                            if delta:
                                got_text = True
                                yield TextDelta(content=delta)
                        elif event_type == "session.tool.called":
                            yield ToolUse(
                                id=data.get("id", ""),
                                name="opencode_tool",
                                input=data.get("input") or {},
                            )
                        elif event_type == "session.execution.failed":
                            logger.error("OpenCode execution failed: {}", data.get("error"))
                            done_event.set()
                            break
                        elif event_type in ("session.execution.succeeded", "session.idle"):
                            done_event.set()
                            break
                finally:
                    for task in (waiter, pump):
                        if not task.done():
                            task.cancel()
                        try:
                            await task
                        except asyncio.CancelledError:
                            pass
                if not got_text:
                    text = await get_assistant_text(client, sid)
                    if text:
                        yield TextDelta(content=text)
        yield Done()
