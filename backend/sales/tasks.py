import base64
import logging
import threading
from datetime import timedelta

from celery import shared_task
from django.db import connection
from django.utils import timezone

log = logging.getLogger(__name__)
FALLBACK_AFTER = timedelta(seconds=20)     # if no worker has started a job by then, the API runs it itself
STUCK_AFTER = timedelta(minutes=45)


def _claim(job_id):
    """Atomically move a job from QUEUED to RUNNING. Only one runner (worker or fallback) can win."""
    from sales.models import ImportJob
    return ImportJob.objects.filter(pk=job_id, status=ImportJob.Status.QUEUED).update(
        status=ImportJob.Status.RUNNING, started_at=timezone.now()) == 1


def process(job_id):
    from sales import legacy
    from sales.models import ImportJob
    job = ImportJob.objects.get(pk=job_id)
    try:
        files = [(f["name"], base64.b64decode(f["data"])) for f in job.files] + \
                [(name, _fetcher(pk)) for pk, name in job.uploads.order_by("pk").values_list("pk", "name")]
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
    from django.core.cache import cache
    try:
        cache.set(f"import-job:{job_id}:progress", text, 3600)
    except Exception:
        pass


def get_progress(job_id):
    from django.core.cache import cache
    try:
        return cache.get(f"import-job:{job_id}:progress") or ""
    except Exception:
        return ""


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
    if _claim(job_id):
        threading.Thread(target=_run_in_thread, args=(job_id,), daemon=True).start()


def nudge(job):
    """Called when the page checks on a job: start it here if no worker has, and give up on stuck ones."""
    from sales.models import ImportJob
    now = timezone.now()
    if job.status == ImportJob.Status.QUEUED and now - job.created_at > FALLBACK_AFTER:
        log.warning("import job %s not picked up by a worker; running it in the API process", job.pk)
        start_here(job.pk)
    elif job.status == ImportJob.Status.RUNNING and job.started_at and now - job.started_at > STUCK_AFTER:
        job.uploads.all().delete()
        ImportJob.objects.filter(pk=job.pk, status=ImportJob.Status.RUNNING).update(
            status=ImportJob.Status.FAILED, files=[], finished_at=now,
            error="The import stopped before finishing (the server restarted), so nothing was saved. Please try again.")
