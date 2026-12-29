#!/usr/bin/env python3
"""nod.py: command line for decision pages on your nod service

    nod.py publish <data.json> [--id ID] [--chat TEXT]
    nod.py answers <id|data.json> [--save-images DIR] [--json]
    nod.py wait    <id|data.json> [--hours 2]
    nod.py reply   <id|data.json> <chat|note> <text|->
    nod.py list    [--status open|archived|all] [--json]
    nod.py archive <id|data.json>
    nod.py reopen  <id|data.json>
    nod.py delete  <id|data.json>
    nod.py preferences <project>
    nod.py check

Python 3.9+, standard library only; works on Linux, macOS and Windows
(on Windows run it as `python nod.py ...` or `py -3 nod.py ...`).

Settings: the service address is NOD_URL, else the `nod_url:` line of the user
profile ~/.config/nod/profile.md (created by the skill `nod:setup`); there is no
built-in default. The key is read from NOD_KEY,
else from the file NOD_KEY_FILE, else ~/.config/nod/key (Windows: %USERPROFILE%\\.config\\nod\\key).
NOD_AGENT names an agent that is not Claude Code (codex): it adapts the hints on waiting.
The key is never printed. Without a key requests go without the header (a network
proxy of a cloud environment may add it).

Exit codes: 0 done, 1 error, 2 bad usage / data, 3 `wait` ran out of time,
4 `wait` got a message in the page chat (or a question in an old mini-thread), 5 `wait` got "Show more" on one question.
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
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

ID_RE = re.compile(r"[A-Za-z0-9_-]{1,60}")
IMAGE_EXT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
             ".webp": "image/webp", ".svg": "image/svg+xml",
             ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".m4a": "audio/mp4", ".wav": "audio/wav",
             ".mp4": "video/mp4", ".webm": "video/webm"}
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
    if os.environ.get("NOD_KEY_FILE", "").strip():
        return pathlib.Path(os.environ["NOD_KEY_FILE"].strip())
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

QTYPES = ("choice", "multi", "number", "triage", "text", "layout")
VERDICTS = ("take", "later", "no")
VERDICT_LABEL = {"take": "take", "later": "later", "no": "no", None: "no decision"}


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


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
        qtype = q.get("type", "choice")
        options = q.get("options")
        if qtype not in QTYPES:
            errors.append("Question %s has an unknown type %r (allowed: %s)" % (qid, qtype, ", ".join(QTYPES)))
        elif qtype == "choice" and options:
            recs = [o for o in options if isinstance(o, dict) and o.get("recommended")]
            if len(recs) != 1:
                warnings.append("question %s has the \"recommended\" mark on %d options (exactly one is needed)"
                                % (qid, len(recs)))
        elif qtype == "multi":
            if not options:
                errors.append("Question %s with checkboxes (multi) has no options" % qid)
            elif not any(isinstance(o, dict) and o.get("recommended") for o in options):
                warnings.append("question %s with checkboxes has no \"recommended\" option" % qid)
        elif qtype == "number":
            spec = q.get("number")
            if not isinstance(spec, dict) or not _is_num(spec.get("min")) or not _is_num(spec.get("max")) \
                    or spec["min"] >= spec["max"]:
                errors.append("Question %s needs number: {min, max, step, unit, presets}, min less than max" % qid)
            else:
                recs = [p for p in spec.get("presets") or [] if isinstance(p, dict) and p.get("recommended")]
                if len(recs) != 1:
                    warnings.append("question %s has the \"recommended\" mark on %d number presets (exactly one is needed)"
                                    % (qid, len(recs)))
        elif qtype == "triage":
            items = q.get("items")
            if not isinstance(items, list) or not items:
                errors.append("Question %s (list triage) needs a list items [{id, label, desc, recommended}]" % qid)
            else:
                ids = [it.get("id") for it in items if isinstance(it, dict)]
                if len(ids) != len(items) or len(set(ids)) != len(ids) or not all(
                        isinstance(i, str) and ID_RE.fullmatch(i) for i in ids):
                    errors.append("The items of question %s need unique ids of Latin letters, digits, - and _" % qid)
                bad_rec = [it.get("id") for it in items if isinstance(it, dict)
                           and it.get("recommended") not in (None,) + VERDICTS]
                if bad_rec:
                    errors.append("recommended of items %s of question %s: take, later or no" % (bad_rec, qid))
                if any(isinstance(it, dict) and not it.get("recommended") for it in items):
                    warnings.append("question %s: not every item has recommended (take, later or no)" % qid)
        elif qtype == "text":
            if not isinstance(q.get("draft"), str) or not q["draft"].strip():
                errors.append("Question %s (text edit) needs draft, the text to edit" % qid)
        elif qtype == "layout":
            lay = q.get("layout")
            items = lay.get("items") if isinstance(lay, dict) else None
            if not isinstance(lay, dict) or not lay.get("image") or not isinstance(items, list) or not items:
                errors.append("Question %s needs layout: {image, items: [{id, label, x, y}]}" % qid)
            elif not all(isinstance(it, dict) and isinstance(it.get("id"), str) and ID_RE.fullmatch(it["id"])
                         and it.get("label") and all(_is_num(it.get(k)) and 0 <= it[k] <= 1 for k in ("x", "y"))
                         for it in items) or len({it.get("id") for it in items}) != len(items):
                errors.append("Layout items of question %s: a unique id, label, x and y from 0 to 1 (share of width and height)"
                              % qid)
        for flag in ("rate", "again"):
            if q.get(flag) and (qtype not in ("choice", "multi") or not options):
                errors.append("%s works only on a question with options (choice or multi): %s" % (flag, qid))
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
            for key in ("image", "audio", "video"):
                if isinstance(opt, dict) and opt.get(key):
                    refs.append((opt, key))
        for m in block.get("media") or []:
            if not isinstance(m, dict):
                raise NodError("media must be a list of objects {src, caption}", 2)
            refs.append((m, "src"))
        layout = block.get("layout")
        if isinstance(layout, dict) and layout.get("image"):
            refs.append((layout, "image"))
        number = block.get("number")
        for pv in (number.get("previews") or []) if isinstance(number, dict) else []:
            if isinstance(pv, dict) and pv.get("image"):
                refs.append((pv, "image"))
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
                raise NodError("Images, audio and video weigh more than 30 MB. Shrink them.", 2)
            blobs[canon] = blob
        found.append((holder, key, canon))
    names = asset_names(sorted(blobs))
    for holder, key, canon in found:
        holder[key] = names[canon]
    return {names[c]: base64.b64encode(b).decode("ascii") for c, b in blobs.items()}


# ---------------------------------------------------------------- answers text

def _word_for(n, one, many):
    return one if n == 1 else many


def _text_changes(old, new):
    """Word-level edits as readable lines: "was" -> "now", added, removed."""
    import difflib
    a, b = re.split(r"(\s+)", old), re.split(r"(\s+)", new)
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        was, now = "".join(a[i1:i2]).strip(), "".join(b[j1:j2]).strip()
        if op == "replace" and (was or now):
            out.append("\"%s\" -> \"%s\"" % (was, now) if was and now else ("added \"%s\"" % now if now else "removed \"%s\"" % was))
        elif op == "delete" and was:
            out.append("removed \"%s\"" % was)
        elif op == "insert" and now:
            out.append("added \"%s\"" % now)
    return out


def _direction(dx, dy):
    parts = []
    if abs(dy) >= 0.03:
        parts.append("lower" if dy > 0 else "higher")
    if abs(dx) >= 0.03:
        parts.append("to the right" if dx > 0 else "to the left")
    return " and ".join(parts) or "moved slightly"


def _answer_lines(q, ans):
    """The answer lines of one question, by its format."""
    out = []
    via = " (accepted with the recommendations button)" if ans.get("via") == "accept-all" else ""
    qtype = q.get("type") or ("multi" if "choices" in ans else "triage" if "items" in ans
                              else "number" if "value" in ans else "text" if "text" in ans
                              else "layout" if "positions" in ans else "choice")
    inputs = ans.get("inputs") or {}
    if qtype == "multi":
        picked = ans.get("choices") or []
        out.append("    Choice (several): " + ("; ".join(picked) if picked else "nothing checked") + via)
    elif qtype == "number":
        if ans.get("value") is not None:
            unit = q.get("unit") or (q.get("number") or {}).get("unit") or ""
            if isinstance(unit, list) and len(unit) == 2:
                v = ans["value"]
                unit = _word_for(abs(int(v)), *unit) if float(v).is_integer() else unit[1]
            out.append("    Number: %s%s%s" % (ans["value"], " " + str(unit) if unit else "", via))
    elif qtype == "triage":
        items = ans.get("items") or {}
        listed = [it for it in q.get("items") or [] if isinstance(it, dict)]
        names = {it.get("id"): it.get("label") or it.get("id") for it in listed}
        order = [it.get("id") for it in listed] + [k for k in items if k not in names]
        out.append("    List triage%s:" % via)
        for iid in order:
            it = items.get(iid) or {}
            line = "      %s: %s" % (VERDICT_LABEL.get(it.get("verdict"), it.get("verdict")), names.get(iid, iid))
            if it.get("note"):
                line += " (note: %s)" % it["note"]
            out.append(line)
    elif qtype == "text":
        draft = q.get("draft") or ""
        text = ans.get("text")
        if isinstance(text, str):
            changes = _text_changes(draft, text) if draft else []
            out.append("    Text edit%s: %s" % (via, "%d %s" % (len(changes), _word_for(len(changes), "change", "changes"))
                                                if changes else "no edits, the draft is accepted"))
            for change in changes:
                out.append("      " + change)
            if changes or not draft:
                out.append("    Final text:\n        " + _indent(text, "        "))
    elif qtype == "layout":
        start = {it.get("id"): it for it in q.get("items") or [] if isinstance(it, dict)}
        pos = ans.get("positions") or {}
        out.append("    Placement%s (x, y: share of the picture width and height from the top left corner):" % via)
        for iid in list(start) + [k for k in pos if k not in start]:
            it, p = start.get(iid) or {}, pos.get(iid) or {}
            name = it.get("label") or iid
            if not p or (p.get("x"), p.get("y")) == (it.get("x"), it.get("y")):
                out.append("      %s: not moved" % name)
            elif "x" in it:
                out.append("      %s: (%.2f, %.2f) -> (%.2f, %.2f), %s" % (name, it["x"], it["y"], p["x"], p["y"],
                                                                         _direction(p["x"] - it["x"], p["y"] - it["y"])))
            else:
                out.append("      %s: (%.2f, %.2f)" % (name, p["x"], p["y"]))
    elif ans.get("choice"):
        out.append("    Choice: " + str(ans["choice"]) + via)
    ratings = ans.get("ratings") or {}
    if ratings:
        ups = [k for k, v in ratings.items() if v == "up"]
        downs = [k for k, v in ratings.items() if v == "down"]
        out.append("    Ratings: " + "; ".join((["👍 keep: " + ", ".join(ups)] if ups else [])
                                            + (["👎 drop: " + ", ".join(downs)] if downs else [])))
    picked = set(ans.get("choices") or []) | {ans.get("choice")}
    for label, text in inputs.items():
        if text:
            out.append("    Field in option \"%s\": %s%s" % (label, text, "" if label in picked else " (option not chosen)"))
    return out


def _indent(text, pad="    "):
    return ("\n" + pad).join(str(text).split("\n"))


def render_answers(resp, questions=None, saved=None):
    """Readable text of the answers response. `saved`: {qid: [paths]}."""
    saved = saved or {}
    qs = questions or resp.get("questions") or (resp.get("data") or {}).get("questions") or []
    qs = [q for q in qs if isinstance(q, dict)]
    titles = {q.get("id"): (n, q.get("title") or "") for n, q in enumerate(qs, 1)}
    qinfo = {q.get("id"): q for q in qs}
    for q in resp.get("questions") or []:  # the server's summary fills what a local data.json lacks
        if isinstance(q, dict) and q.get("id") in qinfo:
            qinfo[q["id"]] = dict(q, **qinfo[q["id"]])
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
        if not isinstance(ans, dict) or not (ans.get("choice") or ans.get("note") or ans.get("images")
                                             or ans.get("items") or ans.get("value") is not None):
            out.append("    No answer")
            out.append("")
            continue
        out.extend(_answer_lines(qinfo.get(qid) or {}, ans))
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
                for path in saved.get("drawing-" + str(note.get("id")), []):
                    out.append("      " + path)
        out.append("")

    chat = resp.get("chat") or []
    if chat:
        out.append("Chat on the page (read it before starting work):")
        out.extend(_chat_lines(chat, saved=saved))
        if pending_chat(chat):
            out.append("  UNANSWERED MESSAGE: answer with reply <id> chat")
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
            if ev.get("again"):
                out.append("    %s: \"Show more\" on question [%s]%s (version %s)" % (
                    ev.get("at"), ev["again"], ": " + ev["text"] if ev.get("text") else "", ev.get("version")))
                continue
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


def _where(note):
    target = note.get("target") or {}
    if target.get("kind") == "image":
        where = "picture " + str(target.get("src"))
        if target.get("context"):
            where += " · " + str(target["context"])
        if target.get("drawing"):
            return where + " · drawing " + str(note.get("id")) + " (--save-images DIR)"
        try:
            return where + ", position (%d%%, %d%%)" % (round(float(target["x"]) * 100), round(float(target["y"]) * 100))
        except (KeyError, TypeError, ValueError):
            return where
    return "\"%s\"" % str(target.get("quote") or "").replace("\n", " ")


def _thread_messages(note):
    """Messages of a mini-thread without the first one, when it only repeats the note text."""
    return [m for m in (note.get("thread") or []) if isinstance(m, dict) and not m.get("first")]


def pending_ask(note):
    """The last message is a question of the user that nobody answered yet."""
    thread = [m for m in (note.get("thread") or []) if isinstance(m, dict)]
    return bool(thread) and thread[-1].get("who") == "user" and bool(thread[-1].get("ask"))


def _message_lines(note, pad):
    out = []
    for m in _thread_messages(note):
        who = "Claude" if m.get("who") == "claude" else "User"
        out.append("%s%s: %s" % (pad, who, _indent(m.get("text", ""), pad + "    ")))
    return out


def _note_line(note):
    label = LABELS.get(note.get("label"))
    line = _where(note) + (" [%s]" % label if label else "")
    if note.get("text"):
        line += ": " + _indent(note["text"], "        ")
    if note.get("thread"):
        line += "\n" + "\n".join(["        (mini-thread, note %s)" % note.get("id")] + _message_lines(note, "        "))
        if pending_ask(note):
            line += "\n        UNANSWERED QUESTION: answer it with the reply command (see the skill)"
    return line


CHAT_ID = "0" * 12  # reserved note id of the page chat


def pending_chat(chat):
    """Messages of the user in the page chat after the last reply."""
    out = []
    for m in chat or []:
        if isinstance(m, dict):
            out = out + [m] if m.get("who") == "user" else []
    return out


def _chat_lines(messages, first=None, saved=None):
    out = []
    for m in messages or []:
        if not isinstance(m, dict):
            continue
        who = "Claude" if m.get("who") == "claude" else "User"
        if m.get("change"):
            who += " (page changed, version %s)" % m["change"].get("version")
        place = " [about: %s]" % _where(m) if m.get("target") else ""
        if m.get("label"):
            place += " [%s]" % LABELS.get(m["label"], m["label"])
        images = m.get("images") or []
        if images:
            place += " [pictures: %d]" % len(images)
        mark = "  <- new" if first is not None and (m.get("ask") or 0) >= first else ""
        out.append("  %s%s: %s%s" % (who, place, _indent(m.get("text", ""), "      "), mark))
        out.extend("      file: " + path for path in (saved or {}).get("chat-" + str(m.get("id")), []))
    return out


def _chat_pictures(page_id, ask):
    """Saves the pictures of the new chat messages, so the agent sees them at once. A failure never hides the message."""
    new = [m for m in ask.get("thread") or [] if isinstance(m, dict) and m.get("images")
           and (m.get("ask") or 0) >= (ask.get("first") or 0)]
    if not new:
        return None, []
    try:
        saved = save_images({"chat": new}, page_id, tempfile.mkdtemp(prefix="nod-chat-"))
        return saved, ["", "Open each picture file (Read) before answering, then delete its folder."]
    except (NodError, OSError) as err:
        return None, ["", "The pictures did not download (%s). Try: %s answers %s --save-images <folder>" % (
            err, _self_command(), page_id)]


def render_chat(page_id, ask):
    """New messages in the chat of the page (exit code 4 of `wait`)."""
    cmd = _self_command()
    saved, hint = _chat_pictures(page_id, ask)
    lines = _chat_lines(ask.get("thread"), ask.get("first"), saved) + hint
    return "\n".join(["CHAT MESSAGE on page %s" % page_id] + lines + [
        "", "Answer in the page chat, briefly, without a message in the main chat:",
        '  %s reply %s chat "answer text"' % (cmd, page_id),
        "If the user asks to change the page (add an option, rewrite a question): edit its data.json and instead of reply run",
        '  %s publish <data.json> --chat "what changed"' % cmd,
        "Start no other work because of a message. Then do what the command prints (usually run wait again)."])


def render_ask(page_id, ask):
    """What the session sees when the user asks something inside a mini-thread (exit code 4 of `wait`)."""
    if ask.get("chat"):
        return render_chat(page_id, ask)
    out = ["QUESTION in a mini-thread (page %s, note %s)" % (page_id, ask.get("note_id")),
           "About: " + _where(ask)]
    if ask.get("label"):
        out[-1] += " [%s]" % LABELS.get(ask["label"], ask["label"])
    for m in ask.get("thread") or []:
        if not isinstance(m, dict):
            continue
        who = "Claude" if m.get("who") == "claude" else "User"
        mark = "  <- question" if m.get("ask") == ask.get("seq") else ""
        out.append("  %s: %s%s" % (who, _indent(m.get("text", ""), "      "), mark))
    out += ["", "Answer briefly and to the point, without working on the page and without a message in the main chat:",
            '  %s reply %s %s "answer text"' % (_self_command(), page_id, ask.get("note_id")),
            "then do what reply prints (usually run wait again)."]
    return "\n".join(out)


def save_images(resp, page_id, folder):
    """Downloads every screenshot of the answers. Returns {qid: [paths]}."""
    folder = pathlib.Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    saved = {}
    entries = list((resp.get("answers") or {}).items())
    for note in (resp.get("notes") or []) + (resp.get("chat") or []):
        drawing = (note.get("target") or {}).get("drawing")
        if drawing:
            entries.append(("drawing-" + str(note["id"]), {"images": [drawing]}))
    entries += [("chat-" + str(m.get("id")), m) for m in resp.get("chat") or [] if m.get("images")]
    for qid, ans in entries:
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
    env = os.environ
    sid = env.get("CLAUDE_CODE_SESSION_ID") or env.get("CODEX_THREAD_ID") or env.get("NOD_AGENT") or ""
    sid = re.sub(r"[^A-Za-z0-9_.:-]", "", sid)[:100]
    return "&reader=" + sid if sid else ""


def fetch_answers(page_id):
    q = reader_query()
    return api("GET", "/pages/%s/answers%s" % (page_id, "?" + q[1:] if q else ""))[1] or {}


# ---------------------------------------------------------------- commands

def _self_command():
    exe = "python" if os.name == "nt" else "python3"
    return '%s "%s"' % (exe, pathlib.Path(__file__).resolve())


# How an agent waits when it is not Claude Code (NOD_AGENT).
WAIT_HOW = {"codex": "and poll the command until it ends"}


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
    if args.chat is not None:
        if not page_id:
            raise NodError("--chat: only for a page that already exists", 2)
        if not args.chat.strip():
            raise NodError("--chat: say what changed", 2)
        body["chat"] = args.chat.strip()
    if not page_id:
        body["screen"] = True
    _, resp, _ = api("POST", "/pages", body, timeout=120)
    resp = resp or {}
    if resp.get("omitted"):
        print("Omitted (context, not permission): " + json.dumps(resp["omitted"],ensure_ascii=False))
    if resp.get("no_page"):
        print("NO_PAGE: no new questions. Do not run wait. Nothing new was approved.")
        return 0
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
    print("Page created." if resp.get("created") else "Page updated (answers to unchanged questions kept).")
    if session and session.get("kind") == "projects":
        n = len([q for q in (data.get("questions") or []) if isinstance(q, dict)])
        n -= len(resp.get("omitted", []))
        print("For the reply in the thread: Your answer is needed: %s, %d %s, %s" % (
            data.get("title"), n, _plural(n), resp.get("url")))
    if args.chat is not None:
        print("The user sees the change in the page chat, do not send the link. Run again at once %s:" % WAIT_HOW.get(
            os.environ.get("NOD_AGENT", ""), "in the background (Bash, run_in_background: true, timeout: 7200000)"))
        print("  %s wait %s" % (_self_command(), new_id))
        return 0
    print("Give the user the link in chat, then run %s:" % WAIT_HOW.get(
        os.environ.get("NOD_AGENT", ""), "in the background (Bash, run_in_background: true, timeout: 7200000)"))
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


def all_answered(resp):
    """The user pressed "Done" on this version and no question is left: nothing more to wait for."""
    pressed = resp["submitted"] if "submitted" in resp else [ev for ev in resp.get("done") or [] if not ev.get("again")]
    return bool(pressed) and bool(resp.get("total")) and resp.get("answered") == resp.get("total")


def _next_step(page_id, resp):
    if all_answered(resp):
        return "Everything is answered: do not run wait on this page again. New questions come in the chat with you."
    return "The page still waits for answers. Run again in the background at once: %s wait %s" % (_self_command(), page_id)


def _print_done(page_id, data_path, since=None):
    """Reads the answers (marks the done events as read) and prints the report. Returns the exit code:
    0 for "DONE", 5 when the new events are only "Show more" (a new round of one question)."""
    full = fetch_answers(page_id)
    new = (full.get("done") or [])[since:] if since is not None else []
    if "submitted" in full:
        new = [ev for ev in new if ev.get("version") == full.get("version")]
        if not full["submitted"] and not (new and new[-1].get("again")):
            print("This version is not confirmed yet. Run wait again.", file=sys.stderr)
            return 3
        if new and new[-1].get("again"):
            new = [new[-1]]
    again = [ev for ev in new if ev.get("again")]
    if again and len(again) == len(new):
        print("ANOTHER ROUND")
        for ev in again:
            print("Question [%s]: the user asks for new options.%s" % (
                ev["again"], " What to change: " + ev["text"] if ev.get("text") else ""))
        print("Make a new round: keep the options rated 👍, drop the ones rated 👎, add new ones; publish the same "
              "data.json (same question id) and run wait again. The other questions of the page wait for \"Done\".")
        print()
        print(render_answers(full, local_questions(data_path)))
        return 5
    print("DONE")
    print(render_answers(full, local_questions(data_path)))
    print("\n" + _next_step(page_id, full))
    return 0


def cmd_wait(args):
    """Waits for "Done" (exit 0), a question in a mini-thread (exit 4) or "Show more" (exit 5); 3 on timeout."""
    page_id, data_path = resolve_target(args.target)
    deadline = time.monotonic() + args.hours * 3600
    limit = "%g h" % args.hours
    since, asks, delay = None, None, 2
    # Start with a peek: a "Done" pressed before we started (and not yet read) is reported at once.
    while since is None and time.monotonic() < deadline:
        try:
            peek = api("GET", "/pages/%s/answers?peek=1&claim=1%s" % (page_id, reader_query()))[1] or {}
            done = peek.get("done") or []
            if len(done) > peek.get("done_read", len(done)):
                return _print_done(page_id, data_path, peek.get("done_read"))
            since = len(done)
            asks = peek.get("asks_read")  # None: an old server without mini-threads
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
            query = "since=%d&timeout=%d%s" % (since, poll, reader_query())
            if asks is not None:
                query += "&asks=%d" % asks
            status, payload, _ = api("GET", "/pages/%s/wait?%s" % (page_id, query), timeout=poll + 15)
            if status == 200:
                if isinstance(payload, dict) and payload.get("done"):
                    return _print_done(page_id, data_path, since)
                if isinstance(payload, dict) and payload.get("asks"):
                    print("\n\n".join(render_ask(page_id, dict(a)) for a in payload["asks"]))
                    return 4
                if isinstance(payload, dict) and "done" not in payload:
                    continue  # nothing real in the answer: poll again
                return _print_done(page_id, data_path, since)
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


def cmd_reply(args):
    page_id, _ = resolve_target(args.target)
    text = sys.stdin.read() if args.text == "-" else args.text
    text = (text or "").strip()
    if not text:
        raise NodError("Empty answer.")
    note = CHAT_ID if args.note == "chat" else args.note
    if not re.fullmatch(r"[0-9a-f]{12}", note):
        raise NodError("Bad note id: %s (it is printed in the question and in \"answers\")." % args.note)
    api("POST", "/pages/%s/notes/%s/messages" % (page_id, note), {"text": text})
    try:
        state = api("GET", "/pages/%s/answers?peek=1" % page_id)[1] or {}
    except NodError:
        state = {}  # the reply is already sent; when in doubt, keep listening
    print("Answer sent. " + _next_step(page_id, state))
    return 0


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


def cmd_preferences(args):
    project = args.project.strip()
    if not project or len(project) > 250:
        raise NodError("A project name of up to 250 characters is required", 2)
    result = api("GET", "/preferences?" + urllib.parse.urlencode({"project":project}))[1]
    if not result.get("pilot"):
        print("classic")
        return 0
    # Keep agent context small. Never cut a preference in the middle.
    settings = {k:result[k] for k in ("level","mode","preferences") if result.get(k)}
    memory = result.get("memory", [])
    selected = []
    remaining = 1200
    for text in memory:
        if len(text) > remaining:
            break
        selected.append(text)
        remaining -= len(text)
        if len(selected) == 8:
            break
    if selected:
        settings["memory"] = selected
    if len(selected) < len(memory):
        settings["other_preferences"] = len(memory) - len(selected)
    print(json.dumps(settings,ensure_ascii=False,separators=(",",":")))
    return 0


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
    s.add_argument("--chat", metavar="TEXT", help="say in the page chat what changed in this version")
    s.add_argument("--thread", metavar="URL", help="thread link (https://claude.ai/...); remembered in .nod-thread")
    s.add_argument("--thread-title", metavar="TEXT", help="thread title (optional)")
    s.set_defaults(run=cmd_publish)
    s = sub.add_parser("answers", help="read the answers")
    s.add_argument("target")
    s.add_argument("--save-images", metavar="DIR")
    s.add_argument("--json", action="store_true")
    s.set_defaults(run=cmd_answers)
    s = sub.add_parser("wait", help="wait for \"Done\" or a question in a mini-thread (run it in the background; exit 4: a question, 5: \"Show more\")")
    s.add_argument("target")
    s.add_argument("--hours", type=float, default=2.0)
    s.set_defaults(run=cmd_wait)
    s = sub.add_parser("reply", help="answer in the mini-thread of a note (after exit 4 of wait)")
    s.add_argument("target")
    s.add_argument("note", help="note id")
    s.add_argument("text", help="answer text or - (read from stdin)")
    s.set_defaults(run=cmd_reply)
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
    s = sub.add_parser("preferences", help="settings and confirmed memory of a project")
    s.add_argument("project")
    s.set_defaults(run=cmd_preferences)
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
