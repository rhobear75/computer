# RHOBEAR Computer privacy notice

Last updated December 11, 2026.

RHOBEAR Computer is made by Sun Sponge, LLC ("RHOBEAR", "we"), an Arizona limited
liability company. RHOBEAR is a brand of Sun Sponge, LLC. This notice covers the RHOBEAR Computer program you install on your computer and the relay at
computer.rhobear.ai that lets agents reach it from elsewhere. Questions and requests: support@rhobear.ai.

## In short

- The program lets AI agents **you approve** see your screen and use your mouse and keyboard.
- **Screenshots are never saved**, on your computer or by us. Each one goes only to the agent that asked for it.
- What agents did is logged **on your computer only**. We never receive that log.
- If you use the relay, we keep your account and a short record of each computer you paired. We never keep what
  agents asked or saw.
- The AI service your agent runs on (for example OpenAI, Anthropic or Google) receives what your agent sees, under
  that service's own terms.

## What the program does on your computer

**Screenshots and actions.** The program takes a screenshot, moves the mouse or types only when an agent you allowed
calls it. Nothing is captured while no allowed agent is calling. Each screenshot is handed to that agent and then
discarded. Screens can show anything that is on them, including other people's information, messages and
passwords, so let an agent see only what you are allowed to share.

**Your approval, and what is remembered.** A new agent gets nothing until you click Yes on the computer. Your Yes
is remembered in `agents.json` (the agent's id, its name, and when you allowed it; never a session or a password) so
the agent is not asked again. You can forget one agent or all of them from the tray at any time. The tray's owner
switches ("Pair and connect for me", "Accept prompts and consent boxes as me", "Sign in for me", "Trust agents on
this computer") are off until you turn them on, and you can turn them off at any time. Esc, or Stop in the tray,
stops every agent at once.

**Files it keeps.** Everything is in one folder for your Windows user, `%LOCALAPPDATA%\RHOBEAR Computer`:

| File | What is in it |
|---|---|
| `settings.json` | your settings and owner switches |
| `device.json` | this computer's pairing with the relay; the token is encrypted for your Windows user |
| `agents.json` | the agents you allowed |
| `owner-notes.md` | the notes you write for agents in the tray |
| `logs/actions-YYYY-MM.jsonl` | the action log: one line per action, with the agent, the action, where on the screen, which keys, the window title and how it ended |

A typed text appears in the action log as only its length, unless you turn on `log_typed_text` in `settings.json`.
These files stay on your computer until you delete them; uninstalling is "Quit, delete the program folder, delete
`%LOCALAPPDATA%\RHOBEAR Computer`".

**Your notes for agents** (`owner-notes.md`) stay on your computer, but their text is given to every agent you
connect, and so to the AI service it runs on. Never put a password or a key in them.

The program sends nothing to RHOBEAR or anyone else except through the relay, and only after you pair this computer.
It has no analytics, no crash reports and no advertising.

## What the relay (computer.rhobear.ai) keeps

You use the relay only if you pair the computer so that agents elsewhere (ChatGPT, Claude, Gemini, another machine)
can reach it.

- **Your RHOBEAR account:** your email address and how you sign in (Google, Apple or an emailed link), as described
  in the RHOBEAR Privacy Policy at https://rhobear.ai/privacy.
- **Your paired computers:** for each one, its name, its platform (for example Windows), when it was paired and last
  connected, and a one-way hash of its pairing token. Unpairing deletes this record.
- **Agents you connected:** the sign-in grant that lets each agent's app reach your account.
- **Never:** the calls agents make, the answers your computer sends back, or screenshots. They pass through the relay's
  memory for the length of one call and are not written to a file, a database or a log.

Like any website, our servers and our network provider (Cloudflare) see the IP address of each connection and keep
ordinary operating logs, without what agents did, to run and protect the service.

## Who else receives information

- **Your agent and its AI service.** Whatever your agent sees or does goes to the agent you connected and the company
  that runs it, under that company's terms. We do not control them.
- **Our service providers** that run the relay: Hetzner (servers), Cloudflare (network and security). They act on our
  behalf only.
- We do not sell your information or use it for advertising. We disclose information when the law requires it.

## Your choices

- Uninstall, forget agents, turn off switches, or unpair at any time, from the tray or the pairing page.
- To see or delete your RHOBEAR account and what the relay holds about it, write to support@rhobear.ai or delete the
  account in your RHOBEAR settings.
- RHOBEAR Computer is not meant for children under 13.

We will update this notice when the program changes what it does, and change the date above.
