# Backups and the restore test

## What Render keeps
- **Point-in-time recovery (PITR):** every paid Render Postgres database is backed up continuously. You can restore
  to any moment in the last 3 days (Hobby workspace) or 7 days (Pro and up), except the last 10 minutes.
  Recovery creates a **new** database; the live one is untouched.
- **Logical exports:** Database → Recovery → *Create export*. Download it for long-term keeping (Render deletes
  exports after 7 days). Do this at least once a month and keep the file somewhere safe and private (it holds client
  and payroll data).
- The free database plan has **no** backups. Production must be on a paid plan.

## The restore test (do it before go-live, then every 3 months)
`python manage.py restore_check` restores a backup into an empty scratch database and checks that every table, row
count, money total (invoices, payments, refunds, payslips), package session, user, audit log entry and migration
matches. It never writes to the live database.

### A. Test Render's point-in-time recovery (recommended)
1. Render → seduisant-db → **Recovery** → Point-in-Time Recovery → **Restore Database**. Pick a time at least
   10 minutes ago. Name it `seduisant-db-restore-test`. Wait until it's *Available*.
2. On a computer with PostgreSQL 16 client tools and this repo's backend set up, run:
   ```
   DATABASE_URL="<live External Database URL>" \
   python manage.py restore_check --compare-only --target "<restore-test External Database URL>"
   ```
   Counts will differ slightly if people kept working after the chosen time; the check says so. Every table and
   migration must be present.
3. Optional: point a copy of the API at the restored database and sign in, open an invoice PDF, a client's history.
4. **Delete the recovery database** afterwards (it is billed while it exists).

### B. Test a downloaded export (or make one with pg_dump)
1. Create an empty scratch database (on your computer or a temporary Render database).
2. Run:
   ```
   DATABASE_URL="<live External Database URL>" \
   python manage.py restore_check --target "<scratch URL>" [--dump <export file or folder>]
   ```
   Without `--dump` it takes a fresh `pg_dump` of the live database first (read-only), restores it and compares.

Write down the date, who ran it, the result line (`RESTORE CHECK PASSED…`) and the time taken.

## If you ever need to restore for real
1. Restore with PITR to just before the problem (new database).
2. Check it with `restore_check --compare-only` and by signing in.
3. In Render, change `DATABASE_URL` on seduisant-api, seduisant-worker and seduisant-beat to the restored database
   (or ask Render support to swap it), then redeploy. Tell staff about any sales made after the restore point: they
   need to be keyed in again.

## Last test
| Date | Run by | Backup | Result | Time |
|---|---|---|---|---|
| 2026-12-30 | Claude (dev copy) | fresh pg_dump of the demo database | PASSED: 93/93 tables, 1,571 rows, all totals and 82 migrations match; app read the restored copy (invoice PDF) | < 1 min |
