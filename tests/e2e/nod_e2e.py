"""Browser end-to-end check of the nod page UI (phone touch viewport + desktop), against the real server.

Not part of `unittest discover` (no test_*.py name, needs Docker + a Playwright image).
Run from the repo root on a host with Python 3.12+ and Docker:

    python3 tests/e2e/nod_e2e.py [--shots /tmp/nod-e2e-shots]

The host part starts service/nod/server.py in --dev mode on 127.0.0.1:8798 with a temp data dir, seeds pages
with the agent CLI nod.py, then runs this same file inside mcr.microsoft.com/playwright/python (host network)
with --inner (the image has the browsers only; the playwright package is pip-installed inside the container). Exit code 0 = every step passed.
"""
import argparse, base64, json, os, re, shutil, subprocess, sys, tempfile, time, traceback, urllib.request, zlib
from pathlib import Path

PORT = 8798
BASE = f"http://127.0.0.1:{PORT}"
IMAGE = "mcr.microsoft.com/playwright/python:v1.49.0-jammy"
REPO = Path(__file__).resolve().parents[2]
NOD = REPO / "plugins/nod/skills/decision-pages/nod.py"
QUOTE_V1 = "Make the page clear on a phone."
QUOTE_V2 = "Make the page convenient on a phone and a computer."


def svg(color):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="400" viewBox="0 0 1200 400">'
            f'<rect width="1200" height="400" fill="#233"/><rect x="60" y="60" width="500" height="280" fill="{color}"/>'
            f'<circle cx="900" cy="200" r="120" fill="#e2ad45"/><text x="80" y="220" font-size="48" fill="#fff">diagram</text></svg>')


def page_data(v2, tag):
    brief = {"goal": QUOTE_V2 if v2 else QUOTE_V1, "in": "The page list and the question cards.", "out": "Login and permissions.",
             "done": "Everything is checked in a browser.", "assumptions": ["The phone is the main device.", "The theme is dark."]}
    qs = [
        {"id": "q1", "title": "Where to keep the panel?" + tag,
         "context": ("The panel can be " + ("pin at the bottom of the screen so it is always under the thumb. " if v2 else "keep at the top. ")
                     + "First sentence about convenience. Second sentence: keep it next to the text so it does not get lost. Third sentence at the end of the paragraph."),
         "images": [{"src": "a.png", "caption": "Option A"}, {"src": "b.png", "caption": "Option B"}],
         "options": [{"label": "Top", "desc": "As now"}, {"label": "Bottom", "desc": "Under the thumb", "recommended": True},
                     {"label": "Floating"}]},
        {"id": "q2", "title": "Which view to choose?", "context": "Pick by the picture.",
         "options": [{"label": "Dense", "image": "a.png", "desc": "A lot on the screen"},
                     {"label": "Spacious", "image": "b.png", "recommended": True}]},
        {"id": "q3", "title": "What else matters?", "context": "A free answer."},
    ]
    if v2:
        qs.append({"id": "q4", "title": "A new question about color", "context": "Appeared in the new version.",
                   "options": [{"label": "Dark", "recommended": True}, {"label": "Light"}]})
    return {"title": "Control panel" + tag, "eyebrow": "e2e", "intro": "Checking the page by hand.", "brief": brief,
            "sections": [{"id": "s1", "title": "How it works",
                          "text": ["The first paragraph of the section with plain text to select.", "The second paragraph of the section."]},
                         {"id": "s2", "title": "Diagram", "text": ["A wide picture below."],
                          "images": [{"src": "wide.svg", "caption": "Diagram", "wide": True}]}],
            "questions": qs}


def host_req(method, path, body=None):
    r = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                               headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=20) as f:
        return json.load(f)


def nod(env, *args):
    r = subprocess.run([sys.executable, str(NOD), *args], env=env, capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise SystemExit(f"nod.py {args} failed: {r.stdout}{r.stderr}")
    return r.stdout


def seed(tmp, env):
    def publish(pid, v2, tag, color):
        d = tmp / "seed" / pid
        d.mkdir(parents=True, exist_ok=True)
        (d / "a.png").write_bytes(make_png(800, 600))
        (d / "b.png").write_bytes(make_png(800, 600, seed=90))
        (d / "wide.svg").write_text(svg(color))
        (d / "data.json").write_text(json.dumps(page_data(v2, tag), ensure_ascii=False))
        nod(env, "publish", str(d / "data.json"), "--id", pid)
    for pid in ("demo-phone", "demo-desk"):
        publish(pid, False, "", "#6cc3a6")
        host_req("POST", f"/api/pages/{pid}/seen")
        publish(pid, True, "", "#c36c6c")
    publish("demo-done", False, " (done)", "#6cc3a6")
    host_req("POST", "/api/pages/demo-done/done")
    publish("demo-old", False, " (archive)", "#6cc3a6")
    nod(env, "archive", "demo-old")


def host_main(shots):
    tmp = Path(tempfile.mkdtemp(prefix="nod-e2e-"))
    (tmp / "data").mkdir()
    (tmp / "home/.config/nod").mkdir(parents=True)
    (tmp / "key").write_text("e2e-key\n")
    (tmp / "home/.config/nod/key").write_text("e2e-key\n")
    env = dict(os.environ, HOME=str(tmp / "home"), NOD_URL=BASE)
    senv = dict(os.environ, NOD_DATA=str(tmp / "data"), NOD_KEY_FILE=str(tmp / "key"), NOD_PUBLIC_URL=BASE)
    srv = subprocess.Popen([sys.executable, str(REPO / "service/nod/server.py"), "--host", "127.0.0.1", "--port", str(PORT), "--dev", "--classic"],
                           env=senv, stdout=open(tmp / "server.log", "w"), stderr=subprocess.STDOUT)
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(BASE + "/healthz", timeout=1); break
            except Exception:
                time.sleep(0.2)
        seed(tmp, env)
        for old in Path(shots).glob("*.png"):
            old.unlink()
        Path(shots).mkdir(parents=True, exist_ok=True)
        cmd = ["docker", "run", "--rm", "--network", "host", "-v", f"{tmp}:/work", "-v", f"{REPO}:/repo:ro",
               "-v", f"{Path(shots).resolve()}:/shots", "-e", "HOME=/work/home", "-e", f"NOD_URL={BASE}", "-w", "/work", IMAGE,
               "sh", "-c", "pip install -q playwright==1.49.0 && python3 /repo/tests/e2e/nod_e2e.py --inner"]
        return subprocess.call(cmd)
    finally:
        srv.terminate(); srv.wait(10)
        shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------ inner (inside the Playwright container)
def make_png(w=640, h=400, seed=0):
    raw = b"".join(b"\x00" + b"".join(bytes(((x * 255 // w + seed) % 256, y * 255 // h, 120)) for x in range(w)) for y in range(h))
    def chunk(t, d):
        c = struct_pack(len(d)) + t + d
        return c + struct_pack(zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct_pack(w) + struct_pack(h) + b"\x08\x02\x00\x00\x00") + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def struct_pack(n):
    return n.to_bytes(4, "big")


class Fail(Exception):
    pass


def inner_main():
    from playwright.sync_api import sync_playwright
    key = Path("/work/key").read_text().strip()
    png = Path("/work/shot.png"); png.write_bytes(make_png())
    results = []

    def api_answers(pid):
        r = urllib.request.Request(f"{BASE}/api/agent/pages/{pid}/answers?peek=1", headers={"Authorization": "Bearer " + key})
        return json.load(urllib.request.urlopen(r, timeout=10))

    def api_reply(pid, nid, text):
        r = urllib.request.Request(f"{BASE}/api/agent/pages/{pid}/notes/{nid}/messages", method="POST",
                                   data=json.dumps({"text": text}).encode(),
                                   headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        urllib.request.urlopen(r, timeout=10).read()
    api_answers.reply = api_reply

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for kind in ("phone", "desktop"):
            if kind == "phone":
                ctx = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, device_scale_factor=2, locale="ru-RU")
            else:
                ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="ru-RU")
            run_context(kind, ctx, api_answers, results, png)
            ctx.close()
        browser.close()
    bad = [r for r in results if r[2] != "pass"]
    for r in results:
        print(f"{r[0]:8} {r[1]:42} {r[2]}" + (f"  {r[3]}" if r[3] else ""))
    print("FAILED" if bad else "ALL PASSED", len(results), "steps")
    return 1 if bad else 0


def run_context(kind, ctx, api_answers, results, png):
    phone = kind == "phone"
    pid = "demo-phone" if phone else "demo-desk"
    page = ctx.new_page()
    errors, ignore = [], [False]
    page.on("console", lambda m: errors.append("console " + m.text) if m.type in ("error", "warning") and not (ignore[0] and "Failed to load resource" in m.text) else None)
    page.on("pageerror", lambda e: errors.append("pageerror " + str(e)))
    cdp = ctx.new_cdp_session(page) if phone else None
    shot_n = [0]

    def shot(name):
        if phone:
            shot_n[0] += 1
            page.screenshot(path=f"/shots/{name}.png")

    def tap(loc, **kw):
        if phone:
            loc.tap(**kw)
        else:
            loc.click(**kw)

    def until(fn, what, timeout=8):
        end = time.time() + timeout
        while time.time() < end:
            try:
                v = fn()
                if v:
                    return v
            except Exception:
                pass
            page.wait_for_timeout(100)
        raise Fail("timeout: " + what)

    def check(c, msg):
        if not c:
            raise Fail(msg)

    def audit(label):
        issues = page.evaluate("""() => {
          const out = [], de = document.documentElement;
          if (de.scrollWidth > de.clientWidth) out.push('hscroll ' + de.scrollWidth + '>' + de.clientWidth);
          for (const e of document.querySelectorAll('button, a[href], input, textarea, label.pick')) {
            const r = e.getBoundingClientRect(), cs = getComputedStyle(e);
            if (!e.getClientRects().length || cs.visibility === 'hidden' || e.closest('[hidden]')) continue;
            if (e.type === 'file') continue;
            if (r.width < 39.5 || r.height < 39.5) out.push('small ' + e.tagName + '.' + e.className + ' "' + (e.textContent || '').trim().slice(0, 20) + '" ' + Math.round(r.width) + 'x' + Math.round(r.height));
          }
          return out;
        }""")
        check(not issues, f"audit {label}: {issues}")

    def pageurl(q=""):
        page.goto(f"{BASE}/p/{pid}{q}")
        page.wait_for_selector(".card, .banner")

    def step(num, name, fn):
        errors.clear()
        try:
            fn()
            audit(name)
            check(not errors, "browser errors: " + "; ".join(errors[:3]))
            results.append((kind, f"{num} {name}", "pass", ""))
        except Exception as e:
            line = [f.lineno for f in traceback.extract_tb(e.__traceback__) if f.filename == __file__][-1]
            results.append((kind, f"{num} {name}", "FAIL", f"line {line}: " + str(e).splitlines()[0][:300]))
            try:
                page.screenshot(path=f"/shots/FAIL-{kind}-{num}.png")
                page.unroute_all(); ignore[0] = False
                page.goto(f"{BASE}/p/{pid}"); page.wait_for_selector(".card")  # drop overlays left by the failed step
            except Exception:
                pass
        shot(f"{num:02d}-{name.replace(' ', '_')}")

    def center(loc):
        loc.scroll_into_view_if_needed()
        b = loc.bounding_box()
        return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2

    # ---- 1 inbox
    def s_inbox():
        page.goto(BASE + "/")
        page.wait_for_selector(".row-card")
        heads = page.locator(".grp h2").all_text_contents()
        check(heads == ["Waiting for your answer", "Answered, work in progress", "Archive"], f"groups {heads}")
        check(page.locator(".grp .chip").first.inner_text() == str(page.locator(".row-card.wait").count()), "wait count chip")
        check(re.search(r"1 new question", page.locator(".row-card.wait .chip").first.inner_text()), "new questions chip")
        check(page.locator(".row-card").count() == 4, "rows")
        check(page.locator(".row-card", has_text="read-only").count() == 1, "archive row")
        tap(page.locator(f'a.row-card[href="/p/{pid}"]'))
        page.wait_for_selector("#app .card")
        check(page.url.endswith("/p/" + pid), "link opens page")
        # first visit after v2: quiet change banner, text without marks
        banner = page.locator(".banner").first.inner_text()
        check("Page updated" in banner and "task brief" in banner and "new question" in banner, "banner " + banner)
        check(page.locator(".chip", has_text="changed").count() == 0 and page.locator(".chip", has_text="new").count() == 0, "no change chips")
        check(page.locator("ins, del").count() == 0, "no word diff")
        check(QUOTE_V2 in page.locator(".brief").inner_text(), "brief shows new text")
        check(page.get_by_role("button", name="got it").count() == 0, "no \"got it\" button")
        check(page.get_by_role("link", name="previous version").count() == 1, "previous version link")
        tap(page.get_by_text("← all pages"))
        page.wait_for_selector(".row-card")
        check(page.url.rstrip("/") == BASE, "back link")
    step(1, "inbox", s_inbox)

    # ---- 7 change banner goes away by itself; the old version stays readable
    def s_marks():
        pageurl()
        until(lambda: (page.reload(), page.wait_for_selector("#q-q1"), page.locator(".banner").count() == 0)[2], "banner gone on the next visit")
        check(page.locator("ins, del").count() == 0 and page.locator(".chip", has_text="new").count() == 0, "still no marks")
        pageurl("?v=1")
        page.wait_for_selector(".banner.ro")
        check("Previous version 1" in page.locator(".banner.ro").inner_text(), "ro banner")
        src = page.locator(".shots img").first.get_attribute("src")
        check("v=1" in src, "old picture src " + src)
        old = urllib.request.urlopen(BASE + src).read()
        cur = urllib.request.urlopen(BASE + src.split("?")[0]).read()
        check(old != cur, "old picture differs from current")
        pageurl()
    step(7, "change banner", s_marks)

    # ---- 8 accept all
    def s_accept():
        pageurl()
        b = page.get_by_role("button", name=re.compile("Accept all"))
        check("(3)" in b.inner_text(), "accept count " + b.inner_text())
        tap(b)
        until(lambda: sum(1 for q in ("q1", "q2", "q4") if api_answers(pid)["answers"].get(q, {}).get("via") == "accept-all") == 3, "via stored")
        a = api_answers(pid)
        check(a["answers"]["q1"]["choice"] == "Bottom" and a["answers"]["q2"]["choice"] == "Spacious", "recommended choices")
        check("q3" not in a["answers"], "q3 not marked")
        check(a["done"] == [], "accept-all must not send done")
        check(page.locator(".via", has_text="Marked by the").count() == 3, "via lines")
        check(page.get_by_role("button", name=re.compile("Accept all")).is_hidden(), "button hidden after")
    step(8, "accept all", s_accept)

    # ---- 2 pick option, comment, persist
    def s_pick():
        tap(page.locator('#q-q1 .opt[data-label="Top"]'))
        until(lambda: api_answers(pid)["answers"]["q1"]["choice"] == "Top" and not api_answers(pid)["answers"]["q1"].get("via"), "choice stored without via")
        tap(page.locator('#q-q1 .opt[data-label="Floating"]'))
        until(lambda: api_answers(pid)["answers"]["q1"]["choice"] == "Floating", "changed choice")
        ta = page.locator("#q-q1 textarea")
        tap(ta); page.keyboard.type("A comment about the panel is needed", delay=15)
        until(lambda: api_answers(pid)["answers"]["q1"].get("note") == "A comment about the panel is needed", "note stored (debounced)")
        t3 = page.locator("#q-q3 textarea"); tap(t3); page.keyboard.type("A free answer")
        until(lambda: api_answers(pid)["answers"].get("q3", {}).get("note") == "A free answer", "free text stored")
        page.reload(); page.wait_for_selector("#q-q1")
        check(page.locator("#q-q1 .opt[aria-pressed=true]").get_attribute("data-label") == "Floating", "choice persists")
        check(page.locator("#q-q1 textarea").input_value() == "A comment about the panel is needed", "note persists")
        check(page.locator("#q-q3 textarea").input_value() == "A free answer", "free text persists")
        check("Answered 4 of 4" in page.locator(".progress").inner_text(), "progress " + page.locator(".progress").inner_text())
    step(2, "pick option and comment", s_pick)

    # ---- 3 pick by picture
    def s_picpick():
        tap(page.locator('#q-q2 .opt[data-label="Dense"] img'))
        until(lambda: api_answers(pid)["answers"]["q2"]["choice"] == "Dense", "picture tap selects")
        check(page.locator("#lb").is_hidden(), "lightbox must stay closed")
        tap(page.locator("#q-q2 .optzoom").nth(1))
        page.wait_for_selector("#lb:not([hidden])")
        check(api_answers(pid)["answers"]["q2"]["choice"] == "Dense", "zoom must not select")
        check(page.locator("#q-q2 .opt[aria-pressed=true]").get_attribute("data-label") == "Dense", "ui choice unchanged")
        tap(page.locator("#lbClose"))
        page.wait_for_selector("#lb", state="hidden")
    step(3, "pick by picture", s_picpick)

    # ---- 4 lightbox
    def s_lightbox():
        img = page.locator("#q-q1 .shots img").first
        tap(img)
        page.wait_for_selector("#lb:not([hidden])")
        audit("lightbox open")
        until(lambda: page.evaluate("document.getElementById('lbImg').naturalWidth") > 0, "lb image loaded")
        until(lambda: page.evaluate("document.getElementById('lbImg').getBoundingClientRect().width") > 10, "lb sized")
        w0 = page.evaluate("document.getElementById('lbImg').getBoundingClientRect().width")
        b = page.locator("#lbImg").bounding_box()
        pos = {"x": b["width"] * 0.5, "y": b["height"] * 0.2}
        tap(page.locator("#lbImg"), position=pos)
        if phone:  # a finger zooms with a double tap, a single one does nothing
            page.wait_for_timeout(500)
            check(abs(page.evaluate("document.getElementById('lbImg').getBoundingClientRect().width") - w0) < 3, "single tap keeps size")
            tap(page.locator("#lbImg"), position=pos); tap(page.locator("#lbImg"), position=pos)
        until(lambda: page.evaluate("document.getElementById('lbImg').getBoundingClientRect().width") > w0 * 1.5, "tap zooms in")
        zoom_w = page.evaluate("document.getElementById('lbImg').getBoundingClientRect().width")
        # zoom happened at the tapped spot: the tapped image point (50% x, 20% y) stays near the tap
        r = page.evaluate("(() => { const i = document.getElementById('lbImg').getBoundingClientRect(); return [i.left, i.top, i.width, i.height]; })()")
        px, py = b["x"] + pos["x"], b["y"] + pos["y"]
        fx, fy = (px - r[0]) / r[2], (py - r[1]) / r[3]
        view = page.locator("#lbView").bounding_box()
        vw = view["width"]
        if r[2] > vw:  # the zoomed picture overflows the view: the tapped spot must stay under the finger
            tall = r[3] > view["height"]  # a side that fits is centred instead
            check(abs(fx - 0.5) < 0.06 and (not tall or abs(fy - 0.2) < 0.06), f"zoom anchored at tap: image fraction under tap {fx:.2f},{fy:.2f}")
        else:  # smaller than the view: it must stay centred, not jump to the left edge
            check(abs((r[0] + r[2] / 2) - (b["x"] + vw / 2 - (b["x"] - page.locator("#lbView").bounding_box()["x"]))) < 3, "zoomed picture centred")
        tap(page.locator("#lbOut"))
        until(lambda: page.evaluate("document.getElementById('lbImg').getBoundingClientRect().width") < zoom_w * 0.9, "zoom out")
        tap(page.locator("#lbFit"))
        until(lambda: abs(page.evaluate("document.getElementById('lbImg').getBoundingClientRect().width") - w0) < 3, "fit")
        tap(page.locator("#lbNext"))
        check("Option B" in page.locator("#lbCap").inner_text() and "2 of 2" in page.locator("#lbCap").inner_text(), "next " + page.locator("#lbCap").inner_text())
        tap(page.locator("#lbPrev"))
        check("Option A" in page.locator("#lbCap").inner_text(), "prev")
        tap(page.locator("#lbClose")); check(page.locator("#lb").is_hidden(), "close by x")
        tap(img); page.wait_for_selector("#lb:not([hidden])")
        page.keyboard.press("Escape"); check(page.locator("#lb").is_hidden(), "close by Esc")
        tap(img); page.wait_for_selector("#lb:not([hidden])")
        until(lambda: page.evaluate("document.getElementById('lbImg').getBoundingClientRect().width") > 10, "lb sized again")
        vb = page.locator("#lbView").bounding_box(); ib = page.locator("#lbImg").bounding_box()
        side, top = ib["x"] - vb["x"], ib["y"] - vb["y"]  # tap in the wider margin
        beside = {"x": side / 2, "y": vb["height"] / 2} if side > top else {"x": vb["width"] / 2, "y": top / 2}
        check(max(side, top) > 8, "room beside picture")
        tap(page.locator("#lbView"), position=beside)
        check(page.locator("#lb").is_hidden(), "close by tap beside picture")
    step(4, "lightbox", s_lightbox)

    # ---- 5 text note
    def select_phrase(block, phrase):
        rect = page.evaluate("""([sel, phrase]) => {
          const root = document.querySelector(sel), w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
          let n; while ((n = w.nextNode()) && !n.data.includes(phrase));
          const i = n.data.indexOf(phrase), r = document.createRange();
          n.parentElement.scrollIntoView({block: 'center'});
          r.setStart(n, i); r.setEnd(n, i + 1); const a = r.getBoundingClientRect();
          r.setStart(n, i + phrase.length - 1); r.setEnd(n, i + phrase.length); const b = r.getBoundingClientRect();
          return [a.left + 1, a.top + a.height / 2, b.right - 1, b.top + b.height / 2];
        }""", [block, phrase])
        if phone:
            page.evaluate("""([sel, phrase]) => {
              const root = document.querySelector(sel), w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
              let n; while ((n = w.nextNode()) && !n.data.includes(phrase));
              const i = n.data.indexOf(phrase), r = document.createRange();
              r.setStart(n, i); r.setEnd(n, i + phrase.length);
              const s = getSelection(); s.removeAllRanges(); s.addRange(r);
              for (const t of ['touchend', 'pointerup']) document.dispatchEvent(new Event(t, {bubbles: true}));
            }""", [block, phrase])
        else:
            page.mouse.move(rect[0], rect[1]); page.mouse.down(); page.mouse.move(rect[2], rect[3], steps=8); page.mouse.up()

    def pop_in_view(narrow, from_selection=True):
        if from_selection:
          # Selecting text must only show the "Note" button: no popover, no focus change, no scroll.
          y0 = page.evaluate("scrollY")
          until(lambda: page.locator(".selchip:visible").count() == 1, "note button appears")
          page.wait_for_timeout(600)
          check(page.locator(".pop").count() == 0, "popover does not open by itself")
          check(page.evaluate("document.activeElement.tagName") != "TEXTAREA", "selection does not move focus")
          check(abs(page.evaluate("scrollY") - y0) < 2, "selection does not scroll the page")
          check(page.evaluate("getSelection().toString().length") > 0, "selection is kept")
          (page.locator(".selchip").tap() if narrow else page.locator(".selchip").click())
        until(lambda: page.locator(".pop").count() == 1, "popover appears")
        page.wait_for_timeout(900)  # smooth scroll
        b = page.locator(".pop").bounding_box()
        vp = page.viewport_size
        check(b["x"] >= 0 and b["x"] + b["width"] <= vp["width"] + 0.5, f"popover horizontally inside viewport {b}")
        check(b["y"] >= 0 and b["y"] + b["height"] <= vp["height"] + 0.5, f"popover vertically inside viewport {b}")
        check(b["y"] + b["height"] <= vp["height"] - 8, f"popover not glued to the bottom edge {b}")
        audit("popover open")

    def s_note():
        phrase = "keep it next to the text"
        select_phrase('[data-block="q:q1"]', phrase)
        pop_in_view(phone)
        check(phrase in page.locator(".pop .qq").inner_text(), "popover quotes selection")
        shot("05a-popover")
        tap(page.locator(".pop .labs button", has_text="unclear"))
        check(page.locator(".pop").count() == 1, "popover survives label tap")
        check(page.locator(".pop .labs button[aria-pressed=true]").inner_text() == "unclear", "label pressed")
        tap(page.locator(".pop textarea")); page.keyboard.type("What does lost mean?")
        tap(page.locator(".pop .btn", has_text="Save"))
        until(lambda: len(api_answers(pid)["notes"]) == 1, "note stored")
        n = api_answers(pid)["notes"][0]
        check(n["target"]["quote"] == phrase and n["label"] == "unclear" and n["text"] == "What does lost mean?", f"note content {n}")
        check(page.locator("#q-q1 mark.hl").inner_text() == phrase, "highlight")
        page.reload(); page.wait_for_selector("#q-q1 mark.hl")
        check(page.locator("#q-q1 mark.hl").inner_text() == phrase, "highlight after reload")
        tap(page.locator("#q-q1 .nt .x"))
        until(lambda: api_answers(pid)["notes"] == [], "note deleted")
        check(page.locator("#q-q1 mark.hl").count() == 0, "highlight removed")
        # a second note stays for the screenshot
        select_phrase('[data-block="sec:s1"]', "plain text")
        pop_in_view(phone)
        tap(page.locator(".pop .labs button", has_text="good")); tap(page.locator(".pop .btn", has_text="Save"))
        until(lambda: len(api_answers(pid)["notes"]) == 1, "second note")
        page.locator("#q-q1 .nt, [data-block='sec:s1']").first.scroll_into_view_if_needed()
    step(5, "text note", s_note)

    def s_thread():
        phrase = "Third sentence"
        select_phrase('[data-block="q:q1"]', phrase)
        pop_in_view(phone)
        tap(page.locator(".pop textarea")); page.keyboard.type("Why is it here?")
        tap(page.locator(".pop .btn", has_text="Ask"))
        until(lambda: len(api_answers(pid)["notes"]) == 2, "question stored")
        nid = [n for n in api_answers(pid)["notes"] if n["target"].get("quote") == phrase][0]["id"]
        api_answers.reply(pid, nid, "To end the paragraph.")
        row = page.locator("#q-q1 .nt.row")
        if phone:
            until(lambda: "1 answer" in row.inner_text(), "row shows the answer count")
            check(page.locator("#q-q1 .nt .msg").count() == 0, "no copy of the messages in the list")
            page.locator("#sheet .msg.claude").wait_for()
            audit("thread sheet")
            shot("05b-sheet")
            tap(page.locator("#sheet .sheet-bar .x"))
            row.scroll_into_view_if_needed()
            shot("05c-row")
            vp = page.viewport_size
            page.set_viewport_size({"width": 844, "height": 390})
            page.locator("#q-q1 .nt .msg.claude").wait_for()
            check(row.count() == 0, "turned sideways: the thread is inline again")
            page.set_viewport_size(vp)
            row.wait_for()
            tap(row)
            page.locator("#sheet .msg.claude").wait_for()
            tap(page.locator("#sheet .del"))
        else:
            page.locator("#q-q1 .nt .msg.claude").wait_for()
            check(row.count() == 0, "wide screen keeps the thread inline")
            tap(page.locator("#q-q1 .nt .x"))
        until(lambda: len(api_answers(pid)["notes"]) == 1, "thread note deleted")
        check(page.locator("#sheet").count() == 0 and page.locator("#q-q1 .nt").count() == 0, "sheet and row gone")
    step(51, "mini-thread", s_thread)

    def s_column():
        if phone:
            return
        before = {n["id"] for n in api_answers(pid)["notes"]}
        def add(block, quote):
            r = urllib.request.Request(f"{BASE}/api/pages/{pid}/notes", method="POST", headers={"Content-Type": "application/json"},
                                       data=json.dumps({"target": {"kind": "text", "block": block, "quote": quote, "prefix": "", "suffix": ""},
                                                        "label": "good", "text": "Note " + quote}).encode())
            return json.load(urllib.request.urlopen(r, timeout=10))["id"]
        ids = [add("sec:s1", w) for w in ("first", "with", "plain", "text", "select")] + [add("sec:s2", "wide")]
        page.reload(); page.wait_for_selector(".nt")
        page.wait_for_timeout(500)
        boxes = sorted((e.bounding_box() for e in page.locator(".nt").all()), key=lambda b: b["y"])
        check(len(boxes) == len(before) + len(ids), f"all notes drawn {len(boxes)}")
        for a, b in zip(boxes, boxes[1:]):
            check(a["y"] + a["height"] <= b["y"] + 0.5, f"notes of neighbour cards overlap {a} {b}")
        shot("52-column")
        for nid in ids:
            urllib.request.urlopen(urllib.request.Request(f"{BASE}/api/pages/{pid}/notes/{nid}", method="DELETE"), timeout=10).read()
        page.reload(); page.wait_for_selector("#q-q1")
    step(52, "notes column", s_column)

    # ---- 6 image pin
    def s_pin():
        card = page.locator(".card", has=page.locator('[data-block="sec:s2"]'))
        tap(card.get_by_role("button", name="Mark a spot"))
        img = card.locator(".shots img")
        img.scroll_into_view_if_needed()
        bb = img.bounding_box()
        fx, fy = 0.3, 0.6
        tap(img, position={"x": bb["width"] * fx, "y": bb["height"] * fy})
        pop_in_view(phone, from_selection=False)
        tap(page.locator(".pop .labs button", has_text="remove"))
        tap(page.locator(".pop textarea")); page.keyboard.type("This is extra")
        tap(page.locator(".pop .btn", has_text="Save"))
        until(lambda: any(n["target"]["kind"] == "image" for n in api_answers(pid)["notes"]), "pin stored")
        t = [n for n in api_answers(pid)["notes"] if n["target"]["kind"] == "image"][0]["target"]
        check(abs(t["x"] - fx) < 0.02 and abs(t["y"] - fy) < 0.02, f"pin fractions {t['x']},{t['y']}")
        pin = card.locator(".pin"); check(pin.count() == 1 and pin.inner_text().strip() == "1", "numbered pin")
        img.scroll_into_view_if_needed()
        pb = pin.bounding_box(); ib = img.bounding_box()
        tipx, tipy = pb["x"] + pb["width"] / 2, pb["y"] + pb["height"] / 2 + 19.8
        check(abs(tipx - (ib["x"] + ib["width"] * fx)) < 3 and abs(tipy - (ib["y"] + ib["height"] * fy)) < 4, "pin tip at tap point")
        page.reload(); page.wait_for_selector(".pin")
        check(page.locator(".pin").count() == 1, "pin after reload")
        pbtn = page.locator(".card", has=page.locator('[data-block="sec:s2"]')).locator(".nt .x")
        shot("06a-pin")
        tap(pbtn)
        until(lambda: not any(n["target"]["kind"] == "image" for n in api_answers(pid)["notes"]), "pin deleted")
        check(page.locator(".pin").count() == 0, "pin removed from page")
    step(6, "image pin", s_pin)

    # ---- 9 screenshots
    def draw(box, pts):
        if phone:
            def touch(t, p):
                cdp.send("Input.dispatchTouchEvent", {"type": t, "touchPoints": [{"x": p[0], "y": p[1]}] if t != "touchEnd" else []})
            touch("touchStart", pts[0])
            for p in pts[1:]:
                touch("touchMove", p); page.wait_for_timeout(30)
            touch("touchEnd", pts[-1])
        else:
            page.mouse.move(*pts[0]); page.mouse.down()
            for p in pts[1:]:
                page.mouse.move(*p, steps=4)
            page.mouse.up()

    def editor_flow(finish):
        page.wait_for_selector("#ed:not([hidden])")
        audit("editor open")
        b = page.locator("#edCanvas").bounding_box()
        at = lambda fx, fy: (b["x"] + b["width"] * fx, b["y"] + b["height"] * fy)
        if finish == "done":
            tap(page.locator('#ed [data-tool="arrow"]')); draw(b, [at(.2, .2), at(.5, .4), at(.7, .6)])
            tap(page.locator('#ed [data-tool="circle"]')); draw(b, [at(.3, .5), at(.5, .7), at(.6, .8)])
            shot("09a-editor")
            tap(page.locator("#edDone"))
        else:
            tap(page.locator("#edPlain"))
        page.wait_for_selector("#ed", state="hidden")

    def s_shots():
        card = page.locator("#q-q3")
        card.locator(".pick input").set_input_files(str(png))
        editor_flow("done")
        until(lambda: card.locator(".att img").count() == 1, "thumbnail")
        until(lambda: len(api_answers(pid)["answers"]["q3"].get("images", [])) == 1, "image id stored")
        uid = api_answers(pid)["answers"]["q3"]["images"][0]
        up = urllib.request.urlopen(BASE + f"/api/pages/{pid}/uploads/{uid}").read()
        check(up[:4] == b"\x89PNG", "stored upload is png")
        page.reload(); page.wait_for_selector("#q-q3 .att img")
        check(page.locator("#q-q3 .att img").evaluate("i => i.naturalWidth") > 0, "thumbnail loads after reload")
        tap(page.locator("#q-q3 .att .rm"))
        until(lambda: api_answers(pid)["answers"]["q3"].get("images") == [], "removed")
        card.locator(".pick input").set_input_files(str(png)); editor_flow("plain")
        until(lambda: len(api_answers(pid)["answers"]["q3"].get("images", [])) == 1, "plain upload")
        if not phone:
            data = base64.b64encode(png.read_bytes()).decode()
            page.evaluate("""async (b64) => {
              const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
              const dt = new DataTransfer(); dt.items.add(new File([bytes], 'pasted.png', {type: 'image/png'}));
              document.querySelector('#q-q3 textarea').dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true}));
            }""", data)
            editor_flow("plain")
            until(lambda: len(api_answers(pid)["answers"]["q3"].get("images", [])) == 2, "paste upload")
        # fill up to the limit of 5
        while len(api_answers(pid)["answers"]["q3"].get("images", [])) < 5:
            n = len(api_answers(pid)["answers"]["q3"]["images"])
            card.locator(".pick input").set_input_files(str(png)); editor_flow("plain")
            until(lambda: len(api_answers(pid)["answers"]["q3"].get("images", [])) == n + 1, "upload to limit")
        card.locator(".pick input").set_input_files(str(png))
        until(lambda: "No more than 5" in card.locator(".state").inner_text(), "limit message")
        check(page.locator("#ed").is_hidden(), "editor must not open past the limit")
        shot("09b-limit")
    step(9, "screenshots", s_shots)

    # ---- 13 gestures and "back"
    def s_gestures():
        width = lambda: page.evaluate("document.getElementById('lbImg').getBoundingClientRect().width")
        left = lambda: page.evaluate("document.getElementById('lbImg').getBoundingClientRect().left")
        caption = lambda: page.locator("#lbCap").inner_text()
        def history_back():  # as a person does it: the page settles before the next one
            page.evaluate("history.back()"); page.wait_for_timeout(300)
        url = page.url
        img = page.locator("#q-q1 .shots img").first
        def open_viewer():
            tap(img); page.wait_for_selector("#lb:not([hidden])")
            until(lambda: width() > 10 and page.locator("#lbImg").is_visible(), "viewer sized")
        img.scroll_into_view_if_needed()
        y = page.evaluate("scrollY")
        open_viewer()
        history_back(); page.wait_for_selector("#lb", state="hidden")
        page.wait_for_timeout(200)
        check(page.url == url and abs(page.evaluate("scrollY") - y) < 4, f"back keeps page and place: {page.url} {page.evaluate('scrollY')} vs {y}")
        open_viewer(); tap(page.locator("#lbClose")); open_viewer(); history_back(); page.wait_for_selector("#lb", state="hidden")
        check(page.url == url, "close, reopen, back")
        open_viewer(); page.reload(); page.wait_for_selector("#q-q1"); page.wait_for_timeout(500)
        check(page.url == url and page.evaluate("history.state") is None, "reload with the viewer open leaves no extra entry")
        img.scroll_into_view_if_needed()
        if phone:
            def touch(kind, *pts):
                cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": x, "y": py, "id": i} for i, x, py in pts]})
            def slide(a, b, steps=8, wait=20):
                touch("touchStart", (1, *a))
                for k in range(1, steps + 1):
                    touch("touchMove", (1, a[0] + (b[0] - a[0]) * k / steps, a[1] + (b[1] - a[1]) * k / steps)); page.wait_for_timeout(wait)
                touch("touchEnd")
                page.wait_for_timeout(400)
            def pinch(d0, d1):  # the first finger lands and moves before the second one, as real fingers do
                touch("touchStart", (1, cx - d0, cy))
                for k in range(1, 5):
                    touch("touchMove", (1, cx - d0 - k * 6, cy)); page.wait_for_timeout(16)
                a = d0 + 24
                touch("touchStart", (1, cx - a, cy), (2, cx + d0, cy))
                for k in range(1, 11):
                    touch("touchMove", (1, cx - a - (d1 - a) * k / 10, cy), (2, cx + d0 + (d1 - d0) * k / 10, cy)); page.wait_for_timeout(16)
                touch("touchEnd"); page.wait_for_timeout(300)
            open_viewer()
            v = page.locator("#lbView").bounding_box(); cx, cy = v["x"] + v["width"] / 2, v["y"] + v["height"] / 2
            w0 = width()
            pinch(40, 150); check(width() > w0 * 1.8, f"pinch zooms in {w0} -> {width()}")
            x0 = left(); slide((cx, cy), (cx + 80, cy), wait=40)
            check(left() > x0 + 50 and "1 of 2" in caption(), f"one finger moves the zoomed picture {x0} -> {left()}")
            pinch(150, 30); pinch(150, 30); check(abs(width() - w0) < 3, f"pinch back to fit {width()} vs {w0}")
            slide((cx + 120, cy), (cx - 120, cy)); check("2 of 2" in caption(), "swipe left: next " + caption())
            slide((cx - 120, cy), (cx + 120, cy)); check("1 of 2" in caption(), "swipe right: previous " + caption())
            slide((cx, cy), (cx + 25, cy), wait=60); check("1 of 2" in caption(), "short slow slide stays")
            for _ in range(2):
                touch("touchStart", (1, cx, cy)); touch("touchEnd"); page.wait_for_timeout(80)
            until(lambda: width() > w0 * 1.5, "double tap zooms in")
            page.wait_for_timeout(500)
            for _ in range(2):
                touch("touchStart", (1, cx, cy)); touch("touchEnd"); page.wait_for_timeout(80)
            until(lambda: abs(width() - w0) < 3, "double tap back to fit")
            slide((cx, cy - 100), (cx, cy + 200)); page.wait_for_selector("#lb", state="hidden")
            page.wait_for_timeout(200)
            check(page.url == url, "swipe down closes, page stays")
        # a vector picture without its own size fills the screen
        page.route("**/asset/wide.svg", lambda r: r.fulfill(content_type="image/svg+xml", body=
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 80"><rect width="120" height="80" fill="#6cc3a6"/></svg>'))
        page.reload(); page.wait_for_selector("#q-q1")
        tap(page.locator('img[src$="wide.svg"]').first); page.wait_for_selector("#lb:not([hidden])")
        until(lambda: page.locator("#lbImg").is_visible() and width() > 10, "svg shown")
        box = page.evaluate("(() => { const i = lbImg.getBoundingClientRect(), v = lbView.getBoundingClientRect(); return [i.width, i.height, v.width, v.height]; })()")
        check(abs(box[0] - (box[2] - 16)) < 3 or abs(box[1] - (box[3] - 16)) < 3, f"svg fills the view {box}")
        history_back(); page.wait_for_selector("#lb", state="hidden"); page.unroute_all()
        # the drawing editor: "back" closes it, and asks first when there are drawings
        card = page.locator("#q-q1")  # q3 already holds the maximum number of screenshots
        before = card.locator(".att img").count()
        card.locator(".pick input").set_input_files(str(png)); page.wait_for_selector("#ed:not([hidden])")
        history_back(); page.wait_for_selector("#ed", state="hidden"); page.wait_for_timeout(200)
        check(page.url == url, "back closes an empty editor")
        card.locator(".pick input").set_input_files(str(png)); page.wait_for_selector("#ed:not([hidden])")
        b = page.locator("#edCanvas").bounding_box()
        end = (b["x"] + b["width"] * .7, b["y"] + b["height"] * .7)
        # the finger rests before lifting: after a flick the emulated browser swallows the next tap
        draw(b, [(b["x"] + b["width"] * .2, b["y"] + b["height"] * .2)] + [end] * 8)
        history_back(); page.wait_for_selector("#edAsk:not([hidden])"); audit("editor asks")
        history_back(); page.wait_for_selector("#edAsk", state="hidden")
        check(page.locator("#ed").is_visible(), "second back stays in the editor")
        history_back(); page.wait_for_selector("#edAsk:not([hidden])")
        tap(page.locator("#edStay"))
        check(page.locator("#edAsk").is_hidden() and page.locator("#ed").is_visible(), "stay")
        history_back(); page.wait_for_selector("#edAsk:not([hidden])")
        shot("13a-ask")
        tap(page.locator("#edLeave")); page.wait_for_selector("#ed", state="hidden"); page.wait_for_timeout(200)
        check(page.url == url and card.locator(".att img").count() == before, "leave: nothing uploaded, page stays")
    step(13, "gestures and back", s_gestures)

    # ---- 10 done
    def s_done():
        env = dict(os.environ)
        proc = subprocess.Popen([sys.executable, "/repo/plugins/nod/skills/decision-pages/nod.py", "wait", pid, "--hours", "1"],
                                env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        time.sleep(1.5)
        check(proc.poll() is None, "wait exited early")
        btn = page.get_by_role("button", name="Done", exact=True)
        tap(btn)
        until(lambda: any(t in page.locator(".done-bar").inner_text() for t in ("waiting for the thread to take it", "The thread took the answers")), "delivery status")
        out, _ = proc.communicate(timeout=30)
        check(proc.returncode == 0 and "DONE" in out, f"wait rc={proc.returncode} {out[:200]}")
        check(len(api_answers(pid)["done"]) == 1, "done stored")
    step(10, "done", s_done)

    # ---- 11 read-only
    def ro_check(url, what):
        page.goto(url); page.wait_for_selector(".banner.ro")
        n = page.evaluate("""() => ({inputs: document.querySelectorAll('#app textarea, #app input').length,
          btns: [...document.querySelectorAll('#app button:not(.zoombtn)')].filter(b => b.getClientRects().length && !b.closest('[hidden]') && !(b.classList.contains('opt') && b.disabled)).map(b => b.textContent.trim())})""")
        check(n["inputs"] == 0 and not n["btns"], f"{what} has mutating controls {n}")
        check(page.locator(".pinbar, .pick, .done-bar").count() == 0, f"{what} pin/pick/done present")

    def s_ro():
        ro_check(f"{BASE}/p/demo-old", "archived")
        check("archived" in page.locator(".banner.ro").inner_text().lower(), "archive banner")
        ro_check(f"{BASE}/p/{pid}?v=1", "?v=1")
        check("read-only" in page.locator(".banner.ro").inner_text(), "v banner")
    step(11, "read-only", s_ro)

    # ---- 12 errors
    def s_err():
        pageurl()
        ta = page.locator("#q-q3 textarea")
        before = ta.input_value()
        ignore[0] = True
        page.route("**/api/pages/**", lambda r: r.abort())
        tap(ta); page.keyboard.type(" MORE")
        until(lambda: "Not saved" in page.locator("#q-q3 .state").inner_text(), "visible error", 10)
        check(page.locator("#q-q3 .state").inner_text().count("no connection") == 1, "reason " + page.locator("#q-q3 .state").inner_text())
        check(ta.input_value() == before + " MORE", "typed text kept")
        shot("12a-error")
        page.unroute("**/api/pages/**")
        ignore[0] = False
        page.keyboard.type("!")
        until(lambda: api_answers(pid)["answers"]["q3"]["note"] == before + " MORE!", "saved after connection back")
        until(lambda: "Saved" in page.locator("#q-q3 .state").inner_text(), "state saved")
    step(12, "errors and recovery", s_err)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--inner", action="store_true")
    ap.add_argument("--shots", default="/tmp/nod-e2e-shots")
    a = ap.parse_args()
    sys.exit(inner_main() if a.inner else host_main(a.shots))


if __name__ == "__main__":
    main()
