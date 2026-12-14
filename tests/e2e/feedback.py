"""Exercise picture feedback with mouse, touch and pen events on an isolated local server."""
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

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.environ.get("TEST_CHROMIUM"))
        page = browser.new_page(viewport={"width":390,"height":844},is_mobile=True,has_touch=True,color_scheme="dark")
        page.set_default_timeout(5000)
        errors = []
        page.on("pageerror",lambda e: errors.append(str(e)))
        page.on("response", lambda r: errors.append(str(r.status)+' '+r.url) if r.status>=400 else None)
        import base64
        drawing = base64.b64encode(b'<svg xmlns="http://www.w3.org/2000/svg" width="350" height="180"><rect width="350" height="180" fill="grey"/></svg>').decode()
        for width in [390,1280]:
            page.set_viewport_size({"width":width,"height":850})
            data={"title":"Test","project":"Pin","questions":[{"id":"q","title":"Test?","images":[{"src":"screen.svg"}],"options":[{"label":"A","image":"screen.svg"},{"label":"B"}]}]}
            auth={"Authorization":"Bearer "+env["NOD_KEY"]}
            res=page.request.post(url+"/api/agent/pages",headers=auth,data={"data":data,"images":{"screen.svg":drawing}})
            assert res.ok,res.text()
            pid=res.json()["id"]
            page.goto(url+"/p/"+pid)
            def save(text=""):
                pop=page.locator(".pop")
                if text:
                    pop.locator("textarea").fill(text)
                pop.locator(".acts-r button").first.click()
                expect(pop).to_have_count(0)
            def mark():
                page.locator(".feedbackTools button").first.tap()
                img=page.locator("#lbImg")
                bb=img.bounding_box()
                img.tap(position={"x":bb["width"]*.3,"y":bb["height"]*.6})
                save("Move this")
            page.locator(".optwrap .feedbackLink").last.tap()
            mark()
            page.locator(".optwrap .feedbackLink").last.tap()
            expect(page.locator(".viewerPins .pin")).to_have_count(1)
            page.locator("#lbIn").tap()
            page.locator(".feedbackTools button").last.tap()
            canvas=page.locator("#edCanvas")
            expect(canvas).to_be_visible()
            bb=canvas.bounding_box()
            x,y=bb["x"]+bb["width"]*.2,bb["y"]+bb["height"]*.2
            page.mouse.move(x,y)
            page.mouse.down()
            page.mouse.move(x+55,y+42,steps=8)
            page.mouse.up()
            page.locator("#edUndo").tap()
            expect(page.locator("#edDone")).to_be_disabled()
            for pointer in ["touch","pen"]:
                for event,offset in [("pointerdown",0),("pointermove",26),("pointerup",50)]:
                    canvas.dispatch_event(event,{"pointerId":9,"isPrimary":True,"pointerType":pointer,
                        "button":0,"clientX":x+offset,"clientY":y+offset+(20 if pointer=="pen" else 0)})
            page.locator("#edDone").tap()
            expect(page.locator(".pop .drawingPreview")).to_be_visible()
            save()
            page.reload()
            expect(page.locator(".nt .drawingPreview img")).to_be_visible()
            expect(page.locator(".shots .pin")).to_have_count(0)
            expect(page.locator(".opt").first).to_have_attribute("aria-pressed","false")
            page.locator(".shots .zoombtn").first.click()
            expect(page.locator(".viewerPins .pin")).to_have_count(0)
            mark()
            result=page.request.get(url+"/api/agent/pages/"+pid+"/answers?peek=1",headers=auth).json()
            n=result["notes"]
            assert n[0]["target"]["context"]=="A" and abs(n[0]["target"]["x"]-.3)<.03
            assert not n[1]["text"] and "drawing" in n[1]["target"]
            assert "context" not in n[2]["target"]
            dest=folder/str(width)
            output=cli("answers",pid,"--save-images",str(dest))
            f,=dest.glob("drawing-*.png")
            assert str(f) in output and f.stat().st_size>500
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            print("PASS",width,"drawing and contextual pins")
        assert not errors,errors
        browser.close()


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
