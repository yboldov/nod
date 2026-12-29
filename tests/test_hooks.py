"""End-to-end tests of the nod hooks: real git repositories in a
scratch folder, a local bare repository as "GitHub", hooks started through
hooks/run.sh with the same JSON Claude Code sends.

    python3 -m unittest discover -s tests

Fake keys are assembled at run time, so this file never contains one.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(REPO, "plugins", "nod")
HOOKS = os.path.join(PLUGIN, "hooks")
sys.path.insert(0, HOOKS)
import kitsafe  # noqa: E402
import gates  # noqa: E402

AWS = "AKIA" + "Q" * 16
GHP = "ghp_" + "a1" * 18
BRANCH = "claude/task"
HOOK_FILES = [p for p in glob.glob(os.path.join(HOOKS, "*")) + glob.glob(os.path.join(HOOKS, ".*"))
              if os.path.isfile(p)]


@unittest.skipUnless(shutil.which("sh") and shutil.which("git"), "needs sh and git")
class Base(unittest.TestCase):
    def setUp(self):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="kit-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.tmp = self.path("tmp")
        os.makedirs(self.tmp)
        gitconfig = self.path("gitconfig")
        with open(gitconfig, "w") as f:
            f.write("[user]\n\tname = Test\n\temail = test\n[init]\n\tdefaultBranch = main\n")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k not in (
            "EMAIL", "CLAUDE_CODE_PROJECTS_SESSION", "CLAUDE_CODE_ENTRYPOINT", "T3CODE_THREAD_ID")}
        self.env.update(HOME=self.dir, GIT_CONFIG_GLOBAL=gitconfig, GIT_CONFIG_NOSYSTEM="1",
                        TMPDIR=self.tmp, TEMP=self.tmp, TMP=self.tmp, CLAUDE_PLUGIN_ROOT=PLUGIN,
                        KIT_VERSION_URL="file:///nonexistent")
        self.session = "s-1"

    # helpers
    def path(self, *parts):
        return os.path.join(self.dir, *parts)

    def forget_identity(self):
        """No name or email from here on (and git may not guess them)."""
        with open(self.path("gitconfig"), "w") as f:
            f.write("[user]\n\tuseConfigOnly = true\n[init]\n\tdefaultBranch = main\n")

    def git(self, cwd, *args):
        p = subprocess.run(["git", *args], cwd=cwd, env=self.env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, "git %s: %s" % (" ".join(args), p.stderr))
        return p.stdout.strip()

    def write(self, repo, name, text, mode="w"):
        full = os.path.join(repo, name)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, mode) as f:
            f.write(text)
        return full

    def make(self, name, parent=None, branch=BRANCH):
        """A clone with one commit on main, on `branch`; returns (clone, remote)."""
        remote = self.path("remotes", name + ".git")
        repo = os.path.join(parent or self.path("work"), name)
        os.makedirs(remote)
        self.git(remote, "init", "--quiet", "--bare")
        os.makedirs(os.path.dirname(repo), exist_ok=True)
        self.git(self.dir, "clone", "--quiet", remote, repo)
        self.write(repo, "a.txt", "one\n")
        self.write(repo, "docs/ROADMAP.md", "plan\n")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "--quiet", "-m", "start")
        self.git(repo, "push", "--quiet", "origin", "main")
        self.git(repo, "remote", "set-head", "origin", "main")
        if branch != "main":
            self.git(repo, "checkout", "--quiet", "-b", branch)
        return repo, remote

    def hook(self, script, data, **env):
        data.setdefault("session_id", self.session)
        return subprocess.run(["sh", os.path.join(HOOKS, "run.sh"), script], input=json.dumps(data),
                              env=dict(self.env, **env), capture_output=True, text=True, timeout=120)


class CommitGates(Base):
    """What gates.py catches before `git commit` and `git push`."""

    def gate(self, repo, command="git commit -m x"):
        return self.hook("gates.py", {"tool_name": "Bash", "cwd": repo, "tool_input": {"command": command}})

    def blocked(self, repo, expect, command="git commit -m x"):
        p = self.gate(repo, command)
        self.assertEqual(p.returncode, 2, p.stderr + p.stdout)
        self.assertIn(expect, p.stderr)
        return p

    def test_keys_are_blocked_and_not_repeated(self):
        for i, key in enumerate((AWS, GHP)):
            for name in ("a.txt", "fresh.txt"):
                with self.subTest(key=key[:4], file=name):
                    repo, _ = self.make("k%d%s" % (i, name[0]))
                    self.write(repo, name, "x = %s\n" % key)
                    p = self.blocked(repo, "secrets", "git add -A && git commit -m x")
                    self.assertNotIn(key, p.stderr + p.stdout)

    def test_size_shared_conflict_and_forbidden(self):
        cases = (("big.bin", "x" * (5 * 1024 * 1024 + 1), "larger than 5 MB"),
                 ("docs/ROADMAP.md", "changed\n", "shared files"),
                 ("c.txt", "<" * 7 + " HEAD\n", "conflict markers"),
                 ("plugins/p/bin/x", "x\n", "forbidden path"))
        for i, (name, text, expect) in enumerate(cases):
            with self.subTest(name):
                repo, _ = self.make("c%d" % i)
                self.write(repo, name, text)
                self.git(repo, "add", "-A")
                self.blocked(repo, expect)

    def test_log_entries_pass(self):
        repo, _ = self.make("entry")
        self.write(repo, "docs/decisions/2026-11-27-x.md", "## Topic\n")
        self.write(repo, "docs/incidents/2026-11-27-y.md", "- something\n")
        self.git(repo, "add", "-A")
        p = self.gate(repo)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))

    def test_edit_and_deletion_of_archives_are_blocked(self):
        for i, name in enumerate(("docs/DECISIONS.md", "docs/INCIDENTS.md")):
            for delete in (False, True):
                with self.subTest(name, delete=delete):
                    repo, _ = self.make("gate%d%d" % (i, delete), branch="main")
                    self.write(repo, name, "archive\n")
                    self.git(repo, "add", "-A")
                    self.git(repo, "commit", "--quiet", "-m", "archive")
                    self.git(repo, "push", "--quiet", "origin", "main")
                    self.git(repo, "checkout", "--quiet", "-b", BRANCH)
                    if delete:
                        self.git(repo, "rm", "--quiet", name)
                    else:
                        self.write(repo, name, "archive\nmore\n")
                    self.git(repo, "add", "-A")
                    self.blocked(repo, "frozen archive")

    def test_push_is_checked_and_merging_main_is_not_a_shared_edit(self):
        repo, _ = self.make("upd")
        self.write(repo, "mine.txt", "m\n")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "--quiet", "-m", "mine")
        self.git(repo, "checkout", "--quiet", "main")
        self.write(repo, "docs/ROADMAP.md", "plan 2\n")
        self.git(repo, "commit", "--quiet", "-am", "plan")
        self.git(repo, "push", "--quiet", "origin", "main")
        self.git(repo, "checkout", "--quiet", BRANCH)
        self.git(repo, "merge", "--quiet", "--no-edit", "main")
        self.assertEqual(self.gate(repo, "git push").returncode, 0)
        self.write(repo, "docs/ROADMAP.md", "mine\n")
        self.git(repo, "commit", "--quiet", "-am", "roadmap")
        self.blocked(repo, "shared files", "git push")


class SyncReportSafety(Base):
    """sync_report.py runs by itself, so it must not run anything a repository brings along."""

    def outdated(self, name, parent=None):
        repo, remote = self.make(name, parent, branch="main")
        self.write(repo, "a.txt", "two\n")  # reported: uncommitted changes on the default branch
        return repo, remote

    def report(self, repo, **env):
        return self.hook("sync_report.py", {"cwd": repo}, **env).stdout

    def test_repository_hooks_do_not_run(self):
        repo, _ = self.outdated("one")
        marker = self.path("ran")
        for name in ("post-index-change", "reference-transaction"):
            hook = self.write(repo, ".git/hooks/" + name, "#!/bin/sh\necho x >> '%s'\n" % marker)
            os.chmod(hook, 0o755)
        self.assertIn("uncommitted", self.report(repo))
        self.assertFalse(os.path.exists(marker))

    def test_config_that_runs_programs_stops_the_hook(self):
        for i, (key, value) in enumerate((("filter.x.clean", "touch RAN"), ("core.sshCommand", "touch RAN"),
                                          ("credential.helper", "!touch RAN"),
                                          ("url.file:///tmp/.insteadOf", "https://example.invalid/"),
                                          ("diff.external", "touch RAN"))):
            with self.subTest(key):
                repo, _ = self.outdated("cfg%d" % i)
                self.git(repo, "config", key, value)
                self.write(repo, ".gitattributes", "*.txt filter=x\n")
                self.assertEqual(self.report(repo), "")
                self.assertFalse(os.path.exists(os.path.join(repo, "RAN")))
                self.assertFalse(os.path.exists(os.path.join(repo, ".git", "FETCH_HEAD")))

    def test_protected_folders_are_never_touched(self):
        repo, _ = self.outdated("live", self.path("live"))
        self.assertEqual(self.report(repo, KIT_PROTECT_EXTRA=self.path("live")), "")
        self.assertFalse(os.path.exists(os.path.join(repo, ".git", "FETCH_HEAD")))
        # a work tree elsewhere whose git folder is protected
        tree = self.path("elsewhere")
        self.git(repo, "worktree", "add", "--quiet", "-b", "claude/other", tree)
        self.assertEqual(self.report(tree, KIT_PROTECT_EXTRA=self.path("live")), "")

    @unittest.skipUnless(os.name == "posix", "server paths")
    def test_server_live_folders_are_protected_by_default(self):
        for p in ("/data/projects/x", "/data/projects", "/data/work/x"):
            self.assertTrue(any(kitsafe.inside(p, r) for r in kitsafe.protected_roots()), p)
        self.assertFalse(any(kitsafe.inside("/data/projects-2", r) for r in kitsafe.protected_roots()))

    @unittest.skipUnless(hasattr(os, "geteuid") and os.geteuid() == 0, "needs root")
    def test_repository_of_another_user_is_left_alone(self):
        repo, _ = self.outdated("theirs")
        for top, dirs, files in os.walk(repo):
            for n in [top] + [os.path.join(top, x) for x in dirs + files]:
                os.lchown(n, 65534, 65534)
        self.assertEqual(self.report(repo), "")


class SessionStart(Base):
    def behind(self, name, parent):
        repo, remote = self.make(name, parent, branch="main")
        other = self.path("other-" + name)
        self.git(self.dir, "clone", "--quiet", remote, other)
        self.write(other, "a.txt", "remote\n")
        self.git(other, "commit", "--quiet", "-am", "remote")
        self.git(other, "push", "--quiet")
        return repo

    def test_reports_behind_diverged_dirty_and_never_pulls(self):
        parent = self.path("projects")
        late = self.behind("late", parent)
        split = self.behind("split", parent)
        self.write(split, "b.txt", "local\n")
        self.git(split, "add", "-A")
        self.git(split, "commit", "--quiet", "-m", "local")
        dirty, _ = self.make("dirty", parent, branch="main")
        self.write(dirty, "a.txt", "two\n")
        self.make("fine", parent, branch="main")
        task, _ = self.make("task", parent)
        self.write(task, "a.txt", "two\n")
        heads = [self.git(r, "rev-parse", "HEAD") for r in (late, split)]
        p = self.hook("sync_report.py", {"cwd": parent})
        self.assertEqual(p.returncode, 0)
        lines = p.stdout.splitlines()
        self.assertEqual(len(lines), 4, p.stdout)
        self.assertIn("dirty [main]: uncommitted changes on the default branch (1)", p.stdout.replace(parent + os.sep, ""))
        self.assertIn("behind origin/main by 1", p.stdout)
        self.assertIn("diverged from origin/main (ahead 1, behind 1)", p.stdout)
        self.assertEqual([self.git(r, "rev-parse", "HEAD") for r in (late, split)], heads)

    def test_silent_when_all_is_in_order_and_says_when_fetch_fails(self):
        repo, _ = self.make("one", branch="main")
        self.assertEqual(self.hook("sync_report.py", {"cwd": repo}).stdout, "")
        self.git(repo, "remote", "set-url", "origin", self.path("missing.git"))
        self.assertIn("fetch failed", self.hook("sync_report.py", {"cwd": repo}).stdout)

    def test_warns_when_git_has_no_identity(self):
        repo, _ = self.make("one", branch="main")
        self.forget_identity()
        out = self.hook("sync_report.py", {"cwd": repo}).stdout
        self.assertIn("git has no identity", out)
        self.assertIn("- " + repo, out)
        self.assertIn("git config --global user.email", out)

    def test_rules_are_printed(self):
        p = self.hook("session_start.py", {})
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(os.path.join(PLUGIN, "rules", "RULES.md"), encoding="utf-8") as f:
            self.assertTrue(p.stdout.startswith(f.read()))
        self.assertIn("nod scripts: %s/scripts" % PLUGIN, p.stdout)
        self.assertLess(len(p.stdout), 10000)  # above this Claude Code cuts hook output


class ProjectsMode(Base):
    def rules(self, name):
        with open(os.path.join(PLUGIN, "rules", name), encoding="utf-8") as f:
            return f.read()

    def test_either_variable_selects_projects_rules(self):
        for env in ({"CLAUDE_CODE_PROJECTS_SESSION": "1"}, {"CLAUDE_CODE_ENTRYPOINT": "remote_projects"}):
            repo, _ = self.make("p-" + next(iter(env)).lower(), branch="main")
            p = self.hook("session_start.py", {"cwd": repo}, **env)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue(p.stdout.startswith(self.rules("PROJECTS.md")), p.stdout[:200])
            self.assertIn("nod scripts: %s/scripts" % PLUGIN, p.stdout)
            self.assertNotIn("kit-skills-copy", p.stdout)
            self.assertNotIn("skills copy", p.stdout)
            self.assertLess(len(p.stdout), 10000)

    def test_other_entrypoint_keeps_standalone_rules(self):
        p = self.hook("session_start.py", {}, CLAUDE_CODE_ENTRYPOINT="cli", CLAUDE_CODE_PROJECTS_SESSION="0")
        self.assertTrue(p.stdout.startswith(self.rules("RULES.md")))

    def test_profile_or_setup_hint(self):
        hook = os.path.join(PLUGIN, "hooks", "session_start.py")
        prof = self.path("profile.md")
        env = dict(self.env, NOD_PROFILE=prof)
        p = subprocess.run([sys.executable, hook], capture_output=True, text=True, env=env)
        self.assertIn("nod:setup", p.stdout)
        with open(prof, "w") as f:
            f.write("# nod profile\nname: Alex\n## Personal rules\n- be brief\n")
        p = subprocess.run([sys.executable, hook], capture_output=True, text=True, env=env)
        self.assertIn("name: Alex", p.stdout)
        self.assertIn("- be brief", p.stdout)
        self.assertNotIn("offer the skill `nod:setup`", p.stdout)

    def test_t3_thread_selects_t3_rules(self):
        p = self.hook("session_start.py", {}, T3CODE_THREAD_ID="thread-1")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(p.stdout.startswith(self.rules("T3.md")), p.stdout[:200])
        self.assertIn("nod scripts: %s/scripts" % PLUGIN, p.stdout)
        self.assertLess(len(p.stdout), 10000)
        p = self.hook("session_start.py", {}, T3CODE_THREAD_ID="thread-1", CLAUDE_CODE_PROJECTS_SESSION="1")
        self.assertTrue(p.stdout.startswith(self.rules("PROJECTS.md")))

    def test_t3_texts_do_not_mention_standalone_tools(self):
        files = [os.path.join(PLUGIN, "rules", "T3.md")]
        for rel in ("workflow", "decision-pages"):
            files.append(os.path.join(PLUGIN, "skills", rel, "t3.md"))
        for path in files:
            with open(path, encoding="utf-8") as f:
                text = f.read()
            for word in ("create_session", "archive_session", "kit-skills-copy", "threads-panel",
                         "start_thread", "send_message("):
                self.assertNotIn(word, text, "%s mentions %s" % (path, word))

    def test_size_limits(self):
        self.assertLess(len(self.rules("T3.md")), 6000)
        self.assertLess(len(self.rules("PROJECTS.md")), 6000)
        self.assertLess(len(self.rules("RULES.md")), 9600)

    def test_projects_texts_do_not_mention_standalone_tools(self):
        files = [os.path.join(PLUGIN, "rules", "PROJECTS.md")]
        for rel in ("workflow", "decision-pages"):
            files.append(os.path.join(PLUGIN, "skills", rel, "projects.md"))
        for path in files:
            with open(path, encoding="utf-8") as f:
                text = f.read()
            for word in ("create_session", "send_message", "archive_session", "kit-skills-copy",
                         "AskUserQuestion", "threads-panel"):
                self.assertNotIn(word, text, "%s mentions %s" % (path, word))

    def test_without_python_fallback_follows_the_mode(self):
        folder = os.path.join(self.dir, "bin")
        os.makedirs(folder)
        exe = os.path.join(folder, "python3")
        with open(exe, "w") as f:
            f.write("#!/bin/sh\nexit 1\n")
        os.chmod(exe, 0o755)
        for env, name in (({"CLAUDE_CODE_PROJECTS_SESSION": "1"}, "PROJECTS.md"),
                          ({"T3CODE_THREAD_ID": "thread-1"}, "T3.md"), ({}, "RULES.md")):
            p = subprocess.run([shutil.which("sh"), os.path.join(HOOKS, "run.sh"), "session_start.py"], input="{}",
                               env=dict(self.env, PATH=folder, **env), capture_output=True, text=True)
            self.assertTrue(p.stdout.startswith(self.rules(name)), p.stdout[:200])
            self.assertIn("no Python 3", p.stdout)


class Launcher(Base):
    def fake_bin(self, programs):
        folder = self.path("bin")
        os.makedirs(folder, exist_ok=True)
        for rel, body in programs.items():
            full = self.write(folder, rel, "#!/bin/sh\n" + body + "\n")
            os.chmod(full, 0o755)
        return folder

    def launch(self, path, script="probe.py"):
        return subprocess.run([shutil.which("sh"), os.path.join(HOOKS, "run.sh"), script], input="{}",
                              env=dict(self.env, PATH=path), capture_output=True, text=True)

    def test_store_stub_is_skipped_and_py_launcher_is_used(self):
        stub = "echo STUB; exit 49"
        fake_py = 'if [ "$2" = -c ]; then exit 0; fi; echo "py $1 $2 $3"'
        folder = self.fake_bin({"WindowsApps/python3": stub, "WindowsApps/python": stub, "py": fake_py})
        p = self.launch(os.pathsep.join([os.path.join(folder, "WindowsApps"), folder]))
        self.assertEqual(p.stdout.split()[:4], ["py", "-3", "-X", "utf8"], p.stdout + p.stderr)

    def test_real_python_wins_over_windowsapps(self):
        alias = 'if [ "$1" = -c ]; then exit 0; fi; echo ALIAS'
        real = 'if [ "$1" = -c ]; then exit 0; fi; echo REAL'
        folder = self.fake_bin({"WindowsApps/python3": alias, "real/python": real})
        path = os.pathsep.join(os.path.join(folder, d) for d in ("WindowsApps", "real"))
        self.assertEqual(self.launch(path).stdout.strip(), "REAL")
        self.assertEqual(self.launch(os.path.join(folder, "WindowsApps")).stdout.strip(), "ALIAS")

    def test_without_python_rules_still_print_and_gates_do_not_block(self):
        folder = self.fake_bin({"python3": "exit 1"})
        start = self.launch(folder, "session_start.py")
        self.assertEqual(start.returncode, 0, start.stderr)
        with open(os.path.join(PLUGIN, "rules", "RULES.md"), encoding="utf-8") as f:
            self.assertTrue(start.stdout.startswith(f.read()))
        self.assertIn("no Python 3", start.stdout)
        self.assertEqual(self.launch(folder, "gates.py").returncode, 0)

    def test_gates_still_block_through_the_configured_command(self):
        repo, _ = self.make("one")
        self.write(repo, "a.txt", AWS + "\n")
        self.git(repo, "add", "-A")
        with open(os.path.join(HOOKS, "hooks.json"), encoding="utf-8") as f:
            command = json.load(f)["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        data = json.dumps({"cwd": repo, "tool_input": {"command": "git commit -m x"}})
        p = subprocess.run(["sh", "-c", command], input=data, env=self.env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("secrets", p.stderr)


class Gates(Base):
    def staged_key(self):
        repo, _ = self.make("one")
        self.write(repo, "a.txt", AWS + "\n")
        self.git(repo, "add", "-A")
        away = self.path("away")
        os.makedirs(away)
        return repo, away

    def gate(self, command, cwd, tool="PowerShell"):
        data = {"tool_name": tool, "tool_input": {"command": command}, "cwd": cwd}
        return self.hook("gates.py", data)

    def assertBlocked(self, command, cwd, tool="PowerShell"):
        p = self.gate(command, cwd, tool)
        self.assertEqual(p.returncode, 2, "%s\n%s" % (command, p.stderr))
        self.assertIn("secrets", p.stderr)

    def test_powershell_commit_and_push_are_blocked(self):
        repo, away = self.staged_key()
        self.assertBlocked("git add -A; if ($?) { git commit -m x }", repo)
        self.assertBlocked('Set-Location "%s"; git commit -m x' % repo, away)
        self.git(repo, "commit", "--quiet", "-m", "key")
        self.assertBlocked("git push origin HEAD", repo)

    def test_powershell_escape_hatch(self):
        repo, _ = self.staged_key()
        for command in ("git commit -m x # KIT_ALLOW=secret", "$env:KIT_ALLOW='secret'; git commit -m x",
                        '$env:KIT_ALLOW = "size,secret"\ngit commit -m x'):
            self.assertEqual(self.gate(command, repo).returncode, 0, command)
        self.assertBlocked("$env:KIT_ALLOW='size'; git commit -m x", repo)

    def test_an_unknown_folder_does_not_switch_off_the_other_checks(self):
        repo, _ = self.staged_key()
        for tool in ("Bash", "PowerShell"):
            self.assertBlocked("git -C no-such-folder status; git commit -m x", repo, tool)

    @unittest.skipUnless(os.name == "nt", "Git Bash paths exist on Windows only")
    def test_git_bash_paths_are_understood(self):
        repo, away = self.staged_key()
        drive, rest = os.path.splitdrive(repo)
        posix = "/" + drive[0].lower() + rest.replace("\\", "/")
        self.assertBlocked("cd %s && git commit -m x" % posix, away, "Bash")
        self.assertBlocked("git -C '%s' commit -m x" % posix, away, "Bash")


class GateSpellings(Base):
    """Other ways to write git commit: wrappers, full paths, nested shells."""
    def staged_conflict(self):
        repo, _ = self.make("one")
        self.write(repo, "a.txt", "<<<<<<< HEAD\nmine\n=======\ntheirs\n>>>>>>> other\n")
        self.git(repo, "add", "-A")
        return repo

    def run_gate(self, command, repo, tool):
        return self.hook("gates.py", {"tool_name": tool, "tool_input": {"command": command}, "cwd": repo})

    def test_bash_spellings_are_blocked(self):
        repo = self.staged_conflict()
        for command in ("env FOO=1 git commit -m x", "env -i FOO=1 git commit -m x", "command git commit -m x",
                        "time git commit -m x", "git.exe commit -m x", "/usr/bin/git commit -m x", "GIT commit -m x",
                        "sudo -n git commit -m x", "nohup git commit -m x", "! git commit -m x",
                        'bash -c "git commit -m x"', "sh -c 'git commit -m x'", 'bash -lc "git commit -m x"',
                        "if true; then git commit -m x; fi", "true && { git commit -m x; }",
                        "(git commit -m x)", "while true; do git commit -m x; done",
                        'bash -c "cd . && git commit -m x"', 'powershell -Command "git commit -m x"'):
            p = self.run_gate(command, repo, "Bash")
            self.assertEqual(p.returncode, 2, "%s\n%s" % (command, p.stderr))
            self.assertIn("conflict markers", p.stderr)

    def test_powershell_spellings_are_blocked(self):
        repo = self.staged_conflict()
        for command in ('cmd /c "git commit -m x"', "cmd /c git commit -m x", "Start-Process git -ArgumentList commit",
                        'start git -ArgumentList "commit","-m","x"', "Start-Process -NoNewWindow git commit",
                        'powershell -NoProfile -Command "git commit -m x"', "pwsh -c 'git commit -m x'",
                        'bash -c "git commit -m x"', "& 'C:\\Program Files\\Git\\bin\\git.exe' commit -m x"):
            p = self.run_gate(command, repo, "PowerShell")
            self.assertEqual(p.returncode, 2, "%s\n%s" % (command, p.stderr))
            self.assertIn("conflict markers", p.stderr)

    def test_nested_commands_run_in_the_folder_tracked_so_far(self):
        repo = self.staged_conflict()
        away = self.path("away")
        os.makedirs(away)
        self.assertEqual(self.run_gate('bash -c "git commit -m x"', away, "Bash").returncode, 0)
        self.assertEqual(self.run_gate('cd "%s" && bash -c "git commit -m x"' % repo.replace("\\", "/"), away,
                                       "Bash").returncode, 2)

    def test_text_that_only_mentions_git_still_passes(self):
        repo = self.staged_conflict()
        for command, tool in (('echo "git commit"', "Bash"), ("git status", "Bash"), ('grep -r "git push" .', "Bash"),
                              ('bash -c "echo hi"', "Bash"), ('bash -c "echo git commit"', "Bash"),
                              ("env FOO=1 git status", "Bash"), ("git log --grep commit", "Bash"),
                              ('cmd /c "echo git commit"', "PowerShell"), ("Start-Process notepad commit", "PowerShell"),
                              ('pwsh -Command "git status"', "PowerShell")):
            p = self.run_gate(command, repo, tool)
            self.assertEqual((p.returncode, p.stdout), (0, ""), "%s\n%s" % (command, p.stderr))

    def test_a_crash_in_the_gate_lets_the_command_through_but_says_so(self):
        repo = self.staged_conflict()
        p = self.run_gate(123, repo, "Bash")  # a command that is not text: the gate cannot read it
        self.assertEqual(p.returncode, 0, p.stderr)
        message = json.loads(p.stdout)["systemMessage"]
        self.assertTrue(message.startswith("nod: the pre-commit check broke (AttributeError)"), message)
        # the configured command passes stdout on unchanged
        with open(os.path.join(HOOKS, "hooks.json"), encoding="utf-8") as f:
            command = json.load(f)["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        data = json.dumps({"tool_name": "Bash", "cwd": repo, "tool_input": {"command": 123}})
        q = subprocess.run(["sh", "-c", command], input=data, env=self.env, capture_output=True, text=True,
                           encoding="utf-8")
        self.assertEqual((q.returncode, q.stdout), (0, p.stdout))


class PowerShellParsing(unittest.TestCase):
    def setUp(self):
        top = os.path.realpath(tempfile.mkdtemp(prefix="kit-parse-"))
        self.addCleanup(shutil.rmtree, top, True)
        self.REPO_DIR, self.AWAY = os.path.join(top, "repo"), os.path.join(top, "away")
        os.makedirs(self.REPO_DIR)
        os.makedirs(self.AWAY)

    def commits(self, command, cwd):
        return [d for sub, _, d in gates.parse(command, cwd, True) if sub == "commit"]

    def test_ways_to_write_a_commit(self):
        for command in (
                "git commit -m x", "git add -A; if ($?) { git commit -m x }", "if ($true) {git commit -m x}",
                "git status\ngit commit -m x", "& git commit -m x", "git.exe commit -m x", "Git commit -m x",
                '& "C:\\Program Files\\Git\\cmd\\git.exe" commit -m x', "$out = git commit -m x",
                "$out=git commit -m x", "git `\n  commit -m x", "git `\r\n  commit -m x",
                "git commit `\n  -m x", "git commit -m @'\ndon't stop\n'@",
                "git commit -m @\"\r\nsay \"hi\"\r\n\"@", "git stash show stash@{0}; git commit -m x",
                '$env:GIT_AUTHOR_NAME="a"; git commit -m x', "git commit -m x # don't",
                "git.cmd commit -m x", "git tag -m “fix #12” v1; git commit -m x",
                "echo ‘a # b’; git commit -m x"):
            self.assertEqual(self.commits(command, self.REPO_DIR), [self.REPO_DIR], command)

    def test_a_failed_change_of_folder_leaves_the_command_where_it_was(self):
        for command in ("cd no-such; git commit", "Push-Location .\\no-such; git commit; Pop-Location"):
            self.assertEqual(self.commits(command, self.REPO_DIR), [self.REPO_DIR], command)
        # ...unless the same command may create that folder first.
        new = os.path.join(self.REPO_DIR, "new")
        for command in ("mkdir new; cd new; git commit", "git clone u new; cd new; git commit"):
            self.assertEqual(self.commits(command, self.REPO_DIR), [new], command)

    def test_ways_to_name_another_folder(self):
        repo = self.REPO_DIR
        for command in (
                "git -C %s commit", "git -C '%s' commit", 'git -C "%s' + os.sep + '" commit',
                "cd %s; git commit", 'cd "%s"; git commit', "chdir %s; git commit", "sl %s; git commit",
                "cd -Path %s; git commit", "Set-Location %s; git commit", "Set-Location -Path %s; git commit",
                "set-location -LiteralPath '%s'\ngit commit", "Set-Location -Path:%s; git commit",
                "Push-Location %s; git commit", "pushd %s; git commit"):
            command = command % repo
            self.assertEqual(self.commits(command, self.AWAY), [repo], command)
        back = "Push-Location %s; Pop-Location; git commit" % repo
        self.assertEqual(self.commits(back, self.AWAY), [self.AWAY])

    def test_text_that_only_mentions_a_commit(self):
        for command in (
                'Write-Output "git commit"', "echo 'a; git commit'", "# git commit",
                "<#\ngit commit\n#>", "$t = @'\ngit commit -m x\n'@", '$t = @"\ngit commit\n"@',
                "git log --grep commit"):
            self.assertEqual(self.commits(command, self.REPO_DIR), [], command)


class AgentModel(Base):
    def call(self, **tool_input):
        return self.hook("agent_model.py", {"tool_name": "Agent", "tool_input": tool_input})

    def test_generic_agent_without_model_is_blocked(self):
        for kind in ({}, {"subagent_type": "general-purpose"}, {"subagent_type": "claude"},
                     {"subagent_type": "Explore"}, {"subagent_type": "Plan"}, {"subagent_type": "web-fetch"}):
            p = self.call(prompt="find x", **kind)
            self.assertEqual(p.returncode, 2, kind)
            self.assertIn("model", p.stderr)

    def test_model_fork_and_named_types_pass(self):
        for kind in ({"model": "haiku"}, {"subagent_type": "fork"}, {"subagent_type": "reviewer"},
                     {"subagent_type": "Explore", "model": "haiku"},
                     {"subagent_type": "general-purpose", "model": "sonnet"}):
            p = self.call(prompt="find x", **kind)
            self.assertEqual((p.returncode, p.stderr), (0, ""), kind)

    def transcript(self, text):
        path = self.path("m.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "message": {"content": text}}) + "\n")
        return path

    def blocked(self, path):
        return self.hook("agent_model.py", {"tool_name": "Agent", "transcript_path": path,
                                            "tool_input": {"prompt": "find x"}})

    def test_project_line_names_this_projects_models(self):
        line = ("Models (nod): plan=claude-fable-5-2; exec=claude-opus-5-6; coord=claude-opus-5-6; "
                "search=claude-sonnet-5-6. Pass these full IDs.")
        p = self.blocked(self.transcript("<project-instructions>\n" + line + "\n</project-instructions>"))
        self.assertEqual(p.returncode, 2)
        self.assertIn("Models (nod)", p.stderr)
        self.assertIn("search, reading, summaries: `sonnet`", p.stderr)
        self.assertIn("code, routine work: `opus`", p.stderr)
        self.assertIn("plans, review: `fable`", p.stderr)

    def test_a_rule_text_mentioning_the_line_does_not_hide_the_real_one(self):
        text = ("8. the project's `Models (nod):` line wins\n"
                "Models (nod): plan=claude-opus-5-6; exec=claude-opus-5-6; coord=claude-sonnet-5-6; "
                "search=claude-haiku-5-5.")
        p = self.blocked(self.transcript(text))
        self.assertIn("code, routine work: `opus`", p.stderr)

    def test_without_the_line_or_with_a_broken_transcript_the_old_message(self):
        old = "`haiku` for search, reading and summaries"
        cases = (self.transcript("no models here"), self.path("missing.jsonl"),
                 self.transcript("Models (nod): plan=claude-opus-5-6; exec=claude-sonnet-5-6"))
        for path in cases:
            p = self.blocked(path)
            self.assertEqual(p.returncode, 2, path)
            self.assertIn(old, p.stderr)
        p = self.hook("agent_model.py", {"tool_name": "Agent", "transcript_path": 5, "tool_input": {}})
        self.assertEqual(p.returncode, 2)
        self.assertIn(old, p.stderr)

    def test_a_model_still_passes_with_the_line(self):
        path = self.transcript("Models (nod): plan=claude-opus-5-6; exec=claude-sonnet-5-6; "
                               "coord=claude-sonnet-5-6; search=claude-haiku-5-5.")
        p = self.hook("agent_model.py", {"tool_name": "Agent", "transcript_path": path,
                                         "tool_input": {"prompt": "x", "model": "opus"}})
        self.assertEqual((p.returncode, p.stderr), (0, ""))

    def test_other_tools_pass(self):
        p = self.hook("agent_model.py", {"tool_name": "TaskCreate", "tool_input": {"subject": "x"}})
        self.assertEqual((p.returncode, p.stderr), (0, ""))

    def test_bad_input_passes(self):
        p = subprocess.run(["sh", os.path.join(HOOKS, "run.sh"), "agent_model.py"], input="not json",
                           env=self.env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0)

    def test_hooks_json_wires_it(self):
        with open(os.path.join(HOOKS, "hooks.json"), encoding="utf-8") as f:
            pre = json.load(f)["hooks"]["PreToolUse"]
        self.assertTrue(any(e["matcher"] == "Agent|Task" and "agent_model.py" in e["hooks"][0]["command"] for e in pre))


class Irreversible(Base):
    def call(self, command="", tool="Bash", cwd=None):
        return self.hook("irreversible.py", {"tool_name": tool, "cwd": cwd or self.dir,
                                             "tool_input": {"command": command}})

    def test_force_push_is_blocked(self):
        for command in ("git push --force", "git push -f origin x", "git push -uf origin x", "git push --mirror",
                        "git push --force-with-lease=x origin x", "git push origin +x", "git -C /tmp push origin +x:y",
                        "echo a && sudo git push -f", "bash -c 'git push -f'",
                        "git push \\\n  --force", "git push -u origin x \\\n  --force", "cd /tmp # go\ngit push --force",
                        "git push origin $(git branch --show-current) --force", "timeout 60 git push --force",
                        "timeout -k 5 60s git push -f", "env -u X git push -f", "sudo -u bob git push -f",
                        "cat <<EOF && git push -f\nx\nEOF", "x=$(git push -f)",
                        "gh api -X PATCH repos/a/b/git/refs/heads/x -F force=true -f sha=abc"):
            p = self.call(command)
            self.assertEqual(p.returncode, 2, command)
            self.assertIn("force push", p.stderr)
        self.assertEqual(self.call("git push -f", tool="PowerShell").returncode, 2)

    def test_deleting_the_default_branch_is_blocked(self):
        repo, _ = self.make("trunk", branch="main")
        self.git(repo, "update-ref", "refs/remotes/origin/trunk", "HEAD")
        self.git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        for command in ("git push origin --delete main", "git push -d origin trunk", "git push origin :refs/heads/trunk",
                        "gh api -X DELETE repos/a/b/git/refs/heads/main",
                        "gh api --method=DELETE repos/a/b/git/refs/heads/main"):
            p = self.call(command, cwd=repo)
            self.assertEqual(p.returncode, 2, command)
            self.assertIn("default branch", p.stderr)

    def test_ordinary_commands_pass_silently(self):
        for command in ("git push", "git push -u origin claude/x", "git push origin HEAD:main",
                        "git push origin --delete claude/old", "git push origin :claude/old",
                        "git commit -m 'git push --force'", "gh pr view 5", "gh pr create --title 'merge it'",
                        "gh api repos/a/b/pulls/5", "gh api -X DELETE repos/a/b/git/refs/heads/claude/x",
                        "git fetch --force", "ls -f", "gh pr checks 5",
                        "git push origin x # note\nrm -f y", "git push origin x # don't\ngh pr create -f",
                        "gh pr view 5 # look\ngit merge x", 'cat <<"EOF"\ngit push --force\nEOF',
                        "cat > n.md <<'END-X'\ngit push --force\nEND-X", 'git commit -F - <<"EOF"\ngh pr merge 5\nEOF',
                        "git push origin $(rm -f x; echo y)", "gh pr list --search merge",
                        "gh pr create --title merge --body x", "gh pr comment 5 --body merge", "gh pr merge --help",
                        "gh issue create --title pr --body merge", "gh pr merge 5 --disable-auto",
                        "gh api repos/a/b/pulls/5/merge",
                        "gh api repos/a/b/issues/5/comments -f body='see /pulls/5/merge'"):
            p = self.call(command)
            self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""), command)

    def test_escape_hatch(self):
        self.assertEqual(self.call("KIT_ALLOW=force git push -f").returncode, 0)
        self.assertEqual(self.call("KIT_ALLOW=size git push -f").returncode, 2)
        self.assertEqual(self.call("KIT_ALLOW=force git push -f --delete origin main").returncode, 2)

    def asks(self, p):
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_merges_ask(self):
        for command in ("gh pr merge 5 --squash", "gh -R a/b pr merge 5", "KIT_ALLOW=force gh pr merge 5",
                        "gh api -X PUT repos/a/b/pulls/5/merge",
                        "gh api \\\n  -XPUT \\\n  repos/a/b/pulls/5/merge", "timeout 60 gh pr merge 5",
                        "gh --hostname x api repos/a/b/pulls/5/merge --method=PUT", "gh pr -R a/b merge 5",
                        "git status  # check\ngh pr merge 5 --squash", "gh api repos/a/b/merges -f base=main",
                        "gh api graphql -f query='mutation { mergePullRequest(input: {}) { x } }'"):
            self.asks(self.call(command))
        for tool in ("mcp__github__merge_pull_request", "mcp__t3-code__pull_request_merge",
                     "mcp__github__enable_pr_auto_merge"):
            self.asks(self.call(tool=tool))
        self.assertEqual(self.call(tool="mcp__github__list_pull_requests").stdout, "")

    def test_a_block_wins_over_a_merge_question(self):
        self.assertEqual(self.call("git push -f && gh pr merge 5").returncode, 2)

    def test_hooks_json_wires_it(self):
        with open(os.path.join(HOOKS, "hooks.json"), encoding="utf-8") as f:
            pre = json.load(f)["hooks"]["PreToolUse"]
        wired = [e["matcher"] for e in pre if any("irreversible.py" in h["command"] for h in e["hooks"])]
        for tool in ("Bash", "PowerShell", "mcp__github__merge_pull_request", "mcp__t3-code__pull_request_merge"):
            self.assertTrue(any(re.fullmatch(m, tool) for m in wired), tool)


class ContextGuard(Base):
    def transcript(self, tokens, minutes_ago=0):
        import datetime
        stamp = (datetime.datetime.now(datetime.timezone.utc)
                 - datetime.timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")
        path = self.path("t.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "message": {"content": "hi"}}) + "\n")
            f.write(json.dumps({"type": "assistant", "timestamp": stamp, "message": {"usage": {
                "input_tokens": 10, "cache_read_input_tokens": tokens - 20,
                "cache_creation_input_tokens": 10}}}) + "\n")
        return path

    def run_guard(self, path, **env):
        return self.hook("context_guard.py", {"transcript_path": path}, **env)

    def context(self, p):
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)["hookSpecificOutput"]["additionalContext"] if p.stdout else ""

    def test_below_limit_is_silent(self):
        self.assertEqual(self.run_guard(self.transcript(120000)).stdout, "")
        self.assertEqual(self.run_guard(self.transcript(450000)).stdout, "")

    def test_handoff_hint_once_per_100k(self):
        path = self.transcript(510000)
        self.assertIn("handoff", self.context(self.run_guard(path)))
        self.assertEqual(self.run_guard(path).stdout, "")
        self.assertIn("handoff", self.context(self.run_guard(self.transcript(605000))))

    def test_stale_cache_hint_once(self):
        path = self.transcript(200000, minutes_ago=90)
        self.assertIn("cache", self.context(self.run_guard(path)))
        self.assertEqual(self.run_guard(path).stdout, "")
        self.assertEqual(self.run_guard(self.transcript(100000, minutes_ago=90)).stdout, "")

    def test_subagent_entries_and_huge_lines_are_handled(self):
        path = self.transcript(520000)
        with open(path, "a", encoding="utf-8") as f:  # a small subagent turn after the main one
            f.write(json.dumps({"type": "assistant", "isSidechain": True, "message": {"usage": {
                "input_tokens": 500}}}) + "\n")
            f.write(json.dumps({"type": "user", "message": {"content": "x" * 600000}}) + "\n")
        self.assertIn("handoff", self.context(self.run_guard(path)))

    def test_bad_timestamp_keeps_the_handoff_hint(self):
        path = self.path("t2.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "assistant", "timestamp": "garbage", "message": {"usage": {
                "input_tokens": 520000}}}) + "\n")
        self.assertIn("handoff", self.context(self.run_guard(path)))

    def test_t3_mode_skips_only_the_handoff_hint(self):
        self.assertEqual(self.run_guard(self.transcript(650000), T3CODE_THREAD_ID="t").stdout, "")
        path = self.transcript(650000, minutes_ago=90)
        self.assertIn("cache", self.context(self.run_guard(path, T3CODE_THREAD_ID="t")))

    def test_projects_mode_and_bad_files_are_silent(self):
        path = self.transcript(650000)
        self.assertEqual(self.run_guard(path, CLAUDE_CODE_PROJECTS_SESSION="1").stdout, "")
        self.assertEqual(self.run_guard(path, CLAUDE_CODE_ENTRYPOINT="remote_projects").stdout, "")
        self.assertEqual(self.run_guard(self.path("missing.jsonl")).stdout, "")
        bad = self.path("bad.jsonl")
        with open(bad, "w") as f:
            f.write("not json\n{}\n")
        self.assertEqual(self.run_guard(bad).stdout, "")


class Files(unittest.TestCase):
    def test_gates_watch_both_shells(self):
        with open(os.path.join(HOOKS, "hooks.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["hooks"]["PreToolUse"][0]["matcher"], "Bash|PowerShell")

    def test_hooks_call_no_models(self):
        words = re.compile("|".join(["anthro" + "pic", "claude" + " -p", "open" + "ai", "/v1/" + "messages"]), re.I)
        self.assertGreater(len(HOOK_FILES), 8)
        for path in HOOK_FILES:
            with open(path, encoding="utf-8") as f:
                self.assertIsNone(words.search(f.read()), path)

    def test_hooks_json_uses_the_launcher_only(self):
        with open(os.path.join(HOOKS, "hooks.json"), encoding="utf-8") as f:
            events = json.load(f)["hooks"]
        for entries in events.values():
            for entry in entries:
                for hook in entry["hooks"]:
                    command = hook["command"]
                    self.assertTrue(command.startswith('sh "${CLAUDE_PLUGIN_ROOT}/hooks/run.sh" '), command)
                    script = command.split('run.sh" ')[1].split()[0]
                    self.assertTrue(os.path.isfile(os.path.join(HOOKS, script)), script)

    def test_versions_match_and_there_is_no_bin_folder(self):
        with open(os.path.join(PLUGIN, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            version = json.load(f)["version"]
        with open(os.path.join(REPO, ".claude-plugin", "marketplace.json"), encoding="utf-8") as f:
            market = {p["name"]: p["version"] for p in json.load(f)["plugins"]}
        self.assertEqual(market["nod"], version)
        self.assertFalse(os.path.exists(os.path.join(PLUGIN, "bin")))


if __name__ == "__main__":
    unittest.main()
