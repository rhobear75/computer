"""The gate every agent call passes: the owner's consent (once per agent), Stop, and what an agent may never touch.

Rules it holds:
- Nothing runs without a session the owner approved on this machine. A session belongs to one agent (door, client,
  session id) and ends after `session_idle_minutes` without a call, on Stop, or when the app exits.
- The owner is asked once per agent (owner decision 2026-12-11): a yes given on this machine is remembered on disk, so the same agent
  starts its next session, even after a restart, without a question. It is asked again only after the owner forgot it
  (or all agents) from the tray, or, for a remote agent, after this computer was paired again. A local agent is the
  program Windows reports at the other end of the connection plus the name it gives: that is per-program metadata
  from the OS, not a secret the agent proves. Accepted risk, outside the threat model (maintainer decision 2026-12-11, the
  owner-switch model): a program running as the same Windows user can read any per-agent secret from the harness's
  config and can move the mouse and keyboard itself without this program, so a per-agent secret would not protect
  more. A different program reusing a remembered agent's name is asked. A remote agent is the relay's digest of that app's OAuth client on the account. An agent without either is
  asked each session. Stop still ends every session and refuses calls for a while; it does not forget anyone.
- Local agents can be trusted by setting ("trust_local"); remote agents are let in without a question only while
  the owner has switched "allow without asking" on from the tray, for a limited time.
- Stop (Esc or the tray) ends every session, switches "allow without asking" off and interrupts the action in
  flight. For a short while after it, calls are refused without asking again. Stop also wins over a question that
  is on screen: every Stop starts a new epoch, and a yes that was given to a question asked in an earlier epoch
  admits nobody, however the two were ordered.
- The owner's own Stop (Esc or the tray) also pauses agents (owner decision 2026-12-11): every call is refused, without a question on
  screen, until the owner chooses Resume in the tray. Other stops (unpairing, Quit, Forget) only refuse for a while.
- A denied or unanswered question is not asked again for a minute, so an agent cannot nag the owner into a yes.
- Every admission is a grant with its own number. A call carries the grant it was admitted under and runs only while
  that same grant is alive: a call admitted before a Stop never runs under the yes the owner gives afterwards.
"""
import hashlib
import re
import threading
import time

STOP_COOLDOWN_S = 10.0
DENY_COOLDOWN_S = 60.0


class Refused(Exception):
    """The call may not run. `code` is stable; the message is written for the agent to read."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def agent_key(agent: dict) -> tuple:
    """A live session: the door, the name, the session id and, on the local doors, the program Windows says opened
    it, so no other program can carry on in it by giving the same name and session id."""
    return (agent.get("door"), agent.get("client"), agent.get("session"), agent.get("program"))


_REMOTE_ID = re.compile(r"[0-9a-f]{32}")
_ENTRY_FIELDS = ("id", "door", "label", "device", "since")


def _plain(text, limit: int) -> str:
    """Display text with no control characters, cut to `limit`."""
    return re.sub(r"[\x00-\x1f\x7f]", "", str(text or ""))[:limit]


def remember_id(agent: dict) -> str | None:
    """The name under which the owner's yes to this agent is remembered; None when it cannot be, and the agent is then
    asked each session. A local agent is the program Windows says is calling (never only the name it gives itself)
    together with that name; a remote agent is the relay's digest of that app on the account."""
    name = _plain(agent.get("client"), 60).strip()
    if agent.get("door") == "local" and agent.get("program") and name:
        program = hashlib.sha256(str(agent["program"]).lower().encode("utf-8")).hexdigest()[:32]
        return "local:%s:%s" % (program, name)
    if agent.get("door") == "remote" and _REMOTE_ID.fullmatch(str(agent.get("agent") or "")):
        return "remote:%s" % agent["agent"]
    return None


def _valid_entry(a) -> dict | None:
    """A saved entry as the program writes it, or None: anything else on disk is ignored (that agent is asked)."""
    if not isinstance(a, dict) or not isinstance(a.get("id"), str):
        return None
    door = a.get("door")
    if door == "local":
        ok = re.fullmatch(r"local:[0-9a-f]{32}:[^\x00-\x1f\x7f]{1,60}", a["id"]) and a.get("device") is None
    elif door == "remote":
        ok = re.fullmatch(r"remote:[0-9a-f]{32}", a["id"]) and isinstance(a.get("device"), str) and a["device"]
    else:
        ok = False
    if not ok:
        return None
    since = a.get("since")
    return {"id": a["id"], "door": door, "label": _plain(a.get("label"), 80) or "An agent", "device": a.get("device"),
            "since": since if isinstance(since, int) else 0}


class Remembered:
    """The agents the owner said yes to. `load() -> dict` and `save(dict)` keep {"agents": [...]} on disk; each entry
    holds exactly the agent's id, door, label, when, and for a remote agent the pairing it was given under: never a
    session or a credential. `device()` is the current pairing's id (None when not paired); `wipe()` deletes the file.

    Forgetting fails closed: what the owner forgot is refused for as long as the program runs, even if the file could
    not be changed, and if neither rewriting nor deleting the file works the caller is told (False) so the owner can be
    warned before a restart could bring the agent back."""

    def __init__(self, load, save, device=lambda: None, clock=time.time, wipe=None):
        self._load, self._save, self._device, self._clock = load, save, device, clock
        self._wipe = wipe
        self._lock = threading.Lock()
        self._forgotten: set[str] = set()     # this run: never admitted again without a new yes

    def device(self):
        return self._device()

    def _entries(self) -> list:
        try:
            agents = (self._load() or {}).get("agents")
        except Exception:
            return []
        if not isinstance(agents, list):
            return []
        valid = [e for e in (_valid_entry(a) for a in agents) if e]
        return [e for e in valid if e["id"] not in self._forgotten]

    def _write(self, agents: list) -> bool:
        try:
            self._save({"agents": agents})
            return True
        except Exception:
            return False

    def agents(self) -> list[dict]:
        with self._lock:
            return [dict(a) for a in self._entries()]

    def knows(self, agent: dict, device=None) -> bool:
        """`device`: the pairing the caller read (remote agents); the current one when not given."""
        key = remember_id(agent)
        if key is None:
            return False
        if agent.get("door") == "remote":
            device = device if device is not None else self._device()
            if not device:
                return False
        else:
            device = None
        with self._lock:
            return any(a["id"] == key and a["device"] == device for a in self._entries())

    def remember(self, agent: dict, device=None) -> bool:
        """Keep the owner's yes. `device`: the pairing it was given under (remote agents). True when it is on disk."""
        key = remember_id(agent)
        if key is None:
            return False
        if agent.get("door") == "remote":
            if not device:
                return False
        else:
            device = None
        with self._lock:
            # Remote agents allowed under another pairing are not carried over: a new pairing asks them again.
            agents = [a for a in self._entries()
                      if a["id"] != key and (a["door"] != "remote" or a["device"] == self._device())]
            now = int(self._clock())
            agents.append({"id": key, "door": agent.get("door"), "label": _plain(agent_label(agent), 80),
                           "device": device, "since": now})
            if not self._write(agents):
                return False          # the yes stands for this session only; a forgotten record stays forgotten
            self._forgotten.discard(key)
            return True

    def forget(self, key: str | None) -> bool:
        """Forget one agent (or all, `key` None). False only when the file still holds it after every try."""
        with self._lock:
            if key is None:
                self._forgotten.update(a["id"] for a in self._entries())
                keep = []
            else:
                self._forgotten.add(key)
                keep = [a for a in self._entries()]
            if self._write(keep):
                return True
            if self._wipe is not None:
                try:
                    self._wipe()        # fail closed: every agent is asked again rather than one let back in
                    return True
                except Exception:
                    pass
            return False


def agent_label(agent: dict) -> str:
    client = str(agent.get("client") or "An agent")[:60]
    return "%s (%s)" % (client, "on this computer" if agent.get("door") == "local" else "remote")


class Gate:
    def __init__(self, ask, settings: dict, log, clock=time.monotonic, on_change=None, on_stop=None, remembered=None,
                 on_forget=None):
        """`ask(agent) -> bool` shows the owner the question on this machine and blocks until answered or timed out.
        `on_stop()` runs on every Stop, whoever called it: let go of held input, take the question off the screen."""
        self._ask = ask
        self._settings = settings
        self._log = log
        self._clock = clock
        self._on_change = on_change or (lambda: None)
        self._on_stop = on_stop or (lambda: None)
        self._remembered = remembered
        self._on_forget = on_forget or (lambda keys: None)
        self._revocations = 0     # one more on every Forget
        self._forgot_at: dict[str, int] = {}   # agent id (or "*" for all) -> the Forget that last named it
        self._epoch = 0
        self._grants = 0          # one number per session the owner (or a standing permission) let in
        self._asking = 0
        self._lock = threading.RLock()
        self._ask_lock = threading.Lock()
        self._sessions: dict[tuple, dict] = {}
        self._denied: dict[tuple, float] = {}
        self._stopped_at: float | None = None
        self._unattended_until = 0.0
        # After a Stop, standing permissions (trust_local, allow without asking) stay off until the owner says yes
        # to something again: Stop must not be undone by an agent simply calling back.
        self._suspended = False
        self._paused = False      # the owner's Stop: refused, never asked, until the owner resumes

    # ---- owner controls (tray) -------------------------------------------------------------------------------
    def stop(self, reason: str = "stop", pause: bool = False) -> None:
        """The owner's Stop: interrupt now, end every session, and take back every standing permission. With `pause`,
        nothing is let in again (and nobody is asked) until resume()."""
        with self._lock:
            had = bool(self._sessions)
            self._epoch += 1
            self._sessions.clear()
            self._unattended_until = 0.0
            self._stopped_at = self._clock()
            self._suspended = True
            self._paused = self._paused or pause
        self._log.write("stop", reason=reason, sessions_ended=had, **({"paused": True} if pause else {}))
        try:
            self._on_stop()
        finally:
            self._on_change()

    def forget(self, key: str | None) -> bool:
        """The owner's Forget (one agent, or every agent when `key` is None): its yes is no longer remembered, its live
        sessions end now (the call under way stops, what it held is let go) and an admission already under way for
        it never completes. False when the record could not be removed from disk: the owner must be warned."""
        with self._lock:
            self._revocations += 1
            self._forgot_at[key or "*"] = self._revocations
            ended = [k for k, s in self._sessions.items() if key is None or remember_id(s["agent"]) == key]
            for k in ended:
                del self._sessions[k]
            ok = self._remembered.forget(key) if self._remembered is not None else True
        self._log.write("forget", who=key or "all", saved=ok)
        try:
            if ended:
                self._on_forget(ended)
        finally:
            self._on_change()
        return ok

    def resume(self) -> None:
        """The owner's Resume, from the tray: agents may come back as the settings allow."""
        with self._lock:
            was, self._paused = self._paused, False
            self._stopped_at = None   # the owner's own hand: the cooldown after Stop ends with it
        if was:
            self._log.write("resume")
        self._on_change()

    def allow_unattended(self, seconds: float) -> None:
        with self._lock:
            self._unattended_until = self._clock() + seconds if seconds > 0 else 0.0
            if seconds > 0:
                self._suspended = False  # the owner's own hand on the tray
        self._log.write("unattended", seconds=int(seconds))
        self._on_change()

    # ---- state ------------------------------------------------------------------------------------------------
    def asking(self) -> bool:
        """True while a consent question is (or is about to be) on screen."""
        with self._lock:
            return self._asking > 0

    def paused(self) -> bool:
        with self._lock:
            return self._paused

    def unattended(self) -> bool:
        with self._lock:
            return self._clock() < self._unattended_until

    def active_sessions(self) -> list[dict]:
        idle = float(self._settings.get("session_idle_minutes", 15)) * 60
        with self._lock:
            now = self._clock()
            for key in [k for k, s in self._sessions.items() if now - s["last"] > idle]:
                del self._sessions[key]
            return [dict(s["agent"]) for s in self._sessions.values()]

    def setting(self, name: str) -> bool:
        return self._settings.get(name) is True

    def settings_changed(self, settings: dict) -> None:
        self._settings = settings

    # ---- the gate ---------------------------------------------------------------------------------------------
    def admit(self, agent: dict) -> int:
        """Return the grant `agent` holds a live session under; raise Refused otherwise. May block on the owner's
        answer. The call keeps the number and asks `still_admitted(agent, grant)` while it runs."""
        key = agent_key(agent)
        grant = self._touch(key)
        if grant:
            return grant
        # What this admission is checked against at the end, read before it waits its turn: a Forget or a new
        # pairing while it waits behind another agent's question lets it nobody in.
        with self._lock:
            revocations = self._revocations
        device = self._remembered.device() if self._remembered is not None and agent.get("door") == "remote" else None
        # One question on screen at a time; a second agent waits its turn.
        with self._ask_lock:
            grant = self._touch(key)
            if grant:
                return grant
            with self._lock:
                now = self._clock()
                epoch = self._epoch
                if self._paused:
                    raise Refused("paused", "The owner pressed Stop: agents are paused on this computer until the "
                                            "owner resumes them from the RHOBEAR Computer tray. Do not retry.")
                if self._stopped_at is not None and now - self._stopped_at < STOP_COOLDOWN_S:
                    raise Refused("stopped", "The owner pressed Stop. Do not retry; wait for the owner to ask again.")
                if now - self._denied.get(key, -1e9) < DENY_COOLDOWN_S:
                    raise Refused("consent_denied", "The owner did not allow this session. Do not retry; ask the owner.")
                trusted = not self._suspended and (
                    (agent.get("door") == "local" and self._settings.get("trust_local") is True)
                    or (agent.get("door") == "remote" and now < self._unattended_until))
                how = "standing permission"
                if not trusted and self._settings.get("agent_accept_prompts") is True:
                    # The owner's setting: the question never comes up (Stop still stops; this is not suspended).
                    trusted, how = True, "owner setting"
                if not trusted and self._remembered is not None and not self._forgotten_since(agent, revocations) \
                        and self._remembered.knows(agent, device):
                    trusted, how = True, "remembered"
            if not trusted:
                how = "asked"
                with self._lock:
                    self._asking += 1
                self._on_change()
                try:
                    allowed = bool(self._ask(agent))
                finally:
                    with self._lock:
                        self._asking -= 1
                if not allowed:
                    with self._lock:
                        stopped = self._epoch != epoch
                        if not stopped:
                            self._denied[key] = self._clock()
                    self._log.write("consent", agent, allowed=False, stopped=stopped)
                    self._on_change()
                    if stopped:
                        raise Refused("stopped", "The owner pressed Stop. Do not retry; wait for the owner to ask again.")
                    raise Refused("consent_denied",
                                  "The owner did not allow this session on the computer (no answer counts as no). "
                                  "Do not retry; ask the owner to allow it on the computer.")
            with self._lock:
                # Stop since the question was asked (or since the standing permission was read) wins, whichever
                # came first on the screen: the yes belonged to a moment that is over.
                if self._epoch != epoch:
                    stale = "stopped"
                elif self._forgotten_since(agent, revocations) or (
                        agent.get("door") == "remote" and self._remembered is not None
                        and self._remembered.device() != device):
                    stale = "forgotten"     # the owner forgot this agent, or the pairing changed, meanwhile
                else:
                    stale = False
                    now = self._clock()
                    self._grants += 1
                    grant = self._grants
                    self._sessions[key] = {"agent": dict(agent), "started": now, "last": now, "grant": grant}
                    self._denied.pop(key, None)
                    self._stopped_at = None
                    if not trusted:
                        self._suspended = False
                    if how == "asked" and self._remembered is not None:
                        # Under the gate's lock: a Forget cannot slip between this check and the write.
                        self._remembered.remember(agent, device)
            if stale == "stopped":
                self._log.write("consent", agent, allowed=False, stopped=True)
                self._on_change()
                raise Refused("stopped", "The owner pressed Stop. Do not retry; wait for the owner to ask again.")
            if stale:
                self._log.write("consent", agent, allowed=False, forgotten=True)
                self._on_change()
                raise Refused("forgotten", "The owner took this agent's permission back while it was being let in. "
                                           "Do not retry; ask the owner.")
            self._log.write("consent", agent, allowed=True, how=how)
        self._on_change()
        return grant

    def _forgotten_since(self, agent: dict, revocations: int) -> bool:
        """True when the owner forgot this agent (or every agent) after `revocations` was read. Under self._lock."""
        rid = remember_id(agent)
        return max(self._forgot_at.get("*", 0), self._forgot_at.get(rid, 0) if rid else 0) > revocations

    def _touch(self, key: tuple) -> int:
        """The live session's grant (and it counts as used now), or 0."""
        idle = float(self._settings.get("session_idle_minutes", 15)) * 60
        with self._lock:
            session = self._sessions.get(key)
            if not session:
                return 0
            now = self._clock()
            if now - session["last"] > idle:
                del self._sessions[key]
                return 0
            session["last"] = now
            return session["grant"]

    def still_admitted(self, agent: dict, grant: int | None = None) -> bool:
        """True while the agent's session is alive and, given `grant`, is still the session the call was admitted
        under: false the moment Stop ended it, even mid-action, and false for good after that, even once the owner
        has let the same agent in again."""
        with self._lock:
            session = self._sessions.get(agent_key(agent))
            return session is not None and (grant is None or session["grant"] == grant)
