#!/usr/bin/env python3
"""PreToolUse hook (Agent, Task): a subagent must be started with an explicit
`model`. Without it the subagent inherits the session's model (often the most
expensive one). Exit code 2 and a reason on stderr block the call.

Passes: a `model` is given; `subagent_type` is `fork` (a fork ignores `model`);
any other named type (its definition sets the model). The built-in `Explore`,
`Plan` and `web-fetch` need one too: they may inherit the session's model. Any
internal error lets the call through."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import kitsafe as ks  # noqa: E402

GENERIC = {"", "general-purpose", "claude", "explore", "plan", "web-fetch"}
MESSAGE = ("nod: start the subagent with an explicit `model`: `haiku` for search, reading and summaries (no edits), "
           "`opus` for code, unclear problems and review, `sonnet` for small well-scoped tasks and texts "
           "(\"Model by task\" in nod:workflow). Without it the subagent may inherit this session's model.")

LINE_RE = re.compile(r"Models \(nod\):([^\n]*)")
ROLE_RE = re.compile(r"\b(plan|exec|coord|search)=([A-Za-z0-9._-]+)")
SHORT = (("opus", "opus"), ("sonnet", "sonnet"), ("haiku", "haiku"), ("fable", "fable"))
READ_LIMIT = 256 * 1024


def short_name(model_id):
    """Short Agent `model` name for a full ID."""
    low = model_id.lower()
    for key, short in SHORT:
        if key in low:
            return short
    return None


def project_models(path):
    """{role: short name} from the `Models (nod):` line in the first 256 KB of
    the transcript (the session-context block is in the first message); {} if
    there is no line or anything fails. """
    try:
        with open(path, "rb") as f:
            text = f.read(READ_LIMIT).decode("utf-8", "replace")
        text = text.replace("\\n", "\n")  # the line sits inside a JSON string
        for found in LINE_RE.finditer(text):  # rule texts mention the line too: take the first full one
            roles = {}
            for role, model_id in ROLE_RE.findall(found.group(1)):
                short = short_name(model_id)
                if short:
                    roles[role] = short
            if len(roles) == 4:
                return roles
        return {}
    except Exception:
        return {}


def message(data):
    path = data.get("transcript_path")
    roles = project_models(path) if isinstance(path, str) and path else {}
    if not roles:
        return MESSAGE
    return ("nod: start the subagent with an explicit `model`. In this project (line `Models (nod):`): "
            "search, reading, summaries: `%(search)s`; code, routine work: `%(exec)s`; "
            "unclear problems, plans, review: `%(plan)s`. Without `model` the subagent may inherit this "
            "session's model." % roles)


def main():
    data = ks.read_input()
    if data.get("tool_name") not in ("Agent", "Task"):
        return 0
    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict) or tool_input.get("model"):
        return 0
    kind = str(tool_input.get("subagent_type") or "").strip().lower()
    if kind in GENERIC:
        sys.stderr.write(message(data) + "\n")
        return 2
    return 0


if __name__ == "__main__":
    try:
        code = main()
    except Exception:  # a broken guard must never stop work
        code = 0
    sys.exit(code)
