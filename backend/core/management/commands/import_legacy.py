"""python manage.py import_legacy <file> [<file> ...] [--commit]

Reads the previous system's Customer Creation / Product Owed to Customer reports (CSV) or the
staff Excel template. Without --commit it's a dry run: everything is checked, nothing is saved.
Import customers before products owed.
"""
import json

from django.core.management import BaseCommand, CommandError

from core.models import Role, User
from sales import legacy


class Command(BaseCommand):
    help = "Import previous-system reports (dry run unless --commit)."

    def add_arguments(self, p):
        p.add_argument("files", nargs="+")
        p.add_argument("--commit", action="store_true")

    def handle(self, files, commit=False, **_):
        by = User.objects.filter(role=Role.OWNER).first()
        order = {"staff": 0, "customers": 1, "services": 2, "products_owed": 3, "services_owed": 4}
        jobs = []
        for f in files:
            raw = open(f, "rb").read()
            kind = legacy.detect(f, raw)
            if not kind:
                raise CommandError(f"{f}: not a recognised report")
            jobs.append((order[kind], kind, raw, f))
        for _, kind, raw, f in sorted(jobs):
            rep = legacy.run(kind, raw, by, dry_run=not commit, filename=f.split("/")[-1])
            self.stdout.write(f"\n== {f.split('/')[-1]} ({kind}) {'DRY RUN' if not commit else 'IMPORTED'}")
            self.stdout.write(json.dumps({k: rep[k] for k in ("created", "updated", "skipped", "summary")}, default=str))
            for p in rep["problems"]:
                self.stdout.write(self.style.ERROR("  problem: " + p))
            for n in rep["notes"]:
                self.stdout.write("  note: " + n[:400])
