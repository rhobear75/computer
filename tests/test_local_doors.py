"""The local doors: 127.0.0.1 needs the token, a local Host and no browser Origin; stdio forwards to the app."""
import base64
import json

import anyio
import pytest
from starlette.testclient import TestClient

from rhobear_computer import config, server
from rhobear_computer.core import Result

TOKEN = "t" * 40
PORT = 47365


class FakeComputer:
    def __init__(self):
        self.calls = []

    def call(self, agent, params):
        self.calls.append((agent, params))
        if params.get("action") == "screenshot":
            return Result("Screenshot 1x1px", image=b"\x89PNG", mime="image/png")
        if params.get("action") == "type":
            return Result("consent_denied: The owner did not allow this session.", ok=False)
        return Result("{'ok': True}")


@pytest.fixture
def door():
    computer = FakeComputer()
    computer.asked_whois = []

    def whois(client_port, server_port):
        computer.asked_whois.append((client_port, server_port))
        return computer.program

    computer.program = "c:\\tools\\claude.exe"
    app = server.local_app(computer, TOKEN, PORT, lambda: {"version": "x", "paired": False}, whois=whois)
    with TestClient(app, base_url="http://127.0.0.1:%d" % PORT) as client:
        yield client, computer


AUTH = {"authorization": "Bearer " + TOKEN}


def test_no_token_no_entry(door):
    client, computer = door
    assert client.get("/v1/status").status_code == 401
    assert client.get("/v1/status", headers={"authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/mcp", json={}).status_code == 401
    assert client.post("/v1/call", json={"agent": {}, "params": {"action": "click"}}).status_code == 401
    assert computer.calls == []


def test_a_web_page_can_never_reach_it(door):
    client, computer = door
    # A page in the owner's browser sends an Origin; DNS rebinding arrives with another Host.
    assert client.get("/v1/status", headers={**AUTH, "origin": "https://evil.example"}).status_code == 403
    assert client.get("/v1/status", headers={**AUTH, "host": "evil.example"}).status_code == 403
    assert client.post("/v1/call", headers={**AUTH, "origin": "http://127.0.0.1:%d" % PORT},
                       json={"agent": {}, "params": {"action": "click"}}).status_code == 403
    assert computer.calls == []


def test_the_bridge_call_reaches_the_computer_as_a_local_agent(door):
    client, computer = door
    r = client.post("/v1/call", headers=AUTH, json={"agent": {"client": "Claude Code", "session": "abc", "door": "remote",
                                                              "program": "c:\\fake.exe"},
                                                    "params": {"action": "screenshot"}})
    body = r.json()
    assert r.status_code == 200 and body["ok"] and base64.b64decode(body["image"]) == b"\x89PNG"
    agent, params = computer.calls[0]
    # The door and the program are ours to say (Windows names the program at the other end of the connection).
    assert agent == {"door": "local", "client": "Claude Code", "session": "stdio-abc", "program": "c:\\tools\\claude.exe"}
    assert computer.asked_whois == [(50000, PORT)]               # TestClient's own port
    assert params == {"action": "screenshot"}
    computer.program = None                                       # Windows cannot say: no program, asked each session
    client.post("/v1/call", headers=AUTH, json={"agent": {"client": "Claude Code", "session": "abc"},
                                                "params": {"action": "screenshot"}})
    assert "program" not in computer.calls[1][0]
    assert client.post("/v1/call", headers=AUTH, json={"agent": "x", "params": []}).status_code == 400


def rpc(client, method, params=None, session=None, id_=1):
    headers = {**AUTH, "accept": "application/json, text/event-stream", "content-type": "application/json"}
    if session:
        headers["mcp-session-id"] = session
    body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if id_ is not None:
        body["id"] = id_
    r = client.post("/mcp", headers=headers, json=body)
    data = None
    for line in r.text.splitlines():
        if line.startswith("data:"):
            data = json.loads(line[5:])
    if data is None and r.text.strip().startswith("{"):
        data = r.json()
    return r, data


def test_mcp_over_http_lists_one_tool_and_returns_the_screenshot(door):
    client, computer = door
    r, init = rpc(client, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                         "clientInfo": {"name": "Cursor", "version": "1"}})
    assert r.status_code == 200 and init["result"]["serverInfo"]["name"] == "rhobear-computer"
    sid = r.headers["mcp-session-id"]
    rpc(client, "notifications/initialized", session=sid, id_=None)
    _, listed = rpc(client, "tools/list", session=sid, id_=2)
    tools = listed["result"]["tools"]
    assert [t["name"] for t in tools] == ["computer"]
    props = tools[0]["inputSchema"]["properties"]
    assert "action" in props and "steps" in props
    assert not {"js", "selector", "path", "app"} & set(props)        # no script, selector or file arguments in v1
    _, shot = rpc(client, "tools/call", {"name": "computer", "arguments": {"action": "screenshot"}}, session=sid, id_=3)
    kinds = [c["type"] for c in shot["result"]["content"]]
    assert kinds == ["text", "image"] and shot["result"]["content"][1]["mimeType"] == "image/png"
    agent, _ = computer.calls[0]
    assert agent["door"] == "local" and agent["client"] == "Cursor" and agent["session"] == "mcp-" + sid
    assert agent["program"] == "c:\\tools\\claude.exe"
    _, refused = rpc(client, "tools/call", {"name": "computer", "arguments": {"action": "type", "text": "x"}}, session=sid, id_=4)
    assert refused["result"]["isError"] is True and "consent_denied" in refused["result"]["content"][0]["text"]


def test_stdio_bridge_forwards_and_starts_the_app_when_it_is_down(monkeypatch):
    sent, started = [], []

    def fake_request(port, token, path, body=None, timeout=900):
        sent.append((port, token, path, body))
        if not started:
            raise server.AppNotRunning("down")
        return {"text": "ok", "ok": True, "image": base64.b64encode(b"IMG").decode(), "mime": "image/jpeg"}

    monkeypatch.setattr(server, "bridge_request", fake_request)
    mcp = server.stdio_server(PORT, TOKEN, lambda: started.append(1))

    async def go():
        return await mcp.call_tool("computer", {"action": "screenshot"})

    out = anyio.run(go)
    blocks = out[0] if isinstance(out, tuple) else out
    assert started == [1] and len(sent) == 2
    assert sent[1][2] == "/v1/call" and sent[1][3]["params"] == {"action": "screenshot"}
    assert [b.type for b in blocks] == ["text", "image"] and blocks[1].mimeType == "image/jpeg"


def test_stdio_bridge_says_so_when_the_app_cannot_start(monkeypatch):
    def down(*_a, **_k):
        raise server.AppNotRunning("down")

    monkeypatch.setattr(server, "bridge_request", down)
    mcp = server.stdio_server(PORT, TOKEN, lambda: None)

    async def go():
        return await mcp.call_tool("computer", {"action": "click", "x": 1, "y": 1})

    with pytest.raises(Exception, match="not_running"):
        anyio.run(go)


def test_settings_ignore_values_of_the_wrong_type(home):
    home.mkdir(parents=True, exist_ok=True)
    (home / "settings.json").write_text(json.dumps({
        "trust_local": "yes", "session_idle_minutes": -5, "local_port": True, "relay_url": 7, "log_typed_text": 1}))
    s = config.load_settings()
    assert s["trust_local"] is False and s["session_idle_minutes"] == 15 and s["local_port"] == config.DEFAULT_PORT
    assert s["relay_url"] == config.DEFAULT_RELAY and s["log_typed_text"] is False
    assert config.save_setting("trust_local", True)["trust_local"] is True
    with pytest.raises(KeyError):
        config.save_setting("anything_else", 1)


def test_the_local_token_is_made_once_and_kept_private(home):
    import os
    import stat
    token = config.local_token()
    assert len(token) >= 32 and config.local_token() == token
    if os.name == "posix":
        assert stat.S_IMODE(os.stat(home / "local.token").st_mode) == 0o600


def test_pairing_is_saved_and_cleared(home):
    assert config.load_device() is None
    config.save_device("d1", "PC", "a***@example.com", "rho_cmp_dt_secret", "https://computer.rhobear.ai")
    device = config.load_device()
    assert device["token"] == "rho_cmp_dt_secret" and device["account"] == "a***@example.com"
    config.clear_device("rho_cmp_dt_secret")
    assert config.load_device() is None
