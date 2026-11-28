"""Small git helpers shared by the nod hook and the scripts in scripts/.

Only the standard library and the git command line are used, so the
scripts run the same in cloud sessions, on a Mac and on a server.
"""
import os
import re
import subprocess

# Files every topic writes to: only the main session (the coordinator)
# edits them, on the default branch (rule 15 in rules/RULES.md).
SHARED_FILES = (
    "docs/ROADMAP.md",
    "BACKLOG.md",
    "docs/BACKLOG.md",
)

# Old single-file logs, frozen since 2026-11-27: the decision and incident
# logs are one file per entry (docs/decisions/, docs/incidents/). A topic
# branch must not edit the archives either.
FROZEN_FILES = (
    "docs/DECISIONS.md",
    "docs/INCIDENTS.md",
)

MAX_FILE_BYTES = 5 * 1024 * 1024

# "=======" alone is also a Markdown heading underline, so only the
# opening and closing markers count.
CONFLICT_RE = re.compile(r"^(<{7}|>{7})( |$)")

SECRET_PATTERNS = [
    ("AWS key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("GitHub token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,}")),
    ("Anthropic key", re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}")),
    ("OpenAI key", re.compile(r"sk-(proj-)?[A-Za-z0-9]{32,}")),
    ("Google API key", re.compile(r"AIza[0-9A-Za-z_\-]{35}")),
    ("Slack token", re.compile(r"xox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("Telegram bot token", re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_\-]{33}\b")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]


def git(*args, cwd=None, check=False):
    """Run git and return stdout as text ('' on failure unless check)."""
    p = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=cwd, capture_output=True, text=True,
                       errors="replace")
    if check and p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or "git " + " ".join(args))
    return p.stdout if p.returncode == 0 else ""


def git_ok(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True).returncode == 0


def toplevel(cwd=None):
    return git("rev-parse", "--show-toplevel", cwd=cwd).strip()


def default_branch(cwd=None):
    ref = git("symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", cwd=cwd).strip()
    if ref:
        return ref.rsplit("/", 1)[-1]
    for name in ("main", "master"):
        if git_ok("rev-parse", "--verify", "--quiet", "origin/" + name, cwd=cwd) or \
           git_ok("rev-parse", "--verify", "--quiet", name, cwd=cwd):
            return name
    return "main"


def base_ref(cwd=None):
    """origin/<default> if it exists, else the local default branch."""
    d = default_branch(cwd)
    if git_ok("rev-parse", "--verify", "--quiet", "origin/" + d, cwd=cwd):
        return "origin/" + d
    return d


def current_branch(cwd=None):
    return git("branch", "--show-current", cwd=cwd).strip()


def is_shared(path):
    return path in SHARED_FILES


def is_frozen(path):
    return path in FROZEN_FILES


def find_secrets(text):
    found = []
    for name, rx in SECRET_PATTERNS:
        if rx.search(text):
            found.append(name)
    return found


def conflict_lines(text):
    return [i + 1 for i, line in enumerate(text.splitlines()) if CONFLICT_RE.match(line)]


def added_lines(diff_text):
    """Lines added by a unified diff, grouped by file: {path: [line, ...]}."""
    out, path = {}, None
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            p = line[4:].rstrip("\t")
            path = p[2:] if p.startswith("b/") else None
            if path is not None:
                out.setdefault(path, [])
        elif line.startswith("+") and path is not None:
            out[path].append(line[1:])
    return out


def read_file(root, path, limit=MAX_FILE_BYTES):
    full = os.path.join(root, path)
    try:
        if not os.path.isfile(full) or os.path.getsize(full) > limit:
            return None
        with open(full, "rb") as f:
            data = f.read()
    except OSError:
        return None
    if b"\0" in data[:8000]:
        return None  # binary
    return data.decode("utf-8", "replace")


def file_size(root, path):
    try:
        return os.path.getsize(os.path.join(root, path))
    except OSError:
        return 0


# --- parallel work (kit-overlap, kit-hotspots, kit-check-conflicts --pairs) ---

def merge_conflicts(a, b, cwd=None):
    """Files that conflict when merging b into a (in memory, nothing is
    touched): [] = clean, None = git can't tell (unknown ref, git < 2.38)."""
    p = subprocess.run(["git", "-c", "core.quotepath=false", "merge-tree", "--write-tree",
                        "--name-only", "--no-messages", a, b],
                       cwd=cwd, capture_output=True, text=True, errors="replace")
    if p.returncode == 0:
        return []
    if p.returncode == 1:
        return [x for x in p.stdout.splitlines()[1:] if x]
    return None


def unmerged_branches(cwd=None):
    """Branches (local and origin/*) with commits not in the default branch,
    newest first: [(ref, short_name, ahead)]. Local and remote copies of one
    branch are listed once (the newer ref wins)."""
    base = base_ref(cwd)
    default = default_branch(cwd)
    refs = git("for-each-ref", "--sort=-committerdate", "--format=%(refname:short)",
               "refs/heads", "refs/remotes/origin", cwd=cwd).split()
    seen, out = set(), []
    for name in refs:
        short = name[len("origin/"):] if name.startswith("origin/") else name
        if short in (default, "HEAD", "origin") or short in seen:
            continue
        seen.add(short)
        ahead = git("rev-list", "--count", base + ".." + name, cwd=cwd).strip()
        if not (ahead.isdigit() and int(ahead) > 0):
            continue
        if adds_nothing(base, name, cwd):
            continue  # squash-merged or reverted: merging it changes nothing
        out.append((name, short, int(ahead)))
    return out


def adds_nothing(base, branch, cwd=None):
    """True when merging branch into base would leave base's tree as is
    (e.g. the branch was squash-merged)."""
    p = subprocess.run(["git", "merge-tree", "--write-tree", "--no-messages", base, branch],
                       cwd=cwd, capture_output=True, text=True)
    if p.returncode != 0:
        return False
    merged = p.stdout.split("\n", 1)[0].strip()
    return merged and merged == git("rev-parse", base + "^{tree}", cwd=cwd).strip()


def changed_files(branch, cwd=None):
    """Files a branch changed since it left the default branch."""
    mb = git("merge-base", base_ref(cwd), branch, cwd=cwd).strip()
    if not mb:
        return []
    return [x for x in git("diff", "--name-only", mb, branch, cwd=cwd).splitlines() if x]


HOT_HEADING_RE = re.compile(r"^#{2,4}\s+Hot files\b", re.I)
HOT_ITEM_RE = re.compile(r"^\s*[-*]\s+`([^`]+)`")


def hot_files(root):
    """Hot files listed in the project's CLAUDE.md under a '## Hot files'
    heading, one per bullet: "- `web/index.html` — note". Globs allowed."""
    text = read_file(root, "CLAUDE.md") or ""
    out, inside = [], False
    for line in text.splitlines():
        if HOT_HEADING_RE.match(line):
            inside = True
            continue
        if inside and line.startswith("#"):
            break
        if inside:
            m = HOT_ITEM_RE.match(line)
            if m:
                out.append(m.group(1).strip())
    return out


def path_matches(path, pattern):
    """A path matches a planned/hot entry: exact, glob, or directory prefix
    ("db/migrations/" or "db/migrations")."""
    import fnmatch
    pattern = pattern.strip()
    if not pattern:
        return False
    if any(c in pattern for c in "*?["):
        return fnmatch.fnmatch(path, pattern)
    p = pattern.rstrip("/")
    return path == p or path.startswith(p + "/")


def entries_overlap(a, b):
    """Two planned entries (paths, dirs or globs) may touch the same file."""
    import fnmatch
    if path_matches(a, b) or path_matches(b, a):
        return True
    if any(c in a for c in "*?[") and any(c in b for c in "*?["):
        # Two globs: overlap if their fixed directory parts nest.
        da = a.split("*")[0].rsplit("/", 1)[0]
        db = b.split("*")[0].rsplit("/", 1)[0]
        if not (da == db or da.startswith(db + "/") or db.startswith(da + "/")):
            return False
        # Same folder: different fixed endings (web/*.css vs web/*.js) can't meet.
        ea, eb = a.rsplit("*", 1)[1], b.rsplit("*", 1)[1]
        if "/" not in ea + eb and ea and eb and not (ea.endswith(eb) or eb.endswith(ea)):
            return False
        return True
    return False
