"""The Microsoft Store package (MSIX): what its manifest promises, and how the program starts itself when installed
from the Store (Windows runs a Store install from a folder whose path changes with every update)."""
import os
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "packaging"))

import build_msix  # noqa: E402
import pytest  # noqa: E402

from rhobear_computer import __version__, app  # noqa: E402

IDENTITY = {"name": "RHOBEAR.RHOBEARComputer", "publisher": "CN=0D94C5DB-CE05-4391-8C9B-FCBDA0FB4DF5",
            "publisher_display_name": "RHOBEAR"}
NS = {"m": "http://schemas.microsoft.com/appx/manifest/foundation/windows10",
      "uap": "http://schemas.microsoft.com/appx/manifest/uap/windows10",
      "uap3": "http://schemas.microsoft.com/appx/manifest/uap/windows10/3",
      "uap5": "http://schemas.microsoft.com/appx/manifest/uap/windows10/5",
      "rescap": "http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities",
      "desktop6": "http://schemas.microsoft.com/appx/manifest/desktop/windows10/6"}


def manifest():
    return ET.fromstring(build_msix.manifest(**IDENTITY))


def test_identity_values_are_escaped_into_the_xml():
    root = ET.fromstring(build_msix.manifest(name="A.B", publisher='CN="X & Y"', publisher_display_name="A & B <c>"))
    assert root.find("m:Identity", NS).get("Publisher") == 'CN="X & Y"'
    assert root.findtext("m:Properties/m:PublisherDisplayName", namespaces=NS) == "A & B <c>"


def test_the_identity_is_the_one_partner_center_reserved():
    identity = manifest().find("m:Identity", NS)
    assert identity.get("Name") == IDENTITY["name"]
    assert identity.get("Publisher") == IDENTITY["publisher"]
    assert identity.get("ProcessorArchitecture") == "x64"
    assert manifest().findtext("m:Properties/m:PublisherDisplayName", namespaces=NS) == "RHOBEAR"


def test_the_package_version_is_the_program_version_with_a_zero_fourth_part():
    # The Store reserves the fourth part for itself: it must be 0.
    assert manifest().find("m:Identity", NS).get("Version") == __version__ + ".0"
    assert build_msix.package_version("0.1.0") == "0.1.0.0"


def test_a_pre_release_version_is_refused_not_folded_into_the_final_one():
    # Release candidates are tags (v0.1.0-rc.N) on the plain version; a suffixed version would collide in the Store.
    with pytest.raises(ValueError):
        build_msix.package_version("0.1.0-rc.1")


def test_agents_can_start_it_by_name():
    # `rhobear-computer mcp` must work for a harness on the same computer, as with the zip.
    aliases = manifest().findall(".//uap5:ExecutionAlias", NS)
    assert [a.get("Alias") for a in aliases] == ["rhobear-computer.exe"]


def test_it_runs_as_a_full_desktop_program_that_writes_where_the_zip_build_writes():
    caps = {c.get("Name") for c in manifest().findall("m:Capabilities/rescap:Capability", NS)}
    assert caps == {"runFullTrust", "unvirtualizedResources"}
    # Settings, the local token, owner notes and "Start with Windows" live in the real places other programs read.
    props = manifest().find("m:Properties", NS)
    assert props.findtext("desktop6:FileSystemWriteVirtualization", namespaces=NS) == "disabled"
    assert props.findtext("desktop6:RegistryWriteVirtualization", namespaces=NS) == "disabled"


def test_the_app_entry_is_the_windowed_exe():
    application = manifest().find("m:Applications/m:Application", NS)
    assert application.get("Executable") == "rhobear-computer.exe"
    assert application.get("EntryPoint") == "Windows.FullTrustApplication"
    assert application.find("uap:VisualElements", NS).get("DisplayName") == "RHOBEAR Computer"


def test_every_logo_the_manifest_names_is_made(tmp_path):
    Image = pytest.importorskip("PIL.Image")   # Pillow is a Windows-only dependency, as in test_glow.py
    build_msix.write_assets(str(tmp_path))
    root = manifest()
    named = {root.findtext("m:Properties/m:Logo", namespaces=NS)}
    visual = root.find(".//uap:VisualElements", NS)
    named |= {visual.get("Square150x150Logo"), visual.get("Square44x44Logo")}
    for rel in named:
        with Image.open(os.path.join(tmp_path, rel)) as img:
            assert img.format == "PNG" and img.size == (build_msix.LOGOS[rel],) * 2, rel


def test_a_store_install_starts_at_sign_in_through_its_alias(monkeypatch):
    monkeypatch.setattr(app, "packaged", lambda: True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\x\AppData\Local")
    command = app.launch_command()
    # Never the install folder, which changes with every Store update.
    assert command == '"%s" run' % os.path.join(r"C:\Users\x\AppData\Local", "Microsoft", "WindowsApps",
                                                "rhobear-computer.exe")


def test_a_zip_install_still_starts_from_its_own_exe(monkeypatch):
    monkeypatch.setattr(app, "packaged", lambda: False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert app.launch_command() == '"%s" run' % sys.executable


@pytest.mark.skipif("WindowsApps" in sys.executable, reason="Microsoft Store Python runs with a package identity")
def test_this_test_process_is_not_a_store_install():
    assert app.packaged() is False


def test_only_windows_saying_the_name_needs_a_buffer_means_a_store_install():
    assert app.is_package_answer(122) is True          # ERROR_INSUFFICIENT_BUFFER: there is a package name
    assert app.is_package_answer(15700) is False       # APPMODEL_ERROR_NO_PACKAGE
    assert app.is_package_answer(87) is False          # any other error: treat as the zip install


def test_without_localappdata_a_store_install_starts_from_its_own_exe(monkeypatch):
    monkeypatch.setattr(app, "packaged", lambda: True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert app.launch_command() == '"%s" run' % sys.executable


def store_install(monkeypatch, tmp_path, alias_on):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(app, "packaged", lambda: True)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    if alias_on:
        alias = tmp_path / "Microsoft" / "WindowsApps" / "rhobear-computer.exe"
        alias.parent.mkdir(parents=True)
        alias.write_bytes(b"")


def test_setup_tells_agents_the_alias_on_a_store_install_and_the_exe_otherwise(monkeypatch, tmp_path):
    store_install(monkeypatch, tmp_path, alias_on=True)
    assert app.setup_command() == "rhobear-computer.exe"
    monkeypatch.setattr(app, "packaged", lambda: False)
    assert app.setup_command() == sys.executable


def test_setup_never_hands_agents_an_alias_that_is_turned_off(monkeypatch, tmp_path):
    store_install(monkeypatch, tmp_path, alias_on=False)
    assert app.setup_command() == sys.executable
    assert "App execution aliases" in app.alias_problem()


def test_start_with_windows_needs_the_alias_turned_on(monkeypatch, tmp_path):
    store_install(monkeypatch, tmp_path, alias_on=False)
    assert "App execution aliases" in app.alias_problem()
    monkeypatch.setattr(app, "packaged", lambda: False)
    assert app.alias_problem() is None


def test_without_localappdata_the_problem_says_so(monkeypatch):
    monkeypatch.setattr(app, "packaged", lambda: True)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert "LOCALAPPDATA" in app.alias_problem()


class Owner:
    """The parts of App that toggle() uses."""
    def __init__(self, on):
        self.settings = {"start_with_system": on}
        self.notes, self.saved, self.autostart = [], [], []
        self.ui = type("UI", (), {"notify": lambda _s, title, text: self.notes.append(text)})()
        self.gate = type("Gate", (), {"settings_changed": lambda _s, settings: None})()
        self.log = type("Log", (), {"write": lambda _s, *a, **k: None})()


def toggle(monkeypatch, owner):
    def save(key, value):
        owner.saved.append((key, value))
        return {**owner.settings, key: value}
    monkeypatch.setattr(app.config, "save_setting", save)
    monkeypatch.setattr(app, "set_autostart", owner.autostart.append)
    app.App.toggle(owner, "start_with_system")


def test_turning_on_start_with_windows_without_the_alias_saves_nothing_and_says_why(monkeypatch, tmp_path):
    store_install(monkeypatch, tmp_path, alias_on=False)
    owner = Owner(on=False)
    toggle(monkeypatch, owner)
    assert owner.saved == [] and owner.autostart == []
    assert "App execution aliases" in owner.notes[0]


def test_turning_on_start_with_windows_with_the_alias_saves_it(monkeypatch, tmp_path):
    store_install(monkeypatch, tmp_path, alias_on=True)
    owner = Owner(on=False)
    toggle(monkeypatch, owner)
    assert owner.saved == [("start_with_system", True)] and owner.autostart == [True] and owner.notes == []


def test_turning_off_start_with_windows_always_works(monkeypatch, tmp_path):
    store_install(monkeypatch, tmp_path, alias_on=False)
    owner = Owner(on=True)
    toggle(monkeypatch, owner)
    assert owner.saved == [("start_with_system", False)] and owner.autostart == [False]


SETTINGS = {"local_port": 47365, "relay_url": "https://computer.rhobear.ai", "start_with_system": True}


def test_setup_text_says_how_to_turn_the_alias_on_only_when_it_is_off(monkeypatch, tmp_path):
    store_install(monkeypatch, tmp_path, alias_on=False)
    off = app.setup_message(SETTINGS, "token")
    assert '"%s" mcp' % sys.executable in off and "App execution aliases" in off
    monkeypatch.setattr(app, "packaged", lambda: False)
    plain = app.setup_message(SETTINGS, "token")
    assert '"%s" mcp' % sys.executable in plain and "App execution aliases" not in plain


def test_setup_text_on_a_store_install_with_the_alias_on(monkeypatch, tmp_path):
    store_install(monkeypatch, tmp_path, alias_on=True)
    text = app.setup_message(SETTINGS, "token")
    assert '"rhobear-computer.exe" mcp' in text and "App execution aliases" not in text


def test_at_start_the_owner_hears_when_start_with_windows_lost_its_alias(monkeypatch, tmp_path):
    store_install(monkeypatch, tmp_path, alias_on=False)
    assert "App execution aliases" in app.autostart_notice(SETTINGS)
    assert not app.autostart_notice({**SETTINGS, "start_with_system": False})
    monkeypatch.setattr(app, "packaged", lambda: False)
    assert not app.autostart_notice(SETTINGS)


class Tray:
    def __init__(self, ready):
        self.ready, self.notes = ready, []

    def wait_ready(self):
        return self.ready

    def notify(self, title, text):
        self.notes.append((title, text))


def test_the_startup_notice_reaches_the_tray(monkeypatch, tmp_path):
    store_install(monkeypatch, tmp_path, alias_on=False)
    tray = Tray(ready=True)
    assert app.tell_autostart_notice(tray, SETTINGS) is True
    assert tray.notes and "Start with Windows will not work" in tray.notes[0][1]


def test_no_startup_notice_when_there_is_nothing_to_say_or_no_tray(monkeypatch, tmp_path):
    store_install(monkeypatch, tmp_path, alias_on=True)
    tray = Tray(ready=True)
    assert app.tell_autostart_notice(tray, SETTINGS) is False and tray.notes == []
    store_install(monkeypatch, tmp_path / "off", alias_on=False)
    silent = Tray(ready=False)      # the tray never came up: nothing to show it in
    assert app.tell_autostart_notice(silent, SETTINGS) is False and silent.notes == []


def test_the_newest_numbered_sdk_wins_and_a_preview_never_breaks_the_build():
    kit = r"C:\Program Files (x86)\Windows Kits\10\bin\%s\x64\makeappx.exe"
    paths = [kit % v for v in ("10.0.22621.0", "10.0.26100.1-preview", "10.0.26100.0", "10.0.19041.0")]
    assert sorted(paths, key=build_msix.sdk_version)[-1] == kit % "10.0.26100.0"
