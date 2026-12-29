"""New editor journey on an isolated local server, including switching back."""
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


def run(url, folder, env):
    def cli(*args):
        return subprocess.check_output([sys.executable,str(CLI),*args],env=env,text=True,timeout=12)

    def publish(name):
        d = folder/name
        d.mkdir()
        source = d/'data.json'
        source.write_text(json.dumps({"project":"Test","title":name,"questions":[
            {"id":"style","risk":"routine","title":"Choose a style","options":[
                {"label":"Light","reversible":True,"recommended":True},
                {"label":"Dark","reversible":True}]}]}),encoding="utf-8")
        output = cli("publish",str(source))
        if "NO_PAGE" in output:
            return None
        return (d/'.nod-id').read_text().strip()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("TEST_CHROMIUM"))
        page = browser.new_page(viewport={"width":390,"height":844},is_mobile=True,has_touch=True,color_scheme="dark")
        page.set_default_timeout(6000)
        errors = []
        page.on("pageerror",lambda e: errors.append(str(e)))
        page.on("response", lambda r: errors.append(str(r.status)+' '+r.url) if r.status>=400 else None)
        page.goto(url)
        expect(page.get_by_text("Settings",exact=True)).to_be_visible()
        page.get_by_text("Try a 3-question demo",exact=False).click()
        page.locator(".suggestions").click()
        expect(page.locator(".impact:visible")).to_contain_text("€10")
        page.locator(".opt:visible").first.click()
        page.locator(".dock .solid").click()
        page.locator(".result .solid").click()
        expect(page.locator(".stamp")).to_be_visible()
        assert "balanced" in cli("preferences","Test")
        pid = publish("Pilot")
        page.goto(url+"/p/"+pid)
        expect(page.locator("html")).to_have_attribute("data-theme","dark")
        page.locator(".opt:visible").first.click()
        expect(page.locator(".state:visible").first).to_have_text("Saved")
        assert not json.loads(cli("answers",pid,"--json"))["answers"]
        page.locator(".dock .solid").click()
        page.locator("#suggestMemory").check()
        waiter = subprocess.Popen([sys.executable,str(CLI),"wait",pid,"--hours","0.01"],
                                  env=env,stdout=subprocess.PIPE,text=True)
        for _ in range(60):
            if page.request.get(url+"/api/pages/"+pid+"/state").json()["meta"]["listening"]:
                break
            time.sleep(.05)
        else:
            raise AssertionError("CLI did not start listening")
        assert waiter.poll() is None
        page.locator(".result .solid").click()
        expect(page.locator(".stamp")).to_be_visible()
        output, _ = waiter.communicate(timeout=6)
        assert waiter.returncode == 0 and "Light" in output
        receipt = json.loads(cli("answers",pid,"--json"))
        assert receipt["done_read"] == len(receipt["done"]) == 1
        # A late listener must also pick up an unread submission.
        late = publish("After sending")
        page.goto(url+"/p/"+late)
        page.locator(".opt:visible").first.click()
        page.locator(".dock .solid").click()
        page.locator(".result .solid").click()
        expect(page.locator(".stamp")).to_be_visible()
        assert "Light" in cli("wait",late)
        page.get_by_text("Review project memory").click()
        page.get_by_text("Remember",exact=True).click()
        expect(page.locator(".memoryRow")).to_contain_text("Active")
        assert "Light" in cli("preferences","Test")
        page.get_by_text("Use the classic editor").click()
        expect(page.locator("h1")).to_have_text("Decision pages")
        assert "classic" in cli("preferences","Test")
        classic = publish("Classic")
        page.goto(url+"/p/"+classic)
        expect(page.locator(".opt").first).to_be_visible()
        assert not page.locator(".dock").count()
        page.goto(url+"/?pilot=1")
        page.get_by_text("Settings",exact=True).click()
        page.get_by_text("Use the new editor",exact=True).click()
        expect(page.locator("h1")).to_have_text("Inbox")
        assert "Light" in cli("answers",pid)
        page.goto(url+"/p/"+classic)
        expect(page.locator(".opt").first).to_be_visible()
        assert not page.locator(".dock").count()
        page.goto(url+"/p/"+pid)
        expect(page.locator(".stamp")).to_be_visible()
        assert not errors,errors
        browser.close()
        print("PASS personal inbox, demo, publish, wait, memory, classic, re-enable, old and new page links")


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        key = secrets.token_hex(24)
        (folder/'key').write_text(key)
        env = dict(os.environ,NOD_ORIGIN=url,NOD_PUBLIC_URL=url,NOD_DATA=str(folder/'store'),
                   NOD_URL=url,NOD_KEY=key,NOD_KEY_FILE=str(folder/'key'))
        proc = subprocess.Popen([sys.executable,"server.py","--dev","--host","127.0.0.1","--port",str(port)],
                                cwd=ROOT/'service/nod',env=env)
        try:
            for _ in range(60):
                try:
                    with urllib.request.urlopen(url+"/healthz",timeout=1):
                        break
                except OSError:
                    time.sleep(.1)
            run(url,folder,env)
        finally:
            proc.terminate()
            proc.wait(timeout=10)
