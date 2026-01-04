# Deployment notes (online hosting)

This app keeps sessions and word counts **in memory**, so you must run it as a **single process**
(Gunicorn workers = 1). Use threads for concurrency.

Recommended Gunicorn command:

```bash
gunicorn app:app --worker-class gthread --workers 1 --threads 8 --bind 0.0.0.0:$PORT
```

If you deploy behind a reverse proxy / HTTPS terminator (Render, Railway, etc.),
`ProxyFix` is enabled in `app.py` so the app can generate correct `https://...` QR links.

## Render

- Build command: `pip install -r requirements.txt`
- Start command: see Gunicorn command above
- Open: `https://<your-app>.onrender.com/admin`

## Railway

Railway can read the included `Procfile` or you can set the start command to the Gunicorn command above.


## Admin page protection (recommended)

When hosting publicly, set an environment variable `ADMIN_PASSWORD`.
Then visiting `/admin` will prompt for a password (HTTP Basic Auth).

- Username: anything (ignored)
- Password: the value of `ADMIN_PASSWORD`


## Course code greeting (optional)

Set environment variable `COURSE_CODE` if you want the student page to display:

> Thank you for attending <COURSE_CODE>.

Example:

```bash
COURSE_CODE=ECON101
```
