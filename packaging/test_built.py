"""Checks on the BUILT program (dist/rhobear-computer/rhobear-computer.exe), the way a customer's machine runs it:
the tray app starts, stays small, serves its local door, and the stdio door a harness launches works end to end."""
import json
import os
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = os.path.join(ROOT, "dist", "rhobear-computer", "rhobear-computer.exe")
pytestmark = pytest.mark.skipif(sys.platform != "win32" or not os.path.exists(EXE), reason="needs the Windows build")


@pytest.fixture
def env(tmp_path):
    e = dict(os.environ, RHOBEAR_COMPUTER_HOME=str(tmp_path / "home"))
    os.makedirs(e["RHOBEAR_COMPUTER_HOME"])
    with open(os.path.join(e["RHOBEAR_COMPUTER_HOME"], "settings.json"), "w") as f:
        json.dump({"local_port": 47399, "trust_local": True}, f)
    yield e
    subprocess.run(["taskkill", "/F", "/IM", "rhobear-computer.exe"], capture_output=True)


def working_set_mb(pid: int) -> float:
    out = subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-Process -Id %d).WorkingSet64" % pid],
                         capture_output=True, text=True).stdout.strip()
    return int(out) / 1e6


def rpc(proc, message):
    proc.stdin.write((json.dumps(message) + "\n").encode())
    proc.stdin.flush()
    if "id" not in message:
        return None
    while True:
        line = proc.stdout.readline()
        assert line, "the stdio server closed its output"
        answer = json.loads(line)
        if answer.get("id") == message["id"]:
            return answer


def test_the_built_program_serves_a_harness_over_stdio_and_stays_small(env):
    proc = subprocess.Popen([EXE, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
    try:
        init = rpc(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "build-test", "version": "1"}}})
        assert init["result"]["serverInfo"]["name"] == "rhobear-computer"
        rpc(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools = rpc(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
        assert [t["name"] for t in tools] == ["computer"]
        # The first call starts the tray app by itself, then takes a real screenshot through it.
        shot = rpc(proc, {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                          "params": {"name": "computer", "arguments": {"action": "screenshot", "maxdim": 640}}})
        content = shot["result"]["content"]
        assert [c["type"] for c in content] == ["text", "image"], content
        assert content[1]["mimeType"] == "image/png" and len(content[1]["data"]) > 1000
        # Real input through the frozen program: a glide and a harmless key.
        for i, args in enumerate(({"action": "move", "x": 50, "y": 50, "fast": True}, {"action": "key", "key": "shift"})):
            done = rpc(proc, {"jsonrpc": "2.0", "id": 10 + i, "method": "tools/call",
                              "params": {"name": "computer", "arguments": args}})
            assert not done["result"].get("isError"), done
        notices = open(os.path.join(os.path.dirname(EXE), "THIRD_PARTY_LICENSES.txt"), encoding="utf-8").read()
        assert "PyAutoGUI" in notices and "mcp" in notices and "MouseInfo" not in notices
        assert not [n for n in os.listdir(os.path.join(os.path.dirname(EXE), "_internal")) if "mouseinfo" in n.lower()]
        listed = subprocess.run(["tasklist", "/FI", "IMAGENAME eq rhobear-computer.exe", "/FO", "CSV", "/NH"],
                                capture_output=True, text=True).stdout
        pids = [int(row.split('","')[1]) for row in listed.strip().splitlines() if row.startswith('"rhobear-computer.exe"')]
        tray = [p for p in pids if p != proc.pid]
        assert tray, listed
        # The log on this machine has the consent (standing permission from the test's settings) and the action.
        logs = os.path.join(env["RHOBEAR_COMPUTER_HOME"], "logs")
        text = "".join(open(os.path.join(logs, n), encoding="utf-8").read() for n in os.listdir(logs))
        assert '"event": "consent"' in text and '"action": "screenshot"' in text and '"client": "build-test"' in text
        time.sleep(25)   # past the indicator hold: back to idle
        sizes = {p: working_set_mb(p) for p in tray}
        print("idle working set MB:", sizes)
        assert max(sizes.values()) < 150
    finally:
        proc.kill()


def test_the_store_package_holds_the_program_and_its_manifest():
    import zipfile
    from rhobear_computer import __version__
    package = os.path.join(ROOT, "dist", "release", "rhobear-computer-%s-x64.msix" % __version__)
    assert os.path.exists(package), "packaging/build_msix.py made no %s" % os.path.basename(package)
    names = set(zipfile.ZipFile(package).namelist())
    assert {"AppxManifest.xml", "AppxBlockMap.xml", "rhobear-computer.exe"} <= names
    assert "AppxSignature.p7x" not in names, "the Store signs the package; it must reach Partner Center unsigned"
