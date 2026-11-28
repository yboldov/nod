#!/usr/bin/env python3
"""nod.py: command line for decision pages on your nod service

    nod.py publish <data.json> [--id ID]
    nod.py answers <id|data.json> [--save-images DIR] [--json]
    nod.py wait    <id|data.json> [--hours 2]
    nod.py list    [--status open|archived|all] [--json]
    nod.py archive <id|data.json>
    nod.py reopen  <id|data.json>
    nod.py delete  <id|data.json>
    nod.py check

Python 3.9+, standard library only; works on Linux, macOS and Windows
(on Windows run it as `python nod.py ...` or `py -3 nod.py ...`).

Settings: the service address is NOD_URL, else the `nod_url:` line of the user
profile ~/.config/nod/profile.md (created by the skill `nod:setup`); there is no
built-in default. The key is read from NOD_KEY,
else from the file ~/.config/nod/key (Windows: %USERPROFILE%\\.config\\nod\\key).
The key is never printed. Without a key requests go without the header (a network
proxy of a cloud environment may add it).

Exit codes: 0 done, 1 error, 2 bad usage / data, 3 `wait` ran out of time.
"""
import argparse
import base64
import hashlib
import json
import mimetypes
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ID_RE = re.compile(r"[A-Za-z0-9_-]{1,60}")
IMAGE_EXT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
             ".webp": "image/webp", ".svg": "image/svg+xml"}
MAX_IMAGES_BYTES = 30 * 1000 * 1000
POLL_SECONDS = 50
RETRY_MAX_SECONDS = 5  # a network error never delays "Done" by more than this
LABELS = {"remove": "remove", "unclear": "unclear", "good": "good"}


class NodError(Exception):
    """A problem to show to the agent as one clear line."""

    def __init__(self, message, code=1):
        super().__init__(message)
        self.code = code


class NetworkError(NodError):
    """Host unreachable or timed out: `wait` retries these."""


def _sleep(seconds):
    time.sleep(seconds)


# ---------------------------------------------------------------- settings

def profile_file():
    return pathlib.Path(os.environ.get("NOD_PROFILE") or (pathlib.Path.home() / ".config" / "nod" / "profile.md"))


def profile_value(name):
    """The value of a `name: value` line in the user profile, or ''."""
    try:
        text = profile_file().read_text(encoding="utf-8-sig")
    except OSError:
        return ""
    for line in text.splitlines():
        m = re.match(r"\s*" + re.escape(name) + r"\s*:\s*(.*?)\s*$", line)
        if m:
            return m.group(1)
    return ""


def base_url():
    url = (os.environ.get("NOD_URL") or profile_value("nod_url")).strip().rstrip("/")
    if not url:
        raise NodError("No nod service address. Set NOD_URL or run the skill `nod:setup`, which writes "
                       "`nod_url:` into " + str(profile_file()) + ". Without a service, the profile says "
                       "`decision_pages: artifacts` and questions go on Claude artifacts, not through nod.py.", 2)
    return url


def host():
    return urllib.parse.urlsplit(base_url()).hostname or "the nod service"


def key_file():
    return pathlib.Path.home() / ".config" / "nod" / "key"


def read_key():
    key = (os.environ.get("NOD_KEY") or "").strip()
    if key:
        return key
    try:
        raw = key_file().read_bytes()
    except OSError:
        return ""
    try:
        return raw.decode("utf-8-sig").strip()
    except UnicodeDecodeError:
        raise NodError("The key file %s has the wrong encoding (looks like UTF-16: PowerShell saves it that way). "
                       "Save it as UTF-8, for example: [IO.File]::WriteAllText(\"path\", \"key\") "
                       "or Notepad, Save As, encoding UTF-8." % key_file())


def in_cloud():
    return os.environ.get("CLAUDE_CODE_REMOTE") == "true"


def key_hint():
    if in_cloud():
        return ("The key was refused or is missing. In a cloud session the environment must allow the host " + host() +
                " and hold the key: ask the user to set up the environment (never put the key into an environment or a repository yourself).")
    return ("The key was refused or is missing. Ask the user to put the key file at " + str(key_file()) +
            " (or set the NOD_KEY variable).")


def unreachable_hint():
    if in_cloud():
        return "In a cloud session the environment must allow the host " + host() + ": ask the user."
    return "Check the network; if the site opens for the user but not here, tell them."


# ---------------------------------------------------------------- http

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: the bearer key must not be re-sent to another host."""

    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _key_allowed_for(url):
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost"))


def request(method, path, body=None, timeout=30, raw=False):
    """Returns (status, parsed JSON | bytes | None, headers). Raises NodError.
    Redirects are errors; 5xx and 429 raise NetworkError (transient, `wait` retries them)."""
    url = base_url() + path
    headers = {"Accept": "application/json", "User-Agent": "nod-cli"}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    key = read_key()
    if key:
        if not _key_allowed_for(url):
            raise NodError("NOD_URL (%s) is not https: the key is not sent to such an address. https is required "
                           "(http is allowed only for 127.0.0.1 and localhost)." % base_url(), 2)
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            status, payload, head = resp.status, resp.read(), resp.headers
    except urllib.error.HTTPError as err:
        payload = err.read()
        if 300 <= err.code < 400:
            raise NodError("The service redirected the request (code %d) to another address. The key is not sent there: "
                           "check NOD_URL (it must be the exact service address)." % err.code)
        if err.code >= 500 or err.code == 429:
            raise NetworkError("The service is temporarily unavailable (code %d). Try again later. %s" % (err.code, unreachable_hint()))
        if err.code == 401:
            raise NodError("The service did not accept the key (401). " + key_hint())
        raise NodError(_server_message(err.code, payload), code=1)
    except (urllib.error.URLError, OSError) as err:
        reason = getattr(err, "reason", err)
        raise NetworkError("The service " + base_url() + " is unreachable: " + str(reason) + ". " + unreachable_hint())
    if status == 204 or not payload:
        return status, None, head
    if raw:
        return status, payload, head
    try:
        return status, json.loads(payload.decode("utf-8")), head
    except ValueError:
        raise NodError("The service answered with non-JSON (status %d). Check the NOD_URL address." % status)


def _server_message(code, payload):
    text = ""
    try:
        text = str(json.loads(payload.decode("utf-8")).get("error") or "")
    except (ValueError, AttributeError):
        pass
    if code == 404 and not text:
        text = "not found"
    return "The service answered %d: %s" % (code, text or payload[:200].decode("utf-8", "replace"))


def api(method, path, body=None, **kw):
    return request(method, "/api/agent" + path, body, **kw)


# ---------------------------------------------------------------- targets

def resolve_target(arg):
    """(page id, path of data.json or None). The argument is an id or a data.json path."""
    path = pathlib.Path(arg)
    if path.is_file():
        folder = path.resolve().parent
        try:
            page_id = (folder / ".nod-id").read_text(encoding="utf-8").strip()
        except OSError:
            page_id = ""
        if not page_id:
            raise NodError("There is no page for %s yet: run `publish` first." % arg, 2)
        return page_id, path.resolve()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,63}", arg):
        raise NodError("\"%s\" is neither a page id nor an existing data.json file." % arg, 2)
    return arg, None


def local_questions(data_path):
    if not data_path:
        return []
    try:
        data = json.loads(data_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    qs = data.get("questions") if isinstance(data, dict) else None
    return [q for q in qs if isinstance(q, dict)] if isinstance(qs, list) else []


# ---------------------------------------------------------------- publish: validation

def validate(data):
    """(errors, warnings) for page data."""
    errors, warnings = [], []
    if not isinstance(data, dict):
        return ["data.json must be an object {title, questions, ...}"], warnings
    if not str(data.get("title") or "").strip():
        errors.append("title is required")
    qs = data.get("questions")
    if not isinstance(qs, list) or not qs:
        errors.append("At least one question is required in questions")
        return errors, warnings
    seen = set()
    for n, q in enumerate(qs, 1):
        if not isinstance(q, dict):
            errors.append("Question %d: must be an object" % n)
            continue
        qid = q.get("id")
        if not isinstance(qid, str) or not ID_RE.fullmatch(qid):
            errors.append("Question \"%s\" needs an id of Latin letters, digits, - and _ (up to 60 characters)" % (q.get("title") or n))
            continue
        if qid in seen:
            errors.append("question ids repeat: " + qid)
        seen.add(qid)
        if not str(q.get("title") or "").strip():
            errors.append("Question %s has no title" % qid)
        options = q.get("options")
        if options:
            recs = [o for o in options if isinstance(o, dict) and o.get("recommended")]
            if len(recs) != 1:
                warnings.append("question %s has the \"recommended\" mark on %d options (exactly one is needed)"
                                % (qid, len(recs)))
    secs = data.get("sections")
    if secs is not None and (not isinstance(secs, list) or not all(isinstance(s, dict) for s in secs)):
        errors.append("sections must be a list of blocks {title, text, images}")
    return errors, warnings


def image_refs(data):
    """Every picture reference as (container dict, key) so the caller can rewrite it."""
    refs = []
    for block in (data.get("questions") or []) + (data.get("sections") or []):
        if not isinstance(block, dict):
            continue
        for img in block.get("images") or []:
            if not isinstance(img, dict):
                raise NodError("images must be a list of objects {src, caption}", 2)
            refs.append((img, "src"))
        for opt in block.get("options") or []:
            if isinstance(opt, dict) and opt.get("image"):
                refs.append((opt, "image"))
    return refs


def _path_hash(rel):
    return hashlib.sha1(rel.encode("utf-8")).hexdigest()[:10]


def asset_stem(rel):
    """Latin-safe stem of a relative picture path, '' when nothing Latin is left."""
    stem = rel.rsplit(".", 1)[0] if "." in rel.rsplit("/", 1)[-1] else rel
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", stem.replace("/", "-"))
    return re.sub(r"_*-_*", "-", safe).strip("_-")[:60].strip("_-")


def asset_names(rels):
    """{relative path: asset name} for unique relative paths. The name depends only on the path (and on the set
    only through collisions, where every colliding path falls back to its own path hash), never on order.
    Shape: <safe-stem or hash>.<lower-case extension>, no '..', at most 90 chars; fits the server's valid_asset_name."""
    plain = {}
    for rel in rels:
        ext = os.path.splitext(rel)[1].lower()
        plain[rel] = (asset_stem(rel) or _path_hash(rel)) + ext
    counts = {}
    for name in plain.values():
        counts[name] = counts.get(name, 0) + 1
    return {rel: (name if counts[name] == 1 else _path_hash(rel) + os.path.splitext(rel)[1].lower())
            for rel, name in plain.items()}


def collect_images(data, folder):
    """Reads pictures referenced by the data and rewrites src/image to asset names.
    Returns {asset name: base64}."""
    base = folder.resolve()
    found, total, blobs = [], 0, {}
    for holder, key in image_refs(data):
        src = holder.get(key)
        if not isinstance(src, str) or not src.strip():
            raise NodError("Image without a path in field %s." % key, 2)
        rel = src.strip().replace("\\", "/")
        if rel.startswith("/") or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", rel):
            raise NodError("Image \"%s\": a path inside the data.json folder is required, not absolute and not a link." % src, 2)
        if ".." in rel.split("/"):
            raise NodError("Image \"%s\": \"..\" is not allowed in the path." % src, 2)
        path = (base / rel).resolve()
        try:
            canon = path.relative_to(base).as_posix()
        except ValueError:
            raise NodError("Image \"%s\" lies outside the data.json folder." % src, 2)
        if path.suffix.lower() not in IMAGE_EXT:
            raise NodError("Image \"%s\": supported types are %s." % (src, ", ".join(sorted(IMAGE_EXT))), 2)
        if not path.is_file():
            raise NodError("Image file not found: " + src, 2)
        if canon not in blobs:
            blob = path.read_bytes()
            total += len(blob)
            if total > MAX_IMAGES_BYTES:
                raise NodError("Images weigh more than 30 MB. Shrink them.", 2)
            blobs[canon] = blob
        found.append((holder, key, canon))
    names = asset_names(sorted(blobs))
    for holder, key, canon in found:
        holder[key] = names[canon]
    return {names[c]: base64.b64encode(b).decode("ascii") for c, b in blobs.items()}


# ---------------------------------------------------------------- answers text

def _indent(text, pad="    "):
    return ("\n" + pad).join(str(text).split("\n"))


def render_answers(resp, questions=None, saved=None):
    """Readable text of the answers response. `saved`: {qid: [paths]}."""
    saved = saved or {}
    qs = questions or resp.get("questions") or (resp.get("data") or {}).get("questions") or []
    qs = [q for q in qs if isinstance(q, dict)]
    titles = {q.get("id"): (n, q.get("title") or "") for n, q in enumerate(qs, 1)}
    answers = resp.get("answers") or {}
    notes = resp.get("notes") or []
    out = ["Page \"%s\" (%s), version %s, %s" % (resp.get("title") or "", resp.get("id"), resp.get("version"),
                                                  "archived" if resp.get("status") == "archived" else "open"),
           str(resp.get("url") or ""), ""]

    order = [q.get("id") for q in qs] + [k for k in answers if k not in titles and k != "_general"]
    for qid in order:
        number, title = titles.get(qid, (None, ""))
        out.append("[%s]" % qid + (" %d. %s" % (number, title) if number else ""))
        ans = answers.get(qid)
        if not isinstance(ans, dict) or not (ans.get("choice") or ans.get("note") or ans.get("images")):
            out.append("    No answer")
            out.append("")
            continue
        if ans.get("choice"):
            line = "    Choice: " + str(ans["choice"])
            if ans.get("via") == "accept-all":
                line += " (accepted with the \"Accept all recommendations\" button)"
            out.append(line)
        if ans.get("note"):
            out.append("    Comment: " + _indent(ans["note"], "        "))
        images = ans.get("images") or []
        if images:
            out.append("    Screenshots: %d" % len(images))
            for path in saved.get(qid, []):
                out.append("      file: " + path)
        out.append("")

    if notes:
        out.append("Notes at a place on the page (read them before starting work):")
        groups = {}
        for note in notes:
            block = (note.get("target") or {}).get("block") or "?"
            groups.setdefault(block, []).append(note)
        for block, items in groups.items():
            out.append("  " + _block_name(block, titles))
            for note in items:
                out.append("    - " + _note_line(note))
        out.append("")

    general = answers.get("_general")
    if isinstance(general, dict) and (general.get("note") or general.get("images")):
        out.append("General comment:")
        if general.get("note"):
            out.append("    " + _indent(general["note"]))
        if general.get("images"):
            out.append("    Screenshots: %d" % len(general["images"]))
            for path in saved.get("_general", []):
                out.append("      file: " + path)
        out.append("")

    done = resp.get("done") or []
    if done:
        out.append("\"Done\" presses:")
        for ev in done:
            out.append("    %s: answered %s of %s (version %s)" % (ev.get("at"), ev.get("answered"),
                                                                  ev.get("total"), ev.get("version")))
    else:
        out.append("\"Done\" has not been pressed yet.")
    out.append("Answered %s of %s" % (resp.get("answered"), resp.get("total")))
    return "\n".join(out)


def _block_name(block, titles):
    kind, _, rest = block.partition(":")
    if kind == "q":
        number, title = titles.get(rest, (None, ""))
        return "On question [%s]%s:" % (rest, " %d. %s" % (number, title) if number else "")
    if kind == "sec":
        return "On block \"%s\":" % rest
    return {"brief": "On the task brief:", "intro": "On the intro:"}.get(block, "On block %s:" % block)


def _note_line(note):
    target = note.get("target") or {}
    label = LABELS.get(note.get("label"))
    if target.get("kind") == "image":
        try:
            where = "picture %s, position (%d%%, %d%%)" % (target.get("src"), round(float(target["x"]) * 100),
                                                         round(float(target["y"]) * 100))
        except (KeyError, TypeError, ValueError):
            where = "picture %s" % target.get("src")
    else:
        where = "\"%s\"" % str(target.get("quote") or "").replace("\n", " ")
    line = where + (" [%s]" % label if label else "")
    if note.get("text"):
        line += ": " + _indent(note["text"], "        ")
    return line


def save_images(resp, page_id, folder):
    """Downloads every screenshot of the answers. Returns {qid: [paths]}."""
    folder = pathlib.Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    saved = {}
    for qid, ans in (resp.get("answers") or {}).items():
        if not isinstance(ans, dict):
            continue
        for n, uid in enumerate(ans.get("images") or [], 1):
            safe = urllib.parse.quote(str(uid), safe="")
            _, blob, head = api("GET", "/pages/%s/uploads/%s" % (page_id, safe), raw=True)
            ctype = (head.get("Content-Type") or "").split(";")[0].strip()
            ext = {".jpe": ".jpg"}.get(mimetypes.guess_extension(ctype) or "", mimetypes.guess_extension(ctype) or ".png")
            target = folder / ("%s-%d%s" % (re.sub(r"[^A-Za-z0-9_-]", "_", qid), n, ext))
            target.write_bytes(blob or b"")
            saved.setdefault(qid, []).append(str(target))
    return saved


def reader_query():
    """`&reader=<session>`: the server marks presses as read only for the session that waits on the page."""
    sid = re.sub(r"[^A-Za-z0-9_.:-]", "", os.environ.get("CLAUDE_CODE_SESSION_ID", ""))[:100]
    return "&reader=" + sid if sid else ""


def fetch_answers(page_id):
    q = reader_query()
    return api("GET", "/pages/%s/answers%s" % (page_id, "?" + q[1:] if q else ""))[1] or {}


# ---------------------------------------------------------------- commands

def _self_command():
    exe = "python" if os.name == "nt" else "python3"
    return '%s "%s"' % (exe, pathlib.Path(__file__).resolve())


def _plural(n):
    return "question" if n == 1 else "questions"


def _valid_thread_url(url):
    return (isinstance(url, str) and url.startswith("https://claude.ai/") and len(url) <= 300
            and not any(c.isspace() or ord(c) < 32 for c in url))


def thread_session(args, folder, republish=False):
    """The thread the page belongs to: --thread, else the `.nod-thread` next to `.nod-id`, else (new pages only)
    the cloud session. Returns a session dict or None. Only https://claude.ai/ links are sent."""
    marker = folder / ".nod-thread"
    url, title = (args.thread or "").strip(), args.thread_title
    if url:
        if not _valid_thread_url(url):
            raise NodError("--thread: a https://claude.ai/... link is required (up to 300 characters, no spaces)", 2)
        try:
            marker.write_text(json.dumps({"url": url, "title": title or ""}, ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError:
            pass
    else:
        try:
            saved = json.loads(marker.read_text(encoding="utf-8"))
            url, title = saved.get("url"), saved.get("title")
        except (OSError, ValueError, AttributeError):
            url = None
        if url is not None and not _valid_thread_url(url):
            print("Warning: %s is damaged, the thread link was not sent (delete the file or pass --thread)" % marker,
                  file=sys.stderr)
            url = None
    if url:
        kind = "projects" if "/code/project/" in url else "cloud"
        return {"url": url, "title": title if isinstance(title, str) else "", "kind": kind}
    env = os.environ.get("CLAUDE_CODE_REMOTE_SESSION_ID", "")
    if not republish and re.fullmatch(r"cse_[A-Za-z0-9]+", env):  # a republish must not replace a thread link
        return {"url": "https://claude.ai/code/session_" + env[4:], "title": title or "", "kind": "cloud",
                "id": env}
    return None


def cmd_publish(args):
    src = pathlib.Path(args.data)
    try:
        data = json.loads(src.read_text(encoding="utf-8"))
    except OSError as err:
        raise NodError("Cannot open %s: %s" % (src, err), 2)
    except ValueError as err:
        raise NodError("%s: invalid JSON (%s)" % (src, err), 2)
    errors, warnings = validate(data)
    for w in warnings:
        print("Warning: " + w, file=sys.stderr)
    if errors:
        raise NodError("The page was not sent:\n  " + "\n  ".join(errors), 2)
    marker = src.resolve().parent / ".nod-id"
    page_id = args.id
    if not page_id:
        try:
            page_id = marker.read_text(encoding="utf-8").strip() or None
        except OSError:
            page_id = None
    images = collect_images(data, src.resolve().parent)
    body = {"data": data, "images": images}
    if page_id:
        body["id"] = page_id
    session = thread_session(args, src.resolve().parent, republish=bool(page_id))
    if session:
        body["session"] = session
    _, resp, _ = api("POST", "/pages", body, timeout=120)
    resp = resp or {}
    new_id = resp.get("id") or page_id
    if new_id:
        try:
            marker.write_text(new_id + "\n", encoding="utf-8")
        except OSError:
            print("Warning: could not write %s; next time pass --id %s" % (marker, new_id),
                  file=sys.stderr)
    print("id: %s" % new_id)
    print("url: %s" % resp.get("url"))
    print("version: %s" % resp.get("version"))
    print("Page created." if resp.get("created") else "Page updated (answers kept).")
    if session and session.get("kind") == "projects":
        n = len([q for q in (data.get("questions") or []) if isinstance(q, dict)])
        print("For the reply in the thread: Your answer is needed: %s, %d %s, %s" % (
            data.get("title"), n, _plural(n), resp.get("url")))
    print("Give the user the link in chat, then run in the background (Bash, run_in_background: true, timeout: 7200000):")
    print("  %s wait %s" % (_self_command(), new_id))
    return 0


def cmd_answers(args):
    page_id, data_path = resolve_target(args.target)
    resp = fetch_answers(page_id)
    saved = save_images(resp, page_id, args.save_images) if args.save_images else None
    if args.json:
        if saved:
            resp = dict(resp, saved_images=saved)
        print(json.dumps(resp, ensure_ascii=False, indent=2))
    else:
        print(render_answers(resp, local_questions(data_path), saved))
    return 0


def _print_done(page_id, data_path):
    """Reads the answers (marks the done events as read) and prints the "DONE" report."""
    full = fetch_answers(page_id)
    print("DONE")
    print(render_answers(full, local_questions(data_path)))


def cmd_wait(args):
    page_id, data_path = resolve_target(args.target)
    deadline = time.monotonic() + args.hours * 3600
    limit = "%g h" % args.hours
    since, delay = None, 2
    # Start with a peek: a "Done" pressed before we started (and not yet read) is reported at once.
    while since is None and time.monotonic() < deadline:
        try:
            peek = api("GET", "/pages/%s/answers?peek=1&claim=1%s" % (page_id, reader_query()))[1] or {}
            done = peek.get("done") or []
            if len(done) > peek.get("done_read", len(done)):
                _print_done(page_id, data_path)
                return 0
            since = len(done)
        except NetworkError as err:
            print("No connection (%s), will retry." % err, file=sys.stderr, flush=True)
            _sleep(delay)
            delay = min(delay * 2, RETRY_MAX_SECONDS)
    delay = 2
    while since is not None and time.monotonic() < deadline:
        left = max(1, int(deadline - time.monotonic()))
        poll = min(POLL_SECONDS, left)
        started = time.monotonic()
        try:
            status, _, _ = api("GET", "/pages/%s/wait?since=%d&timeout=%d%s" % (page_id, since, poll, reader_query()),
                               timeout=poll + 15)
            if status == 200:
                _print_done(page_id, data_path)
                return 0
        except NetworkError as err:
            print("No connection (%s), will retry." % err, file=sys.stderr, flush=True)
            _sleep(delay)
            delay = min(delay * 2, RETRY_MAX_SECONDS)
            continue
        delay = 2
        if time.monotonic() - started < 1:
            _sleep(1)
    print("Wait time (%s) is over, \"Done\" was not pressed. If the user has answered, they will say so in chat (\"answered\"): "
          "then read the answers with the answers command." % limit)
    return 3


def cmd_list(args):
    _, resp, _ = api("GET", "/pages?status=" + args.status)
    pages = (resp or {}).get("pages") or []
    if args.json:
        print(json.dumps(pages, ensure_ascii=False, indent=2))
        return 0
    if not pages:
        print("No pages (status: %s)." % args.status)
    for p in pages:
        done = "done" if p.get("done_at") else "waiting"
        print("%s | %s | %s | answered %s of %s | v%s | %s | %s" % (
            p.get("id"), p.get("status"), done, p.get("answered"), p.get("total"), p.get("version"),
            p.get("title"), p.get("url")))
    return 0


def _simple(suffix, text):
    def run(args):
        page_id, _ = resolve_target(args.target)
        if suffix is None:
            api("DELETE", "/pages/" + page_id)
        else:
            api("POST", "/pages/%s/%s" % (page_id, suffix))
        print(text % page_id)
        return 0
    return run


def cmd_check(args):
    try:
        _, health, _ = api("GET", "/health", timeout=15)
    except NodError as err:
        print(str(err))
        return 1
    print("The service %s is up (version %s)." % (base_url(), (health or {}).get("version", "?")))
    has_key = bool(read_key())
    try:
        api("GET", "/pages?status=open", timeout=15)
    except NodError as err:
        print(str(err))
        if not has_key:
            print("No key. " + key_hint())
        return 1
    print("Key accepted." if has_key else "No key, but the service lets requests in without one (the environment network adds it).")
    return 0


# ---------------------------------------------------------------- main

def build_parser():
    p = argparse.ArgumentParser(prog="nod.py", description="Decision pages on your nod service")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("publish", help="send a page (or a new version)")
    s.add_argument("data")
    s.add_argument("--id", help="page id (on a repeat publish it is taken from .nod-id)")
    s.add_argument("--thread", metavar="URL", help="thread link (https://claude.ai/...); remembered in .nod-thread")
    s.add_argument("--thread-title", metavar="TEXT", help="thread title (optional)")
    s.set_defaults(run=cmd_publish)
    s = sub.add_parser("answers", help="read the answers")
    s.add_argument("target")
    s.add_argument("--save-images", metavar="DIR")
    s.add_argument("--json", action="store_true")
    s.set_defaults(run=cmd_answers)
    s = sub.add_parser("wait", help="wait for \"Done\" (run it in the background)")
    s.add_argument("target")
    s.add_argument("--hours", type=float, default=2.0)
    s.set_defaults(run=cmd_wait)
    s = sub.add_parser("list", help="list pages")
    s.add_argument("--status", choices=["open", "archived", "all"], default="open")
    s.add_argument("--json", action="store_true")
    s.set_defaults(run=cmd_list)
    for name, suffix, text, helptext in (("archive", "archive", "Page %s archived.", "move to the archive"),
                                         ("reopen", "reopen", "Page %s reopened.", "bring back from the archive"),
                                         ("delete", None, "Page %s deleted.", "delete for good")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("target")
        s.set_defaults(run=_simple(suffix, text))
    s = sub.add_parser("check", help="check the service and the key")
    s.set_defaults(run=cmd_check)
    return p


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        return args.run(args)
    except NodError as err:
        print(str(err), file=sys.stderr)
        return err.code
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
