# Live Word Cloud (Classroom)

A tiny Python/Flask app for **live classroom word clouds**.

Designed for lectures:
- Students join from a QR code and submit words/short phrases.
- The lecturer screen updates live (Server‑Sent Events).
- **Teacher moderation queue**: new words must be approved before they appear.
- **English stopword + profanity filtering** to reduce noise.
- No database: sessions live in memory (fast + privacy-friendly).

---

## How it works (quick overview)

1. Open `/admin` and create a session (enter your question/prompt).
2. Open the **Lecturer View** (it shows a QR code + join link).
3. Students open the link (or scan QR) and submit words.
4. Submissions first go into a **Moderation Queue** on the lecturer screen.
5. You approve/reject words:
   - **Approve**: the word appears in the cloud (and future submissions of the same word skip the queue).
   - **Reject**: the word is blocked for the rest of the session.

---

## Install

Python 3.9+ recommended.

```bash
python -m venv .venv
# Windows:
#   .venv\Scripts\activate
# macOS/Linux:
#   source .venv/bin/activate

python -m pip install -r requirements.txt
```

---

## Run locally

```bash
python app.py
```

Open the Admin page printed in the terminal.

### Important network note (LAN use)

If you are running this on your laptop **inside a classroom**, students must be able to reach your laptop.

- Use the **LAN/Wi‑Fi IP** admin link printed in the terminal (e.g. `http://192.168.x.x:5000/admin`) so the QR code is reachable.
- Some campus Wi‑Fi networks block device‑to‑device traffic. If students cannot open the QR link:
  - use a phone hotspot, or
  - host the app online (see below).

---

## Online hosting (Render / Railway / etc.)

This app stores sessions **in memory**, so run a **single process**.

Recommended start command:

```bash
gunicorn app:app --worker-class gthread --workers 1 --threads 8 --bind 0.0.0.0:$PORT
```

More details are in `DEPLOYMENT.md`.

---

## Environment variables

These are useful when hosting online:

### `ADMIN_PASSWORD` (recommended online)

Protects the `/admin` page with HTTP Basic Auth.

- Set `ADMIN_PASSWORD` to something strong.
- When you open `/admin`, the browser will ask for a password.

### `COURSE_CODE` (student greeting)

If set, the student page shows:

> Thank you for attending `<COURSE_CODE>`.

Example:

```bash
export COURSE_CODE="ECON101"
```

### `PORT`, `HOST`

Local run defaults are:
- `HOST=0.0.0.0`
- `PORT=5000`

Render/Railway supply `PORT` automatically.

---

## Lecturer controls

On the Lecturer View:

- **Reset**: clears the word cloud counts + the pending moderation queue.
- **Export CSV**: downloads the approved word counts.
- **Close session**: ends the session (students can no longer submit).
- **Moderation Queue**:
  - Approve/reject individual words.
  - Approve all / reject all.

---

## Stopword + profanity filtering (English)

Filtering happens on the server **before** moderation:

- **Stopwords** are removed from submissions.
  - Example: `"the best part"` becomes `"best part"`.
  - If a submission becomes empty (e.g. `"the"`) the student gets an error.
- **Profanity** is blocked.
  - By default the app uses the `better-profanity` package.
  - If the dependency isn’t available, it falls back to a very small built‑in list.

To customize stopwords, edit `EN_STOPWORDS` in `app.py`.

---

## Development guide

Project structure:

```
live_wordcloud_app/
  app.py
  templates/
    admin.html
    join.html
    view.html
  requirements.txt
  DEPLOYMENT.md
```

Key concepts:

- **In-memory sessions**
  - `sessions` is a dict of `Session` objects.
  - Sessions expire automatically after `SESSION_TTL_SECONDS`.

- **Live updates (SSE)**
  - Lecturer page opens an `EventSource` connection to `/stream/<sid>`.
  - Every change calls `broadcast(session)` which pushes a JSON payload to all connected lecturer clients.

- **Moderation**
  - New words go into `Session.pending` until approved.
  - Approved words go into `Session.counts`.
  - Rejected words go into `Session.blocked`.

Debugging tips:

- Use the built-in state endpoint (admin-key required):
  - `/api/state/<sid>?k=<ADMIN_KEY>`
- If running behind a proxy (Render), `ProxyFix` is enabled to generate correct `https://...` join links.

---

## Credits

Developed by **Hanzhao Wang**.
