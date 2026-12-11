#!/usr/bin/env python3
"""Stop hook: after a reply, save a draft of the work and push it, only on
`claude/*` branches.

Repositories: those this session edited (see touched.py) plus the one holding
the current folder. The draft is built in a temporary index, so exactly what
was checked gets committed. Every commit that is about to leave the machine is
checked (keys, secret files, files over 5 MB, conflict markers, shared files,
forbidden paths); one problem means no commit and no push. Never on the
default branch, never forced, no repository hooks.

Exit 2 (message for Claude) only for a new problem and only when
stop_hook_active is false; everything else is a note for the user.
"""
import fnmatch
import hashlib
import json
import os
import re
import shutil
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import kitsafe as ks  # noqa: E402
import kitgit as kg  # noqa: E402
import gates  # noqa: E402
from touched import PREFIX as TOUCHED_PREFIX  # noqa: E402

# No repository is started after this many seconds: the hook is killed at 120,
# and a hard kill (always so on Windows) could leave git's index lock behind.
BUDGET = 60
LS_REMOTE_TIMEOUT = 10
PUSH_TIMEOUT = 20
MAX_NEW_FILES = 500
MAX_COMMITS = 100
SUBJECT = "draft: autosave"
NO_IDENTITY = ("%s: the draft was not saved or pushed: git has no identity (the name and email that sign every "
               "commit). Set it once, with your own name and email:\n"
               "  git config --global user.name \"NAME\"\n"
               "  git config --global user.email \"EMAIL\"\n"
               "The hook never changes the settings itself.")
IN_PROGRESS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply",
               "BISECT_LOG", "sequencer")
UNMERGED = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
NO_FILE = "000000"
GITLINK = "160000"
# On top of the gates' list: this push happens without anyone looking.
MORE_SECRETS = [
    ("npm token", re.compile(r"npm_[A-Za-z0-9]{36}")),
    ("npm registry login", re.compile(r"(^|:)_auth(Token)?=[^\s$]{8,}", re.M)),
    ("API key", re.compile(r"sk-(proj|svcacct|admin)-[A-Za-z0-9_\-]{40,}")),
    ("AWS secret key", re.compile(r"aws_secret_access_key[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9/+]{40}", re.I)),
]


class Result:
    def __init__(self):
        self.problems = []  # for Claude: nothing was saved or pushed
        self.notes = []     # for the user, shown once per session (in the user's language)


# --- what the user keeps in files that must not be pushed ----------------

def secret_file(path):
    name = path.rsplit("/", 1)[-1].lower()
    if any(w in name for w in ("example", "sample", "template", ".dist")):
        return False
    return (name == ".env" or name.startswith(".env.") or name.endswith(".env")
            or name in (".git-credentials", ".netrc", ".pypirc", ".pgpass", ".htpasswd", "credentials",
                        "kubeconfig", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")
            or name.endswith((".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".tfstate", ".tfstate.backup"))
            or re.fullmatch(r"\.?secrets?\.(ya?ml|json|toml|ini|txt)", name) is not None
            or (name.endswith(".json")
                and any(w in name for w in ("credentials", "client_secret", "service-account", "service_account"))))


def find_secrets(text):
    return kg.find_secrets(text) + [name for name, rx in MORE_SECRETS if rx.search(text)]


# --- checks on the commits about to be pushed ----------------------------

def diff_entries(root, old, new):
    """{path: (new mode, new blob, old blob or None)} between two trees."""
    out = ks.git(root, "diff-tree", "-r", "-z", "--no-renames", "--no-commit-id", old, new)
    parts, found = out.split("\0"), {}
    for meta, path in zip(parts[0::2], parts[1::2]):
        old_mode, new_mode, old_sha, new_sha = meta.lstrip(":").split()[:4]
        found[path] = (new_mode, new_sha, None if old_mode == NO_FILE else old_sha)
    return found


def blobs(root, shas):
    """({sha: size}, {sha: content, only for files up to the size limit})."""
    shas = sorted(set(shas))
    if not shas:
        return {}, {}
    ask = ("\n".join(shas) + "\n").encode()
    sizes = {}
    for line in ks.git(root, "cat-file", "--batch-check", data=ask).splitlines():
        f = line.split()
        if len(f) == 3 and f[2].isdigit():
            sizes[f[0]] = int(f[2])
    small = [s for s in shas if s in sizes and sizes[s] <= kg.MAX_FILE_BYTES]
    contents = {}
    if small:
        code, out, err = ks.run_git(root, "cat-file", "--batch", data=("\n".join(small) + "\n").encode())
        if code != 0:
            raise ks.GitError("git cat-file: " + err)
        pos = 0
        for sha in small:
            end = out.index(b"\n", pos)
            size = int(out[pos:end].split()[2])
            contents[sha] = out[end + 1:end + 1 + size]
            pos = end + 1 + size + 1
    if len(sizes) != len(shas):
        raise ks.GitError("some files cannot be read, so they cannot be checked")
    return sizes, contents


def lines_of(data):
    # NULs removed so UTF-16 files (Windows PowerShell's default) are read too.
    return data.replace(b"\0", b"").decode("utf-8", "replace").splitlines()


def scan(root, tip, commits, draft):
    """Problems in the commits [(sha, [parents])] that a push of tip would send."""
    secrets, names, big, markers, introduced = [], [], [], {}, set()
    empty = ks.git(root, "hash-object", "-t", "tree", "--stdin", data=b"").strip()
    for sha, parents in commits:
        where = "not committed yet" if sha == draft else "commit " + sha[:8]
        per_parent = [diff_entries(root, p, sha) for p in (parents or [empty])]
        # "Added by this commit" = differs from every parent (merges included).
        paths = set(per_parent[0]).intersection(*per_parent[1:])
        introduced |= paths
        changed = {}
        for path in paths:
            mode, new, _ = per_parent[0][path]
            if mode not in (NO_FILE, GITLINK):
                changed[path] = (new, [d[path][2] for d in per_parent if d[path][2]])
        sizes, contents = blobs(root, [s for new, olds in changed.values() for s in [new] + olds])
        message = ks.git(root, "cat-file", "commit", sha).partition("\n\n")[2]
        if find_secrets(message):
            secrets.append("message of %s" % where)
        for path, (new, olds) in sorted(changed.items()):
            if secret_file(path):  # new or changed
                names.append("%s (%s)" % (path, where))
            if sizes[new] > kg.MAX_FILE_BYTES:
                if all(sizes[o] <= kg.MAX_FILE_BYTES for o in olds):
                    big.append("%s (%.1f MB, %s)" % (path, sizes[new] / 1048576, where))
                continue
            before = set()
            for o in olds:
                before.update(lines_of(contents[o]) if o in contents else [])
            added = [x for x in lines_of(contents[new]) if x not in before]
            kinds = find_secrets("\n".join(added)) + find_secrets(path)
            if kinds:
                secrets.append("%s (%s, %s)" % (path, ", ".join(sorted(set(kinds))), where))
            hits = [x for x in added if kg.CONFLICT_RE.match(x)]
            if hits and b"\0" not in contents[new][:8000]:
                markers.setdefault(path, set()).update(hits)

    def content(path):
        code, out, _ = ks.run_git(root, "show", "%s:%s" % (tip, path))
        return out.decode("utf-8", "replace") if code == 0 else ""

    problems = []
    unresolved = sorted(p for p, hits in markers.items() if hits & set(content(p).splitlines()))
    if unresolved:
        problems.append("merge-conflict markers in: " + ", ".join(unresolved[:10]))
    if secrets:
        problems.append("possible secrets in: " + ", ".join(secrets[:10]))
    if names:
        problems.append("files that usually hold secrets, added or changed (new ones: add to .gitignore): " + ", ".join(names[:10]))
    if big:
        problems.append("files larger than 5 MB: " + ", ".join(big[:10]))
    shared = gates.shared_changed(root, introduced, content)[0]
    if shared:
        problems.append("shared files changed on a topic branch (rule 15; they go to the default branch, "
                        "via the main session or, in T3 mode, by the thread itself): " + ", ".join(shared))
    frozen = gates.shared_changed(root, introduced, content, kg.is_frozen)[0]
    if frozen:
        problems.append("frozen archive edited on a topic branch (rule 15, write a new file in "
                        "docs/decisions/ or docs/incidents/): " + ", ".join(frozen))
    tracked = ks.git(root, "ls-tree", "-r", "-z", "--name-only", tip).split("\0")
    for pattern, why in gates.FORBIDDEN_PATHS.items():
        hits = [p for p in tracked if fnmatch.fnmatchcase(p, pattern + "/*")]
        if hits:
            problems.append("forbidden path %s (%s)" % (hits[0], why))
    return problems


# --- one repository ------------------------------------------------------

def push_options(root):
    """(extra options for git push, None) or (None, why not to push). A remote
    that is a folder on this machine would run its own hooks with our rights."""
    urls = ks.git(root, "remote", "get-url", "--push", "--all", "origin").splitlines()
    folders = [f for f in (ks.local_remote(root, u) for u in urls) if f]
    if not folders:
        return [], None
    if len(folders) != len(urls):
        return None, "several push addresses, both local and remote"
    for folder in folders:
        if any(ks.inside(folder, r) for r in ks.protected_roots()):
            return None, "the push address is a protected folder"
        if hasattr(os, "geteuid") and os.path.exists(folder) and os.stat(folder).st_uid != os.geteuid():
            return None, "the push address is another user's folder"
    return ["--receive-pack=git -c core.hooksPath=%s receive-pack" % os.devnull], None



def status(root):
    """[(XY, path)] of everything not committed; untracked files one by one."""
    out = ks.git(root, "--no-optional-locks", "status", "--porcelain", "-z", "--no-renames",
                 "--untracked-files=all", "--ignore-submodules=all")
    return [(x[:2], x[3:]) for x in out.split("\0") if x]


def outgoing(root, tip):
    out = ks.git(root, "rev-list", "--parents", "--max-count=%d" % (MAX_COMMITS + 1), tip,
                 "--not", "--remotes=origin")
    return [(f[0], f[1:]) for f in (line.split() for line in out.splitlines()) if f]


def new_large_files(root, entries):
    """Checked before staging, so a huge file is not even copied into git."""
    bad = []
    for _, path in entries:
        full = os.path.join(root, path)
        if os.path.islink(full) or not os.path.isfile(full) or os.path.getsize(full) <= kg.MAX_FILE_BYTES:
            continue
        code, out, _ = ks.run_git(root, "cat-file", "-s", "HEAD:" + path)
        if code != 0 or int(out) <= kg.MAX_FILE_BYTES:
            bad.append("%s (%.1f MB)" % (path, os.path.getsize(full) / 1048576))
    return bad


def commit_and_check(root, gitdir, branch, head, entries, session_id, result):
    """Build, check and record the draft. Returns the commit to push, or None.
    Holds git's own index lock meanwhile, so nothing else changes the index."""
    index = os.path.join(gitdir, "index")
    lock = index + ".lock"
    scratch = os.path.join(gitdir, "kit-autosave-index.%d" % os.getpid())
    try:
        os.close(os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
    except FileExistsError:
        return None  # another git command is working right now: next time
    locked = True
    try:
        if os.path.exists(index):
            shutil.copy2(index, scratch)
        env = {"GIT_INDEX_FILE": scratch}
        # Nested repositories (e.g. worktrees kept inside) are not part of this one.
        skip = [":(exclude,literal)" + p.rstrip("/") for xy, p in entries if xy == "??" and p.endswith("/")]
        ks.git(root, "add", "-A", "--", ".", *skip, env=env)
        tree = ks.git(root, "write-tree", env=env).strip()
        draft = None
        if tree != ks.git(root, "rev-parse", head + "^{tree}").strip():
            if ks.missing_identity(root):
                result.notes.append(NO_IDENTITY % root)
                return None
            message = ["-m", SUBJECT, "-m", "Session: %s" % session_id]
            draft = ks.git(root, "commit-tree", tree, "-p", head, *message).strip()
        tip = draft or head
        commits = outgoing(root, tip)
        if not commits:
            return None
        if len(commits) > MAX_COMMITS:
            result.problems.append("more than %d commits are not on GitHub: check and push by hand" % MAX_COMMITS)
            return None
        problems = scan(root, tip, commits, draft)
        if problems:
            result.problems += problems
            return None
        if draft:
            # The new index is ready before the branch moves; the branch moves
            # only if nobody else moved it meanwhile.
            shutil.copyfile(scratch, lock)
            shutil.copystat(scratch, lock)
            ks.git(root, "update-ref", "-m", "nod autosave", "refs/heads/" + branch, draft, head)
            try:
                os.replace(lock, index)
                locked = False
            except OSError:  # Windows: something else holds the index open
                os.remove(lock)
                locked = False
                ks.git(root, "reset", "--quiet")
        return tip
    finally:
        if os.path.exists(scratch):
            os.remove(scratch)
        if locked and os.path.exists(lock):
            os.remove(lock)


def handle(root, session_id):
    """(Result, branch) for one repository; silent when there is nothing to do."""
    result = Result()
    why = ks.refusal(root)
    if why:
        if why.startswith("config"):
            result.notes.append("The draft is not saved in %s: this folder's git config has an unsafe "
                                "entry (%s)." % (root, why.split(": ", 1)[1]))
        return result, ""
    gitdir, common = ks.git_dirs(root)
    code, out, _ = ks.run_git(root, "symbolic-ref", "--quiet", "HEAD")
    ref = out.decode("utf-8", "replace").strip()
    if code != 0 or not ref.startswith("refs/heads/"):
        return result, ""  # detached HEAD
    branch = ref[len("refs/heads/"):]
    if not ks.ok(root, "config", "--get", "remote.origin.url"):
        return result, branch
    if branch == kg.default_branch(root):
        if status(root):
            result.notes.append("%s: the default branch \"%s\" has uncommitted changes; drafts are not "
                                "made there." % (root, branch))
        return result, branch
    if not branch.startswith("claude/"):
        return result, branch
    if any(os.path.exists(os.path.join(gitdir, x)) for x in IN_PROGRESS):
        return result, branch
    if not ks.ok(root, "rev-parse", "--verify", "--quiet", "HEAD"):
        return result, branch
    head = ks.git(root, "rev-parse", "HEAD").strip()
    entries = status(root)
    if not entries and not outgoing(root, head):
        return result, branch

    attrs = kg.read_file(root, ".gitattributes") or ""
    if "filter=lfs" in attrs or os.path.isdir(os.path.join(common, "lfs")):
        result.notes.append("The draft is not saved in %s: the repository uses Git LFS." % root)
        return result, branch
    if any(line.startswith(GITLINK) for line in ks.git(root, "ls-files", "-s").splitlines()):
        result.notes.append("The draft is not saved in %s: the repository has submodules." % root)
        return result, branch
    unmerged = [p for xy, p in entries if xy in UNMERGED]
    if unmerged:
        result.problems.append("unresolved merge conflicts: " + ", ".join(unmerged[:10]))
        return result, branch
    new = [p for xy, p in entries if xy == "??"]
    if len(new) > MAX_NEW_FILES:
        result.problems.append("%d new files (over %d): add build or download folders to .gitignore, or commit "
                               "them yourself" % (len(new), MAX_NEW_FILES))
        return result, branch
    big = new_large_files(root, entries)
    if big:
        result.problems.append("files larger than 5 MB: " + ", ".join(big[:10]))
        return result, branch

    # The local idea of the default branch can be missing or old: ask GitHub.
    code, out, _ = ks.run_git(root, "ls-remote", "--symref", "origin", "HEAD", timeout=LS_REMOTE_TIMEOUT)
    if code == 0 and ("ref: refs/heads/%s\tHEAD" % branch) in out.decode("utf-8", "replace").splitlines():
        return result, branch
    options, why = push_options(root)
    if why:
        result.notes.append("The draft is not saved in %s: %s." % (root, why))
        return result, branch

    if entries:
        tip = commit_and_check(root, gitdir, branch, head, entries, session_id, result)
    else:
        commits = outgoing(root, head)
        if len(commits) > MAX_COMMITS:
            result.problems.append("more than %d commits are not on GitHub: check and push by hand" % MAX_COMMITS)
        else:
            result.problems += scan(root, head, commits, None)
        tip = None if result.problems else head
    if not tip:
        return result, branch

    # Exactly the checked commit, only to the branch of the same name, never forced.
    code, _, err = ks.run_git(root, "push", "--quiet", "--no-follow-tags", "--no-recurse-submodules", *options,
                              "origin", "%s:refs/heads/%s" % (tip, branch), timeout=PUSH_TIMEOUT)
    if code != 0:
        reason = "no answer within %d s" % PUSH_TIMEOUT if code == 124 else \
            "rejected, the branch on GitHub moved ahead" if "rejected" in err else "git error"
        result.notes.append("%s: the draft of branch %s was not pushed to GitHub (%s). It stayed on this computer."
                            % (root, branch, reason))
        return result, branch
    ks.run_git(root, "update-ref", "refs/remotes/origin/" + branch, tip)
    ks.run_git(root, "branch", "--quiet", "--set-upstream-to=origin/" + branch, branch)
    return result, branch


# --- the hook ------------------------------------------------------------

def repositories(data):
    state = ks.state_path(TOUCHED_PREFIX, data.get("session_id"))
    paths = ks.read_state(state).splitlines() + [data.get("cwd") or os.getcwd()]
    seen, out = set(), []
    for p in paths:
        root = ks.find_repo(p)
        if root and ks.norm(root) not in seen:
            seen.add(ks.norm(root))
            out.append(root)
    return out


def key(*parts):
    return hashlib.sha256("\n".join(parts).encode("utf-8", "replace")).hexdigest()[:16]


def main():
    data = ks.read_input()
    session_id = data.get("session_id") or "unknown"
    ks.harden_environ()
    deadline = time.monotonic() + BUDGET
    told_file = ks.state_path("kit-autosave-", session_id)
    told = set(ks.read_state(told_file).split())
    for_claude, for_user = [], []
    for root in repositories(data):
        if time.monotonic() > deadline:
            for_user.append((key("time", root), "%s: there was not enough time for the draft." % root))
            continue
        try:
            result, branch = handle(root, session_id)
        except Exception as e:  # one broken repository must not stop the others
            # Told once per distinct failure; numbers (process ids) don't make it new.
            failure = re.sub(r"\d+", "#", str(e))
            for_user.append((key("error", root, type(e).__name__, failure),
                             "%s: the draft was not saved, autosave failed (%s)." % (root, str(e)[:200])))
            continue
        for_user += [(key("note", root, branch, n), n) for n in result.notes]
        if result.problems:
            for_claude.append((key("problem", root, branch, *result.problems), root, branch, result.problems))

    fresh = [x for x in for_claude if "c" + x[0] not in told]
    if fresh and not data.get("stop_hook_active"):
        text = ["nod draft autosave saved and pushed NOTHING in:"]
        for k, root, branch, problems in fresh:
            text.append("%s [%s]\n- %s" % (root, branch, "\n- ".join(problems)))
            ks.append_state(told_file, "c" + k)
        text.append("Fix the cause (also in unpushed commits), then finish; never bypass the check. "
                    "Tell the user plainly, in the user's language, what was caught.")
        sys.stderr.write("\n".join(text + [n for _, n in for_user]) + "\n")
        return 2
    for k, root, branch, problems in for_claude:
        if "c" + k not in told:
            for_user.append((k, "%s [%s]: the draft was not saved or pushed: %s"
                             % (root, branch, "; ".join(problems))))
    show = [(k, n) for k, n in for_user if "u" + k not in told]
    if show:
        for k, _ in show:
            ks.append_state(told_file, "u" + k)
        print(json.dumps({"systemMessage": "nod: " + "\n".join(n for _, n in show)}))
    return 0


def _stop(*_):
    raise SystemExit(0)  # lets the finally blocks release the index lock


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _stop)
    try:
        sys.exit(main())
    except Exception:  # a broken hook must never stop work
        sys.exit(0)
