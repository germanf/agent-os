"""OpenCode v2 server integration and developer agent capability."""

from __future__ import annotations

import asyncio
import os
import shutil
import time
import uuid

import httpx
from loguru import logger

from .protocol import AgentContext, AgentResult, DeveloperCapability

OPCODE_SERVER_PORT = int(os.environ.get("OPCODE_SERVER_PORT", "8899"))
OPCODE_SERVER_HOST = os.environ.get("OPCODE_SERVER_HOST", "127.0.0.1")
OPCODE_API_URL = f"http://{OPCODE_SERVER_HOST}:{OPCODE_SERVER_PORT}"
OPCODE_USERNAME = "opencode"
OPCODE_PASSWORD = os.environ.get("OPENCODE_PASSWORD", "")
OPCODE_WORKDIR = os.environ.get("OPCODE_WORKDIR", "")

_session_map: dict[str, str] = {}
_server_proc: asyncio.subprocess.Process | None = None


def auth() -> httpx.BasicAuth | None:
    """Return Basic auth credentials required by the OpenCode v2 server."""
    return httpx.BasicAuth(OPCODE_USERNAME, OPCODE_PASSWORD) if OPCODE_PASSWORD else None


def server_env() -> dict[str, str]:
    """Environment variables to pass when spawning the OpenCode v2 server."""
    env = dict(os.environ)
    if OPCODE_PASSWORD:
        env["OPENCODE_PASSWORD"] = OPCODE_PASSWORD
    return env


def is_server_available() -> bool:
    """Probe the OpenCode v2 /api/info endpoint (PATH alone is not enough)."""
    if shutil.which("opencode") is None:
        return False
    try:
        resp = httpx.get(f"{OPCODE_API_URL}/api/info", auth=auth(), timeout=0.5)
        return resp.status_code == 200
    except httpx.HTTPError:
        return False


async def start_server() -> bool:
    global _server_proc
    if not is_server_available():
        logger.info("opencode not found on PATH — SDK agent disabled")
        return False

    if _server_proc is not None and _server_proc.returncode is None:
        logger.debug("opencode server already running")
        return True

    cmd = [
        "opencode", "serve",
        "--port", str(OPCODE_SERVER_PORT),
        "--hostname", OPCODE_SERVER_HOST,
    ]

    logger.info("Starting opencode server on {}:{}", OPCODE_SERVER_HOST, OPCODE_SERVER_PORT)
    try:
        _server_proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=server_env(),
        )
    except FileNotFoundError:
        logger.warning("opencode binary not found — SDK agent disabled")
        return False

    for _ in range(25):
        if _server_proc.returncode is not None:
            _, stderr = await _server_proc.communicate()
            logger.error("opencode server exited immediately: {}", stderr.decode() if stderr else "unknown")
            _server_proc = None
            return False
        try:
            resp = await httpx.get(f"{OPCODE_API_URL}/api/info", auth=auth(), timeout=0.5)
            if resp.status_code == 200:
                logger.info("opencode server started (PID {})", _server_proc.pid)
                return True
        except httpx.HTTPError:
            pass
        await asyncio.sleep(0.2)

    logger.error("opencode server did not become ready on {}", OPCODE_API_URL)
    return False


async def stop_server() -> None:
    global _server_proc
    if _server_proc is not None and _server_proc.returncode is None:
        logger.info("Stopping opencode server (PID {})", _server_proc.pid)
        try:
            _server_proc.terminate()
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(_server_proc.wait(), timeout=10)
        except TimeoutError:
            logger.warning("opencode server did not terminate in time, killing")
            try:
                _server_proc.kill()
            except ProcessLookupError:
                pass
            await _server_proc.wait()
        _server_proc = None


async def create_session(client: httpx.AsyncClient, title: str | None = None) -> str:
    """Create an OpenCode v2 session (ids must start with 'ses')."""
    body: dict = {}
    if title:
        body["title"] = title
    if OPCODE_WORKDIR:
        body["location"] = {"directory": OPCODE_WORKDIR}
    resp = await client.post("/api/session", json=body)
    resp.raise_for_status()
    return resp.json()["data"]["id"]


async def resolve_session(client: httpx.AsyncClient, session_id: str, *, fresh: bool = False) -> str:
    """Map an agent-os chat/session id to a live OpenCode v2 session id."""
    if not fresh and session_id in _session_map:
        sid = _session_map[session_id]
        check = await client.get(f"/api/session/{sid}")
        if check.status_code == 200:
            return sid
        _session_map.pop(session_id, None)
    sid = await create_session(client)
    _session_map[session_id] = sid
    return sid


async def get_assistant_text(client: httpx.AsyncClient, session_id: str) -> str:
    """Extract the latest assistant text from an OpenCode v2 session."""
    resp = await client.get(
        f"/api/session/{session_id}/message",
        params={"type": "assistant", "order": "desc"},
    )
    resp.raise_for_status()
    messages = resp.json().get("data", [])
    # /api/session/{id}/message defaults to newest-first; sort explicitly
    # by creation time so the result does not depend on the server order.
    def created(msg: dict) -> float:
        return float((msg.get("time") or {}).get("created") or 0)

    for msg in sorted(messages, key=created, reverse=True):
        if msg.get("type") not in (None, "assistant"):
            continue
        text = "\n".join(
            part.get("text", "")
            for part in msg.get("content", [])
            if part.get("type") == "text"
        )
        if text:
            return text
    return ""


async def wait_for_assistant_reply(
    client: httpx.AsyncClient,
    session_id: str,
    prompt_created: float,
    *,
    timeout: float = 300,
) -> None:
    """Wait until a fresh assistant message completes.

    OpenCode v2 does not reliably emit ``session.idle`` on ``/api/event`` and
    ``/api/experimental/session/{id}/wait`` can return 204 before the agent starts,
    so poll message state instead.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            resp = await client.get(f"/api/session/{session_id}/message", params={"order": "asc"})
            if resp.status_code == 200:
                fresh = [
                    m for m in resp.json().get("data", [])
                    if (m.get("time") or {}).get("created", 0) >= prompt_created
                ]
                if any(
                    m.get("type") == "assistant" and (m.get("time") or {}).get("completed")
                    for m in fresh
                ):
                    return
        except httpx.HTTPError as exc:
            logger.warning("OpenCode completion poll failed: {}", exc)
        await asyncio.sleep(0.25)


class OpencodeAgent(DeveloperCapability):
    def __init__(self) -> None:
        self._http_client: httpx.AsyncClient | None = None

    @property
    def description(self) -> str:
        return "OpenCode v2-powered software engineering agent"

    async def _client(self) -> httpx.AsyncClient:
        if self._http_client is None or self._http_client.is_closed:
            self._http_client = httpx.AsyncClient(
                base_url=OPCODE_API_URL, auth=auth(), timeout=300
            )
        return self._http_client

    async def _chat_completion(self, messages: list[dict], session_id: str | None = None) -> dict:
        """Send a prompt through the OpenCode v2 session API and return the assistant reply."""
        client = await self._client()
        sid = await resolve_session(client, session_id or uuid.uuid4().hex[:12])
        prompt = "\n\n".join(f"{m.get('role', 'user').upper()}: {m.get('content', '')}" for m in messages)
        resp = await client.post(f"/api/session/{sid}/prompt", json={"text": prompt})
        resp.raise_for_status()
        prompt_created = float((resp.json().get("data", {}).get("time") or {}).get("created") or 0)
        await wait_for_assistant_reply(client, sid, prompt_created)
        text = await get_assistant_text(client, sid)
        return {
            "choices": [{"message": {"role": "assistant", "content": text}}],
            "session_id": sid,
        }

    async def _execute(self, user_msg: str, context: AgentContext) -> AgentResult:
        messages = [
            {"role": "system", "content": context.system_prompt or "You are a software engineer."},
            {"role": "user", "content": user_msg},
        ]
        try:
            result = await self._chat_completion(messages)
            content = result["choices"][0]["message"]["content"]
            return AgentResult(
                success=True,
                summary=content[:200],
                details={"session_id": result["session_id"], "full_output": content},
            )
        except httpx.HTTPError as exc:
            logger.error("OpencodeAgent call failed: {}", exc)
            return AgentResult(success=False, summary=str(exc))

    async def fix_bug(self, description: str, context: AgentContext) -> AgentResult:
        return await self._execute(f"Fix the following bug:\n\n{description}", context)

    async def implement_feature(self, spec: str, context: AgentContext) -> AgentResult:
        return await self._execute(f"Implement the following feature:\n\n{spec}", context)

    async def refactor(self, target: str, description: str, context: AgentContext) -> AgentResult:
        return await self._execute(f"Refactor {target}:\n\n{description}", context)
