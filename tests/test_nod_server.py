"""Tests for service/nod/server.py (in-process server on an ephemeral port)."""
import base64
import http.client
import importlib.util
import json
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("nod_server", ROOT / "service" / "nod" / "server.py")
nod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(nod)

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
JPG = b"\xff\xd8\xff\xe0" + b"\0" * 32
WEBP = b"RIFF\0\0\0\0WEBPVP8 " + b"\0" * 16
GIF = b"GIF89a" + b"\0" * 16
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
KEY = "secret-key"
ORIGIN = "https://nod.test"


def b64(b):
    return base64.b64encode(b).decode()


def sample(extra_q=None, **kw):
    qs = [{"id": "q1", "title": "First", "options": [{"label": "A", "recommended": True}, {"label": "B"}]},
          {"id": "q2", "title": "Second"}]
    if extra_q:
        qs.append(extra_q)
    d = {"title": "Test page", "eyebrow": "e", "intro": "i", "questions": qs}
    d.update(kw)
    return d


class Base(unittest.TestCase):
    dev = False

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        (tmp / "key").write_text(KEY + "\n")
        (tmp / "helper").write_text("helper-key\n")
        web = tmp / "web"
        web.mkdir()
        (web / "page.html").write_text("<html>page</html>")
        (web / "app.js").write_text("//js")
        self.store = nod.Store(tmp / "data", "https://nod.example")
        self.srv = nod.NodServer(("127.0.0.1", 0), self.store, users={"owner"}, origin=ORIGIN,
                                 key_file=str(tmp / "key"), limited_keys={"helper": str(tmp / "helper"), "off": str(tmp / "none")},
                                 trust_proxy=True, dev=self.dev, web_dir=web, log=False)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.stop()
        self.thread.join(5)
        self.srv.server_close()
        self.tmp.cleanup()

    def req(self, method, path, body=None, headers=None, raw=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        h = dict(headers or {})
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        payload = r.read()
        c.close()
        return r.status, r, payload

    def j(self, *a, **k):
        st, r, p = self.req(*a, **k)
        return st, (json.loads(p) if p and "json" in (r.getheader("Content-Type") or "") else p)

    def agent(self, method, path, body=None):
        return self.j(method, "/api/agent" + path, body, {"Authorization": "Bearer " + KEY})

    def br(self, method, path, body=None, raw=None, headers=None):
        h = {"X-User": "owner", "Origin": ORIGIN}
        h.update(headers or {})
        return self.j(method, path, body, h, raw=raw)

    def publish(self, data=None, images=None, **kw):
        body = {"data": data or sample(), "images": images or {}}
        body.update(kw)
        st, r = self.agent("POST", "/pages", body)
        self.assertEqual(st, 200, r)
        return r


class Publish(Base):
    def test_publish_and_republish(self):
        r = self.publish(images={"a.png": b64(PNG), "img/b.png": b64(PNG)}, id="my-page")
        self.assertEqual((r["id"], r["version"], r["created"]), ("my-page", 1, True))
        self.assertEqual(r["url"], "https://nod.example/p/my-page")
        r = self.publish(sample(title="New"), images={"a.png": b64(PNG + b"x")}, id="my-page")
        self.assertEqual((r["version"], r["created"]), (2, False))
        self.assertEqual(self.store._assets("my-page"), {"a.png", "img/b.png"})
        st, raw = self.br("GET", "/p/my-page/asset/a.png")
        self.assertEqual((st, raw), (200, PNG + b"x"))
        self.assertEqual(self.agent("GET", "/pages")[1]["pages"][0]["title"], "New")

    def test_generated_id(self):
        r = self.publish(sample(title="Что делаем с логином", project="Мой Проект"))
        self.assertRegex(r["id"], r"^moi-proekt-chto-delaem-s-loginom-[0-9a-f]{4}$")
        self.assertTrue(nod.PAGE_ID_RE.fullmatch(r["id"]))

    def test_option_image_must_be_asset(self):
        q = {"id": "q3", "title": "t", "options": [{"label": "x", "image": "pic.png"}]}
        self.assertEqual(self.agent("POST", "/pages", {"data": sample(q)})[0], 400)
        self.publish(sample(q), id="again-page", images={"pic.png": b64(PNG)})
        # the kept asset is usable on a later publish without re-sending
        self.assertEqual(self.publish(sample(q), id="again-page")["version"], 2)

    def test_validation_errors(self):
        bad = [
            {"data": {"questions": [{"id": "q", "title": "t"}]}},
            {"data": {"title": "t"}},
            {"data": {"title": "t", "questions": []}},
            {"data": {"title": "t", "questions": [{"id": "bad id", "title": "t"}]}},
            {"data": {"title": "t", "questions": [{"id": "a", "title": "t"}, {"id": "a", "title": "t"}]}},
            {"data": sample(), "id": "A"},
            {"data": sample(), "id": "../etc"},
            {"data": sample(), "images": {"../x.png": b64(PNG)}},
            {"data": sample(), "images": {"a/../x.png": b64(PNG)}},
            {"data": sample(), "images": {"/abs.png": b64(PNG)}},
            {"data": sample(), "images": {"a.png": b64(b"notpng")}},
            {"data": sample(), "images": {"a.png": "!!!"}},
            {"data": sample(), "images": {"a.exe": b64(PNG)}},
            {"data": sample(), "images": {"a.svg": b64(b"hello")}},
            {"data": "str"},
        ]
        for body in bad:
            st, r = self.agent("POST", "/pages", body)
            self.assertEqual(st, 400, body)
            self.assertIn("error", r)
        st = self.req("POST", "/api/agent/pages", raw=b"{nope", headers={"Authorization": "Bearer " + KEY})[0]
        self.assertEqual(st, 400)
        self.assertEqual(self.agent("GET", "/pages?status=all")[1]["pages"], [])

    def test_svg_headers(self):
        self.publish(id="svg-page", images={"d/p.svg": b64(SVG)})
        st, r, p = self.req("GET", "/p/svg-page/asset/d/p.svg", headers={"X-User": "owner"})
        self.assertEqual(st, 200)
        self.assertEqual(r.getheader("Content-Type"), "image/svg+xml")
        self.assertIn("sandbox", r.getheader("Content-Security-Policy"))
        self.assertIn("default-src 'none'", r.getheader("Content-Security-Policy"))
        self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(r.getheader("Content-Disposition"), "inline")

    def test_images_in_data_must_exist(self):
        d = sample(sections=[{"title": "s", "text": ["x"], "images": [{"src": "missing.png"}]}])
        self.assertEqual(self.agent("POST", "/pages", {"data": d})[0], 400)


class Auth(Base):
    def test_agent_auth(self):
        self.assertEqual(self.j("GET", "/api/agent/pages")[0], 401)
        self.assertEqual(self.j("GET", "/api/agent/pages", headers={"Authorization": "Bearer nope"})[0], 401)
        self.assertEqual(self.j("GET", "/api/agent/pages", headers={"Authorization": "Basic " + KEY})[0], 401)
        self.assertEqual(self.j("POST", "/api/agent/pages", {"data": sample()})[0], 401)
        self.assertEqual(self.agent("GET", "/pages")[0], 200)
        self.assertEqual(self.j("GET", "/api/agent/pages", headers={"X-User": "owner"})[0], 401)

    def test_health_open(self):
        for p in ("/healthz", "/api/agent/health"):
            st, r = self.j("GET", p)
            self.assertEqual((st, r["ok"]), (200, True))

    def test_browser_auth(self):
        pid = self.publish()["id"]
        path = f"/api/pages/{pid}/state"
        self.assertEqual(self.j("GET", path)[0], 403)
        self.assertEqual(self.j("GET", path, headers={"X-User": "mallory"})[0], 403)
        self.assertEqual(self.j("GET", path, headers={"X-User": "owner"})[0], 200)
        self.assertEqual(self.j("GET", "/api/pages")[0], 403)
        self.assertEqual(self.j("GET", f"/p/{pid}")[0], 403)
        ans = f"/api/pages/{pid}/answers/q1"
        self.assertEqual(self.j("PUT", ans, {"choice": "A"}, {"X-User": "owner"})[0], 403)
        self.assertEqual(self.j("PUT", ans, {"choice": "A"}, {"X-User": "owner", "Origin": "https://evil"})[0], 403)
        self.assertEqual(self.j("DELETE", f"/api/pages/{pid}/notes/abc", headers={"X-User": "owner"})[0], 403)
        self.assertEqual(self.br("PUT", ans, {"choice": "A"})[0], 200)

    def test_no_trust_proxy_blocks_browser(self):
        self.srv.trust_proxy = False
        self.assertEqual(self.j("GET", "/api/pages", headers={"X-User": "owner"})[0], 403)


class DevMode(Base):
    dev = True

    def test_dev_no_headers(self):
        pid = self.publish()["id"]
        self.assertEqual(self.j("GET", f"/api/pages/{pid}/state")[0], 200)
        self.assertEqual(self.j("PUT", f"/api/pages/{pid}/answers/q1", {"choice": "A"})[0], 200)
        self.assertEqual(self.j("GET", "/api/agent/pages")[0], 401)


class Answers(Base):
    def test_answers_and_counts(self):
        pid = self.publish()["id"]
        st, a = self.br("PUT", f"/api/pages/{pid}/answers/q1", {"choice": "A"})
        self.assertEqual((st, a["choice"]), (200, "A"))
        self.br("PUT", f"/api/pages/{pid}/answers/q2", {"note": "  "})
        self.br("PUT", f"/api/pages/{pid}/answers/_general", {"note": "general"})
        r = self.agent("GET", f"/pages/{pid}/answers")[1]
        self.assertEqual((r["total"], r["answered"], r["status"], r["version"]), (2, 1, "open", 1))
        self.assertEqual(r["answers"]["q1"]["choice"], "A")
        self.assertEqual(r["answers"]["_general"]["note"], "general")
        self.br("PUT", f"/api/pages/{pid}/answers/q2", {"note": "text"})
        self.assertEqual(self.agent("GET", f"/pages/{pid}/answers")[1]["answered"], 2)
        row = self.agent("GET", "/pages")[1]["pages"][0]
        self.assertEqual((row["answered"], row["total"], row["done_at"]), (2, 2, None))

    def test_answer_validation_and_via(self):
        pid = self.publish()["id"]
        self.assertEqual(self.br("PUT", f"/api/pages/{pid}/answers/zz", {"choice": "A"})[0], 404)
        self.assertEqual(self.br("PUT", f"/api/pages/{pid}/answers/q1", {"choice": 5})[0], 400)
        self.assertEqual(self.br("PUT", f"/api/pages/{pid}/answers/q1", {"images": ["0" * 32]})[0], 400)
        self.assertEqual(self.br("PUT", f"/api/pages/{pid}/answers/q1", {"via": "x"})[0], 400)
        st, a = self.br("PUT", f"/api/pages/{pid}/answers/q1", {"choice": "A", "via": "accept-all"})
        self.assertEqual(a["via"], "accept-all")
        st, a = self.br("PUT", f"/api/pages/{pid}/answers/q1", {"choice": "B"})
        self.assertNotIn("via", a)

    def test_counts_use_current_version_only(self):
        pid = self.publish(id="count-page")["id"]
        self.br("PUT", f"/api/pages/{pid}/answers/q1", {"choice": "A"})
        self.br("PUT", f"/api/pages/{pid}/answers/q2", {"note": "x"})
        d = sample()
        d["questions"] = d["questions"][:1]
        self.publish(d, id=pid)
        r = self.agent("GET", f"/pages/{pid}/answers")[1]
        self.assertEqual((r["total"], r["answered"]), (1, 1))


FORMATS = [
    {"id": "m", "title": "Checkboxes", "type": "multi", "max": 2,
     "options": [{"label": "A", "recommended": True}, {"label": "B", "recommended": True}, {"label": "C", "input": "what"}]},
    {"id": "n", "title": "Number", "type": "number",
     "number": {"min": 1, "max": 20, "step": 1, "unit": ["line", "lines"], "presets": [{"value": 3}, {"value": 6, "recommended": True}],
                "previews": [{"value": 3, "image": "p3.png"}]}},
    {"id": "t", "title": "Triage", "type": "triage",
     "items": [{"id": "voice", "label": "Voice", "recommended": "take"}, {"id": "chute", "label": "Parachute", "recommended": "later"}]},
]


class Formats(Base):
    def pub(self, qs):
        st, r = self.agent("POST", "/pages", {"data": {"title": "t", "questions": qs}, "images": {"p3.png": b64(PNG)}})
        return st, r

    def test_valid_formats_publish(self):
        st, r = self.pub(FORMATS)
        self.assertEqual(st, 200, r)

    def test_format_validation(self):
        bad = [
            {"id": "x", "title": "x", "type": "poll"},
            {"id": "x", "title": "x", "type": "multi"},
            {"id": "x", "title": "x", "type": "multi", "max": 5, "options": [{"label": "A"}]},
            {"id": "x", "title": "x", "type": "number"},
            {"id": "x", "title": "x", "type": "number", "number": {"min": 5, "max": 5}},
            {"id": "x", "title": "x", "type": "number", "number": {"min": 1, "max": 5, "presets": [{"value": 9}]}},
            {"id": "x", "title": "x", "type": "number", "number": {"min": 1, "max": 5, "previews": [{"value": 2, "image": "no.png"}]}},
            {"id": "x", "title": "x", "type": "triage", "items": []},
            {"id": "x", "title": "x", "type": "triage", "items": [{"id": "a", "label": "A"}, {"id": "a", "label": "B"}]},
            {"id": "x", "title": "x", "type": "triage", "items": [{"id": "a", "label": "A", "recommended": "maybe"}]},
            {"id": "x", "title": "x", "options": [{"label": "A", "input": 5}]},
            {"id": "x", "title": "x", "type": "number", "number": {"min": 1, "max": 5, "unit": ["a", "b", "c"]}},
        ]
        for q in bad:
            self.assertEqual(self.pub([q])[0], 400, q)

    def test_structured_answers_and_summary(self):
        pid = self.pub(FORMATS)[1]["id"]
        put = lambda qid, body: self.br("PUT", f"/api/pages/{pid}/answers/{qid}", body)
        st, a = put("m", {"choice": "A; C", "choices": ["A", "C"], "inputs": {"C": "mine"}})
        self.assertEqual((st, a["choices"], a["inputs"]), (200, ["A", "C"], {"C": "mine"}))
        st, a = put("m", {"note": "more"})  # fields left out are kept
        self.assertEqual((a["choices"], a["inputs"], a["note"]), (["A", "C"], {"C": "mine"}, "more"))
        self.assertEqual(put("n", {"choice": "3 lines", "value": 3})[0], 200)
        st, a = put("t", {"choice": "", "items": {"voice": {"verdict": "take"}}})
        self.assertEqual(a["items"], {"voice": {"verdict": "take", "note": ""}})
        for body in ({"choices": "A"}, {"choices": [1]}, {"value": "3"}, {"value": True}, {"inputs": {"A": 1}},
                     {"items": {"voice": {"verdict": "maybe"}}}, {"items": {"bad id": {}}}, {"items": []}):
            self.assertEqual(put("t", body)[0], 400, body)
        r = self.agent("GET", f"/pages/{pid}/answers")[1]
        self.assertEqual(r["answered"], 2)  # the triage has no summary yet: not every item decided
        qs = {q["id"]: q for q in r["questions"]}
        self.assertEqual(qs["m"]["type"], "multi")
        self.assertEqual(qs["n"]["unit"], ["line", "lines"])
        self.assertEqual(qs["t"]["items"], [{"id": "voice", "label": "Voice"}, {"id": "chute", "label": "Parachute"}])
        self.assertEqual(r["answers"]["n"]["value"], 3)


MP3 = b"ID3\x03\x00" + b"\0" * 32
MP4 = b"\0\0\0\x18ftypisom" + b"\0" * 32
WAVE2 = [
    {"id": "snd", "title": "Sound", "rate": True, "again": True, "media": [{"src": "v.mp4", "caption": "game"}],
     "options": [{"label": "A", "audio": "a.mp3", "recommended": True}, {"label": "B", "video": "v.mp4"}]},
    {"id": "txt", "title": "Text", "type": "text", "draft": "Wash muddy pigs"},
    {"id": "lay", "title": "Buttons", "type": "layout",
     "layout": {"image": "s.png", "items": [{"id": "jump", "label": "Jump", "x": 0.7, "y": 0.7}]}},
]


class Wave2(Base):
    def pub(self, qs, images=None):
        imgs = {"a.mp3": b64(MP3), "v.mp4": b64(MP4), "s.png": b64(PNG)}
        imgs.update(images or {})
        return self.agent("POST", "/pages", {"data": {"title": "t", "questions": qs}, "images": imgs})

    def test_publish_and_media_sniffing(self):
        st, r = self.pub(WAVE2)
        self.assertEqual(st, 200, r)
        self.assertEqual(self.pub(WAVE2, {"a.mp3": b64(PNG)})[0], 400)  # a picture named .mp3
        st, resp, body = self.req("GET", f"/p/{r['id']}/asset/a.mp3", headers={"X-User": "owner"})
        self.assertEqual((st, resp.getheader("Content-Type"), resp.getheader("Accept-Ranges")), (200, "audio/mpeg", "bytes"))
        st, resp, body = self.req("GET", f"/p/{r['id']}/asset/a.mp3", headers={"X-User": "owner", "Range": "bytes=2-5"})
        self.assertEqual((st, body, resp.getheader("Content-Range")), (206, MP3[2:6], f"bytes 2-5/{len(MP3)}"))
        st, resp, body = self.req("GET", f"/p/{r['id']}/asset/a.mp3", headers={"X-User": "owner", "Range": "bytes=-3"})
        self.assertEqual((st, body), (206, MP3[-3:]))
        self.assertEqual(self.req("GET", f"/p/{r['id']}/asset/a.mp3", headers={"X-User": "owner", "Range": "bytes=999-"})[0], 416)

    def test_wave2_validation(self):
        bad = [
            {"id": "x", "title": "x", "options": [{"label": "A", "audio": "s.png"}]},
            {"id": "x", "title": "x", "options": [{"label": "A", "image": "a.mp3"}]},
            {"id": "x", "title": "x", "media": [{"src": "s.png"}]},
            {"id": "x", "title": "x", "rate": True},
            {"id": "x", "title": "x", "again": "yes", "options": [{"label": "A"}]},
            {"id": "x", "title": "x", "type": "triage", "again": True, "items": [{"id": "a", "label": "A"}]},
            {"id": "x", "title": "x", "type": "text"},
            {"id": "x", "title": "x", "type": "layout", "layout": {"image": "a.mp3", "items": [{"id": "a", "label": "A", "x": 0, "y": 0}]}},
            {"id": "x", "title": "x", "type": "layout", "layout": {"image": "s.png", "items": [{"id": "a", "label": "A", "x": 2, "y": 0}]}},
            {"id": "x", "title": "x", "type": "layout", "layout": {"image": "s.png", "items": []}},
        ]
        for q in bad:
            self.assertEqual(self.pub([q])[0], 400, q)

    def test_wave2_answers_summary_and_again(self):
        pid = self.pub(WAVE2)[1]["id"]
        put = lambda qid, body: self.br("PUT", f"/api/pages/{pid}/answers/{qid}", body)
        st, a = put("snd", {"ratings": {"A": "up", "B": "down"}})
        self.assertEqual((st, a["ratings"]), (200, {"A": "up", "B": "down"}))
        self.assertEqual(put("txt", {"choice": "edited", "text": "Wash dirty pigs"})[1]["text"], "Wash dirty pigs")
        st, a = put("lay", {"choice": "moved", "positions": {"jump": {"x": 0.1, "y": 0.4}}})
        self.assertEqual(a["positions"], {"jump": {"x": 0.1, "y": 0.4}})
        for qid, body in (("snd", {"ratings": {"A": "meh"}}), ("txt", {"text": 5}),
                          ("lay", {"positions": {"jump": {"x": 1.5, "y": 0}}}), ("lay", {"positions": {"jump": {"x": 0}}})):
            self.assertEqual(put(qid, body)[0], 400, body)
        qs = {q["id"]: q for q in self.agent("GET", f"/pages/{pid}/answers")[1]["questions"]}
        self.assertEqual(qs["txt"]["draft"], "Wash muddy pigs")
        self.assertEqual(qs["lay"]["items"], [{"id": "jump", "label": "Jump", "x": 0.7, "y": 0.7}])
        self.assertEqual(self.br("POST", f"/api/pages/{pid}/done", {"again": "txt"})[0], 400)  # no "again" there
        st, r = self.br("POST", f"/api/pages/{pid}/done", {"again": "snd", "text": "brighter"})
        self.assertEqual((st, r["done"][-1]["again"], r["done"][-1]["text"]), (200, "snd", "brighter"))
        st, w = self.agent("GET", f"/pages/{pid}/wait?since=0&timeout=1")
        self.assertEqual(w["done"][-1]["again"], "snd")
        for bad in ("nan", "inf", "x"):  # a non-finite timeout would spin a server thread
            self.assertEqual(self.agent("GET", f"/pages/{pid}/wait?since=0&timeout={bad}")[0], 400, bad)
            self.assertEqual(self.br("GET", f"/api/pages/{pid}/events?timeout={bad}")[0], 400, bad)
        self.assertEqual(self.br("POST", f"/api/pages/{pid}/done")[0], 200)  # plain "Done" without a body


class Notes(Base):
    def test_add_delete(self):
        pid = self.publish()["id"]
        t = {"kind": "text", "block": "q:q1", "quote": "word", "prefix": "a", "suffix": "b"}
        st, n = self.br("POST", f"/api/pages/{pid}/notes", {"target": t, "label": "unclear", "text": "what is this"})
        self.assertEqual((st, n["label"], n["target"]["quote"]), (200, "unclear", "word"))
        st, n2 = self.br("POST", f"/api/pages/{pid}/notes", {
            "target": {"kind": "image", "block": "q:q1", "src": "a.png", "x": 0.5, "y": 0.1}, "label": None,
            "text": "here"})
        self.assertEqual(st, 200)
        self.assertEqual(len(self.agent("GET", f"/pages/{pid}/answers")[1]["notes"]), 2)
        self.assertEqual(self.br("DELETE", f"/api/pages/{pid}/notes/{n['id']}")[0], 200)
        self.assertEqual(self.br("DELETE", f"/api/pages/{pid}/notes/{n['id']}")[0], 404)
        self.assertEqual([x["id"] for x in self.br("GET", f"/api/pages/{pid}/state")[1]["notes"]], [n2["id"]])

    def test_bad_notes(self):
        pid = self.publish()["id"]
        t = {"kind": "text", "block": "intro", "quote": "q"}
        for body in ({"target": t, "label": "bogus", "text": "x"}, {"target": t, "label": None, "text": ""},
                     {"target": {"kind": "image", "block": "b", "src": "s", "x": 2, "y": 0}, "text": "x"},
                     {"target": "x", "text": "x"}, {"label": "good"}):
            self.assertEqual(self.br("POST", f"/api/pages/{pid}/notes", body)[0], 400, body)


T_TEXT = {"kind": "text", "block": "q:q1", "quote": "word", "prefix": "", "suffix": ""}
T_IMG = {"kind": "image", "block": "q:q1", "src": "a.png", "x": 0.5, "y": 0.5}


class MiniThreads(Base):
    def ask(self, pid, text="what is this?", target=T_TEXT):
        st, n = self.br("POST", f"/api/pages/{pid}/notes", {"target": target, "label": None, "text": text, "ask": True})
        self.assertEqual(st, 200, n)
        return n

    def test_ask_creates_thread_and_wakes_wait(self):
        pid = self.publish()["id"]
        n = self.ask(pid)
        self.assertEqual([(m["who"], m["ask"], m.get("first")) for m in n["thread"]], [("user", 1, True)])
        st, r = self.agent("GET", f"/pages/{pid}/wait?since=0&asks=0&timeout=1")
        self.assertEqual(st, 200)
        self.assertNotIn("done", r)
        self.assertEqual([(a["seq"], a["note_id"]) for a in r["asks"]], [(1, n["id"])])
        # the same call is the claim: the next one with the new cursor times out
        self.assertEqual(self.agent("GET", f"/pages/{pid}/wait?since=0&asks=1&timeout=0")[0], 204)
        notes = self.br("GET", f"/api/pages/{pid}/state")[1]["notes"]
        self.assertTrue(notes[0]["thread"][0]["claimed_at"])

    def test_deleted_question_does_not_wake_wait(self):
        pid = self.publish()["id"]
        n = self.ask(pid)
        self.br("DELETE", f"/api/pages/{pid}/notes/{n['id']}")
        self.assertEqual(self.agent("GET", f"/pages/{pid}/wait?since=0&asks=0&timeout=1")[0], 204)

    def test_old_wait_does_not_mark_listening(self):
        pid = self.publish()["id"]
        self.agent("GET", f"/pages/{pid}/wait?since=0&timeout=0")
        self.assertFalse(self.br("GET", f"/api/pages/{pid}/state")[1]["meta"]["listening"])

    def test_old_cli_without_asks_is_not_woken(self):
        pid = self.publish()["id"]
        self.ask(pid)
        self.assertEqual(self.agent("GET", f"/pages/{pid}/wait?since=0&timeout=0")[0], 204)

    def test_wait_blocks_until_question(self):
        pid = self.publish()["id"]
        n = self.ask(pid, "first")
        out = {}

        def waiter():
            out["r"] = self.agent("GET", f"/pages/{pid}/wait?since=0&asks=1&timeout=10")

        t = threading.Thread(target=waiter)
        t.start()
        time.sleep(0.4)
        self.assertEqual(self.br("POST", f"/api/pages/{pid}/notes/{n['id']}/messages", {"text": "more", "ask": True})[0], 200)
        t.join(5)
        st, r = out["r"]
        self.assertEqual((st, [a["seq"] for a in r["asks"]]), (200, [2]))
        self.assertEqual([m["text"] for m in r["asks"][0]["thread"]], ["first", "more"])

    def test_reply_and_events(self):
        pid = self.publish()["id"]
        n = self.ask(pid, target=T_IMG)
        rev = self.br("GET", f"/api/pages/{pid}/events?since=0&timeout=0")[1]
        self.assertEqual(len(rev["notes"]), 1)
        st, m = self.agent("POST", f"/pages/{pid}/notes/{n['id']}/messages", {"text": "It is so"})
        self.assertEqual((st, m["who"]), (200, "claude"))
        self.assertNotIn("ask", m)
        ev = self.br("GET", f"/api/pages/{pid}/events?since={rev['rev']}&timeout=2")[1]
        self.assertGreater(ev["rev"], rev["rev"])
        self.assertEqual([x["who"] for x in ev["notes"][0]["thread"]], ["user", "claude"])
        # nothing new: no notes in the answer after the timeout
        quiet = self.br("GET", f"/api/pages/{pid}/events?since={ev['rev']}&timeout=0")[1]
        self.assertNotIn("notes", quiet)

    def test_listening_flag(self):
        pid = self.publish()["id"]
        self.assertFalse(self.br("GET", f"/api/pages/{pid}/state")[1]["meta"]["listening"])
        self.agent("GET", f"/pages/{pid}/wait?since=0&asks=0&timeout=0")
        meta = self.br("GET", f"/api/pages/{pid}/state")[1]["meta"]
        self.assertTrue(meta["listening"])
        self.assertNotIn("listen_at", meta)

    def test_ask_on_existing_note_and_limits(self):
        pid = self.publish()["id"]
        st, n = self.br("POST", f"/api/pages/{pid}/notes", {"target": T_TEXT, "label": "unclear", "text": "a"})
        self.assertNotIn("thread", n)
        url = f"/api/pages/{pid}/notes/{n['id']}/messages"
        self.assertEqual(self.br("POST", url, {"text": "  "})[0], 400)
        self.assertEqual(self.br("POST", url, {"text": "x" * 5001})[0], 400)
        self.assertEqual(self.br("POST", url, {"text": "x", "ask": "yes"})[0], 400)
        self.assertEqual(self.br("POST", f"/api/pages/{pid}/notes/{'0' * 12}/messages", {"text": "x"})[0], 404)
        self.assertEqual(self.br("POST", url, {"text": "x", "ask": True})[1]["ask"], 1)
        for _ in range(nod.THREAD_MAX - 1):
            self.assertEqual(self.br("POST", url, {"text": "x"})[0], 200)
        self.assertEqual(self.br("POST", url, {"text": "x"})[0], 409)
        # only the browser can ask: the agent's `ask` is ignored
        n2 = self.ask(pid)
        m = self.agent("POST", f"/pages/{pid}/notes/{n2['id']}/messages", {"text": "ok", "ask": True})[1]
        self.assertNotIn("ask", m)

    def test_answers_report_claims_questions(self):
        pid = self.publish()["id"]
        self.ask(pid)
        r = self.agent("GET", f"/pages/{pid}/answers?peek=1")[1]
        self.assertEqual((r["asks"], r["asks_read"]), (1, 0))
        r = self.agent("GET", f"/pages/{pid}/answers")[1]
        self.assertEqual((r["asks"], r["asks_read"]), (1, 1))
        self.assertTrue(r["notes"][0]["thread"][0]["claimed_at"])

    def test_archived_is_read_only(self):
        pid = self.publish()["id"]
        n = self.ask(pid)
        self.agent("POST", f"/pages/{pid}/archive")
        url = f"/pages/{pid}/notes/{n['id']}/messages"
        self.assertEqual(self.agent("POST", url, {"text": "x"})[0], 409)
        self.assertEqual(self.br("POST", f"/api{url}", {"text": "x", "ask": True})[0], 409)
        self.assertEqual(self.br("POST", f"/api/pages/{pid}/notes", {"target": T_TEXT, "text": "q", "ask": True})[0], 409)

    def test_bad_ask(self):
        pid = self.publish()["id"]
        for body in ({"target": T_TEXT, "label": None, "text": "", "ask": True},
                     {"target": T_TEXT, "label": "good", "text": "", "ask": True},
                     {"target": T_TEXT, "label": None, "text": "x", "ask": "yes"}):
            self.assertEqual(self.br("POST", f"/api/pages/{pid}/notes", body)[0], 400, body)


class Uploads(Base):
    def up(self, pid, ctype, raw, name="shot.png"):
        return self.br("POST", f"/api/pages/{pid}/uploads", raw=raw, headers={"Content-Type": ctype, "X-Name": name})

    def test_note_drawing_is_a_separate_page_local_copy(self):
        self.store.pilot = True
        pid = self.publish()["id"]
        uid = self.up(pid, "image/png", PNG)[1]["id"]
        url = f"/api/pages/{pid}/notes"
        target = {"kind": "image", "block": "q:q1", "src": "x.png", "x": .2, "y": .4, "context": "A"}
        for bad in ("../answers.json", "f"*32, self.up(self.publish()["id"], "image/png", PNG)[1]["id"]):
            self.assertEqual(self.br("POST", url, {"target": dict(target, drawing=bad)})[0], 400)
        draft = self.up(pid, "image/png", PNG)[1]["id"]
        self.assertEqual(self.br("PUT", f"/api/pages/{pid}/answers/q1", {"images":[draft]})[0], 200)
        self.assertEqual(self.br("POST", url, {"target": dict(target, drawing=draft)})[0], 400)
        target["drawing"] = uid
        code, note = self.br("POST", url, {"target": target})
        self.assertEqual(code, 200, note)
        self.assertEqual(note["target"], target)
        self.assertEqual(self.br("POST", url, {"target": target})[0], 400)
        self.assertEqual(self.br("DELETE", f"/api/pages/{pid}/uploads/{uid}")[0], 409)
        self.assertEqual(self.agent("GET", f"/pages/{pid}/uploads/{uid}"), (200, PNG))
        self.assertEqual(self.agent("GET", f"/pages/{pid}/uploads/{draft}")[0], 404)
        self.assertEqual(self.br("DELETE", url + "/" + note["id"])[0], 200)
        self.assertEqual(self.agent("GET", f"/pages/{pid}/uploads/{uid}")[0], 404)

    def test_upload_flow(self):
        pid = self.publish()["id"]
        for ctype, raw in (("image/png", PNG), ("image/jpeg", JPG), ("image/webp", WEBP), ("image/gif", GIF)):
            st, r = self.up(pid, ctype, raw)
            self.assertEqual(st, 200, ctype)
            st, resp, body = self.req("GET", f"/api/pages/{pid}/uploads/{r['id']}", headers={"X-User": "owner"})
            self.assertEqual((st, body), (200, raw))
            self.assertEqual(resp.getheader("Content-Type"), ctype)
            self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp.getheader("Content-Disposition"), "inline")
            st, ag = self.agent("GET", f"/pages/{pid}/uploads/{r['id']}")
            self.assertEqual((st, ag), (200, raw))
        self.assertEqual(self.j("GET", f"/api/agent/pages/{pid}/uploads/{r['id']}")[0], 401)

    def test_magic_bytes_and_types(self):
        pid = self.publish()["id"]
        self.assertEqual(self.up(pid, "image/png", JPG)[0], 400)
        self.assertEqual(self.up(pid, "image/jpeg", b"<html>")[0], 400)
        self.assertEqual(self.up(pid, "image/png", b"")[0], 400)
        self.assertEqual(self.up(pid, "image/svg+xml", SVG)[0], 415)
        self.assertEqual(self.up(pid, "text/html", b"<b>")[0], 415)

    def test_size_limit(self):
        pid = self.publish()["id"]
        try:
            st = self.up(pid, "image/png", PNG + b"0" * (6 * 1024 * 1024))[0]
        except OSError:  # server may close the socket before the body is fully sent
            st = 413
        self.assertEqual(st, 413)

    def test_answer_images_and_delete(self):
        pid = self.publish()["id"]
        uid = self.up(pid, "image/png", PNG)[1]["id"]
        st, a = self.br("PUT", f"/api/pages/{pid}/answers/q1", {"images": [uid]})
        self.assertEqual(a["images"], [uid])
        self.assertEqual(self.br("DELETE", f"/api/pages/{pid}/uploads/{uid}")[0], 200)
        self.assertEqual(self.br("GET", f"/api/pages/{pid}/uploads/{uid}")[0], 404)
        self.assertEqual(self.br("GET", f"/api/pages/{pid}/state")[1]["answers"]["q1"]["images"], [])


class DoneWait(Base):
    def test_done_wakes_wait(self):
        pid = self.publish()["id"]
        self.br("PUT", f"/api/pages/{pid}/answers/q1", {"choice": "A"})
        out = {}

        def waiter():
            out["r"] = self.agent("GET", f"/pages/{pid}/wait?since=0&timeout=20")

        t = threading.Thread(target=waiter)
        t.start()
        time.sleep(0.4)
        self.assertEqual(self.agent("GET", "/pages")[0], 200)  # not blocked by the waiter
        t0 = time.monotonic()
        st, d = self.br("POST", f"/api/pages/{pid}/done")
        self.assertEqual(st, 200)
        t.join(10)
        self.assertLess(time.monotonic() - t0, 5)
        st, r = out["r"]
        self.assertEqual(st, 200)
        self.assertEqual((r["done"][0]["answered"], r["done"][0]["total"], r["done"][0]["version"]), (1, 2, 1))
        self.assertEqual(self.agent("GET", f"/pages/{pid}/wait?since=0&timeout=1")[0], 200)
        self.assertEqual(self.agent("GET", "/pages")[1]["pages"][0]["done_at"], d["done"][0]["at"])

    def test_wait_timeout_204(self):
        pid = self.publish()["id"]
        auth = {"Authorization": "Bearer " + KEY}
        t0 = time.monotonic()
        st, r, p = self.req("GET", f"/api/agent/pages/{pid}/wait?since=0&timeout=1", headers=auth)
        self.assertEqual((st, p), (204, b""))
        self.assertGreaterEqual(time.monotonic() - t0, 0.9)
        self.br("POST", f"/api/pages/{pid}/done")
        self.assertEqual(self.req("GET", f"/api/agent/pages/{pid}/wait?since=1&timeout=0", headers=auth)[0], 204)
        self.assertEqual(self.agent("GET", f"/pages/{pid}/wait?since=x")[0], 400)
        self.assertEqual(self.agent("GET", "/pages/nope-page/wait")[0], 404)

    def test_shutdown_releases_waiter(self):
        pid = self.publish()["id"]
        out = {}

        def waiter():
            out["st"] = self.req("GET", f"/api/agent/pages/{pid}/wait?since=0&timeout=50",
                                 headers={"Authorization": "Bearer " + KEY})[0]

        t = threading.Thread(target=waiter)
        t.start()
        time.sleep(0.3)
        t0 = time.monotonic()
        self.srv.stop()
        t.join(10)
        self.assertLess(time.monotonic() - t0, 5)
        self.assertEqual(out.get("st"), 204)


class Archive(Base):
    def test_archive_flow(self):
        pid = self.publish()["id"]
        self.assertEqual(self.agent("POST", f"/pages/{pid}/archive")[1], {"status": "archived"})
        self.assertEqual(self.agent("GET", "/pages")[1]["pages"], [])
        self.assertEqual(len(self.agent("GET", "/pages?status=archived")[1]["pages"]), 1)
        self.assertEqual(len(self.agent("GET", "/pages?status=all")[1]["pages"]), 1)
        self.assertEqual(self.agent("GET", "/pages?status=zzz")[0], 400)
        n = f"/api/pages/{pid}"
        self.assertEqual(self.br("PUT", n + "/answers/q1", {"choice": "A"})[0], 409)
        self.assertEqual(self.br("POST", n + "/notes", {"target": {"kind": "text", "block": "b"}, "text": "x"})[0], 409)
        self.assertEqual(self.br("DELETE", n + "/notes/abc")[0], 409)
        self.assertEqual(self.br("POST", n + "/uploads", raw=PNG, headers={"Content-Type": "image/png"})[0], 409)
        self.assertEqual(self.br("POST", n + "/done")[0], 409)
        self.assertEqual(self.br("POST", n + "/seen")[0], 409)
        st, s = self.br("GET", n + "/state")
        self.assertEqual((st, s["readonly"]), (200, True))
        self.publish(id=pid)  # republish reopens
        self.assertEqual(self.br("PUT", n + "/answers/q1", {"choice": "A"})[0], 200)
        self.agent("POST", f"/pages/{pid}/archive")
        self.assertEqual(self.agent("POST", f"/pages/{pid}/reopen")[1], {"status": "open"})
        self.assertEqual(self.br("GET", n + "/state")[1]["readonly"], False)

    def test_delete(self):
        pid = self.publish()["id"]
        self.assertEqual(self.agent("DELETE", f"/pages/{pid}")[0], 200)
        self.assertEqual(self.agent("GET", f"/pages/{pid}/answers")[0], 404)
        self.assertFalse((self.store.root / "pages" / pid).exists())


class Paths(Base):
    def test_traversal_rejected(self):
        pid = self.publish(id="trav-page", images={"a.png": b64(PNG)})["id"]
        (Path(self.tmp.name) / "secret.txt").write_text("top")
        attempts = [
            f"/p/{pid}/asset/../../../key", f"/p/{pid}/asset/%2e%2e/%2e%2e/key", f"/p/{pid}/asset/..%2f..%2fkey",
            f"/p/{pid}/asset/a.png/../../meta.json", f"/p/{pid}/asset/.hidden.png", f"/p/{pid}/asset//a.png",
            f"/p/{pid}/asset/a.png%00.png", f"/p/{pid}/asset/..%5cx.png",
            f"/api/pages/{pid}/uploads/..%2f..%2fmeta.json", "/api/pages/..%2f..%2fdata/state",
            f"/api/pages/{pid}/uploads/{'0' * 31}", "/static/../server.py", "/static/..%2fserver.py",
            "/static/%2e%2e%2fkey", "/p/..%2f..", f"/api/pages/{pid}/answers/..%2fx",
        ]
        for a in attempts:
            st, r, p = self.req("GET", a, headers={"X-User": "owner"})
            self.assertIn(st, (400, 404, 405), a)
            self.assertNotIn(b"top", p)
            self.assertNotIn(KEY.encode(), p)
        self.assertEqual(self.agent("GET", "/pages/..%2f..%2fx/answers")[0], 404)
        self.assertEqual(self.br("PUT", f"/api/pages/{pid}/answers/..%2fx", {"note": "x"})[0], 404)
        self.assertFalse(any(p.name.startswith("x") for p in (self.store.root / "pages").rglob("*")))

    def test_asset_name_validation(self):
        for good in ("a.png", "img/a.png", "a/b/c.svg", "A_b-1.JPG"):
            self.assertTrue(nod.valid_asset_name(good), good)
        for bad in ("", "..", "../a.png", "a/../b.png", ".a.png", "a//b.png", "/a.png", "a.png/", "a\\b.png",
                    "a/b/c/d/e.png", "a b.png", "a\x00.png"):
            self.assertFalse(nod.valid_asset_name(bad), bad)


class SeenPrev(Base):
    def test_first_state_sets_seen(self):
        pid = self.publish(id="seen-page")["id"]
        self.assertIsNone(self.store._meta(pid)["seen_version"])
        self.assertEqual(self.br("GET", "/api/pages")[1]["pages"][0]["new_questions"], 0)
        st, s = self.br("GET", f"/api/pages/{pid}/state")
        self.assertEqual((s["meta"]["seen_version"], s["prev"], s["readonly"]), (1, None, False))

    def test_republish_prev_and_new_questions(self):
        pid = self.publish(id="seen-page")["id"]
        self.br("GET", f"/api/pages/{pid}/state")
        d2 = sample(extra_q={"id": "q3", "title": "New"})
        d2["questions"].append({"id": "q4", "title": "More"})
        self.assertEqual(self.publish(d2, id=pid)["version"], 2)
        row = self.br("GET", "/api/pages")[1]["pages"][0]
        self.assertEqual((row["version"], row["new_questions"], row["total"]), (2, 2, 4))
        st, s = self.br("GET", f"/api/pages/{pid}/state")
        self.assertEqual(len(s["prev"]["questions"]), 2)
        self.assertEqual(len(s["data"]["questions"]), 4)
        st, old = self.br("GET", f"/api/pages/{pid}/state?v=1")
        self.assertEqual((len(old["data"]["questions"]), old["readonly"]), (2, True))
        self.assertEqual(self.br("GET", f"/api/pages/{pid}/state?v=9")[0], 404)
        self.assertEqual(self.br("GET", f"/api/pages/{pid}/state?v=x")[0], 400)
        self.assertEqual(self.br("POST", f"/api/pages/{pid}/seen")[1], {"seen_version": 2})
        st, s = self.br("GET", f"/api/pages/{pid}/state")
        self.assertIsNone(s["prev"])
        self.assertEqual(self.br("GET", "/api/pages")[1]["pages"][0]["new_questions"], 0)

    def test_done_sets_seen(self):
        pid = self.publish(id="seen-page")["id"]
        self.br("GET", f"/api/pages/{pid}/state")
        self.publish(id=pid)
        self.assertEqual(self.store._meta(pid)["seen_version"], 1)
        self.br("POST", f"/api/pages/{pid}/done")
        self.assertEqual(self.store._meta(pid)["seen_version"], 2)


class Housekeeping(Base):
    def test_cleanup_old_archived(self):
        old = self.publish(id="old-page")["id"]
        young = self.publish(id="young-page")["id"]
        opened = self.publish(id="open-page")["id"]
        self.agent("POST", f"/pages/{old}/archive")
        self.agent("POST", f"/pages/{young}/archive")
        self.assertEqual(self.store.cleanup(365 * 86400), [])
        meta = self.store._meta(old)
        meta["updated"] = "2020-01-01T00:00:00Z"
        self.store._save_meta(old, meta)
        self.assertEqual(self.store.cleanup(365 * 86400), [old])
        self.assertFalse((self.store.root / "pages" / old).exists())
        self.assertTrue(self.store.exists(young) and self.store.exists(opened))
        far = time.time() + 400 * 86400  # injectable clock
        self.assertEqual(self.store.cleanup(365 * 86400, now=far), [young])
        self.assertTrue(self.store.exists(opened))  # open pages are never deleted


class WebFiles(Base):
    def test_serving_and_503(self):
        pid = self.publish()["id"]
        st, r, p = self.req("GET", f"/p/{pid}", headers={"X-User": "owner"})
        self.assertEqual((st, p), (200, b"<html>page</html>"))
        self.assertIn("default-src 'self'", r.getheader("Content-Security-Policy"))
        self.assertEqual(r.getheader("Cache-Control"), "no-store")
        st, r, p = self.req("GET", "/", headers={"X-User": "owner"})
        self.assertEqual((st, r.getheader("Content-Type")), (503, "text/plain; charset=utf-8"))
        st, r, p = self.req("GET", "/static/app.js?h=abc", headers={"X-User": "owner"})
        self.assertEqual((st, p), (200, b"//js"))
        self.assertEqual(r.getheader("Cache-Control"), "no-cache")  # wrong hash is never immutable
        self.assertEqual(self.req("GET", "/static/app.css", headers={"X-User": "owner"})[0], 503)
        self.assertEqual(self.req("GET", "/p/unknown-page", headers={"X-User": "owner"})[0], 404)
        self.assertEqual(self.req("GET", "/nothing", headers={"X-User": "owner"})[0], 404)


class Review(Base):
    """Fixes of the pre-deploy review."""

    def test_done_read_and_peek(self):
        pid = self.publish(id="done-page")["id"]
        self.assertEqual(self.agent("GET", f"/pages/{pid}/answers?peek=1")[1]["done_read"], 0)
        self.br("POST", f"/api/pages/{pid}/done")
        self.br("POST", f"/api/pages/{pid}/done")
        r = self.agent("GET", f"/pages/{pid}/answers?peek=1")[1]
        self.assertEqual((r["done_read"], len(r["done"])), (0, 2))  # peek does not change it
        r = self.agent("GET", f"/pages/{pid}/answers")[1]
        self.assertEqual(r["done_read"], 2)
        self.assertEqual(self.agent("GET", f"/pages/{pid}/answers?peek=1")[1]["done_read"], 2)
        self.publish(id=pid)  # a republish does not reset it
        self.assertEqual(self.agent("GET", f"/pages/{pid}/answers?peek=1")[1]["done_read"], 2)
        self.br("POST", f"/api/pages/{pid}/done")
        r = self.agent("GET", f"/pages/{pid}/answers?peek=1")[1]
        self.assertEqual((r["done_read"], len(r["done"])), (2, 3))

    def test_thread_url_is_stored_validated_and_optional(self):
        url = "https://claude.ai/code/project/chan_x?thread=cmsg_y"
        pid = self.publish(id="th-page", session={"id": "cmsg_y", "title": "T", "kind": "projects", "url": url})["id"]
        self.assertEqual(self.br("GET", f"/api/pages/{pid}/state")[1]["meta"]["session"]["url"], url)
        rows = self.br("GET", "/api/pages")[1]["pages"]
        self.assertEqual([r["thread_url"] for r in rows if r["id"] == pid], [url])
        pid2 = self.publish(id="no-th")["id"]  # old pages and pages without a thread keep working
        self.assertIsNone(self.br("GET", f"/api/pages/{pid2}/state")[1]["meta"]["session"])
        self.assertIsNone([r for r in self.br("GET", "/api/pages")[1]["pages"] if r["id"] == pid2][0]["thread_url"])

    def test_thread_url_rejects_foreign_or_bad_values(self):
        for bad in ("http://claude.ai/x", "https://evil.example/x", "javascript:alert(1)", 5,
                    "https://claude.ai/" + "a" * 300, "https://claude.ai/a b"):
            st, _ = self.agent("POST", "/pages", {"data": sample(), "session": {"url": bad}})
            self.assertEqual(st, 400, bad)

    def test_only_the_waiting_session_marks_presses_read(self):
        pid = self.publish(id="reader-page")["id"]
        self.assertEqual(self.agent("GET", f"/pages/{pid}/wait?since=0&timeout=0&reader=thread-1")[0], 204)
        self.br("POST", f"/api/pages/{pid}/done")
        r = self.agent("GET", f"/pages/{pid}/answers?reader=main-1")[1]  # another session reads
        self.assertEqual((r["done_read"], len(r["done"])), (0, 1))
        st = self.br("GET", f"/api/pages/{pid}/state")[1]
        self.assertEqual(st["meta"]["done_read"], 0)  # the page still shows "not taken"
        r = self.agent("GET", f"/pages/{pid}/answers?reader=thread-1")[1]
        self.assertEqual(r["done_read"], 1)
        st = self.br("GET", f"/api/pages/{pid}/state")[1]
        self.assertEqual(st["meta"]["done_read"], 1)
        self.assertTrue(st["meta"]["done_read_at"])

    def test_dead_waiter_loses_the_page_and_state_hides_reader(self):
        pid = self.publish(id="ttl-page")["id"]
        self.agent("GET", f"/pages/{pid}/answers?peek=1&claim=1&reader=thread-1")
        st = self.br("GET", f"/api/pages/{pid}/state")[1]
        self.assertNotIn("reader", st["meta"])  # the session id stays on the server
        self.br("POST", f"/api/pages/{pid}/done")
        self.store.READER_TTL = 0  # the waiting thread has not polled for longer than the limit
        self.assertEqual(self.agent("GET", f"/pages/{pid}/answers?reader=main-1")[1]["done_read"], 1)

    def test_claim_moves_reader_and_no_reader_still_marks(self):
        pid = self.publish(id="claim-page")["id"]
        self.agent("GET", f"/pages/{pid}/answers?peek=1&claim=1&reader=old")
        self.agent("GET", f"/pages/{pid}/answers?peek=1&claim=1&reader=new")  # handoff: the last waiter wins
        self.br("POST", f"/api/pages/{pid}/done")
        self.assertEqual(self.agent("GET", f"/pages/{pid}/answers?reader=old")[1]["done_read"], 0)
        self.assertEqual(self.agent("GET", f"/pages/{pid}/answers")[1]["done_read"], 1)  # old clients: as before
        self.br("POST", f"/api/pages/{pid}/done")
        self.assertEqual(self.agent("GET", f"/pages/{pid}/answers?reader=bad%20id")[1]["done_read"], 2)  # invalid = none

    def test_counts_images_only_answer(self):
        pid = self.publish(id="count-page")["id"]
        st, r, p = self.req("POST", f"/api/pages/{pid}/uploads", raw=PNG,
                            headers={"X-User": "owner", "Origin": ORIGIN, "Content-Type": "image/png"})
        uid = json.loads(p)["id"]
        self.br("PUT", f"/api/pages/{pid}/answers/q1", {"images": [uid]})
        self.assertEqual(self.agent("GET", f"/pages/{pid}/answers")[1]["answered"], 1)
        self.assertEqual(self.agent("GET", "/pages")[1]["pages"][0]["answered"], 1)

    def test_assets_per_version_and_etag(self):
        q = {"id": "q3", "title": "t", "options": [{"label": "x", "image": "pic.png"}]}
        pid = self.publish(sample(q), id="ver-page", images={"pic.png": b64(PNG), "keep.png": b64(PNG + b"k")})["id"]
        new = PNG + b"new"
        self.publish(sample(q), id=pid, images={"pic.png": b64(new)})  # keep.png is not re-sent: kept
        h = {"X-User": "owner"}
        st, r, p = self.req("GET", f"/p/{pid}/asset/pic.png", headers=h)
        self.assertEqual((st, p), (200, new))
        self.assertEqual(r.getheader("Cache-Control"), "no-cache")
        etag = r.getheader("ETag")
        self.assertRegex(etag, r'^"[0-9a-f]{64}"$')
        self.assertEqual(self.req("GET", f"/p/{pid}/asset/pic.png?v=1", headers=h)[2], PNG)
        self.assertEqual(self.req("GET", f"/p/{pid}/asset/pic.png?v=2", headers=h)[2], new)
        st, r, p = self.req("GET", f"/p/{pid}/asset/pic.png?v=1", headers=h)
        self.assertNotEqual(r.getheader("ETag"), etag)
        st, r, p = self.req("GET", f"/p/{pid}/asset/pic.png", headers={**h, "If-None-Match": etag})
        self.assertEqual((st, p), (304, b""))
        self.assertEqual(self.req("GET", f"/p/{pid}/asset/keep.png?v=1", headers=h)[2], PNG + b"k")
        self.assertEqual(self.req("GET", f"/p/{pid}/asset/keep.png", headers=h)[2], PNG + b"k")
        self.assertEqual(self.req("GET", f"/p/{pid}/asset/pic.png?v=9", headers=h)[0], 404)
        self.agent("DELETE", f"/pages/{pid}")
        self.assertEqual(self.req("GET", f"/p/{pid}/asset/pic.png", headers=h)[0], 404)

    def test_static_hash_allowlist_and_headers(self):
        web = Path(self.tmp.name) / "web"
        (web / "page.html").write_text('<link href="/static/app.css"><script src="/static/app.js"></script>')
        (web / "app.css").write_text("a{}")
        (web / "dev_mock.py").write_text("secret")
        (web / "dev_demo.js").write_text("demo")
        pid = self.publish()["id"]
        h = {"X-User": "owner"}
        st, r, p = self.req("GET", f"/p/{pid}", headers=h)
        m = __import__("re").findall(rb'/static/app\.(js|css)\?h=([0-9a-f]{12})"', p)
        self.assertEqual(len(m), 2, p)
        self.assertEqual(r.getheader("Cache-Control"), "no-store")
        self.assertEqual(r.getheader("X-Frame-Options"), "DENY")
        csp = r.getheader("Content-Security-Policy")
        for part in ("frame-ancestors 'none'", "base-uri 'none'", "form-action 'self'"):
            self.assertIn(part, csp)
        digest = dict(m)[b"js"].decode()
        st, r, p = self.req("GET", f"/static/app.js?h={digest}", headers=h)
        self.assertEqual(r.getheader("Cache-Control"), "public, max-age=31536000, immutable")
        self.assertEqual(self.req("GET", "/static/app.js", headers=h)[1].getheader("Cache-Control"), "no-cache")
        for name in ("dev_mock.py", "dev_demo.js", "page.html"):
            self.assertEqual(self.req("GET", f"/static/{name}", headers=h)[0], 404, name)
        # a changed file gets a new hash
        time.sleep(0.02)
        (web / "app.js").write_text("//js changed!")
        p2 = self.req("GET", f"/p/{pid}", headers=h)[2]
        self.assertNotIn(digest.encode(), p2)

    def test_favicon_public(self):
        st, r, p = self.req("GET", "/favicon.ico")
        self.assertEqual((st, p), (204, b""))

    def test_cleanup_rechecks_under_lock(self):
        pid = self.publish(id="race-page")["id"]
        self.agent("POST", f"/pages/{pid}/archive")
        meta = self.store._meta(pid)
        meta["updated"] = "2020-01-01T00:00:00Z"
        self.store._save_meta(pid, meta)
        real = self.store.list_pages

        def stale_list(status="all", browser=False):
            rows = real(status, browser)  # snapshot says: archived and old
            self.agent("POST", f"/pages/{pid}/reopen")  # ...then the owner reopens it before cleanup locks
            return rows
        self.store.list_pages = stale_list
        self.assertEqual(self.store.cleanup(365 * 86400), [])
        self.assertTrue(self.store.exists(pid))

    def test_delete_publish_keeps_one_lock(self):
        pid = self.publish(id="lock-page")["id"]
        first = self.store._pages[pid]
        self.store.delete(pid)
        self.assertNotIn(pid, self.store._pages)
        self.publish(id=pid)
        second = self.store._pages[pid]
        self.assertIsNot(first, second)
        self.assertIs(self.store.page(pid), second)
        # a publish blocked on the page lock while the page is deleted re-registers a fresh lock
        t = threading.Thread(target=lambda: self.store.publish({"id": pid, "data": sample()}))
        with second.cond:
            t.start()
            time.sleep(0.2)
            self.store.delete(pid)
        t.join(5)
        self.assertFalse(t.is_alive())
        third = self.store._pages[pid]
        self.assertIsNot(third, second)
        self.assertIs(self.store.page(pid), third)
        self.assertEqual(self.store._meta(pid)["version"], 1)


class PersonalPilot(Base):
    def setUp(self):
        super().setUp()
        self.srv.web_dir = ROOT / "service" / "nod" / "web"
        self.store.pilot = True

    def test_proxy_editor_and_classic_compatibility(self):
        self.assertEqual(self.j("PUT","/api/editor",{"enabled":False})[0],403)
        self.assertEqual(self.br("PUT","/api/editor",{"enabled":False},headers={"Origin":"https://example.test"})[0],403)
        self.assertEqual(self.j("GET","/decisions/app.js")[0],403)
        self.assertEqual(self.br("GET","/decisions/server.py")[0],404)
        self.assertEqual(self.agent("GET","/preferences?project=Test")[1]["mode"],"balanced")
        self.assertIn(b"/decisions/", self.br("GET","/")[1])
        self.assertEqual(self.br("PUT","/api/editor",{"enabled":False})[0],200)
        pid = self.publish()["id"]
        self.assertIn(b"/static/",self.br("GET","/p/"+pid)[1])
        self.br("PUT",f"/api/pages/{pid}/answers/q1",{"choice":"A"})
        self.br("POST",f"/api/pages/{pid}/done")
        self.br("PUT","/api/editor",{"enabled":True})
        self.assertIn(b"/static/",self.br("GET","/p/"+pid)[1])
        self.assertEqual(self.agent("GET",f"/pages/{pid}/answers")[1]["answers"]["q1"]["choice"],"A")
        self.assertIn(b"/decisions/",self.br("GET","/p/"+self.publish()["id"])[1])

    def test_image_changes_only_invalidate_real_references(self):
        data = sample()
        data["questions"][0]["options"][0]["image"] = "mock.png"
        data["questions"][1]["context"] = "mock.png"
        pid = self.publish(data, {"mock.png": b64(PNG)})["id"]
        for qid in ("q1","q2"):
            self.store.put_answer(pid,qid,{"choice":"A"})
        self.publish(data, {"mock.png": b64(PNG+b"changed")},id=pid)
        self.assertEqual(list(self.store.state(pid,None)["answers"]),["q2"])

    def test_pilot_republish_old_draft_conflict_and_rollback(self):
        data = sample(project="Test")
        q = data["questions"][0]
        q.update(risk="routine")
        for option in q["options"]:
            option["reversible"] = True
        pid = self.publish(data)["id"]
        base = f"/api/pages/{pid}"
        for qid, value in (("q1","A"),("q2","Other")):
            self.assertEqual(self.br("PUT",base+"/answers/"+qid,{"choice":value,"revision":0,"version":1})[0],200)
        self.assertEqual(self.agent("GET",f"/pages/{pid}/answers")[1]["answers"],{})
        self.assertEqual(self.br("POST",base+"/done",{"suggest_memory":True})[0],200)
        self.assertEqual(self.agent("GET",f"/pages/{pid}/answers")[1]["answers"]["q1"]["choice"],"A")
        row, = self.br("GET","/api/memory")[1]["items"]
        self.br("POST","/api/memory",dict(row,action="approve"))
        self.assertEqual(self.publish(data,screen=True)["omitted"][0]["id"],"q1")
        q["title"] = "What changed?"
        self.publish(data,id=pid)
        self.assertEqual(self.br("PUT",base+"/answers/q1",{"choice":"B","version":1})[0],409)
        self.assertEqual(self.br("GET",base+"/state?v=1")[1]["answers"]["q1"]["choice"],"A")
        self.assertEqual(list(self.br("GET",base+"/state")[1]["answers"]),["q2"])
        self.assertFalse(self.agent("GET",f"/pages/{pid}/answers")[1]["submitted"])
        self.br("PUT","/api/editor",{"enabled":False})
        self.assertIn(b"/decisions/",self.br("GET","/p/"+pid)[1])
        self.assertNotIn("omitted",self.publish(data,screen=True))


class LimitedKey(Base):
    """An agent with a limited key sees and changes only the pages it published."""

    def helper(self, method, path, body=None):
        return self.j(method, "/api/agent" + path, body, {"Authorization": "Bearer helper-key"})

    def setUp(self):
        super().setUp()
        self.foreign = self.publish()["id"]
        st, res = self.helper("POST", "/pages", {"data": sample()})
        self.assertEqual(st, 200)
        self.own = res["id"]

    def test_lists_only_its_own(self):
        self.assertEqual([p["id"] for p in self.helper("GET", "/pages?status=all")[1]["pages"]], [self.own])
        self.assertEqual({p["id"] for p in self.agent("GET", "/pages?status=all")[1]["pages"]}, {self.own, self.foreign})

    def test_foreign_page_looks_missing(self):
        calls = [("GET", "/pages/%s/answers", None), ("GET", "/pages/%s/answers?peek=1&claim=1&reader=helper", None),
                 ("GET", "/pages/%s/uploads/x.png", None), ("GET", "/pages/%s/wait?since=0&timeout=1", None),
                 ("POST", "/pages/%s/notes/n1/messages", {"text": "x"}), ("POST", "/pages/%s/archive", None),
                 ("POST", "/pages/%s/reopen", None), ("DELETE", "/pages/%s", None)]
        # every agent route with a page id is on the list above
        self.assertEqual(len({(m, h) for m, rx, h in nod.ROUTES_AGENT if "pid" in rx.groupindex}), 7)
        for method, path, body in calls:
            foreign = self.helper(method, path % self.foreign, body)
            self.assertEqual(foreign[0], 404, path)
            self.assertEqual(foreign[1], self.helper(method, path % "no-such-page", body)[1], path)
        self.assertEqual(self.agent("GET", "/pages/%s/answers" % self.foreign)[0], 200)

    def test_cannot_take_over_an_id(self):
        for pid in (self.foreign, "new-page"):
            self.assertEqual(self.helper("POST", "/pages", {"id": pid, "data": sample()})[0], 404)
        self.assertFalse(self.store.exists("new-page"))
        self.assertEqual(self.agent("POST", "/pages", {"id": "new-page", "data": sample()})[0], 200)
        self.assertEqual(self.helper("GET", "/pages/new-page/answers")[0], 404)

    def test_own_page_works(self):
        st, res = self.helper("POST", "/pages", {"id": self.own, "data": sample()})
        self.assertEqual((st, res["version"]), (200, 2))
        self.assertEqual(self.helper("GET", "/pages/%s/answers" % self.own)[0], 200)
        self.assertEqual(self.agent("POST", "/pages", {"id": self.own, "data": sample()})[0], 200)  # the main key may, it stays the helper's
        self.assertEqual(self.helper("POST", "/pages/%s/archive" % self.own)[0], 200)
        self.assertEqual(self.helper("DELETE", "/pages/%s" % self.own)[0], 200)

    def test_no_memory_of_other_projects(self):
        self.store.pilot = True
        self.store.preferences("Secret", {"preferences": "private"})
        nod.write_json(self.store.root / "memory.json", [{"id": "1", "revision": 1, "key": "k", "project": "Secret",
                                                          "status": "active", "match": True, "text": "decision"}])
        q = "/preferences?project=Secret"
        self.assertIn("decision", json.dumps(self.agent("GET", q)[1], ensure_ascii=False))
        mine = json.dumps(self.helper("GET", q)[1], ensure_ascii=False)
        self.assertNotIn("decision", mine)
        self.assertNotIn("private", mine)

    def test_keys(self):
        for key in ("", "off", "helper-key2"):
            self.assertEqual(self.j("GET", "/api/agent/pages", None, {"Authorization": "Bearer " + key})[0], 401)
        self.assertEqual(self.req("GET", "/api/pages", headers={"Authorization": "Bearer helper-key"})[0], 403)

    def test_config(self):
        self.assertEqual(nod.parse_limited_keys(" helper=/a , b=/c"), {"helper": "/a", "b": "/c"})
        self.assertEqual(nod.parse_limited_keys(""), {})
        for bad in ("helper", "helper=", "A=/x", "a=/x,a=/y"):
            with self.assertRaises(SystemExit):
                nod.parse_limited_keys(bad)


class Chat(Base):
    def setUp(self):
        super().setUp()
        self.store.pilot = True  # the chat belongs to the current page editor
        self.pid = self.publish()["id"]

    def say(self, text="hello", **kw):
        st, m = self.br("POST", f"/api/pages/{self.pid}/chat", {"text": text, **kw})
        self.assertEqual(st, 200, m)
        return m

    def reply(self, text="reply"):
        return self.agent("POST", f"/pages/{self.pid}/notes/{nod.CHAT_ID}/messages", {"text": text})

    def state(self):
        return self.br("GET", f"/api/pages/{self.pid}/state")[1]

    def test_classic_page_refuses_chat(self):
        self.store.pilot = False
        pid = self.publish(sample(title="Classic"))["id"]
        self.assertEqual(self.agent("POST", "/pages", {"id": pid, "data": sample(), "chat": "changed"})[0], 409)
        self.assertEqual(self.store._meta(pid)["version"], 1)
        self.assertEqual(self.agent("POST", f"/pages/{pid}/notes/{nod.CHAT_ID}/messages", {"text": "x"})[0], 409)
        self.assertEqual(self.agent("POST", "/pages", {"id": pid, "data": sample()})[0], 200)

    def test_messages_wake_wait_and_are_claimed_together(self):
        self.say("one", target=T_TEXT, label="unclear")
        self.say("two")
        r = self.agent("GET", f"/pages/{self.pid}/wait?since=0&asks=0&timeout=1")[1]
        self.assertEqual([(a["first"], a["seq"], a["note_id"]) for a in r["asks"]], [(1, 2, nod.CHAT_ID)])
        self.assertEqual([m["text"] for m in r["asks"][0]["thread"]], ["one", "two"])
        self.assertEqual(r["asks"][0]["thread"][0]["target"]["quote"], T_TEXT["quote"])
        self.assertTrue(all(m["claimed_at"] for m in self.state()["chat"]))
        self.assertEqual(self.agent("GET", f"/pages/{self.pid}/wait?since=0&asks=2&timeout=0")[0], 204)

    def test_message_during_an_answer_is_not_lost(self):
        self.say("one")
        self.agent("GET", f"/pages/{self.pid}/wait?since=0&asks=0&timeout=0")
        self.say("two")
        self.assertEqual(self.reply()[0], 200)
        after = self.agent("GET", f"/pages/{self.pid}/answers?peek=1")[1]["asks_read"]
        r = self.agent("GET", f"/pages/{self.pid}/wait?since=0&asks={after}&timeout=0")[1]
        self.assertEqual((r["asks"][0]["first"], [m["text"] for m in r["asks"][0]["thread"]]), (2, ["one", "two", "reply"]))

    def test_context_is_short_but_has_every_new_message(self):
        for i in range(nod.CHAT_CONTEXT + 5):
            self.say(str(i))
        thread = self.agent("GET", f"/pages/{self.pid}/wait?since=0&asks=0&timeout=0")[1]["asks"][0]["thread"]
        self.assertEqual(len(thread), nod.CHAT_CONTEXT + 5)
        self.reply()
        self.say("new")
        thread = self.agent("GET", f"/pages/{self.pid}/wait?since=0&asks={nod.CHAT_CONTEXT + 5}&timeout=0")[1]["asks"][0]["thread"]
        self.assertEqual((len(thread), thread[-1]["text"]), (nod.CHAT_CONTEXT, "new"))

    def test_events_bring_the_reply_and_the_version(self):
        self.say()
        rev = self.state()["meta"]["rev"]
        self.reply("here")
        ev = self.br("GET", f"/api/pages/{self.pid}/events?since={rev}&timeout=1")[1]
        self.assertEqual((ev["chat"][-1]["who"], ev["chat"][-1]["text"], ev["version"]), ("claude", "here", 1))
        self.assertNotIn("ask", ev["chat"][-1])

    def test_change_from_chat_keeps_other_answers(self):
        data = sample()
        first, second = [q["id"] for q in data["questions"]][:2]
        for q in (first, second):
            self.assertEqual(self.br("PUT", f"/api/pages/{self.pid}/answers/{q}", {"note": "my answer"})[0], 200)
        rev = self.state()["meta"].get("rev", 0)
        data["questions"][1]["title"] += " (new)"
        self.publish(data, id=self.pid, chat="Question 2: new title")
        st = self.state()
        self.assertEqual(st["chat"][-1]["change"], {"version": 2, "questions": [second]})
        self.assertGreater(st["meta"]["rev"], rev)
        self.assertEqual(list(st["answers"]), [first])
        self.assertEqual(self.agent("POST", "/pages", {"id": self.pid, "data": data, "images": {}, "chat": " "})[0], 400)

    def test_bad_messages_and_archive(self):
        url = f"/api/pages/{self.pid}/chat"
        for body in ({}, {"text": " "}, {"text": 5}, {"text": "x" * 5001}, {"text": "x", "target": {"kind": "?"}},
                     {"text": "x", "label": "?"}, []):
            self.assertEqual(self.br("POST", url, body)[0], 400, body)
        self.assertEqual(self.br("POST", url, {"text": "x"}, headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.agent("GET", f"/pages/{self.pid}/answers")[1]["chat"], [])
        self.agent("POST", f"/pages/{self.pid}/archive")
        self.assertEqual(self.br("POST", url, {"text": "x"})[0], 409)
        self.assertEqual(self.reply()[0], 409)

    def test_limited_key_cannot_write_to_a_foreign_chat(self):
        st = self.j("POST", f"/api/agent/pages/{self.pid}/notes/{nod.CHAT_ID}/messages", {"text": "x"},
                    {"Authorization": "Bearer helper-key"})[0]
        self.assertEqual(st, 404)

    def test_limit(self):
        with unittest.mock.patch.object(nod, "CHAT_MAX", 2):
            self.say(), self.say()
            self.assertEqual(self.br("POST", f"/api/pages/{self.pid}/chat", {"text": "x"})[0], 409)

    def test_drawing_belongs_to_the_message(self):
        up = f"/api/pages/{self.pid}/uploads"
        uid = self.br("POST", up, raw=PNG, headers={"Content-Type": "image/png"})[1]["id"]
        target = {**T_IMG, "drawing": uid}
        self.assertEqual(self.br("POST", f"/api/pages/{self.pid}/chat", {"text": "x", "target": {**T_IMG, "drawing": "0" * 32}})[0], 400)
        self.say(target=target)
        self.assertEqual(self.br("POST", f"/api/pages/{self.pid}/chat", {"text": "x", "target": target})[0], 400)
        self.assertEqual(self.br("DELETE", f"{up}/{uid}")[0], 409)
        self.assertEqual(self.agent("GET", f"/pages/{self.pid}/uploads/{uid}")[0], 200)

    def test_pictures_belong_to_the_message(self):
        up, url = f"/api/pages/{self.pid}/uploads", f"/api/pages/{self.pid}/chat"
        a, b, c = (self.br("POST", up, raw=PNG, headers={"Content-Type": "image/png"})[1]["id"] for _ in range(3))
        for images in ("x", [5], ["0" * 32], ["../" + a], [a, a], [a] * 6, None):
            self.assertEqual(self.br("POST", url, {"text": "x", "images": images})[0], 400, images)
        self.assertEqual(self.br("POST", url, {"images": []})[0], 400)
        self.assertEqual(self.br("POST", url, {"text": "x", "images": [a], "target": {**T_IMG, "drawing": a}})[0], 400)
        self.assertEqual(self.agent("GET", f"/pages/{self.pid}/uploads/{a}")[0], 404)  # not sent yet
        self.assertEqual(self.say("", images=[a, b])["images"], [a, b])
        self.assertEqual(self.br("POST", url, {"text": "x", "images": [a]})[0], 400)
        self.assertEqual(self.br("DELETE", f"{up}/{b}")[0], 409)
        self.assertEqual(self.br("DELETE", f"{up}/{c}")[0], 200)
        self.assertEqual(self.agent("GET", f"/pages/{self.pid}/uploads/{b}")[0], 200)
        thread = self.agent("GET", f"/pages/{self.pid}/wait?since=0&asks=0&timeout=0")[1]["asks"][0]["thread"]
        self.assertEqual((thread[0]["text"], thread[0]["images"]), ("", [a, b]))


if __name__ == "__main__":
    unittest.main()
