"""Build the Windows release: dist/release/rhobear-computer-<version>-windows-x64[-unsigned].zip plus its SHA-256.

One folder, one windowed exe (no console window ever opens): the same exe is the tray app (`run`) and the stdio MCP
server a harness launches (`mcp`).

    python packaging/build_windows.py            build the folder, then zip it (an unsigned build)
    python packaging/build_windows.py build      only build dist/rhobear-computer (the release workflow signs it next)
    python packaging/build_windows.py package    only zip what is in dist/rhobear-computer

The zip is named "-unsigned" unless Windows itself says the exe carries a valid signature, so a file's name never
claims more than the file.
"""
import hashlib
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from rhobear_computer import __version__  # noqa: E402
from rhobear_computer.ui_win import make_icon  # noqa: E402


NEVER_SHIPPED = {"mouseinfo", "pymsgbox", "pyscreeze", "pygetwindow", "pyrect", "pyperclip", "pytweening", "numpy"}


def bundled_licenses(app: str) -> str:
    """The licence of every Python package inside the built folder, read from the packages themselves."""
    import importlib.metadata as md
    internal = os.path.join(app, "_internal")
    present = {n.lower().split(".")[0].replace("-", "_") for n in os.listdir(internal)}
    # Pure-Python packages live inside the PYZ archive: ask PyInstaller's own table of contents.
    toc = os.path.join("build", "rhobear-computer", "PYZ-00.toc")
    if os.path.exists(toc):
        for line in open(toc, encoding="utf-8", errors="replace"):
            if line.strip().startswith("('"):
                present.add(line.strip()[2:].split("'")[0].split(".")[0].lower())
    out = ["Third-party Python packages bundled in this build of RHOBEAR Computer.\n"
           "The Python runtime itself is under the PSF License (https://docs.python.org/3/license.html).\n"]
    for dist in sorted(md.distributions(), key=lambda d: (d.metadata["Name"] or "").lower()):
        name = dist.metadata["Name"] or ""
        tops = {t.lower() for t in (dist.read_text("top_level.txt") or name.replace("-", "_")).split()}
        tops.add(name.lower().replace("-", "_"))
        if not (tops & present) or tops & NEVER_SHIPPED or name.lower() in ("rhobear-computer", "pyinstaller", "pip", "setuptools"):
            continue
        licence = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ", ".join(
            c.split("::")[-1].strip() for c in dist.metadata.get_all("Classifier") or [] if c.startswith("License"))
        out.append("=" * 100 + "\n%s %s\nLicence: %s\n" % (name, dist.version, (licence or "see below").strip()[:200]))
        for file in dist.files or []:
            if file.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE")):
                try:
                    out.append(open(file.locate(), encoding="utf-8", errors="replace").read())
                except OSError:
                    pass
    return "\n".join(out)


def signed(exe: str) -> bool:
    """True when Windows accepts the exe's Authenticode signature (asked of Windows, never assumed)."""
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "(Get-AuthenticodeSignature -LiteralPath '%s').Status" % exe.replace("'", "''")],
                         capture_output=True, text=True).stdout.strip()
    return out == "Valid"


def build() -> None:
    for folder in ("build", "dist"):
        shutil.rmtree(folder, ignore_errors=True)
    os.makedirs("build", exist_ok=True)
    make_icon(os.path.join("build", "app.ico"), active=False)
    subprocess.check_call([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onedir",
        "--name", "rhobear-computer", "--icon", os.path.join("build", "app.ico"),
        # The MCP SDK reads its own version from its metadata. (Not --collect-submodules: mcp.cli needs typer, which
        # this program does not use; PyInstaller follows the imports it does use.)
        "--copy-metadata", "mcp",
        # pyautogui pulls these in only for features this program never uses (image search, message boxes).
        # MouseInfo is GPL-3.0, so it is never shipped; pyautogui runs without all of them.
        *[arg for name in ("mouseinfo", "pymsgbox", "pyscreeze", "pygetwindow", "pyrect", "pyperclip", "pytweening",
                           "numpy", "cv2", "tkinter", "pytest") for arg in ("--exclude-module", name)],
        os.path.join("packaging", "entry.py"),
    ])
    app = os.path.join("dist", "rhobear-computer")
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md", "README.md", "PRIVACY.md"):
        shutil.copy(name, app)
    with open(os.path.join(app, "THIRD_PARTY_LICENSES.txt"), "w", encoding="utf-8") as f:
        f.write(bundled_licenses(app))


def package() -> None:
    app = os.path.join("dist", "rhobear-computer")
    is_signed = signed(os.path.join(app, "rhobear-computer.exe"))
    shutil.rmtree(os.path.join("dist", "release"), ignore_errors=True)
    os.makedirs(os.path.join("dist", "release"))
    out = os.path.join("dist", "release", "rhobear-computer-%s-windows-x64%s.zip"
                       % (__version__, "" if is_signed else "-unsigned"))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for folder, _dirs, files in os.walk(app):
            for name in sorted(files):
                full = os.path.join(folder, name)
                z.write(full, os.path.join("rhobear-computer", os.path.relpath(full, app)))
    digest = hashlib.sha256(open(out, "rb").read()).hexdigest()
    with open(out + ".sha256", "w", encoding="ascii") as f:
        f.write("%s  %s\n" % (digest, os.path.basename(out)))
    print("built %s (%.1f MB, %s) sha256 %s" % (out, os.path.getsize(out) / 1e6,
                                                 "SIGNED" if is_signed else "UNSIGNED", digest))


def main() -> int:
    os.chdir(ROOT)
    step = sys.argv[1] if len(sys.argv) > 1 else "all"
    if step not in ("all", "build", "package"):
        print(__doc__)
        return 2
    if step in ("all", "build"):
        build()
    if step in ("all", "package"):
        package()
    return 0


if __name__ == "__main__":
    sys.exit(main())
