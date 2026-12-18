"""The running program: a tray icon, the local MCP door on 127.0.0.1 and the outbound relay connection.

It sits idle until an agent calls: nothing is captured, hooked or sent while no agent holds a session.
"""
import os
import subprocess
import sys
import threading
import webbrowser

from . import __version__, config, relay, server
from .actionlog import ActionLog
from .core import Computer
from .safety import Gate, Remembered, agent_label

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def is_package_answer(code: int) -> bool:
    """GetCurrentPackageFullName with no buffer answers ERROR_INSUFFICIENT_BUFFER (122) only when there is a package
    name to give; APPMODEL_ERROR_NO_PACKAGE (15700) or any other error means the zip install."""
    return code == 122


def packaged() -> bool:
    """True when installed from the Microsoft Store (an MSIX package), whose folder changes with every update."""
    if sys.platform != "win32":
        return False
    import ctypes
    length = ctypes.c_uint32(0)
    return is_package_answer(ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(length), None))


def store_alias() -> str | None:
    """The `rhobear-computer.exe` a Store install puts on the PATH (packaging/build_msix.py); None without
    LOCALAPPDATA."""
    base = os.environ.get("LOCALAPPDATA")
    return os.path.join(base, "Microsoft", "WindowsApps", "rhobear-computer.exe") if base else None


def alias_problem() -> str | None:
    """Why a Store install cannot be started by its alias (setup, Start with Windows), in words for the owner; None
    when it can, or when this is the zip install."""
    if not packaged():
        return None
    alias = store_alias()
    if alias is None:
        return ("Windows did not give DriveRho a LOCALAPPDATA folder, so it cannot find its "
                "rhobear-computer.exe alias.")
    if os.path.exists(alias):
        return None
    return ("Windows has the rhobear-computer.exe alias turned off. Turn it on in Settings > Apps > "
            "Advanced app settings > App execution aliases.")


def launch_command() -> str:
    """How Windows should start this program at sign-in."""
    if getattr(sys, "frozen", False):
        alias = store_alias() if packaged() else None
        return '"%s" run' % (alias or sys.executable)
    return '"%s" -m rhobear_computer run' % sys.executable.replace("python.exe", "pythonw.exe")


def setup_message(settings: dict, token_path: str) -> str:
    """The "connect an agent" text, with how to turn the alias on when a Store install has it off."""
    text = ("Agents on this computer (Claude Code, Claude Desktop, Cursor, ...):\n\n"
            "  command:  \"%s\" mcp\n\n"
            "or, for clients that take a URL:\n\n  http://127.0.0.1:%d/mcp\n  header  Authorization: Bearer <token>\n"
            "  (the token is in %s)\n\n"
            "Agents anywhere else (ChatGPT, Gemini, Claude.ai): pair this computer, then add the connector\n\n"
            "  %s/mcp\n\nFull guide: https://github.com/rhobear75/computer#connect"
            % (setup_command(), settings["local_port"], token_path, settings["relay_url"]))
    problem = alias_problem()
    if problem:
        text += "\n\n%s Until then the command above works only until the next Store update." % problem
    return text


def autostart_notice(settings: dict) -> str | None:
    """At start: "Start with Windows" is on but a Store install's alias has since been turned off."""
    problem = settings.get("start_with_system") and alias_problem()
    return problem and "Start with Windows will not work. " + problem


def tell_autostart_notice(ui, settings: dict) -> bool:
    """Show autostart_notice() in the tray once the tray is up; True when it was shown."""
    notice = autostart_notice(settings)
    if not notice or not ui.wait_ready():
        return False
    ui.notify(config.DISPLAY_NAME, notice)
    return True


def setup_command() -> str:
    """The command an agent on this computer runs (with `mcp`): the alias for a Store install, whose folder changes;
    while the alias is off, this install's exe (good until the next Store update; the setup text says so)."""
    if packaged() and alias_problem() is None:
        return "rhobear-computer.exe"
    return sys.executable if getattr(sys, "frozen", False) else "rhobear-computer"


def set_autostart(on: bool) -> None:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if on:
            winreg.SetValueEx(key, config.APP_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(key, config.APP_NAME)
            except FileNotFoundError:
                pass


class MenuInput:
    """What worked the tray menu while it was open, as Windows reported it: button presses and keys, each marked
    injected (SendInput: an agent, or any other program) or not (the owner's own hand)."""

    def __init__(self):
        self._seen = False
        self._injected = False

    def saw(self, button: bool, injected: bool) -> None:
        if not button:
            return                 # a pointer move alone chooses nothing
        self._seen = True
        self._injected = self._injected or bool(injected)

    def by_owner(self) -> bool:
        """True only when the menu was worked by hand and by hand only: no injected press or key at all."""
        return self._seen and not self._injected


class OwnerOnly:
    """A menu item that widens what agents may do (owner decision 2026-12-11: only the owner changes these). It runs only when the
    menu was worked by the owner's own hand, and never while an agent's action is running."""
    owner_only = True

    def __init__(self, change, may_change, refused):
        self._change, self._may_change, self._refused = change, may_change, refused

    def run(self, by_owner: bool) -> None:
        if not by_owner:
            return self._refused("agent_input")
        if not self._may_change():
            return self._refused("agent_acting")
        self._change()


class OwnerControls:
    """What an agent may never touch or type into: this program's windows, its tray icon and its open menu (the
    icon and the menu sit in windows the shell owns, so they are asked of the UI, not of the window's process)."""

    def __init__(self, guard_win, ui):
        self._win, self._ui = guard_win, ui
        self.focused_is_password = guard_win.focused_is_password

    def owner_ui_active(self) -> bool:
        return bool(self._ui.menu_open)

    def own_window_at(self, x: int, y: int) -> bool | None:
        """True: ours, refused. None: Windows cannot say, refused too. Only a definite False lets an agent press."""
        try:
            own = self._win.own_window_at(x, y)
            if own is None or own:
                return own
            rect = self._ui.tray_icon_rect()
            if rect is None:
                # Windows cannot say where the icon is, so the whole notification area is treated as the icon.
                return self._win.on_shell_tray(x, y)
            return rect[0] <= int(x) < rect[2] and rect[1] <= int(y) < rect[3]
        except Exception:
            return None

    def own_window_foreground(self) -> bool | None:
        if self._ui.menu_open:
            return True
        try:
            return self._win.own_window_foreground()
        except Exception:
            return None


class App:
    UNPAIR_RETRY_S = 60.0     # how often an unpairing the relay has not heard is tried again

    def __init__(self):
        from . import guard_win, screen_win, ui_win
        self.ui_win = ui_win
        self.settings = config.load_settings()
        self.log = ActionLog(log_typed_text=self.settings["log_typed_text"])
        if config.settings_problem:
            self.log.write("settings_unreadable", reason=config.settings_problem, kept="last settings read")
        self.backend = screen_win.Backend()
        self.ui = ui_win.WinUI(self.backend, self.menu, self.stop, self.settings["consent_timeout_seconds"])
        self.remembered = Remembered(config.load_agents, config.save_agents, wipe=config.wipe_agents,
                                     device=lambda: (config.load_device() or {}).get("device_id"))
        self.gate = Gate(lambda agent: self.computer.ask_owner(agent), self.settings, self.log, on_change=self.changed,
                         on_stop=self.let_go, remembered=self.remembered, on_forget=self.let_go_of)
        self.computer = Computer(self.backend, OwnerControls(guard_win, self.ui), self.ui, self.gate, self.log)
        self.computer.owner_notes = config.owner_notes
        self.relay = relay.RelayClient(self.computer, on_state=lambda _s: self.changed(), on_revoked=self.revoked)
        self.token = config.local_token()
        self._pairing = threading.Lock()   # pairing and unpairing, one at a time
        self._pair_code = None
        self._recheck = None
        self._quitting = threading.Event()
        self._finishing = threading.Lock()

    # ---- owner actions ----------------------------------------------------------------------------------------
    def stop(self) -> None:
        """Esc or the tray's Stop: end every session now and pause agents until the owner resumes them (owner decision 2026-12-11). It
        always acts, whether or not an agent is in: a question on screen is answered No, and standing permissions are
        taken back."""
        busy = bool(self.gate.active_sessions()) or self.gate.unattended() or self.gate.asking()
        self.gate.stop("owner", pause=True)
        if busy:
            self.ui.notify(config.DISPLAY_NAME, "Stopped. Agents are paused until you choose Resume agents in this menu.")

    def let_go(self) -> None:
        """Runs on every Stop, whoever pressed it (the owner, Esc seen mid-action, an unpairing, Quit): no button
        stays held, the owner's cursor is back, the frame is down and no question is left on screen."""
        self.backend.release()
        self.computer.forget_views()
        self.ui.dismiss_consent()
        self.ui.indicator(False)

    def _whois(self, client_port: int, server_port: int):
        from . import guard_win
        return guard_win.caller_program(client_port, server_port)

    def let_go_of(self, keys) -> None:
        """The owner forgot an agent: whatever input it held is let go and its picture is dropped."""
        self.backend.release()
        for key in keys:
            self.computer.forget_view(key)

    def forget(self, key) -> None:
        if not self.gate.forget(key):
            self.ui_win.message_box(
                "DriveRho could not remove this from its list of allowed agents on disk (%s).\n\n"
                "It is refused until DriveRho quits. Delete that file by hand before you restart it, or the "
                "agent may be let in again without asking." % config.path("agents.json"),
                config.DISPLAY_NAME + ": could not forget", self.ui_win.MB_OK | self.ui_win.MB_ICONWARNING)

    def changed(self) -> None:
        sessions = self.gate.active_sessions()
        self.ui.watch_escape(bool(sessions))
        if not sessions:
            self.backend.release()   # sessions also end by going idle: nothing they held stays held
        who = ", ".join(agent_label(a) for a in sessions[:3])
        self.ui.set_tip("%s: %s" % (config.DISPLAY_NAME, ("in use by " + who) if sessions else "idle"))
        # Sessions also end by going idle, which nothing announces: look again in a minute while any is open.
        if self._recheck:
            self._recheck.cancel()
            self._recheck = None
        if sessions:
            self._recheck = threading.Timer(60, self.changed)
            self._recheck.daemon = True
            self._recheck.start()

    def revoked(self) -> None:
        self.gate.stop("unpaired")
        self.ui.notify(config.DISPLAY_NAME, "This computer was unpaired. Remote agents can no longer reach it.")

    def pair(self) -> None:
        if not self._pairing.acquire(blocking=False):
            return
        try:
            mb = self.ui_win
            relay_url = self.settings["relay_url"]
            self.finish_unpair(retry=False)   # an old pairing still waiting for the relay is settled first
            if self._quitting.is_set():
                return
            if len(config.pending_unpairs()) >= config.PENDING_KEEP:
                mb.message_box("%d earlier unpairings are still waiting to reach the relay, so a new pairing cannot be "
                               "kept track of yet. Connect this computer to the internet, wait a minute, then pair "
                               "again." % config.PENDING_KEEP, flags=mb.MB_OK | mb.MB_ICONWARNING)
                return
            try:
                start = relay.pair_start(relay_url)
            except relay.RelayError as error:
                mb.message_box("Could not start pairing: %s" % error, flags=mb.MB_OK | mb.MB_ICONWARNING)
                return
            self._pair_code = start["user_code"]
            go = mb.message_box(
                "Your pairing code is:\n\n        %s\n\n"
                "Press OK to open %s in your browser. Sign in to YOUR OWN RHOBEAR account there and check that the "
                "page shows this same code.\n\n"
                "Never give this code to anyone: whoever enters it can ask to control this computer."
                % (start["user_code"], start["verification_uri"]),
                config.DISPLAY_NAME + ": pair this computer", mb.MB_OKCANCEL | mb.MB_ICONINFORMATION)
            if go != mb.IDOK:
                return
            webbrowser.open(start.get("verification_uri_complete") or start["verification_uri"])
            self.ui.notify("Pairing code: %s" % start["user_code"], "Waiting for you to confirm it in the browser.")
            done = relay.pair_wait(relay_url, start)
            if not done:
                mb.message_box("Pairing was not completed (the code expired or was refused). Nothing changed.",
                               flags=mb.MB_OK | mb.MB_ICONWARNING)
                return
            yes = mb.message_box(
                "This computer was paired with the RHOBEAR account whose pairing name is:\n\n        %s\n\n"
                "Does YOUR pairing page show that same pairing name? If it does not, someone else approved this "
                "code: choose No.\n\nAgents signed in to that account will be able to ASK to control this "
                "computer; you still approve each agent here, once. Choose No to undo the pairing."
                % (done["account"] or "(no name given)"),
                config.DISPLAY_NAME + ": confirm pairing", mb.MB_YESNO | mb.MB_ICONQUESTION | mb.MB_DEFBUTTON2)
            if yes != mb.IDYES:
                relay.unpair(relay_url, done["device_token"])
                return
            try:
                config.save_device(done["device_id"], relay.machine_name(), done["account"], done["device_token"],
                                   relay_url)
            except OSError as error:
                config.revoke_device(done["device_token"])     # never dialled with, whatever happens next
                if relay.unpair(relay_url, done["device_token"]):
                    undone = "so it was undone."
                elif config.queue_unpair(done["device_token"], relay_url):
                    threading.Thread(target=self.finish_unpair, daemon=True).start()
                    undone = ("and the relay could not be reached to undo it. It will be told as soon as it can be; "
                              "this computer will not connect meanwhile.")
                else:
                    undone = ("and the relay could not be reached to undo it. Remove this computer at %s/pair "
                              "(it will not connect meanwhile)." % relay_url)
                mb.message_box("The pairing could not be saved on this computer (%s), %s" % (error, undone),
                               flags=mb.MB_OK | mb.MB_ICONWARNING)
                return
            self.log.write("paired", account=done["account"])
            self.relay.reconnect()
        finally:
            self._pair_code = None
            self._pairing.release()

    def unpair(self) -> None:
        mb = self.ui_win
        if not self._pairing.acquire(blocking=False):
            mb.message_box("A pairing is under way. Finish or cancel it, then unpair.", flags=mb.MB_OK | mb.MB_ICONWARNING)
            return
        try:
            device = config.load_device()
            if not device:
                return
            if mb.message_box("Unpair this computer from %s? Remote agents will no longer reach it."
                              % (device["account"] or "its RHOBEAR account"),
                              flags=mb.MB_YESNO | mb.MB_ICONQUESTION) != mb.IDYES:
                return
            # Local first, all of it before the network is asked for anything: every session ends, the connection
            # is dropped with whatever it had queued, and the token is recorded on disk as revoked, so it is never
            # used to dial again, in this run or after a restart, and queued apart from the pairing for the relay,
            # which may be out of reach now (a new pairing cannot drop that). Then the relay is told.
            self.gate.stop("unpaired")
            self.relay.forget()
            marked = config.revoke_device(device["token"])
            url = device["relay_url"] or self.settings["relay_url"]
            queued = config.queue_unpair(device["token"], url)
            told = relay.unpair(url, device["token"])
            if told:
                config.unpair_done(device["token"])
            # device.json goes once the relay knows or the queue holds the token. A revoked token whose queue entry
            # could not be written stays in device.json, the one other place it can be found to tell the relay.
            cleared = config.clear_device(device["token"]) if told or queued or not marked else False
            self.log.write("unpaired", revoked=marked, relay_told=told, token_deleted=cleared)
            if queued and not told:
                threading.Thread(target=self.finish_unpair, daemon=True).start()
            if not marked and not cleared:      # the one case where the token could still be used after a restart
                mb.message_box(
                    "This computer is disconnected and will not reconnect while DriveRho stays open, but the "
                    "pairing could not be removed from disk:\n\n    %s\n\n%s\n\n"
                    "Delete that file yourself, or it may be used again the next time the program starts."
                    % (config.path("device.json"),
                       "The relay has been told to forget this computer." if told else
                       "The relay could not be reached either, so it still knows this computer. Remove it at %s/pair."
                       % url),
                    flags=mb.MB_OK | mb.MB_ICONWARNING)
            elif not told:
                if not queued:
                    threading.Thread(target=self.finish_unpair, daemon=True).start()
                self.ui.notify(config.DISPLAY_NAME, "Unpaired. The relay could not be reached; it will be told as soon "
                                                "as it can be. This computer will not reconnect.")
        finally:
            self._pairing.release()

    def finish_unpair(self, retry: bool = True) -> None:
        """Unpaired tokens the relay has not confirmed (it was out of reach): tell it, then delete them. With
        `retry`, keep trying every minute while the program runs. They are never used to dial meanwhile. Without it
        (pairing's pass) it tries once and never waits: whatever is left goes to a background worker."""
        while True:
            if not self._finishing.acquire(blocking=False):
                return            # the running worker looks at the queue again before it lets go (below)
            try:
                while not self._quitting.is_set():
                    pending = config.pending_unpairs()
                    for entry in pending:
                        if relay.unpair(entry["relay_url"] or self.settings["relay_url"], entry["token"]):
                            config.unpair_done(entry["token"])
                            deleted = config.clear_device(entry["token"])
                            self.log.write("unpaired", relay_told=True, token_deleted=deleted)
                    if not retry or not config.pending_unpairs():
                        break
                    self._quitting.wait(self.UNPAIR_RETRY_S)
            finally:
                self._finishing.release()
            # An unpairing queued while this worker was finishing found the lock taken and left it to this worker:
            # look once more after letting go, so no queued unpairing is left without a worker. A one-shot pass hands
            # what is left to a background worker (a retrier that found the lock taken returned) and returns at once.
            if self._quitting.is_set() or not config.pending_unpairs():
                return
            if not retry:
                threading.Thread(target=self.finish_unpair, name="finish-unpair", daemon=True).start()
                return

    def owner_only(self, change) -> OwnerOnly:
        """A menu item that widens what agents may do runs only by the owner's own hand (OwnerOnly)."""
        def refused(why: str) -> None:
            self.log.write("setting_refused", reason=why)
            self.ui.notify(config.DISPLAY_NAME, "Settings change only by your own hand: this one was chosen while an "
                                            "agent's input was in play. Close the menu and try again yourself.")
        return OwnerOnly(change, self.computer.owner_may_change_settings, refused)

    def edit_notes(self) -> None:
        """Open the owner's notes for agents in Notepad, starting the file when there is none."""
        file = config.path("owner-notes.md")
        try:
            if not os.path.exists(file):
                config.start_owner_notes()
            subprocess.Popen(["notepad.exe", file])  # noqa: S603, S607
        except OSError as error:
            self.ui.notify(config.DISPLAY_NAME, "Could not open the notes for agents (%s): %s" % (file, error))

    def toggle(self, key: str) -> None:
        problem = key == "start_with_system" and not self.settings[key] and alias_problem()
        if problem:
            self.ui.notify(config.DISPLAY_NAME, problem)
            return
        self.settings = config.save_setting(key, not self.settings[key])
        self.gate.settings_changed(self.settings)
        self.log.write("setting", key=key, value=self.settings[key])
        if key == "start_with_system":
            set_autostart(self.settings[key])

    def show_setup(self) -> None:
        self.ui_win.message_box(setup_message(self.settings, config.path("local.token")),
                                config.DISPLAY_NAME + " %s: connect an agent" % __version__)

    # ---- tray menu --------------------------------------------------------------------------------------------
    def menu(self):
        device = config.load_device()
        sessions = self.gate.active_sessions()
        items = [("DriveRho %s" % __version__, None, False)]
        if self._pair_code:
            items.append(("Pairing code: %s (waiting for the browser)" % self._pair_code, None, False))
        elif device:
            items.append(("Paired with %s (%s)" % (device["account"] or "your account", self.relay.state), None, False))
        else:
            items.append(("Not paired: only agents on this computer can connect", None, False))
        for agent in sessions[:5]:
            items.append(("In use by %s" % agent_label(agent), None, False))
        if self.gate.paused():
            items.append(("Agents are paused: Resume agents", self.owner_only(self.gate.resume), False))
        else:
            items.append(("Stop all agents now (Esc)", self.stop, False))
        items.append((None, None, False))
        if device:
            items.append(("Unpair this computer…", self.unpair, False))
            items.append(("Let remote agents in without asking, for 1 hour",
                          self.owner_only(lambda: self.gate.allow_unattended(0 if self.gate.unattended() else 3600)),
                          self.gate.unattended()))
        else:
            items.append(("Pair this computer…", self.pair, False))
        remembered = self.remembered.agents()
        for agent in remembered[:8]:
            items.append(("Forget %s (asks again next time)" % agent["label"],
                          lambda key=agent["id"]: self.forget(key), False))
        if remembered:
            items.append(("Forget all agents you allowed", lambda: self.forget(None), False))
        items.append((None, None, False))
        items.append(("What agents may do as you (only you can change these):", None, False))
        for key, label in (("agent_pair_and_connect", "Pair and connect for me (this tray, pairing)"),
                           ("agent_accept_prompts", "Accept prompts and consent boxes as me (never ask)"),
                           ("agent_sign_in", "Sign in for me (type into password fields)")):
            items.append(("    " + label, self.owner_only(lambda key=key: self.toggle(key)), self.settings[key]))
        items.append(("Trust agents on this computer without asking (even ones you forgot)",
                      self.owner_only(lambda: self.toggle("trust_local")),
                      self.settings["trust_local"]))
        items.append((None, None, False))
        items.append(("How to connect an agent…", self.show_setup, False))
        items.append(("Notes for agents (which browser profile holds which account)…",
                      self.owner_only(self.edit_notes), False))
        items.append(("Open the action log", lambda: os.startfile(self.log.folder), False))  # noqa: S606
        items.append(("Start with Windows", self.owner_only(lambda: self.toggle("start_with_system")),
                      self.settings["start_with_system"]))
        items.append((None, None, False))
        items.append(("Quit", self.quit, False))
        return items

    def status(self) -> dict:
        device = config.load_device()
        return {"version": __version__, "paired": bool(device), "account": device["account"] if device else None,
                "relay": self.relay.state, "sessions": [agent_label(a) for a in self.gate.active_sessions()]}

    # ---- run --------------------------------------------------------------------------------------------------
    def quit(self) -> None:
        self._quitting.set()
        self.gate.stop("quit")
        self.relay.stop()
        self.ui.quit()

    def run(self) -> int:
        import uvicorn
        port = self.settings["local_port"]
        uv = uvicorn.Server(uvicorn.Config(server.local_app(self.computer, self.token, port, self.status,
                                                            whois=self._whois),
                                           host="127.0.0.1", port=port, log_level="warning", access_log=False,
                                           log_config=None))
        threading.Thread(target=uv.run, name="local-mcp", daemon=True).start()
        self.relay.start()
        threading.Thread(target=self.finish_unpair, name="finish-unpair", daemon=True).start()
        self.log.write("started", version=__version__)
        threading.Thread(target=tell_autostart_notice, args=(self.ui, self.settings), name="autostart-notice",
                         daemon=True).start()
        self.ui.run()   # blocks until Quit
        uv.should_exit = True
        self.backend.release()
        self.log.write("exited")
        return 0
