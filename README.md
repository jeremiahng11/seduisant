# Séduisant Platform

Booking, sales, HR and payroll for Séduisant's outlets. Built by Rudra Tech.

| Part | Folder | What it is |
|---|---|---|
| API | `backend/` | Django 5.2 + Django REST Framework, PostgreSQL 16, Redis, Celery |
| Admin & staff console | `web/` | React 18 + TypeScript (Vite). HQ, HR, outlet managers, front desk, beauticians, accounts |
| Client app | `app/` | React PWA, installable on iPhone and Android home screens. Booking, payment, packages, treatment confirmation |
| Hosting | `render.yaml` | One-click Render Blueprint, Singapore region |
| Data onboarding | `onboarding/` | Client data checklist, CSV templates, `import_data` command |

## Why this stack

- **Django + DRF.** Mature and secure, with built-in admin, migrations and permissions. It is a good fit for money, HR and audit work where correctness matters more than novelty.
- **PostgreSQL.** Row locks stop double-booking. `F()` updates keep balances race-free. A database trigger makes the audit log append-only.
- **gunicorn `gthread`.** Several processes, each with several threads (default 3 × 8 per instance). Requests are short and I/O-bound, so threads are cheap and efficient. Two instances run behind Render's load balancer.
- **Redis.** Shared cache (availability, catalog), PIN lock-outs and the Celery queue.
- **Celery worker + beat.** SMS and push delivery, unpaid-booking release, payment reminders, flags for unconfirmed treatments, daily PIN rotation at 00:00 MYT, and the monthly commission run. None of this slows down the request path.
- **React + Vite.** The console is 107 KB gzipped and the client app 75 KB gzipped. Both are served from Render's CDN.

## Performance

Measured locally on 2 shared vCPUs, with the API and the load generator on the same machine. Treat these as a floor, not a ceiling.

| Test | Result |
|---|---|
| Single request, median | 3–25 ms on every endpoint (health 3 ms, availability 6 ms, services 10 ms, HQ day calendar 25 ms) |
| Queries per request | Fixed, no N+1 queries: 2–8 per screen |
| 500 concurrent users, realistic pace (one action every 3–10 s) | 67 req/s, **p50 8 ms, p95 21 ms, p99 37 ms**, 2 errors in 4,652 requests |
| 500 concurrent users, stress pace (one action every 0.5–2 s) | 172 req/s, CPU-bound on 2 cores: p50 0.8 s |

The stress result is the reason the blueprint runs **2 × 1 CPU** API instances. Raise `numInstances` if real traffic ever reaches that level. To reproduce: `python backend/loadtest.py <api-url> 500 60 tokens.json 3 10`.

## The business rules, and where they live

| Rule | Implementation |
|---|---|
| **Commission and Service Points.** Target hit gives the full rate. Target missed gives 50%. Unpaid leave and MC prorate by calendar days. | `compensation/services.py` → `calculate()`, a pure, unit-tested function. RM20,000 target, RM18,000 sales, 5%, MC 2 of 30 days gives **RM420.00** (test `test_policy_example_gives_rm420`). The 50% factor is a setting. Leave types flag `prorates_commission`. |
| **Commission rates per staff or group.** | Rule priority: individual, then group, then standard, then a specific item, then item type, then any. Team-leader override is set per person. |
| **Extra hours and time-off credit.** Minimum 30 minutes. Must link to an appointment. Verified against the clock in/out record. Manager approval. | `workforce/services.py` → `evaluate_claim`. With no appointment, or under 30 minutes, the claim is ineligible. A cancelled appointment needs verification. Credit rounds down to 0.5 h. Uses (early leave, late arrival, partial day) need approval. The ledger tracks earned, used and balance. |
| **Pay-out permission per employee.** Time-off only, or time-off or pay. | `ExtraHoursPermission`. Only HR Admin can see or edit it (`hr.manage`). It is never included in any staff-facing response. |
| **Accounts never sees salaries.** | `payroll.view` and `payroll.manage` are **Owner-only**. Accounts is hard-blocked even if someone tries to grant it. Salary, payslips, commission statements and payroll audit entries all return 403 to Accounts, and payroll models are hidden in Django admin. Accounts sees sales, refunds and invoices only. |
| **Outlet managers cannot see salary or commission amounts.** | Same capability model. Managers see only their own commission and payslip as beauticians. |
| **Daily outlet PIN.** HQ holds it. | Rotated at 00:00. Stored hashed and encrypted. Three wrong attempts lock the user out for 15 minutes. Managers request the PIN in-app and HQ approves. Every use is audited. |
| **Dual confirmation.** Beautician first, then the client. | `bookings/services.py`. The beautician confirms, which holds the session. The client sees the treatment, the sessions deducted and the remaining balance, then confirms. Service Points become eligible only after both confirm. A dispute, or no response within 48 h, flags the appointment for HR or manager review, which can verify it or reverse it (sessions returned, SP rejected). Both timestamps are stored. |
| **Price range and minimum-price control.** | Every service, package and product has min, normal and max prices. Staff can set any price within the range. Above the maximum is refused. Below the minimum creates an approval request. A live **authorised** promotion allows its promo price; for example, DH Mask RM68 is allowed only while its campaign is authorised and in date. |
| **Refunds.** | Full or per line. HQ can refund directly. Anyone else needs today's PIN. Clients cancelling more than 48 h ahead get an automatic wallet refund. |
| **Clock in/out at the outlet only.** | Checks the GPS geofence, the outlet Wi-Fi IP, a rotating kiosk QR code (30 s), an approved device and a selfie. Blocked attempts alert the manager. |
| **Staff sign-in with MFA.** | Mobile number, password and a code from an authenticator app (TOTP), set up by scanning a QR code at first sign-in. Codes are checked within ±30 s and can't be reused. HQ can reset a lost phone. The setting is `STAFF_MFA` (`required`/`optional`/`off`). Members sign in to the client app with mobile number + password; the front desk sets or resets a temporary one. |
| **Full audit trail.** Every action by every user. | Each change (create, update, delete), including refused attempts, is logged automatically for every user, Django admin included. Sign-ins, OTP requests, and views of payroll, HR, PIN, audit or a client's record are logged too, as are the system's scheduled jobs. Passwords, OTPs, PINs and tokens are blanked out. Specific business events also store before/after values. The log is hash-chained: the database refuses UPDATE and DELETE, and HQ can **Verify integrity** in one click. It can be filtered and exported to CSV. |
| **Staff appointment notifications.** | The beautician, outlet manager and front desk are notified of new, paid, moved and cancelled bookings. App bookings are announced once paid. Beauticians get a reminder 60 min before each appointment and an 08:00 summary of their day. The console shows a live pop-up, a bell with unread items and a "Coming up" panel. Clicking opens the booking. |
| **Transactions history.** | `/api/transactions` lists every payment and refund, with filters (dates, outlet, type, method, channel, search), totals and a CSV export. HQ and Accounts see all outlets, and managers and front desk their own outlet. Clients see their own history in the app. |
| **Leave and roster.** HQ handles all outlets; outlet managers handle their own. | Standard leave types are created on install: Annual, Medical (MC), Hospitalisation, Emergency, Maternity, Paternity, Off in-lieu and Unpaid. HQ sets each staff member's days per type on their profile, and each person can have different numbers. Paid leave can't go past the balance; Unpaid leave has no limit and prorates commission. Entitlements roll over on 1 January, with carry-forward. Managers can record leave for their staff (optionally approved at once), approve, reject, cancel approved leave (which frees the roster days) and see team balances. In the roster, managers can edit day by day or copy last week. Only HQ adds or changes outlets. |
| **Bookings made by staff.** | Each one is logged with the client, services, beautician, outlet, time and who booked it (`booking.create_by_staff`), and every HQ Admin is notified. |
| **Currency.** | MYR by default. HQ can switch to SGD in Settings. Each invoice keeps the currency it was issued in. |

## Run locally

```bash
# API
cd backend && python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env && set -a && . ./.env && set +a      # needs Postgres 16 + Redis running
python manage.py migrate && python manage.py seed_demo && python manage.py seed_activity
python manage.py runserver                               # or: gunicorn config.wsgi -c gunicorn.conf.py
celery -A config worker -B                               # background jobs (dev: one process)
pytest                                                   # 56 tests

# Console and client app
cd web && npm ci && npm run dev      # http://localhost:5173
cd app && npm ci && npm run dev      # http://localhost:5174
```

**Demo logins.** These exist only after `seed_demo`. Staff use their mobile number, an OTP and the password `Seduisant#2026`. In dev mode the OTP is shown on screen.

| Number | Role |
|---|---|
| +60120000001 | Owner (only role with salaries and payroll) |
| +60120000002 | HQ Admin |
| +60120000003 | HR Admin |
| +60120000004 | Accounts |
| +60120000010 | JB Outlet Manager and beautician |
| +60120000020 | Beautician (Cindy) |
| +60123381029 | Client (Tess) |

**Never run `seed_demo` in production.** Load real data with `import_data` (see `onboarding/`).

## Deploy to Render

See [`docs/DEPLOY.md`](docs/DEPLOY.md).

## Not yet connected

These parts are built and waiting for the client's accounts or decisions:

- **Payment gateway.** A mock provider is in place. Plug in iPay88, Razer, Billplz or Stripe (FPX, cards, e-wallets) once merchant credentials exist (`sales/payments.py`).
- **SMS, WhatsApp and push.** OTPs and notifications are queued. A provider is needed (e.g. Twilio, MessageBird, a local SMS gateway; FCM for push).
- **Face match on clock-in.** Selfies are stored for manager review. Automatic matching can be added later.
- **Not built yet:** e-shop ordering endpoint; payslip PDF and statutory files (EPF/SOCSO/EIS/PCB); native App Store and Play Store apps. The PWA can be wrapped for the stores later.
