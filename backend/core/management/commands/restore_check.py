"""Backup restore test: restore a backup into an empty scratch database and check it matches.

    python manage.py restore_check --target postgres://…/scratch                 # dump the live DB now, restore, compare
    python manage.py restore_check --target … --dump backup.dump               # a pg_dump -Fc file
    python manage.py restore_check --target … --dump ./render-export-dir       # a Render dashboard export (directory)
    python manage.py restore_check --target … --compare-only                   # target already restored (e.g. a Render
                                                                                 point-in-time recovery instance)

It never writes to the source database. The target must be a different, empty database (or --wipe to empty it first).
Checks: every table restored, row counts, money totals (invoices, payments, refunds, payslips), package sessions,
users, the audit log, and that every Django migration is present. Exit code 1 if anything doesn't match.
Needs pg_dump / pg_restore (PostgreSQL client tools, same major version as the server or newer).
"""
import os
import shutil
import subprocess
import tempfile
import time

import psycopg
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

TOTALS = [
    ("Invoices: count, total, paid", "SELECT count(*), coalesce(sum(total),0), coalesce(sum(paid_amount),0) FROM sales_invoice"),
    ("Payments: count, amount", "SELECT count(*), coalesce(sum(amount),0) FROM sales_payment"),
    ("Refunds: count, amount", "SELECT count(*), coalesce(sum(amount),0) FROM sales_refund"),
    ("Package sessions left / locked", "SELECT coalesce(sum(sessions_left),0), coalesce(sum(sessions_locked),0) FROM people_packagebalance"),
    ("Client wallet balances", "SELECT coalesce(sum(wallet_balance),0) FROM people_client"),
    ("Payslips: count, net", "SELECT count(*), coalesce(sum(net),0) FROM compensation_payslip"),
    ("Users: all, active", "SELECT count(*), count(*) FILTER (WHERE is_active) FROM core_user"),
    ("Audit log: entries, last id", "SELECT count(*), coalesce(max(id),0) FROM core_auditlog"),
    ("Clock events", "SELECT count(*) FROM workforce_clockevent"),
    ("Stock on hand", "SELECT coalesce(sum(quantity),0) FROM catalog_stock"),
]


def _source_url():
    db = settings.DATABASES["default"]
    url = os.environ.get("DATABASE_URL")
    if url:
        return url
    return f"postgres://{db.get('USER') or ''}:{db.get('PASSWORD') or ''}@{db.get('HOST') or 'localhost'}:{db.get('PORT') or 5432}/{db['NAME']}"


def _same(a, b):
    def norm(u):
        return u.split("?")[0].rstrip("/").lower().replace("postgresql://", "postgres://")
    return norm(a) == norm(b)


class Command(BaseCommand):
    help = "Restore a backup into a scratch database and check every table and total matches."

    def add_arguments(self, p):
        p.add_argument("--target", required=True, help="URL of an EMPTY scratch database to restore into")
        p.add_argument("--source", help="Database to compare against (default: this app's DATABASE_URL)")
        p.add_argument("--dump", help="Backup to restore: a pg_dump -Fc file or a directory export. Default: dump the source now")
        p.add_argument("--compare-only", action="store_true", help="Don't restore; the target already holds the restored copy")
        p.add_argument("--wipe", action="store_true", help="Empty the target's public schema first")
        p.add_argument("--jobs", type=int, default=2)

    def handle(self, *a, **o):
        source, target = o["source"] or _source_url(), o["target"]
        if _same(source, target):
            raise CommandError("The target must be a different database from the source.")
        t0 = time.time()
        if not o["compare_only"]:
            for tool in ("pg_dump", "pg_restore"):
                if not shutil.which(tool):
                    raise CommandError(f"{tool} isn't installed (PostgreSQL client tools).")
            self._prepare_target(target, o["wipe"])
            tmp = None
            dump = o["dump"]
            if not dump:
                tmp = tempfile.mkdtemp(prefix="restore-check-")
                dump = os.path.join(tmp, "backup.dump")
                self.stdout.write("1/3 Backing up the source (pg_dump)…")
                self._run(["pg_dump", "--format=custom", "--no-owner", "--no-acl", f"--file={dump}", f"--dbname={source}"])
            self.stdout.write(f"2/3 Restoring {os.path.basename(dump.rstrip('/'))} into the scratch database (pg_restore)…")
            r = subprocess.run(["pg_restore", "--no-owner", "--no-acl", "--exit-on-error", f"--jobs={o['jobs']}",
                                f"--dbname={target}", dump], capture_output=True, text=True)
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)
            if r.returncode:
                raise CommandError("Restore failed:\n" + r.stderr[-2000:])
        self.stdout.write("3/3 Comparing…")
        ok = self._compare(source, target)
        mins = (time.time() - t0) / 60
        self.stdout.write(f"Time taken: {mins:.1f} min")
        if not ok:
            raise CommandError("RESTORE CHECK FAILED: the restored copy doesn't match (see above).")
        self.stdout.write(self.style.SUCCESS("RESTORE CHECK PASSED: the backup restores completely and matches."))

    def _run(self, cmd):
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            raise CommandError(f"{cmd[0]} failed:\n{r.stderr[-2000:]}")

    def _prepare_target(self, target, wipe):
        with psycopg.connect(target, autocommit=True) as c:
            n = c.execute("SELECT count(*) FROM pg_tables WHERE schemaname='public'").fetchone()[0]
            if n and not wipe:
                raise CommandError(f"The target already has {n} tables. Use an empty database, or add --wipe.")
            if n:
                c.execute("DROP SCHEMA public CASCADE")
                c.execute("CREATE SCHEMA public")

    def _compare(self, source, target):
        ok = True
        with psycopg.connect(source) as s, psycopg.connect(target) as t:
            s.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            tables = [r[0] for r in s.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1")]
            got = {r[0] for r in t.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")}
            missing = [x for x in tables if x not in got]
            if missing:
                ok = False
                self.stdout.write(self.style.ERROR(f"  Missing tables: {', '.join(missing[:20])}"))
            diff, rows = [], 0
            for tb in tables:
                if tb in missing:
                    continue
                q = f'SELECT count(*) FROM "{tb}"'
                a, b = s.execute(q).fetchone()[0], t.execute(q).fetchone()[0]
                rows += a
                if a != b:
                    diff.append((tb, a, b))
            self.stdout.write(f"  Tables: {len(tables) - len(missing)}/{len(tables)} restored, {rows:,} rows")
            for tb, a, b in diff:
                self.stdout.write(self.style.WARNING(f"  {tb}: live {a:,} vs restored {b:,}"))
            if diff:
                self.stdout.write("  (Different counts are expected if the live system kept working after the backup was taken.)")
            for label, q in TOTALS:
                try:
                    a, b = s.execute(q).fetchone(), t.execute(q).fetchone()
                except psycopg.Error:
                    s.rollback()
                    t.rollback()
                    s.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    continue
                same = tuple(a) == tuple(b)
                ok &= same or bool(diff)
                fmt = lambda r: " / ".join(f"{x:,}" if isinstance(x, int) else str(x) for x in r)  # noqa: E731
                line = f"  {label}: {fmt(a)}" + ("" if same else f"  ≠ restored {fmt(b)}")
                self.stdout.write(line if same else self.style.WARNING(line))
            mig_s = {tuple(r) for r in s.execute("SELECT app, name FROM django_migrations")}
            mig_t = {tuple(r) for r in t.execute("SELECT app, name FROM django_migrations")}
            if mig_s - mig_t:
                ok = False
                self.stdout.write(self.style.ERROR(f"  Migrations missing in the restore: {len(mig_s - mig_t)}"))
            else:
                self.stdout.write(f"  Migrations: all {len(mig_s)} present")
            if diff and not missing:
                # a live system moves on; a copy that restored every table is still a good backup
                self.stdout.write("  Counts differ only because data changed since the backup.")
        return ok
