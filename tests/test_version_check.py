"""nod version check: warning, silence, the "skipped" line, and the token staying out of the output.

    python3 -m unittest tests.test_version_check
"""
import contextlib
import http.server
import io
import json
import os
import subprocess
import sys
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN = os.path.join(REPO, "plugins", "nod")
HOOKS = os.path.join(PLUGIN, "hooks")
sys.path.insert(0, HOOKS)
import version_check  # noqa: E402

with open(os.path.join(PLUGIN, ".claude-plugin", "plugin.json"), encoding="utf-8") as _f:
    INSTALLED = json.load(_f)["version"]
SECRET = "tok-" + "s3cret" * 3
SKIPPED = "nod: version check skipped (cannot read the repository from this session); installed v%s." % INSTALLED


def market(version):
    return json.dumps({"plugins": [{"name": "nod", "version": version}]})


class Server:
    """A local "repository": answers every GET with `body` and the given status."""
    def __init__(self, body, status=200):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                data = body.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass
        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d/marketplace.json" % self.httpd.server_address[1]

    def __enter__(self):
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def run(url=None, **env):
    """version_check.py as a separate process, as SessionStart runs it."""
    full = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN", "KIT_VERSION_URL")}
    full.update(CLAUDE_PLUGIN_ROOT=PLUGIN, **env)
    if url:
        full["KIT_VERSION_URL"] = url
    p = subprocess.run([sys.executable, "-X", "utf8", os.path.join(HOOKS, "version_check.py")], env=full,
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    return p


class Override(unittest.TestCase):
    def test_newer_version_warns(self):
        with Server(market("99.0.0")) as s:
            p = run(s.url)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(p.stdout.startswith("WARNING: nod installed v%s is behind" % INSTALLED), p.stdout)
        self.assertEqual(len(p.stdout.splitlines()), 1)

    def test_equal_or_older_version_is_silent(self):
        for version in (INSTALLED, "0.0.1"):
            with Server(market(version)) as s:
                p = run(s.url)
            self.assertEqual((p.returncode, p.stdout), (0, ""), version)

    def test_unreadable_repository_prints_the_skipped_line(self):
        with Server("not json") as s:
            bad_json = run(s.url)
        with Server("", status=404) as s:
            not_found = run(s.url)
        with Server("{}") as s:
            no_plugin = run(s.url)
        closed = run("http://127.0.0.1:1/marketplace.json")
        for p in (bad_json, not_found, no_plugin, closed):
            self.assertEqual((p.returncode, p.stdout.strip()), (0, SKIPPED))
        self.assertNotIn("Alice", SKIPPED)

    def test_no_token_and_no_gh_prints_the_skipped_line(self):
        empty = os.path.join(REPO, "tests")  # a folder without gh
        p = run(PATH=empty)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, SKIPPED), p.stderr)


class Token(unittest.TestCase):
    def check(self, env, urlopen, gh_token=None):
        """Runs main() in-process; returns (stdout, requests made)."""
        seen, out = [], io.StringIO()

        def fake(req, timeout=None):
            seen.append(req)
            return urlopen(req)

        clean = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN", "KIT_VERSION_URL")}
        clean.update(env, CLAUDE_PLUGIN_ROOT=PLUGIN)
        gh = subprocess.CompletedProcess([], 0, stdout=(gh_token or "") + "\n") if gh_token else None
        with mock.patch.dict(os.environ, clean, clear=True), mock.patch("urllib.request.urlopen", fake), \
                mock.patch("shutil.which", lambda name: "gh" if gh else None), \
                mock.patch("subprocess.run", lambda *a, **k: gh), contextlib.redirect_stdout(out):
            version_check.main()
        return out.getvalue(), seen

    def reply(self, body, status=200):
        r = mock.MagicMock()
        r.__enter__.return_value = r
        r.status = status
        r.read.return_value = body.encode("utf-8")
        return r

    def test_token_goes_only_into_the_api_request(self):
        for env, gh_token in (({"GH_TOKEN": SECRET}, None), ({"GITHUB_TOKEN": SECRET}, None), ({}, SECRET)):
            out, seen = self.check(env, lambda req: self.reply(market("99.0.0")), gh_token)
            self.assertEqual(len(seen), 1)
            req = seen[0]
            self.assertTrue(req.full_url.startswith("https://api.github.com/repos/yboldov/nod/contents/"))
            self.assertEqual(req.get_header("Authorization"), "Bearer " + SECRET)
            self.assertEqual(req.get_header("Accept"), "application/vnd.github.raw")
            self.assertEqual(req.get_header("User-agent"), "nod")
            self.assertIn("WARNING", out)
            self.assertNotIn(SECRET, out)

    def test_token_is_not_printed_when_the_request_fails(self):
        def boom(req):
            raise OSError("failed with Authorization: Bearer " + SECRET)
        out, _ = self.check({"GH_TOKEN": SECRET}, boom)
        self.assertEqual(out.strip(), SKIPPED)
        out, _ = self.check({"GH_TOKEN": SECRET}, lambda req: self.reply("", status=404))
        self.assertEqual(out.strip(), SKIPPED)

    def test_without_any_token_nothing_is_requested(self):
        out, seen = self.check({}, lambda req: self.reply(market("99.0.0")))
        self.assertEqual((out.strip(), seen), (SKIPPED, []))


if __name__ == "__main__":
    unittest.main()
