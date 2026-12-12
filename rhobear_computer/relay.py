"""The "from anywhere" door: this program dials OUT to the relay and waits for its owner's agents.

No port is opened on this machine and nothing can reach it uninvited: the relay only forwards calls from agents
signed in to the account this machine was paired with, and every call still passes the same gate as a local one
(the owner's consent on this machine, Stop, the password and own-window rules, the log).

Pairing is a device-code flow: this machine shows a code, the owner types it in at the relay's pairing page while
signed in, and the machine receives a token that identifies it from then on.
"""
import base64
import json
import platform
import queue
import random
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__, config

MAX_FRAME = 24 * 1024 * 1024
CLOSE_REVOKED = 4004


class RelayError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status   # the HTTP status when the relay answered with an error


def check_url(url: str) -> str:
    """The relay carries the pairing token, so it must be https (plain http only for a relay on this machine)."""
    parts = urllib.parse.urlsplit(url)
    local = parts.hostname in ("127.0.0.1", "localhost", "::1")
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise RelayError("The relay address must start with https://")
    if not parts.hostname or parts.username or parts.password:
        raise RelayError("The relay address is not a plain https address")
    return url.rstrip("/")


def _hang_up(ws) -> None:
    """End a connection now, from any thread. The socket is shut down under its reader, which then tears the
    connection down itself. Closing it instead (WebSocketApp.close) waits up to 3 s for the relay's reply, and
    closing the file under a reader that is waiting on it leaves that reader asleep until its 10 s ping timeout."""
    ws.keep_running = False
    raw = getattr(getattr(ws, "sock", None), "sock", None)
    if raw is not None:
        try:
            raw.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


def machine_name() -> str:
    return (platform.node() or socket.gethostname() or "My computer")[:40]


def _post(url: str, body: dict, token: str | None = None, timeout: float = 20) -> dict:
    headers = {"content-type": "application/json", "accept": "application/json",
               "user-agent": "rhobear-computer/%s" % __version__}
    if token:
        headers["authorization"] = "Bearer " + token
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            answer = json.loads(response.read(1 << 20).decode() or "{}")
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read(1 << 16).decode()).get("error")
        except Exception:
            detail = None
        raise RelayError("%s (%s)" % (detail or "the relay refused the request", error.code), error.code) from None
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise RelayError("could not reach the relay: %s" % getattr(error, "reason", error)) from None
    if not isinstance(answer, dict):
        raise RelayError("the relay sent an answer this program does not understand")
    return answer


# ---------------------------------------------------------------- pairing
def pair_start(relay_url: str) -> dict:
    """Ask the relay for a pairing code. Returns {device_code, user_code, verification_uri, expires_in, interval}."""
    answer = _post(check_url(relay_url) + "/v1/computer/pair/start",
                   {"name": machine_name(), "platform": platform.system().lower(), "version": __version__})
    for key in ("device_code", "user_code", "verification_uri"):
        if not isinstance(answer.get(key), str) or not answer[key]:
            raise RelayError("the relay sent an answer this program does not understand")
    # The page opens in the owner's browser: it must be the relay's own page, never wherever an answer points.
    if urllib.parse.urlsplit(answer["verification_uri"]).netloc != urllib.parse.urlsplit(relay_url).netloc \
            or not answer["verification_uri"].startswith(("https://", "http://")):
        raise RelayError("the relay sent a pairing page on another site")
    return answer


def pair_wait(relay_url: str, start: dict, cancelled=lambda: False, sleep=time.sleep) -> dict | None:
    """Poll until the owner approves on the pairing page. Returns {device_id, device_token, account} or None when
    the code expired, was refused or the wait was cancelled."""
    url = check_url(relay_url) + "/v1/computer/pair/poll"
    interval = min(15.0, max(1.0, float(start.get("interval") or 3)))
    deadline = time.monotonic() + min(1800.0, max(30.0, float(start.get("expires_in") or 600)))
    while time.monotonic() < deadline and not cancelled():
        sleep(interval)
        try:
            answer = _post(url, {"device_code": start["device_code"]})
        except RelayError:
            continue  # a dropped connection is not a no
        status = answer.get("status")
        if status == "approved" and isinstance(answer.get("device_token"), str) and isinstance(answer.get("device_id"), str):
            return {"device_id": answer["device_id"], "device_token": answer["device_token"],
                    "account": str(answer.get("account") or "")[:120]}
        if status in ("denied", "expired"):
            return None
    return None


def unpair(relay_url: str, token: str) -> bool:
    """Tell the relay to forget this machine, always after the local side has let go (the connection is dropped and
    the token is recorded as revoked). True when the relay has forgotten it: it said so, or it no longer knows the
    token (401)."""
    try:
        _post(check_url(relay_url) + "/v1/computer/unpair", {}, token=token, timeout=10)
        return True
    except RelayError as error:
        return error.status == 401


# ---------------------------------------------------------------- the connection
class RelayClient:
    """Keeps one outbound WebSocket to the relay while this machine is paired, and answers its requests."""

    def __init__(self, computer, on_state=lambda state: None, on_revoked=lambda: None):
        self.computer, self.on_state, self.on_revoked = computer, on_state, on_revoked
        self.state = "off"
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._ws = None
        self._thread = None
        self._jobs: queue.Queue = queue.Queue(maxsize=8)
        self._cancelled: set[str] = set()
        self._cancel_lock = threading.Lock()
        self._forgotten = threading.Event()   # unpaired in this run: do not dial, whatever is on disk
        self._state_lock = threading.Lock()   # "connected" is never shown after the pairing was forgotten

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="relay", daemon=True)
        self._thread.start()
        threading.Thread(target=self._work, name="relay-worker", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        self._jobs.put(None)
        ws = self._ws
        if ws:
            _hang_up(ws)

    def reconnect(self) -> None:
        """A new pairing was saved: drop the socket and dial with it."""
        self._forgotten.clear()
        self._drop()
        self._wake.set()

    def forget(self) -> None:
        """Unpaired: the connection ends now, what it had queued is thrown away, and nothing dials again until a
        new pairing is saved, even if the old token could not be deleted from disk."""
        with self._state_lock:
            self._forgotten.set()
            self._set("unpaired")
        self._drop()
        self._wake.set()

    def _drop(self) -> None:
        ws, self._ws = self._ws, None   # calls that came over it are no longer current: see _current
        if ws:
            _hang_up(ws)   # a definite local disconnect: at once, waiting for nobody
        try:
            while True:
                self._jobs.get_nowait()
        except queue.Empty:
            pass

    def _current(self, ws) -> bool:
        """True while `ws` is the live connection. A call belongs to the connection it came over: when that ends
        (unpaired, revoked, the network dropped) the call is not started, and it stops if it is running, because
        nobody is left to see its answer."""
        return ws is not None and ws is self._ws and not self._forgotten.is_set()

    def _set(self, state: str) -> None:
        if state != self.state:
            self.state = state
            try:
                self.on_state(state)
            except Exception:
                pass

    def _run(self) -> None:
        import websocket
        delay = 1.0
        while not self._stop.is_set():
            device = None if self._forgotten.is_set() else config.load_device()
            if not device:
                self._set("unpaired")
                self._wake.wait(30)
                self._wake.clear()
                continue
            try:
                base = check_url(device["relay_url"] or config.load_settings()["relay_url"])
            except RelayError:
                self._set("offline")
                self._wake.wait(60)
                self._wake.clear()
                continue
            url = ("wss://" if base.startswith("https://") else "ws://") + base.split("://", 1)[1] + "/v1/computer/connect"
            revoked, opened = [False], [False]

            def on_open(ws):
                with self._state_lock:
                    if not self._current(ws):
                        _hang_up(ws)   # unpaired between dialling and connecting: say nothing, hang up
                        return
                    opened[0] = True
                    self._set("connected")
                ws.send(json.dumps({"type": "hello", "version": __version__, "name": machine_name(),
                                    "platform": platform.system().lower()}))

            def on_message(ws, message):
                self._on_frame(ws, message, revoked)

            def on_close(_ws, code, _reason):
                if code == CLOSE_REVOKED:
                    revoked[0] = True

            def on_error(_ws, error):
                # A handshake refused with 401 means the relay no longer knows this machine.
                if getattr(error, "status_code", None) == 401:
                    revoked[0] = True

            ws = self._ws = websocket.WebSocketApp(url, header=["Authorization: Bearer " + device["token"],
                                                                 "User-Agent: rhobear-computer/%s" % __version__],
                                                   on_open=on_open, on_message=on_message, on_close=on_close,
                                                   on_error=on_error)
            if self._forgotten.is_set() or self._stop.is_set():
                self._ws = None      # unpaired while this connection was being set up: it is never opened
                continue
            try:
                ws.run_forever(ping_interval=25, ping_timeout=10)
            except Exception:
                pass
            if self._ws is ws:
                self._ws = None
            if self._stop.is_set():
                break
            if self._forgotten.is_set() and not revoked[0]:
                self._set("unpaired")   # the owner unpaired: not "offline", and no redial delay to wait out
                continue
            if revoked[0]:
                # The relay no longer knows this machine. Only THIS token is deleted (a pairing saved since is kept);
                # if it cannot be deleted it is recorded as revoked, and if even that fails dialling stays off for
                # this run rather than trying the dead token again and again.
                self._forgotten.set()
                self._drop()
                if config.clear_device(device["token"]) or config.revoke_device(device["token"]):
                    self._forgotten.clear()
                self._set("unpaired")
                try:
                    self.on_revoked()
                except Exception:
                    pass
                continue
            self._set("offline")
            delay = 1.0 if opened[0] else min(60.0, delay * 2)
            self._wake.wait(delay + random.uniform(0, delay / 2))
            self._wake.clear()
        self._set("off")

    def _on_frame(self, ws, message, revoked) -> None:
        if not isinstance(message, str) or len(message) > 1 << 20:
            return
        try:
            frame = json.loads(message)
        except ValueError:
            return
        if not isinstance(frame, dict):
            return
        if frame.get("type") == "revoked":
            revoked[0] = True
            ws.close()
            return
        if not isinstance(frame.get("id"), str) or len(frame["id"]) > 64:
            return
        if frame.get("type") == "cancel":
            # The relay stopped waiting for this call: do not start it, and stop it if it is running.
            with self._cancel_lock:
                if len(self._cancelled) >= 64:
                    self._cancelled.clear()
                self._cancelled.add(frame["id"])
            return
        if frame.get("type") != "request":
            return
        try:
            self._jobs.put_nowait((ws, frame))
        except queue.Full:
            self._reply(ws, frame["id"], False, "busy: this computer is still working on earlier calls.")

    def _work(self) -> None:
        while not self._stop.is_set():
            job = self._jobs.get()
            if job is None:
                continue
            ws, frame = job
            call_id = frame["id"]

            def cancelled(call_id=call_id, ws=ws) -> bool:
                if not self._current(ws):
                    return True
                with self._cancel_lock:
                    return call_id in self._cancelled

            if cancelled():
                with self._cancel_lock:
                    self._cancelled.discard(call_id)
                continue
            agent, params = frame.get("agent"), frame.get("params")
            if not isinstance(agent, dict) or not isinstance(params, dict):
                self._reply(ws, frame["id"], False, "bad_request: the relay sent a call this program does not understand.")
                continue
            who = {"door": "remote", "client": str(agent.get("client") or "Remote agent")[:60],
                   "session": str(agent.get("session") or "")[:64]}
            if agent.get("agent"):
                who["agent"] = str(agent["agent"])[:64]   # the app's stable id: the owner's yes is kept under it
            if params.get("action") in ("screenshot", "zoom", "window_shot"):
                params.setdefault("format", "jpeg")  # smaller pictures for agents far away
            try:
                r = self.computer.call(who, params, cancelled=cancelled)
                self._reply(ws, frame["id"], r.ok, r.text, r.image, r.mime)
            except Exception as exc:  # noqa: BLE001
                self._reply(ws, frame["id"], False, "failed: %s" % type(exc).__name__)
            finally:
                with self._cancel_lock:
                    self._cancelled.discard(call_id)

    @staticmethod
    def _reply(ws, call_id: str, ok: bool, text: str, image: bytes | None = None, mime: str | None = None) -> None:
        frame = {"type": "response", "id": call_id, "ok": bool(ok), "text": text}
        if image:
            frame["image"] = {"mime": mime or "image/png", "data": base64.b64encode(image).decode("ascii")}
        data = json.dumps(frame)
        if len(data) > MAX_FRAME:
            data = json.dumps({"type": "response", "id": call_id, "ok": False,
                               "text": "too_large: that picture is too big to send. Use a smaller maxdim or format=jpeg."})
        try:
            ws.send(data)
        except Exception:
            pass  # the socket dropped; the relay tells the agent the computer went offline
