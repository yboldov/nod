"""The page chat in a real browser, answered by the real nod.py: talk, quote, a page change, phone, end.

Run: TEST_CHROMIUM=<chrome> python3 tests/e2e/chat.py [--shots DIR]   (needs the playwright package)
"""
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / 'plugins/nod/skills/decision-pages/nod.py'
SHOTS = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
QUOTE = "notebook 4, pen set 6–12"


def run(url, folder, env):
    def cli(*args, code=0):
        r = subprocess.run([sys.executable, str(CLI), *args], env=env, text=True, capture_output=True, timeout=20)
        assert r.returncode == code, (args, r.returncode, r.stdout, r.stderr)
        return r.stdout

    def shot(page, name):
        if SHOTS:
            SHOTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOTS / (name + ".png")))

    data = {"title": "Welcome kit", "project": "Example", "questions": [
        {"id": "box", "title": "What goes into the kit?", "context": f"Separately: {QUOTE}. The kit is cheaper.",
         "options": [{"label": "Notebook and pens", "recommended": True}, {"label": "Pens only"}]},
        {"id": "price", "title": "How much is the kit?", "context": "Price in euros.",
         "options": [{"label": "€9", "recommended": True}, {"label": "€15"}]}]}
    src = folder / "data.json"
    src.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    cli("publish", str(src))
    pid = (folder / ".nod-id").read_text().strip()

    def no_overflow(page):
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "horizontal scroll"

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("TEST_CHROMIUM"))
        errors = []

        def open_page(**kw):
            page = browser.new_context(color_scheme="dark", locale="ru-RU", **kw).new_page()
            page.set_default_timeout(6000)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("response", lambda r: errors.append(f"{r.status} {r.url}") if r.status >= 400 else None)
            page.goto(url + "/p/" + pid)
            return page

        page = open_page(viewport={"width": 1536, "height": 864})
        chat, field = page.locator("#chat"), page.locator("#chat textarea")
        rows = page.locator(".chatMsg")
        expect(chat).to_be_visible()
        wrap, panel = page.locator(".wrap").bounding_box(), chat.bounding_box()
        assert wrap["x"] + wrap["width"] <= panel["x"] + 1, "the chat covers the questions"
        page.evaluate("window.sameDocument = true")

        # 1. a question about selected text goes to the chat with its quote
        page.evaluate("""q => { const w = document.createTreeWalker(document.querySelector('.ctx'), 4); let n;
            while ((n = w.nextNode())) { const i = n.data.indexOf(q); if (i < 0) continue;
              const r = document.createRange(); r.setStart(n, i); r.setEnd(n, i + q.length);
              getSelection().removeAllRanges(); getSelection().addRange(r); return; } }""", QUOTE)
        page.locator(".selchip").click()
        page.locator(".pop textarea").fill("how much is it all apart?")
        page.locator(".pop .btn", has_text="Ask").click()
        expect(rows).to_have_count(1)
        expect(rows.first.locator(".chatQuote")).to_contain_text(QUOTE)
        expect(page.locator(".nt")).to_have_count(0)
        out = cli("wait", pid, code=4)
        assert QUOTE in out and "how much is it all apart?  <- new" in out, out
        expect(page.locator(".chatWait")).to_have_text("The agent is thinking…")
        cli("reply", pid, "chat", "From 10 to 16 euros.")
        expect(rows).to_have_count(2)
        expect(page.locator(".chatWait")).to_have_text("")

        # 2. a talk: Enter sends, answers arrive while the next text is being written
        for i in range(2):
            field.fill(f"question {i}")
            field.press("Enter")
            expect(rows).to_have_count(3 + 2 * i)
            field.fill("still typing")
            assert f"question {i}  <- new" in cli("wait", pid, code=4)
            cli("reply", pid, "chat", f"answer {i}")
            expect(rows).to_have_count(4 + 2 * i)
            expect(field).to_have_value("still typing")
        field.fill("first")
        field.press("Shift+Enter")
        field.press_sequentially("second")
        expect(field).to_have_value("first\nsecond")
        field.fill("")

        # 2a. pictures: paste, drop, pick, remove before sending; a message with pictures only; the agent gets the files
        put = """([kind, w, h, n]) => new Promise(done => { const c = document.createElement('canvas'); c.width = w; c.height = h;
            const g = c.getContext('2d'); g.fillStyle = '#3a7'; g.fillRect(0, 0, w, h); g.fillStyle = '#fff'; g.fillRect(w / 4, h / 4, w / 2, h / 2);
            c.toBlob(b => { const dt = new DataTransfer(); for (let i = 0; i < n; i++) dt.items.add(new File([b], 'image.png', {type: 'image/png'}));
              const t = document.querySelector('#chat textarea');
              t.dispatchEvent(kind === 'paste' ? new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true})
                : new DragEvent('drop', {dataTransfer: dt, bubbles: true, cancelable: true})); done(); }); })"""
        thumbs, count = page.locator(".chatFile"), rows.count()
        page.evaluate(put, ["paste", 640, 400, 1])
        page.evaluate(put, ["drop", 3000, 1000, 1])
        expect(thumbs).to_have_count(2)
        png = folder / "pick.png"
        page.locator("header").first.screenshot(path=str(png))
        page.locator(".chatPick input").set_input_files(str(png))
        expect(thumbs).to_have_count(3)
        shot(page, "pictures-form")
        thumbs.nth(2).locator(".rm").click()
        expect(thumbs).to_have_count(2)
        page.evaluate(put, ["paste", 50, 50, 5])
        expect(thumbs).to_have_count(5)
        expect(page.locator(".chatForm .errline")).to_contain_text("No more than 5")
        for _ in range(3):
            thumbs.last.locator(".rm").click()
        broken = folder / "broken.png"
        broken.write_bytes(b"not a picture")
        page.locator(".chatPick input").set_input_files(str(broken))
        expect(page.locator(".chatForm .errline")).to_contain_text("Could not open")
        expect(thumbs).to_have_count(2)
        field.press("Enter")
        expect(rows).to_have_count(count + 1)
        expect(thumbs).to_have_count(0)
        expect(rows.last.locator(".chatPic img")).to_have_count(2)
        page.wait_for_function("[...document.querySelectorAll('.chatPics img')].every(i => i.naturalWidth)")
        assert page.evaluate("[...document.querySelectorAll('.chatPics img')].map(i => i.naturalWidth)") == [640, 2000]
        rows.last.locator(".chatPic").first.click()
        expect(page.locator("#lb")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator("#lb")).to_be_hidden()
        out = cli("wait", pid, code=4)
        paths = [Path(line.split("file: ")[1]) for line in out.splitlines() if "file: " in line]
        assert len(paths) == 2 and all(p.read_bytes().startswith(b"\x89PNG") for p in paths), out
        cli("reply", pid, "chat", "I see both pictures.")
        expect(rows).to_have_count(count + 2)
        shot(page, "desktop")

        # 3. the quote leads back to its place, also from another question
        page.locator(".opt:visible").first.click()
        page.locator(".dock .solid").click()
        expect(page.locator("h2:visible").first).to_contain_text("How much is")
        page.locator(".chatQuote").first.click()
        expect(page.locator("mark[data-note=chat]")).to_have_text(QUOTE)

        # 4. (the answer to question 1 may still be on its way: it must survive the new version) the agent changes the page: same document, same question, same draft, kept answer
        page.locator(".dock .solid").click()
        field.fill("draft text")
        data["questions"][1]["options"].insert(1, {"label": "€12"})
        src.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        cli("publish", str(src), "--chat", "Question 2: added the option €12")
        expect(page.locator(".opt:visible", has_text="€12")).to_be_visible(timeout=9000)
        expect(page.locator(".conflict")).to_have_count(0)
        assert "box" in page.evaluate("p => fetch(`/api/pages/${p}/state`).then(r => r.json()).then(s => s.answers)", pid)
        expect(page.locator(".chatMsg.change")).to_contain_text("Page changed")
        expect(field).to_have_value("draft text")
        assert page.evaluate("window.sameDocument"), "the page was reloaded"
        shot(page, "changed")
        page.locator(".chatMsg.change .linkbtn").click()
        expect(page.locator("h2:visible").first).to_contain_text("How much is")
        field.fill("")

        # 5. collapse is remembered, the button counts new answers
        page.locator("#chat header .x").click()
        page.reload()
        expect(page.locator(".dock .chatBtn")).to_be_visible()
        expect(chat).to_be_hidden()
        cli("reply", pid, "chat", "one more thing")
        expect(page.locator(".dock .chatBtn")).to_have_text("Chat · 1")
        page.locator(".dock .chatBtn").click()
        expect(rows.last).to_contain_text("one more thing")

        # 6. phone: a button in the dock, the chat takes the whole screen, "back" closes it
        for width in (390, 320):
            phone = open_page(viewport={"width": width, "height": 780}, is_mobile=True, has_touch=True, device_scale_factor=2,
                              user_agent="Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 Chrome/143.0.0.0 Mobile Safari/537.36")
            expect(phone.locator(".dock .chatBtn")).to_be_visible()
            expect(phone.locator("#chat")).to_be_hidden()
            no_overflow(phone)
            shot(phone, f"phone-{width}")
            phone.locator(".dock .chatBtn").tap()
            box = phone.locator("#chat").bounding_box()
            assert (box["width"], box["height"]) == (width, 780), box
            no_overflow(phone)
            shot(phone, f"phone-{width}-chat")
            before = phone.locator(".chatMsg").count()
            phone.evaluate(put, ["paste", 640, 400, 5])
            expect(phone.locator(".chatFile")).to_have_count(5)
            no_overflow(phone)
            shot(phone, f"phone-{width}-pictures")
            if width == 390:  # on a phone Enter breaks the line, the button sends
                phone.locator("#chat textarea").fill("from the phone")
                phone.locator("#chat textarea").press("Enter")
                phone.locator("#chat textarea").press_sequentially("second line")
                expect(phone.locator("#chat textarea")).to_have_value("from the phone\nsecond line")
                expect(phone.locator(".chatMsg")).to_have_count(before)
                phone.locator(".chatSend").tap()
                expect(phone.locator(".chatMsg")).to_have_count(before + 1)
                cli("wait", pid, code=4)
                cli("reply", pid, "chat", "got it")
            phone.go_back()
            expect(phone.locator("#chat")).to_be_hidden()
            assert pid in phone.url
            phone.context.close()

        # a laptop whose main pointer is a touch screen: Enter sends
        touch = open_page(viewport={"width": 1280, "height": 800}, is_mobile=True, has_touch=True)
        assert touch.evaluate("matchMedia('(pointer: coarse)').matches")
        before = touch.locator(".chatMsg").count()
        touch.locator("#chat textarea").fill("from the laptop")
        touch.locator("#chat textarea").press("Enter")
        expect(touch.locator(".chatMsg")).to_have_count(before + 1)
        cli("wait", pid, code=4)
        cli("reply", pid, "chat", "got it")
        touch.context.close()

        # an old discussion inside a note (before the chat) still opens and goes on
        old = page.request.post(f"{url}/api/pages/{pid}/notes", data={"target": {"kind": "text", "block": "q:price", "quote": "euros"},
                                                                      "label": None, "text": "old question", "ask": True}).json()
        cli("reply", pid, old["id"], "old answer")
        page.reload()
        note = page.locator(".nt", has_text="old question")
        expect(note).to_contain_text("old answer")
        note.locator("textarea").fill("follow-up")
        note.locator(".btn", has_text="Ask").click()
        expect(note).to_contain_text("follow-up")
        assert "QUESTION in a mini-thread" in cli("wait", pid, code=4)
        cli("reply", pid, old["id"], "and its answer")
        expect(note).to_contain_text("and its answer")

        # 7. everything answered: the chat closes for new messages, the report has the talk
        page.locator(".opt:visible", has_text="€12").click()
        page.locator(".dock .solid").click()
        page.locator(".result .solid").click()
        expect(page.locator(".chatOver")).to_be_visible()
        expect(field).to_be_hidden()
        shot(page, "sent")
        out = cli("wait", pid)
        assert "Chat on the page" in out and "€12" in out and "UNANSWERED" not in out, out

        # 8. archive: the talk stays readable
        cli("archive", pid)
        page.reload()
        expect(chat).to_be_visible()
        expect(field).to_be_hidden()
        # The only expected refusal: the answer that met the new version (step 4) and was sent again.
        errors = [e for e in errors if not (e.startswith("409 ") and e.endswith("/answers/box"))]
        assert not errors, errors
        browser.close()
    print("PASS chat: quote, talk, change in place, collapse, phone 390 and 320, old discussion, end, archive")


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        key = secrets.token_hex(24)
        (folder / 'key').write_text(key)
        env = dict(os.environ, NOD_ORIGIN=url, NOD_PUBLIC_URL=url, NOD_DATA=str(folder / 'store'),
                   NOD_URL=url, NOD_KEY=key, NOD_KEY_FILE=str(folder / 'key'),
                   TMPDIR=str(folder))
        proc = subprocess.Popen([sys.executable, "server.py", "--dev", "--host", "127.0.0.1", "--port", str(port)],
                                cwd=ROOT / 'service/nod', env=env)
        try:
            for _ in range(60):
                try:
                    with urllib.request.urlopen(url + "/healthz", timeout=1):
                        break
                except OSError:
                    time.sleep(.1)
            run(url, folder, env)
        finally:
            proc.terminate()
            proc.wait(timeout=10)
