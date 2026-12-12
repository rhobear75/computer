"""Build the Microsoft Store package: dist/release/rhobear-computer-<version>-x64.msix, from dist/rhobear-computer.

    python packaging/build_windows.py build     first (the same folder the zip is made from)
    python packaging/build_msix.py              then this (Windows, with the Windows SDK's makeappx.exe)

The package is not signed here: the Store signs what it publishes. The identity is the one Partner Center reserved
for the product (Product management > Product identity); MSIX_IDENTITY_NAME, MSIX_PUBLISHER and
MSIX_PUBLISHER_DISPLAY_NAME override it.

Two things differ from the zip, and the manifest handles both:
- A Store install lives in a folder whose name changes with every update, so agents start it by its alias,
  `rhobear-computer.exe`, which Windows puts on the PATH.
- Windows normally keeps a packaged program's writes to AppData and the registry private to the package. This
  program's settings, local token and owner notes are read by other programs, and "Start with Windows" is a registry
  value, so those writes go to the real places (unvirtualizedResources).
"""
import glob
import os
import shutil
import subprocess
import sys
from xml.sax.saxutils import escape, quoteattr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from rhobear_computer import __version__  # noqa: E402
from rhobear_computer.icon import tile  # noqa: E402

IDENTITY_NAME = "RHOBEAR.RHOBEARComputer"
PUBLISHER = "CN=0D94C5DB-CE05-4391-8C9B-FCBDA0FB4DF5"
PUBLISHER_DISPLAY_NAME = "RHOBEAR"
DESCRIPTION = "Let any AI agent use your computer, with you in charge: a free, open-source computer-use MCP server."
LOGOS = {"Assets/StoreLogo.png": 50, "Assets/Square150x150Logo.png": 150, "Assets/Square44x44Logo.png": 44}


def package_version(version: str) -> str:
    """X.Y.Z -> X.Y.Z.0: the Store keeps the fourth part for itself. Release candidates are tags on the plain version
    (docs/RELEASING.md), so a suffixed version is refused rather than folded into the final one's Store version."""
    parts = version.split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise ValueError("the Store needs a plain X.Y.Z version, not %r" % version)
    return version + ".0"


def manifest(name: str, publisher: str, publisher_display_name: str) -> str:
    return """<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
         xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10"
         xmlns:uap5="http://schemas.microsoft.com/appx/manifest/uap/windows10/5"
         xmlns:desktop6="http://schemas.microsoft.com/appx/manifest/desktop/windows10/6"
         xmlns:rescap="http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities"
         IgnorableNamespaces="uap uap5 desktop6 rescap">
  <Identity Name={name} Publisher={publisher} Version="{version}" ProcessorArchitecture="x64"/>
  <Properties>
    <DisplayName>RHOBEAR Computer</DisplayName>
    <PublisherDisplayName>{publisher_display_name}</PublisherDisplayName>
    <Logo>Assets/StoreLogo.png</Logo>
    <desktop6:FileSystemWriteVirtualization>disabled</desktop6:FileSystemWriteVirtualization>
    <desktop6:RegistryWriteVirtualization>disabled</desktop6:RegistryWriteVirtualization>
  </Properties>
  <Dependencies>
    <TargetDeviceFamily Name="Windows.Desktop" MinVersion="10.0.19041.0" MaxVersionTested="10.0.26100.0"/>
  </Dependencies>
  <Resources>
    <Resource Language="en-us"/>
  </Resources>
  <Applications>
    <Application Id="RHOBEARComputer" Executable="rhobear-computer.exe" EntryPoint="Windows.FullTrustApplication">
      <uap:VisualElements DisplayName="RHOBEAR Computer" Description="{description}" BackgroundColor="transparent"
                          Square150x150Logo="Assets/Square150x150Logo.png" Square44x44Logo="Assets/Square44x44Logo.png"/>
      <Extensions>
        <uap5:Extension Category="windows.appExecutionAlias" Executable="rhobear-computer.exe"
                        EntryPoint="Windows.FullTrustApplication">
          <uap5:AppExecutionAlias>
            <uap5:ExecutionAlias Alias="rhobear-computer.exe"/>
          </uap5:AppExecutionAlias>
        </uap5:Extension>
      </Extensions>
    </Application>
  </Applications>
  <Capabilities>
    <rescap:Capability Name="runFullTrust"/>
    <rescap:Capability Name="unvirtualizedResources"/>
  </Capabilities>
</Package>
""".format(name=quoteattr(name), publisher=quoteattr(publisher), publisher_display_name=escape(publisher_display_name),
           version=package_version(__version__), description=escape(DESCRIPTION, {"\"": "&quot;"}))


def write_assets(folder: str) -> None:
    for rel, size in LOGOS.items():
        path = os.path.join(folder, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tile(size).save(path, format="PNG")


def sdk_version(path: str) -> list:
    """The SDK version in a ...\\bin\\<version>\\x64\\makeappx.exe path, as numbers; a folder with anything else in its
    name (a preview) sorts below every numbered one."""
    try:
        return [int(x) for x in path.split("\\")[-3].split(".")]
    except ValueError:
        return [-1]


def makeappx() -> str:
    """The newest makeappx.exe of the installed Windows SDK."""
    found = sorted(glob.glob(r"C:\Program Files (x86)\Windows Kits\10\bin\10.*\x64\makeappx.exe"), key=sdk_version)
    if not found:
        raise SystemExit("makeappx.exe not found: install the Windows SDK")
    return found[-1]


def main() -> int:
    package_version(__version__)   # refuses anything but a plain X.Y.Z before any work
    os.chdir(ROOT)
    app = os.path.join("dist", "rhobear-computer")
    if not os.path.exists(os.path.join(app, "rhobear-computer.exe")):
        raise SystemExit("build first: python packaging/build_windows.py build")
    stage = os.path.join("build", "msix")
    shutil.rmtree(stage, ignore_errors=True)
    shutil.copytree(app, stage)
    write_assets(stage)
    with open(os.path.join(stage, "AppxManifest.xml"), "w", encoding="utf-8") as f:
        f.write(manifest(os.environ.get("MSIX_IDENTITY_NAME") or IDENTITY_NAME,
                         os.environ.get("MSIX_PUBLISHER") or PUBLISHER,
                         os.environ.get("MSIX_PUBLISHER_DISPLAY_NAME") or PUBLISHER_DISPLAY_NAME))
    os.makedirs(os.path.join("dist", "release"), exist_ok=True)
    out = os.path.join("dist", "release", "rhobear-computer-%s-x64.msix" % __version__)
    subprocess.check_call([makeappx(), "pack", "/d", stage, "/p", out, "/o"])
    print("built %s (%.1f MB, unsigned: the Store signs it)" % (out, os.path.getsize(out) / 1e6))
    return 0


if __name__ == "__main__":
    sys.exit(main())
