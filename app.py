\
#!/usr/bin/env python3
"""
Live Word Cloud (classroom)
- Students submit words via a QR-code link.
- Lecturer view updates in (near) real time via Server‑Sent Events (SSE).
- Teacher moderation queue: new words must be approved before they appear.
- English stopword + profanity filtering (server-side).
- No database; everything is kept in memory (good for a class session).

Run:
  python app.py
Then open the Admin page printed in the console.

Notes:
- Students must be on the same network as the computer running this app.
- For best results, open the Admin/Lecturer pages using your LAN IP (not localhost),
  so the generated QR code uses a reachable address.
"""

from __future__ import annotations

import base64
import io
import os
import re
import secrets
import string
import time
import threading
from functools import wraps
from collections import Counter, deque
from dataclasses import dataclass
from queue import Queue, Empty, Full
from typing import Any, Dict, Optional, Tuple

import qrcode
from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from werkzeug.middleware.proxy_fix import ProxyFix

# Optional profanity detection (recommended). If the dependency isn't installed,
# we fall back to a small built-in list.
try:
    from better_profanity import profanity as _better_profanity

    _better_profanity.load_censor_words()

    def contains_profanity(text: str) -> bool:
        return bool(_better_profanity.contains_profanity(text or ""))

except Exception:
    # A small fallback list (kept intentionally short and "general") so the
    # source code doesn't need to embed large or sensitive vocabularies.
    _PROFANITY = {
        "fuck",
        "fucking",
        "shit",
        "shitty",
        "bitch",
        "bastard",
        "asshole",
        "dick",
        "piss",
        "cunt",
        "motherfucker",
        "wtf",
    }

    _NONLETTERS = re.compile(r"[^a-z]+")

    def contains_profanity(text: str) -> bool:
        t = (text or "").lower()
        # Tokenize on whitespace; normalize each token to letters only.
        for tok in t.split():
            core = _NONLETTERS.sub("", tok)
            if core in _PROFANITY:
                return True
        return False

# ---------------------------
# Config
# ---------------------------

SESSION_TTL_SECONDS = 8 * 60 * 60  # auto-expire sessions after 8 hours
MAX_WORD_LEN = 40

# Basic anti-spam (per IP)
RATE_WINDOW_SECONDS = 60
MAX_SUBMISSIONS_PER_WINDOW = 20  # per IP per minute
MIN_SECONDS_BETWEEN_SUBMISSIONS = 1.0  # per IP

# How many distinct words we send to the teacher page (keep payload small)
MAX_WORDS_IN_PAYLOAD = 500

# How many pending (unapproved) words to include in the lecturer payload
MAX_PENDING_IN_PAYLOAD = 120

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no confusing chars like I/1/O/0

JOIN_CODE_LEN = 6  # student access code length (digits)
MAX_JOIN_CODE_LEN = 12  # max length for custom codes


# English stopwords (lightweight built-in list).
# Used to remove filler words ("the", "and", "to", ...) so the word cloud stays meaningful.
EN_STOPWORDS = {
    "a", "about", "above", "after", "again", "against", "all", "am", "an", "and", "any", "are",
    "as", "at", "be", "because", "been", "before", "being", "below", "between", "both", "but",
    "by", "can", "cannot", "could", "couldn't", "did", "didn't", "do", "does", "doesn't", "doing",
    "don't", "down", "during", "each", "few", "for", "from", "further", "had", "hadn't", "has",
    "hasn't", "have", "haven't", "having", "he", "he'd", "he'll", "he's", "her", "here", "here's",
    "hers", "herself", "him", "himself", "his", "how", "how's", "i", "i'd", "i'll", "i'm", "i've",
    "if", "in", "into", "is", "isn't", "it", "it's", "its", "itself", "let's", "me", "more", "most",
    "mustn't", "my", "myself", "no", "nor", "not", "of", "off", "on", "once", "only", "or", "other",
    "ought", "our", "ours", "ourselves", "out", "over", "own", "same", "shan't", "she", "she'd",
    "she'll", "she's", "should", "shouldn't", "so", "some", "such", "than", "that", "that's", "the",
    "their", "theirs", "them", "themselves", "then", "there", "there's", "these", "they", "they'd",
    "they'll", "they're", "they've", "this", "those", "through", "to", "too", "under", "until", "up",
    "very", "was", "wasn't", "we", "we'd", "we'll", "we're", "we've", "were", "weren't", "what",
    "what's", "when", "when's", "where", "where's", "which", "while", "who", "who's", "whom", "why",
    "why's", "with", "won't", "would", "wouldn't", "you", "you'd", "you'll", "you're", "you've",
    "your", "yours", "yourself", "yourselves",
    # Common classroom filler
    "ok", "okay", "yeah", "yes", "nope",
}



def _now() -> float:
    return time.time()


def make_session_id(length: int = 6) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def make_admin_key(length: int = 16) -> str:
    # URL-safe, reasonably short
    return secrets.token_urlsafe(length)[:length]


def make_join_code(length: int = JOIN_CODE_LEN) -> str:
    """Generate a short student access code (digits only; easy to type)."""
    return "".join(str(secrets.randbelow(10)) for _ in range(length))


def normalize_code(raw: str) -> str:
    """Normalize a code for comparison (strip spaces/hyphens, uppercase, limit length)."""
    c = (raw or "").strip().upper()
    # allow users to type with spaces or hyphens (e.g., 12 34-56)
    c = re.sub(r"[\s\-]+", "", c)
    if len(c) > MAX_JOIN_CODE_LEN:
        c = c[:MAX_JOIN_CODE_LEN]
    return c


def make_qr_data_uri(url: str) -> str:
    qr = qrcode.QRCode(
        version=2,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=3,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def sse_event(event: str, data: str) -> str:
    # SSE format: https://html.spec.whatwg.org/multipage/server-sent-events.html
    # data lines must not contain bare newlines; split if needed.
    lines = data.splitlines() or [""]
    msg = f"event: {event}\n"
    for ln in lines:
        msg += f"data: {ln}\n"
    msg += "\n"
    return msg


def clean_word(raw: str, *, lowercase: bool = True) -> str:
    w = (raw or "").strip()
    # Collapse internal whitespace
    w = " ".join(w.split())
    if lowercase:
        w = w.lower()
    # Remove some common punctuation at ends (keep internal punctuation)
    w = w.strip(".,;:!?\"'“”‘’()[]{}<>")
    if len(w) > MAX_WORD_LEN:
        w = w[:MAX_WORD_LEN]
    return w


_TOKEN_EDGE_STRIP = ".,;:!?\"'“”‘’()[]{}<>"


def remove_stopwords(phrase: str) -> str:
    """Remove English stopwords from a (lowercased) phrase.

    - If the input is a single stopword (e.g. "the"), the result becomes empty.
    - If the input is a short phrase, stopwords are removed token-by-token.
      Example: "the best part" -> "best part".
    """

    tokens = []
    for tok in (phrase or "").split():
        t = tok.strip(_TOKEN_EDGE_STRIP).lower()
        if not t:
            continue
        if t in EN_STOPWORDS:
            continue
        tokens.append(t)

    out = " ".join(tokens)
    if len(out) > MAX_WORD_LEN:
        out = out[:MAX_WORD_LEN]
    return out


def normalize_submission(raw: str) -> Tuple[str, Optional[str]]:
    """Return (normalized_word, error_message).

    Applies:
    - whitespace + punctuation trimming
    - English stopword filtering
    - profanity filtering
    """
    w = clean_word(raw, lowercase=True)
    if not w:
        return "", "Please enter a word."

    w = remove_stopwords(w)
    if not w:
        return "", "Please use a more specific word (common filler words are filtered)."

    if contains_profanity(w):
        return "", "Please use a different word."

    return w, None


@dataclass
class Session:
    session_id: str
    question: str
    created_at: float
    admin_key: str
    base_url: str
    join_code: str  # student access code

    counts: Counter

    # Moderation: new words go here until lecturer approves
    pending: Counter
    pending_last: Dict[str, float]  # word -> last submission time
    approved: set
    blocked: set

    lock: threading.Lock

    # Each subscriber gets their own queue so updates can be broadcast
    subscribers: set

    # Anti-spam
    rate: Dict[str, Dict[str, Any]]  # ip -> {"times": deque, "last": float}


sessions: Dict[str, Session] = {}

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)
app.config["JSON_SORT_KEYS"] = False




def site_admin_required(fn):
    """Optional global admin password for /admin routes (recommended when hosting publicly).

    Set env var ADMIN_PASSWORD on your host (Render/Railway/etc.).
    If ADMIN_PASSWORD is not set, /admin stays open (useful for local LAN use).
    """

    @wraps(fn)
    def wrapper(*args, **kwargs):
        pw = (os.environ.get("ADMIN_PASSWORD") or "").strip()
        if pw:
            auth = request.authorization
            # Accept any username; check password only.
            if not auth or not auth.password or not secrets.compare_digest(auth.password, pw):
                return Response(
                    "Unauthorized",
                    401,
                    {"WWW-Authenticate": 'Basic realm="Live Word Cloud Admin"'},
                )
        return fn(*args, **kwargs)

    return wrapper

def cleanup_sessions() -> None:
    """Remove sessions that have expired."""
    t = _now()
    expired = [sid for sid, s in sessions.items() if (t - s.created_at) > SESSION_TTL_SECONDS]
    for sid in expired:
        sessions.pop(sid, None)


def require_session(sid: str) -> Session:
    cleanup_sessions()
    s = sessions.get(sid)
    if not s:
        abort(404, description="Session not found (it may have expired).")
    return s


def require_admin(s: Session) -> None:
    k = request.args.get("k") or request.headers.get("X-Admin-Key") or request.form.get("k")
    if not k or k != s.admin_key:
        abort(403, description="Admin key missing/invalid.")


def session_payload(s: Session) -> Dict[str, Any]:
    """Build a compact payload for the UI."""
    # Sort by frequency desc, then word asc for stability
    items = sorted(s.counts.items(), key=lambda kv: (-kv[1], kv[0]))
    if len(items) > MAX_WORDS_IN_PAYLOAD:
        items = items[:MAX_WORDS_IN_PAYLOAD]

    pending_items = [
        {
            "word": w,
            "count": int(c),
            "last": float(s.pending_last.get(w, 0.0)),
        }
        for w, c in s.pending.items()
        if c > 0
    ]
    # Newest first, then bigger counts
    pending_items.sort(key=lambda d: (-d["last"], -d["count"], d["word"]))
    if len(pending_items) > MAX_PENDING_IN_PAYLOAD:
        pending_items = pending_items[:MAX_PENDING_IN_PAYLOAD]

    return {
        "session_id": s.session_id,
        "question": s.question,
        "counts": dict(items),
        "pending": pending_items,
        "pending_total": int(sum(s.pending.values())),
        "blocked_count": int(len(s.blocked)),
        "approved_count": int(len(s.approved)),
        "total_submissions": int(sum(s.counts.values())),
        "updated_at": _now(),
    }


def broadcast(s: Session) -> None:
    payload = session_payload(s)
    # Pre-serialize once
    import json

    data = json.dumps(payload, ensure_ascii=False)
    dead = []
    for q in list(s.subscribers):
        try:
            q.put_nowait(data)
        except Full:
            # Keep only the latest update
            try:
                _ = q.get_nowait()
            except Empty:
                pass
            try:
                q.put_nowait(data)
            except Full:
                pass
        except Exception:
            dead.append(q)
    for q in dead:
        s.subscribers.discard(q)


def check_rate_limit(s: Session, ip: str) -> Tuple[bool, str]:
    """Return (allowed, message)."""
    t = _now()
    rec = s.rate.get(ip)
    if rec is None:
        rec = {"times": deque(), "last": 0.0}
        s.rate[ip] = rec

    # Minimum delay between submissions
    if (t - rec["last"]) < MIN_SECONDS_BETWEEN_SUBMISSIONS:
        return False, "You're sending too fast—please wait a moment and try again."

    times: deque = rec["times"]
    # Drop old
    while times and (t - times[0]) > RATE_WINDOW_SECONDS:
        times.popleft()

    if len(times) >= MAX_SUBMISSIONS_PER_WINDOW:
        return False, "Rate limit reached—please wait a minute and try again."

    times.append(t)
    rec["last"] = t
    return True, ""


# ---------------------------
# Routes
# ---------------------------

@app.get("/")
def root():
    return redirect(url_for("admin"))


@app.get("/admin")
@site_admin_required
def admin():
    cleanup_sessions()
    # Show most recent first
    sess_list = sorted(sessions.values(), key=lambda s: s.created_at, reverse=True)
    return render_template("admin.html", sessions=sess_list)


@app.post("/admin/create")
@site_admin_required
def admin_create():
    cleanup_sessions()

    question = (request.form.get("question") or "").strip()
    if not question:
        return redirect(url_for("admin"))

    base_url = (request.form.get("base_url") or "").strip()
    if not base_url:
        # Use what the browser used to reach us (best chance it's reachable for students)
        base_url = request.url_root.rstrip("/")

    # Student access code (shown on lecturer screen; required on student devices)
    join_code = normalize_code(request.form.get("join_code") or "")
    if not join_code:
        join_code = make_join_code()

    sid = make_session_id()
    while sid in sessions:
        sid = make_session_id()

    admin_key = make_admin_key(16)

    s = Session(
        session_id=sid,
        question=question,
        created_at=_now(),
        admin_key=admin_key,
        base_url=base_url.rstrip("/"),
        join_code=join_code,
        counts=Counter(),
        pending=Counter(),
        pending_last={},
        approved=set(),
        blocked=set(),
        lock=threading.Lock(),
        subscribers=set(),
        rate={},
    )
    sessions[sid] = s

    return redirect(url_for("view", sid=sid, k=admin_key))


@app.get("/join/<sid>")
def join(sid: str):
    s = require_session(sid)
    join_url = f"{s.base_url}{url_for('join', sid=sid)}"
    course_code = (os.environ.get("COURSE_CODE") or "").strip()
    return render_template(
        "join.html",
        sid=sid,
        question=s.question,
        join_url=join_url,
        code_required=bool(s.join_code),
        course_code=course_code,
    )


@app.get("/view/<sid>")
def view(sid: str):
    s = require_session(sid)
    require_admin(s)

    join_url = f"{s.base_url}{url_for('join', sid=sid)}"
    qr_data_uri = make_qr_data_uri(join_url)
    view_url = f"{s.base_url}{url_for('view', sid=sid)}?k={s.admin_key}"

    return render_template(
        "view.html",
        sid=sid,
        question=s.question,
        join_url=join_url,
        join_code=s.join_code,
        view_url=view_url,
        qr_data_uri=qr_data_uri,
        admin_key=s.admin_key,
    )


@app.post("/api/submit/<sid>")
def api_submit(sid: str):
    s = require_session(sid)

    # Accept both JSON and form
    word = ""
    code_in = ""
    if request.is_json:
        data = request.get_json(silent=True) or {}
        word = str(data.get("word") or "")
        code_in = str(data.get("code") or data.get("join_code") or "")
    else:
        word = str(request.form.get("word") or "")
        code_in = str(request.form.get("code") or request.form.get("join_code") or "")

    ip = request.headers.get("X-Forwarded-For", request.remote_addr) or "unknown"

    word, err = normalize_submission(word)
    if err:
        return jsonify({"ok": False, "error": err}), 400

    # Check student access code (prevents strangers from submitting)
    if s.join_code:
        if not secrets.compare_digest(normalize_code(code_in), s.join_code):
            return jsonify({"ok": False, "error": "Invalid class code."}), 403

    # Lock session state so rate-limiting + moderation + counting is thread-safe
    with s.lock:
        # If lecturer rejected this word, block it.
        if word in s.blocked:
            return jsonify({"ok": False, "error": "This word is not allowed in this class."}), 403

        allowed, msg = check_rate_limit(s, ip)
        if not allowed:
            return jsonify({"ok": False, "error": msg}), 429

        # If word already approved, it goes straight into the cloud.
        if word in s.approved:
            s.counts[word] += 1
            broadcast(s)
            return jsonify({"ok": True, "queued": False})

        # Otherwise, queue it for lecturer approval.
        s.pending[word] += 1
        s.pending_last[word] = _now()
        broadcast(s)

    return jsonify({"ok": True, "queued": True})


def _get_word_param() -> str:
    """Read a 'word' parameter from JSON or form and normalize it."""
    if request.is_json:
        data = request.get_json(silent=True) or {}
        raw = str(data.get("word") or "")
    else:
        raw = str(request.form.get("word") or "")
    # Use the same normalization pipeline students use, but don't treat stopwords
    # as errors here: if teacher passes a word that is a stopword, we still
    # normalize it consistently.
    w = clean_word(raw, lowercase=True)
    w = remove_stopwords(w) or w
    return w


@app.post("/api/moderation/approve/<sid>")
def api_moderation_approve(sid: str):
    """Approve a pending word and move its pending count into the cloud."""
    s = require_session(sid)
    require_admin(s)
    w = _get_word_param()
    if not w:
        return jsonify({"ok": False, "error": "Missing word."}), 400

    with s.lock:
        n = int(s.pending.get(w, 0))
        if n > 0:
            s.pending.pop(w, None)
            s.pending_last.pop(w, None)
            s.counts[w] += n
        s.approved.add(w)
        s.blocked.discard(w)
        broadcast(s)

    return jsonify({"ok": True, "word": w, "moved": n})


@app.post("/api/moderation/reject/<sid>")
def api_moderation_reject(sid: str):
    """Reject a pending word (it will never appear on the cloud for this session)."""
    s = require_session(sid)
    require_admin(s)
    w = _get_word_param()
    if not w:
        return jsonify({"ok": False, "error": "Missing word."}), 400

    with s.lock:
        n = int(s.pending.get(w, 0))
        s.pending.pop(w, None)
        s.pending_last.pop(w, None)
        s.approved.discard(w)
        s.blocked.add(w)
        broadcast(s)

    return jsonify({"ok": True, "word": w, "removed": n})


@app.post("/api/moderation/approve_all/<sid>")
def api_moderation_approve_all(sid: str):
    s = require_session(sid)
    require_admin(s)

    with s.lock:
        moved = 0
        for w, c in list(s.pending.items()):
            c = int(c)
            if c <= 0:
                continue
            s.counts[w] += c
            s.approved.add(w)
            s.blocked.discard(w)
            moved += c
        s.pending = Counter()
        s.pending_last = {}
        broadcast(s)

    return jsonify({"ok": True, "moved": moved})


@app.post("/api/moderation/reject_all/<sid>")
def api_moderation_reject_all(sid: str):
    s = require_session(sid)
    require_admin(s)

    with s.lock:
        removed = 0
        for w, c in list(s.pending.items()):
            c = int(c)
            if c <= 0:
                continue
            s.approved.discard(w)
            s.blocked.add(w)
            removed += c
        s.pending = Counter()
        s.pending_last = {}
        broadcast(s)

    return jsonify({"ok": True, "removed": removed})



@app.post("/api/reset/<sid>")
def api_reset(sid: str):
    s = require_session(sid)
    require_admin(s)
    with s.lock:
        s.counts = Counter()
        s.pending = Counter()
        s.pending_last = {}
        s.rate = {}
        broadcast(s)
    return jsonify({"ok": True})


@app.post("/api/close/<sid>")
def api_close(sid: str):
    s = require_session(sid)
    require_admin(s)
    sessions.pop(sid, None)
    return jsonify({"ok": True})


@app.get("/api/state/<sid>")
def api_state(sid: str):
    """Optional: allow the UI to poll current state (handy for debugging)."""
    s = require_session(sid)
    require_admin(s)
    with s.lock:
        payload = session_payload(s)
    return jsonify(payload)


@app.get("/stream/<sid>")
def stream(sid: str):
    """Server-Sent Events stream for the lecturer view."""
    s = require_session(sid)
    require_admin(s)

    # One queue per connection
    q: Queue[str] = Queue(maxsize=10)
    s.subscribers.add(q)

    import json

    def gen():
        try:
            # Initial snapshot
            with s.lock:
                init = json.dumps(session_payload(s), ensure_ascii=False)
            yield sse_event("state", init)

            # Push updates
            while True:
                try:
                    data = q.get(timeout=15)
                    yield sse_event("update", data)
                except Empty:
                    # Keep-alive comment (prevents some proxies from timing out)
                    yield ": keep-alive\n\n"
        finally:
            s.subscribers.discard(q)

    headers = {
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
        # Helpful for some reverse proxies
        "Connection": "keep-alive",
    }
    return Response(gen(), mimetype="text/event-stream", headers=headers)


# ---------------------------
# Entry point
# ---------------------------

def _guess_lan_ip() -> Optional[str]:
    """Best-effort LAN IP guess (used only for printing help text)."""
    import socket

    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # Doesn't need to be reachable; we just want the chosen interface
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return None


if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "5000"))

    lan_ip = _guess_lan_ip()
    print("\nLive Word Cloud is running!")
    print(f"  Admin page (local):   http://127.0.0.1:{port}/admin")
    if lan_ip:
        print(f"  Admin page (LAN):     http://{lan_ip}:{port}/admin")
        print("  Tip: open the *LAN* link above so your QR codes work for students.\n")
    else:
        print("  Tip: open /admin using your computer's Wi‑Fi/LAN IP (not localhost) so QR codes work.\n")

    # threaded=True is important so student submissions don't block the SSE stream.
    app.run(host=host, port=port, threaded=True, debug=False)
