"""rhobear-computer: the command line.

  rhobear-computer            start the app (tray icon); the same as `run`
  rhobear-computer mcp        an MCP server over stdio for a local harness (starts the app when it is not running)
  rhobear-computer status     is the app running, is this computer paired, who is in control
  rhobear-computer token      print the bearer token for http://127.0.0.1:<port>/mcp
  rhobear-computer --version
"""
import os
import subprocess
import sys
import time

from . import __version__, config


def _console() -> None:
    """A windowed build has no console of its own: borrow the one it was started from, so `status` can print."""
    if sys.platform != "win32" or (sys.stdout is not None and sys.stderr is not None):
        return
    import ctypes
    if ctypes.windll.kernel32.AttachConsole(-1):
        sys.stdout = open("CONOUT$", "w", encoding="utf-8")  # noqa: SIM115
        sys.stderr = sys.stdout
    else:
        sys.stdout = sys.stderr = open(os.devnull, "w")  # noqa: SIM115


def _stdio() -> None:
    """A windowed build started by a harness has pipes but no sys.stdin/sys.stdout objects: make them."""
    if sys.platform != "win32":
        return
    import ctypes
    import msvcrt
    kernel32 = ctypes.windll.kernel32
    kernel32.GetStdHandle.restype = ctypes.c_void_p
    for name, std, flags, mode in (("stdin", -10, os.O_RDONLY, "r"), ("stdout", -11, 0, "w")):
        if getattr(sys, name) is None:
            handle = kernel32.GetStdHandle(std)
            if handle and handle != ctypes.c_void_p(-1).value:
                fd = msvcrt.open_osfhandle(handle, flags)
                setattr(sys, name, open(fd, mode, encoding="utf-8", newline=""))  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")  # noqa: SIM115


def start_app_detached() -> None:
    """Start the tray app as its own process and wait until its local door answers."""
    from . import server
    if getattr(sys, "frozen", False):
        command = [sys.executable, "run"]
    else:
        exe = sys.executable
        windowless = exe.replace("python.exe", "pythonw.exe")
        command = [windowless if os.path.exists(windowless) else exe, "-m", "rhobear_computer", "run"]
    flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=flags, close_fds=True)
    settings, token = config.load_settings(), config.local_token()
    for _ in range(60):
        time.sleep(0.25)
        try:
            server.bridge_request(settings["local_port"], token, "/v1/status", timeout=2)
            return
        except Exception:
            continue


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else "run"

    if command == "mcp":
        _stdio()
        from . import server
        settings = config.load_settings()
        server.stdio_server(settings["local_port"], config.local_token(), start_app_detached).run()
        return 0

    if command == "run":
        if sys.platform != "win32":
            _console()
            print("RHOBEAR Computer runs on Windows today. macOS and Linux are planned: see docs/PLATFORMS.md.")
            return 2
        from . import ui_win
        if not ui_win.single_instance():
            return 0  # already running: one program owns the desktop
        from .app import App
        return App().run()

    _console()
    if command in ("--version", "-V", "version"):
        print("rhobear-computer %s" % __version__)
        return 0
    if command == "token":
        print(config.local_token())
        return 0
    if command == "status":
        from . import server
        settings = config.load_settings()
        try:
            status = server.bridge_request(settings["local_port"], config.local_token(), "/v1/status", timeout=3)
        except Exception:
            print("RHOBEAR Computer is not running.")
            return 1
        print("RHOBEAR Computer %s is running." % status.get("version"))
        print("Paired: %s" % ("yes, with %s (relay %s)" % (status.get("account") or "your account", status.get("relay"))
                              if status.get("paired") else "no"))
        print("In control now: %s" % (", ".join(status.get("sessions") or []) or "nobody"))
        return 0
    print(__doc__.strip())
    return 0 if command in ("help", "--help", "-h") else 2


if __name__ == "__main__":
    sys.exit(main())
