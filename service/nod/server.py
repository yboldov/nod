#!/usr/bin/env python3
"""nod: a small self-hosted service for decision pages (see docs/plans/nod.md).

Stores pages an AI agent publishes, the owner's answers, notes and screenshots. Agents use /api/agent/*
with a bearer key; the browser UI sits behind a forward-auth proxy that sets X-User.

Standard library only. Env: NOD_DATA, NOD_USERS (default "owner"), NOD_ORIGIN, NOD_KEY_FILE, NOD_PUBLIC_URL,
NOD_LIMITED_KEYS ("helper=/secrets/helper-key,…": agents that see and change only the pages they published).
Run: python3 server.py --host 0.0.0.0 --port 8791 [--trust-proxy] [--dev]
"""
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import hmac
import json
import io
import zipfile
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
THREAD_MAX = 40  # messages in one mini-thread
CHAT_ID = "0" * 12  # the page chat answers to this reserved note id, so an older nod.py can reply to it too
CHAT_MAX = 500  # messages in the chat of one page
CHAT_CONTEXT = 20  # how many last messages a waiting session gets with a new one
CHAT_IMAGES = 5  # pictures in one chat message
NO_CHAT = "This page is in the classic editor and has no chat: publish without --chat and send the link"
MSG_MAX = 5000
LISTEN_TTL = 90.0  # a session that waits on a page polls at least every ~50 s
SEGMENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
MAX_ASSET_SEGMENTS = 4
LABELS = (None, "remove", "unclear", "good")
QTYPES = ("choice", "multi", "number", "triage", "text", "layout")
RATINGS = ("up", "down")
VERDICTS = ("take", "later", "no")
AGENT_LIMIT = 40 * 1024 * 1024
UPLOAD_LIMIT = 6 * 1024 * 1024
JSON_LIMIT = 1024 * 1024
RETENTION_DAYS = 365
MEDIA_TYPES = {".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".m4a": "audio/mp4", ".wav": "audio/wav",
               ".mp4": "video/mp4", ".webm": "video/webm"}
ASSET_TYPES = {**MEDIA_TYPES, ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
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



def _num(x: Any) -> bool:
    """A finite int or float, not a bool."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) != float("inf")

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


def sniff_media(b: bytes) -> str | None:
    """Audio and video by their first bytes (MP3 with or without an ID3 tag, Ogg, WAV, MP4/M4A, WebM)."""
    if b.startswith(b"ID3") or (len(b) > 1 and b[0] == 0xFF and b[1] & 0xE0 == 0xE0):
        return "audio/mpeg"
    if b.startswith(b"OggS"):
        return "audio/ogg"
    if b[:4] == b"RIFF" and b[8:12] == b"WAVE":
        return "audio/wav"
    if b[4:8] == b"ftyp":
        return "audio/mp4" if b[8:11] == b"M4A" else "video/mp4"
    if b.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    return None


def media_matches(raw: bytes, ctype: str) -> bool:
    found = sniff_media(raw)
    if ctype in ("audio/mp4", "video/mp4"):  # one container: the extension decides how the page plays it
        return found in ("audio/mp4", "video/mp4")
    return found == ctype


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


MATERIAL_IMPACT = {"cost", "security", "privacy", "loss", "tokens", "architecture", "reliability", "lock_in", "risk"}


def needs_review(q):
    return q.get("risk", "routine") != "routine" or any(
        MATERIAL_IMPACT.intersection(o.get("impact", {})) for o in q.get("options", []))


def validate_extras(q, bad):
    def short(value, limit=500):
        return isinstance(value, str) and 0 < len(value.strip()) and len(value) <= limit

    def fields(data, keys):
        return isinstance(data, dict) and data and all(k in keys and short(v) for k, v in data.items())

    if "explanations" in q and not fields(q["explanations"], {"beginner", "builder", "expert"}):
        bad("Invalid explanation levels")
    if "duplicate_of" in q and not short(q["duplicate_of"], 100):
        bad("Invalid duplicate reference")
    if "compare_agent_time" in q and not isinstance(q["compare_agent_time"], bool):
        bad("compare_agent_time must be boolean")
    if "always_ask" in q and not isinstance(q["always_ask"], bool):
        bad("always_ask must be boolean")
    for option in q.get("options", []):
        if "impact" in option and not fields(option["impact"], MATERIAL_IMPACT | {"time", "agent_time", "users", "maintenance"}):
            bad("Invalid impact fields")
        if "prototype" not in option:
            continue
        screens = option["prototype"]
        if not isinstance(screens, list) or not 1 <= len(screens) <= 12:
            bad("A prototype needs 1 to 12 screens")
        for screen in screens:
            if (not isinstance(screen, dict) or set(screen) - {"title", "body", "actions"}
                    or not short(screen.get("title"), 100) or not short(screen.get("body", "-"))
                    or not isinstance(screen.get("actions", []), list) or len(screen.get("actions", [])) > 12):
                bad("Invalid prototype screen")
            for action in screen.get("actions", []):
                if (not isinstance(action, dict) or set(action) != {"label", "to"}
                        or not short(action["label"], 80) or type(action["to"]) is not int
                        or not 0 <= action["to"] < len(screens)):
                    bad("Prototype buttons must point to a screen in this option")


def references_changed_asset(node, changed):
    if isinstance(node, dict):
        return any((key in {"image", "src", "audio", "video"} and isinstance(value, str) and value in changed)
                   or references_changed_asset(value, changed) for key, value in node.items())
    if isinstance(node, list):
        return any(references_changed_asset(item, changed) for item in node)
    return False


def decision_key(q, data):
    # Question identity and page context both matter, even with identical labels.
    content = [{k: v for k, v in data.items() if k not in ("questions", "skipped")}, q]
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def memorable(q):
    options = q.get("options", [])
    return (q.get("risk") == "routine" and not needs_review(q) and q.get("type", "choice") == "choice"
            and 0 < len(q["title"]) <= 400 and len(options) >= 2
            and len({o["label"] for o in options}) == len(options)
            and all(o["label"].strip() and "input" not in o for o in options))


def repeatable(q):
    return (memorable(q) and not any(q.get(k) for k in ("images", "media", "again", "always_ask"))
            and all(o.get("reversible") is True and not any(o.get(k) for k in ("image", "audio", "video"))
                    for o in q["options"]))


def batch_safe(q: dict) -> bool:
    return not needs_review(q) and all(
        o.get("reversible", True) and "input" not in o
        for o in q.get("options", []) if o.get("recommended"))


class Store:
    def __init__(self, root: Path, public_url: str, owner: str = "owner"):
        self.root = Path(root)
        self.public_url = public_url.rstrip("/")
        self.owner = owner
        self.stopping = threading.Event()
        self._pages: dict[str, Page] = {}
        self._glock = threading.Lock()
        self.settings_lock = threading.Lock()
        self.pilot = False  # embedded legacy users opt in, server.py enables the new editor
        (self.root / "pages").mkdir(parents=True, exist_ok=True)

    def enabled(self):
        return self.pilot and read_json(self.root / "editor.json", {}).get("enabled", True)

    def modern(self, pid):
        return bool(self._meta(pid).get("decisions"))

    def preferences(self, project: str, values: Any = None) -> dict:
        if not isinstance(project, str) or len(project) > 250:
            raise HttpError(400, "Invalid project")
        with self.settings_lock:
            path = self.root / "preferences.json"
            all_prefs = read_json(path, {})
            default = {"mode": "balanced", "preferences": "", "theme": "auto", "level": "beginner"}
            prefs = {**default, **all_prefs.get("", {}), **all_prefs.get(project.strip(), {})}
            if values is not None:
                if not isinstance(values, dict):
                    raise HttpError(400, "Expected settings")
                prefs.update({k: values[k] for k in default if k in values})
                if (prefs["mode"] not in ("autonomous", "balanced", "detailed")
                        or prefs["level"] not in ("beginner", "builder", "expert")
                        or prefs["theme"] not in ("light", "dark", "auto")
                        or not isinstance(prefs["preferences"], str) or len(prefs["preferences"]) > 3000):
                    raise HttpError(400, "Invalid preferences")
                all_prefs[project.strip()] = dict(prefs)
                if project.strip():
                    all_prefs[project.strip()].pop("theme", None)
                write_json(path, all_prefs)
            return prefs

    def memory(self, change=None):
        """Browser-only management. Agents receive just the approved text for their project."""
        with self.settings_lock:
            path = self.root / "memory.json"
            rows = read_json(path, [])
            if change is None:
                return rows
            if not isinstance(change, dict):
                raise HttpError(400, "Invalid memory change")
            row = next((r for r in rows if r["id"] == change.get("id")), None)
            if not row or row["revision"] != change.get("revision"):
                raise HttpError(409, "Memory changed on another device. Reopen settings.")
            action = change.get("action")
            if action == "delete":
                rows.remove(row)
            elif action in ("approve", "pause", "edit"):
                if action == "edit":
                    text = change.get("text")
                    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1000:
                        raise HttpError(400, "Enter a preference of up to 1000 characters")
                    row["text"] = text.strip()
                    row["match"] = False
                elif action == "approve":
                    for old in rows:
                        if old["project"] == row["project"] and old["key"] == row["key"] and old["status"] == "active":
                            old["status"] = "paused"
                            old["revision"] += 1
                    row["status"] = "active"
                elif row["status"] == "active":
                    row["status"] = "paused"
                else:
                    raise HttpError(400, "Only active preferences can be paused")
                row["revision"] += 1
            else:
                raise HttpError(400, "Invalid action")
            write_json(path, rows)
            return rows

    def suggest(self, pid, meta, data, answers):
        project = meta.get("project")
        if not project or meta.get("demo") or len(project) > 250:
            return
        with self.settings_lock:
            path = self.root / "memory.json"
            rows = read_json(path, [])
            for q in data["questions"]:
                a = answers.get(q["id"], {})
                if not memorable(q) or any(a.get(k) for k in ("via", "custom", "images", "inputs", "note")):
                    continue
                choice = a.get("choice")
                if not any(o["label"] == choice and o.get("reversible") is True for o in q["options"]):
                    continue
                key = decision_key(q, data)
                same = [r for r in rows if r["project"] == project and r["key"] == key]
                if any(r["choice"] == choice for r in same) or len(rows) >= 500:
                    continue
                rows.insert(0, dict(id=secrets.token_hex(16), revision=1, key=key, project=project,
                                    page=pid, status="pending", choice=choice, at=now_iso(),
                                    text=q["title"] + " → " + choice, match=repeatable(q)))
            if rows:
                write_json(path, rows)

    def screen(self, data):
        """Screen new pages only. Results are guidance, never fabricated submissions."""
        project = page_project(data)
        if not project or self.preferences(project)["mode"] == "detailed":
            return []
        known = {r["key"]: r for r in self.memory() if r["project"] == project
                 and r["status"] == "active" and r["match"]}
        seen, kept, omitted, skipped = {}, [], [], []
        for q in data["questions"]:
            if not repeatable(q):
                kept.append(q)
                continue
            key = decision_key(q, data)
            original = q.get("duplicate_of")
            if key in known:
                omitted.append(dict(id=q["id"], preference=known[key]["text"]))
            elif original in seen and seen[original] == {**{k:v for k,v in q.items() if k != "duplicate_of"}, "id": original}:
                omitted.append(dict(id=q["id"], duplicate_of=original))
            else:
                kept.append(q)
                seen[q["id"]] = q
                continue
            skipped.append(q)
        if skipped:
            data["skipped"] = skipped
        data["questions"] = kept
        return omitted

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
        last = next((e for e in reversed(done) if not e.get("again") and e["version"] == meta["version"]), None)
        current = bool(last and last.get("sequence", 0) == meta.get("sequence", 0))
        delivery = "draft" if not current else "received" if meta.get("done_read", 0) >= last.get("ordinal", len(done)) else "sent"
        return {"decisions": bool(meta.get("decisions")), "delivery": delivery, "listening": self._listening(meta), "demo": meta.get("demo", False),
                "id": pid, "url": self.url(pid), "title": meta["title"], "project": meta.get("project", ""),
                "status": meta["status"], "version": meta["version"], "answered": answered, "total": total,
                "updated": meta["updated"], "done_at": last["at"] if current else None,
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
            if qid in ("__proto__", "constructor", "prototype", "toString", "valueOf", "hasOwnProperty"):
                bad("Question id is not allowed")
            if q.get("risk", "routine") not in ("routine", "cost", "access", "privacy", "destructive"):
                bad("Unknown risk type")
            validate_extras(q, bad)
            for o in opts:
                if any(not isinstance(o.get(k, ""), str) for k in ("why","tradeoff")) or not isinstance(o.get("reversible",True),bool):
                    bad("Check the impact description")
                img = o.get("image")
                if img and (not isinstance(img, str) or img not in assets
                            or not (asset_type(img) or "").startswith("image/")):
                    bad(f"Option image not found among images: {img}")
                if "input" in o and (not isinstance(o["input"], str) or len(o["input"]) > 200):
                    bad(f"Bad field input in an option of question {qid} (a hint string is required)")
                for kind in ("audio", "video"):
                    src = o.get(kind)
                    if src is not None and (not isinstance(src, str) or src not in assets
                                            or not (asset_type(src) or "").startswith(kind + "/")
                                            and not (kind == "audio" and asset_type(src) == "video/mp4")):
                        bad(f"Option {kind} file not found among the page files or of the wrong type: {src}")
            self._validate_type(q, qid, opts, assets, bad)
            holders = [q] + [s for s in data.get("sections", []) if isinstance(s, dict)]
            for h in holders:
                for im in h.get("images", []) or []:
                    src = im.get("src") if isinstance(im, dict) else None
                    if not isinstance(src, str) or src not in assets or not (asset_type(src) or "").startswith("image/"):
                        bad(f"Image not found among images: {src}")
        for key in ("sections",):
            if key in data and not isinstance(data[key], list):
                bad(f"{key} must be a list")

    def _validate_type(self, q: dict, qid: str, opts: list, assets: set[str], bad: Any) -> None:
        """Checks of the question formats: choice (default), multi, number, triage, text, layout."""
        qtype = q.get("type", "choice")
        if qtype not in QTYPES:
            bad(f"Unknown type of question {qid}: {qtype!r} (allowed: {', '.join(QTYPES)})")
        for flag in ("rate", "again"):
            if flag in q and not isinstance(q[flag], bool):
                bad(f"Field {flag} of question {qid}: true or false")
            if q.get(flag) and (qtype not in ("choice", "multi") or not opts):
                bad(f"{flag} works only on a question with options (choice or multi): {qid}")
        media = q.get("media", [])
        if not isinstance(media, list) or len(media) > 10:
            bad(f"Bad media list in question {qid}")
        for m in media:
            src = m.get("src") if isinstance(m, dict) else None
            if not isinstance(src, str) or src not in assets or not (asset_type(src) or "").startswith(("audio/", "video/")):
                bad(f"Audio or video not found among the page files: {src}")
        if qtype == "text":
            if not isinstance(q.get("draft"), str) or not q["draft"].strip() or len(q["draft"]) > 20000:
                bad(f"Question {qid} (text edit) needs draft: a text of up to 20,000 characters")
        if qtype == "layout":
            lay = q.get("layout")
            if not isinstance(lay, dict) or not isinstance(lay.get("image"), str) or lay["image"] not in assets \
                    or not (asset_type(lay["image"]) or "").startswith("image/"):
                bad(f"Question {qid} needs layout: {{image, items}}, with the image among the page files")
            items = lay.get("items")
            if not isinstance(items, list) or not items or len(items) > 20:
                bad(f"Question {qid} needs a list layout.items (1-20 items)")
            ids: set[str] = set()
            for it in items:
                if not isinstance(it, dict) or not isinstance(it.get("id"), str) or not QID_RE.fullmatch(it["id"]) \
                        or it["id"] in ids or not isinstance(it.get("label"), str) or not it["label"].strip() \
                        or len(it["label"]) > 60 or not all(_num(it.get(k)) and 0 <= it[k] <= 1 for k in ("x", "y")):
                    bad(f"Layout item of question {qid}: a unique id, label up to 60 characters, x and y from 0 to 1")
                ids.add(it["id"])
        if qtype == "multi":
            if not opts:
                bad(f"Question {qid} with checkboxes has no options")
            lo, hi = q.get("min"), q.get("max")
            for k, v in (("min", lo), ("max", hi)):
                if v is not None and (not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= len(opts)):
                    bad(f"Bad field {k} in question {qid}")
            if isinstance(lo, int) and isinstance(hi, int) and lo > hi:
                bad(f"min is greater than max in question {qid}")
        if qtype == "number":
            spec = q.get("number")
            if not isinstance(spec, dict) or not _num(spec.get("min")) or not _num(spec.get("max")) \
                    or spec["min"] >= spec["max"]:
                bad(f"Question {qid} needs number: {{min, max}}, min less than max")
            step = spec.get("step", 1)
            if not _num(step) or step <= 0:
                bad(f"Bad step in question {qid}")
            unit = spec.get("unit", "")
            if not (isinstance(unit, str) and len(unit) <= 40) and not (
                    isinstance(unit, list) and len(unit) == 2 and all(isinstance(u, str) and len(u) <= 40 for u in unit)):
                bad(f"Bad unit in question {qid}")
            for key in ("presets", "previews"):
                items = spec.get(key, [])
                if not isinstance(items, list) or len(items) > 20:
                    bad(f"Bad list {key} in question {qid}")
                for it in items:
                    if not isinstance(it, dict) or not _num(it.get("value")) \
                            or not spec["min"] <= it["value"] <= spec["max"]:
                        bad(f"A value in {key} of question {qid} is outside min-max")
                    if key == "previews" and (not isinstance(it.get("image"), str) or it["image"] not in assets):
                        bad(f"Preview image not found among images: {it.get('image')}")
                    if "label" in it and (not isinstance(it["label"], str) or len(it["label"]) > 100):
                        bad(f"Bad label in {key} of question {qid}")
        if qtype == "triage":
            items = q.get("items")
            if not isinstance(items, list) or not items or len(items) > 40:
                bad(f"Question {qid} needs a list items (1-40 items)")
            ids: set[str] = set()
            for it in items:
                if not isinstance(it, dict) or not isinstance(it.get("id"), str) or not QID_RE.fullmatch(it["id"]) \
                        or it["id"] in ids:
                    bad(f"An item of question {qid} needs a unique id of Latin letters, digits, - and _")
                ids.add(it["id"])
                if not isinstance(it.get("label"), str) or not it["label"].strip():
                    bad(f"Item {it['id']} of question {qid} has no label")
                if it.get("recommended") not in (None,) + VERDICTS:
                    bad(f"recommended of item {it['id']} of question {qid}: take, later or no")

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
            elif ctype.startswith(("audio/", "video/")):
                if not media_matches(raw, ctype):
                    raise HttpError(400, f"The content of {name} does not match its format")
            elif sniff_image(raw) != ctype:
                raise HttpError(400, f"The content of {name} does not match its format")
            out[name] = raw
        return out

    # ----- agent operations -----
    def publish(self, body: Any, agent: str | None = None) -> dict:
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
        change = body.get("chat")
        if change is not None and (not isinstance(change, str) or not change.strip() or len(change) > MSG_MAX):
            raise HttpError(400, "Bad chat field")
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
                if agent and body.get("id") is not None and (created or meta.get("agent") != agent):
                    if created:
                        with self._glock:
                            self._pages.pop(pid, None)
                    raise HttpError(404, "Page not found")
                if change and not created and not meta.get("decisions"):
                    raise HttpError(409, NO_CHAT)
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
                    meta["decisions"] = self.enabled()
                    if agent:
                        meta["agent"] = agent
                elif meta.get("decisions"):
                    previous = self._data(pid, meta["version"])
                    old = {q["id"]: q for q in previous["questions"]}
                    old_manifest = self._manifest(pid, meta["version"])
                    changed_assets = {k for k in new_assets if old_manifest.get(k) != manifest[k]}
                    answers = read_json(d / "answers.json", {})
                    write_json(d / "versions" / f"{meta['version']}.answers.json", answers)
                    keep = {"_general"}
                    for q in data["questions"]:
                        if old.get(q["id"]) == q and not references_changed_asset(q, changed_assets):
                            keep.add(q["id"])
                    meta["recheck"] = sorted(set(answers) - keep)
                    retained = {k: a for k, a in answers.items() if k in keep}
                if body.get("_screened"):
                    meta["screened"] = body["_screened"]
                else:
                    meta.pop("screened", None)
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
                if not created and meta.get("decisions"):
                    write_json(d / "answers.json", retained)
                    meta["rev"] = meta.get("rev", 0) + 1  # an open page learns about the new version at once
                    if change:
                        ids = [q["id"] for q in data["questions"]
                               if old.get(q["id"]) != q or references_changed_asset(q, changed_assets)]
                        chat = read_json(d / "chat.json", [])
                        chat.append({"id": secrets.token_hex(4), "who": "claude", "text": change.strip(), "at": now,
                                     "change": {"version": meta["version"], "questions": ids}})
                        write_json(d / "chat.json", chat)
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

    def claim(self, pid: str, reader: str | None, listen: bool = False) -> None:
        """The session that waits on a page becomes its reader (the last one to wait wins).
        A `wait` that understands mini-threads (`listen`) also marks the page as listened to (`listen_at`):
        without it the mini-threads show "not answering"."""
        page = self.page(pid)
        with page.cond:
            meta = self._meta(pid)
            now = time.time()
            dirty = False
            if listen and now - meta.get("listen_at", 0) > 10:
                meta["listen_at"] = now
                dirty = True
            if reader and (meta.get("reader") != reader or now - meta.get("reader_at", 0) > 60):
                meta["reader"], meta["reader_at"] = reader, now
                dirty = True
            if dirty:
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
            if not peek and not foreign:
                self._claim_asks(pid, meta)
            if meta.get("decisions"):
                latest = next((e for e in reversed(done) if e["version"] == meta["version"] and not e.get("again")), None)
                submitted = read_json(d / "submitted.json", {})
                visible = submitted.get("answers", {}) if latest and submitted.get("version") == meta["version"] else {}
                if done and done[-1].get("again") and done[-1]["version"] == meta["version"]:
                    qid = done[-1]["again"]
                    visible = {qid: done[-1].get("feedback", {})}
                    latest = None
                answered = latest["answered"] if latest else 0
                return {"submitted": bool(latest), "done_read": meta.get("done_read", 0), "asks": meta.get("asks", 0), "asks_read": meta.get("asks_read", 0),
                        "id": pid, "url": self.url(pid), "title": meta["title"], "status": meta["status"],
                        "version": meta["version"], "total": total, "answered": answered,
                        "questions": [self._q_summary(q) for q in self._data(pid, meta["version"]).get("questions", [])],
                        "answers": visible, "notes": read_json(d / "notes.json", []), "chat": read_json(d / "chat.json", []),
                        "done": done}
            return {"done_read": meta.get("done_read", 0), "asks": meta.get("asks", 0), "asks_read": meta.get("asks_read", 0),
                    "id": pid, "url": self.url(pid), "title": meta["title"], "status": meta["status"],
                    "version": meta["version"], "total": total, "answered": answered,
                    "questions": [self._q_summary(q) for q in self._data(pid, meta["version"]).get("questions", [])],
                    "answers": read_json(d / "answers.json", {}), "notes": read_json(d / "notes.json", []),
                    "done": done}

    @staticmethod
    def _q_summary(q: dict) -> dict:
        """What the agent needs to read an answer without its data.json: id, title, format, item names."""
        out = {"id": q.get("id"), "title": q.get("title")}
        if q.get("type", "choice") != "choice":
            out["type"] = q["type"]
        if q.get("type") == "number" and isinstance(q.get("number"), dict) and q["number"].get("unit"):
            out["unit"] = q["number"]["unit"]
        if q.get("type") == "triage":
            out["items"] = [{"id": it.get("id"), "label": it.get("label")} for it in q.get("items", [])
                            if isinstance(it, dict)]
        if q.get("type") == "text":
            out["draft"] = q.get("draft")
        if q.get("type") == "layout" and isinstance(q.get("layout"), dict):
            out["items"] = [{k: it.get(k) for k in ("id", "label", "x", "y")} for it in q["layout"].get("items", [])
                            if isinstance(it, dict)]
        return out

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
            with self.settings_lock:
                path = self.root / "memory.json"
                rows = read_json(path, [])
                kept = [r for r in rows if r["page"] != pid or r["status"] != "pending"]
                if len(kept) != len(rows):
                    write_json(path, kept)
            shutil.rmtree(self.pdir(pid), ignore_errors=True)
            page.deleted = True
            page.cond.notify_all()
            with self._glock:  # unregister while still holding the page lock (see publish)
                if self._pages.get(pid) is page:
                    del self._pages[pid]
        return {"ok": True}

    def _pending_asks(self, pid: str, meta: dict, after: int) -> list[dict]:
        """Questions of the mini-threads with sequence number > after, each with its whole thread."""
        out = []
        for note in read_json(self.pdir(pid) / "notes.json", []):
            thread = note.get("thread") or []
            for m in thread:
                if isinstance(m, dict) and isinstance(m.get("ask"), int) and m["ask"] > after:
                    out.append({"seq": m["ask"], "note_id": note.get("id"), "target": note.get("target"),
                                "label": note.get("label"), "text": note.get("text", ""), "thread": thread})
        chat = read_json(self.pdir(pid) / "chat.json", [])
        new = [m for m in chat if m.get("ask", 0) > after]
        if new:  # one entry for all new messages of the page chat; `first` marks where they begin
            at = min(chat.index(new[0]), max(0, len(chat) - CHAT_CONTEXT))
            out.append({"seq": new[-1]["ask"], "first": new[0]["ask"], "note_id": CHAT_ID, "chat": True,
                        "target": new[-1].get("target"), "label": None, "text": "", "thread": chat[at:]})
        out.sort(key=lambda a: a["seq"])
        return out

    def _claim_asks(self, pid: str, meta: dict, reader: str | None = None) -> None:
        """The session has read the questions: remember how far (`asks_read`) and when (`claimed_at` of the message)."""
        total = meta.get("asks", 0)
        if meta.get("asks_read", 0) >= total:
            return
        d = self.pdir(pid)
        notes = read_json(d / "notes.json", [])
        stamp = now_iso()
        for note in notes:
            for m in note.get("thread") or []:
                if isinstance(m.get("ask"), int) and m["ask"] > meta.get("asks_read", 0) and not m.get("claimed_at"):
                    m["claimed_at"] = stamp
        write_json(d / "notes.json", notes)
        chat = read_json(d / "chat.json", [])
        new = [m for m in chat if m.get("ask", 0) > meta.get("asks_read", 0)]
        for m in new:
            m.setdefault("claimed_at", stamp)
        if new:
            write_json(d / "chat.json", chat)
        meta["asks_read"] = total
        meta["rev"] = meta.get("rev", 0) + 1
        self._save_meta(pid, meta)
        self.page(pid).cond.notify_all()

    def wait(self, pid: str, since: int, timeout: float, asks: int | None = None, reader: str | None = None) -> dict | None:
        """Long poll: {"done": [...]} once a "Done" newer than `since` exists, {"asks": [...]} once a mini-thread
        question newer than `asks` exists (only when the caller passes `asks`), None on timeout."""
        page = self.page(pid)
        end = time.monotonic() + timeout
        with page.cond:
            while True:
                if page.deleted or not (self.pdir(pid) / "meta.json").is_file():
                    raise HttpError(404, "Page not found")
                out: dict[str, Any] = {}
                done = read_json(self.pdir(pid) / "done.json", [])
                if len(done) > since:
                    out["done"] = done
                if asks is not None:
                    meta = self._meta(pid)
                    foreign = bool(reader and meta.get("reader") and reader != meta["reader"]
                                   and time.time() - meta.get("reader_at", 0) < self.READER_TTL)
                    if meta.get("asks", 0) > asks and not foreign:  # only the page's reader answers
                        found = self._pending_asks(pid, meta, asks)
                        self._claim_asks(pid, meta)  # also when the notes were deleted: the cursor must advance
                        if found:
                            out["asks"] = found
                if out:
                    return out
                left = end - time.monotonic()
                if left <= 0 or self.stopping.is_set():
                    return None
                page.cond.wait(min(left, 0.5))

    def events(self, pid: str, since: int, timeout: float) -> dict:
        """Browser long poll: returns as soon as the page's thread revision differs from `since`, or after timeout."""
        page = self.page(pid)
        end = time.monotonic() + timeout
        with page.cond:
            while True:
                if page.deleted or not (self.pdir(pid) / "meta.json").is_file():
                    raise HttpError(404, "Page not found")
                meta = self._meta(pid)
                rev = meta.get("rev", 0)
                left = end - time.monotonic()
                if rev != since or left <= 0 or self.stopping.is_set():
                    out: dict[str, Any] = {"rev": rev, "listening": self._listening(meta),
                                           "version": meta["version"]}
                    if rev != since:
                        out["notes"] = read_json(self.pdir(pid) / "notes.json", [])
                        out["chat"] = read_json(self.pdir(pid) / "chat.json", [])
                    return out
                page.cond.wait(min(left, 0.5))

    @staticmethod
    def _listening(meta: dict) -> bool:
        return time.time() - meta.get("listen_at", 0) < LISTEN_TTL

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
            listening = self._listening(meta)
            meta = {k: v for k, v in meta.items() if k not in ("reader", "reader_at", "listen_at")}
            meta["listening"] = listening
            if meta.get("decisions"):
                source = d / "answers.json" if n == meta["version"] else d / "versions" / f"{n}.answers.json"
                project = meta.get("project", "")
                level = self.preferences(project if len(project) <= 250 else "")["level"]
                return {"level": level, "meta": meta, "data": data, "prev": prev, "answers": read_json(source, {}),
                        "notes": read_json(d / "notes.json", []), "done": read_json(d / "done.json", []),
                        "chat": read_json(d / "chat.json", []),
                        "readonly": meta["status"] == "archived" or n != meta["version"]}
            return {"meta": meta, "data": data, "prev": prev, "answers": read_json(d / "answers.json", {}),
                    "notes": read_json(d / "notes.json", []), "done": read_json(d / "done.json", []),
                    "readonly": meta["status"] == "archived" or n != meta["version"]}

    def put_answer(self, pid: str, qid: str, body: Any) -> dict:
        if not isinstance(body, dict):
            raise HttpError(400, "The request body must be an object")
        page = self.page(pid)
        with page.cond:
            if self.modern(pid):
                return self._pilot_put_answer(page, pid, qid, body)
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
                ans = {"choice": choice, **self._structured(body, cur), **ans}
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

    def _pilot_put_answer(self, page: Page, pid: str, qid: str, body: Any) -> dict:
        """Caller holds the page lock and has checked the editor version."""
        meta = self._meta(pid)
        self._writable(meta)
        if body.get("version", meta["version"]) != meta["version"]:
            raise HttpError(409, "Page updated")
        if qid != "_general" and qid not in self._qids(self._data(pid, meta["version"])):
            raise HttpError(404, "No such question")
        d = self.pdir(pid)
        answers = read_json(d / "answers.json", {})
        cur = answers.get(qid, {})
        if body.get("revision", cur.get("revision", 0)) != cur.get("revision", 0):
            raise HttpError(409, "This answer changed on another device. Review both versions.")
        question = next((q for q in self._data(pid, meta["version"])["questions"] if q["id"] == qid), {})
        if body.get("via") == "accept-all" and not batch_safe(question):
            raise HttpError(400, "This decision requires an individual answer")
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
            if body.get("custom") is True:
                if not note.strip():
                    raise HttpError(400, "A custom answer needs text")
                ans.update({"custom": True, "choice": ""})
            else:
                ans = {"choice": choice, **self._structured(body, cur), **ans}
            if "via" in body:
                if body["via"] not in (None, "accept-all"):
                    raise HttpError(400, "Bad field via")
                if body["via"]:
                    ans["via"] = body["via"]
            elif "choice" not in body and cur.get("via"):
                ans["via"] = cur["via"]
        ans["revision"] = cur.get("revision", 0) + 1
        meta["sequence"] = meta.get("sequence", 0) + 1
        answers[qid] = ans
        write_json(d / "answers.json", answers)
        self._touch(pid, meta)
        return ans

    @staticmethod
    def _structured(body: dict, cur: dict) -> dict:
        """Fields of the new formats, kept from the stored answer when the body leaves them out.
        `choice` stays the readable summary; these carry the exact answer."""
        out: dict[str, Any] = {}
        choices = body.get("choices", cur.get("choices"))
        if choices is not None:
            if not isinstance(choices, list) or len(choices) > 50 or not all(
                    isinstance(c, str) and len(c) <= 500 for c in choices):
                raise HttpError(400, "Bad field choices")
            out["choices"] = choices
        value = body.get("value", cur.get("value"))
        if value is not None:
            if not _num(value):
                raise HttpError(400, "Bad field value")
            out["value"] = value
        inputs = body.get("inputs", cur.get("inputs"))
        if inputs is not None:
            if not isinstance(inputs, dict) or len(inputs) > 50 or not all(
                    isinstance(k, str) and len(k) <= 500 and isinstance(v, str) and len(v) <= 2000
                    for k, v in inputs.items()):
                raise HttpError(400, "Bad field inputs")
            out["inputs"] = inputs
        ratings = body.get("ratings", cur.get("ratings"))
        if ratings is not None:
            if not isinstance(ratings, dict) or len(ratings) > 50 or not all(
                    isinstance(k, str) and len(k) <= 500 and v in RATINGS for k, v in ratings.items()):
                raise HttpError(400, "Bad field ratings")
            out["ratings"] = ratings
        text = body.get("text", cur.get("text"))
        if text is not None:
            if not isinstance(text, str) or len(text) > 40000:
                raise HttpError(400, "Bad field text")
            out["text"] = text
        positions = body.get("positions", cur.get("positions"))
        if positions is not None:
            if not isinstance(positions, dict) or len(positions) > 20 or not all(
                    isinstance(k, str) and QID_RE.fullmatch(k) and isinstance(v, dict)
                    and all(_num(v.get(c)) and 0 <= v[c] <= 1 for c in ("x", "y")) for k, v in positions.items()):
                raise HttpError(400, "Bad field positions")
            out["positions"] = {k: {"x": v["x"], "y": v["y"]} for k, v in positions.items()}
        items = body.get("items", cur.get("items"))
        if items is not None:
            if not isinstance(items, dict) or len(items) > 40 or not all(
                    isinstance(k, str) and QID_RE.fullmatch(k) and isinstance(v, dict)
                    and v.get("verdict") in (None,) + VERDICTS
                    and isinstance(v.get("note", ""), str) and len(v.get("note", "")) <= 2000
                    for k, v in items.items()):
                raise HttpError(400, "Bad field items")
            out["items"] = {k: {"verdict": v.get("verdict"), "note": v.get("note", "")} for k, v in items.items()}
        return out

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
        if label is None and not text.strip() and not target.get("drawing"):
            raise HttpError(400, "Empty note")
        ask = body.get("ask", False)
        if ask is not False and ask is not True:
            raise HttpError(400, "Bad field ask")
        if ask and not text.strip():
            raise HttpError(400, "Empty question")
        page = self.page(pid)
        with page.cond:
            meta = self._meta(pid)
            self._writable(meta)
            d = self.pdir(pid)
            notes = read_json(d / "notes.json", [])
            drawing = target.get("drawing")
            if drawing:
                self._own_drawing(d, drawing)
            note = {"id": secrets.token_hex(6), "target": target, "label": label, "text": text, "at": now_iso()}
            if ask:  # the note text is the first message of its mini-thread (`first`: shown once, as the note text)
                meta["asks"] = meta.get("asks", 0) + 1
                note["thread"] = [{"id": secrets.token_hex(4), "who": "user", "text": text, "at": note["at"],
                                   "ask": meta["asks"], "first": True}]
            notes.append(note)
            write_json(d / "notes.json", notes)
            meta["rev"] = meta.get("rev", 0) + 1
            self._touch(pid, meta)
            page.cond.notify_all()
            return note

    @staticmethod
    def _drawings(d: Path) -> set[str]:
        """Uploads that belong to notes and chat messages."""
        chat = read_json(d / "chat.json", [])
        targets = [n.get("target") or {} for n in read_json(d / "notes.json", []) + chat]
        return {t["drawing"] for t in targets if t.get("drawing")} | {u for m in chat for u in m.get("images") or []}

    def _own_drawing(self, d: Path, drawing: str) -> None:
        """A note or a chat message owns its drawing: the upload exists and nothing else uses it."""
        if not (d / "uploads" / drawing).is_file():
            raise HttpError(400, "Drawing not found")
        if drawing in self._drawings(d) or any(
                drawing in a.get("images", []) for a in read_json(d / "answers.json", {}).values()):
            raise HttpError(400, "Upload a separate copy for the note")

    def add_chat(self, pid: str, body: Any, who: str) -> dict:
        """A message in the page chat. Every message of the user is a question to the waiting session;
        `target` (optional) is the place on the page it is about, `images` (optional) are ids of his uploads:
        with a picture the text may be empty."""
        if not isinstance(body, dict):
            raise HttpError(400, "The request body must be an object")
        user = who == "user"
        images = body.get("images", []) if user else []
        if not isinstance(images, list) or len(images) > CHAT_IMAGES or not all(
                isinstance(u, str) and UID_RE.fullmatch(u) for u in images) or len(set(images)) != len(images):
            raise HttpError(400, "Bad images field (up to %d ids of uploaded files)" % CHAT_IMAGES)
        text = body.get("text", "" if images else None)
        if not isinstance(text, str) or not (text.strip() or images) or len(text) > MSG_MAX:
            raise HttpError(400, "Bad message text")
        target = self._clean_target(body["target"]) if user and body.get("target") is not None else None
        label = body.get("label") if user else None
        if label not in LABELS:
            raise HttpError(400, "Bad label")
        page = self.page(pid)
        with page.cond:
            meta = self._meta(pid)
            self._writable(meta)
            if not meta.get("decisions"):
                raise HttpError(409, NO_CHAT)
            d = self.pdir(pid)
            chat = read_json(d / "chat.json", [])
            if len(chat) >= CHAT_MAX:
                raise HttpError(409, "The chat already has %d messages. Continue in the chat with the agent." % CHAT_MAX)
            drawing = target.get("drawing") if target else None
            if drawing in images:
                raise HttpError(400, "Upload a separate copy for the note")
            for uid in [drawing, *images] if drawing else images:
                self._own_drawing(d, uid)
            msg: dict[str, Any] = {"id": secrets.token_hex(4), "who": who, "text": text.strip(), "at": now_iso()}
            if target:
                msg["target"] = target
            if label:
                msg["label"] = label
            if images:
                msg["images"] = images
            if user:
                meta["asks"] = meta.get("asks", 0) + 1
                msg["ask"] = meta["asks"]
            chat.append(msg)
            write_json(d / "chat.json", chat)
            meta["rev"] = meta.get("rev", 0) + 1
            self._touch(pid, meta)
            page.cond.notify_all()
            return msg

    def add_message(self, pid: str, nid: str, body: Any, who: str) -> dict:
        """A message in the mini-thread of a note. who: "user" (browser, optional `ask`) or "claude" (agent)."""
        if not isinstance(body, dict):
            raise HttpError(400, "The request body must be an object")
        text = body.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > MSG_MAX:
            raise HttpError(400, "Bad message text")
        ask = body.get("ask", False) if who == "user" else False
        if ask is not False and ask is not True:
            raise HttpError(400, "Bad field ask")
        page = self.page(pid)
        with page.cond:
            meta = self._meta(pid)
            self._writable(meta)
            d = self.pdir(pid)
            notes = read_json(d / "notes.json", [])
            note = next((n for n in notes if n.get("id") == nid), None)
            if note is None:
                raise HttpError(404, "Note not found")
            thread = note.setdefault("thread", [])
            if len(thread) >= THREAD_MAX:
                raise HttpError(409, "The mini-thread already has %d messages, start a new note" % THREAD_MAX)
            msg: dict[str, Any] = {"id": secrets.token_hex(4), "who": who, "text": text, "at": now_iso()}
            if ask:
                meta["asks"] = meta.get("asks", 0) + 1
                msg["ask"] = meta["asks"]
            thread.append(msg)
            write_json(d / "notes.json", notes)
            meta["rev"] = meta.get("rev", 0) + 1
            self._touch(pid, meta)
            page.cond.notify_all()
            return msg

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
        if "context" in t:
            xy["context"] = s("context", 1200, True)
        if "drawing" in t:
            uid = s("drawing", 32, True)
            if not UID_RE.fullmatch(uid):
                raise HttpError(400, "Invalid drawing")
            xy["drawing"] = uid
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
            drawing = next(n["target"].get("drawing") for n in notes if n["id"] == nid)
            if drawing:
                # A note owns its copy. Keep any attachments referenced by answers or history.
                refs = [d / "answers.json", *(d / "versions").glob("*.answers.json")]
                in_use = any(drawing in a.get("images", []) for f in refs for a in read_json(f, {}).values())
                submitted = read_json(d / "submitted.json", {}).get("answers", {})
                if not in_use and not any(drawing in a.get("images", []) for a in submitted.values()):
                    (d / "uploads" / drawing).unlink(missing_ok=True)
                    (d / "uploads" / (drawing + ".json")).unlink(missing_ok=True)
            meta["rev"] = meta.get("rev", 0) + 1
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
            if uid in self._drawings(self.pdir(pid)):
                raise HttpError(409, "Drawing belongs to a note")
            if self.modern(pid):
                return self._pilot_delete_upload(page, pid, uid)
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

    def _pilot_delete_upload(self, page: Page, pid: str, uid: str) -> dict:
        """Caller holds the page lock and has checked the editor version."""
        meta = self._meta(pid)
        self._writable(meta)
        if not UID_RE.fullmatch(uid) or not (self.pdir(pid) / "uploads" / uid).is_file():
            raise HttpError(404, "File not found")
        d = self.pdir(pid)
        retained = read_json(d / "submitted.json", {}).get("answers", {})
        if any(uid in a.get("images", []) for a in retained.values()):
            raise HttpError(409, "This file is part of a submitted answer")
        for old in (d / "versions").glob("*.answers.json"):
            if any(uid in a.get("images", []) for a in read_json(old, {}).values()):
                raise HttpError(409, "This file is part of the version history")
        (d / "uploads" / uid).unlink()
        (d / "uploads" / f"{uid}.json").unlink(missing_ok=True)
        answers = read_json(d / "answers.json", {})
        changed = False
        for a in answers.values():
            if uid in a.get("images", []):
                a["images"] = [u for u in a["images"] if u != uid]
                a["revision"] = a.get("revision", 0) + 1
                changed = True
        if changed:
            write_json(d / "answers.json", answers)
            meta["sequence"] = meta.get("sequence", 0) + 1
            self._touch(pid, meta)
        return {"ok": True}

    def mark_done(self, pid: str, body: Any = None) -> dict:
        """A "Done" press, or "Show more" for one question (`again`: question id, `text`: what to change):
        both wake the waiting session the same way."""
        body = body if isinstance(body, dict) else {}
        page = self.page(pid)
        with page.cond:
            if self.modern(pid):
                return self._pilot_mark_done(page, pid, body)
            meta = self._meta(pid)
            self._writable(meta)
            d = self.pdir(pid)
            answered, total = self._counts(pid, meta)
            done = read_json(d / "done.json", [])
            ev: dict[str, Any] = {"at": now_iso(), "answered": answered, "total": total, "version": meta["version"]}
            if body.get("again") is not None:
                q = next((q for q in self._data(pid, meta["version"]).get("questions", [])
                          if isinstance(q, dict) and q.get("id") == body["again"]), None)
                if not q or not q.get("again"):
                    raise HttpError(400, "This question has no \"Show more\" button")
                text = body.get("text", "")
                if not isinstance(text, str) or len(text) > 5000:
                    raise HttpError(400, "Bad field text")
                ev.update({"again": q["id"], "text": text})
            done.append(ev)
            write_json(d / "done.json", done)
            meta["seen_version"] = meta["version"]
            self._touch(pid, meta)
            page.cond.notify_all()
            return {"done": done}

    def _pilot_mark_done(self, page: Page, pid: str, body: Any = None) -> dict:
        """Caller holds the page lock and has checked the editor version."""
        meta = self._meta(pid)
        self._writable(meta)
        d = self.pdir(pid)
        answered, total = self._counts(pid, meta)
        done = read_json(d / "done.json", [])
        ev: dict[str, Any] = {"at": now_iso(), "answered": answered, "total": total, "version": meta["version"]}
        if body.get("again") is not None:
            q = next((q for q in self._data(pid, meta["version"]).get("questions", [])
                      if isinstance(q, dict) and q.get("id") == body["again"]), None)
            if not q or not q.get("again"):
                raise HttpError(400, "This question has no \"Show more\" button")
            text = body.get("text", "")
            if not isinstance(text, str) or len(text) > 5000:
                raise HttpError(400, "Bad field text")
            ratings = read_json(d / "answers.json", {}).get(q["id"], {}).get("ratings", {})
            ev.update({"again": q["id"], "text": text, "feedback": {"ratings": ratings}, "answered": 0})
        if body.get("version", meta["version"]) != meta["version"]:
            raise HttpError(409, "The question changed. Review the latest version.")
        if "again" not in ev:
            answers = read_json(d / "answers.json", {})
            revisions = {k: a.get("revision", 0) for k, a in answers.items()}
            if body.get("revisions", revisions) != revisions:
                raise HttpError(409, "Answers changed since review. Check your answers again.")
            if not answered or answered < total:
                raise HttpError(400, "Complete the unanswered questions before sending")
            for q in self._data(pid, meta["version"])["questions"]:
                a = answers.get(q["id"], {})
                if needs_review(q) and (a.get("via") == "accept-all" or not (a.get("choice") or a.get("note", "").strip())):
                    raise HttpError(400, "An individual decision is required")
                if q.get("type") == "multi" and a.get("choices") and len(a["choices"]) < q.get("min", 0):
                    raise HttpError(400, "Select more options")
                if a.get("custom"):
                    continue
                if q.get("type") == "triage" and a.get("items") and any(
                        not a["items"].get(it["id"], {}).get("verdict") for it in q["items"]):
                    raise HttpError(400, "Finish reviewing each item")
                picked = a.get("choices", []) if q.get("type") == "multi" else [a.get("choice")]
                if any("input" in o and o["label"] in picked and not a.get("inputs", {}).get(o["label"], "").strip()
                       for o in q.get("options", [])):
                    raise HttpError(400, "Add text to the selected option")
            write_json(d / "submitted.json", {"version": meta["version"], "answers": answers})
        ev.update(ordinal=len(done) + 1, sequence=meta.get("sequence", 0))
        done.append(ev)
        write_json(d / "done.json", done)
        meta["seen_version"] = meta["version"]
        self._touch(pid, meta)
        page.cond.notify_all()
        if "again" not in ev and body.get("suggest_memory") is True:
            try:
                self.suggest(pid, meta, self._data(pid, meta["version"]), answers)
            except OSError:
                sys.stderr.write("Unable to save memory suggestions\n")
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
            raise HttpError(404, "File not found")
        self.page(pid)
        meta = self._meta(pid)
        h = self._manifest(pid, meta["version"] if v is None else v).get(name)
        p = self.pdir(pid) / "assets" / h if h and HASH_RE.fullmatch(h) else None
        if p is None or not p.is_file():
            raise HttpError(404, "Image not found")
        return p.read_bytes(), asset_type(name), h  # type: ignore[return-value]


ROUTES_AGENT = [
    ("GET", r"/api/agent/preferences", "get_preferences"),
    ("GET", r"/api/agent/pages", "a_list"),
    ("POST", r"/api/agent/pages", "a_publish"),
    ("GET", r"/api/agent/pages/(?P<pid>[^/]+)/answers", "a_answers"),
    ("GET", r"/api/agent/pages/(?P<pid>[^/]+)/uploads/(?P<uid>[^/]+)", "a_upload"),
    ("GET", r"/api/agent/pages/(?P<pid>[^/]+)/wait", "a_wait"),
    ("POST", r"/api/agent/pages/(?P<pid>[^/]+)/notes/(?P<nid>[^/]+)/messages", "a_message"),
    ("POST", r"/api/agent/pages/(?P<pid>[^/]+)/archive", "a_archive"),
    ("POST", r"/api/agent/pages/(?P<pid>[^/]+)/reopen", "a_reopen"),
    ("DELETE", r"/api/agent/pages/(?P<pid>[^/]+)", "a_delete"),
]
ROUTES_BROWSER = [
    ("GET", r"/api/memory", "b_memory"),
    ("POST", r"/api/memory", "b_change_memory"),
    ("GET", r"/api/preferences", "get_preferences"),
    ("PUT", r"/api/preferences", "set_preferences"),
    ("PUT", r"/api/editor", "b_editor"),
    ("POST", r"/api/demo", "b_demo"),
    ("GET", r"/api/pages/(?P<pid>[^/]+)/export", "b_export"),
    ("POST", r"/api/pages/(?P<pid>[^/]+)/archive", "a_archive"),
    ("POST", r"/api/pages/(?P<pid>[^/]+)/reopen", "a_reopen"),
    ("GET", r"/decisions/(?P<name>[^/]+)", "b_decisions_static"),
    ("GET", r"/", "b_inbox"),
    ("GET", r"/api/pages", "b_list"),
    ("GET", r"/p/(?P<pid>[^/]+)", "b_page"),
    ("GET", r"/p/(?P<pid>[^/]+)/asset/(?P<name>.+)", "b_asset"),
    ("GET", r"/static/(?P<name>[^/]+)", "b_static"),
    ("GET", r"/api/pages/(?P<pid>[^/]+)/state", "b_state"),
    ("PUT", r"/api/pages/(?P<pid>[^/]+)/answers/(?P<qid>[^/]+)", "b_answer"),
    ("POST", r"/api/pages/(?P<pid>[^/]+)/notes", "b_note_add"),
    ("DELETE", r"/api/pages/(?P<pid>[^/]+)/notes/(?P<nid>[^/]+)", "b_note_del"),
    ("POST", r"/api/pages/(?P<pid>[^/]+)/notes/(?P<nid>[^/]+)/messages", "b_message"),
    ("POST", r"/api/pages/(?P<pid>[^/]+)/chat", "b_chat"),
    ("GET", r"/api/pages/(?P<pid>[^/]+)/events", "b_events"),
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
        quiet = path in ("/healthz", "/api/agent/health", "/favicon.ico") or path.endswith(("/wait", "/events"))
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
            return self.send_json(200, {"ok": True, "version": VERSION, "editor": "decisions-1.6" if self.store.enabled() else "classic"})
        if method == "GET" and path == "/favicon.ico":  # public like /healthz: keeps browser noise out of the logs
            self.send_response(204)
            self.send_header("Cache-Control", "public, max-age=86400")
            self.send_header("Connection", "close")
            return self.end_headers()
        agent = path.startswith("/api/agent/")
        self.limited = None  # the name of an agent whose key opens only its own pages
        if agent:
            self.limited = self._auth_agent()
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
                    params = mt.groupdict()
                    if self.limited and "pid" in params:
                        self._own_page(params["pid"])
                    return getattr(self, handler)(**params)
        raise HttpError(405 if allowed else 404, "Method not supported" if allowed else "Not found")

    # ----- auth -----
    def _auth_agent(self) -> str | None:
        """None: the main key, every page. A name: a limited key, only the pages published with it."""
        def read(path: str | None) -> bytes:
            try:
                return Path(path).read_bytes().strip() if path else b""
            except OSError:
                return b""
        header = self.headers.get("Authorization", "")
        got = header[7:].strip().encode("utf-8", "replace") if header[:7].lower() == "bearer " else b""
        # Limited keys first: should one file ever hold the main key too, the smaller right wins.
        for name, path in self.server.limited_keys.items():
            key = read(path)
            if key and hmac.compare_digest(got, key):
                return name
        key = read(self.server.key_file)
        if not key or not hmac.compare_digest(got, key):
            raise HttpError(401, "An agent key is required")
        return None

    def _own_page(self, pid: str) -> None:
        """A foreign page looks exactly like a missing one."""
        if self.store._meta(pid).get("agent") != self.limited:
            raise HttpError(404, "Page not found")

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

    def _timeout(self, cap: float) -> float:
        try:
            t = float(self._q("timeout", "25"))
        except ValueError:
            raise HttpError(400, "Bad parameter timeout")
        if not _num(t):
            raise HttpError(400, "Bad parameter timeout")
        return min(max(t, 0.0), cap)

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
        body = self.read_json(AGENT_LIMIT)
        omitted = []
        if isinstance(body, dict):
            body.pop("_screened", None)
            data = body.get("data")
            if isinstance(data, dict):
                data.pop("skipped", None)
            # Screening answers with remembered decisions of the project: not for a limited key.
            if "id" not in body and body.get("screen") is True and self.store.enabled() and not self.limited:
                images = body.get("images") or {}
                self.store._validate(data, set(images) if isinstance(images, dict) else set())
                omitted = self.store.screen(data)
                if not data["questions"]:
                    self.send_json(200, {"omitted": omitted, "no_page": True})
                    return
                if omitted:
                    body["_screened"] = omitted
        result = self.store.publish(body, agent=self.limited)
        if omitted:
            result["omitted"] = omitted
        self.send_json(200, result)

    def b_editor(self):
        data = self.read_json(128)
        if not isinstance(data,dict) or not isinstance(data.get("enabled"),bool):
            raise HttpError(400, "Choose an editor")
        with self.store.settings_lock:
            write_json(self.store.root / "editor.json", {"enabled":data["enabled"]})
        self.send_json(200, {"enabled":self.store.enabled()})

    def get_preferences(self) -> None:
        # A limited key gets the general settings only: a project's memory holds decisions made elsewhere.
        project = "" if self.limited else self._q("project", "").strip()
        prefs = self.store.preferences(project)
        prefs["memory"] = [r["text"] for r in self.store.memory()
                           if project and r["project"] == project and r["status"] == "active"]
        prefs["pilot"] = self.store.enabled()
        if self.path.startswith("/api/agent/") and not prefs["pilot"]:
            prefs = {"pilot": False}
        self.send_json(200, prefs)

    def b_memory(self):
        self.send_json(200, {"items": self.store.memory()})

    def b_change_memory(self):
        change = self.read_json(8000)
        if not isinstance(change, dict):
            raise HttpError(400, "Invalid memory change")
        self.send_json(200, {"items": self.store.memory(change)})

    def set_preferences(self) -> None:
        self.send_json(200, self.store.preferences(self._q("project", ""), self.read_json(20000)))

    def b_export(self, pid: str) -> None:
        buf = io.BytesIO()
        with self.store.page(pid).cond, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
            root = self.store.pdir(pid)
            files = [p for p in root.rglob("*") if p.is_file() and not p.is_symlink() and not p.name.startswith(".")]
            if sum(p.stat().st_size for p in files) > 64 * 1024 * 1024:
                raise HttpError(413, "Contact your host to export pages larger than 64 MB")
            for path in files:
                archive.write(path, str(path.relative_to(root)))
        self._send(200, buf.getvalue(), "application/zip", {"Content-Disposition": f'attachment; filename="{pid}.zip"',
                                                           "Cache-Control": "no-store"})

    def b_demo(self) -> None:
        if __package__:
            from .demo import example
        else:
            from demo import example
        result = self.store.publish(example())
        with self.store.page(result["id"]).cond:
            meta = self.store._meta(result["id"])
            meta["demo"] = True
            self.store._save_meta(result["id"], meta)
        self.send_json(200, result)

    def _decisions_web(self, name, mime, headers):
        raw = (self.server.web_dir.parent / "decisions" / name).read_bytes()
        self._send(200, raw, mime, headers)

    def b_decisions_static(self, name):
        allowed = {"app.js", "common.js", "inbox.js", "product.css", "app.css",
                   "icon.svg", "icon-192.png", "icon-512.png", "manifest.json"}
        if name not in allowed:
            raise HttpError(404, "Not found")
        mime = {"js":"text/javascript", "css":"text/css", "svg":"image/svg+xml",
                "png":"image/png", "json":"application/json"}[name.split(".")[-1]]
        self._decisions_web(name, mime, {"Cache-Control":"no-cache"})

    def a_list(self) -> None:
        status = self._q("status", "open")
        if status not in ("open", "archived", "all"):
            raise HttpError(400, "status: open, archived or all")
        rows = self.store.list_pages(status)
        if self.limited:
            rows = [r for r in rows if self.store._meta(r["id"]).get("agent") == self.limited]
        for row in rows:
            if row["decisions"] and row["delivery"] == "draft":
                row["answered"] = 0
        self.send_json(200, {"pages": rows})

    def a_answers(self, pid: str) -> None:
        reader = self._reader()
        if self._q("claim") == "1":
            self.store.claim(pid, reader)
        self.send_json(200, self.store.agent_answers(pid, peek=self._q("peek") == "1", reader=reader))

    def _reader(self) -> str | None:
        r = (self._q("reader") or "").strip()
        return r if re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", r) else None

    def a_upload(self, pid: str, uid: str) -> None:
        if self.store.modern(pid):
            with self.store.page(pid).cond:
                submitted = self.store.agent_answers(pid, peek=True)
                if not (any(uid in a.get("images", []) for a in submitted["answers"].values())
                        or uid in self.store._drawings(self.store.pdir(pid))):
                    raise HttpError(404, "The attachment was not sent")
                raw, ctype = self.store.get_upload(pid, uid)
            return self._file(raw, ctype)
        raw, ctype = self.store.get_upload(pid, uid)
        self._file(raw, ctype)

    def a_wait(self, pid: str) -> None:
        since = self._int("since", 0)
        timeout = self._timeout(55.0)
        reader = self._reader()
        asks = self._int("asks", None)
        self.store.claim(pid, reader, listen=asks is not None)
        res = self.store.wait(pid, since or 0, timeout, asks, reader)
        if res is None:
            self.send_response(204)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
        else:
            self.send_json(200, res)

    def a_message(self, pid: str, nid: str) -> None:
        if not NID_RE.fullmatch(nid):
            raise HttpError(404, "Note not found")
        if nid == CHAT_ID:
            return self.send_json(200, self.store.add_chat(pid, self.read_json(), "claude"))
        self.send_json(200, self.store.add_message(pid, nid, self.read_json(), "claude"))

    def a_archive(self, pid: str) -> None:
        self.send_json(200, self.store.set_status(pid, "archived"))

    def a_reopen(self, pid: str) -> None:
        self.send_json(200, self.store.set_status(pid, "open"))

    def a_delete(self, pid: str) -> None:
        self.send_json(200, self.store.delete(pid))

    # ----- browser handlers -----
    def b_inbox(self) -> None:
        # ?pilot=1 exposes settings to the authenticated owner. Only PUT can change mode.
        if self.store.pilot and (self.store.enabled() or self._q("pilot") == "1"):
            return self._decisions_web("inbox.html", "text/html; charset=utf-8", HTML_HEADERS)
        self._web("inbox.html", "text/html; charset=utf-8",
                  HTML_HEADERS)

    def b_page(self, pid: str) -> None:
        if not self.store.exists(pid):
            raise HttpError(404, "Page not found")
        if self.store.modern(pid):
            return self._decisions_web("page.html", "text/html; charset=utf-8", HTML_HEADERS)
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
        headers["Accept-Ranges"] = "bytes"
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", (self.headers.get("Range") or "").strip())
        if m and (m.group(1) or m.group(2)):  # audio and video seek with ranges (Safari needs them)
            size = len(raw)
            if m.group(1):
                start, end = int(m.group(1)), min(int(m.group(2) or size - 1), size - 1)
            else:
                start, end = max(size - int(m.group(2)), 0), size - 1
            if start > end or start >= size:
                return self._send(416, b"", ctype, {**headers, "Content-Range": f"bytes */{size}"})
            return self._send(206, raw[start:end + 1], ctype, {**headers, "Content-Range": f"bytes {start}-{end}/{size}"})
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

    def b_message(self, pid: str, nid: str) -> None:
        if not NID_RE.fullmatch(nid):
            raise HttpError(404, "Note not found")
        self.send_json(200, self.store.add_message(pid, nid, self.read_json(), "user"))

    def b_chat(self, pid: str) -> None:
        self.send_json(200, self.store.add_chat(pid, self.read_json(), "user"))

    def b_events(self, pid: str) -> None:
        timeout = self._timeout(40.0)
        self.send_json(200, self.store.events(pid, self._int("since", 0) or 0, timeout))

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
        body = self.read_json() if int(self.headers.get("Content-Length") or 0) > 0 else None
        self.send_json(200, self.store.mark_done(pid, body))

    def b_seen(self, pid: str) -> None:
        self.send_json(200, self.store.mark_seen(pid))


class NodServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple[str, int], store: Store, *, users: set[str], origin: str, key_file: str | None,
                 limited_keys: dict[str, str] | None = None, trust_proxy: bool = False, dev: bool = False, web_dir: Path | None = None, log: bool = True):
        super().__init__(addr, Handler)
        self.store = store
        self.users = users
        self.origin = origin
        self.key_file = key_file
        self.limited_keys = dict(limited_keys or {})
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


def parse_limited_keys(text: str) -> dict[str, str]:
    """"helper=/secrets/helper-key,x=/path" → {name: key file}. A bad entry stops the start: a typo must not go unnoticed."""
    out = {}
    for part in filter(None, (p.strip() for p in text.split(","))):
        name, sep, path = part.partition("=")
        if not sep or not re.fullmatch(r"[a-z][a-z0-9-]{0,30}", name) or not path or name in out:
            raise SystemExit("NOD_LIMITED_KEYS: expected name=/path/to/key, comma-separated")
        out[name] = path
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="nod: decision pages service")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--trust-proxy", action="store_true", help="trust X-User set by the forward-auth proxy")
    ap.add_argument("--dev", action="store_true", help="no proxy: user is fixed, Origin is not checked")
    ap.add_argument("--classic", action="store_true", help="use classic inbox and editor for new pages")
    a = ap.parse_args(argv)
    env = os.environ
    users = {u.strip() for u in env.get("NOD_USERS", "owner").split(",") if u.strip()}
    local = "http://127.0.0.1:%d" % a.port
    store = Store(Path(env.get("NOD_DATA", "data")), env.get("NOD_PUBLIC_URL", local),
                  owner=sorted(users)[0] if users else "owner")
    store.pilot = not a.classic
    srv = NodServer((a.host, a.port), store, users=users, origin=env.get("NOD_ORIGIN", local),
                    key_file=env.get("NOD_KEY_FILE") or None,
                    limited_keys=parse_limited_keys(env.get("NOD_LIMITED_KEYS", "")), trust_proxy=a.trust_proxy, dev=a.dev)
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
