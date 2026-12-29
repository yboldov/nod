import base64, contextlib, importlib.util, io, json, os, pathlib, tempfile, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

DIR = pathlib.Path(__file__).resolve().parent.parent / "plugins/nod/skills/decision-pages"
spec = importlib.util.spec_from_file_location("nod", DIR / "nod.py")
nod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nod)

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
KEY = "secret-key-123"


class Fake(BaseHTTPRequestHandler):
    state = {}

    def log_message(self, *a):
        pass

    def send(self, code, obj=None, raw=None, ctype="application/json"):
        body = raw if raw is not None else (b"" if obj is None else json.dumps(obj, ensure_ascii=False).encode("utf-8"))
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        st = self.state
        st.setdefault("requests", []).append((self.command, self.path, self.headers.get("Authorization")))
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n)) if n else None
        path = self.path.split("?")[0]
        if path == "/api/agent/health":
            return self.send(200, {"ok": True, "version": "1"})
        if self.headers.get("Authorization") != "Bearer " + KEY:
            return self.send(401, {"error": "no key"})
        if st.get("redirect"):
            self.send_response(302)
            self.send_header("Location", st["redirect"])
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if st.get("down") and not path.endswith("/wait"):
            return self.send(st["down"], {"error": "bad"})
        if self.command == "POST" and path == "/api/agent/pages":
            st["published"] = body
            return self.send(200, {"id": body.get("id") or "demo-ab12", "url": "https://x/p/demo-ab12",
                                   "version": 2, "created": not body.get("id")})
        if self.command == "GET" and path == "/api/agent/pages":
            return self.send(200, {"pages": st.get("pages", [])})
        if path.endswith("/answers"):
            resp = dict(st["answers"])
            if "done_read" in st:
                resp["done_read"] = st["done_read"]
            return self.send(200, resp)
        if "/uploads/" in path:
            return self.send(200, raw=PNG, ctype="image/png")
        if path.endswith("/wait"):
            st["waits"] = st.get("waits", 0) + 1
            if st.get("wait_codes"):
                return self.send(st["wait_codes"].pop(0), {"error": "temporary"})
            if st.get("fail_first") and st["waits"] == 1:
                self.connection.close()
                return
            if st.get("never"):
                return self.send(204)
            if st.get("wait_asks"):
                return self.send(200, {"asks": st["wait_asks"]})
            return self.send(200, {"done": {"answered": 1}})
        if self.command == "POST" and path.endswith("/messages"):
            st["message"] = (path, body)
            return self.send(200, {"id": "m1", "who": "claude", "text": body["text"]})
        if path.endswith("/archive"):
            return self.send(200, {"status": "archived"})
        return self.send(404, {"error": "no such page"})

    do_GET = do_POST = do_DELETE = handle_any


ANSWERS = {
    "id": "demo-ab12", "url": "https://x/p/demo-ab12", "title": "Diagrams", "status": "open", "version": 2,
    "total": 2, "answered": 1,
    "answers": {"where": {"choice": "A: on the right", "note": "line 1\nline 2", "images": ["u1"], "via": "accept-all"},
                "_general": {"note": "fine overall", "images": []}},
    "notes": [{"id": "n1", "target": {"kind": "text", "block": "q:where", "quote": "gets lost"}, "label": "unclear",
               "text": "what is this?"},
              {"id": "n2", "target": {"kind": "image", "block": "q:where", "src": "a.png", "x": 0.5, "y": 0.25},
               "label": "remove", "text": ""}],
    "done": [{"at": "2026-11-27T10:00:00Z", "answered": 1, "total": 2, "version": 2}],
}


class NodTest(unittest.TestCase):
    def setUp(self):
        Fake.state = {"answers": ANSWERS}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        env = {"NOD_URL": "http://127.0.0.1:%d" % self.server.server_port, "NOD_KEY": KEY, "HOME": self.tmp.name,
               "USERPROFILE": self.tmp.name, "PATH": os.environ.get("PATH", "")}
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        s = mock.patch.object(nod, "_sleep", lambda s: None)
        s.start()
        self.addCleanup(s.stop)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def run_nod(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = nod.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def data(self, **extra):
        data = {"title": "Diagrams", "questions": [{"id": "where", "title": "Where?", "options": [
            {"label": "A", "recommended": True}, {"label": "B"}]}], **extra}
        path = self.dir / "data.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    # validation
    def test_validation_errors(self):
        for bad in ({}, {"title": "t", "questions": []},
                    {"title": "t", "questions": [{"id": "a b", "title": "x"}]},
                    {"title": "t", "questions": [{"id": "a", "title": "x"}, {"id": "a", "title": "y"}]},
                    {"title": "t", "questions": [{"id": "a"}]}):
            self.assertTrue(nod.validate(bad)[0], bad)

    def test_two_recommended_is_a_warning(self):
        errors, warns = nod.validate({"title": "t", "questions": [{"id": "a", "title": "x", "options": [
            {"label": "1", "recommended": True}, {"label": "2", "recommended": True}]}]})
        self.assertEqual(errors, [])
        self.assertEqual(len(warns), 1)

    # publish
    def test_formats_validation(self):
        ok = {"title": "t", "questions": [
            {"id": "m", "title": "x", "type": "multi", "options": [{"label": "A", "recommended": True}, {"label": "B", "recommended": True}]},
            {"id": "n", "title": "x", "type": "number", "number": {"min": 1, "max": 9, "presets": [{"value": 3, "recommended": True}]}},
            {"id": "t", "title": "x", "type": "triage", "items": [{"id": "a", "label": "A", "recommended": "later"}]}]}
        self.assertEqual(nod.validate(ok), ([], []))
        for q in ({"id": "x", "title": "x", "type": "poll"}, {"id": "x", "title": "x", "type": "multi"},
                  {"id": "x", "title": "x", "type": "number", "number": {"min": 3, "max": 1}},
                  {"id": "x", "title": "x", "type": "triage", "items": [{"id": "a", "label": "A", "recommended": "yes"}]},
                  {"id": "x", "title": "x", "type": "triage", "items": [{"id": "a"}, {"id": "a"}]}):
            self.assertTrue(nod.validate({"title": "t", "questions": [q]})[0], q)
        warns = nod.validate({"title": "t", "questions": [
            {"id": "t", "title": "x", "type": "triage", "items": [{"id": "a", "label": "A"}]}]})[1]
        self.assertTrue(warns)

    def test_formats_render(self):
        resp = {"id": "p", "title": "T", "version": 1, "status": "open", "url": "u", "answered": 3, "total": 4,
                "questions": [{"id": "m", "title": "Checkboxes", "type": "multi"},
                              {"id": "n", "title": "Number", "type": "number", "unit": "lines"},
                              {"id": "t", "title": "Triage", "type": "triage",
                               "items": [{"id": "voice", "label": "Voice"}, {"id": "chute", "label": "Parachute"}]},
                              {"id": "f", "title": "Field"}],
                "answers": {"m": {"choice": "A; C", "choices": ["A", "C"], "inputs": {"C": "mine"}, "via": "accept-all"},
                            "n": {"choice": "3 lines", "value": 3},
                            "t": {"choice": "", "items": {"voice": {"verdict": "take", "note": "urgent"}}},
                            "f": {"choice": "From episode", "inputs": {"From episode": "7", "Other": "old"}}}}
        text = nod.render_answers(resp)
        self.assertIn("Choice (several): A; C (accepted with the", text)
        self.assertIn("Field in option \"C\": mine", text)
        self.assertIn("Number: 3 lines", text)
        self.assertIn("take: Voice (note: urgent)", text)
        self.assertIn("no decision: Parachute", text)
        self.assertIn("Choice: From episode\n    Field in option \"From episode\": 7", text)
        self.assertIn("\"Other\": old (option not chosen)", text)
        resp["questions"][1]["unit"] = ["line", "lines"]
        for v, word in ((1, "line"), (4, "lines"), (12, "lines"), (21, "lines")):
            resp["answers"]["n"]["value"] = v
            self.assertIn("Number: %d %s" % (v, word), nod.render_answers(resp))

    def test_wave2_render(self):
        resp = {"id": "p", "title": "T", "version": 1, "status": "open", "url": "u", "answered": 3, "total": 3,
                "questions": [{"id": "snd", "title": "Sound"},
                              {"id": "txt", "title": "Text", "type": "text", "draft": "Wash muddy pigs on your farm"},
                              {"id": "lay", "title": "Buttons", "type": "layout",
                               "items": [{"id": "jump", "label": "Jump", "x": 0.7, "y": 0.7},
                                         {"id": "coins", "label": "Coins", "x": 0.05, "y": 0.05}]}],
                "answers": {"snd": {"choice": "A", "ratings": {"A": "up", "B": "down"}},
                            "txt": {"choice": "edited", "text": "Wash dirty pigs on your own farm"},
                            "lay": {"choice": "x", "positions": {"jump": {"x": 0.04, "y": 0.44}, "coins": {"x": 0.05, "y": 0.05}}}},
                "done": [{"at": "t1", "again": "snd", "text": "brighter", "version": 1}]}
        text = nod.render_answers(resp)
        self.assertIn("Ratings: 👍 keep: A; 👎 drop: B", text)
        self.assertIn("\"muddy\" -> \"dirty\"", text)
        self.assertIn("added \"own\"", text)
        self.assertIn("Final text:\n        Wash dirty pigs on your own farm", text)
        self.assertIn("Jump: (0.70, 0.70) -> (0.04, 0.44), higher and to the left", text)
        self.assertIn("Coins: not moved", text)
        self.assertIn("\"Show more\" on question [snd]: brighter", text)
        resp["answers"]["txt"]["text"] = resp["questions"][1]["draft"]
        self.assertIn("no edits, the draft is accepted", nod.render_answers(resp))

    def test_wave2_validation_and_media_refs(self):
        data = {"title": "t", "questions": [
            {"id": "s", "title": "x", "rate": True, "again": True, "media": [{"src": "v/g.mp4"}],
             "options": [{"label": "A", "audio": "a.mp3", "recommended": True}]},
            {"id": "t", "title": "x", "type": "text", "draft": "d"},
            {"id": "l", "title": "x", "type": "layout", "layout": {"image": "s.png", "items": [{"id": "j", "label": "J", "x": 0.5, "y": 1}]}}]}
        self.assertEqual(nod.validate(data), ([], []))
        self.assertEqual(sorted(h[k] for h, k in nod.image_refs(data)), ["a.mp3", "s.png", "v/g.mp4"])
        for q in ({"id": "t", "title": "x", "type": "text"},
                  {"id": "l", "title": "x", "type": "layout", "layout": {"image": "s.png", "items": [{"id": "j", "label": "J", "x": 3, "y": 0}]}},
                  {"id": "r", "title": "x", "rate": True}):
            self.assertTrue(nod.validate({"title": "t", "questions": [q]})[0], q)

    def test_number_previews_are_uploaded_pictures(self):
        data = {"questions": [{"id": "n", "type": "number", "number": {"previews": [{"value": 1, "image": "img/a.png"}]}}]}
        self.assertEqual([c[k] for c, k in nod.image_refs(data)], ["img/a.png"])

    def test_publish_uploads_pictures_and_remembers_id(self):
        (self.dir / "img").mkdir()
        (self.dir / "img" / "a.png").write_bytes(PNG)
        path = self.data()
        d = json.loads(path.read_text(encoding="utf-8"))
        d["questions"][0]["images"] = [{"src": "img/a.png"}]
        d["questions"][0]["options"][0]["image"] = "img/a.png"
        d["sections"] = [{"title": "s", "text": ["t"], "images": [{"src": "img/a.png"}]}]
        path.write_text(json.dumps(d), encoding="utf-8")
        code, out, err = self.run_nod("publish", str(path))
        self.assertEqual(code, 0, err)
        self.assertIn("url: https://x/p/demo-ab12", out)
        self.assertIn("wait demo-ab12", out)
        sent = Fake.state["published"]
        self.assertEqual(list(sent["images"]), ["img-a.png"])
        self.assertEqual(base64.b64decode(sent["images"]["img-a.png"]), PNG)
        self.assertEqual(sent["data"]["questions"][0]["options"][0]["image"], "img-a.png")
        self.assertEqual((self.dir / ".nod-id").read_text().strip(), "demo-ab12")
        self.run_nod("publish", str(path))
        self.assertEqual(Fake.state["published"]["id"], "demo-ab12")

    def test_publish_thread_flag_is_remembered_and_prints_reply_line(self):
        path = self.data()
        url = "https://claude.ai/code/project/chan_x?thread=cmsg_y"
        code, out, err = self.run_nod("publish", str(path), "--thread", url)
        self.assertEqual(code, 0, err)
        sent = Fake.state["published"]["session"]
        self.assertEqual((sent["url"], sent["kind"]), (url, "projects"))
        self.assertIn("For the reply in the thread: Your answer is needed: Diagrams, 1 question, https://x/p/demo-ab12", out)
        self.assertTrue((self.dir / ".nod-thread").is_file())
        self.run_nod("publish", str(path))  # a new version keeps the link without the flag
        self.assertEqual(Fake.state["published"]["session"]["url"], url)

    def test_publish_rejects_foreign_thread_url(self):
        code, _, err = self.run_nod("publish", str(self.data()), "--thread", "https://evil.example/x")
        self.assertEqual(code, 2)
        self.assertNotIn("published", Fake.state)

    def test_bad_thread_url_is_not_saved_and_bad_marker_is_ignored(self):
        path = self.data()
        for bad in ("javascript:alert(1)", "https://claude.ai/x y"):
            self.assertEqual(self.run_nod("publish", str(path), "--thread", bad)[0], 2)
        self.assertFalse((self.dir / ".nod-thread").exists())
        (self.dir / ".nod-thread").write_text('{"url": 5}', encoding="utf-8")
        code, _, err = self.run_nod("publish", str(path))
        self.assertEqual(code, 0, err)
        self.assertNotIn("session", Fake.state["published"])

    def test_republish_does_not_replace_link_with_cloud_session(self):
        path = self.data()
        self.run_nod("publish", str(path))  # creates .nod-id, no link
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE_SESSION_ID": "cse_ABC123"}):
            self.run_nod("publish", str(path))
        self.assertNotIn("session", Fake.state["published"])

    def test_publish_cloud_session_fallback_and_no_link(self):
        path = self.data()
        code, out, _ = self.run_nod("publish", str(path))
        self.assertEqual(code, 0)
        self.assertNotIn("session", Fake.state["published"])  # no link known: nothing is sent
        self.assertNotIn("For the reply in the thread", out)
        (self.dir / ".nod-id").unlink()  # a new page again
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE_SESSION_ID": "cse_ABC123"}):
            code, out, _ = self.run_nod("publish", str(path))
        s = Fake.state["published"]["session"]
        self.assertEqual((s["url"], s["kind"]), ("https://claude.ai/code/session_ABC123", "cloud"))
        self.assertNotIn("For the reply in the thread", out)

    def test_publish_rejects_bad_picture_paths(self):
        for src in ("../x.png", "/etc/x.png", "C:/x.png", "http://x/y.png", "missing.png", "a.txt"):
            path = self.data()
            d = json.loads(path.read_text(encoding="utf-8"))
            d["questions"][0]["images"] = [{"src": src}]
            path.write_text(json.dumps(d), encoding="utf-8")
            (self.dir / "a.txt").write_text("x")
            code, _, err = self.run_nod("publish", str(path))
            self.assertEqual(code, 2, src)
            self.assertNotIn("published", Fake.state)

    def test_publish_size_limit(self):
        (self.dir / "big.png").write_bytes(b"0" * 1000)
        path = self.data()
        d = json.loads(path.read_text(encoding="utf-8"))
        d["questions"][0]["images"] = [{"src": "big.png"}]
        path.write_text(json.dumps(d), encoding="utf-8")
        with mock.patch.object(nod, "MAX_IMAGES_BYTES", 500):
            code, _, err = self.run_nod("publish", str(path))
        self.assertEqual(code, 2)
        self.assertIn("30 MB", err)

    # answers
    def test_answers_text(self):
        path = self.data()
        (self.dir / ".nod-id").write_text("demo-ab12")
        code, out, _ = self.run_nod("answers", str(path))
        self.assertEqual(code, 0)
        for text in ("[where] 1. Where?", "Choice: A: on the right", "accepted with the recommendations button", "Comment: line 1",
                     "Screenshots: 1", "\"gets lost\" [unclear]: what is this?", "picture a.png, position (50%, 25%) [remove]",
                     "General comment:", "fine overall", "Answered 1 of 2", "answered 1 of 2 (version 2)"):
            self.assertIn(text, out)

    def test_answers_json_and_save_images(self):
        code, out, _ = self.run_nod("answers", "demo-ab12", "--json")
        self.assertEqual(json.loads(out)["answered"], 1)
        target = self.dir / "shots"
        code, out, _ = self.run_nod("answers", "demo-ab12", "--save-images", str(target))
        self.assertEqual(code, 0)
        self.assertEqual((target / "where-1.png").read_bytes(), PNG)
        self.assertIn("where-1.png", out)

    # wait
    def test_wait_returns_on_done(self):
        code, out, _ = self.run_nod("wait", "demo-ab12")
        self.assertEqual(code, 0)
        self.assertIn("DONE", out)
        self.assertIn("Choice: A: on the right", out)
        self.assertIn("since=1&", [r for r in Fake.state["requests"] if "/wait" in r[1]][0][1])

    def test_wait_is_not_restarted_once_everything_is_answered(self):
        for submitted in ({}, {"submitted": True}):
            Fake.state["answers"] = dict(ANSWERS, answered=2, **submitted)
            for args in (("wait", "demo-ab12"), ("reply", "demo-ab12", "0123456789ab", "ok")):
                code, out, _ = self.run_nod(*args)
                self.assertEqual(code, 0)
                self.assertIn("do not run wait on this page again", out)
                self.assertNotIn("wait demo-ab12", out)

    def test_wait_is_restarted_while_answers_are_missing(self):
        code, out, _ = self.run_nod("wait", "demo-ab12")  # 1 of 2 answered
        self.assertEqual(code, 0)
        self.assertIn("wait demo-ab12", out)
        # all filled in, but "Done" not pressed on this version
        for state in ({"submitted": False}, {"done": []}, {"done": [{"again": "where", "version": 2}]}):
            self.assertFalse(nod.all_answered(dict(ANSWERS, answered=2, **state)))

    def test_wait_retries_network_errors(self):
        Fake.state["fail_first"] = True
        code, out, err = self.run_nod("wait", "demo-ab12")
        self.assertEqual(code, 0)
        self.assertEqual(Fake.state["waits"], 2)

    def test_wait_time_limit_exit_3(self):
        Fake.state["never"] = True
        with mock.patch.object(nod, "POLL_SECONDS", 1):
            code, out, _ = self.run_nod("wait", "demo-ab12", "--hours", "0.0003")
        self.assertEqual(code, 3)
        self.assertIn("Wait time", out)

    # others
    def test_list_and_archive(self):
        Fake.state["pages"] = [{"id": "demo-ab12", "url": "u", "title": "Diagrams", "status": "open", "version": 2,
                                "answered": 1, "total": 2, "done_at": None}]
        code, out, _ = self.run_nod("list", "--status", "open")
        self.assertIn("demo-ab12", out)
        self.assertIn("status=open", Fake.state["requests"][-1][1])
        code, out, _ = self.run_nod("archive", "demo-ab12")
        self.assertEqual(code, 0)
        self.assertIn("archived", out)

    def test_check_ok_wrong_key_and_unreachable(self):
        code, out, _ = self.run_nod("check")
        self.assertEqual(code, 0)
        self.assertIn("Key accepted", out)
        self.assertNotIn(KEY, out)
        with mock.patch.dict(os.environ, {"NOD_KEY": "bad"}):
            code, out, _ = self.run_nod("check")
        self.assertEqual(code, 1)
        self.assertNotIn("bad", out.replace("did not accept", ""))
        self.assertIn("key", out.lower())
        with mock.patch.dict(os.environ, {"NOD_URL": "http://127.0.0.1:9"}):
            code, out, _ = self.run_nod("check")
        self.assertEqual(code, 1)
        self.assertIn("unreachable", out)

    def test_key_from_file_and_cloud_hint(self):
        env = {k: v for k, v in os.environ.items() if k != "NOD_KEY"}
        (self.dir / ".config" / "nod").mkdir(parents=True)
        (self.dir / ".config" / "nod" / "key").write_text(KEY + "\n")
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(nod.read_key(), KEY)
            os.remove(self.dir / ".config" / "nod" / "key")
            self.assertEqual(nod.read_key(), "")
            self.assertIn("key file", nod.key_hint())
            os.environ["CLAUDE_CODE_REMOTE"] = "true"
            self.assertIn("the environment must allow the host", nod.key_hint())

    # review fixes
    def test_wait_survives_5xx_and_429(self):
        Fake.state["wait_codes"] = [503, 429, 502]
        code, out, err = self.run_nod("wait", "demo-ab12")
        self.assertEqual(code, 0, err)
        self.assertEqual(Fake.state["waits"], 4)
        self.assertIn("will retry", err)

    def test_other_commands_report_temporary_unavailable(self):
        for status in (500, 503, 429):
            Fake.state["down"] = status
            code, out, err = self.run_nod("list")
            self.assertEqual(code, 1)
            self.assertIn("temporarily unavailable", err)

    def test_wait_reports_again_as_new_round_exit_5(self):
        ans = json.loads(json.dumps(ANSWERS))
        ans["done"].append({"at": "2026-11-27T11:00:00Z", "again": "where", "text": "brighter", "version": 2})
        Fake.state.update({"answers": ans, "done_read": 1})  # the "Show more" is the only unread event
        code, out, _ = self.run_nod("wait", "demo-ab12")
        self.assertEqual(code, 5)
        self.assertIn("ANOTHER ROUND", out)
        self.assertIn("Question [where]: the user asks for new options. What to change: brighter", out)
        Fake.state["done_read"] = 0  # a real "Done" is unread too: that wins
        code, out, _ = self.run_nod("wait", "demo-ab12")
        self.assertEqual(code, 0)
        self.assertIn("DONE", out)

    def test_wait_reports_done_pressed_before_start(self):
        Fake.state["done_read"] = 0  # one done event, none read yet
        code, out, _ = self.run_nod("wait", "demo-ab12")
        self.assertEqual(code, 0)
        self.assertIn("DONE", out)
        self.assertEqual(Fake.state.get("waits", 0), 0)  # no long poll needed
        urls = [r[1] for r in Fake.state["requests"]]
        self.assertTrue(any("answers?peek=1" in u for u in urls))
        self.assertTrue(any(u.endswith("/answers") for u in urls))  # then the real read

    def test_wait_and_answers_send_the_session_as_reader(self):
        Fake.state["done_read"] = 0
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "sess-1 x"}):
            code, _, _ = self.run_nod("wait", "demo-ab12")
        self.assertEqual(code, 0)
        urls = [r[1] for r in Fake.state["requests"]]
        self.assertTrue(any("peek=1&claim=1&reader=sess-1x" in u for u in urls))  # claims the page
        self.assertTrue(any(u.endswith("/answers?reader=sess-1x") for u in urls))  # its own read marks presses

    def test_network_retry_pause_is_short(self):
        pauses = []
        clock = iter(range(0, 10000, 7))
        with mock.patch.dict(os.environ, {"NOD_URL": "http://127.0.0.1:9"}), \
                mock.patch.object(nod, "_sleep", pauses.append), \
                mock.patch.object(nod.time, "monotonic", lambda: next(clock)):
            code, _, _ = self.run_nod("wait", "demo-ab12", "--hours", "0.05")
        self.assertEqual(code, 3)
        self.assertGreater(len(pauses), 5)
        self.assertLessEqual(max(pauses), 5)  # a network error never delays "Done" by more than 5 s

    def test_wait_long_polls_from_len_done_when_all_read(self):
        Fake.state["done_read"] = 1
        code, out, _ = self.run_nod("wait", "demo-ab12")
        self.assertEqual(code, 0)
        self.assertIn("since=1&", [r for r in Fake.state["requests"] if "/wait" in r[1]][0][1])

    # mini-threads
    ASK = {"seq": 3, "note_id": "0123456789ab", "label": None,
           "target": {"kind": "text", "block": "q:where", "quote": "gets lost"},
           "thread": [{"id": "a", "who": "user", "text": "what is this?", "ask": 1, "first": True},
                      {"id": "b", "who": "claude", "text": "It is so"},
                      {"id": "c", "who": "user", "text": "and why?", "ask": 3}]}

    def test_wait_prints_question_and_exits_4(self):
        Fake.state["wait_asks"] = [self.ASK]
        Fake.state["answers"] = dict(ANSWERS, asks=3, asks_read=2)
        code, out, _ = self.run_nod("wait", "demo-ab12")
        self.assertEqual(code, 4)
        self.assertIn("QUESTION in a mini-thread", out)
        self.assertIn("\"gets lost\"", out)
        self.assertIn("User: and why?  <- question", out)
        self.assertIn("Claude: It is so", out)
        self.assertIn('reply demo-ab12 0123456789ab "answer text"', out)
        self.assertIn("&asks=2", [r for r in Fake.state["requests"] if "/wait" in r[1]][0][1])

    def test_wait_without_mini_thread_support_sends_no_asks(self):
        code, _, _ = self.run_nod("wait", "demo-ab12")  # the old answers response has no asks_read
        self.assertEqual(code, 0)
        self.assertNotIn("asks=", [r for r in Fake.state["requests"] if "/wait" in r[1]][0][1])

    def test_reply_posts_message(self):
        code, out, _ = self.run_nod("reply", "demo-ab12", "0123456789ab", "An answer\non two lines")
        self.assertEqual(code, 0)
        self.assertEqual(Fake.state["message"], ("/api/agent/pages/demo-ab12/notes/0123456789ab/messages",
                                                 {"text": "An answer\non two lines"}))
        self.assertIn("wait demo-ab12", out)

    def test_reply_reads_stdin_and_rejects_bad_input(self):
        with mock.patch.object(nod.sys, "stdin", io.StringIO("from stdin\n")):
            self.assertEqual(self.run_nod("reply", "demo-ab12", "0123456789ab", "-")[0], 0)
        self.assertEqual(Fake.state["message"][1], {"text": "from stdin"})
        self.assertEqual(self.run_nod("reply", "demo-ab12", "0123456789ab", "  ")[0], 1)
        self.assertEqual(self.run_nod("reply", "demo-ab12", "zzz", "x")[0], 1)

    def test_answers_show_threads_and_flag_pending(self):
        notes = [dict(ANSWERS["notes"][0], id="0123456789ab", thread=self.ASK["thread"])]
        Fake.state["answers"] = dict(ANSWERS, notes=notes)
        code, out, _ = self.run_nod("answers", "demo-ab12")
        self.assertEqual(code, 0)
        self.assertIn("mini-thread, note 0123456789ab", out)
        self.assertIn("Claude: It is so", out)
        self.assertIn("UNANSWERED QUESTION", out)
        self.assertEqual(out.count("what is this?"), 1)  # the note text once: the first message is not repeated

    # page chat
    CHAT = [{"id": "a", "who": "user", "text": "how much apart?", "ask": 1,
             "target": {"kind": "text", "block": "q:where", "quote": "gets lost"}},
            {"id": "b", "who": "claude", "text": "435"}, {"id": "c", "who": "user", "text": "add 249", "ask": 2}]

    def test_wait_prints_chat_message(self):
        Fake.state["wait_asks"] = [{"seq": 2, "first": 2, "chat": True, "note_id": "0" * 12, "thread": self.CHAT}]
        Fake.state["answers"] = dict(ANSWERS, asks=2, asks_read=1)
        code, out, _ = self.run_nod("wait", "demo-ab12")
        self.assertEqual(code, 4)
        self.assertIn("CHAT MESSAGE", out)
        self.assertIn("User [about: \"gets lost\"]: how much apart?\n", out)
        self.assertIn("User: add 249  <- new", out)
        self.assertIn('reply demo-ab12 chat "answer text"', out)
        self.assertIn("--chat", out)

    def test_wait_saves_pictures_of_new_messages(self):
        thread = [dict(self.CHAT[0], images=["a" * 32]), self.CHAT[1], dict(self.CHAT[2], text="", images=["b" * 32, "c" * 32])]
        Fake.state["wait_asks"] = [{"seq": 2, "first": 2, "chat": True, "note_id": "0" * 12, "thread": thread}]
        Fake.state["answers"] = dict(ANSWERS, asks=2, asks_read=1, chat=thread)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(tempfile, "tempdir", tmp):
            code, out, _ = self.run_nod("wait", "demo-ab12")
            paths = [line.split("file: ")[1] for line in out.splitlines() if "file: " in line]
            self.assertEqual((code, len(paths)), (4, 2), out)
            self.assertTrue(all(pathlib.Path(p).read_bytes() == PNG for p in paths))
            self.assertIn("User [pictures: 2]: ", out)
            out = self.run_nod("answers", "demo-ab12", "--save-images", tmp)[1]
            self.assertIn("chat-a-1.png", out)
            self.assertIn("chat-c-2.png", out)
            with mock.patch.object(nod, "save_images", side_effect=nod.NodError("failure")):
                code, out, _ = self.run_nod("wait", "demo-ab12")
            self.assertEqual(code, 4)
            self.assertIn("The pictures did not download (failure)", out)

    def test_reply_to_chat(self):
        self.assertEqual(self.run_nod("reply", "demo-ab12", "chat", "ok")[0], 0)
        self.assertEqual(Fake.state["message"], ("/api/agent/pages/demo-ab12/notes/000000000000/messages", {"text": "ok"}))

    def test_answers_show_chat_and_flag_pending(self):
        Fake.state["answers"] = dict(ANSWERS, chat=self.CHAT)
        out = self.run_nod("answers", "demo-ab12")[1]
        self.assertIn("Chat on the page", out)
        self.assertIn("UNANSWERED MESSAGE", out)
        Fake.state["answers"] = dict(ANSWERS, chat=self.CHAT[:2])
        self.assertNotIn("UNANSWERED", self.run_nod("answers", "demo-ab12")[1])

    def test_publish_chat_needs_an_existing_page(self):
        self.assertEqual(self.run_nod("publish", str(self.data()), "--chat", "x")[0], 2)
        code, out, _ = self.run_nod("publish", str(self.data()), "--id", "demo-ab12", "--chat", "New option")
        self.assertEqual(code, 0)
        self.assertIn("do not send the link", out)
        self.assertIn("wait demo-ab12", out)

    def test_answers_reads_without_peek(self):
        self.run_nod("answers", "demo-ab12")
        self.assertFalse(any("peek" in r[1] for r in Fake.state["requests"]))

    def test_asset_names(self):
        spec2 = importlib.util.spec_from_file_location(
            "nod_server", DIR.parent.parent.parent.parent / "service/nod/server.py")
        srv = importlib.util.module_from_spec(spec2)
        spec2.loader.exec_module(srv)
        rels = ["фото.png", "скрин 1.png", "a..b.png", "x" * 200 + ".PNG", "img/a.png", "a b.png", "a_b.png",
                "Ы/Я.JPG", "..hidden.png", "n.tar.gz.png"]
        names = nod.asset_names(rels)
        for rel, name in names.items():
            self.assertTrue(srv.valid_asset_name(name), (rel, name))
            self.assertLessEqual(len(name), 90)
            self.assertNotIn("..", name)
            self.assertEqual(os.path.splitext(name)[1], os.path.splitext(rel)[1].lower())
        self.assertEqual(names["скрин 1.png"], "1.png")
        self.assertRegex(names["фото.png"], r"^[0-9a-f]{10}\.png$")
        self.assertEqual(names["img/a.png"], "img-a.png")
        self.assertNotEqual(names["a b.png"], names["a_b.png"])  # collision: both fall back to the path hash
        self.assertEqual(len(set(names.values())), len(rels))
        self.assertEqual(nod.asset_names(list(reversed(rels))), names)  # order independent
        self.assertEqual(nod.asset_names(["a b.png"])["a b.png"], "a_b.png")

    def test_publish_cyrillic_picture(self):
        (self.dir / "фото.png").write_bytes(PNG)
        path = self.data()
        d = json.loads(path.read_text(encoding="utf-8"))
        d["questions"][0]["images"] = [{"src": "фото.png"}]
        path.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.run_nod("publish", str(path))[0], 0)
        sent = Fake.state["published"]
        (name,) = sent["images"]
        self.assertEqual(sent["data"]["questions"][0]["images"][0]["src"], name)
        self.assertRegex(name, r"^[0-9a-f]{10}\.png$")

    def test_redirect_is_an_error_and_key_not_resent(self):
        other = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=other.serve_forever, daemon=True).start()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        Fake.state["redirect"] = "http://127.0.0.1:%d/api/agent/pages" % other.server_port
        code, out, err = self.run_nod("list")
        self.assertEqual(code, 1)
        self.assertIn("redirected", err)
        self.assertEqual(len(Fake.state["requests"]), 1)  # the redirect target was never contacted

    def test_key_not_sent_over_plain_http_to_remote(self):
        with mock.patch.dict(os.environ, {"NOD_URL": "http://example.invalid"}):
            code, out, err = self.run_nod("list")
        self.assertEqual(code, 2)
        self.assertIn("not https", err)
        self.assertNotIn(KEY, err)
        self.assertTrue(nod._key_allowed_for("https://nod.example.com"))
        self.assertTrue(nod._key_allowed_for("http://localhost:8791"))
        self.assertFalse(nod._key_allowed_for("http://nod.example.com"))

    # service address: from NOD_URL, else from the user profile, never a built-in default
    def test_url_from_profile(self):
        profile = self.dir / "profile.md"
        profile.write_text("# nod profile\nname: Alex\nnod_url: https://nod.example.com/\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != "NOD_URL"}
        env["NOD_PROFILE"] = str(profile)
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(nod.base_url(), "https://nod.example.com")
            self.assertEqual(nod.host(), "nod.example.com")

    def test_url_missing_points_to_setup(self):
        env = {k: v for k, v in os.environ.items() if k != "NOD_URL"}
        env["NOD_PROFILE"] = str(self.dir / "none.md")
        with mock.patch.dict(os.environ, env, clear=True):
            code, out, err = self.run_nod("list")
        self.assertEqual(code, 2)
        self.assertIn("nod:setup", err)

    def test_key_file_encoding(self):
        env = {k: v for k, v in os.environ.items() if k != "NOD_KEY"}
        kdir = self.dir / ".config" / "nod"
        kdir.mkdir(parents=True)
        with mock.patch.dict(os.environ, env, clear=True):
            (kdir / "key").write_bytes(b"\xef\xbb\xbf" + KEY.encode() + b"\r\n")  # UTF-8 with BOM
            self.assertEqual(nod.read_key(), KEY)
            (kdir / "key").write_bytes(("\ufeff" + KEY + "\r\n").encode("utf-16"))  # PowerShell style
            code, out, err = self.run_nod("check")
            self.assertEqual(code, 1)
            self.assertIn("wrong encoding", out + err)
            self.assertIn("UTF-8", out + err)
            self.assertNotIn("Traceback", out + err)
            code, out, err = self.run_nod("list")  # same clear line from another command, exit 1
            self.assertEqual(code, 1)
            self.assertIn("wrong encoding", err)


if __name__ == "__main__":
    unittest.main()
