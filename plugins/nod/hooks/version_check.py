#!/usr/bin/env python3
"""SessionStart: warn if the installed nod is older than the repository's.
The repository is private, so it is read through the GitHub API with a token from
GH_TOKEN, GITHUB_TOKEN or `gh auth token` (nowhere else). KIT_VERSION_URL, if set,
is fetched alone and without a token (tests). If the version cannot be determined,
one "skipped" line is printed. Never fails: any error exits 0. The token is never printed."""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request

API_URL = "https://api.github.com/repos/yboldov/nod/contents/.claude-plugin/marketplace.json"
NAME = "nod"
BUDGET = 8.0  # seconds for the whole check


def parse(v):
    return tuple(int(x) for x in str(v).split("."))


def token(deadline):
    """A GitHub token from the environment or from `gh`, or None."""
    for var in ("GH_TOKEN", "GITHUB_TOKEN"):
        if os.environ.get(var, "").strip():
            return os.environ[var].strip()
    gh = shutil.which("gh")
    if not gh:
        return None
    try:
        p = subprocess.run([gh, "auth", "token"], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           timeout=max(0.5, min(3, deadline - time.monotonic())))
    except Exception:
        return None
    return p.stdout.strip() or None if p.returncode == 0 else None


def fetch_market(deadline):
    """The repository's marketplace.json as a dict, or None (the reason is not reported: it may hold the token)."""
    override = os.environ.get("KIT_VERSION_URL")
    headers = {}
    if not override:
        tok = token(deadline)
        if not tok:
            return None
        headers = {"Accept": "application/vnd.github.raw", "User-Agent": NAME, "Authorization": "Bearer " + tok}
    try:
        req = urllib.request.Request(override or API_URL, headers=headers)
        with urllib.request.urlopen(req, timeout=max(0.5, deadline - time.monotonic())) as r:  # honours HTTPS_PROXY
            if r.status != 200:
                return None
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def main():
    deadline = time.monotonic() + BUDGET
    root = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    with open(os.path.join(root, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
        installed = json.load(f)["version"]
    try:
        market = fetch_market(deadline)
        plugins = market["plugins"]
        repo = next(p["version"] for p in plugins if p["name"] == NAME)
        newer = parse(repo) > parse(installed)
    except Exception:
        print("%s: version check skipped (cannot read the repository from this session); installed v%s."
              % (NAME, installed))
        return
    if newer:
        print("WARNING: %s installed v%s is behind the repository (v%s). Tell the user first thing, in the user's language: "
              "open claude.ai/customize/plugins → Manage marketplaces, check nod for 'skipped' and sync."
              % (NAME, installed, repo))


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
    sys.exit(0)
