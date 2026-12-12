"""The remote door: pairing by code, an outbound socket only, and every remote call through the same gate."""
import base64
import http.server
import json
import os
import threading
import time

import pytest
from websockets.sync.server import serve

from rhobear_computer import config, relay
from rhobear_computer.core import Result


class FakeRelayHttp:
    """Just enough of the relay's pairing API, on 127.0.0.1."""

    def __init__(self):
        self.seen, self.poll_answers, self.start_answer, self.unpair_status = [], [], None, 200
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
                outer.seen.append((self.path, body, self.headers.get("authorization")))
                if self.path == "/v1/computer/pair/start":
                    answer = outer.start_answer or {
                        "device_code": "dc-secret", "user_code": "ABCD-EFGH", "expires_in": 600, "interval": 1,
                        "verification_uri": outer.url + "/pair",
                        "verification_uri_complete": outer.url + "/pair?code=ABCD-EFGH"}
                elif self.path == "/v1/computer/pair/poll":
                    answer = outer.poll_answers.pop(0) if outer.poll_answers else {"status": "pending"}
                else:
                    answer = {"ok": True} if outer.unpair_status == 200 else {"error": "nope"}
                data = json.dumps(answer).encode()
                self.send_response(200 if self.path != "/v1/computer/unpair" else outer.unpair_status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def fake_http():
    f = FakeRelayHttp()
    yield f
    f.close()


def test_the_relay_must_be_https():
    assert relay.check_url("https://computer.rhobear.ai/") == "https://computer.rhobear.ai"
    assert relay.check_url("http://127.0.0.1:9") == "http://127.0.0.1:9"       # a relay on this machine, for tests
    for bad in ("http://computer.rhobear.ai", "ftp://x", "https://user:pw@host", "computer.rhobear.ai", ""):
        with pytest.raises(relay.RelayError):
            relay.check_url(bad)


def test_pairing_shows_a_code_and_waits_for_the_owner(fake_http):
    start = relay.pair_start(fake_http.url)
    assert start["user_code"] == "ABCD-EFGH"
    path, body, _ = fake_http.seen[0]
    assert path == "/v1/computer/pair/start" and body["name"] and "version" in body
    fake_http.poll_answers = [{"status": "pending"},
                              {"status": "approved", "device_id": "d1", "device_token": "tok", "account": "a***@x.com"}]
    done = relay.pair_wait(fake_http.url, start, sleep=lambda _s: None)
    assert done == {"device_id": "d1", "device_token": "tok", "account": "a***@x.com"}
    assert [s[1] for s in fake_http.seen[1:]] == [{"device_code": "dc-secret"}] * 2


def test_pairing_refused_or_expired_changes_nothing(fake_http):
    start = relay.pair_start(fake_http.url)
    fake_http.poll_answers = [{"status": "denied"}]
    assert relay.pair_wait(fake_http.url, start, sleep=lambda _s: None) is None
    fake_http.poll_answers = [{"status": "approved"}]                          # approved, but no token: not a pairing
    assert relay.pair_wait(fake_http.url, dict(start, expires_in=0), sleep=lambda _s: None, cancelled=lambda: len(fake_http.seen) > 4) is None
    assert config.load_device() is None


def test_the_pairing_page_must_be_on_the_relay_itself(fake_http):
    fake_http.start_answer = {"device_code": "x", "user_code": "ABCD-EFGH", "verification_uri": "https://evil.example/pair"}
    with pytest.raises(relay.RelayError, match="another site"):
        relay.pair_start(fake_http.url)
    fake_http.start_answer = {"user_code": "ABCD-EFGH"}
    with pytest.raises(relay.RelayError):
        relay.pair_start(fake_http.url)


class FakeBoxes:
    """The message boxes the owner answers during pairing, answered from a script."""
    MB_OK = MB_OKCANCEL = MB_YESNO = MB_ICONWARNING = MB_ICONINFORMATION = MB_ICONQUESTION = MB_DEFBUTTON2 = 0
    IDOK, IDYES, IDNO = 1, 6, 7

    def __init__(self, answers):
        self.answers, self.shown = list(answers), []

    def message_box(self, text, title="", flags=0):
        self.shown.append(text)
        return self.answers.pop(0)


def pairing_app(fake_http, monkeypatch, answers):
    """The tray app's pairing step with the owner's answers scripted and no real windows, browser or socket."""
    from rhobear_computer import app as app_module

    class Quiet:
        def __getattr__(self, _name):
            return lambda *a, **k: True

    wait = relay.pair_wait
    monkeypatch.setattr(relay, "pair_wait", lambda url, start: wait(url, start, sleep=lambda _s: None))
    opened = []
    monkeypatch.setattr(app_module.webbrowser, "open", opened.append)
    a = app_module.App.__new__(app_module.App)
    a.ui_win, a.ui, a.log, a.relay = FakeBoxes(answers), Quiet(), Quiet(), Quiet()
    a.settings, a._pairing, a._pair_code = {"relay_url": fake_http.url}, threading.Lock(), None
    a._finishing, a._quitting = threading.Lock(), threading.Event()
    fake_http.poll_answers = [{"status": "approved", "device_id": "d1", "device_token": "tok", "account": "KQ2M-7HXD"}]
    return a, opened


def test_the_owner_confirms_the_account_on_the_computer_before_anything_is_saved(fake_http, monkeypatch):
    a, opened = pairing_app(fake_http, monkeypatch, [FakeBoxes.IDOK, FakeBoxes.IDYES])
    a.pair()
    assert opened == [fake_http.url + "/pair?code=ABCD-EFGH"]
    assert "ABCD-EFGH" in a.ui_win.shown[0] and "KQ2M-7HXD" in a.ui_win.shown[1], "the code, then the account that said yes"
    device = config.load_device()
    assert device["device_id"] == "d1" and device["token"] == "tok" and device["account"] == "KQ2M-7HXD"


def test_saying_no_on_the_computer_undoes_a_pairing_someone_else_approved(fake_http, monkeypatch):
    a, _opened = pairing_app(fake_http, monkeypatch, [FakeBoxes.IDOK, FakeBoxes.IDNO])
    a.pair()
    assert config.load_device() is None, "nothing is saved"
    assert fake_http.seen[-1][0] == "/v1/computer/unpair" and fake_http.seen[-1][2] == "Bearer tok", "and the relay is told to forget it"
    # Backing out at the first question never asks the relay for a token at all.
    b, opened = pairing_app(fake_http, monkeypatch, [0])
    polls = len([s for s in fake_http.seen if s[0].endswith("/poll")])
    b.pair()
    assert opened == [] and len([s for s in fake_http.seen if s[0].endswith("/poll")]) == polls and config.load_device() is None


def test_unpair_tells_the_relay_with_the_device_token(fake_http):
    assert relay.unpair(fake_http.url, "tok-1") is True
    assert fake_http.seen[0][0] == "/v1/computer/unpair" and fake_http.seen[0][2] == "Bearer tok-1"
    assert relay.unpair("http://127.0.0.1:1", "tok-1") is False      # unreachable: not confirmed
    fake_http.unpair_status = 401
    assert relay.unpair(fake_http.url, "tok-1") is True, "a relay that no longer knows the token has forgotten it"
    fake_http.unpair_status = 503
    assert relay.unpair(fake_http.url, "tok-1") is False


class FakeComputer:
    def __init__(self):
        self.calls = []

    def call(self, agent, params, cancelled=None):
        self.calls.append((agent, dict(params)))
        if params.get("action") == "wait":      # a long action: runs until the relay cancels it
            end = time.monotonic() + 5
            while time.monotonic() < end and not cancelled():
                time.sleep(0.01)
            return Result("stopped: cancelled" if cancelled() else "waited", ok=not cancelled())
        if params.get("action") == "screenshot":
            return Result("Screenshot", image=b"JPEGDATA", mime="image/jpeg")
        return Result("consent_denied: no", ok=False)


class FakeRelaySocket:
    def __init__(self, script):
        self.auth, self.frames, self.done = [], [], threading.Event()

        def handler(ws):
            self.auth.append(ws.request.headers.get("Authorization"))
            try:
                self.frames.append(json.loads(ws.recv(timeout=5)))
                script(ws, self)
            finally:
                self.done.set()

        self.server = serve(handler, "127.0.0.1", 0)
        self.port = self.server.socket.getsockname()[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


def run_client(fake, computer, **kwargs):
    config.save_device("d1", "PC", "a***@x.com", "device-token", "http://127.0.0.1:%d" % fake.port)
    client = relay.RelayClient(computer, **kwargs)
    client.start()
    return client


def test_the_machine_dials_out_and_answers_only_through_the_gate():
    def script(ws, fake):
        ws.send(json.dumps({"type": "request", "id": "r1", "agent": {"client": "ChatGPT", "session": "g1", "door": "local"},
                            "params": {"action": "screenshot"}}))
        fake.frames.append(json.loads(ws.recv(timeout=5)))
        ws.send(json.dumps({"type": "request", "id": "r2", "agent": {"client": "ChatGPT", "session": "g2",
                                                                     "agent": "app-1"},
                            "params": {"action": "click", "x": 1, "y": 2}}))
        fake.frames.append(json.loads(ws.recv(timeout=5)))
        for junk in ("not json", json.dumps([1]), json.dumps({"type": "request", "id": 7}),
                     json.dumps({"type": "request", "id": "r3", "agent": "x", "params": {}})):
            ws.send(junk)
        fake.frames.append(json.loads(ws.recv(timeout=5)))

    fake, computer = FakeRelaySocket(script), FakeComputer()
    client = run_client(fake, computer)
    try:
        assert fake.done.wait(10)
        hello, shot, click, bad = fake.frames
        assert fake.auth == ["Bearer device-token"]
        assert hello["type"] == "hello" and hello["version"] and hello["name"]
        assert shot == {"type": "response", "id": "r1", "ok": True, "text": "Screenshot",
                        "image": {"mime": "image/jpeg", "data": base64.b64encode(b"JPEGDATA").decode()}}
        assert click["id"] == "r2" and click["ok"] is False and "consent_denied" in click["text"] and "image" not in click
        assert bad["id"] == "r3" and bad["ok"] is False and bad["text"].startswith("bad_request")
        agent, params = computer.calls[0]
        assert agent == {"door": "remote", "client": "ChatGPT", "session": "g1"}   # remote, whatever the frame claims
        assert params == {"action": "screenshot", "format": "jpeg"}                # smaller pictures by default
        # The relay's stable id for the app (the same across its credentials) is what the owner's yes is kept under.
        assert computer.calls[1][0] == {"door": "remote", "client": "ChatGPT", "session": "g2", "agent": "app-1"}
        assert len(computer.calls) == 2                                            # junk never reached the computer
    finally:
        client.stop()
        fake.close()


def test_a_call_the_relay_gave_up_on_is_not_started_and_a_running_one_stops():
    def script(ws, fake):
        agent = {"client": "ChatGPT", "session": "g1"}
        ws.send(json.dumps({"type": "request", "id": "slow", "agent": agent, "params": {"action": "wait", "seconds": 5}}))
        ws.send(json.dumps({"type": "request", "id": "queued", "agent": agent, "params": {"action": "click", "x": 1, "y": 1}}))
        time.sleep(0.2)
        ws.send(json.dumps({"type": "cancel", "id": "queued"}))   # still waiting its turn: never starts
        ws.send(json.dumps({"type": "cancel", "id": "slow"}))     # running: stops now
        fake.frames.append(json.loads(ws.recv(timeout=5)))
        ws.send(json.dumps({"type": "request", "id": "next", "agent": agent, "params": {"action": "screenshot"}}))
        fake.frames.append(json.loads(ws.recv(timeout=5)))

    fake, computer = FakeRelaySocket(script), FakeComputer()
    started = time.monotonic()
    client = run_client(fake, computer)
    try:
        assert fake.done.wait(10)
        assert time.monotonic() - started < 4, "the running call stopped when it was cancelled, not five seconds later"
        assert [f["id"] for f in fake.frames[1:]] == ["slow", "next"]
        assert fake.frames[1]["ok"] is False and fake.frames[2]["ok"] is True
        assert [p["action"] for _a, p in computer.calls] == ["wait", "screenshot"], "the cancelled click never ran"
    finally:
        client.stop()
        fake.close()


def test_a_revoked_machine_forgets_its_token_and_stops_dialling():
    def script(ws, _fake):
        ws.send(json.dumps({"type": "revoked"}))
        time.sleep(0.2)

    fake, revoked = FakeRelaySocket(script), threading.Event()
    client = run_client(fake, FakeComputer(), on_revoked=revoked.set)
    try:
        assert revoked.wait(10)
        assert config.load_device() is None and client.state == "unpaired"
        time.sleep(0.5)
        assert len(fake.auth) == 1          # it did not dial again
    finally:
        client.stop()
        fake.close()


def test_an_unpaired_machine_never_dials():
    client = relay.RelayClient(FakeComputer())
    client.start()
    try:
        time.sleep(0.3)
        assert client.state == "unpaired"
    finally:
        client.stop()


# ---- ASTRA-REVIEW 04b76ef HIGH-05: unpairing is a definite local disconnect ------------------------------------------
def test_forgetting_the_pairing_ends_the_connection_its_queue_and_the_running_call_and_nothing_dials_again():
    release = threading.Event()

    def script(ws, fake):
        agent = {"client": "ChatGPT", "session": "g1"}
        ws.send(json.dumps({"type": "request", "id": "running", "agent": agent, "params": {"action": "wait", "seconds": 5}}))
        ws.send(json.dumps({"type": "request", "id": "queued", "agent": agent, "params": {"action": "click", "x": 1, "y": 1}}))
        release.wait(5)
        try:
            while True:
                fake.frames.append(json.loads(ws.recv(timeout=1)))   # nothing more is said on a forgotten connection
        except Exception:
            pass

    fake, computer = FakeRelaySocket(script), FakeComputer()
    results = []
    call = computer.call
    computer.call = lambda *a, **k: results.append(call(*a, **k)) or results[-1]
    client = run_client(fake, computer)
    try:
        deadline = time.monotonic() + 5
        while not computer.calls and time.monotonic() < deadline:
            time.sleep(0.01)
        started = time.monotonic()
        client.forget()                      # the owner chose Unpair; the token is still on disk on purpose here
        release.set()
        assert fake.done.wait(5)
        deadline = time.monotonic() + 3
        while not results and time.monotonic() < deadline:
            time.sleep(0.01)
        assert results and results[0].ok is False and time.monotonic() - started < 3, "the running call stopped at once"
        assert [p["action"] for _a, p in computer.calls] == ["wait"], "the queued click never ran"
        assert [f for f in fake.frames[1:] if f.get("id") == "queued"] == []
        time.sleep(1.5)                      # longer than the first reconnect delay
        assert len(fake.auth) == 1 and client.state == "unpaired", "no second dial, though device.json is still there"
        assert config.load_device() is not None
        client.reconnect()                   # a new pairing was saved: dialling is allowed again
        deadline = time.monotonic() + 5
        while len(fake.auth) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(fake.auth) == 2
    finally:
        client.stop()
        fake.close()


def test_a_call_stops_when_its_connection_is_lost():
    def script(ws, _fake):
        ws.send(json.dumps({"type": "request", "id": "running", "agent": {"client": "ChatGPT", "session": "g1"},
                            "params": {"action": "wait", "seconds": 5}}))
        time.sleep(0.3)                      # then the network goes: nobody is left to see the answer

    fake, computer = FakeRelaySocket(script), FakeComputer()
    results = []
    call = computer.call
    computer.call = lambda *a, **k: results.append(call(*a, **k)) or results[-1]
    started = time.monotonic()
    client = run_client(fake, computer)
    try:
        deadline = time.monotonic() + 4
        while not results and time.monotonic() < deadline:
            time.sleep(0.02)
        assert results and results[0].ok is False and time.monotonic() - started < 3.5
    finally:
        client.stop()
        fake.close()


def test_a_revoked_machine_whose_token_cannot_be_deleted_stays_off_instead_of_redialling(monkeypatch):
    def script(ws, _fake):
        ws.send(json.dumps({"type": "revoked"}))
        time.sleep(0.2)

    monkeypatch.setattr(config, "clear_device", lambda _token: False)
    monkeypatch.setattr(config, "revoke_device", lambda _token: False)
    fake, computer = FakeRelaySocket(script), FakeComputer()
    revoked = []
    client = run_client(fake, computer, on_revoked=lambda: revoked.append(1))
    try:
        assert fake.done.wait(5)
        time.sleep(1.5)
        assert revoked == [1] and client.state == "unpaired"
        assert len(fake.auth) == 1, "the dead token is not tried again and again"
    finally:
        client.stop()
        fake.close()


def test_a_revoked_token_that_cannot_be_deleted_is_not_used_after_a_restart_either(monkeypatch):
    """ASTRA-REVIEW 021584b HIGH-05: the revocation is on disk, not only in this run's memory."""
    def script(ws, _fake):
        ws.send(json.dumps({"type": "revoked"}))
        time.sleep(0.2)

    monkeypatch.setattr(config, "clear_device", lambda _token: False)
    fake, computer = FakeRelaySocket(script), FakeComputer()
    client = run_client(fake, computer)
    try:
        assert fake.done.wait(5)
        time.sleep(0.5)
        client.stop()
        assert config.load_device() is None and [e["token"] for e in config.pending_unpairs()] == ["device-token"]
        restarted = relay.RelayClient(computer)          # the program starts again: the file is still there
        restarted.start()
        time.sleep(1.5)
        assert restarted.state == "unpaired" and len(fake.auth) == 1, "the revoked token never dials again"
        restarted.stop()
    finally:
        client.stop()
        fake.close()


def test_a_revocation_of_an_old_pairing_never_takes_a_newer_one_with_it():
    """ASTRA-REVIEW 021584b HIGH-05: the owner paired again while the old connection was being revoked."""
    def script(ws, fake):
        if len(fake.auth) == 1:
            config.save_device("d2", "PC", "a***@x.com", "new-token", "http://127.0.0.1:%d" % fake.port)
            ws.send(json.dumps({"type": "revoked"}))
        time.sleep(0.2)

    fake, computer = FakeRelaySocket(script), FakeComputer()
    client = run_client(fake, computer)
    try:
        deadline = time.monotonic() + 8
        while len(fake.auth) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert config.load_device()["token"] == "new-token", "the new pairing is still saved"
        assert fake.auth == ["Bearer device-token", "Bearer new-token"], "and it is the one that dials"
    finally:
        client.stop()
        fake.close()


def test_the_saved_pairing_is_deleted_or_emptied_and_the_caller_is_told_when_neither_works(home, monkeypatch):
    import os
    assert config.clear_device("tok") is True                 # nothing saved: nothing left
    config.save_device("d1", "PC", "KQ2M-7HXD", "tok", "https://relay.example")
    assert config.clear_device("other-token") is True and config.load_device()["token"] == "tok", "only the pairing asked about"
    assert config.clear_device("tok") is True and not os.path.exists(config.path("device.json"))
    config.save_device("d1", "PC", "KQ2M-7HXD", "tok", "https://relay.example")
    real_unlink = os.unlink
    monkeypatch.setattr(os, "unlink", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError("in use")))
    assert config.clear_device("tok") is True and config.load_device() is None, "it could not be deleted, so it was emptied"
    monkeypatch.setattr(os, "unlink", real_unlink)
    config.save_device("d1", "PC", "KQ2M-7HXD", "tok", "https://relay.example")
    monkeypatch.setattr(os, "unlink", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError("in use")))
    real_open = open
    monkeypatch.setattr("builtins.open", lambda file, mode="r", *a, **k: (_ for _ in ()).throw(PermissionError("read-only"))
                        if "w" in mode and str(file).endswith("device.json") else real_open(file, mode, *a, **k))
    assert config.clear_device("tok") is False and config.load_device() is not None, "still there, and the caller knows"


def test_a_revoked_token_is_no_pairing_and_a_new_pairing_does_not_drop_it(home):
    config.save_device("d1", "PC", "KQ2M-7HXD", "tok", "https://relay.example")
    assert config.pending_unpairs() == []
    assert config.revoke_device("tok") is True
    assert config.load_device() is None, "never used to dial again"
    assert config.pending_unpairs() == [{"relay_url": "https://relay.example", "token": "tok"}], "kept only to tell the relay"
    assert "tok" not in open(config.path("revoked.json")).read(), "only a hash of it is recorded"
    config.save_device("d2", "PC", "KQ2M-7HXD", "tok-2", "https://relay.example")
    assert config.load_device()["token"] == "tok-2"
    assert config.pending_unpairs() == [{"relay_url": "https://relay.example", "token": "tok"}], \
        "ASTRA-REVIEW 3450d60 HIGH-05: the old one still waits for the relay"


def test_a_new_pairing_is_refused_when_the_old_unpairing_cannot_be_kept_for_the_relay(home, monkeypatch):
    config.save_device("d1", "PC", "KQ2M-7HXD", "tok", "https://relay.example")
    assert config.revoke_device("tok") is True
    monkeypatch.setattr(config, "_write_pending", lambda _entries: (_ for _ in ()).throw(PermissionError("read-only")))
    with pytest.raises(OSError):
        config.save_device("d2", "PC", "KQ2M-7HXD", "tok-2", "https://relay.example")
    assert [e["token"] for e in config.pending_unpairs()] == ["tok"] and config.load_device() is None


def unpairing_app(fake_http, cleared, answers=(FakeBoxes.IDYES,)):
    from rhobear_computer import app as app_module
    order = []

    class Recorder:
        def __init__(self, name):
            self.name = name

        def __getattr__(self, method):
            return lambda *a, **k: order.append("%s.%s" % (self.name, method)) or cleared

    a = app_module.App.__new__(app_module.App)
    a.ui_win, a.ui, a.log = FakeBoxes(list(answers) + [FakeBoxes.IDOK]), Recorder("ui"), Recorder("log")
    a.gate, a.relay = Recorder("gate"), Recorder("relay")
    a.settings = {"relay_url": fake_http.url}
    a._pairing, a._finishing, a._quitting = threading.Lock(), threading.Lock(), threading.Event()
    return a, order


def record(monkeypatch, order, *names):
    for name in names:
        real = getattr(config, name)
        monkeypatch.setattr(config, name, lambda *a, real=real, name=name: order.append("config." + name) or real(*a))


def test_unpairing_lets_go_locally_before_the_relay_is_asked_for_anything(fake_http, monkeypatch):
    config.save_device("d1", "PC", "KQ2M-7HXD", "tok", fake_http.url)
    a, order = unpairing_app(fake_http, cleared=True)
    record(monkeypatch, order, "revoke_device", "clear_device")
    a.unpair()
    assert order[:4] == ["gate.stop", "relay.forget", "config.revoke_device", "config.clear_device"], order
    assert fake_http.seen[-1][0] == "/v1/computer/unpair" and fake_http.seen[-1][2] == "Bearer tok"
    assert config.load_device() is None and config.pending_unpairs() == [] and len(a.ui_win.shown) == 1, "one question, no warning"
    # The owner changed their mind at the question: nothing at all happens.
    config.save_device("d1", "PC", "KQ2M-7HXD", "tok-2", fake_http.url)
    b, order = unpairing_app(fake_http, cleared=True, answers=(FakeBoxes.IDNO,))
    b.unpair()
    assert order == [] and config.load_device() is not None


def test_an_unpairing_the_relay_did_not_hear_is_finished_later_and_never_dials_meanwhile(fake_http, monkeypatch):
    """ASTRA-REVIEW 021584b HIGH-05: the relay cannot be reached when the owner unpairs."""
    config.save_device("d1", "PC", "KQ2M-7HXD", "tok", fake_http.url)
    fake_http.unpair_status = 503
    a, order = unpairing_app(fake_http, cleared=True)
    a._quitting.set()                                   # no background retries in this test
    a.unpair()
    assert config.load_device() is None, "the token is revoked on disk at once"
    assert [e["token"] for e in config.pending_unpairs()] == ["tok"], "and kept only until the relay has been told"
    import os
    assert not os.path.exists(config.path("device.json")), "the pairing itself is gone at once; the queue holds the token"
    assert "ui.notify" in order and len(a.ui_win.shown) == 1
    # The program starts again later and the relay answers now.
    fake_http.unpair_status = 200
    b, _order = unpairing_app(fake_http, cleared=True)
    b.finish_unpair(retry=False)
    assert fake_http.seen[-1][0] == "/v1/computer/unpair" and fake_http.seen[-1][2] == "Bearer tok"
    assert config.pending_unpairs() == [] and config.load_device() is None
    import os
    assert not os.path.exists(config.path("device.json"))


def test_an_unheard_unpairing_survives_a_new_pairing_and_a_restart(fake_http, monkeypatch):
    """ASTRA-REVIEW 3450d60 HIGH-05: offline unpair, pair again, restart; the relay is still told about the old
    token, and the new pairing is left alone."""
    config.save_device("d1", "PC", "KQ2M-7HXD", "tok", fake_http.url)
    fake_http.unpair_status = 503
    a, _order = unpairing_app(fake_http, cleared=True)
    a._quitting.set()
    a.unpair()
    config.save_device("d2", "PC", "KQ2M-7HXD", "tok-2", fake_http.url)        # paired again, relay still out
    a.finish_unpair(retry=False)                                                # what pair() does first: no luck
    assert [e["token"] for e in config.pending_unpairs()] == ["tok"] and config.load_device()["token"] == "tok-2"
    config.save_device("d3", "PC", "KQ2M-7HXD", "tok-3", fake_http.url)        # and again
    fake_http.unpair_status = 200
    restarted, _order = unpairing_app(fake_http, cleared=True)                 # the program starts later
    restarted.finish_unpair(retry=False)
    told = [seen[2] for seen in fake_http.seen if seen[0] == "/v1/computer/unpair"]
    assert told[-1] == "Bearer tok" and "Bearer tok-3" not in told
    assert config.pending_unpairs() == [] and config.load_device()["token"] == "tok-3"


def test_an_unheard_unpairing_is_retried_while_the_program_runs(fake_http):
    config.save_device("d1", "PC", "KQ2M-7HXD", "tok", fake_http.url)
    fake_http.unpair_status = 503
    a, _order = unpairing_app(fake_http, cleared=True)
    a.UNPAIR_RETRY_S = 0.1
    a._quitting.set()
    a.unpair()
    a._quitting.clear()
    retrier = threading.Thread(target=a.finish_unpair, daemon=True)
    retrier.start()
    time.sleep(0.35)
    assert retrier.is_alive() and config.pending_unpairs(), "still trying"
    fake_http.unpair_status = 200
    retrier.join(3)
    assert not retrier.is_alive() and config.pending_unpairs() == [], "told as soon as the relay answered"
    a._quitting.set()


def test_every_unheard_unpairing_is_finished_not_only_the_last(fake_http):
    fake_http.unpair_status = 503
    for n in (1, 2):
        config.save_device("d%d" % n, "PC", "KQ2M-7HXD", "tok-%d" % n, fake_http.url)
        a, _order = unpairing_app(fake_http, cleared=True)
        a._quitting.set()
        a.unpair()
    assert [e["token"] for e in config.pending_unpairs()] == ["tok-1", "tok-2"]
    fake_http.unpair_status = 200
    b, _order = unpairing_app(fake_http, cleared=True)
    b.finish_unpair(retry=False)
    told = [seen[2] for seen in fake_http.seen if seen[0] == "/v1/computer/unpair"]
    assert told[-2:] == ["Bearer tok-1", "Bearer tok-2"] and config.pending_unpairs() == []


def test_a_revoked_token_whose_queue_entry_cannot_be_written_stays_where_it_can_be_found(fake_http, monkeypatch):
    config.save_device("d1", "PC", "KQ2M-7HXD", "tok", fake_http.url)
    fake_http.unpair_status = 503
    monkeypatch.setattr(config, "queue_unpair", lambda _token, _url: False)
    a, _order = unpairing_app(fake_http, cleared=True)
    a._quitting.set()
    a.unpair()
    assert config.load_device() is None and [e["token"] for e in config.pending_unpairs()] == ["tok"], \
        "device.json keeps it (revoked) for the relay"


def test_unpairing_says_so_when_the_pairing_could_not_be_removed_from_disk(fake_http, monkeypatch):
    config.save_device("d1", "PC", "KQ2M-7HXD", "tok", "http://127.0.0.1:1")     # and the relay cannot be reached
    a, order = unpairing_app(fake_http, cleared=False)
    monkeypatch.setattr(config, "revoke_device", lambda _token: False)
    monkeypatch.setattr(config, "clear_device", lambda _token: False)
    a.unpair()
    assert order[:2] == ["gate.stop", "relay.forget"], "the connection is ended and dialling is off all the same"
    warning = a.ui_win.shown[-1]
    assert "could not be removed" in warning and "device.json" in warning and "could not be reached either" in warning


def test_no_unpairing_while_a_pairing_is_under_way(fake_http):
    config.save_device("d1", "PC", "KQ2M-7HXD", "tok", fake_http.url)
    a, order = unpairing_app(fake_http, cleared=True)
    a._pairing.acquire()
    a.unpair()
    assert order == [] and "pairing is under way" in a.ui_win.shown[-1] and config.load_device() is not None


def test_the_unpairing_queue_never_drops_an_entry_to_make_room(home):
    """ASTRA-REVIEW c28ace8 HIGH-2: at capacity new work is refused; nothing unconfirmed is ever discarded."""
    tokens = ["tok-%d" % n for n in range(config.PENDING_KEEP)]
    for token in tokens:
        assert config.queue_unpair(token, "https://relay.example") is True
    assert config.queue_unpair("tok-late", "https://relay.example") is False, "full: refused, not rotated"
    assert [e["token"] for e in config.pending_unpairs()] == tokens
    assert config.queue_unpair(tokens[0], "https://relay.example") is True, "one already queued stays queued"
    config.save_device("d1", "PC", "KQ2M-7HXD", "tok-late", "https://relay.example")
    assert config.revoke_device("tok-late") is True                      # unpaired while the queue was full
    with pytest.raises(OSError, match="still waiting to reach the relay"):
        config.save_device("d2", "PC", "KQ2M-7HXD", "tok-new", "https://relay.example")
    assert [e["token"] for e in config.pending_unpairs()] == tokens + ["tok-late"], "the revoked one waits in device.json"
    config.unpair_done(tokens[0])                                        # the relay heard one: room again
    config.save_device("d2", "PC", "KQ2M-7HXD", "tok-new", "https://relay.example")
    assert "tok-late" in [e["token"] for e in config.pending_unpairs()] and config.load_device()["token"] == "tok-new"


def test_an_unpairing_queued_while_the_worker_is_finishing_is_not_left_without_one(fake_http, monkeypatch):
    """ASTRA-REVIEW c28ace8 MEDIUM: the worker looks at the queue again after it lets go of its lock."""
    a, _order = unpairing_app(fake_http, cleared=True)
    real = config.pending_unpairs
    calls = []

    def pending_with_a_late_arrival():
        calls.append(1)
        if len(calls) == 2:                     # the worker's "anything left?" check, just before it lets go
            config.queue_unpair("tok-late", fake_http.url)
            other = threading.Thread(target=a.finish_unpair)
            other.start()
            other.join(2)                       # it finds the lock taken and leaves the work to the running worker
            return []                           # what the worker read a moment before the late arrival
        return real()

    monkeypatch.setattr(config, "pending_unpairs", pending_with_a_late_arrival)
    a.finish_unpair()
    told = [seen[2] for seen in fake_http.seen if seen[0] == "/v1/computer/unpair"]
    assert told == ["Bearer tok-late"] and real() == []


def test_a_one_shot_pass_never_waits_and_hands_what_is_left_to_a_background_worker(fake_http, monkeypatch):
    """ASTRA-REVIEW 0565ce2 MEDIUM-01, 3396f49 HIGH-01: pairing's one-shot clean-up runs while a retrier arrives and
    finds the lock taken. The one-shot returns at once (pairing is never held by an old unpairing), and the retries go
    on in the background until the relay answers, without a restart."""
    config.save_device("d1", "PC", "KQ2M-7HXD", "tok", fake_http.url)
    fake_http.unpair_status = 503
    a, _order = unpairing_app(fake_http, cleared=True)
    a.UNPAIR_RETRY_S = 0.1
    a._quitting.set()
    a.unpair()                                         # the relay is out: queued
    a._quitting.clear()
    real_unpair = relay.unpair
    first = []

    def unpair_while_a_retrier_arrives(url, token):
        if not first:
            first.append(1)
            retrier = threading.Thread(target=a.finish_unpair)    # retry=True: finds the lock taken, returns
            retrier.start()
            retrier.join(2)
            assert not retrier.is_alive()
        return real_unpair(url, token)

    monkeypatch.setattr(relay, "unpair", unpair_while_a_retrier_arrives)
    try:
        one_shot = threading.Thread(target=lambda: a.finish_unpair(retry=False), daemon=True)   # what pair() runs
        one_shot.start()
        one_shot.join(1.0)
        assert not one_shot.is_alive() and config.pending_unpairs(), "the one-shot returned at once with the work left"
        time.sleep(0.35)
        tries = len([seen for seen in fake_http.seen if seen[0] == "/v1/computer/unpair"])
        assert 2 <= tries <= 8, "a background worker retries, every UNPAIR_RETRY_S (%d tries)" % tries
        fake_http.unpair_status = 200
        deadline = time.monotonic() + 3
        while config.pending_unpairs() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert config.pending_unpairs() == []
    finally:
        a._quitting.set()                              # stops any worker left running

def test_pairing_goes_ahead_while_an_old_unpairing_still_cannot_reach_the_relay(fake_http, monkeypatch):
    """ASTRA-REVIEW 3396f49 HIGH-01: an unconfirmed old unpairing, even with a retrier arriving during pairing's
    clean-up, never holds up a new pairing."""
    fake_http.unpair_status = 503
    assert config.queue_unpair("old", fake_http.url)
    a, opened = pairing_app(fake_http, monkeypatch, [FakeBoxes.IDOK, FakeBoxes.IDYES])
    a.UNPAIR_RETRY_S = 0.1
    real_unpair = relay.unpair

    def unpair_while_a_retrier_arrives(url, token):
        retrier = threading.Thread(target=a.finish_unpair)
        retrier.start()
        retrier.join(2)
        return real_unpair(url, token)

    monkeypatch.setattr(relay, "unpair", unpair_while_a_retrier_arrives)
    try:
        done = threading.Thread(target=a.pair, daemon=True)
        done.start()
        done.join(3)
        assert not done.is_alive(), "pairing finished"
        assert opened and config.load_device()["token"] == "tok"
        assert [e["token"] for e in config.pending_unpairs()] == ["old"], "the old unpairing is still kept for the relay"
    finally:
        a._quitting.set()                              # stops any worker left running

def test_quitting_during_pairings_clean_up_starts_no_pairing_and_no_further_retries(fake_http, monkeypatch):
    """ASTRA-REVIEW 3396f49 MEDIUM-02."""
    fake_http.unpair_status = 503
    assert config.queue_unpair("old", fake_http.url)
    a, opened = pairing_app(fake_http, monkeypatch, [FakeBoxes.IDOK, FakeBoxes.IDYES])
    a.UNPAIR_RETRY_S = 0.05
    real_unpair = relay.unpair

    def quit_while_unpairing(url, token):
        a._quitting.set()
        return real_unpair(url, token)

    monkeypatch.setattr(relay, "unpair", quit_while_unpairing)
    a.pair()
    time.sleep(0.3)
    assert opened == [] and not [s for s in fake_http.seen if s[0] == "/v1/computer/pair/start"]
    assert len([s for s in fake_http.seen if s[0] == "/v1/computer/unpair"]) == 1, "no retry pass after quitting"


def test_no_pairing_starts_while_the_unpairing_queue_is_full(fake_http, monkeypatch):
    """ASTRA-REVIEW 0565ce2 MEDIUM-02: checked before the relay is asked for anything."""
    fake_http.unpair_status = 503
    for n in range(config.PENDING_KEEP):
        assert config.queue_unpair("old-%d" % n, "http://127.0.0.1:1")
    a, opened = pairing_app(fake_http, monkeypatch, [FakeBoxes.IDOK])
    a.pair()
    assert "still waiting to reach the relay" in a.ui_win.shown[0] and opened == []
    assert not [s for s in fake_http.seen if s[0] == "/v1/computer/pair/start"]


def test_a_pairing_that_cannot_be_saved_says_whether_the_relay_undid_it(fake_http, monkeypatch):
    def cannot_save(*_a):
        raise OSError("disk full")

    monkeypatch.setattr(config, "save_device", cannot_save)
    a, _opened = pairing_app(fake_http, monkeypatch, [FakeBoxes.IDOK, FakeBoxes.IDYES, FakeBoxes.IDOK])
    a.pair()
    assert "so it was undone" in a.ui_win.shown[-1]
    fake_http.unpair_status = 503
    fake_http.poll_answers = [{"status": "approved", "device_id": "d1", "device_token": "tok", "account": "KQ2M-7HXD"}]
    a.ui_win = FakeBoxes([FakeBoxes.IDOK, FakeBoxes.IDYES, FakeBoxes.IDOK])
    a.pair()
    assert "could not be reached to undo it" in a.ui_win.shown[-1] and "told as soon as it can be" in a.ui_win.shown[-1]
    assert config.load_device() is None and config._token_hash("tok") in config._revoked(), "it never dials"
    assert [e["token"] for e in config.pending_unpairs()] == ["tok"], "kept for the relay (ASTRA-REVIEW 3396f49 MEDIUM-03)"
    a._quitting.set()                                  # the background worker it started stops with the program


def test_an_unsaved_pairing_the_relay_did_not_undo_and_the_queue_cannot_keep_asks_the_owner(fake_http, monkeypatch):
    monkeypatch.setattr(config, "save_device", lambda *_a: (_ for _ in ()).throw(OSError("disk full")))
    monkeypatch.setattr(config, "queue_unpair", lambda *_a: False)
    fake_http.unpair_status = 503
    a, _opened = pairing_app(fake_http, monkeypatch, [FakeBoxes.IDOK, FakeBoxes.IDYES, FakeBoxes.IDOK])
    a.pair()
    assert "could not be reached to undo it" in a.ui_win.shown[-1] and "/pair" in a.ui_win.shown[-1]
    assert config._token_hash("tok") in config._revoked(), "it never dials"


def test_the_agents_the_owner_allowed_are_kept_in_a_private_file(home):
    assert config.load_agents() == {}
    config.save_agents({"agents": [{"id": "local:Claude Code", "door": "local", "label": "Claude Code (on this computer)",
                                    "device": None, "since": 1}]})
    assert config.load_agents()["agents"][0]["id"] == "local:Claude Code"
    if os.name == "posix":
        assert os.stat(os.path.join(str(home), "agents.json")).st_mode & 0o077 == 0
