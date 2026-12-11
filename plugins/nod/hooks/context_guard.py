#!/usr/bin/env python3
"""UserPromptSubmit hook (standalone mode only): turn two text rules into
reminders, read from the session transcript.

1. Context at or above 500k tokens (rule 21): ask Claude to propose a handoff
   note and a fresh session after the current step. Repeated once per +100k.
2. The last answer is more than 60 minutes old and the context is at or above
   150k: the prompt cache has expired, so this turn re-caches the whole
   context; suggest a fresh session for a new topic. Once per gap.

Projects mode is skipped (no 500k handoff there). T3 Code mode gets only
reminder 2: the platform compacts context, so there is no handoff.
Any error: silent, exit 0. Never blocks."""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import kitsafe as ks  # noqa: E402

PREFIX = "nod-ctx-"
HANDOFF = 500000
STEP = 100000
STALE_MIN = 60
STALE_CONTEXT = 150000
TAIL = 4 * 1024 * 1024  # lines with tool results or images can be huge


def projects_mode():
    return (os.environ.get("CLAUDE_CODE_PROJECTS_SESSION") == "1"
            or os.environ.get("CLAUDE_CODE_ENTRYPOINT") == "remote_projects")


def t3_mode():
    return bool(os.environ.get("T3CODE_THREAD_ID"))


def last_usage(path):
    """(context tokens, timestamp) of the last assistant entry in the file's tail, or None."""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - TAIL))
        raw = f.read().decode("utf-8", "replace")
    for line in reversed(raw.splitlines()):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("type") != "assistant" or entry.get("isSidechain"):
            continue
        usage = (entry.get("message") or {}).get("usage") or {}
        total = sum(int(usage.get(k) or 0) for k in
                    ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        if total:
            return total, entry.get("timestamp")
    return None


def age_minutes(stamp):
    when = datetime.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.timezone.utc)
    return (datetime.datetime.now(datetime.timezone.utc) - when).total_seconds() / 60


def main():
    if projects_mode():
        return
    data = ks.read_input()
    path, sid = data.get("transcript_path"), data.get("session_id")
    if not path or not sid or not os.path.isfile(path):
        return
    found = last_usage(path)
    if not found:
        return
    tokens, stamp = found
    state = ks.state_path(PREFIX, sid)
    seen = ks.read_state(state).split()
    notes, keys = [], []
    level = tokens // STEP * STEP
    if tokens >= HANDOFF and not t3_mode() and ("h%d" % level) not in seen:
        keys.append("h%d" % level)
        notes.append("nod: this session's context is about %dk tokens (rule 21: handoff at ~500k). "
                     "Right after the current step, offer the user a short handoff note and a fresh session; "
                     "never mid-step." % (tokens // 1000))
    try:
        stale = bool(stamp) and tokens >= STALE_CONTEXT and age_minutes(stamp) > STALE_MIN
    except ValueError:
        stale = False
    if stale and ("g%s" % stamp) not in seen:
        keys.append("g%s" % stamp)
        notes.append("nod: the last answer was over an hour ago, so the prompt cache has expired and this "
                     "turn re-reads about %dk tokens at full price. If the new request is a new topic, "
                     "suggest a fresh session with a short note instead." % (tokens // 1000))
    if notes:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                 "additionalContext": "\n".join(notes)}}))
        sys.stdout.flush()
        for key in keys:  # remembered only after the hint went out
            ks.append_state(state, key)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
