#!/usr/bin/env python3
"""PreToolUse hook (Bash, PowerShell): quality gates before `git commit` and
`git push`.

Blocks (exit code 2, reason on stderr for the model) when the changes:
  1. add merge-conflict markers (<<<<<<< / >>>>>>>);
  2. add something that looks like a key, token or private key;
  3. change shared files (roadmap, backlog) or the frozen log archives outside the default
     branch (rule 15: one writer);
  4. add a file larger than 5 MB.
Also blocks a commit chained after a command that can create conflicts
(`git merge`, `git apply -3`, ...): the hook runs before the whole command,
so those markers don't exist yet when it looks.

Escape hatch, only when the user allowed it: put KIT_ALLOW=<gate>[,<gate>]
in the command (gates: conflict, secret, shared, size, chain), e.g.
`KIT_ALLOW=size git commit -m ...`. In PowerShell:
`git commit -m ... # KIT_ALLOW=size` or `$env:KIT_ALLOW='size'; git commit ...`.

The command is read as text, best effort: wrappers (`env`, `command`, `sudo`,
`time`, `if ... then`), `git.exe` / full paths and one level of nested shell
(`bash -c`, `cmd /c`, `powershell -Command`, `Start-Process git`) are seen.
Git run from inside a script file, in a folder named by a variable, or built
by string tricks (`eval`, `$(...)`, aliases) is not.

Any internal error lets the command through (a broken gate must never stop
work) but says so to Claude on stdout as a systemMessage.
"""
import json
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "lib"))
import kitgit as kg  # noqa: E402

SHARED_LINES = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "kit-shared-lines"))
# Paths that must not exist in a plugin (glob relative to the repo root -> why).
FORBIDDEN_PATHS = {
    "plugins/*/bin": "claude.ai-hosted plugins may not ship a top-level bin/ (the marketplace sync "
                     "skips such a plugin); put executables in scripts/ and call them by path",
}
ALLOW_RE = re.compile(r"KIT_ALLOW=([a-z,]+)")
QUOTED_RE = re.compile(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"")
SPLIT_RE = re.compile(r"&&|\|\||[;|\n]")
ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# PowerShell: the escape hatch as a variable, `$x = ` before a command, the
# ways to name git and to change folder.
PS_ALLOW_RE = re.compile(r"\$(?i:env:KIT_ALLOW)\s*=\s*['\"]([a-z,]+)['\"]")
PS_ASSIGN_RE = re.compile(r"^\$[\w:]+\+?=")
GH_RE = re.compile(r"(^|[\\/])gh(\.exe)?$", re.I)
PS_GIT_RE = re.compile(r"(^|[\\/])git(\.exe|\.cmd)?$", re.I)  # git by its basename, used for both shells
# Bash: words skipped before the command, and wrappers that may take options first.
SH_SKIP = {"if", "then", "elif", "else", "do", "while", "until", "!", "{", "(", "time", "command", "exec", "nohup"}
# and, per wrapper, the short options that take a value.
SH_WRAP = {"sudo": "CDghpRrTtUu", "env": "Cu", "nice": "n", "timeout": "ks"}
HEREDOC_RE = re.compile(r"""(?<!<)<<-?[ \t]*(['"]?)([\w.-]+)\1([^\n]*)\n.*?^\t*\2[ \t]*$""", re.S | re.M)
# Nested shells: `bash -c "<text>"`, `cmd /c <rest>`, `pwsh -Command <rest>`.
SHELL_RE = re.compile(r"(^|[\\/])(ba|da|z|k)?sh(\.exe)?$", re.I)
CMD_RE = re.compile(r"(^|[\\/])cmd(\.exe)?$", re.I)
PWSH_RE = re.compile(r"(^|[\\/])(powershell|pwsh)(\.exe)?$", re.I)
PS_START = {"start-process", "start", "saps"}
PS_START_OPTS = {"-argumentlist", "-filepath", "-wait", "-nonewwindow", "-passthru"}
PS_CD = {"cd", "chdir", "sl", "set-location", "pushd", "push-location"}
PS_POPD = {"popd", "pop-location"}
# PowerShell reads typographic quotes as quotes too.
PS_SINGLE = "'‘’‚‛"
PS_DOUBLE = '"“”„'
# Commands after which a folder missing now may exist by the time it is used.
PS_MKDIR = {"mkdir", "md", "ni", "new-item"}
GIT_MKDIR = {"clone", "init", "worktree"}
# Commands that can leave conflict markers in files.
CONFLICTING = {"merge", "pull", "cherry-pick", "rebase", "am", "revert"}


def git_call(words):
    """For a segment starting with git: (subcommand, args, -C dir)."""
    i, cdir = 1, None
    while i < len(words):
        w = words[i]
        if w in ("-c", "-C", "--git-dir", "--work-tree", "--namespace"):
            if w == "-C" and i + 1 < len(words):
                cdir = words[i + 1]
            i += 2
            continue
        if w.startswith("-"):
            i += 1
            continue
        return w, words[i + 1:], cdir
    return None, [], cdir


def sh_segments(cmd):
    """A Bash command as simple commands, each a list of words."""
    # Drop heredoc bodies, join continued lines, then split into simple
    # commands; quoted text (commit messages, PR bodies) stays inside its word.
    # shlex eats the newline that ends a comment, so every newline is doubled.
    body = HEREDOC_RE.sub(r"\3", cmd)
    body = re.sub(r"\\\r?\n", " ", body).replace("\n", "\n\n")
    segments = []
    try:
        lex = shlex.shlex(body, posix=True, punctuation_chars="();<>|&\n")
        lex.whitespace = " \t\r"
        lex.whitespace_split = True
        words, outer = [], []
        for tok in lex:
            if not tok or not set(tok) <= set("();<>|&\n"):
                words.append(tok)
                continue
            for c in tok:
                if c == "(":  # `$(...)` is a command of its own, then the outer one goes on
                    inside = bool(words) and words[-1].endswith("$")
                    outer.append(words if inside else [])
                    if not inside:
                        segments.append(words)
                    words = []
                else:
                    segments.append(words)
                    words = outer.pop() if c == ")" and outer else []
        segments.append(words)
    except ValueError:  # unbalanced quotes: fall back to a rough split
        body = QUOTED_RE.sub("''", body)
        segments = [seg.split() for seg in SPLIT_RE.split(body)]
    return segments


def ps_segments(cmd):
    """The same for PowerShell: backslash is an ordinary character, backtick
    escapes (and continues a line), `{ }` hold commands, and the text of
    quotes, here-strings and comments is never read as a command."""
    segments, words, word = [], [], None
    i, n = 0, len(cmd)
    while i < n:
        c = cmd[i]
        if word is None and (c == "#" or cmd.startswith("<#", i)):
            mark = "\n" if c == "#" else "#>"
            end = cmd.find(mark, i + 1)
            i = n if end < 0 else end + (0 if c == "#" else 2)
            continue
        here = re.compile(r"@(['\"])[ \t\r]*\n").match(cmd, i) if word is None and c == "@" else None
        if here:  # @'<newline> ... <newline>'@
            close = cmd.find("\n" + here.group(1) + "@", here.end() - 1)
            word = cmd[here.end():] if close < 0 else cmd[here.end():close]
            i = n if close < 0 else close + 3
        elif c == "`":
            after = cmd[i + 1:i + 3]
            if after.startswith(("\n", "\r\n")):  # the line goes on
                if word is not None:
                    words.append(word)
                    word = None
                i += 3 if after == "\r\n" else 2
            else:
                word = (word or "") + after[:1]
                i += 2
        elif c in PS_SINGLE or c in PS_DOUBLE:
            quotes = PS_SINGLE if c in PS_SINGLE else PS_DOUBLE
            text, i = [], i + 1
            while i < n:
                if cmd[i] in quotes:
                    if i + 1 >= n or cmd[i + 1] not in quotes:  # a doubled quote is one quote
                        break
                    i += 1
                elif cmd[i] == "`" and quotes == PS_DOUBLE:
                    i += 1
                text.append(cmd[i:i + 1])
                i += 1
            word = (word or "") + "".join(text)
            i += 1
        elif c == "{" and word and word[-1] in "@$":  # stash@{0}, ${name}
            end = cmd.find("}", i)
            end = n - 1 if end < 0 else end
            word += cmd[i:end + 1]
            i = end + 1
        elif c in " \t\r;|&(){}\n":
            if word is not None:
                words.append(word)
                word = None
            if c not in " \t\r":
                segments.append(words)
                words = []
            i += 1
        else:
            word = (word or "") + c
            i += 1
    if word is not None:
        words.append(word)
    segments.append(words)
    return segments


def ps_command(words):
    """The words of a PowerShell command without a leading `$x = `."""
    while words and words[0].startswith("$"):
        if len(words) > 1 and words[1] in ("=", "+="):
            words = words[2:]
            continue
        m = PS_ASSIGN_RE.match(words[0])
        if not m:
            break
        rest = words[0][m.end():]
        words = ([rest] if rest else []) + words[1:]
    return words


def ps_cd_target(args):
    """The folder in `Set-Location [-Path|-LiteralPath] <folder>`, or None."""
    skip = False
    for a in args:
        if skip:
            skip = False
        elif a.startswith("-"):
            name, colon, value = a.partition(":")
            if colon and name.lower() in ("-path", "-literalpath") and value:
                return value
            skip = name.lower() == "-stackname"
        else:
            return a
    return None


def native_path(path):
    """Git Bash spells drive C: as /c/; Python on Windows needs C:/."""
    m = re.match(r"^/([A-Za-z])(/.*)?$", path) if os.name == "nt" else None
    return "%s:%s" % (m.group(1), m.group(2) or "/") if m else path


def sh_unwrap(words):
    """A Bash segment without leading keywords (`if`, `then`, `{`, `!`), wrappers (`time`, `command`,
    `env -i VAR=1`, `sudo -n`) and `VAR=value` words."""
    while words:
        base = os.path.basename(words[0]).lower()
        if words[0] in SH_SKIP or ASSIGN_RE.match(words[0]) or base in SH_SKIP:
            words = words[1:]
        elif base in SH_WRAP:
            words = words[1:]
            while words and (words[0].startswith("-") or ASSIGN_RE.match(words[0])):
                valued = len(words[0]) == 2 and words[0][1] in SH_WRAP[base]
                words = words[2 if valued else 1:]
            if base == "timeout":  # the duration
                words = words[1:]
        else:
            break
    return words


def nested_shell(words):
    """For `bash -c <text>`, `cmd /c <rest>`, `pwsh -Command <rest>`: (words after the option, the inner
    command is PowerShell), else None. The rest is one word (a quoted line) or a simple command."""
    shell, cmd, pwsh = (r.search(words[0]) for r in (SHELL_RE, CMD_RE, PWSH_RE))
    for i, w in enumerate(words[1:], 1) if shell or cmd or pwsh else ():
        lw = w.lower()
        if shell and re.fullmatch(r"-[a-z]*c[a-z]*", w) or cmd and lw in ("/c", "/k", "/r") or \
                pwsh and len(lw) > 1 and "-command".startswith(lw):
            return words[i + 1:], not shell
        if not w.startswith(("-", "/")):
            break
    return None


def parse(cmd, cwd, powershell=False, depth=0):
    """Git calls in a shell command: list of (sub, args, dir). A `gh` call is ("gh", args, dir)."""
    return parse_segments((ps_segments if powershell else sh_segments)(cmd), cwd, powershell, depth)


def parse_segments(segments, cwd, powershell, depth):
    spelled = (lambda p: p) if powershell else native_path

    def join(base, path):
        return os.path.normpath(os.path.join(base, spelled(os.path.expanduser(path))))

    calls, cur, stack, may_create = [], cwd, [], False
    for words in segments:
        words = ps_command(words) if powershell else sh_unwrap(words)
        if not words:
            continue
        name = words[0].lower() if powershell else words[0]
        nested = nested_shell(words)
        if nested:  # one level of nesting is enough; it runs in the folder tracked so far
            rest, ps = nested
            if rest and depth < 1:
                calls += parse(rest[0], cur, ps, depth + 1) if len(rest) == 1 else \
                    parse_segments([rest], cur, ps, depth + 1)
            continue
        if powershell and name in PS_START and len(words) > 1:  # Start-Process git -ArgumentList a,b
            rest = [x for w in words[1:] if w.lower() not in PS_START_OPTS for x in w.split(",") if x]
            if rest and PS_GIT_RE.search(rest[0]):
                words, name = rest, rest[0].lower()
        if powershell and name in PS_CD:
            if name in ("pushd", "push-location"):
                stack.append(cur)
            target = ps_cd_target(words[1:])
            if target:
                new = join(cur, target)
                # A failed Set-Location doesn't stop the command: what follows
                # runs in the old folder. A `$variable` we simply can't know.
                if may_create or "$" in target or os.path.isdir(new):
                    cur = new
        elif powershell and name in PS_POPD:
            cur = stack.pop() if stack else cur
        elif powershell and name in PS_MKDIR:
            may_create = True
        elif name == "cd" and len(words) > 1:
            cur = join(cur, words[1])
        elif PS_GIT_RE.search(words[0]):
            sub, args, cdir = git_call(words)
            if sub:
                may_create = may_create or sub in GIT_MKDIR
                calls.append((sub, args, join(cur, cdir) if cdir else cur))
        elif GH_RE.search(words[0]):
            calls.append(("gh", words[1:], cur))
    return calls


def changes_for_commit(root, scope):
    """What the commit will contain. scope: 'index', 'tracked' (commit -a)
    or 'all' (after git add -A / add .)."""
    names = {x for x in kg.git("diff", "--cached", "--name-only", "--diff-filter=d", cwd=root).splitlines() if x}
    has_head = kg.git_ok("rev-parse", "--verify", "--quiet", "HEAD", cwd=root)
    if scope == "index":
        diff = kg.git("diff", "--cached", "-U0", "--no-color", cwd=root)
    else:
        names |= {x for x in kg.git("diff", "--name-only", "--diff-filter=d", cwd=root).splitlines() if x}
        diff = kg.git("diff", "HEAD", "-U0", "--no-color", cwd=root) if has_head else \
            kg.git("diff", "--cached", "-U0", "--no-color", cwd=root)
    added = kg.added_lines(diff)
    if scope == "all":
        for path in kg.git("ls-files", "--others", "--exclude-standard", cwd=root).splitlines():
            names.add(path)
            text = kg.read_file(root, path)
            if text is not None:
                added[path] = text.splitlines()

    def content(path):
        if scope == "index":
            text = kg.git("show", ":" + path, cwd=root)
            return text if "\0" not in text[:8000] else None
        return kg.read_file(root, path)

    def size(path):
        if scope == "index":
            out = kg.git("cat-file", "-s", ":" + path, cwd=root).strip()
            return int(out) if out.isdigit() else 0
        return kg.file_size(root, path)

    def old_size(path):
        out = kg.git("cat-file", "-s", "HEAD:" + path, cwd=root).strip() if has_head else ""
        return int(out) if out.isdigit() else 0

    return names, added, content, size, old_size


def changes_for_push(root):
    """Files changed by the commits that are about to be pushed."""
    base = kg.base_ref(root)
    if kg.current_branch(root) == kg.default_branch(root):
        start = base
    else:
        start = kg.git("merge-base", base, "HEAD", cwd=root).strip() or base
    rng = start + "..HEAD"
    names = {x for x in kg.git("diff", "--name-only", "--diff-filter=d", rng, cwd=root).splitlines() if x}
    added = kg.added_lines(kg.git("diff", "-U0", "--no-color", rng, cwd=root))

    def content(path):
        text = kg.git("show", "HEAD:" + path, cwd=root)
        return text if "\0" not in text[:8000] else None

    def size(path):
        out = kg.git("cat-file", "-s", "HEAD:" + path, cwd=root).strip()
        return int(out) if out.isdigit() else 0

    def old_size(path):
        out = kg.git("cat-file", "-s", start + ":" + path, cwd=root).strip()
        return int(out) if out.isdigit() else 0

    return names, added, content, size, old_size


def shared_changed(root, names, content, test=None):
    """Shared files (or, with `test`, frozen ones) whose new content differs from where the branch left
    the default branch and from the default branch now (restoring either
    version passes)."""
    branch = kg.current_branch(root)
    if not branch or branch == kg.default_branch(root):
        return [], branch
    base = kg.base_ref(root)
    mb = kg.git("merge-base", base, "HEAD", cwd=root).strip()
    bad = []
    test = test or kg.is_shared
    for p in sorted(n for n in names if test(n)):
        new = content(p) or ""
        if mb and new == kg.git("show", "%s:%s" % (mb, p), cwd=root):
            continue  # same as where the branch started
        if new == kg.git("show", "%s:%s" % (base, p), cwd=root):
            continue  # same as the default branch now: merges cleanly
        bad.append(p)
    return bad, branch


def deleted_names(root, action, scope):
    """Files the commit or push deletes (the other gates skip them)."""
    if action == "commit":
        out = kg.git("diff", "--cached", "--name-only", "--diff-filter=D", cwd=root)
        if scope != "index":
            out += kg.git("diff", "--name-only", "--diff-filter=D", cwd=root)
    else:
        base = kg.base_ref(root)
        start = base if kg.current_branch(root) == kg.default_branch(root) else \
            (kg.git("merge-base", base, "HEAD", cwd=root).strip() or base)
        out = kg.git("diff", "--name-only", "--diff-filter=D", start + "..HEAD", cwd=root)
    return {x for x in out.splitlines() if x}


def check(root, action, scope, allowed):
    if action == "commit":
        names, added, content, size, old_size = changes_for_commit(root, scope)
    else:
        names, added, content, size, old_size = changes_for_push(root)
    log_names = names | deleted_names(root, action, scope)
    problems = []

    if "conflict" not in allowed:
        bad = []
        for path in sorted(names):
            lines = kg.conflict_lines("\n".join(added.get(path, [])))
            if lines:
                bad.append(path)
        if not bad and action == "commit":  # unresolved files in the index
            bad = [x for x in kg.git("diff", "--name-only", "--diff-filter=U", cwd=root).splitlines() if x]
        if bad:
            problems.append("merge-conflict markers in: " + ", ".join(bad[:10]) +
                            ". Resolve the conflict and remove the markers first.")

    if "secret" not in allowed:
        bad = []
        for path, lines in added.items():
            kinds = kg.find_secrets("\n".join(lines))
            if kinds:
                bad.append("%s (%s)" % (path, ", ".join(kinds)))
        if bad:
            problems.append("possible secrets added in: " + ", ".join(bad[:10]) +
                            ". Secrets never go into a repository (rule 13); move them to "
                            "environment secrets and remove them from the change.")

    if "shared" not in allowed:
        bad, branch = shared_changed(root, log_names, content)
        if bad:
            problems.append("shared files changed in topic branch '%s': %s. They are edited only "
                            "on the default branch (rule 15; T3 mode: rule 12). Run `python3 %s` to "
                            "print the lines (send them to the main session; in T3 mode commit them to the "
                            "default branch yourself), then `python3 %s "
                            "--restore` and commit (or `git checkout $(git merge-base %s HEAD) -- <files>`)."
                            % (branch, ", ".join(bad), SHARED_LINES, SHARED_LINES, kg.base_ref(root)))

    if "shared" not in allowed:
        bad, branch = shared_changed(root, log_names, content, kg.is_frozen)
        if bad:
            problems.append("frozen archive edited in topic branch '%s': %s. These logs are archives: "
                            "write a new file in docs/decisions/ or docs/incidents/ instead (rule 15). "
                            "To undo: `git checkout $(git merge-base %s HEAD) -- <files>`."
                            % (branch, ", ".join(bad), kg.base_ref(root)))

    if "forbidden" not in allowed:
        bad = []
        for pattern, why in FORBIDDEN_PATHS.items():
            hits = [x for x in kg.git("ls-files", "--", pattern + "/*", cwd=root).splitlines() if x]
            if hits:  # tracked or staged files only: untracked/ignored dirs never ship
                bad.append("%s (%s)" % (hits[0], why))
        if bad:
            problems.append("forbidden path in the repository: " + "; ".join(bad))

    if "size" not in allowed:
        bad = ["%s (%.1f MB)" % (p, size(p) / 1048576) for p in sorted(names)
               if size(p) > kg.MAX_FILE_BYTES and old_size(p) <= kg.MAX_FILE_BYTES]
        if bad:
            problems.append("files larger than 5 MB: " + ", ".join(bad[:10]) +
                            ". Large files bloat the repository forever; ask the user first.")
    return problems


def main():
    try:
        data = json.load(sys.stdin)
        cmd = (data.get("tool_input") or {}).get("command") or ""
        if "git" not in cmd.lower():
            return 0
        cwd = data.get("cwd") or os.getcwd()
        powershell = data.get("tool_name") == "PowerShell"
        calls = parse(cmd, cwd, powershell)
        if not any(sub in ("commit", "push") for sub, _, _ in calls):
            return 0
        m = ALLOW_RE.search(cmd) or (PS_ALLOW_RE.search(cmd) if powershell else None)
        allowed = set(m.group(1).split(",")) if m else set()

        problems, done, staged_all, risky = [], [], set(), None
        for sub, args, d in calls:
            # A folder we cannot resolve skips this call only, not the others.
            root = kg.toplevel(d) if os.path.isdir(d) else ""
            if not root:
                continue
            if sub == "add" and any(a in ("-A", "--all", ".", ":/") for a in args):
                staged_all.add(root)
            if sub in CONFLICTING or (sub == "apply" and any(a in ("-3", "--3way") for a in args)) \
                    or (sub == "stash" and args[:1] in (["pop"], ["apply"])):
                risky = "git " + sub
            if sub not in ("commit", "push"):
                continue
            if sub == "commit" and risky and "chain" not in allowed:
                problems.append("`git commit` runs in the same command after `%s`, which can leave "
                                "conflict markers this check cannot see yet. Run the commit as a "
                                "separate command after checking `git status`." % risky)
            if sub == "commit":
                scope = "all" if root in staged_all else \
                    "tracked" if any(a in ("-a", "--all") or re.fullmatch(r"-[a-zA-Z]*a[a-zA-Z]*", a)
                                     for a in args) else "index"
            else:
                scope = None
            for p in check(root, sub, scope, allowed):
                if p not in problems:
                    problems.append(p)
            done.append(sub)
        if not problems:
            return 0
        sys.stderr.write(
            "nod quality gate blocked this %s:\n- %s\n"
            "Fix the cause, then run the command again. Override a gate only with "
            "the user's explicit permission: KIT_ALLOW=<conflict|secret|shared|size|forbidden|chain> in the "
            "command (PowerShell: as a trailing comment, `# KIT_ALLOW=<gate>`). Tell the user plainly what "
            "was caught.\n"
            % (" and ".join(sorted(set(done))) or "command", "\n- ".join(problems)))
        return 2
    except Exception as e:  # never block work because the gate itself broke, but say so (ASCII-escaped JSON)
        print(json.dumps({"systemMessage": "nod: the pre-commit check broke (%s), the command "
                          "was let through unchecked. Tell Claude about it." % type(e).__name__}))
        return 0


if __name__ == "__main__":
    sys.exit(main())
