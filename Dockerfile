# Optional: container build for Fly.io / other Docker hosts
FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Most platforms set $PORT. Default to 8000 for local docker runs.
ENV PORT=8000
EXPOSE 8000

# Use 1 worker because this app keeps state in memory.
# Use threads so the SSE stream can stay open while handling student posts.
CMD gunicorn app:app --worker-class gthread --workers 1 --threads 8 --bind 0.0.0.0:${PORT}
