"""The one path every agent call takes, whichever door it came through.

    admit (the owner's consent for this session)  ->  guards  ->  log the intent  ->  show the indicator
    ->  run on the desktop, stopping the instant the owner presses Stop  ->  log the outcome

One action runs at a time: there is one desktop and one hand. The same lock is held while the owner is being asked
a question, so no agent can act while a consent window is on screen.

The checks that protect the owner (Stop, the program's own windows, password fields) are made twice: once before the
action starts, and again by the backend immediately before each press, key or character it sends, because the screen
can change while an action runs. A call runs only under the grant it was admitted with (safety.Gate): a Stop ends that
grant for good, and a picture taken while it ended is not handed over.
"""
import math
import threading
import time

from .safety import Gate, Refused, agent_key, agent_label

OBSERVE = frozenset({"screenshot", "zoom", "screens", "windows", "cursor", "window_list", "window_shot", "wait"})
POINTER = frozenset({"move", "click", "double_click", "right_click", "middle_click", "triple_click", "down", "up",
                     "drag", "scroll"})
KEYBOARD = frozenset({"type", "key", "hotkey"})
DRIVE = POINTER | KEYBOARD | {"focus"}
ACTIONS = OBSERVE | DRIVE | {"batch"}
MAX_BATCH_STEPS = 50
MAX_TEXT = 10_000
MAX_WAIT_S = 30.0

# The only keys known not to put a character into a field. Everything else counts as typing (letters, the number pad,
# IME and media keys, names this list does not know), so with a password field focused the rule fails closed.
_SILENT_KEYS = frozenset(
    {"enter", "return", "tab", "esc", "escape", "backspace", "delete", "del", "up", "down", "left", "right", "home",
     "end", "pageup", "pagedown", "pgup", "pgdn", "insert", "capslock", "numlock", "scrolllock", "pause",
     "shift", "shiftleft", "shiftright", "ctrl", "ctrlleft", "ctrlright", "alt", "altleft", "altright",
     "win", "winleft", "winright"} | {"f%d" % i for i in range(1, 25)})
_PASTE = ({"shift", "insert"},)
# Names other harnesses use for the same keys (Gemini sends "super" for the Windows key), read as ours.
_KEY_ALIASES = {"super": "win", "meta": "win", "windows": "win", "cmd": "win", "command": "win", "control": "ctrl",
                "option": "alt"}
_NUMBERS = ("x", "y", "x2", "y2", "amount", "scale", "maxdim", "monitor", "seconds", "duration", "interval", "gap")
_STRINGS = ("text", "key", "title", "button", "format")
MAX_COORD = 1_000_000
MAX_POINTS = 512
MAX_VIEWS = 16


class Result:
    def __init__(self, text: str, ok: bool = True, image: bytes | None = None, mime: str | None = None):
        self.text, self.ok, self.image, self.mime = text, ok, image, mime


def produces_text(params: dict) -> bool:
    """True when the action could put characters into the focused field. It errs towards yes: only keys known not to
    produce a character (enter, tab, arrows, backspace, esc, the modifiers...) are let through with a password field
    focused, so a shortcut such as ctrl+a, a media key or a key name this list does not know is refused there."""
    action = params.get("action")
    if action == "type":
        return bool(params.get("text"))
    if action == "key":
        return str(params.get("key") or "").lower() not in _SILENT_KEYS
    if action == "hotkey":
        keys = [str(k).lower() for k in params.get("keys") or []]
        return any(k not in _SILENT_KEYS for k in keys) or set(keys) in _PASTE
    return False


def _number(value) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:   # an integer too large for a float
        return False


SETTINGS_QUIET_S = 2.0   # after an agent's action, how long before a menu command counts as the owner's own hand


class Computer:
    def __init__(self, backend, guard, ui, gate: Gate, log):
        self.backend, self.guard, self.ui, self.gate, self.log = backend, guard, ui, gate, log
        self._lock = threading.Lock()
        self._views: dict[tuple, object] = {}   # each agent's own last screenshot: its coordinates mean its picture
        self._views_lock = threading.Lock()
        self._acting_until = 0.0     # monotonic: an agent's input is under way, or was until moments ago
        self.owner_notes = lambda: ""   # the owner's notes for agents (config.owner_notes), with each first result
        self._noted: dict[tuple, int] = {}   # each session: the grant whose first result carried them

    def owner_may_change_settings(self) -> bool:
        """Settings change only by the owner's own hand: never while an agent's action runs, nor for a moment after
        (a click an agent made on the tray menu lands as a menu command just after its action ends)."""
        return time.monotonic() >= self._acting_until

    def ask_owner(self, agent: dict) -> bool:
        """The consent question, asked while no action can run."""
        with self._lock:
            return bool(self.ui.ask_consent(agent))

    # ---- guards -----------------------------------------------------------------------------------------------
    def forget_views(self) -> None:
        """After a Stop nobody's old screenshot is a basis for a click any more."""
        with self._views_lock:
            self._views.clear()

    def forget_view(self, key: tuple) -> None:
        """One agent's picture, when the owner forgot that agent: its next click needs a new screenshot."""
        with self._views_lock:
            self._views.pop(key, None)

    def _keep_view(self, key: tuple, view) -> None:
        with self._views_lock:
            self._views.pop(key, None)
            if view is not None:
                self._views[key] = view
            while len(self._views) > MAX_VIEWS:
                self._views.pop(next(iter(self._views)))

    def _guard(self, params: dict) -> None:
        action = params["action"]
        if self.guard.owner_ui_active():
            self._blocked_by_setting("The open menu")
        if action in POINTER:
            if ("x" in params or "points" in params) and self.backend.view() is None:
                # Coordinates are pixels of this agent's own last screenshot. Without one (none yet, or forgotten at
                # a Stop) they mean nothing, and are never guessed at as screen pixels.
                raise Refused("no_screenshot", "Take a screenshot first: x and y are pixels of your latest screenshot.")
            for x, y in self._points(params):
                self._check_spot(x, y)
        if action in KEYBOARD:
            self._check_key()
            if produces_text(params):
                self._check_text()

    def _check_text(self) -> None:
        """May a character go into the field that has the focus right now? Asked before the action and again by the
        backend before every character: focus moves (a Tab inside the text, a page that jumps to its password box)
        and the owner can take the permission back while the text is still being typed."""
        if self.gate.setting("agent_sign_in"):   # the one switch that decides (owner decision 2026-12-11)
            return
        secret = self.guard.focused_is_password()
        if secret is True:
            raise Refused("password_field",
                          "The focused field is a password field and the owner's setting 'Sign in for me' is off, so "
                          "nothing was typed. Ask the owner to type it, or to turn 'Sign in for me' on in RHOBEAR "
                          "Computer's settings (its tray icon, on that computer).")
        if secret is None:
            raise Refused("password_check_failed",
                          "Could not confirm the focused field is not a password field, and the owner's setting "
                          "'Sign in for me' is off, so nothing was typed. Click the field first; or ask the owner to "
                          "turn 'Sign in for me' on in RHOBEAR Computer's settings.")

    def _points(self, params: dict):
        """Screen points this pointer action will press or release on."""
        pts = []
        if params.get("x") is not None and params.get("y") is not None:
            pts.append(self.backend.to_screen(float(params["x"]), float(params["y"])))
        else:
            pts.append(self.backend.cursor_pos())
        if params["action"] == "drag":
            if params.get("x2") is not None and params.get("y2") is not None:
                pts.append(self.backend.to_screen(float(params["x2"]), float(params["y2"])))
            for p in params.get("points") or []:
                pts.append(self.backend.to_screen(float(p[0]), float(p[1])))
        return pts

    def _blocked_by_setting(self, what: str) -> None:
        """RHOBEAR Computer's own controls are the owner's to open to agents (owner decision 2026-12-11): a consent question on screen
        is "Accept prompts and consent boxes as me", everything else of ours (tray icon, menu, pairing boxes) is
        "Pair and connect for me". Off: stop here and say which setting decides."""
        if self.gate.asking():
            setting = "Accept prompts and consent boxes as me"
        elif self.gate.setting("agent_pair_and_connect"):
            return
        else:
            setting = "Pair and connect for me"
        raise Refused("own_controls",
                      "%s is RHOBEAR Computer's own, and the owner's setting '%s' is off, so agents do not use it. "
                      "Ask the owner to do this step, or to turn '%s' on in RHOBEAR Computer's settings (its tray "
                      "icon, on that computer)." % (what, setting, setting))

    def _check_spot(self, x: int, y: int) -> None:
        own = self.guard.own_window_at(x, y)
        if own is None:
            raise Refused("no_window", "Windows cannot say whose window is at that spot (or there is none: off the "
                                       "screen?), so nothing was pressed. Take a new screenshot.")
        if own:
            self._blocked_by_setting("That spot")

    def _check_press(self, x: int, y: int) -> None:
        """Called by the backend right before a button goes down or a key is sent: the last look before input."""
        if self.guard.owner_ui_active():
            self._blocked_by_setting("The open menu")
        self._check_spot(x, y)

    def _check_key(self) -> None:
        if self.guard.owner_ui_active():
            self._blocked_by_setting("The open menu")
        own = self.guard.own_window_foreground()
        if own is None:
            raise Refused("no_focus", "No window has the keyboard right now, or Windows cannot say whose it is, so "
                                      "nothing was sent. Try again.")
        if own:
            self._blocked_by_setting("The window with the keyboard")

    # ---- one action -------------------------------------------------------------------------------------------
    def _validate(self, params: dict, in_batch: bool = False) -> None:
        action = params.get("action")
        if not isinstance(action, str) or action not in ACTIONS or (in_batch and action == "batch"):
            raise Refused("unknown_action", "Unknown action %r. See the tool description for the list." % (action,))
        # One set of rules for every door and every batch step: a wrong type is a refusal the agent can read, never
        # an exception from deep inside an action.
        for name in _NUMBERS:
            if name in params and (not _number(params[name]) or abs(params[name]) > MAX_COORD):
                raise Refused("bad_arguments", "%s must be a number." % name)
        for name in _STRINGS:
            if name in params and not isinstance(params[name], str):
                raise Refused("bad_arguments", "%s must be text." % name)
        if "fast" in params and not isinstance(params["fast"], bool):
            raise Refused("bad_arguments", "fast must be true or false.")
        if "keys" in params and not (isinstance(params["keys"], list) and 0 < len(params["keys"]) <= 6
                                     and all(isinstance(k, str) for k in params["keys"])):
            raise Refused("bad_arguments", 'keys must be a short list of key names, e.g. ["ctrl","c"].')
        if "keys" in params:
            params["keys"] = [_KEY_ALIASES.get(k.lower(), k) for k in params["keys"]]
        if isinstance(params.get("key"), str):
            params["key"] = _KEY_ALIASES.get(params["key"].lower(), params["key"])
        if "box" in params and not (isinstance(params["box"], list) and len(params["box"]) == 4
                                    and all(_number(v) and abs(v) <= MAX_COORD for v in params["box"])
                                    and params["box"][2] > 0 and params["box"][3] > 0):
            raise Refused("bad_arguments", "box must be [x,y,w,h] with a width and a height above zero.")
        if "points" in params and not (isinstance(params["points"], list) and 2 <= len(params["points"]) <= MAX_POINTS
                                       and all(isinstance(p, list) and len(p) == 2
                                               and all(_number(v) and abs(v) <= MAX_COORD for v in p)
                                               for p in params["points"])):
            raise Refused("bad_arguments", "points must be [[x,y],...] with 2 to %d points." % MAX_POINTS)
        if ("x" in params) != ("y" in params) or ("x2" in params) != ("y2" in params):
            raise Refused("bad_arguments", "x and y (and x2 and y2) come together.")
        if action == "move" and "x" not in params:
            raise Refused("bad_arguments", "move needs x and y.")
        if action == "drag" and "points" not in params and not ("x" in params and "x2" in params):
            raise Refused("bad_arguments", "drag needs x, y, x2 and y2, or points=[[x,y],...].")
        if params.get("button", "left").lower() not in ("left", "right", "middle"):
            raise Refused("bad_arguments", "button must be left, right or middle.")
        if action == "type" and len(str(params.get("text") or "")) > MAX_TEXT:
            raise Refused("text_too_long", "type takes at most %d characters per call." % MAX_TEXT)
        if action == "zoom" and not params.get("box"):
            raise Refused("bad_arguments", "zoom needs box=[x,y,w,h] in the last screenshot's pixels.")
        if action == "window_shot" and not params.get("title"):
            raise Refused("bad_arguments", 'window_shot needs title="<part of the window title>".')
        if action == "hotkey" and not params.get("keys"):
            raise Refused("bad_arguments", 'hotkey needs keys=["ctrl","c"].')
        if action == "key" and not params.get("key"):
            raise Refused("bad_arguments", 'key needs key="enter".')
        if action == "batch":
            steps = params.get("steps")
            if not isinstance(steps, list) or not steps or len(steps) > MAX_BATCH_STEPS \
                    or not all(isinstance(s, dict) for s in steps):
                raise Refused("bad_arguments", "batch needs steps=[{action,...}, ...] (1 to %d steps)." % MAX_BATCH_STEPS)

    def _run_one(self, agent: dict, params: dict, stop) -> dict:
        """Guard, log and run one non-batch action. Returns the backend's dict ({"ok": bool, ...})."""
        action = params["action"]
        try:
            self._validate(params, in_batch=True)
            if stop():
                raise Refused("stopped", "Stopped by the owner.")
            if action in DRIVE:
                try:
                    self._guard(params)
                except ValueError as error:   # e.g. the screens changed since the agent's screenshot
                    raise Refused("bad_arguments", str(error)) from None
            # Looking counts: the owner sees whenever an agent is here. The frame is on the screen before anything
            # is captured or pressed; if it cannot be shown, nothing happens.
            if self.ui.indicator(True, agent_label(agent)) is False:
                raise Refused("indicator_failed", "The on-screen sign that an agent is working could not be shown, "
                                                  "so nothing was done. Try again in a moment.")
            if stop():   # showing the frame takes a moment: the owner may have pressed Stop meanwhile
                raise Refused("stopped", "Stopped by the owner.")
        except Refused as refusal:
            self.log.write("refused", agent, action=action, code=refusal.code, **self.log.describe(params))
            return {"ok": False, "error": str(refusal), "code": refusal.code}
        if not self.log.write("action", agent, action=action, **self.log.describe(params)):
            return {"ok": False, "error": "The action log could not be written, so the action was not run.", "code": "log_failed"}
        started = time.monotonic()
        try:
            if action == "wait":
                result = self._wait(params, stop)
            elif action == "window_list":
                result = {"ok": True, "windows": self.backend.window_list()}
            elif action == "window_shot":
                result = self.backend.window_shot(str(params["title"]), params.get("format"), stop)
            else:
                mapped = dict(params, action="screenshot") if action == "zoom" else params
                # Typing is checked before every character; a key or shortcut that can make one, right before it is
                # sent. Keys that cannot (enter, arrows...) are not held up by a field nobody can read.
                check_text = self._check_text if produces_text(params) else (lambda: None)
                result = self.backend.run(mapped, stop=stop, check_press=self._check_press, check_key=self._check_key,
                                          check_text=check_text)
            if action in OBSERVE and result.get("ok") is not False and stop():
                # Stopped while it looked: the picture (or the window list) belongs to a session that is over.
                result = {"ok": False, "error": "Stopped by the owner.", "code": "stopped"}
        except Refused as refusal:
            result = {"ok": False, "error": str(refusal), "code": refusal.code}
        except Exception as exc:  # noqa: BLE001  one failed action must not take the server down
            result = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc), "code": "failed"}
        self.log.write("result", agent, action=action, ok=result.get("ok") is not False,
                       error=result.get("error"), ms=int((time.monotonic() - started) * 1000))
        return result

    @staticmethod
    def _wait(params: dict, stop) -> dict:
        end = time.monotonic() + min(MAX_WAIT_S, max(0.0, float(params.get("seconds") or 0.5)))
        while time.monotonic() < end:
            if stop():
                return {"ok": False, "error": "Stopped by the owner.", "code": "stopped"}
            time.sleep(min(0.05, max(0.0, end - time.monotonic())))
        return {"ok": True}

    # ---- the door ---------------------------------------------------------------------------------------------
    def call(self, agent: dict, params: dict, cancelled=None) -> Result:
        """Run one call for an agent. `cancelled` (optional) is asked while the call runs: when it turns true the call
        stops like Stop does, for this call only (the relay gave up waiting, so nobody would see the answer)."""
        params = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            self._validate(params)
            grant = self.gate.admit(agent)
        except Refused as refusal:
            self.log.write("refused", agent, action=params.get("action"), code=refusal.code)
            return Result("%s: %s" % (refusal.code, refusal), ok=False)

        gave_up = []

        def stop() -> bool:
            if self.backend.owner_pressed_stop() and self.gate.still_admitted(agent, grant):
                self.gate.stop("esc", pause=True)   # once: Esc stays down for many looks; paused until Resume
            if cancelled is not None and not gave_up and cancelled():
                gave_up.append(True)
                self.log.write("cancelled", agent, action=params.get("action"))
            return bool(gave_up) or not self.gate.still_admitted(agent, grant)

        key = agent_key(agent)
        with self._lock:
            with self._views_lock:
                view = self._views.get(key)
            self.backend.use_view(view)
            self._acting_until = float("inf")
            try:
                if params["action"] == "batch":
                    result = self._batch(agent, params, stop)
                else:
                    result = self._format(params, self._run_one(agent, params, stop))
                return self._with_notes(key, grant, result)
            finally:
                if stop():
                    self._keep_view(key, None)
                    self.backend.release()   # whatever ended the call, no button stays held and the cursor is the owner's
                else:
                    self._keep_view(key, self.backend.view())
                self._acting_until = time.monotonic() + SETTINGS_QUIET_S
                self.ui.indicator_idle()

    def _with_notes(self, key: tuple, grant: int, result: Result) -> Result:
        """The owner's notes go with the first successful result of each grant (a session let in again after Stop,
        Forget or idle expiry is a new grant), so agents on every door (whose MCP instructions this program does not
        write) know them before they act on them."""
        if not result.ok or self._noted.get(key) == grant:
            return result
        self._noted[key] = grant
        notes = self.owner_notes()
        if notes:
            result.text = "The owner's notes for agents (written by the owner on this computer):\n%s\n\n%s" % (
                notes, result.text)
        return result

    def _batch(self, agent: dict, params: dict, stop) -> Result:
        steps = params["steps"]
        gap = min(2.0, max(0.0, float(params.get("gap") or 0.06)))
        lines, last_shot, done = [], None, 0
        for i, raw in enumerate(steps):
            step = {k: v for k, v in raw.items() if v is not None}
            step.setdefault("fast", True)
            r = self._run_one(agent, step, stop) if isinstance(step.get("action"), str) else \
                {"ok": False, "error": "step has no action"}
            ok = r.get("ok") is not False
            lines.append("%d. %s %s" % (i + 1, step.get("action"), "ok" if ok else "FAILED: %s" % r.get("error")))
            if not ok:
                break
            done += 1
            if r.get("image"):
                last_shot = r
            if step.get("action") in ("click", "double_click", "type", "key", "hotkey", "focus"):
                time.sleep(gap)
        head = "Batch %s: %d of %d steps.\n%s" % ("done" if done == len(steps) else "STOPPED", done, len(steps), "\n".join(lines))
        if last_shot:
            return Result(head + "\nLast " + self._shot_note("screenshot", last_shot), ok=done == len(steps),
                          image=last_shot["image"], mime=last_shot["mime"])
        return Result(head, ok=done == len(steps))

    @staticmethod
    def _shot_note(action: str, r: dict) -> str:
        return ("%s %sx%spx of screen %sx%s (origin %s,%s). Click using these image pixels."
                % ("Zoom" if action == "zoom" else "Screenshot", r["imgw"], r["imgh"], r["width"], r["height"],
                   r["left"], r["top"]))

    def _format(self, params: dict, r: dict) -> Result:
        action = params["action"]
        if r.get("ok") is False:
            code = r.get("code") or "failed"
            return Result("%s: %s" % (code, r.get("error") or "the action failed"), ok=False)
        if action in ("screenshot", "zoom") and r.get("image"):
            return Result(self._shot_note(action, r), image=r["image"], mime=r["mime"])
        if action == "window_shot":
            return Result('Window "%s" %sx%spx (captured on its own, even behind other windows).'
                          % (r.get("title"), r.get("w"), r.get("h")), image=r["image"], mime=r["mime"])
        if action in ("windows", "window_list"):
            rows = r.get("windows") or []
            return Result("Windows:\n" + "\n".join(
                '- "%s"%s%s' % (w["title"], " %sx%s" % (w["width"], w["height"]) if "width" in w else "",
                                " (minimized)" if w.get("minimized") else "") for w in rows[:40]))
        r = {k: v for k, v in r.items() if k not in ("image", "mime")}
        return Result(str(r))
