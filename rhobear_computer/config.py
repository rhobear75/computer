"""Where DriveRho keeps its files, and the settings the owner can change.

Everything lives in one per-user folder (override with RHOBEAR_COMPUTER_HOME):
  settings.json   the settings below
  settings.last.json  the last settings.json read whole, kept by this program for when that file cannot be read
  device.json     this machine's pairing (the relay token is protected with the OS user's key on Windows)
  revoked.json    hashes of pairing tokens the owner unpaired: never used to dial again, whatever is on disk
  unpair-pending.json  unpaired tokens the relay has not confirmed yet, kept (protected like device.json) only to
                  tell it; independent of device.json, so a new pairing cannot drop them
  agents.json     the agents the owner said yes to (ids, names, when; never a session or a credential)
  local.token     the bearer token local MCP clients use on 127.0.0.1
  owner-notes.md  the owner's notes for agents (which browser profile holds which account, ...), given to every
                  agent with its first result; written by the owner, never shipped
  logs/           the action log, one JSON line per action
"""
import hashlib
import json
import os
import secrets
import sys
import threading

APP_NAME = "RHOBEAR Computer"   # the data folder and Start with Windows value name: internal, kept so installs keep their data (rename 12-18)
DISPLAY_NAME = "DriveRho"        # the name people read (Neo 12-17)
DEFAULT_RELAY = "https://computer.rhobear.ai"
DEFAULT_PORT = 47365

DEFAULTS = {
    "relay_url": DEFAULT_RELAY,
    "local_port": DEFAULT_PORT,
    # Ask on this machine before each new agent session. "trust_local" skips the question for agents that connect
    # from this machine (stdio and 127.0.0.1); remote agents are only ever let in without a question while the
    # owner has switched on "allow without asking" from the tray, which is timed and never saved here.
    "trust_local": False,
    # What the owner lets agents do as the owner (owner decision 2026-12-11). Changed only from this computer's own tray, by the owner's
    # own hand, never through an agent's tool. Off: the runtime stops at that step and names the setting.
    "agent_pair_and_connect": False,   # "Pair and connect for me": this program's tray icon, menu and pairing boxes
    "agent_accept_prompts": False,     # "Accept prompts and consent boxes as me": the consent question never comes up
    "agent_sign_in": False,            # "Sign in for me": typing into password fields
    "session_idle_minutes": 15,
    "consent_timeout_seconds": 60,
    # The action log records what was done, never what was typed, unless the owner turns this on.
    "log_typed_text": False,
    "start_with_system": False,
}

_lock = threading.Lock()


def home() -> str:
    override = os.environ.get("RHOBEAR_COMPUTER_HOME")
    if override:
        path = override
    elif sys.platform == "win32":
        path = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), APP_NAME)
    elif sys.platform == "darwin":
        path = os.path.join(os.path.expanduser("~/Library/Application Support"), APP_NAME)
    else:
        path = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "rhobear-computer")
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def path(*parts: str) -> str:
    return os.path.join(home(), *parts)


def _read_json(file: str):
    try:
        with open(file, encoding="utf-8") as f:
            value = json.load(f)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


MAX_OWNER_NOTES = 4000


def owner_notes() -> str:
    """The owner's notes for agents, or "" when there are none or the file cannot be read."""
    try:
        with open(path("owner-notes.md"), encoding="utf-8") as f:
            text = f.read(MAX_OWNER_NOTES + 1).strip()
    except (OSError, ValueError):
        return ""
    return text[:MAX_OWNER_NOTES] + " [cut at %d characters]" % MAX_OWNER_NOTES if len(text) > MAX_OWNER_NOTES else text


OWNER_NOTES_START = """# Notes for agents
Every agent that uses this computer gets these notes with its first result. Write what an agent should know, e.g.
which browser profile holds which account. Never put a password or a key here: agents and their services read it.

| Account or site | Chrome profile | Signed in as |
|---|---|---|
"""


def start_owner_notes() -> None:
    _write_private(path("owner-notes.md"), OWNER_NOTES_START)


def _write_private(file: str, text: str) -> None:
    """Write a file only this user can read, replacing it in one step."""
    tmp = "%s.%s.tmp" % (file, secrets.token_hex(4))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, file)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


_last_saved: dict | None = None    # the last settings.json this program read whole
settings_problem: str | None = None   # why the last read fell back to the settings kept from before


def _read_settings() -> dict:
    """What settings.json holds. When it cannot be read (missing, not this user's to open, half-written), the last
    settings this program read whole are used, from memory or from settings.last.json, never the defaults: an
    unreadable file must not turn the owner's switches off and bring the questions back (owner decision 2026-12-11)."""
    global _last_saved, settings_problem
    try:
        with open(path("settings.json"), encoding="utf-8") as f:
            saved = json.load(f)
        if not isinstance(saved, dict):
            raise ValueError("settings.json is not an object")
    except (OSError, ValueError) as e:
        if _last_saved is None:   # first read since the program started: the mirror, kept from now on
            mirror = _read_json(path("settings.last.json"))
            if mirror:
                _last_saved = dict(mirror)
        kept = dict(_last_saved or {})
        # A missing file on a new install is not a problem; any other failed read is, even with nothing kept.
        settings_problem = "%s: %s" % (type(e).__name__, e) if kept or not isinstance(e, FileNotFoundError) else None
        return kept
    settings_problem = None
    if saved != _last_saved:
        try:   # written by this program, so it can always read it back
            _write_private(path("settings.last.json"), json.dumps(saved, indent=1))
        except OSError:
            pass
        _last_saved = dict(saved)
    return saved


def load_settings() -> dict:
    saved = _read_settings()
    out = dict(DEFAULTS)
    for key, default in DEFAULTS.items():
        value = saved.get(key)
        # A setting of the wrong type is ignored, never trusted: bool is checked first because it is an int too.
        if isinstance(default, bool):
            if isinstance(value, bool):
                out[key] = value
        elif isinstance(default, int):
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                out[key] = value
        elif isinstance(value, str) and value.strip():
            out[key] = value.strip()
    env_relay = os.environ.get("RHOBEAR_COMPUTER_RELAY")
    if env_relay:
        out["relay_url"] = env_relay.strip()
    out["relay_url"] = out["relay_url"].rstrip("/")
    return out


def save_setting(key: str, value) -> dict:
    if key not in DEFAULTS:
        raise KeyError(key)
    with _lock:
        saved = _read_settings()
        saved[key] = value
        _write_private(path("settings.json"), json.dumps(saved, indent=1))
    return load_settings()


def load_agents() -> dict:
    """The agents the owner said yes to: {"agents": [...]}, or {} when none were kept."""
    return _read_json(path("agents.json"))


def save_agents(data: dict) -> None:
    with _lock:
        _write_private(path("agents.json"), json.dumps(data, indent=1))


def wipe_agents() -> None:
    """Delete agents.json: every agent is asked again. Raises when the file is still there."""
    with _lock:
        try:
            os.unlink(path("agents.json"))
        except FileNotFoundError:
            pass


def local_token() -> str:
    """The bearer token for the 127.0.0.1 door, made on first use."""
    file = path("local.token")
    with _lock:
        try:
            with open(file, encoding="utf-8") as f:
                token = f.read().strip()
            if len(token) >= 32:
                return token
        except OSError:
            pass
        token = secrets.token_urlsafe(32)
        _write_private(file, token)
        return token


def _protect(text: str) -> dict:
    if sys.platform == "win32":
        from . import guard_win
        return {"dpapi": guard_win.protect(text)}
    return {"plain": text}  # the file itself is 0600 in a 0700 folder


def _unprotect(box) -> str | None:
    if not isinstance(box, dict):
        return None
    if isinstance(box.get("dpapi"), str) and sys.platform == "win32":
        from . import guard_win
        return guard_win.unprotect(box["dpapi"])
    return box.get("plain") if isinstance(box.get("plain"), str) else None


REVOKED_KEEP = 32
PENDING_KEEP = 16


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _revoked() -> list:
    hashes = _read_json(path("revoked.json")).get("revoked")
    return [h for h in hashes if isinstance(h, str)] if isinstance(hashes, list) else []


def _saved_device() -> dict | None:
    """What device.json holds, revoked or not."""
    saved = _read_json(path("device.json"))
    try:
        token = _unprotect(saved.get("token"))
    except Exception:
        token = None
    if not token or not isinstance(saved.get("device_id"), str):
        return None
    return {"device_id": saved["device_id"], "name": str(saved.get("name") or ""),
            "account": str(saved.get("account") or ""), "relay_url": str(saved.get("relay_url") or ""), "token": token}


def load_device() -> dict | None:
    """This machine's pairing: {device_id, name, account, relay_url, token} or None when it is not paired. A token the
    owner unpaired is not a pairing, even while its file is still on disk."""
    device = _saved_device()
    if device is None or _token_hash(device["token"]) in _revoked():
        return None
    return device


def revoke_device(token: str) -> bool:
    """The owner unpaired: record, before anything else is tried, that this token is never to be used again. It holds
    across restarts even if device.json cannot be deleted. True when the record is on disk."""
    digest = _token_hash(token)
    with _lock:
        hashes = [h for h in _revoked() if h != digest] + [digest]
        try:
            _write_private(path("revoked.json"), json.dumps({"revoked": hashes[-REVOKED_KEEP:]}))
        except OSError:
            return False
    return digest in _revoked()


def _pending_saved() -> list:
    entries = _read_json(path("unpair-pending.json")).get("pending")
    out = []
    for entry in entries if isinstance(entries, list) else []:
        try:
            token = _unprotect(entry.get("token")) if isinstance(entry, dict) else None
        except Exception:
            token = None
        if token:
            out.append({"relay_url": str(entry.get("relay_url") or ""), "token": token})
    return out


def _write_pending(entries: list) -> None:
    """Every entry is written: none is ever dropped to make room (callers refuse new work at PENDING_KEEP)."""
    _write_private(path("unpair-pending.json"), json.dumps({"pending": [
        {"relay_url": e["relay_url"], "token": _protect(e["token"])} for e in entries]}, indent=1))


def queue_unpair(token: str, relay_url: str) -> bool:
    """Keep an unpaired token until the relay confirms it forgot this computer, apart from device.json, so neither a
    new pairing nor a restart can drop the work. True when it is on disk; False when it could not be written or the
    queue is full (PENDING_KEEP unconfirmed unpairings): nothing already queued is ever dropped for it."""
    with _lock:
        saved = _pending_saved()
        if any(e["token"] == token for e in saved):
            return True
        if len(saved) >= PENDING_KEEP:
            return False
        entries = saved + [{"relay_url": relay_url, "token": token}]
        try:
            _write_pending(entries)
        except OSError:
            return False
        return any(e["token"] == token for e in _pending_saved())


def unpair_done(token: str) -> None:
    """The relay confirmed: that token is no longer kept for it."""
    with _lock:
        entries = _pending_saved()
        if any(e["token"] == token for e in entries):
            try:
                _write_pending([e for e in entries if e["token"] != token])
            except OSError:
                pass


def pending_unpairs() -> list:
    """Unpaired tokens the relay has not confirmed yet: [{relay_url, token}]. They are used for nothing but telling
    the relay. Includes a revoked token still in device.json (an unpairing whose queue entry could not be written)."""
    entries = _pending_saved()
    device = _saved_device()
    if device is not None and _token_hash(device["token"]) in _revoked() and \
            not any(e["token"] == device["token"] for e in entries):
        entries.append({"relay_url": device["relay_url"], "token": device["token"]})
    return entries


def save_device(device_id: str, name: str, account: str, token: str, relay_url: str) -> None:
    """Save a new pairing. An unpaired token still in device.json for the relay's sake is moved to the queue first;
    if it cannot be, nothing is saved (OSError), so the relay is never left un-told."""
    with _lock:
        old = _saved_device()
        if old is not None and _token_hash(old["token"]) in _revoked() and \
                not any(e["token"] == old["token"] for e in _pending_saved()):
            if len(_pending_saved()) >= PENDING_KEEP:
                raise OSError("%d earlier unpairings are still waiting to reach the relay; connect this computer to "
                              "the internet so they can be sent, then pair again" % PENDING_KEEP)
            _write_pending(_pending_saved() + [{"relay_url": old["relay_url"], "token": old["token"]}])
            if not any(e["token"] == old["token"] for e in _pending_saved()):
                raise OSError("could not keep the earlier unpairing for the relay")
        _write_private(path("device.json"), json.dumps(
            {"device_id": device_id, "name": name, "account": account, "relay_url": relay_url, "token": _protect(token)}, indent=1))


def clear_device(token: str) -> bool:
    """Delete the pairing that uses `token`. A newer pairing saved meanwhile is left alone: whoever asks to delete an
    old pairing (a connection the relay revoked, an unpairing) can never take a new one with it. True when that token
    is no longer on disk. If the file cannot be deleted it is emptied instead; if neither works the caller is told
    (False) and must not carry on as if it were gone."""
    with _lock:
        current = _saved_device()
        if current is None or current["token"] != token:
            return True
        file = path("device.json")
        try:
            os.unlink(file)
        except FileNotFoundError:
            return True
        except OSError:
            try:
                with open(file, "w", encoding="utf-8") as f:
                    f.write("{}")
            except OSError:
                pass
        current = _saved_device()
    return current is None or current["token"] != token
