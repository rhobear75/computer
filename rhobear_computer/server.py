"""The `computer` tool as an MCP server, for agents on this machine.

Two local doors, one tool:
  - 127.0.0.1 (Streamable HTTP at /mcp, bearer token): served by the running app, see `local_app`.
  - stdio (`rhobear-computer mcp`): a thin bridge a harness launches; it forwards each call to the running app,
    so there is one owner of the desktop, one consent question and one log, whichever door an agent used.
"""
import base64
import hmac
import json
import urllib.error
import urllib.request
import uuid
from typing import Annotated

import anyio
from mcp.server.fastmcp import Context, FastMCP, Image
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field

from . import __version__, config

INSTRUCTIONS = (
    "RHOBEAR Computer lets you use the owner's computer through one tool, `computer`. The owner approves you once "
    "on the computer, sees a teal frame and cursor while you work, and can stop you with Esc at any time. "
    "If a call is refused (consent_denied, stopped, password_field, own_controls), do not retry or work around it: "
    "tell the owner what you need."
)



def instructions(notes: str) -> str:
    """The server instructions, with the owner's notes for agents when there are any."""
    return INSTRUCTIONS + ("\n\nThe owner's notes for agents (written by the owner on this computer):\n" + notes
                           if notes else "")


DESCRIPTION = """Use the owner's computer: look at the screen, move the mouse, type. The owner watches and can stop you (Esc).

LOOK: screenshot [monitor, maxdim, format=png|jpeg] | zoom(box=[x,y,w,h]) | windows | screens | cursor |
window_list | window_shot(title): one window on its own, even when it is behind others.
ACT (real mouse and keyboard): click / double_click / right_click / middle_click / triple_click(x,y) | move(x,y) |
drag(x,y,x2,y2) or drag(points=[[x,y],...]) | scroll(amount,x,y) | type(text) | key(key) | hotkey(keys) |
focus(title) | down/up(button) | wait(seconds) | batch(steps=[...]).

x/y are pixels in your latest screenshot, so take one first and click what you see. Look one action at a time
while exploring; once you know the clicks, run them as one batch that ends with a screenshot.
While a password field has the keyboard, your typing and any key that could make a character are refused (unless
the owner allows it from the tray); this governs what you send, it is not a promise about every way text can arrive.
You cannot click, focus or capture RHOBEAR Computer's own windows. Ask the owner instead.
A refusal (consent_denied, stopped, ...) means the owner said no or pressed Stop: do not retry, tell the owner."""


def build(call, name: str = "rhobear-computer", notes: str = "", **settings) -> FastMCP:
    """`call(ctx, params) -> (text, ok, image_bytes | None, mime | None)` runs one tool call (it may block)."""
    mcp = FastMCP(name, instructions=instructions(notes), **settings)

    @mcp.tool(description=DESCRIPTION)
    async def computer(
        ctx: Context,
        action: Annotated[str, Field(description="What to do: screenshot, click, type, key, batch, ... (see the description)")],
        x: float | None = None,
        y: float | None = None,
        x2: float | None = None,
        y2: float | None = None,
        box: Annotated[list[float] | None, Field(description="zoom only: [x, y, w, h] in the last screenshot's pixels")] = None,
        text: Annotated[str | None, Field(description="type only: the text to type")] = None,
        key: Annotated[str | None, Field(description='key only: one key name, e.g. "enter", "tab", "esc", "f5", "a"')] = None,
        keys: Annotated[list[str] | None, Field(description='hotkey only: keys pressed together, e.g. ["ctrl","s"]')] = None,
        amount: Annotated[float | None, Field(description="scroll only: wheel clicks, positive is up")] = None,
        button: Annotated[str | None, Field(description="down/up/drag: left, right or middle")] = None,
        monitor: Annotated[int | None, Field(description="screenshot only: which monitor (1 is the main one, 0 is all of them)")] = None,
        scale: float | None = None,
        maxdim: Annotated[int | None, Field(description="screenshot only: longest side of the image in pixels (default 1920)")] = None,
        format: Annotated[str | None, Field(description="screenshot only: png (exact) or jpeg (smaller)")] = None,
        title: Annotated[str | None, Field(description="focus / window_shot: part of the window's title")] = None,
        seconds: float | None = None,
        duration: float | None = None,
        steps: Annotated[list[dict] | None, Field(description=(
            'batch only: pre-planned actions run back to back with quick glides and no looking in between, e.g. '
            '[{"action":"click","x":120,"y":80},{"action":"type","text":"hi"},{"action":"key","key":"enter"},'
            '{"action":"wait","seconds":0.5},{"action":"screenshot"}]. Stops at the first failure or when the owner '
            'presses Esc. End with a screenshot step.'))] = None,
        fast: Annotated[bool | None, Field(description="quick glide (batch steps use it by default)")] = None,
        points: Annotated[list[list[float]] | None, Field(description=(
            'drag only: a path [[x,y],...] drawn with the button held, for curves, circles and signatures '
            '(about 16-32 points for a circle). The cursor glides through every point.'))] = None,
    ):
        params = {k: v for k, v in dict(
            action=action, x=x, y=y, x2=x2, y2=y2, box=box, text=text, key=key, keys=keys, amount=amount,
            button=button, monitor=monitor, scale=scale, maxdim=maxdim, format=format, title=title, seconds=seconds,
            duration=duration, steps=steps, fast=fast, points=points).items() if v is not None}
        result_text, ok, image, mime = await anyio.to_thread.run_sync(call, ctx, params)
        if not ok and not image:
            raise ToolError(result_text)
        if image:
            return [result_text, Image(data=image, format="jpeg" if mime == "image/jpeg" else "png")]
        return result_text

    return mcp


def client_name(ctx: Context) -> str:
    try:
        return str(ctx.session.client_params.clientInfo.name)[:60] or "Local agent"
    except Exception:
        return "Local agent"


# ---------------------------------------------------------------- the app's own 127.0.0.1 server
def local_app(computer, token: str, port: int, status, whois=None):
    """The ASGI app the running program serves on 127.0.0.1: /mcp (Streamable HTTP) for local MCP clients and
    /v1/call for the stdio bridge. Every request needs the local bearer token, a local Host and no Origin (a web
    page in the owner's browser must never be able to reach it). `whois(client_port, server_port)` names the program
    at the other end of the connection (guard_win.caller_program); the owner's yes is remembered per program."""
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    hosts = ["127.0.0.1:%d" % port, "localhost:%d" % port]

    def program_of(request) -> str | None:
        try:
            return whois(request.client.port, port) if whois and request.client else None
        except Exception:
            return None

    def local_agent(client: str, session: str, request) -> dict:
        agent = {"door": "local", "client": client, "session": session}
        program = program_of(request)
        if program:
            agent["program"] = str(program)[:400]
        return agent

    def call(ctx: Context, params: dict):
        request = ctx.request_context.request
        session = "mcp-%s" % (request.headers.get("mcp-session-id") or id(ctx.session))
        r = computer.call(local_agent(client_name(ctx), session, request), params)
        return r.text, r.ok, r.image, r.mime

    # The notes as they are now; edits after start reach agents with their first result (core._with_notes).
    mcp = build(call, notes=getattr(computer, "owner_notes", str)(), transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=[]))
    inner = mcp.streamable_http_app()

    async def bridge_call(request: Request):
        try:
            body = await request.json()
            agent, params = body["agent"], body["params"]
            if not isinstance(agent, dict) or not isinstance(params, dict):
                raise ValueError
        except Exception:
            return JSONResponse({"error": "bad_request"}, status_code=400)
        def run():
            who = local_agent(str(agent.get("client") or "Local agent")[:60],
                              "stdio-%s" % str(agent.get("session") or "")[:64], request)
            return computer.call(who, params)

        r = await anyio.to_thread.run_sync(run)
        return JSONResponse({"text": r.text, "ok": r.ok, "mime": r.mime,
                             "image": base64.b64encode(r.image).decode("ascii") if r.image else None})

    async def get_status(_request: Request):
        return JSONResponse(status())

    inner.router.routes.append(Route("/v1/call", bridge_call, methods=["POST"]))
    inner.router.routes.append(Route("/v1/status", get_status, methods=["GET"]))
    expected = ("Bearer " + token).encode()

    async def app(scope, receive, send):
        if scope["type"] != "http":
            return await inner(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        refuse = None
        if headers.get(b"host", b"").decode("latin-1") not in hosts or b"origin" in headers:
            refuse = (403, b'{"error":"forbidden"}')
        elif not hmac.compare_digest(headers.get(b"authorization", b""), expected):
            refuse = (401, b'{"error":"unauthorized"}')
        if refuse:
            await send({"type": "http.response.start", "status": refuse[0],
                        "headers": [(b"content-type", b"application/json")]})
            return await send({"type": "http.response.body", "body": refuse[1]})
        return await inner(scope, receive, send)

    return app


# ---------------------------------------------------------------- the stdio bridge
class AppNotRunning(Exception):
    pass


def bridge_request(port: int, token: str, path: str, body: dict | None = None, timeout: float = 900):
    request = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (port, path), method="POST" if body is not None else "GET",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"authorization": "Bearer " + token, "content-type": "application/json"})
    try:
        # No proxy: this never leaves the machine.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=timeout) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as error:
        raise RuntimeError("RHOBEAR Computer refused the local call (%s)" % error.code) from None
    except (urllib.error.URLError, OSError) as error:
        raise AppNotRunning(str(error)) from None


def stdio_server(port: int, token: str, ensure_running) -> FastMCP:
    """The MCP server a harness launches over stdio. `ensure_running()` starts the app when it is not up."""
    session = uuid.uuid4().hex

    def call(ctx: Context, params: dict):
        body = {"agent": {"client": client_name(ctx), "session": session}, "params": params}
        try:
            r = bridge_request(port, token, "/v1/call", body)
        except AppNotRunning:
            ensure_running()
            try:
                r = bridge_request(port, token, "/v1/call", body)
            except AppNotRunning:
                return ("not_running: RHOBEAR Computer is not running on this computer. Ask the owner to start it.",
                        False, None, None)
        image = base64.b64decode(r["image"]) if r.get("image") else None
        return r["text"], bool(r["ok"]), image, r.get("mime")

    return build(call, notes=config.owner_notes())


__all__ = ["build", "local_app", "stdio_server", "bridge_request", "AppNotRunning", "__version__"]
