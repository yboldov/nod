#!/usr/bin/env python3
"""PostToolUse hook (Edit, Write, NotebookEdit): remember which repositories
this session edited, for the draft autosave. Runs no git. Never fails."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import kitsafe as ks  # noqa: E402

PREFIX = "kit-touched-"


def main():
    data = ks.read_input()
    tool_input = data.get("tool_input") or {}
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not path or not data.get("session_id"):
        return
    path = os.path.join(data.get("cwd") or os.getcwd(), os.path.expanduser(path))
    root = ks.find_repo(path)
    if not root:
        return
    state = ks.state_path(PREFIX, data["session_id"])
    known = {os.path.normcase(x) for x in ks.read_state(state).splitlines()}
    if os.path.normcase(root) not in known:
        ks.append_state(state, root)


if __name__ == "__main__":
    try:
        main()
    except Exception:  # never get in the way of an edit
        pass
    sys.exit(0)
