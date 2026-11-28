#!/usr/bin/env python3
"""SessionStart: say which repositories are behind GitHub, diverged, or have
uncommitted changes on the default branch, and where git has no identity to
commit with. One fetch per repository, nothing is ever pulled or configured;
silent when all is in order."""
import os
import sys
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import kitsafe as ks  # noqa: E402
import kitgit as kg  # noqa: E402

MAX_REPOS = 20
FETCH_TIMEOUT = 10


def repositories(cwd):
    """The repository holding cwd, else the repositories directly inside it."""
    root = ks.find_repo(cwd)
    if root:
        return [root]
    try:
        names = sorted(os.listdir(cwd))
    except OSError:
        return []
    kids = (os.path.join(cwd, n) for n in names)
    return [os.path.realpath(k) for k in kids if os.path.exists(os.path.join(k, ".git"))][:MAX_REPOS]


def report(root):
    """One line about a repository, or None."""
    try:
        if ks.refusal(root) or not ks.ok(root, "config", "--get", "remote.origin.url"):
            return None
        # --refmap= : only remote-tracking refs move, whatever the config says.
        fetched = ks.ok(root, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "--refmap=",
                        "origin", "+refs/heads/*:refs/remotes/origin/*", timeout=FETCH_TIMEOUT)
        code, out, _ = ks.run_git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
        branch = out.decode("utf-8", "replace").strip() if code == 0 else ""
        default = kg.default_branch(root)
        facts = []
        if branch:
            remote = "origin/" + branch
            own = ks.ok(root, "rev-parse", "--verify", "--quiet", "refs/remotes/" + remote)
            if not own:
                remote = "origin/" + default
            if own or ks.ok(root, "rev-parse", "--verify", "--quiet", "refs/remotes/" + remote):
                behind, ahead = (int(x) for x in ks.git(
                    root, "rev-list", "--left-right", "--count", "refs/remotes/%s...HEAD" % remote).split())
                if behind and ahead and (own or branch == default):
                    facts.append("diverged from %s (ahead %d, behind %d)" % (remote, ahead, behind))
                elif behind:
                    facts.append("behind %s by %d" % (remote, behind))
            if branch == default:
                dirty = ks.git(root, "--no-optional-locks", "status", "--porcelain").splitlines()
                if dirty:
                    facts.append("uncommitted changes on the default branch (%d)" % len(dirty))
        if not fetched:
            facts.append("fetch failed, may be out of date")
        if not facts:
            return None
        return "- %s [%s]: %s" % (root, branch or "detached", "; ".join(facts))
    except Exception:
        return None


def unsigned(root):
    """root, if the draft autosave would fail there for lack of a git identity."""
    try:
        if ks.refusal(root) or not ks.ok(root, "config", "--get", "remote.origin.url"):
            return None
        return root if ks.missing_identity(root) else None
    except Exception:
        return None


def main():
    data = ks.read_input()
    ks.harden_environ()
    repos = repositories(data.get("cwd") or os.getcwd())
    with ThreadPoolExecutor(max_workers=10) as pool:
        lines = [x for x in pool.map(report, repos) if x]
        nameless = [x for x in pool.map(unsigned, repos) if x]
    if lines:
        print("nod sync check (nothing was pulled):")
        print("\n".join(lines))
    if nameless:
        print("nod WARNING: git has no identity (user.name / user.email), so commits fail and "
              "draft autosave saves nothing in:")
        print("\n".join("- " + root for root in nameless))
        print("Tell the user at the start of your first reply, in the user's language, and give them these commands to run "
              "once with their own values: git config --global user.name \"NAME\" and "
              "git config --global user.email \"EMAIL\". Do not change git settings yourself.")


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
    sys.exit(0)
