"""Static checks of the nod web UI (no browser needed)."""
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "service" / "nod" / "web"
HTML = ["page.html", "inbox.html"]


class Scan(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs, self.inline_scripts, self.handlers, self.in_script = [], [], [], False

    def handle_starttag(self, tag, attrs):
        for k, v in attrs:
            if k.startswith("on"):
                self.handlers.append((tag, k))
            if k in ("src", "href") and v:
                self.refs.append(v)
        if tag == "script":
            self.in_script = True

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_script = False

    def handle_data(self, data):
        if self.in_script and data.strip():
            self.inline_scripts.append(data.strip()[:40])


def scan(name):
    s = Scan()
    s.feed((WEB / name).read_text(encoding="utf-8"))
    return s


class WebStatic(unittest.TestCase):
    def test_files_exist(self):
        for f in ["page.html", "inbox.html", "app.js", "inbox.js", "app.css", "dev_mock.py", "dev_demo.js"]:
            self.assertTrue((WEB / f).is_file(), f)

    def test_html_is_csp_clean(self):
        for name in HTML:
            s = scan(name)
            self.assertEqual(s.inline_scripts, [], name + ": inline script")
            self.assertEqual(s.handlers, [], name + ": on* attribute")
            for ref in s.refs:
                self.assertFalse(re.match(r"(?i)(https?:)?//", ref), name + ": external " + ref)
            text = (WEB / name).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"https?://", name)

    def test_static_refs_exist(self):
        for name in HTML:
            for ref in scan(name).refs:
                if ref.startswith("/static/"):
                    self.assertTrue((WEB / ref[len("/static/"):].split("?")[0]).is_file(), ref)

    def test_dev_files_not_referenced(self):
        for name in HTML:
            text = (WEB / name).read_text(encoding="utf-8")
            self.assertNotIn("dev_mock", text)
            self.assertNotIn("dev_demo", text)
        for js in ["app.js", "inbox.js"]:
            self.assertNotIn("dev_demo", (WEB / js).read_text(encoding="utf-8"))

    def test_app_js_rules(self):
        for js in ["app.js", "inbox.js"]:
            src = (WEB / js).read_text(encoding="utf-8")
            for m in re.finditer(r"innerHTML\s*\+?=\s*(.*)", src):
                self.assertRegex(m.group(1).strip(), r"""^(['"`])[^'"`$]*\1\s*;?\s*$""", js + ": innerHTML with data")
            self.assertNotIn("window.claude", src)
            self.assertNotIn("localStorage", src)
            self.assertNotIn("sessionStorage", src)
            self.assertNotIn("eval(", src)
            self.assertNotRegex(src, r"https?://")

    def test_thread_link_only_with_claude_url(self):
        app = (WEB / "app.js").read_text(encoding="utf-8")
        inbox = (WEB / "inbox.js").read_text(encoding="utf-8")
        self.assertIn("Open thread", app)
        self.assertIn("S.meta.session.url", app)
        self.assertIn("x.hostname === 'claude.ai'", app)
        self.assertIn("p.thread_url", inbox)
        self.assertIn("x.hostname === 'claude.ai'", inbox)

    def test_mini_thread_ui_wiring(self):
        js = (WEB / "app.js").read_text(encoding="utf-8")
        css = (WEB / "app.css").read_text(encoding="utf-8")
        for needle in ("'Ask'", "/events?since=", "ask: true", "The thread is not answering right now", "'Resolved ✓'"):
            self.assertIn(needle, js)
        self.assertNotIn("innerHTML", js)  # messages are Claude's text: only textContent
        self.assertIn("@media (min-width:1100px)", css)
        self.assertIn(".sheet{", css)

    def test_old_version_asset_urls_carry_version(self):
        src = (WEB / "app.js").read_text(encoding="utf-8")
        m = re.search(r"const assetUrl = .*?;\n", src, re.S)
        self.assertIn("'?v='", m.group(0))
        self.assertIn("VERSION", m.group(0))

    def test_big_screenshots_are_reencoded(self):
        src = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn("5 * 1024 * 1024", src)
        self.assertIn("'image/jpeg', 0.9", src)
        self.assertIn("'image/jpeg', 0.8", src)
        self.assertIn("1600", src)
        self.assertIn("too large", src)


if __name__ == "__main__":
    unittest.main()
