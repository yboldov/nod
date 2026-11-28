"""Shared by the draft-autosave and sync-report hooks: which repositories a
hook may work on, how git is run there, and the per-session state files.

The hooks run by themselves, so they are stricter than a command typed on
purpose: no repository hooks, no repository-supplied programs, nothing in
folders that live services use, nothing owned by another user.
"""
import json
import os
import re
import signal
import subprocess
import sys
import tempfile

HOOKS_DIR = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HOOKS_DIR)
sys.path.insert(0, os.path.join(HOOKS_DIR, "..", "lib"))

# Used by live sites and the OpenClaw assistant on the server: the hooks do
# nothing there, not even a fetch.
PROTECTED_ROOTS = ("/data/projects", "/data/work")

# Applied to every git call: never run repository hooks or helper programs,
# never sign (it may prompt), never start background maintenance.
SAFE_CONFIG = (
    ("core.hooksPath", os.devnull),
    ("core.fsmonitor", "false"),
    ("core.quotepath", "false"),
    ("core.safecrlf", "false"),
    ("commit.gpgsign", "false"),
    ("push.gpgsign", "false"),
    ("gc.auto", "0"),
    ("maintenance.auto", "false"),
)

# Local settings that make git run a program or send data somewhere else.
BAD_KEY_RE = re.compile(
    r"^(filter\..+\.(clean|smudge|process)|core\.(sshcommand|gitproxy|askpass|alternaterefscommand)"
    r"|diff\.external|diff\..+\.(command|textconv)|merge\..+\.driver|url\..+\.(insteadof|pushinsteadof)"
    r"|remote\..+\.(receivepack|uploadpack|vcs|mirror))$", re.I | re.S)


class GitError(RuntimeError):
    pass


def read_input():
    """The JSON a hook gets on stdin ({} if there is none)."""
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    except (ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def harden_environ():
    """Make every later git call in this process (also gates.py's helpers) safe."""
    env = os.environ
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE"):
        env.pop(key, None)
    count = env.get("GIT_CONFIG_COUNT", "")
    start = int(count) if count.isdigit() else 0
    for i, (key, value) in enumerate(SAFE_CONFIG):
        env["GIT_CONFIG_KEY_%d" % (start + i)] = key
        env["GIT_CONFIG_VALUE_%d" % (start + i)] = value
    env["GIT_CONFIG_COUNT"] = str(start + len(SAFE_CONFIG))
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"


def _kill(proc):
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass
    proc.kill()


def run_git(root, *args, timeout=30, env=None, data=None):
    """(exit code, stdout bytes, stderr text). 124 = timed out. Output goes to
    files, so a helper process left behind cannot keep the hook waiting."""
    cmd = ["git"]
    for key, value in SAFE_CONFIG:
        cmd += ["-c", "%s=%s" % (key, value)]
    cmd += list(args)
    full_env = dict(os.environ, **(env or {}))
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err, tempfile.TemporaryFile() as inp:
        if data:
            inp.write(data)
            inp.seek(0)
        proc = subprocess.Popen(cmd, cwd=root, env=full_env, stdin=inp, stdout=out, stderr=err,
                                start_new_session=os.name == "posix")
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill(proc)
            proc.wait()
            code = 124
        except BaseException:
            _kill(proc)
            raise
        out.seek(0)
        err.seek(0)
        return code, out.read(), err.read().decode("utf-8", "replace").strip()


def git(root, *args, **kw):
    """stdout as text; raises GitError when git fails."""
    code, out, err = run_git(root, *args, **kw)
    if code != 0:
        raise GitError("git %s: %s" % (args[0], "timed out" if code == 124 else (err.splitlines() or ["failed"])[-1]))
    return out.decode("utf-8", "surrogateescape")


def ok(root, *args, **kw):
    return run_git(root, *args, **kw)[0] == 0


def missing_identity(root):
    """True when git has no name or email to sign commits with here, so a
    commit would fail."""
    return not all(ok(root, "var", name) for name in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"))


def norm(path):
    return os.path.normcase(os.path.realpath(path))


def inside(path, root):
    p, r = norm(path), norm(root)
    return p == r or p.startswith(r.rstrip(os.sep) + os.sep)


def protected_roots():
    roots = list(PROTECTED_ROOTS) if os.name == "posix" else []
    # The variable can only add folders, never open a protected one.
    return roots + [p for p in os.environ.get("KIT_PROTECT_EXTRA", "").split(os.pathsep) if p]


def find_repo(path):
    """Top folder of the git work tree holding path, found without running git."""
    if not path:
        return None
    d = os.path.realpath(path)
    while True:
        if os.path.isdir(d) and os.path.exists(os.path.join(d, ".git")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def git_dirs(root):
    """(this work tree's git dir, the shared git dir), read from disk."""
    dot = os.path.join(root, ".git")
    gitdir = dot
    if os.path.isfile(dot):
        with open(dot, encoding="utf-8", errors="replace") as f:
            line = f.readline().strip()
        if not line.startswith("gitdir:"):
            raise GitError("unreadable .git file")
        gitdir = os.path.join(root, line[len("gitdir:"):].strip())
    common = gitdir
    pointer = os.path.join(gitdir, "commondir")
    if os.path.isfile(pointer):
        with open(pointer, encoding="utf-8", errors="replace") as f:
            common = os.path.join(gitdir, f.readline().strip())
    return os.path.realpath(gitdir), os.path.realpath(common)


def _bad_setting(root, config_file):
    code, out, _ = run_git(root, "config", "--file", config_file, "--includes", "-z", "--list", timeout=10)
    if code != 0:
        return "unreadable git config"
    for item in out.decode("utf-8", "replace").split("\0"):
        key, _, value = item.partition("\n")
        low = key.lower()
        if BAD_KEY_RE.match(key):
            return key
        if low.startswith("credential.") and low.endswith(".helper"):
            v = value.strip()
            # a shell snippet or a program path; or the assistant's own key file,
            # which git would rewrite with the wrong owner
            if v.startswith("!") or os.path.isabs(v) or "/data/" in v:
                return key
        if low.startswith("remote.") and low.endswith("url") and "::" in value.split("//")[0]:
            return key
    return None


def refusal(root):
    """Why a hook must leave this repository alone: None, 'protected',
    'owner' or 'config: <setting>'. Nothing from the repository is run."""
    try:
        gitdir, common = git_dirs(root)
        paths = [root, os.path.join(root, ".git"), gitdir, common]
        if any(inside(p, r) for p in paths for r in protected_roots()):
            return "protected"
        config = os.path.join(common, "config")
        if hasattr(os, "geteuid"):
            me = os.geteuid()
            for p in paths + [config, os.path.join(common, "objects")]:
                if os.stat(p).st_uid != me:
                    return "owner"
            if os.stat(config).st_mode & 0o002:
                return "owner"
        files = [config, os.path.join(gitdir, "config.worktree")]
        for f in files:
            if os.path.isfile(f):
                bad = _bad_setting(root, f)
                if bad:
                    return "config: " + bad
        top = git(root, "rev-parse", "--show-toplevel", timeout=10).strip()
        if norm(top) != norm(root):
            return "config: core.worktree"
    except (OSError, GitError):
        return "owner"
    return None


def local_remote(root, url):
    """The folder a remote address points to on this machine, or None for a
    network address (https://..., ssh://..., user@host:path)."""
    if url.lower().startswith("file://"):
        url = url[len("file://"):]
    elif "://" in url or (re.match(r"[^/\\]{2,}:", url) is not None):
        return None
    return os.path.join(root, os.path.expanduser(url))


# --- per-session state files in the temp folder --------------------------

def state_path(prefix, session_id):
    sid = re.sub(r"[^A-Za-z0-9._-]", "_", str(session_id or "unknown"))[:100]
    return os.path.join(tempfile.gettempdir(), prefix + sid)


def _open_own(path, flags):
    """Open a file in the shared temp folder only if it is ours (no symlinks,
    not planted by another user)."""
    fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)
    if hasattr(os, "geteuid") and os.fstat(fd).st_uid != os.geteuid():
        os.close(fd)
        raise OSError("state file belongs to another user: " + path)
    return fd


def read_state(path):
    try:
        with os.fdopen(_open_own(path, os.O_RDONLY), "rb") as f:
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def append_state(path, line):
    with os.fdopen(_open_own(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT), "ab") as f:
        f.write((line + "\n").encode("utf-8", "surrogateescape"))
