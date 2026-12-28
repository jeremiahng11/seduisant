# Deploying to Render

Everything is described in `render.yaml` (a Render Blueprint). Region: **Singapore**, the closest to Malaysia.

## What gets created

| Service | Type | Plan | Purpose |
|---|---|---|---|
| seduisant-api | Web service × 2 instances | 1 CPU / 2 GB | Django API: gunicorn 3 processes × 8 threads each |
| seduisant-worker | Background worker | 0.5 CPU / 512 MB | Celery: SMS, push, reminders, auto-release |
| seduisant-beat | Background worker | 0.5 CPU / 512 MB | Scheduler. **Always exactly 1 instance** |
| seduisant-admin | Static site | free | Admin & staff console |
| seduisant-app | Static site | free | Client PWA |
| seduisant-redis | Key Value | 256 MB | Cache and job queue (private network only) |
| seduisant-db | PostgreSQL 16 | 1 CPU / 2 GB | Database (private network only) |

## Steps

1. Render Dashboard → **New → Blueprint** → connect GitHub → pick `jeremiahng11/seduisant` → branch `main`.
2. Render asks for the values marked `sync: false`:
   - `CORS_ALLOWED_ORIGINS` (API): the two static-site URLs, comma separated, e.g. `https://seduisant-admin.onrender.com,https://seduisant-app.onrender.com`.
   - `VITE_API_URL` (both static sites): the API URL, e.g. `https://seduisant-api.onrender.com`.
   - `AWS_*`: an S3 or Cloudflare R2 bucket for selfies, MC slips and product photos. Leave blank to start. Files then go to the instance disk, which is wiped on every deploy, so set a bucket up before go-live.
3. Click **Apply**. The first build takes about 5 minutes. Migrations run automatically before each API deploy (`preDeployCommand`).
4. Create the Owner account. You don't need a shell or SSH key: fill **OWNER_PHONE** (e.g. `+60123456789`), **OWNER_NAME** and **OWNER_PASSWORD** (at least 10 characters) on seduisant-api when Render asks. The `bootstrap` command runs on every deploy and creates the Owner if that phone number doesn't exist yet; it never changes an existing account. Delete `OWNER_PASSWORD` from the environment afterwards.
   For a demo, also set **SEED_DEMO=1** to load the demo outlets, staff and clients into the empty database (demo staff password `Seduisant#2026`). Never on the real go-live.
   (Alternative: `python manage.py createsuperuser` in the API service's Shell tab.)
5. Load the old system's data from the console: **Import Data** (Owner / HQ). Choose all the exported reports at once
   (up to 20 files, 150 MB), click **Check** to preview, then **Import all**. Everything goes in together or not at all,
   and clients are matched by membership number, so importing newer reports later updates them without duplicates.
   - Balances: Customer Listing, Pending Service Redemption + Service Owed to Customer (sessions; unpaid ones come in
     locked and are released with **Clients → package → Adjust** once paid), Credit Voucher Balance (wallets),
     Product Owed to Customer. Amounts outstanding come from Sales Detailed.
   - Menu: Service Listing, Inventory Listing (products and stock), Promo Listing (packages with their free extras).
   - History (read-only, on each client; re-importing a report replaces its records): Sales, Payments, Redemptions,
     Service Activity, Appointments, Manual Transactions, Cross-outlet reports, Statement of Account. Upcoming
     appointments from the old system are listed under the calendar on **Appointments** so the front desk can re-book them.
   - Never imported: IC / passport numbers, addresses, race, religion, marital status, income.
   The full group import (16 reports, ~400,000 history rows) takes about 3–5 minutes on the worker.

   Alternatively, for the CSV templates in `onboarding/`, from a shell, dry run first:
   ```bash
   python manage.py import_data /path/to/data --dry-run
   python manage.py import_data /path/to/data
   ```
   (Upload the CSVs to the shell, or run the command from your own machine with `DATABASE_URL` set to the database's *external* URL. External access is blocked by `ipAllowList: []`, so add your IP temporarily if needed.)
6. Custom domains (optional): add `admin.seduisant.com`, `app.seduisant.com` and `api.seduisant.com` in each service's **Settings → Custom Domains**. Then add the API domain to `ALLOWED_HOSTS` and update `CORS_ALLOWED_ORIGINS` and `VITE_API_URL`.

## Staff sign-in: authenticator app (MFA)

Staff sign in on the console with **mobile number + password + a 6-digit code from an authenticator app** (Google Authenticator, Microsoft Authenticator, 1Password, Authy).

- **First sign-in:** after the password (plus an SMS code if an SMS gateway is connected), the console shows a QR code. Scanning it and typing the code turns MFA on and signs the person in.
- **Lost or new phone:** HQ opens **Users & roles → Edit → Reset (lost phone)**, and the person scans a new QR code at their next sign-in. Only the Owner can reset the Owner.
- **`STAFF_MFA`** (on seduisant-api): `required` (the default), `optional` or `off`.
- With MFA, staff no longer need SMS codes, so keep `OTP_DEV_ECHO` at `0`. Members sign in to the app with their mobile number and a password (no SMS). Imported clients get their first password from the front desk: **Clients → (client) → Set password** shows a temporary password once, and the client chooses her own at first sign-in. New members can sign up in the app; numbers already on file can't be claimed there. 5 wrong passwords lock the account for 15 minutes; a front-desk reset unlocks it.

## Where data and files live (nothing is lost on deploy)

- All data is in the Render Postgres database, which deploys never touch. Each deploy only runs `migrate` (adds
  tables/columns) and `bootstrap` (creates the Owner if missing; demo data only into an empty database with SEED_DEMO=1).
- Uploaded files (product photos, clock-in selfies, MC documents) are stored in the database too, unless an S3 /
  Cloudflare R2 bucket is configured (AWS_STORAGE_BUCKET_NAME …). They are never written to the server's disk, which
  Render wipes on every deploy. Product photos are public; selfies and documents only open through 10-minute links.
- Backups: Render Postgres paid plans keep daily backups with point-in-time recovery — check Dashboard → seduisant-db
  → Recovery, and do one test restore before go-live.

## Push notifications (client app)

Web Push, no Apple/Google accounts needed. Android: Chrome / Samsung Internet / Firefox. iPhone/iPad: iOS 16.4+ and only
once Séduisant is added to the Home Screen (Safari → Share → Add to Home Screen), then turned on under Me → Notifications.
Keys are generated automatically on first use and kept in the database; to manage them yourself set `VAPID_PUBLIC_KEY`,
`VAPID_PRIVATE_KEY` (PEM) and `VAPID_SUBJECT` (mailto:…) on seduisant-api and seduisant-worker. Changing keys means
clients must turn notifications on again. The worker sends them, so seduisant-worker must be running.

## Online payments (Stripe, MYR)

Clients pay bookings and invoices in the app on Stripe Checkout, in ringgit. Stripe's page offers whatever is switched
on in the Stripe dashboard (Settings → Payment methods): cards, FPX online banking, GrabPay.
1. Stripe dashboard (Malaysian account) → **Developers → API keys**: copy the secret key (`sk_test_…` to test).
2. **Developers → Webhooks → Add endpoint**: `https://seduisant-api.onrender.com/api/payments/stripe/webhook`, events
   `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`,
   `checkout.session.expired`. Copy its signing secret (`whsec_…`).
3. Render → seduisant-api → Environment: `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`. Environment group
   seduisant-shared: `PAYMENT_PROVIDER=stripe` (and `CLIENT_APP_URL` if the client app has its own domain).
4. Test with card 4242 4242 4242 4242 (any future date, any CVC) or FPX test banks, then switch to the live key and a
   live webhook (live mode has its own signing secret).

Refunds to "Original payment method" on an online payment go back through Stripe automatically. A payment that
arrives for a booking that was already released (or the wrong amount) is refunded automatically and the client told.

## LHDN e-Invoice (MyInvois)

Paid sales are reported to LHDN: an e-Invoice for a sale when the client asks (Sales & Invoices → **e-Invoice**),
and every other sale in the **monthly consolidated e-Invoice** (e-Invoice (LHDN) page, send within 7 days after the
month ends). Validated e-Invoices get LHDN's QR code on the invoice PDF.

Testing first, on the sandbox (`MYINVOIS_ENV=sandbox`, the default):
1. Register the company at https://preprod-mytax.hasil.gov.my (the testing MyTax) and open **MyInvois**.
2. Profile menu → **View Taxpayer Profile** → **ERP** → **Register ERP**. Name it "Séduisant", secret expiry 3 years,
   tick Primary ERP, Register. Copy the **Client ID** and **Client Secret 1** — they're shown once.
3. Render → seduisant-api **and** seduisant-worker → Environment: set `MYINVOIS_CLIENT_ID` and `MYINVOIS_CLIENT_SECRET`.
4. In the console: e-Invoice (LHDN) → **Edit** company details (TIN, SSM number, MSIC 96020, address) → **Test connection**.
5. Mark a test sale paid → **e-Invoice** → enter test buyer details → check it in https://preprod.myinvois.hasil.gov.my.

Go-live: repeat step 2 at https://mytax.hasil.gov.my (production has different credentials), put those in Render and set
`MYINVOIS_ENV=production`. Documents go as version 1.0 (unsigned). For version 1.1, buy a digital certificate from an
LHDN-approved CA and set `MYINVOIS_CERT_P12_BASE64` (`base64 -w0 cert.p12`) and `MYINVOIS_CERT_PASSWORD`.
Tax on e-Invoices is "06 Not applicable" — if Séduisant registers for SST, tell the developer before charging it.

## Before go-live

- [ ] Turn on database backups and point-in-time recovery in the Postgres settings.
- [ ] Set up a media bucket (`AWS_*`).
- [ ] Payment gateway credentials → `PAYMENT_PROVIDER`.
- [ ] `OTP_DEV_ECHO` stays `0` in production. No SMS provider is needed for sign-in (staff: password + authenticator; members: password).
- [ ] Remove any demo accounts. Never run `seed_demo` on production.
- [ ] Delete `03_staff_hr_private.csv` everywhere after import.

## Scaling

- More traffic: raise `numInstances` on seduisant-api (or switch it to autoscaling). Keep `instances × WEB_CONCURRENCY × DB_POOL_MAX` below the database connection limit, or enable `connectionPool: pgbouncer` on the database.
- Heavier reports: move the database up one plan. This needs no code change.
