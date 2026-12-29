#!/usr/bin/env python3
"""PreToolUse hook (Bash, PowerShell, the merge tools of MCP servers): actions
that are hard or impossible to take back.

Blocked (exit code 2, reason on stderr for the model):
  1. a force push (`--force`, `-f`, `--force-with-lease`, `--mirror`, `+ref`);
  2. deleting the default branch on the remote (`git push`, `gh api`).
Escape hatch, only when the user allowed it: KIT_ALLOW=force or KIT_ALLOW=delete
in the command, as in gates.py.

Asked (permissionDecision "ask": the app shows the user its own permission
prompt, even when an allow rule covers the call): merging a PR with an MCP
tool, `gh pr merge` or `gh api`. No escape hatch.

The command is read as text with the parser of gates.py and has the same
blind spots (script files, `eval`, aliases). It catches mistakes, it is not a
security boundary. A local `git merge` pushed to the default branch is not
seen: that push looks like a roadmap commit. Any internal error lets the
command through but says so."""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import gates  # noqa: E402
import kitsafe as ks  # noqa: E402
import kitgit as kg  # noqa: E402  (gates.py puts lib/ on the path)

MERGE_TOOL_RE = re.compile(r"^mcp__.*__(merge_pull_request|pull_request_merge|enable_pr_auto_merge)$")
API_MERGE_RE = re.compile(r"/pulls/[^/]+/merge$|/merges$")
GRAPHQL_MERGE_RE = re.compile(r"\b(mergePullRequest|enablePullRequestAutoMerge|mergeBranch)\b")
API_REF_RE = re.compile(r"/git/refs/heads/(.+)$")
# Options of `gh` and `gh api` that take a value as the next word.
GH_VALUED = {"-R", "--repo", "--hostname", "-X", "--method", "-H", "--header", "-f", "--raw-field", "-F", "--field",
             "-q", "--jq", "-t", "--template", "--input", "--cache", "-p", "--preview"}
ASK = ("Merge the PR into the default branch? A merge can't be undone with one button. "
       "(nod: merge only after the user's 'Merge'; if they decline, do not try another way.)")


FORCE = ("force push (%s) rewrites history on GitHub and can lose other people's commits. "
         "Add a new commit or merge the remote branch instead (KIT_ALLOW=force).")


def push_problems(args, folder, allowed):
    """Why this `git push` must not run: a list of texts."""
    force = [a for a in args if a.startswith(("--force", "--mirror")) or a.startswith("+")
             or re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", a)]
    out = []
    if force and "force" not in allowed:
        out.append(FORCE % force[0])
    deleting = any(a == "--delete" or re.fullmatch(r"-[a-zA-Z]*d[a-zA-Z]*", a) for a in args)
    refs = [a.lstrip("+") for a in args if not a.startswith("-")]
    gone = [a for a in refs if deleting] + [a[1:] for a in refs if a.startswith(":") and len(a) > 1]
    out += delete_problems(gone, folder, allowed)
    return out


def delete_problems(names, folder, allowed):
    if not names or "delete" in allowed:
        return []
    protected = {"main", "master", kg.default_branch(folder if os.path.isdir(folder) else None)}
    hit = [n for n in names if re.sub(r"^refs/heads/", "", n) in protected]
    return ["deleting the default branch '%s' on the remote (KIT_ALLOW=delete)." % hit[0]] if hit else []


def gh_call(args, folder, allowed):
    """(problems, is a merge) for a `gh` command."""
    words, options, i = [], [], 0  # plain words; (option, value) pairs
    while i < len(args):
        a = args[i]
        if a in GH_VALUED:
            options.append((a, args[i + 1] if i + 1 < len(args) else ""))
            i += 1
        elif a.startswith("--") and "=" in a:
            options.append(tuple(a.split("=", 1)))
        elif re.match(r"-[XFf].", a):  # -XPUT, -Fforce=true
            options.append((a[:2], a[2:].lstrip("=")))
        elif a.startswith("-"):
            options.append((a, ""))
        else:
            words.append(a)
        i += 1
    names = {o for o, _ in options}
    if words[:2] == ["pr", "merge"]:
        return [], not names & {"--help", "-h", "--disable-auto"}
    if words[:1] != ["api"] or len(words) < 2:
        return [], False
    endpoint = words[1].split("?")[0].rstrip("/")
    fields = [v for o, v in options if o in ("-f", "-F", "--field", "--raw-field")]
    if endpoint == "graphql":
        return [], any(GRAPHQL_MERGE_RE.search(v) for v in fields)
    method = next((v.upper() for o, v in options if o in ("-X", "--method")),
                  "POST" if fields or "--input" in names else "GET")
    ref = API_REF_RE.search(endpoint)
    if ref and method == "DELETE":
        return delete_problems([ref.group(1)], folder, allowed), False
    if ref and method == "PATCH" and "force=true" in fields and "force" not in allowed:
        return [FORCE % "gh api, force=true"], False
    return [], method != "GET" and bool(API_MERGE_RE.search(endpoint))


def ask():
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                             "permissionDecisionReason": ASK}}))
    return 0


def main():
    data = ks.read_input()
    tool = data.get("tool_name") or ""
    if MERGE_TOOL_RE.match(tool):
        return ask()
    if tool not in ("Bash", "PowerShell"):
        return 0
    cmd = (data.get("tool_input") or {}).get("command") or ""
    if not re.search(r"(?i)\b(git|gh)\b", cmd):
        return 0
    powershell = tool == "PowerShell"
    m = gates.ALLOW_RE.search(cmd) or (gates.PS_ALLOW_RE.search(cmd) if powershell else None)
    allowed = set(m.group(1).split(",")) if m else set()
    problems, merge = [], False
    for sub, args, folder in gates.parse(cmd, data.get("cwd") or os.getcwd(), powershell):
        if sub == "push":
            problems += push_problems(args, folder, allowed)
        elif sub == "gh":
            found, merges = gh_call(args, folder, allowed)
            problems += found
            merge = merge or merges
    if problems:
        sys.stderr.write("nod blocked an action that cannot be undone:\n- %s\nUse KIT_ALLOW only with the user's "
                         "explicit permission for this very action; tell them plainly what was blocked.\n"
                         % "\n- ".join(dict.fromkeys(problems)))
        return 2
    return ask() if merge else 0


if __name__ == "__main__":
    try:
        code = main()
    except Exception as e:  # a broken guard must not stop work, but says so
        print(json.dumps({"systemMessage": "nod: the check for irreversible actions broke (%s), the command went through "
                          "unchecked. Tell Claude about it." % type(e).__name__}))
        code = 0
    sys.exit(code)
