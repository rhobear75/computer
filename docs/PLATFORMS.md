# Platforms

| Platform | State |
|---|---|
| Windows 10 (2004+) and 11, x64 | Works: the release build |
| macOS | Not built yet: what it needs is below |
| Linux | Not built yet: what it needs is below |

Everything outside `screen_win.py`, `guard_win.py` and `ui_win.py` is already platform-neutral: the gate, the log,
both local doors, pairing and the relay client run and are tested on Linux. A new platform is three files that offer
the same functions as those three, plus the switch in `app.py`.

## What each platform file must provide

| Piece | Windows today | macOS | Linux |
|---|---|---|---|
| Screenshot | `mss` | `mss` works, after the **Screen Recording** permission (System Settings, Privacy & Security). Without it macOS returns only the wallpaper, silently: detect with `CGPreflightScreenCaptureAccess()` and ask with `CGRequestScreenCaptureAccess()` | X11: `mss` works. Wayland: no direct capture; use the `org.freedesktop.portal.ScreenCast` / `Screenshot` portal (the desktop asks the user each session) |
| Mouse and keys | `SendInput` (PyAutoGUI and our own Unicode typing) | Quartz events (`CGEventPost`); needs the **Accessibility** permission (`AXIsProcessTrustedWithOptions`). Unicode typing: `CGEventKeyboardSetUnicodeString` | X11: XTest (PyAutoGUI). Wayland: the `RemoteDesktop` portal or `/dev/uinput` (needs a udev rule); `ydotool` shows the approach |
| One window, even behind others | `PrintWindow` | `CGWindowListCreateImage` with the window id (same Screen Recording permission) | X11: `XCompositeNameWindowPixmap`. Wayland: not available without the portal |
| Stop on Esc | low-level keyboard hook, only while a session is open | `CGEventTap` (listen-only; needs **Input Monitoring**) | X11: `XGrabKey` on Escape. Wayland: the `GlobalShortcuts` portal (GNOME 48+, KDE) |
| "An agent is here" glow | per-pixel-alpha layered click-through topmost windows (edge per screen + halo) | borderless `NSWindow`, `ignoresMouseEvents`, level `screenSaver` | X11: override-redirect shaped window. Wayland: `wlr-layer-shell` (not on GNOME) |
| Teal cursor | `SetSystemCursor` | no supported way to replace the system cursor; draw the arrow in the glow window instead | X11: `XFixes` cursor on the root window. Wayland: not available; draw in the glow |
| Password fields | UI Automation `IsPassword` (plus the Win32 edit style) | Accessibility API: focused element with subrole `AXSecureTextField` | AT-SPI: focused accessible with role `PASSWORD_TEXT` |
| Our own windows | window under the point belongs to this process | `CGWindowListCopyWindowInfo` owner pid | X11: `_NET_WM_PID`. Wayland: not available; keep our windows out of reach by construction |
| Consent question, tray | `MessageBoxTimeoutW`, `Shell_NotifyIcon` | `NSAlert`, `NSStatusItem` | a small GTK dialog; `StatusNotifierItem` (AppIndicator) |
| Token at rest | DPAPI | Keychain | Secret Service (libsecret); file mode 0600 as the fallback |
| Start at sign-in | `HKCU\...\Run` | a LaunchAgent plist | an XDG autostart `.desktop` file |
| Signing | Authenticode | Developer ID + notarisation (required, or Gatekeeper blocks it) | none required |

## Size of the work

- **macOS** is a real port (permissions, Quartz, AppKit, notarisation): its own project, not a small follow-up.
- **Linux on X11** is small: PyAutoGUI, `mss` and Xlib already cover input and capture; the glow, tray and AT-SPI
  check are the work. **Wayland** depends on portals that differ per desktop; plan it per desktop.
- The safety rules do not change per platform. A platform that cannot do one of them (for example, tell whether the
  focused field is a password field) refuses the action instead of skipping the check: that is how `guard_win`
  already behaves when Windows cannot answer.
