#!/usr/bin/env python3
"""nod: a small self-hosted service for decision pages (see docs/plans/nod.md).

Stores pages an AI agent publishes, the owner's answers, notes and screenshots. Agents use /api/agent/*
with a bearer key; the browser UI sits behind a forward-auth proxy that sets X-User.

Standard library only. Env: NOD_DATA, NOD_USERS (default "owner"), NOD_ORIGIN, NOD_KEY_FILE, NOD_PUBLIC_URL.
Run: python3 server.py --host 0.0.0.0 --port 8791 [--trust-proxy] [--dev]
"""
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import signal
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

VERSION = "1"
PAGE_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{2,63}")
QID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
UID_RE = re.compile(r"[0-9a-f]{32}")
NID_RE = re.compile(r"[0-9a-f]{12}")
SEGMENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
MAX_ASSET_SEGMENTS = 4
LABELS = (None, "remove", "unclear", "good")
AGENT_LIMIT = 40 * 1024 * 1024
UPLOAD_LIMIT = 6 * 1024 * 1024
JSON_LIMIT = 1024 * 1024
RETENTION_DAYS = 365
ASSET_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
               ".gif": "image/gif", ".svg": "image/svg+xml"}
UPLOAD_TYPES = ("image/png", "image/jpeg", "image/webp", "image/gif")
HTML_CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
# Files /static may serve (dev_mock.py, dev_demo.js and the rest of the folder are never served).
STATIC_ALLOW = ("app.js", "inbox.js", "app.css")
STATIC_REF_RE = re.compile(r"(/static/)([A-Za-z0-9][A-Za-z0-9._-]*)(?=[\"'])")
HASH_RE = re.compile(r"[0-9a-f]{64}")
FILE_CSP = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
TRANSLIT = dict(zip("абвгдежзийклмнопрстуфыэ", "a b v g d e zh z i i k l m n o p r s t u f y e".split()))
TRANSLIT.update({"ё": "e", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch", "ъ": "", "ь": "",
                 "ю": "yu", "я": "ya"})


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> float:
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (ValueError, TypeError):
        return 0.0


def page_project(data: dict) -> str:
    """Project name shown in the inbox: `project`, else the page's `eyebrow`."""
    for key in ("project", "eyebrow"):
        if isinstance(data.get(key), str) and data[key].strip():
            return data[key].strip()
    return ""


def slugify(text: str) -> str:
    out = "".join(TRANSLIT.get(c, c) for c in text.lower())
    out = re.sub(r"[^a-z0-9]+", "-", out).strip("-")
    return out[:50].strip("-")


def sniff_image(b: bytes) -> str | None:
    if b.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if b.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if b[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    return None


def valid_asset_name(name: Any) -> bool:
    if not isinstance(name, str) or not name or len(name) > 300:
        return False
    segs = name.split("/")
    return len(segs) <= MAX_ASSET_SEGMENTS and all(SEGMENT_RE.fullmatch(s) and ".." not in s for s in segs)


def asset_type(name: str) -> str | None:
    return ASSET_TYPES.get(os.path.splitext(name)[1].lower())


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".tmp-{secrets.token_hex(4)}-{path.name}")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def write_json(path: Path, obj: Any) -> None:
    write_atomic(path, json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8"))


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return default


class Page:
    """Per-page lock + condition (waiters of the long poll sleep on it)."""

    def __init__(self) -> None:
        self.cond = threading.Condition(threading.RLock())
        self.deleted = False


class Store:
    def __init__(self, root: Path, public_url: str, owner: str = "owner"):
        self.root = Path(root)
        self.public_url = public_url.rstrip("/")
        self.owner = owner
        self.stopping = threading.Event()
        self._pages: dict[str, Page] = {}
        self._glock = threading.Lock()
        (self.root / "pages").mkdir(parents=True, exist_ok=True)

    # ----- paths / registry -----
    def pdir(self, pid: str) -> Path:
        if not PAGE_ID_RE.fullmatch(pid):
            raise HttpError(404, "Page not found")
        return self.root / "pages" / pid

    def url(self, pid: str) -> str:
        return f"{self.public_url}/p/{pid}"

    def page(self, pid: str) -> Page:
        d = self.pdir(pid)
        with self._glock:
            p = self._pages.get(pid)
            if p is None:
                if not (d / "meta.json").is_file():
                    raise HttpError(404, "Page not found")
                p = self._pages[pid] = Page()
            return p

    def exists(self, pid: str) -> bool:
        return bool(PAGE_ID_RE.fullmatch(pid)) and (self.root / "pages" / pid / "meta.json").is_file()

    # ----- low-level reads -----
    def _meta(self, pid: str) -> dict:
        m = read_json(self.pdir(pid) / "meta.json")
        if m is None:
            raise HttpError(404, "Page not found")
        return m

    def _save_meta(self, pid: str, meta: dict) -> None:
        write_json(self.pdir(pid) / "meta.json", meta)

    def _touch(self, pid: str, meta: dict) -> None:
        meta["updated"] = now_iso()
        self._save_meta(pid, meta)

    def _data(self, pid: str, n: int) -> dict:
        d = read_json(self.pdir(pid) / "versions" / f"{int(n)}.json")
        if d is None:
            raise HttpError(404, "No such version")
        return d

    def _qids(self, data: dict) -> list[str]:
        return [q["id"] for q in data.get("questions", []) if isinstance(q, dict) and "id" in q]

    def _counts(self, pid: str, meta: dict) -> tuple[int, int]:
        qids = self._qids(self._data(pid, meta["version"]))
        answers = read_json(self.pdir(pid) / "answers.json", {})
        n = 0
        for q in qids:
            a = answers.get(q) or {}
            if (a.get("choice") or "") or (a.get("note") or "").strip() or a.get("images"):
                n += 1
        return n, len(qids)

    def _row(self, pid: str, meta: dict) -> dict:
        answered, total = self._counts(pid, meta)
        done = read_json(self.pdir(pid) / "done.json", [])
        return {"id": pid, "url": self.url(pid), "title": meta["title"], "project": meta.get("project", ""),
                "status": meta["status"], "version": meta["version"], "answered": answered, "total": total,
                "updated": meta["updated"], "done_at": done[-1]["at"] if done else None,
                "thread_url": (meta.get("session") or {}).get("url")}

    def _manifest(self, pid: str, n: int) -> dict[str, str]:
        """Assets of version n: {name: content hash}. Files live in assets/<hash> (content-addressed)."""
        m = read_json(self.pdir(pid) / "versions" / f"{int(n)}.assets.json", {})
        return m if isinstance(m, dict) else {}

    def _assets(self, pid: str) -> set[str]:
        meta = read_json(self.pdir(pid) / "meta.json")
        return set(self._manifest(pid, meta["version"])) if meta else set()

    def _writable(self, meta: dict) -> None:
        if meta["status"] == "archived":
            raise HttpError(409, "The page is archived, changes are closed")

    # ----- validation -----
    def _validate(self, data: Any, assets: set[str]) -> None:
        def bad(msg: str) -> None:
            raise HttpError(400, msg)

        if not isinstance(data, dict):
            bad("data must be an object")
        if not isinstance(data.get("title"), str) or not data["title"].strip():
            bad("The page has no title")
        qs = data.get("questions")
        if not isinstance(qs, list) or not qs:
            bad("The page has no questions")
        seen: set[str] = set()
        for q in qs:
            if not isinstance(q, dict):
                bad("A question must be an object")
            qid = q.get("id")
            if not isinstance(qid, str) or not QID_RE.fullmatch(qid) or qid == "_general":
                bad(f"Bad question id: {qid!r}")
            if qid in seen:
                bad(f"Duplicate question id: {qid}")
            seen.add(qid)
            if not isinstance(q.get("title"), str) or not q["title"].strip():
                bad(f"Question {qid} has no title")
            opts = q.get("options", [])
            if not isinstance(opts, list) or not all(isinstance(o, dict) and isinstance(o.get("label"), str)
                                                     for o in opts):
                bad(f"Bad options in question {qid}")
            for o in opts:
                img = o.get("image")
                if img and (not isinstance(img, str) or img not in assets):
                    bad(f"Option image not found among images: {img}")
            holders = [q] + [s for s in data.get("sections", []) if isinstance(s, dict)]
            for h in holders:
                for im in h.get("images", []) or []:
                    src = im.get("src") if isinstance(im, dict) else None
                    if not isinstance(src, str) or src not in assets:
                        bad(f"Image not found among images: {src}")
        for key in ("sections",):
            if key in data and not isinstance(data[key], list):
                bad(f"{key} must be a list")

    def _decode_images(self, images: Any) -> dict[str, bytes]:
        if images is None:
            return {}
        if not isinstance(images, dict):
            raise HttpError(400, "images must be an object {name: base64}")
        out: dict[str, bytes] = {}
        for name, b64 in images.items():
            if not valid_asset_name(name):
                raise HttpError(400, f"Invalid image name: {name!r}")
            ctype = asset_type(name)
            if not ctype:
                raise HttpError(400, f"Invalid image extension: {name}")
            try:
                raw = base64.b64decode(b64, validate=True) if isinstance(b64, str) else None
            except (binascii.Error, ValueError):
                raw = None
            if not raw:
                raise HttpError(400, f"Image {name} could not be decoded from base64")
            if ctype == "image/svg+xml":
                if b"<svg" not in raw[:4096].lower():
                    raise HttpError(400, f"{name} does not look like an SVG")
            elif sniff_image(raw) != ctype:
                raise HttpError(400, f"The content of {name} does not match its format")
            out[name] = raw
        return out

    # ----- agent operations -----
    def publish(self, body: Any) -> dict:
        if not isinstance(body, dict):
            raise HttpError(400, "The request body must be an object")
        data = body.get("data")
        pid = body.get("id")
        if pid is not None and (not isinstance(pid, str) or not PAGE_ID_RE.fullmatch(pid)):
            raise HttpError(400, "Bad page id")
        session = body.get("session")
        if session is not None and not isinstance(session, dict):
            raise HttpError(400, "session must be an object")
        if session is not None:
            url = session.get("url")
            if url is not None and (not isinstance(url, str) or not url.startswith("https://claude.ai/")
                                    or len(url) > 300 or any(c.isspace() or ord(c) < 32 for c in url)):
                raise HttpError(400, "session.url: a https://claude.ai/... link of up to 300 characters is required")
        new_assets = self._decode_images(body.get("images"))
        if not isinstance(data, dict):
            raise HttpError(400, "No data")
        if pid is None:
            project = page_project(data)
            base = slugify(f"{project} {data.get('title', '')}") or "page"
            while True:
                pid = f"{base}-{secrets.token_hex(2)}"
                if not (self.root / "pages" / pid).exists():
                    break
        while True:
            with self._glock:
                page = self._pages.setdefault(pid, Page())
            with page.cond:
                with self._glock:
                    registered = self._pages.get(pid) is page
                if not registered:  # deleted while we waited for the lock: take the new registry entry
                    continue
                d = self.pdir(pid)
                meta = read_json(d / "meta.json")
                created = meta is None
                manifest = {} if created else self._manifest(pid, meta["version"])
                self._validate(data, set(manifest) | set(new_assets))
                for name, raw in new_assets.items():
                    h = hashlib.sha256(raw).hexdigest()
                    if not (d / "assets" / h).is_file():
                        write_atomic(d / "assets" / h, raw)
                    manifest[name] = h
                now = now_iso()
                if created:
                    project = page_project(data)
                    meta = {"id": pid, "title": data["title"], "project": project, "owner": self.owner,
                            "created": now, "updated": now, "status": "open", "version": 0, "seen_version": None,
                            "session": None, "done_read": 0}
                meta["version"] += 1
                meta["title"] = data["title"]
                if page_project(data):
                    meta["project"] = page_project(data)
                meta["status"] = "open"
                meta["updated"] = now
                if session is not None:
                    meta["session"] = {k: session.get(k) for k in ("id", "title", "kind", "url")}
                write_json(d / "versions" / f"{meta['version']}.assets.json", manifest)
                write_json(d / "versions" / f"{meta['version']}.json", data)
                self._save_meta(pid, meta)
                page.cond.notify_all()
            break
        return {"id": pid, "url": self.url(pid), "version": meta["version"], "created": created}

    def list_pages(self, status: str = "all", browser: bool = False) -> list[dict]:
        rows = []
        base = self.root / "pages"
        for d in sorted(base.iterdir()) if base.is_dir() else []:
            pid = d.name
            if not PAGE_ID_RE.fullmatch(pid) or not (d / "meta.json").is_file():
                continue
            try:
                page = self.page(pid)
                with page.cond:
                    meta = self._meta(pid)
                    if status != "all" and meta["status"] != status:
                        continue
                    row = self._row(pid, meta)
                    if browser:
                        row["new_questions"] = self._new_questions(pid, meta)
                    rows.append(row)
            except HttpError:
                continue
        rows.sort(key=lambda r: r["updated"], reverse=True)
        return rows

    def _new_questions(self, pid: str, meta: dict) -> int:
        seen = meta.get("seen_version")
        if seen is None or seen == meta["version"]:
            return 0
        try:
            old = set(self._qids(self._data(pid, seen)))
        except HttpError:
            return 0
        return sum(1 for q in self._qids(self._data(pid, meta["version"])) if q not in old)

    READER_TTL = 300.0  # a live `wait` re-claims at least every ~65 s; a dead one loses the page after this

    def claim(self, pid: str, reader: str | None) -> None:
        """The session that waits on a page becomes its reader (the last one to wait wins)."""
        if not reader:
            return
        page = self.page(pid)
        with page.cond:
            meta = self._meta(pid)
            now = time.time()
            if meta.get("reader") != reader or now - meta.get("reader_at", 0) > 60:
                meta["reader"], meta["reader_at"] = reader, now
                self._save_meta(pid, meta)

    def agent_answers(self, pid: str, peek: bool = False, reader: str | None = None) -> dict:
        """Answers for the agent. Reading (not peek) marks every done event so far as read (`done_read`),
        unless another session than the page's reader (the one that waits on it) reads it."""
        page = self.page(pid)
        with page.cond:
            meta = self._meta(pid)
            answered, total = self._counts(pid, meta)
            d = self.pdir(pid)
            done = read_json(d / "done.json", [])
            foreign = bool(reader and meta.get("reader") and reader != meta["reader"]
                           and time.time() - meta.get("reader_at", 0) < self.READER_TTL)
            if not peek and not foreign and meta.get("done_read", 0) != len(done):
                meta["done_read"] = len(done)
                meta["done_read_at"] = now_iso()
                self._save_meta(pid, meta)
            return {"done_read": meta.get("done_read", 0), "id": pid, "url": self.url(pid), "title": meta["title"], "status": meta["status"],
                    "version": meta["version"], "total": total, "answered": answered,
                    "questions": [{"id": q.get("id"), "title": q.get("title")}
                                  for q in self._data(pid, meta["version"]).get("questions", [])],
                    "answers": read_json(d / "answers.json", {}), "notes": read_json(d / "notes.json", []),
                    "done": done}

    def set_status(self, pid: str, status: str) -> dict:
        page = self.page(pid)
        with page.cond:
            meta = self._meta(pid)
            meta["status"] = status
            self._touch(pid, meta)
        return {"status": status}

    def delete(self, pid: str) -> dict:
        page = self.page(pid)
        with page.cond:
            shutil.rmtree(self.pdir(pid), ignore_errors=True)
            page.deleted = True
            page.cond.notify_all()
            with self._glock:  # unregister while still holding the page lock (see publish)
                if self._pages.get(pid) is page:
                    del self._pages[pid]
        return {"ok": True}

    def wait(self, pid: str, since: int, timeout: float) -> list | None:
        page = self.page(pid)
        end = time.monotonic() + timeout
        with page.cond:
            while True:
                if page.deleted or not (self.pdir(pid) / "meta.json").is_file():
                    raise HttpError(404, "Page not found")
                done = read_json(self.pdir(pid) / "done.json", [])
                if len(done) > since:
                    return done
                left = end - time.monotonic()
                if left <= 0 or self.stopping.is_set():
                    return None
                page.cond.wait(min(left, 0.5))

    def cleanup(self, max_age_seconds: float, now: float | None = None) -> list[str]:
        """Delete archived pages not touched for max_age_seconds. Returns deleted ids."""
        now = time.time() if now is None else now
        gone = []
        for row in self.list_pages("archived"):
            pid = row["id"]
            try:
                page = self.page(pid)
                with page.cond:  # re-check under the lock: the page may have been reopened or touched
                    meta = self._meta(pid)
                    if meta["status"] == "archived" and now - parse_iso(meta["updated"]) > max_age_seconds:
                        self.delete(pid)
                        gone.append(pid)
            except HttpError:
                pass
        return gone

    # ----- browser operations -----
    def state(self, pid: str, v: int | None) -> dict:
        page = self.page(pid)
        with page.cond:
            meta = self._meta(pid)
            if meta.get("seen_version") is None:
                meta["seen_version"] = meta["version"]
                self._save_meta(pid, meta)
            n = meta["version"] if v is None else v
            data = self._data(pid, n)
            seen = meta["seen_version"]
            prev = None
            if seen != meta["version"]:
                try:
                    prev = self._data(pid, seen)
                except HttpError:
                    prev = None
            d = self.pdir(pid)
            meta = {k: v for k, v in meta.items() if k not in ("reader", "reader_at")}
            return {"meta": meta, "data": data, "prev": prev, "answers": read_json(d / "answers.json", {}),
                    "notes": read_json(d / "notes.json", []), "done": read_json(d / "done.json", []),
                    "readonly": meta["status"] == "archived" or n != meta["version"]}

    def put_answer(self, pid: str, qid: str, body: Any) -> dict:
        if not isinstance(body, dict):
            raise HttpError(400, "The request body must be an object")
        page = self.page(pid)
        with page.cond:
            meta = self._meta(pid)
            self._writable(meta)
            if qid != "_general" and qid not in self._qids(self._data(pid, meta["version"])):
                raise HttpError(404, "No such question")
            d = self.pdir(pid)
            answers = read_json(d / "answers.json", {})
            cur = answers.get(qid, {})
            choice = body.get("choice", cur.get("choice"))
            note = body.get("note", cur.get("note", ""))
            images = body.get("images", cur.get("images", []))
            if choice is not None and (not isinstance(choice, str) or len(choice) > 500):
                raise HttpError(400, "Bad field choice")
            if not isinstance(note, str) or len(note) > 20000:
                raise HttpError(400, "Bad field note")
            if not isinstance(images, list) or len(images) > 30 or not all(
                    isinstance(u, str) and UID_RE.fullmatch(u) and (d / "uploads" / u).is_file() for u in images):
                raise HttpError(400, "Bad field images (ids of uploaded files are required)")
            ans: dict[str, Any] = {"note": note, "images": images, "at": now_iso()}
            if qid != "_general":
                ans = {"choice": choice, **ans}
                if "via" in body:
                    if body["via"] not in (None, "accept-all"):
                        raise HttpError(400, "Bad field via")
                    if body["via"]:
                        ans["via"] = body["via"]
                elif "choice" not in body and cur.get("via"):
                    ans["via"] = cur["via"]
            answers[qid] = ans
            write_json(d / "answers.json", answers)
            self._touch(pid, meta)
            return ans

    def add_note(self, pid: str, body: Any) -> dict:
        if not isinstance(body, dict):
            raise HttpError(400, "The request body must be an object")
        target = self._clean_target(body.get("target"))
        label = body.get("label")
        text = body.get("text", "")
        if label not in LABELS:
            raise HttpError(400, "Bad label")
        if not isinstance(text, str) or len(text) > 5000:
            raise HttpError(400, "Bad note text")
        if label is None and not text.strip():
            raise HttpError(400, "Empty note")
        page = self.page(pid)
        with page.cond:
            meta = self._meta(pid)
            self._writable(meta)
            d = self.pdir(pid)
            notes = read_json(d / "notes.json", [])
            note = {"id": secrets.token_hex(6), "target": target, "label": label, "text": text, "at": now_iso()}
            notes.append(note)
            write_json(d / "notes.json", notes)
            self._touch(pid, meta)
            return note

    @staticmethod
    def _clean_target(t: Any) -> dict:
        def s(key: str, limit: int, required: bool = False) -> str:
            v = t.get(key, "")
            if not isinstance(v, str) or len(v) > limit or (required and not v):
                raise HttpError(400, f"Bad field target.{key}")
            return v

        if not isinstance(t, dict) or t.get("kind") not in ("text", "image"):
            raise HttpError(400, "Bad target")
        if t["kind"] == "text":
            return {"kind": "text", "block": s("block", 200, True), "quote": s("quote", 2000),
                    "prefix": s("prefix", 500), "suffix": s("suffix", 500)}
        xy = {}
        for k in ("x", "y"):
            v = t.get(k)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1:
                raise HttpError(400, f"Bad field target.{k}")
            xy[k] = v
        return {"kind": "image", "block": s("block", 200, True), "src": s("src", 300, True), **xy}

    def delete_note(self, pid: str, nid: str) -> dict:
        page = self.page(pid)
        with page.cond:
            meta = self._meta(pid)
            self._writable(meta)
            d = self.pdir(pid)
            notes = read_json(d / "notes.json", [])
            rest = [n for n in notes if n.get("id") != nid]
            if len(rest) == len(notes):
                raise HttpError(404, "Note not found")
            write_json(d / "notes.json", rest)
            self._touch(pid, meta)
        return {"ok": True}

    def add_upload(self, pid: str, ctype: str, name: str, raw: bytes) -> dict:
        if ctype not in UPLOAD_TYPES:
            raise HttpError(415, "Allowed types: png, jpeg, webp, gif")
        if not raw:
            raise HttpError(400, "Empty file")
        if sniff_image(raw) != ctype:
            raise HttpError(400, "The file content does not match its type")
        page = self.page(pid)
        with page.cond:
            meta = self._meta(pid)
            self._writable(meta)
            uid = secrets.token_hex(16)
            d = self.pdir(pid) / "uploads"
            write_atomic(d / uid, raw)
            write_json(d / f"{uid}.json", {"type": ctype, "name": re.sub(r"[\x00-\x1f]", "", name)[:200],
                                           "size": len(raw)})
            return {"id": uid}

    def get_upload(self, pid: str, uid: str) -> tuple[bytes, str]:
        if not UID_RE.fullmatch(uid):
            raise HttpError(404, "File not found")
        self.page(pid)
        d = self.pdir(pid) / "uploads"
        info = read_json(d / f"{uid}.json")
        if info is None or not (d / uid).is_file():
            raise HttpError(404, "File not found")
        return (d / uid).read_bytes(), info["type"]

    def delete_upload(self, pid: str, uid: str) -> dict:
        page = self.page(pid)
        with page.cond:
            meta = self._meta(pid)
            self._writable(meta)
            if not UID_RE.fullmatch(uid) or not (self.pdir(pid) / "uploads" / uid).is_file():
                raise HttpError(404, "File not found")
            d = self.pdir(pid)
            (d / "uploads" / uid).unlink()
            (d / "uploads" / f"{uid}.json").unlink(missing_ok=True)
            answers = read_json(d / "answers.json", {})
            changed = False
            for a in answers.values():
                if uid in a.get("images", []):
                    a["images"] = [u for u in a["images"] if u != uid]
                    changed = True
            if changed:
                write_json(d / "answers.json", answers)
            return {"ok": True}

    def mark_done(self, pid: str) -> dict:
        page = self.page(pid)
        with page.cond:
            meta = self._meta(pid)
            self._writable(meta)
            d = self.pdir(pid)
            answered, total = self._counts(pid, meta)
            done = read_json(d / "done.json", [])
            done.append({"at": now_iso(), "answered": answered, "total": total, "version": meta["version"]})
            write_json(d / "done.json", done)
            meta["seen_version"] = meta["version"]
            self._touch(pid, meta)
            page.cond.notify_all()
            return {"done": done}

    def mark_seen(self, pid: str) -> dict:
        page = self.page(pid)
        with page.cond:
            meta = self._meta(pid)
            self._writable(meta)
            meta["seen_version"] = meta["version"]
            self._save_meta(pid, meta)
            return {"seen_version": meta["version"]}

    def asset(self, pid: str, name: str, v: int | None = None) -> tuple[bytes, str, str]:
        """(bytes, content type, content hash) of an asset in the current version, or in version v."""
        if not valid_asset_name(name) or not asset_type(name):
            raise HttpError(404, "Image not found")
        self.page(pid)
        meta = self._meta(pid)
        h = self._manifest(pid, meta["version"] if v is None else v).get(name)
        p = self.pdir(pid) / "assets" / h if h and HASH_RE.fullmatch(h) else None
        if p is None or not p.is_file():
            raise HttpError(404, "Image not found")
        return p.read_bytes(), asset_type(name), h  # type: ignore[return-value]


ROUTES_AGENT = [
    ("GET", r"/api/agent/pages", "a_list"),
    ("POST", r"/api/agent/pages", "a_publish"),
    ("GET", r"/api/agent/pages/(?P<pid>[^/]+)/answers", "a_answers"),
    ("GET", r"/api/agent/pages/(?P<pid>[^/]+)/uploads/(?P<uid>[^/]+)", "a_upload"),
    ("GET", r"/api/agent/pages/(?P<pid>[^/]+)/wait", "a_wait"),
    ("POST", r"/api/agent/pages/(?P<pid>[^/]+)/archive", "a_archive"),
    ("POST", r"/api/agent/pages/(?P<pid>[^/]+)/reopen", "a_reopen"),
    ("DELETE", r"/api/agent/pages/(?P<pid>[^/]+)", "a_delete"),
]
ROUTES_BROWSER = [
    ("GET", r"/", "b_inbox"),
    ("GET", r"/api/pages", "b_list"),
    ("GET", r"/p/(?P<pid>[^/]+)", "b_page"),
    ("GET", r"/p/(?P<pid>[^/]+)/asset/(?P<name>.+)", "b_asset"),
    ("GET", r"/static/(?P<name>[^/]+)", "b_static"),
    ("GET", r"/api/pages/(?P<pid>[^/]+)/state", "b_state"),
    ("PUT", r"/api/pages/(?P<pid>[^/]+)/answers/(?P<qid>[^/]+)", "b_answer"),
    ("POST", r"/api/pages/(?P<pid>[^/]+)/notes", "b_note_add"),
    ("DELETE", r"/api/pages/(?P<pid>[^/]+)/notes/(?P<nid>[^/]+)", "b_note_del"),
    ("POST", r"/api/pages/(?P<pid>[^/]+)/uploads", "b_upload_add"),
    ("GET", r"/api/pages/(?P<pid>[^/]+)/uploads/(?P<uid>[^/]+)", "b_upload_get"),
    ("DELETE", r"/api/pages/(?P<pid>[^/]+)/uploads/(?P<uid>[^/]+)", "b_upload_del"),
    ("POST", r"/api/pages/(?P<pid>[^/]+)/done", "b_done"),
    ("POST", r"/api/pages/(?P<pid>[^/]+)/seen", "b_seen"),
]
ROUTES_AGENT = [(m, re.compile(p), h) for m, p, h in ROUTES_AGENT]
ROUTES_BROWSER = [(m, re.compile(p), h) for m, p, h in ROUTES_BROWSER]


HTML_HEADERS = {"Content-Security-Policy": HTML_CSP, "Cache-Control": "no-store", "X-Frame-Options": "DENY"}


class Handler(BaseHTTPRequestHandler):
    server_version = "nod"
    sys_version = ""
    server: "NodServer"

    def log_message(self, fmt: str, *args: Any) -> None:  # replaced by our own one-line log
        pass

    def send_response(self, code: int, message: str | None = None) -> None:
        self._status = code
        super().send_response(code, message)

    # ----- entry points -----
    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_PUT(self) -> None:
        self._handle("PUT")

    def do_DELETE(self) -> None:
        self._handle("DELETE")

    def _handle(self, method: str) -> None:
        self._status = 0
        started = time.monotonic()
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        self.query = parse_qs(parts.query)
        quiet = path in ("/healthz", "/api/agent/health", "/favicon.ico") or path.endswith("/wait")
        try:
            self._route(method, path)
        except HttpError as e:
            self.close_connection = True
            self.send_json(e.status, {"error": e.message})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            traceback.print_exc(file=sys.stderr)
            try:
                self.send_json(500, {"error": "Internal server error"})
            except OSError:
                pass
        if not quiet and self.server.log:
            ms = int((time.monotonic() - started) * 1000)
            sys.stderr.write(f"{now_iso()} {method} {parts.path} {self._status} {ms}ms\n")

    def _route(self, method: str, path: str) -> None:
        if method == "GET" and path in ("/healthz", "/api/agent/health"):
            return self.send_json(200, {"ok": True, "version": VERSION})
        if method == "GET" and path == "/favicon.ico":  # public like /healthz: keeps browser noise out of the logs
            self.send_response(204)
            self.send_header("Cache-Control", "public, max-age=86400")
            self.send_header("Connection", "close")
            return self.end_headers()
        agent = path.startswith("/api/agent/")
        if agent:
            self._auth_agent()
            table = ROUTES_AGENT
        else:
            self.user = self._auth_browser(method)
            table = ROUTES_BROWSER
        allowed = False
        for m, rx, handler in table:
            mt = rx.fullmatch(path)
            if mt:
                allowed = True
                if m == method:
                    return getattr(self, handler)(**mt.groupdict())
        raise HttpError(405 if allowed else 404, "Method not supported" if allowed else "Not found")

    # ----- auth -----
    def _auth_agent(self) -> None:
        key = b""
        kf = self.server.key_file
        if kf:
            try:
                key = Path(kf).read_bytes().strip()
            except OSError:
                key = b""
        header = self.headers.get("Authorization", "")
        got = header[7:].strip().encode("utf-8", "replace") if header[:7].lower() == "bearer " else b""
        if not key or not hmac.compare_digest(got, key):
            raise HttpError(401, "An agent key is required")

    def _auth_browser(self, method: str) -> str:
        srv = self.server
        if srv.dev:
            return "owner"
        user = self.headers.get("X-User", "").strip() if srv.trust_proxy else ""
        if not user or user not in srv.users:
            raise HttpError(403, "No access")
        if method in ("POST", "PUT", "DELETE") and self.headers.get("Origin", "") != srv.origin:
            raise HttpError(403, "Wrong Origin")
        return user

    # ----- output -----
    def _send(self, status: int, body: bytes, ctype: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def send_json(self, status: int, obj: Any) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8",
                   {"Cache-Control": "no-store"})

    def _file(self, body: bytes, ctype: str) -> None:
        self._send(200, body, ctype, {"Content-Disposition": "inline", "Content-Security-Policy": FILE_CSP,
                                      "Cache-Control": "private, max-age=3600"})

    def _web(self, name: str, ctype: str, headers: dict[str, str]) -> None:
        p = self.server.web_dir / name
        try:
            body = p.read_bytes()
        except OSError:
            return self._send(503, "The web file is not installed yet\n".encode("utf-8"), "text/plain; charset=utf-8")
        if ctype.startswith("text/html"):
            body = self._pin_static(body)
        self._send(200, body, ctype, headers)

    def _pin_static(self, body: bytes) -> bytes:
        """Rewrite /static/<file> references to /static/<file>?h=<content hash> so a deploy busts caches."""
        def sub(m: "re.Match[str]") -> str:
            h = self.server.static_hash(m.group(2))
            return f"{m.group(1)}{m.group(2)}?h={h}" if h else m.group(0)
        return STATIC_REF_RE.sub(sub, body.decode("utf-8")).encode("utf-8")

    def read_body(self, limit: int) -> bytes:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise HttpError(400, "Bad Content-Length")
        if n < 0:
            raise HttpError(400, "Bad Content-Length")
        if n > limit:
            raise HttpError(413, "The request is too large")
        return self.rfile.read(n) if n else b""

    def read_json(self, limit: int = JSON_LIMIT) -> Any:
        raw = self.read_body(limit)
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise HttpError(400, "The request body is not JSON")

    def _q(self, key: str, default: str | None = None) -> str | None:
        v = self.query.get(key)
        return v[0] if v else default

    def _int(self, key: str, default: int | None) -> int | None:
        v = self._q(key)
        if v is None or v == "":
            return default
        if not v.isdigit() or len(v) > 9:
            raise HttpError(400, f"Bad parameter {key}")
        return int(v)

    # ----- agent handlers -----
    @property
    def store(self) -> Store:
        return self.server.store

    def a_publish(self) -> None:
        self.send_json(200, self.store.publish(self.read_json(AGENT_LIMIT)))

    def a_list(self) -> None:
        status = self._q("status", "open")
        if status not in ("open", "archived", "all"):
            raise HttpError(400, "status: open, archived or all")
        self.send_json(200, {"pages": self.store.list_pages(status)})

    def a_answers(self, pid: str) -> None:
        reader = self._reader()
        if self._q("claim") == "1":
            self.store.claim(pid, reader)
        self.send_json(200, self.store.agent_answers(pid, peek=self._q("peek") == "1", reader=reader))

    def _reader(self) -> str | None:
        r = (self._q("reader") or "").strip()
        return r if re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", r) else None

    def a_upload(self, pid: str, uid: str) -> None:
        raw, ctype = self.store.get_upload(pid, uid)
        self._file(raw, ctype)

    def a_wait(self, pid: str) -> None:
        since = self._int("since", 0)
        try:
            timeout = min(max(float(self._q("timeout", "25")), 0.0), 55.0)
        except ValueError:
            raise HttpError(400, "Bad parameter timeout")
        self.store.claim(pid, self._reader())
        done = self.store.wait(pid, since or 0, timeout)
        if done is None:
            self.send_response(204)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
        else:
            self.send_json(200, {"done": done})

    def a_archive(self, pid: str) -> None:
        self.send_json(200, self.store.set_status(pid, "archived"))

    def a_reopen(self, pid: str) -> None:
        self.send_json(200, self.store.set_status(pid, "open"))

    def a_delete(self, pid: str) -> None:
        self.send_json(200, self.store.delete(pid))

    # ----- browser handlers -----
    def b_inbox(self) -> None:
        self._web("inbox.html", "text/html; charset=utf-8",
                  HTML_HEADERS)

    def b_page(self, pid: str) -> None:
        if not self.store.exists(pid):
            raise HttpError(404, "Page not found")
        self._web("page.html", "text/html; charset=utf-8",
                  HTML_HEADERS)

    def b_static(self, name: str) -> None:
        if name not in STATIC_ALLOW:
            raise HttpError(404, "Not found")
        ctype = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
                 ".svg": "image/svg+xml", ".png": "image/png", ".html": "text/html; charset=utf-8",
                 ".json": "application/json; charset=utf-8", ".ico": "image/x-icon"}.get(
            os.path.splitext(name)[1].lower(), "application/octet-stream")
        pinned = self._q("h") is not None and self._q("h") == self.server.static_hash(name)
        extra = {"Cache-Control": "public, max-age=31536000, immutable" if pinned else "no-cache"}
        self._web(name, ctype, extra)

    def b_asset(self, pid: str, name: str) -> None:
        raw, ctype, h = self.store.asset(pid, name, self._int("v", None))
        etag = f'"{h}"'
        headers = {"Content-Disposition": "inline", "Content-Security-Policy": FILE_CSP,
                   "Cache-Control": "no-cache", "ETag": etag}
        inm = [t.strip() for t in (self.headers.get("If-None-Match") or "").split(",")]
        if etag in inm or "*" in inm:
            return self._send(304, b"", ctype, headers)
        self._send(200, raw, ctype, headers)

    def b_list(self) -> None:
        self.send_json(200, {"pages": self.store.list_pages("all", browser=True)})

    def b_state(self, pid: str) -> None:
        self.send_json(200, self.store.state(pid, self._int("v", None)))

    def b_answer(self, pid: str, qid: str) -> None:
        if qid != "_general" and not QID_RE.fullmatch(qid):
            raise HttpError(404, "No such question")
        self.send_json(200, self.store.put_answer(pid, qid, self.read_json()))

    def b_note_add(self, pid: str) -> None:
        self.send_json(200, self.store.add_note(pid, self.read_json()))

    def b_note_del(self, pid: str, nid: str) -> None:
        self.send_json(200, self.store.delete_note(pid, nid))

    def b_upload_add(self, pid: str) -> None:
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        raw = self.read_body(UPLOAD_LIMIT)
        name = unquote(self.headers.get("X-Name", "") or "")
        self.send_json(200, self.store.add_upload(pid, ctype, name, raw))

    def b_upload_get(self, pid: str, uid: str) -> None:
        raw, ctype = self.store.get_upload(pid, uid)
        self._file(raw, ctype)

    def b_upload_del(self, pid: str, uid: str) -> None:
        self.send_json(200, self.store.delete_upload(pid, uid))

    def b_done(self, pid: str) -> None:
        self.send_json(200, self.store.mark_done(pid))

    def b_seen(self, pid: str) -> None:
        self.send_json(200, self.store.mark_seen(pid))


class NodServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple[str, int], store: Store, *, users: set[str], origin: str, key_file: str | None,
                 trust_proxy: bool = False, dev: bool = False, web_dir: Path | None = None, log: bool = True):
        super().__init__(addr, Handler)
        self.store = store
        self.users = users
        self.origin = origin
        self.key_file = key_file
        self.trust_proxy = trust_proxy
        self.dev = dev
        self.web_dir = Path(web_dir) if web_dir else Path(__file__).resolve().parent / "web"
        self.log = log
        self._hashes: dict[str, tuple[int, int, str]] = {}
        for n in STATIC_ALLOW:
            self.static_hash(n)

    def static_hash(self, name: str) -> str:
        """Short content hash of an allowed web file; recomputed when its mtime/size changes. '' if missing."""
        if name not in STATIC_ALLOW:
            return ""
        p = self.web_dir / name
        try:
            st = p.stat()
            cached = self._hashes.get(name)
            if cached and cached[:2] == (st.st_mtime_ns, st.st_size):
                return cached[2]
            h = hashlib.sha256(p.read_bytes()).hexdigest()[:12]
        except OSError:
            return ""
        self._hashes[name] = (st.st_mtime_ns, st.st_size, h)
        return h

    def stop(self) -> None:
        self.store.stopping.set()
        self.shutdown()


def housekeeping(store: Store, retention_days: float = RETENTION_DAYS, interval: float = 3600.0) -> None:
    while not store.stopping.wait(interval):
        try:
            store.cleanup(retention_days * 86400)
        except Exception:
            traceback.print_exc(file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="nod: decision pages service")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--trust-proxy", action="store_true", help="trust X-User set by the forward-auth proxy")
    ap.add_argument("--dev", action="store_true", help="no proxy: user is fixed, Origin is not checked")
    a = ap.parse_args(argv)
    env = os.environ
    users = {u.strip() for u in env.get("NOD_USERS", "owner").split(",") if u.strip()}
    local = "http://127.0.0.1:%d" % a.port
    store = Store(Path(env.get("NOD_DATA", "data")), env.get("NOD_PUBLIC_URL", local),
                  owner=sorted(users)[0] if users else "owner")
    srv = NodServer((a.host, a.port), store, users=users, origin=env.get("NOD_ORIGIN", local),
                    key_file=env.get("NOD_KEY_FILE") or None, trust_proxy=a.trust_proxy, dev=a.dev)
    threading.Thread(target=housekeeping, args=(store,), daemon=True).start()

    def on_signal(signum: int, frame: Any) -> None:
        threading.Thread(target=srv.stop, daemon=True).start()

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    sys.stderr.write(f"nod listening on {a.host}:{srv.server_address[1]} data={store.root}\n")
    try:
        srv.serve_forever(poll_interval=0.2)
    finally:
        store.stopping.set()
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
