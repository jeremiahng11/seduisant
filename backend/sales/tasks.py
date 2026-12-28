import base64
import logging
import threading
import time
from datetime import timedelta

from celery import shared_task
from django.db import connection
from django.utils import timezone

log = logging.getLogger(__name__)
FALLBACK_AFTER = timedelta(seconds=20)     # if no worker has started a job by then, the API runs it itself
STUCK_AFTER = timedelta(minutes=45)
SILENT_AFTER = 300        # seconds without a progress beat: the runner has probably died (restart / out of memory)
MAX_ATTEMPTS = 2
LOCK_KEY = 7101           # pg advisory lock namespace: held by whoever is running a job


def _lock(job_id, take=True):
    """Session-level advisory lock held while a job runs. Postgres releases it if the process dies,
    so 'lock is free but the job says RUNNING' means the runner is gone."""
    with connection.cursor() as cur:
        if take:
            cur.execute("select pg_try_advisory_lock(%s, %s)", [LOCK_KEY, job_id])
            return cur.fetchone()[0]
        cur.execute("select pg_advisory_unlock(%s, %s)", [LOCK_KEY, job_id])


def _claim(job_id):
    """Atomically move a job from QUEUED to RUNNING. Only one runner (worker or fallback) can win."""
    from sales.models import ImportJob
    return ImportJob.objects.filter(pk=job_id, status=ImportJob.Status.QUEUED).update(
        status=ImportJob.Status.RUNNING, started_at=timezone.now()) == 1


def process(job_id):
    from sales import legacy
    from sales.models import ImportJob
    job = ImportJob.objects.get(pk=job_id)
    if not _lock(job_id):
        return                      # someone else is already running it
    try:
        _process(job, legacy, ImportJob)
    finally:
        try:
            _lock(job_id, take=False)
        except Exception:
            pass


def _process(job, legacy, ImportJob):
    job_id = job.pk
    set_progress(job_id, "Starting")
    try:
        files = [(f["name"], base64.b64decode(f["data"])) for f in job.files] + \
                [(name, _fetcher(pk), kind) for pk, name, kind in
                 job.uploads.order_by("pk").values_list("pk", "name", "kind")]
        reports = legacy.run_many(files, job.created_by, dry_run=job.dry_run,
                                  progress=lambda text: set_progress(job_id, text))
        job.status, job.result = ImportJob.Status.DONE, {"dry_run": job.dry_run, "reports": reports}
    except ValueError as e:
        job.status, job.error = ImportJob.Status.FAILED, str(e)
    except Exception as e:
        log.exception("import job %s failed", job_id)
        job.status, job.error = ImportJob.Status.FAILED, f"Something went wrong while importing ({type(e).__name__}). " \
                                                         "Nothing was saved. Please send this message to Rudra Tech."
    job.files = []
    job.finished_at = timezone.now()
    job.save(update_fields=["status", "result", "error", "files", "finished_at"])
    job.uploads.all().delete()
    set_progress(job_id, "")


def set_progress(job_id, text):
    """text=None just says 'still alive' and keeps the last message."""
    from django.core.cache import cache
    key = f"import-job:{job_id}:progress"
    try:
        if text is None:
            text = (cache.get(key) or {}).get("text", "")
        cache.set(key, {"text": text, "at": time.time()}, 3600)
    except Exception:
        pass


def _progress(job_id):
    from django.core.cache import cache
    try:
        v = cache.get(f"import-job:{job_id}:progress")
    except Exception:
        return None
    return v if isinstance(v, dict) else None


def get_progress(job_id):
    v = _progress(job_id)
    return v["text"] if v else ""


def _fetcher(pk):
    from sales.models import ImportFile
    return lambda: bytes(ImportFile.objects.values_list("data", flat=True).get(pk=pk))


@shared_task
def run_import_job(job_id):
    if _claim(job_id):
        process(job_id)


def _run_in_thread(job_id):
    try:
        process(job_id)
    finally:
        connection.close()


def start_here(job_id):
    """Run the job in this (API) process, in the background. The API servers have far more memory than the worker."""
    if _claim(job_id):
        from django.conf import settings
        if getattr(settings, "IMPORT_INLINE", False):       # tests
            process(job_id)
        else:
            threading.Thread(target=_run_in_thread, args=(job_id,), daemon=True).start()


def _runner_died(job, now):
    """No sign of life for a while, and nobody holds the job's lock."""
    p = _progress(job.pk)
    last = p["at"] if p else job.started_at.timestamp()
    if time.time() - last < SILENT_AFTER and (p or now - job.started_at < timedelta(seconds=SILENT_AFTER)):
        return False
    try:
        if not _lock(job.pk):
            return False            # still running somewhere
        _lock(job.pk, take=False)
    except Exception:
        return False
    return True


def nudge(job):
    """Called when the page checks on a job: start it here if no worker has, and give up on stuck ones."""
    from sales.models import ImportJob
    now = timezone.now()
    if job.status == ImportJob.Status.QUEUED and now - job.created_at > FALLBACK_AFTER:
        log.warning("import job %s not picked up by a worker; running it in the API process", job.pk)
        start_here(job.pk)
    elif job.status == ImportJob.Status.RUNNING and job.started_at and _runner_died(job, now):
        if job.attempts + 1 < MAX_ATTEMPTS and job.uploads.exists():
            log.warning("import job %s: its runner stopped; starting it again here", job.pk)
            if ImportJob.objects.filter(pk=job.pk, status=ImportJob.Status.RUNNING).update(
                    status=ImportJob.Status.QUEUED, attempts=job.attempts + 1):
                set_progress(job.pk, "The server restarted; starting again")
                start_here(job.pk)
            return
        job.uploads.all().delete()
        ImportJob.objects.filter(pk=job.pk, status=ImportJob.Status.RUNNING).update(
            status=ImportJob.Status.FAILED, files=[], finished_at=now,
            error="The import stopped twice before finishing (the server ran out of memory or restarted), so "
                  "nothing was saved. Try importing in two rounds: the client and balance reports first, then the "
                  "history reports. If it happens again, please tell Rudra Tech.")
    elif job.status == ImportJob.Status.RUNNING and job.started_at and now - job.started_at > STUCK_AFTER:
        job.uploads.all().delete()
        ImportJob.objects.filter(pk=job.pk, status=ImportJob.Status.RUNNING).update(
            status=ImportJob.Status.FAILED, files=[], finished_at=now,
            error="The import stopped before finishing (the server restarted), so nothing was saved. Please try again.")


@shared_task
def refresh_einvoices():
    """Every 10 minutes: ask LHDN about e-Invoices still being checked."""
    from sales.einvoice import refresh_pending
    return refresh_pending()
