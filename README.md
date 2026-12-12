# RHOBEAR Computer

**Let any AI agent use your computer, with you in charge.** A small program runs on your machine and gives agents
one tool, `computer`: look at the screen, move the mouse, type. Any agent that speaks
[MCP](https://modelcontextprotocol.io) can connect: Claude Code, Claude Desktop, Cursor, ChatGPT, Gemini, your own
harness. It works with whatever AI subscription you already have.

Free and open source (MIT). No account is needed for agents that run on the same computer.

- **You approve each agent once, on the computer itself.** A new agent gets nothing until you click Yes; after that
  it is remembered until you forget it from the tray.
- **You always see it.** A glowing edge around every screen, a teal cursor with a halo that carries the agent's
  name, and an "is using your computer · press Esc to stop" line are up whenever an agent is there.
- **Esc stops it.** Instantly, whatever it was doing.
- **It idles at nothing.** No screenshots, no keyboard hook and no traffic unless an agent you allowed is calling.

What it keeps and where it goes: [PRIVACY.md](PRIVACY.md). Screenshots are never saved.

Windows 10 and 11 today. macOS and Linux: see [docs/PLATFORMS.md](docs/PLATFORMS.md).

## RHOBEAR Computer Pro

This program is free and stays free: it gives your agents the `computer` tool over MCP, and that is all it does. It
has no chat window and no place to paste an API key.

[RHOBEAR Computer Pro](https://api.rhobear.ai/buy/computer) is the paid upgrade from [RHOBEAR](https://rhobear.ai).
What it adds today:

- **A local agent** that looks and clicks for you, running on your own computer. It needs an NVIDIA graphics card
  and downloads a supported computer-use model to fit it: Fara 1.5 4B with 6 GB of graphics memory or more, MAI-UI
  2B with 4 GB or more. AMD, Intel and other graphics cards are not supported today. Local use is unlimited, and
  screenshots and prompts are not sent to RHOBEAR for inference. If a remote agent calls it through the RHOBEAR
  relay (Door 2), its request and its result pass through the relay.
- **A chat page** in your browser, on your own computer, where you tell that agent what to do, plus task lists it
  works through step by step. Both use the local agent, so they need the same graphics card.

Coming, not built yet:

- Hosted actions (our computer-use calls, counted against your plan).
- Rho Use, our own computer-use model.
- Chat in the OpenRho app.
- A phone remote (iPhone and Android).
- Co-work: you and the agent on the same computer at the same time.

$20 a year (70,000 hosted actions) or $5 a month (1,000), for when hosted actions open. Pro is not on sale yet: the
[Pro page](https://api.rhobear.ai/buy/computer) sells it once it opens.

## Install

1. Download `rhobear-computer-<version>-windows-x64.zip` from
   [Releases](https://github.com/rhobear75/computer/releases) and check its SHA-256 against the `.sha256`
   file next to it. A build named `...-windows-x64-unsigned.zip` is not code-signed yet: Windows SmartScreen will
   warn before it runs ("More info" → "Run anyway"), which is one more reason to check the SHA-256.
2. Unzip it anywhere (for example `C:\Program Files\RHOBEAR Computer` or your user folder).
3. Run `rhobear-computer.exe`. A teal arrow appears in the system tray (the `^` area by the clock). Right-click it
   for everything: pairing, Stop, the action log, "Start with Windows".

To remove it: Quit from the tray, delete the folder, and delete `%LOCALAPPDATA%\RHOBEAR Computer` (settings and logs).

From source instead: `pip install .` then `rhobear-computer` (Python 3.11+).

<a name="connect"></a>
## Connect an agent

There are two doors. Use either or both.

### Door 1: agents on the same computer (no account, nothing leaves the machine)

The agent's harness starts `rhobear-computer.exe mcp` and talks to it over stdio.

**Claude Code**

```
claude mcp add rhobear-computer -- "C:\path\to\rhobear-computer.exe" mcp
```

**Claude Desktop, Cursor, and most other clients** (their MCP config file):

```json
{
  "mcpServers": {
    "rhobear-computer": { "command": "C:\\path\\to\\rhobear-computer.exe", "args": ["mcp"] }
  }
}
```

**Clients that take a URL** can use `http://127.0.0.1:47365/mcp` with the header
`Authorization: Bearer <token>`. Print the token with `rhobear-computer.exe token`. This port listens on 127.0.0.1
only, refuses requests without the token, and refuses anything a web page could send.

### Door 2: agents anywhere (ChatGPT, Gemini, Claude.ai, an agent on another machine)

Your computer dials **out** to the RHOBEAR relay and waits. No port is opened on your machine or your router, and
it works behind any home or office network. The agent connects to the relay with OAuth and reaches only computers
paired with the account it signed in to.

1. **Pair this computer.** Tray icon → **Pair this computer…**. A code appears on the computer. Your browser opens
   `https://computer.rhobear.ai/pair`: sign in (Google or an emailed link), check the page shows the same
   code, and confirm. The computer then shows the account's pairing name (the page shows it too) and asks you to
   confirm once more.
2. **Add the connector in your agent.** The URL is `https://computer.rhobear.ai/mcp`, authentication is OAuth, and
   you sign in with the same account.
   - **ChatGPT:** Settings → Apps & Connectors → Advanced → turn on Developer mode. Then Apps & Connectors →
     Create: URL `https://computer.rhobear.ai/mcp`, Authentication OAuth, leave client ID and secret empty.
   - **Claude.ai / Claude Desktop:** Settings → Connectors → Add custom connector → the same URL.
   - **Gemini:** in Gemini CLI, `gemini mcp add --transport http rhobear-computer https://computer.rhobear.ai/mcp`,
     then `/mcp auth rhobear-computer`. In the Gemini app, add a custom MCP connector with the same URL.
   - **Anything else:** any MCP client that supports Streamable HTTP with OAuth 2.1 (dynamic client registration,
     PKCE). The tools are `computer` and `computer_devices`.
3. **Ask the agent to do something.** The first call makes a question appear **on your computer**; click Yes.

The relay is free, with any RHOBEAR account, and is not counted or metered. Your AI provider bills you for the
screenshots its model reads, as for any image.

## What the agent can do

One tool, `computer`, with an `action`:

| | |
|---|---|
| Look | `screenshot`, `zoom`, `windows`, `screens`, `cursor`, `window_list`, `window_shot` (one window, even behind others) |
| Mouse | `move`, `click`, `double_click`, `right_click`, `middle_click`, `triple_click`, `drag`, `scroll`, `down`, `up` |
| Keyboard | `type`, `key`, `hotkey` |
| Other | `focus` (bring a window forward), `wait`, `batch` (planned steps run back to back) |

Coordinates are pixels of the agent's own latest screenshot; an agent that has not taken one (or whose picture was
forgotten at a Stop) is asked to take one before it can point at anything. The cursor glides like a hand and typing
goes key by key, so you can follow along.

There is deliberately **no** tool to read, upload or download files, run commands, or run scripts inside apps.

## Safety

What the program enforces, whichever door an agent used:

- **Pairing is explicit.** A computer is reachable from outside only after you paired it with a code shown on that
  computer, and confirmed the account on the computer. Unpair from the tray or from the pairing page at any time.
  Unpairing from the tray disconnects this computer first: every session ends, the connection and anything it had
  queued are dropped, and the token is recorded on disk as revoked, so it is never used to connect again, even after
  a restart. Then the relay is told, and the token is deleted. If the relay cannot be reached, the program tells it
  later, even if you pair again meanwhile (it keeps the revoked token, protected like the pairing, only for that). If nothing can be written to disk, you are told.
- **Consent once per agent.** A new agent needs your Yes on the computer. No answer in 60 seconds is a No, and a
  No is not asked again for a minute. A Yes is remembered in `agents.json` in the program's folder, so that agent's
  later sessions, even after a restart, start without a question. An agent on this computer is the program Windows
  says is calling plus the name it gives (a different program using the same name is asked); a remote agent is the
  relay's id for that app on your account. Neither is a session or a credential, and an agent Windows or the relay
  cannot identify is asked each session. The local identity is what Windows reports, not a secret the agent proves:
  a program already running as you could fake it, but such a program can also move your mouse without RHOBEAR
  Computer, so this is outside what the program protects against (see Limits). You are asked again after you forget the agent (tray: **Forget …**, or
  **Forget all agents you allowed**, which also ends its session now and lets go of anything it held) or, for remote
  agents, after you pair this computer again. If a Forget cannot be saved, the agent stays refused until the program
  quits and you are told which file to delete. A session ends after 15 minutes without a call. Every action still shows the glow,
  the cursor and the Esc line.
- **Standing permissions are yours to give, on the computer:** "Trust agents on this computer" (local agents only),
  and "Let remote agents in without asking, for 1 hour" (timed, never saved). Stop takes both back.
- **Notes for agents.** Write what every agent should know in *Notes for agents* in the tray (for example which
  Chrome profile holds which account). The file is `owner-notes.md` in this program's folder. Every agent, on every
  door, gets it with its first result, and agents on this computer also get it in the server's instructions. The file
  stays on your computer, but what is in it is sent to every agent you connect (and to the service it runs on), so
  never put a password or a key in it.
- **Your settings stay put.** If the settings file cannot be read (deleted, half-written, or written by another
  Windows user or an elevated program), the program keeps the settings it last read instead of turning your switches
  off, and says so in the action log (`settings_unreadable`).
- **Stop.** Esc, or Stop in the tray, interrupts the action in flight, ends every session and takes back every
  standing permission, and pauses agents: every agent that calls again is refused, without a question on your screen,
  until you choose **Resume agents** in the tray. Stop always works: a
  consent question on screen is answered No by it, a Yes that crosses a Stop admits nobody, a call that was waiting
  when you pressed it never runs (even if you let the agent in again), a screenshot being taken is not handed over,
  and any mouse button an agent was holding is released. The last check comes immediately before each click, key
  and character, and Stop waits for at most the one already on its way. Your Esc is told from an agent's Esc by
  where it came from, so an agent pressing Esc cannot hide yours.
- **You can see it.** The glowing edge, the teal cursor and its halo, and the tray icon show whenever an agent is
  looking or acting. The halo and the line at the bottom name the agent. The glow is in screenshots too, so the agent
  sees what you see. The cursor glides on cua's cursor-motion (the motion Cua Driver uses), never jumps.
- **What an agent may do as you is your setting, not a model's refusal.** Three switches in the tray, under "What
  agents may do as you", all off at first:
  - **Pair and connect for me:** the agent may use this program's own tray icon, its menu and the pairing boxes.
  - **Accept prompts and consent boxes as me:** the consent question never comes up; every agent is let in.
  - **Sign in for me:** the agent may type into password fields.

  With a switch off, the program stops at that step and tells the agent exactly which switch blocks it, so the agent
  can ask you. With it on, that step just works, like it would for you at the keyboard or over Remote Desktop. The
  glow, the cursor and Esc stay on every action either way. The switches change only from the tray on this computer,
  by your own hand: an agent has no tool for them, and the menu refuses any change while an agent is acting or for
  two seconds after, so an agent allowed to use the tray cannot raise its own limits.
- **Agents' keys do not go into password fields** while "Sign in for me" is off; that switch is the only thing that allows it. The field is
  checked right before every character and every key that could make one, so a Tab inside the text, or a page
  that moves the cursor, does not carry typing into one. With a password field focused only keys known not to make
  a character (Enter, Tab, arrows, Backspace, Esc, F-keys, modifiers) go through; any other key, including ones this
  program does not recognise, is refused. If Windows cannot tell whether the focused field is a password field,
  nothing that could make a character is sent. This is a rule about the agent's keys, not a guarantee about
  passwords: see the limit below.
- **Agents use this program's own windows only if you let them:** with "Pair and connect for me" off, not the tray
  icon, its menu or the pairing boxes; the consent question never, unless "Accept prompts and consent boxes as me" is
  on (then it never comes up). While a consent question is on screen no agent can press or type anything. A click where Windows reports no window,
  or a key while no window has the keyboard, is refused rather than guessed at.
- **Each agent's coordinates mean its own last screenshot,** and a screenshot from before a monitor was added,
  removed or rescaled is refused as a basis for a click.
- **Everything is logged, on your computer only.** `%LOCALAPPDATA%\RHOBEAR Computer\logs\actions-YYYY-MM.jsonl`:
  who, what, where, and how it ended. Typed text is logged as a length (turn `log_typed_text` on in `settings.json`
  if you want the words). Screenshots are never saved.
- **The relay keeps no screenshots.** It passes each call and its answer through memory and stores neither. It
  stores your paired computers (name, when it was last seen) and nothing about what agents did.
- **The pairing token** is stored encrypted for your Windows user (DPAPI).

What it cannot protect you from:

- **The password rule is about typing.** An agent that copies text somewhere else and pastes it into a password
  field with the mouse (right-click, Paste) is not stopped by it. Do not let an agent see a password you would not
  type in front of it.
- **An agent you allowed can do what a person at your keyboard can do:** open apps, read what is on screen, send
  mail from a signed-in mailbox, buy things in a signed-in shop. Allow only agents and prompts you trust, watch what
  they do, and prefer a separate Windows user for unattended work.
- **Prompt injection.** A web page or document the agent reads can tell it to do something else. That is why every
  session starts with your Yes, why the glow is always up, and why Esc is always there.
- **It does not work on the lock screen, UAC prompts or apps running as administrator** (Windows does not let a
  normal program drive them). That is intended.

Found a security problem? See [SECURITY.md](SECURITY.md).

## Commands and settings

```
rhobear-computer            start the tray app
rhobear-computer mcp        MCP over stdio (for harnesses; starts the tray app when needed)
rhobear-computer status     running? paired? who is in control?
rhobear-computer token      the bearer token for http://127.0.0.1:47365/mcp
```

`%LOCALAPPDATA%\RHOBEAR Computer\settings.json`:

| Setting | Default | |
|---|---|---|
| `trust_local` | `false` | do not ask for agents on this computer |
| `session_idle_minutes` | `15` | a session ends after this long without a call |
| `consent_timeout_seconds` | `60` | how long the question waits before it counts as No |
| `log_typed_text` | `false` | write typed text into the action log |
| `local_port` | `47365` | the 127.0.0.1 port |
| `relay_url` | `https://computer.rhobear.ai` | the relay to pair with |
| `start_with_system` | `false` | start at sign-in |

## Build and test

```
pip install -e ".[dev,build]"
python -m pytest                     # platform-neutral tests anywhere; the real-desktop tests on Windows
python packaging/build_windows.py    # dist/release/rhobear-computer-<version>-windows-x64-unsigned.zip
python -m pytest packaging/test_built.py
```

Releases and code signing: [docs/RELEASING.md](docs/RELEASING.md).

## How it is put together

```
agent ── stdio ───────────────► rhobear-computer.exe mcp ─┐
agent ── http://127.0.0.1 ────────────────────────────────┤
                                                          ▼
agent ── OAuth ─► relay ◄── outbound WebSocket ──── the tray app ─► gate ─► guards ─► log ─► screen, mouse, keys
                                                                   (consent, Stop)
```

Every call, from any door, goes through `rhobear_computer/core.py`: the gate (`safety.py`), the guards, the log
(`actionlog.py`), then the desktop (`screen_win.py`). See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for the
code and packages this builds on.

## Licence

MIT. See [LICENSE](LICENSE).
