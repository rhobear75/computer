"""The action log: one JSON line for everything an agent did or was refused, kept on this machine only.

It records who (door, client), what (action, where on screen, which keys) and how it ended. Typed text is recorded
as a length unless the owner turned on "log_typed_text". Screenshots are never written to disk.
"""
import datetime
import json
import os
import threading

from . import config

_KEEP = ("x", "y", "x2", "y2", "button", "amount", "monitor", "title", "seconds", "key", "keys", "box")


class ActionLog:
    def __init__(self, folder: str | None = None, log_typed_text: bool = False):
        self.folder = folder or config.path("logs")
        self.log_typed_text = log_typed_text
        self._lock = threading.Lock()
        os.makedirs(self.folder, mode=0o700, exist_ok=True)

    def file(self, when: datetime.datetime | None = None) -> str:
        when = when or datetime.datetime.now()
        return os.path.join(self.folder, "actions-%s.jsonl" % when.strftime("%Y-%m"))

    def describe(self, params: dict) -> dict:
        """The loggable part of one action's parameters."""
        out = {k: params[k] for k in _KEEP if params.get(k) is not None}
        text = params.get("text")
        if isinstance(text, str):
            out["text_length"] = len(text)
            if self.log_typed_text:
                out["text"] = text
        if isinstance(params.get("points"), list):
            out["points"] = len(params["points"])
        if isinstance(params.get("steps"), list):
            out["steps"] = len(params["steps"])
        return out

    def write(self, event: str, agent: dict | None = None, **fields) -> bool:
        """Append one entry. False when it could not be written: the caller refuses the action then, so nothing an
        agent does on this machine goes unrecorded."""
        now = datetime.datetime.now().astimezone()
        entry = {"time": now.isoformat(timespec="milliseconds"), "event": event}
        if agent:
            entry["door"] = agent.get("door")
            entry["client"] = agent.get("client")
            entry["session"] = agent.get("session")
        entry.update({k: v for k, v in fields.items() if v is not None})
        line = json.dumps(entry, ensure_ascii=False, default=str)
        with self._lock:
            try:
                with open(self.file(now), "a", encoding="utf-8") as f:
                    f.write(line + "\n")
                return True
            except OSError:
                return False
