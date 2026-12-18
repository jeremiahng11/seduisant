import base64

from celery import shared_task
from django.db import transaction
from django.utils import timezone


@shared_task
def run_import_job(job_id):
    from sales import legacy
    from sales.models import ImportJob
    with transaction.atomic():
        job = ImportJob.objects.select_for_update().get(pk=job_id)
        if job.status in (ImportJob.Status.DONE, ImportJob.Status.FAILED):
            return
        job.status = ImportJob.Status.RUNNING
        job.save(update_fields=["status"])
    try:
        files = [(f["name"], base64.b64decode(f["data"])) for f in job.files]
        reports = legacy.run_many(files, job.created_by, dry_run=job.dry_run)
        job.status, job.result = ImportJob.Status.DONE, {"dry_run": job.dry_run, "reports": reports}
    except ValueError as e:
        job.status, job.error = ImportJob.Status.FAILED, str(e)
    except Exception as e:  # unexpected: keep a readable message for the page, full trace goes to the worker log
        job.status, job.error = ImportJob.Status.FAILED, f"Something went wrong while importing ({type(e).__name__}). " \
                                                         "Nothing was saved. Please send this message to Rudra Tech."
        raise
    finally:
        job.files = []
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "result", "error", "files", "finished_at"])
