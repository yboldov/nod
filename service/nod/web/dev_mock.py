"""Dev-only mock of the nod browser routes (stdlib). Not used in production.

Run: python3 dev_mock.py [port]   (default 8765). Serves this folder and an in-memory backend
with sample Russian data. `?demo=<state>` on a page injects dev_demo.js (screenshots, checks).
"""
import json
import re
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

WEB = Path(__file__).resolve().parent
CSP = "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'"
NOW = time.strftime("%Y-%m-%dT%H:%M:%S")


def img(src, caption=None, wide=False):
    out = {"src": src}
    if caption:
        out["caption"] = caption
    if wide:
        out["wide"] = True
    return out


V1 = {
    "title": "Diagrams in the description",
    "eyebrow": "Demo project",
    "intro": "We need to decide where to show the diagram on a phone.",
    "brief": {
        "goal": "The diagram is visible next to the text on a phone.",
        "done": "the diagram is visible next to the text on a 390px-wide phone with no sideways scrolling",
        "files": ["web/app.js", "web/app.css"],
    },
    "sections": [{"id": "now", "title": "How it is now", "text": ["The diagram opens in a separate window."], "images": [img("schema.svg", "The diagram now")]}],
    "questions": [
        {"id": "where", "title": "Where to show the diagram?",
         "context": "Now the diagram opens in a separate window and gets lost when you move to the next row. I suggest keeping it next to the text.",
         "images": [img("layout-a.svg", "Layout A: diagram on the right"), img("layout-b.svg", "Layout B: diagram under the text")],
         "options": [{"label": "A: on the right", "desc": "Always visible", "recommended": True}, {"label": "B: under the text", "desc": "Easier on a narrow screen"}]},
        {"id": "size", "title": "What size should the \"Next\" button be?", "context": "The button is small now.",
         "options": [{"label": "Large", "recommended": True}, {"label": "As it is now"}]},
    ],
}
V2 = json.loads(json.dumps(V1))
V2["brief"]["done"] = "the diagram is visible next to the text on 360 and 390px-wide phones with no sideways scrolling; swipe to flip it"
V2["questions"][0]["context"] += " This matters on a phone."
V2["questions"] += [
    {"id": "swipe", "title": "How to flip the diagram?", "context": "Pick by the picture.",
     "options": [{"label": "A: swipe", "desc": "Natural on a phone", "recommended": True, "image": "layout-a.svg"},
                 {"label": "B: with ‹ › buttons", "desc": "Clearer on a computer", "image": "layout-b.svg"}]},
    {"id": "free", "title": "What else to add?", "context": "A free question with no options."},
]


def make_page(pid, title, project, status, data, version=1, seen=None, done=False, answered=0, versions=None):
    return {"meta": {"id": pid, "title": title, "project": project, "status": status, "version": version,
                     "seen_version": seen if seen is not None else version, "updated": NOW, "created": NOW},
            "versions": versions or {version: data}, "answers": {}, "notes": [], "done": [{"at": NOW, "answered": answered, "total": 2, "version": version}] if done else []}


PAGES = {}


def reset():
    PAGES.clear()
    PAGES["demo-diagram"] = make_page("demo-diagram", V2["title"], "Demo project", "open", V2, 2, 1, versions={1: V1, 2: V2})
    PAGES["demo-diagram"]["answers"] = {"size": {"choice": "Large", "note": "Hard to hit with a finger", "images": [], "at": NOW}}
    PAGES["demo-diagram"]["notes"] = [
        {"id": "n1", "target": {"kind": "text", "block": "q:where", "quote": "gets lost when you move to the next row", "prefix": "opens in a separate window and ", "suffix": ". I suggest"}, "label": "unclear", "text": "What does \"gets lost\" mean?", "at": NOW},
        {"id": "n2", "target": {"kind": "image", "block": "q:where", "src": "layout-a.svg", "x": 0.3, "y": 0.6}, "label": None, "text": "Make the button larger", "at": NOW},
        {"id": "n3", "target": {"kind": "image", "block": "q:where", "src": "layout-a.svg", "x": 0.75, "y": 0.35}, "label": "good", "text": "the diagram is in the right place here", "at": NOW},
        {"id": "n4", "target": {"kind": "text", "block": "q:size", "quote": "this text is no longer there", "prefix": "", "suffix": ""}, "label": "remove", "text": "An old note", "at": NOW},
    ]
    PAGES["kit"] = make_page("kit", "Page service: plan and mockups", "nod", "open", V1, 1)
    PAGES["demo-forest"] = make_page("demo-forest", "Crossing the forest and the river", "Demo game", "open", V1, 1, done=True, answered=2)
    for k in ("kit", "demo-forest"):
        PAGES[k]["meta"]["session"] = {"id": "cmsg_demo", "title": "Demo thread", "kind": "projects",
                                       "url": "https://claude.ai/code/project/chan_demo?thread=cmsg_demo"}
    PAGES["demo-chart"] = make_page("demo-chart", "A chart on a phone", "Demo reports", "archived", V1, 1, done=True)
    PAGES["demo-keys"] = make_page("demo-keys", "Server access keys", "Server", "archived", V1, 1, done=True)


reset()
UPLOADS = {}


def svg(name):
    label = name.rsplit(".", 1)[0]
    body = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 260"><rect width="400" height="260" fill="#1d1f1c"/>'
            f'<rect x="20" y="20" width="170" height="220" rx="12" fill="#252824"/><rect x="40" y="170" width="90" height="34" rx="8" fill="#6cc3a6"/>'
            f'<text x="40" y="60" fill="#9c9a92" font-family="sans-serif" font-size="16">Row 12</text>'
            f'<rect x="210" y="20" width="170" height="220" rx="12" fill="#252824"/>'
            f'<text x="230" y="140" fill="#9c9a92" font-family="sans-serif" font-size="18">{label}</text></svg>')
    return body.encode()


def row(p):
    m, ans = p["meta"], p["answers"]
    cur = p["versions"][m["version"]]
    prev_ids = {q["id"] for q in p["versions"].get(m["seen_version"], {}).get("questions", [])}
    new_q = 0 if m["seen_version"] == m["version"] else len([q for q in cur["questions"] if q["id"] not in prev_ids])
    return {"id": m["id"], "url": "/p/" + m["id"], "title": m["title"], "project": m["project"], "status": m["status"],
            "version": m["version"], "answered": len([k for k in ans if k != "_general"]), "total": len(cur["questions"]),
            "updated": m["updated"], "done_at": p["done"][-1]["at"] if p["done"] else None, "new_questions": new_q,
            "thread_url": (m.get("session") or {}).get("url")}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body=b"", ctype="application/json; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def js(self, obj, code=200):
        self.send(code, json.dumps(obj, ensure_ascii=False).encode())

    def err(self, code, text):
        self.js({"error": text}, code)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def page(self, pid):
        return PAGES.get(pid)

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        path = u.path
        if path == "/":
            return self.send(200, (WEB / "inbox.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/api/pages":
            return self.js({"pages": [row(p) for p in PAGES.values()]})
        if path == "/dev/width":
            return self.send(200, b'<!doctype html><meta charset="utf-8"><body style="background:#fff"><script src="/static/dev_demo.js"></script>', "text/html; charset=utf-8")
        m = re.fullmatch(r"/p/([^/]+)", path)
        if m:
            html = (WEB / "page.html").read_text(encoding="utf-8")
            if "demo" in q:
                html = html.replace("</body>", '<script src="/static/dev_demo.js"></script></body>')
            return self.send(200, html.encode(), "text/html; charset=utf-8")
        m = re.fullmatch(r"/p/([^/]+)/asset/(.+)", path)
        if m:
            return self.send(200, svg(unquote(m.group(2))), "image/svg+xml")
        m = re.fullmatch(r"/static/([\w.-]+)", path)
        if m and (WEB / m.group(1)).is_file():
            ctype = {"js": "application/javascript", "css": "text/css", "html": "text/html"}.get(m.group(1).rsplit(".", 1)[-1], "application/octet-stream")
            return self.send(200, (WEB / m.group(1)).read_bytes(), ctype + "; charset=utf-8")
        m = re.fullmatch(r"/api/pages/([^/]+)/state", path)
        if m:
            p = self.page(m.group(1))
            if not p:
                return self.err(404, "Page not found.")
            meta = p["meta"]
            v = int(q["v"][0]) if "v" in q else meta["version"]
            if v not in p["versions"]:
                return self.err(404, "No such version.")
            prev = p["versions"].get(meta["seen_version"]) if meta["seen_version"] != meta["version"] else None
            ro = meta["status"] == "archived" or v != meta["version"]
            return self.js({"meta": meta, "data": p["versions"][v], "prev": prev, "answers": p["answers"], "notes": p["notes"], "done": p["done"], "readonly": ro})
        m = re.fullmatch(r"/api/pages/([^/]+)/uploads/([\w-]+)", path)
        if m and m.group(2) in UPLOADS:
            ctype, data = UPLOADS[m.group(2)]
            return self.send(200, data, ctype)
        self.err(404, "Not found.")

    def mutate(self, method):
        m = re.fullmatch(r"/api/pages/([^/]+)/(.+)", urlparse(self.path).path)
        if not m:
            return self.err(404, "Not found.")
        p, rest = self.page(m.group(1)), m.group(2)
        if not p:
            return self.err(404, "Page not found.")
        if p["meta"]["status"] == "archived":
            return self.err(409, "The page is archived: no changes.")
        raw = self.body()
        if rest == "uploads" and method == "POST":
            if not self.headers.get("Content-Type", "").startswith("image/"):
                return self.err(400, "A picture is required.")
            uid = uuid.uuid4().hex
            UPLOADS[uid] = (self.headers["Content-Type"], raw)
            return self.js({"id": uid})
        data = json.loads(raw or b"{}") if method in ("POST", "PUT") else {}
        if "fail" in self.headers.get("X-Fail", "") or (rest.startswith("answers/") and p.get("fail_next")):
            return self.err(500, "The service is temporarily not answering.")
        mm = re.fullmatch(r"answers/([^/]+)", rest)
        if mm and method == "PUT":
            data["at"] = NOW
            p["answers"][mm.group(1)] = data
            return self.js(data)
        if rest == "notes" and method == "POST":
            note = {"id": "n" + uuid.uuid4().hex[:6], "target": data.get("target"), "label": data.get("label"), "text": data.get("text", ""), "at": NOW}
            p["notes"].append(note)
            return self.js(note)
        mm = re.fullmatch(r"notes/([^/]+)", rest)
        if mm and method == "DELETE":
            p["notes"] = [n for n in p["notes"] if n["id"] != mm.group(1)]
            return self.js({"ok": True})
        mm = re.fullmatch(r"uploads/([^/]+)", rest)
        if mm and method == "DELETE":
            UPLOADS.pop(mm.group(1), None)
            return self.js({"ok": True})
        if rest == "done":
            p["done"].append({"at": NOW, "answered": len(p["answers"]), "total": 2, "version": p["meta"]["version"]})
            p["meta"]["seen_version"] = p["meta"]["version"]
            return self.js({"done": p["done"]})
        if rest == "seen":
            p["meta"]["seen_version"] = p["meta"]["version"]
            return self.js({"ok": True})
        self.err(404, "Not found.")

    def do_POST(self):
        if urlparse(self.path).path == "/dev/reset":
            reset()
            return self.js({"ok": True})
        self.mutate("POST")

    def do_PUT(self):
        self.mutate("PUT")

    def do_DELETE(self):
        self.mutate("DELETE")


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print("nod dev mock on http://127.0.0.1:%d/" % port)
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
