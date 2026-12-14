"""Gunicorn: several worker processes, each with a thread pool (gthread).

Concurrency per instance = workers × threads. Defaults suit a 1 CPU / 2 GB Render instance:
3 workers × 8 threads = 24 requests in flight per instance; add instances to scale out.
"""
import multiprocessing
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"
workers = int(os.environ.get("WEB_CONCURRENCY", max(2, min(4, multiprocessing.cpu_count() * 2 + 1))))
threads = int(os.environ.get("GUNICORN_THREADS", 8))
worker_class = "gthread"
timeout = 30
graceful_timeout = 20
keepalive = 5
max_requests = 2000          # recycle workers to keep memory flat
max_requests_jitter = 200
preload_app = True
accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("LOG_LEVEL", "info").lower()
