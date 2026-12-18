"""Redact captured computer events and compile them into a reviewable skill."""

from collections.abc import Iterable, Mapping, MutableMapping
import json
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit


_REDACTED_CREDENTIAL = "{{REDACTED:credential}}"
_SENSITIVE_FIELD = re.compile(
    r"pass(word)?|secret|token|api.?key|otp|pin|ssn|card|cvv|iban|routing", re.IGNORECASE
)

_KEY = (
    r"\b(?:sk-[A-Za-z0-9_-]+|ghp_[A-Za-z0-9]+|gho_[A-Za-z0-9]+|"
    r"AKIA[A-Z0-9]+|xox[abp]-[A-Za-z0-9-]+)\b"
)
_EMAIL = r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
_CARD = r"(?<![A-Za-z0-9])(?:\d[ -]?){12,18}\d(?![A-Za-z0-9])"
_INTERNATIONAL_PHONE = r"(?<![A-Za-z0-9])(?:\+\s*|00\s*)\d(?:[ \t().-]*\d){6,14}(?!\d)"
_NANP_PHONE = r"(?<!\d)(?:\+?1[ \t.-]?)?(?:\(\d{3}\)|\d{3})[ \t.-]?\d{3}[ \t.-]?\d{4}(?!\d)"
_TEXT_REDACTION = re.compile(
    rf"(?P<email>{_EMAIL})|(?P<key>{_KEY})|(?P<card>{_CARD})|"
    rf"(?P<phone>{_INTERNATIONAL_PHONE}|{_NANP_PHONE})"
)
_REPLACEMENTS = {
    "email": "{{REDACTED:email}}",
    "key": "{{REDACTED:key}}",
    "card": "{{REDACTED:number}}",
    "phone": "{{REDACTED:phone}}",
}
_URL_AUTHORITY = re.compile(r"^(?P<prefix>(?:[A-Za-z][A-Za-z0-9+.-]*:)?//)(?P<netloc>[^/?#]*)(?P<tail>.*)$")
_FOCUS_UNSET = object()


def _as_text(value: Any) -> str:
    return "" if value is None else str(value)


def redact_text(text: Any, field_label: Any = "") -> dict[str, Any]:
    """Return redacted text and one record for each value that was replaced."""
    raw = _as_text(text)
    label = _as_text(field_label)
    if _SENSITIVE_FIELD.search(label):
        if raw and raw != _REDACTED_CREDENTIAL:
            return {"text": _REDACTED_CREDENTIAL, "redactions": [{"kind": "credential", "at": 0}]}
        return {"text": raw, "redactions": []}

    redactions: list[dict[str, Any]] = []

    def replace(match: re.Match[str]) -> str:
        kind = next(name for name in _REPLACEMENTS if match.group(name) is not None)
        redactions.append({"kind": kind, "at": match.start()})
        return _REPLACEMENTS[kind]

    return {"text": _TEXT_REDACTION.sub(replace, raw), "redactions": redactions}


def _redact_query(query: str) -> tuple[str, list[dict[str, Any]]]:
    """Redact non-empty query values while preserving duplicate keys and separators."""
    redactions: list[dict[str, Any]] = []
    output: list[str] = []
    for part in re.split(r"([&;])", query):
        if part in ("&", ";"):
            output.append(part)
            continue
        if "=" not in part:
            output.append(part)
            continue
        key, value = part.split("=", 1)
        if value and value.lower() != "redacted":
            output.append(f"{key}=REDACTED")
            redactions.append({"kind": "query", "at": key})
        else:
            output.append(part)
    return "".join(output), redactions


def _redact_url_fallback(url: str) -> tuple[str, list[dict[str, Any]]]:
    """Keep malformed URLs useful without returning raw query values or userinfo."""
    redactions: list[dict[str, Any]] = []
    before_fragment, fragment_marker, fragment = url.partition("#")
    path, query_marker, query = before_fragment.partition("?")
    safe_query, query_redactions = _redact_query(query) if query_marker else (query, [])
    redactions.extend(query_redactions)

    authority = _URL_AUTHORITY.match(path)
    if authority and "@" in authority.group("netloc"):
        userinfo, host = authority.group("netloc").rsplit("@", 1)
        if userinfo.lower() != "redacted":
            path = authority.group("prefix") + "REDACTED@" + host + authority.group("tail")
            redactions.append({"kind": "userinfo", "at": "url"})

    safe = path + ("?" + safe_query if query_marker else "")
    if fragment_marker:
        safe += "#" + fragment
    return safe, redactions


def redact_url(url: Any) -> dict[str, Any]:
    """Scrub URL query values and credentials, preserving its origin and path."""
    raw = _as_text(url)
    try:
        parts = urlsplit(raw)
    except ValueError:
        safe, redactions = _redact_url_fallback(raw)
        return {"text": safe, "redactions": redactions}

    redactions: list[dict[str, Any]] = []
    netloc = parts.netloc
    if "@" in netloc:
        userinfo, host = netloc.rsplit("@", 1)
        if userinfo.lower() != "redacted":
            netloc = "REDACTED@" + host
            redactions.append({"kind": "userinfo", "at": "url"})

    query, query_redactions = _redact_query(parts.query)
    redactions.extend(query_redactions)
    return {"text": urlunsplit(parts._replace(netloc=netloc, query=query)), "redactions": redactions}


def _annotate(redactions: list[dict[str, Any]], event: Mapping[str, Any]) -> list[dict[str, Any]]:
    annotated = []
    for item in redactions:
        result = dict(item)
        if "t" in event:
            result["step"] = event["t"]
        annotated.append(result)
    return annotated


def _field_label(event: Mapping[str, Any]) -> str:
    target = event.get("target")
    return target.get("name", "") if isinstance(target, Mapping) else ""


def _redact_credential_run(
    run: list[MutableMapping[str, Any]], redactions: list[dict[str, Any]]
) -> None:
    """Replace one credential typed across several coalescing events."""
    contributors = [
        event
        for event in run
        if event.get("text") is not None
        and _as_text(event["text"])
        and _as_text(event["text"]) != _REDACTED_CREDENTIAL
    ]
    if not contributors:
        return
    contributors[0]["text"] = _REDACTED_CREDENTIAL
    for event in contributors[1:]:
        event["text"] = ""
    redactions.extend(_annotate([{"kind": "credential", "at": 0}], contributors[0]))


def _redact_shape_run(
    run: list[MutableMapping[str, Any]], redactions: list[dict[str, Any]]
) -> None:
    """Redact sensitive shapes found in the text a typing run reassembles."""
    texts = [_as_text(event.get("text")) for event in run]
    full = "".join(texts)
    matches = list(_TEXT_REDACTION.finditer(full))
    if not matches:
        return
    boundaries = []
    position = 0
    for text in texts:
        boundaries.append(position)
        position += len(text)
    boundaries.append(position)
    index = 0
    for offset, event in enumerate(run):
        if event.get("text") is None:
            continue
        pieces: list[str] = []
        cursor = boundaries[offset]
        while cursor < boundaries[offset + 1]:
            while index < len(matches) and matches[index].end() <= cursor:
                index += 1
            match = matches[index] if index < len(matches) else None
            if match is not None and match.start() <= cursor < match.end():
                if match.start() == cursor:
                    kind = next(name for name in _REPLACEMENTS if match.group(name) is not None)
                    pieces.append(_REPLACEMENTS[kind])
                    redactions.extend(_annotate([{"kind": kind, "at": match.start()}], event))
                    cursor = match.end()
                else:
                    cursor += 1
            else:
                pieces.append(full[cursor])
                cursor += 1
        event["text"] = "".join(pieces)


def _flush_type_run(
    run: list[MutableMapping[str, Any]], redactions: list[dict[str, Any]]
) -> None:
    """Redact one logical typing run. Coalescing reassembles a run's fragments into
    a single step, so its events must be scanned and sanitized as one value."""
    if not run:
        return
    if any(_SENSITIVE_FIELD.search(_field_label(event)) for event in run):
        _redact_credential_run(run, redactions)
        return
    _redact_shape_run(run, redactions)


def redact(events: Iterable[MutableMapping[str, Any]]) -> list[dict[str, Any]]:
    """Sanitize event text and URLs in place before the event objects are persisted."""
    redactions: list[dict[str, Any]] = []
    run: list[MutableMapping[str, Any]] = []
    run_selector: Any = None
    last_focus: Any = _FOCUS_UNSET
    for event in events:
        kind = event.get("kind")
        if kind == "frame":
            continue
        if kind == "focus":
            focus = (event.get("app"), event.get("window"))
            if focus == last_focus:
                continue
            last_focus = focus
            _flush_type_run(run, redactions)
            run = []
        elif kind == "type":
            target = event.get("target")
            selector = target.get("selector") if isinstance(target, Mapping) else None
            if run and selector and selector == run_selector:
                run.append(event)
            else:
                _flush_type_run(run, redactions)
                run = [event]
                run_selector = selector
        else:
            _flush_type_run(run, redactions)
            run = []
            if kind == "navigate" and event.get("url") is not None:
                result = redact_url(event["url"])
                event["url"] = result["text"]
                redactions.extend(_annotate(result["redactions"], event))
            elif kind == "note" and event.get("text") is not None:
                result = redact_text(event["text"])
                event["text"] = result["text"]
                redactions.extend(_annotate(result["redactions"], event))
    _flush_type_run(run, redactions)
    return redactions


def to_steps(events: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Coalesce adjacent typing and scrolling events and discard repeated focus and frame events."""
    steps: list[dict[str, Any]] = []
    last_focus: Any = _FOCUS_UNSET
    for event in events:
        kind = event.get("kind")
        if kind == "frame":
            continue
        if kind == "focus":
            focus = (event.get("app"), event.get("window"))
            if focus == last_focus:
                continue
            last_focus = focus

        target = event.get("target")
        selector = target.get("selector") if isinstance(target, Mapping) else None
        previous = steps[-1] if steps else None
        previous_target = previous.get("target") if isinstance(previous, Mapping) else None
        previous_selector = previous_target.get("selector") if isinstance(previous_target, Mapping) else None

        if kind == "type" and selector and previous and previous.get("kind") == "type" \
                and previous_selector == selector:
            previous["text"] = _as_text(previous.get("text")) + _as_text(event.get("text"))
            continue
        if kind == "scroll" and previous and previous.get("kind") == "scroll":
            previous["dy"] = _number(previous.get("dy")) + _number(event.get("dy"))
            continue

        steps.append(dict(event))
    return steps


def _number(value: Any) -> int | float:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return value
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0


def _single_line(value: Any) -> str:
    return _as_text(value).replace("\r", " ").replace("\n", " ").strip()


_YAML_RESERVED = {"null", "~", "true", "false", "yes", "no", "on", "off", "y", "n"}
_YAML_NON_STRING = re.compile(
    r"([-+]?\d[\d_]*)"  # int, including octal-looking forms such as 0755
    r"|([-+]?0[xbo][0-9a-fA-F_]+)"  # hex / octal / binary prefixes
    r"|([-+]?(?:\d[\d_]*\.\d[\d_]*|\.\d[\d_]*|\d[\d_]*\.)(?:[eE][-+]?\d+)?)"  # float
    r"|([-+]?\d+(?::[0-5]?\d)+(?:\.\d*)?)"  # sexagesimal numbers such as 12:34
    r"|(\.(?:inf|nan))"
    r"|(\d{4}-\d{1,2}-\d{1,2}(?:[Tt ].*)?)",  # date or timestamp
    re.IGNORECASE,
)


def _slug(value: Any) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", _single_line(value).lower()).strip("-")[:48].strip("-")
    return slug or "recorded-skill"


def _yaml_scalar(value: Any) -> str:
    text = _single_line(value)
    needs_quotes = (
        not text
        or text.lower() in _YAML_RESERVED
        or _YAML_NON_STRING.fullmatch(text) is not None
        or text[0] in "-?:#&*!|>'\"%@`{}[],"
        or any(char in text for char in ":#{}[],&*?\"'")
    )
    return json.dumps(text, ensure_ascii=False) if needs_quotes else text


def _quoted(value: Any) -> str:
    return json.dumps(_single_line(value), ensure_ascii=False)


def _describe_target(target: Any) -> str:
    target = target if isinstance(target, Mapping) else {}
    parts = []
    if target.get("role"):
        parts.append(_single_line(target["role"]))
    if target.get("name"):
        parts.append(_quoted(target["name"]))
    if target.get("selector"):
        parts.append(_single_line(target["selector"]))
    return " ".join(parts) if parts else "element"


def _format_dy(value: int | float) -> str:
    return format(value, "g")


def _step_text(event: Mapping[str, Any], app: Any) -> str:
    kind = event.get("kind")
    if kind == "focus":
        app_name = _single_line(event.get("app") or app or "the app")
        text = f"Switch to {app_name}"
        if event.get("window"):
            text += f", window {_quoted(event['window'])}"
        return text + "."
    if kind == "navigate":
        return f"Open {_single_line(event.get('url'))}."
    if kind == "click":
        return f"Click {_describe_target(event.get('target'))}."
    if kind == "type":
        text = json.dumps(_as_text(event.get("text")), ensure_ascii=False)
        return f"Type {text} into {_describe_target(event.get('target'))}."
    if kind == "key":
        combo = _single_line(event.get("combo")) or "key"
        return f"Press {combo}."
    if kind == "scroll":
        amount = _number(event.get("dy"))
        direction = "down" if amount > 0 else "up"
        return f"Scroll {direction} {_format_dy(abs(amount))}px."
    if kind == "wait":
        return f"Wait for {_format_dy(_number(event.get('ms')))}ms."
    return f"Do {_single_line(kind) or 'this'}."


def record_to_skill(
    events: Iterable[MutableMapping[str, Any]],
    title: Any = "Recorded workflow",
    app: Any = None,
    description: Any = None,
) -> dict[str, Any]:
    """Redact the input events in place and compile them into a reviewable SKILL.md."""
    event_list = list(events)
    display_title = _single_line(title) or "Recorded workflow"
    redactions = redact(event_list)
    compiled = to_steps(event_list)

    steps: list[str] = []
    notes: list[str] = []
    for event in compiled:
        if event.get("kind") == "note":
            note = _single_line(event.get("text"))
            if note:
                notes.append(note)
            continue
        steps.append(_step_text(event, app))

    app_name = _single_line(app)
    recorded_in = f" in {app_name}" if app_name else ""
    description_text = description
    if description_text is None:
        description_text = f'Repeats the recorded workflow "{display_title}" step by step.'

    lines = [
        "---",
        f"name: {_yaml_scalar(_slug(display_title))}",
        f"description: {_yaml_scalar(description_text)}",
        "---",
        "",
        f"# {display_title}",
        "",
        f"Recorded{recorded_in} from {len(event_list)} events. Review every step before trusting it:",
        "a recording captures what happened, not what was meant.",
        "",
        "## Steps",
        "",
        *[f"{index}. {step}" for index, step in enumerate(steps, start=1)],
        "",
        "## Notes",
        "",
        *[f"- {note}" for note in notes],
        f"- {len(redactions)} sensitive value(s) were replaced at capture time.",
        "- Nothing in this skill runs on its own; it is a description, not an executable.",
        "",
    ]
    return {"skill_md": "\n".join(lines), "steps": steps, "redactions": redactions, "name": _slug(display_title)}
