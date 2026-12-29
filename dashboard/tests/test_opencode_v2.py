"""Tests for the OpenCode v2 backend and agent integration."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from types import SimpleNamespace

import httpx

from dashboard.agents import opencode_agent
from dashboard.backends.opencode import OpencodeBackend
from dashboard.backends.protocol import Done, TextDelta, ToolUse


def test_build_command_uses_v2_flags():
    cmd = OpencodeBackend().build_command(
        "fix bug",
        session_id="chat-123",
        first=True,
        project={"system_prompt": "Be concise"},
        file_paths=["a.py"],
        context_dirs=["/repo"],
        mcp_manifest="MCP: memory",
    )
    assert cmd[:3] == ["opencode", "run", "--format", "json"] or cmd[0] == "opencode"
    assert "--format" in cmd and "json" in cmd
    assert "--server" in cmd
    assert "--instructions" not in cmd
    assert "--add-dir" not in cmd
    assert "-s" not in cmd and "-c" not in cmd
    prompt = cmd[2]
    assert "Be concise" in prompt and "MCP: memory" in prompt
    assert "Context directory: /repo" in prompt
    assert "Attached files: a.py" in prompt
    assert "fix bug" in prompt


def test_parse_line_v2_json_events():
    backend = OpencodeBackend()
    evt = backend.parse_line(json.dumps({"type": "text", "part": {"type": "text", "text": "hello"}}))
    assert isinstance(evt, TextDelta) and evt.content == "hello"

    evt = backend.parse_line(json.dumps({"type": "step_finish", "part": {"reason": "stop"}}))
    assert isinstance(evt, Done)

    evt = backend.parse_line(
        json.dumps({"type": "tool_use", "part": {"id": "t1", "name": "read", "input": {"path": "x"}}})
    )
    assert isinstance(evt, ToolUse) and evt.name == "read" and evt.input == {"path": "x"}

    assert backend.parse_line("") is None
    assert backend.parse_line("not json") is None


def test_auth_and_server_env(monkeypatch):
    monkeypatch.setattr(opencode_agent, "OPCODE_PASSWORD", "s3cret")
    creds = opencode_agent.auth()
    assert isinstance(creds, httpx.BasicAuth)
    assert creds._auth_header == httpx.BasicAuth("opencode", "s3cret")._auth_header
    assert opencode_agent.server_env()["OPENCODE_PASSWORD"] == "s3cret"
    assert OpencodeBackend().proxy_env() == {"OPENCODE_PASSWORD": "s3cret"}

    monkeypatch.setattr(opencode_agent, "OPCODE_PASSWORD", "")
    assert opencode_agent.auth() is None
    assert OpencodeBackend().proxy_env() == {}


def test_is_server_available_probes_api(monkeypatch):
    monkeypatch.setattr(opencode_agent.shutil, "which", lambda _: "/usr/bin/opencode")
    monkeypatch.setattr(opencode_agent.httpx, "get", lambda *a, **k: SimpleNamespace(status_code=200))
    assert opencode_agent.is_server_available() is True

    monkeypatch.setattr(opencode_agent.httpx, "get", lambda *a, **k: SimpleNamespace(status_code=401))
    assert opencode_agent.is_server_available() is False

    monkeypatch.setattr(opencode_agent.shutil, "which", lambda _: None)
    assert opencode_agent.is_server_available() is False


def test_get_assistant_text_returns_latest_reply():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["type"] == "assistant"
        assert request.url.params["order"] == "desc"
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "type": "assistant",
                        "time": {"created": 200},
                        "content": [
                            {"type": "reasoning", "text": "think"},
                            {"type": "text", "text": "second"},
                        ],
                    },
                    {
                        "type": "assistant",
                        "time": {"created": 100},
                        "content": [{"type": "text", "text": "first"}],
                    },
                ]
            },
        )

    transport = httpx.MockTransport(handler)

    import asyncio

    async def run():
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await opencode_agent.get_assistant_text(client, "ses_test")

    assert asyncio.run(run()) == "second"


class _FakeEventStream:
    def __init__(self, lines: list[str]):
        self._lines = lines

    async def aiter_lines(self) -> AsyncIterator[str]:
        for line in self._lines:
            yield line

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None


class _FakeClient:
    def __init__(self, event_lines: list[str]):
        self._event_lines = event_lines
        self.posted = []

    def stream(self, method, url, params=None):
        assert method == "GET"
        assert url.endswith("/api/event")
        assert ("types", "session.text.delta") in params
        return _FakeEventStream(self._event_lines)

    async def post(self, url, json=None):
        self.posted.append((url, json))
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"data": {"id": "msg_1", "time": {"created": 100}}},
        )

    async def get(self, url, params=None):
        return SimpleNamespace(
            status_code=200,
            json=lambda: {
                "data": [
                    {"type": "assistant", "time": {"created": 120, "completed": 130}},
                    {"type": "idle", "time": {"created": 140}},
                ]
            },
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None


def test_stream_chat_v2_sse(monkeypatch):
    import asyncio

    from dashboard.backends import opencode as backend_module

    def event(etype: str, data: dict) -> str:
        return "data: " + json.dumps({"type": etype, "data": data})

    lines = [
        ": heartbeat",
        event("server.connected", {"stream": "s1"}),
        event("session.text.delta", {"sessionID": "other", "delta": "ignore"}),
        event("session.text.delta", {"sessionID": "ses_test", "delta": "Hel"}),
        event("session.text.delta", {"sessionID": "ses_test", "delta": "lo"}),
        event("session.idle", {"sessionID": "ses_test"}),
    ]
    fake_client = _FakeClient(lines)

    monkeypatch.setattr(backend_module, "is_server_available", lambda: True)
    monkeypatch.setattr(backend_module, "resolve_session", lambda *a, **k: asyncio.sleep(0, result="ses_test"))
    monkeypatch.setattr(backend_module, "get_assistant_text", lambda *a, **k: asyncio.sleep(0, result=""))
    monkeypatch.setattr(backend_module.httpx, "AsyncClient", lambda **k: fake_client)

    async def run():
        return [evt async for evt in OpencodeBackend().stream_chat("hi", "chat-1", first=True)]

    events = asyncio.run(run())
    assert len(events) == 3
    assert isinstance(events[0], TextDelta) and events[0].content == "Hel"
    assert isinstance(events[1], TextDelta) and events[1].content == "lo"
    assert isinstance(events[2], Done)
    assert fake_client.posted[0][0] == "/api/session/ses_test/prompt"
    assert fake_client.posted[0][1]["text"] == "hi"


def test_chat_completion_waits_for_assistant_message(monkeypatch):
    import asyncio

    calls = {"messages": False}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/session":
            return httpx.Response(200, json={"data": {"id": "ses_test"}})
        if request.url.path == "/api/session/ses_test/prompt":
            return httpx.Response(200, json={"data": {"id": "msg_1", "time": {"created": 100}}})
        if request.url.path == "/api/session/ses_test/message":
            calls["messages"] = True
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "type": "assistant",
                            "time": {"created": 120, "completed": 130},
                            "content": [{"type": "text", "text": "done"}],
                        }
                    ]
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)

    async def run():
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            monkeypatch.setattr(opencode_agent.OpencodeAgent, "_client", lambda self: asyncio.sleep(0, result=client))
            return await opencode_agent.OpencodeAgent()._chat_completion(
                [{"role": "user", "content": "ping"}], session_id="chat-1"
            )

    result = asyncio.run(run())
    assert calls["messages"] is True
    assert result["choices"][0]["message"]["content"] == "done"
    assert result["session_id"] == "ses_test"


def test_chat_routes_honor_chat_backend_env(monkeypatch):
    import asyncio

    from dashboard.models.schemas import ChatCreateRequest
    from dashboard.routes import chats as chats_route

    monkeypatch.setenv("CHAT_BACKEND", "opencode")
    available = {
        "claude": SimpleNamespace(name="claude"),
        "opencode": SimpleNamespace(name="opencode"),
    }
    monkeypatch.setattr("dashboard.backends.discover", lambda: available)
    monkeypatch.setattr(chats_route, "discover", lambda: available)
    created = {}

    async def fake_create_chat(**kwargs):
        created.update(kwargs)
        return kwargs

    monkeypatch.setattr(chats_route.chat_store, "create_chat", fake_create_chat)

    create_chat = chats_route.create_chat.__wrapped__
    asyncio.run(create_chat(SimpleNamespace(), ChatCreateRequest()))
    assert created["tool_backend"] == "opencode"

    asyncio.run(create_chat(SimpleNamespace(), ChatCreateRequest(tool_backend="claude")))
    assert created["tool_backend"] == "claude"

    assert asyncio.run(chats_route._get_backend_for_chat({"tool_backend": "claude"})) == "claude"
    assert asyncio.run(chats_route._get_backend_for_chat({})) == "opencode"
