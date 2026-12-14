# Séduisant: what we need from you to go live

Fill in the spreadsheet templates in `templates/`. They open in Excel or Google Sheets; keep the column headings, and save each one as CSV. Each template has one or two example rows. Replace them with your real data.

Rudra Tech imports everything with a validation check. Any wrong or missing values come back to you as a list. You then check the result on screen before go-live.

## 1. Outlets: `01_outlets.csv`
- Outlet code (short, e.g. JB / KL / SB), name, full address and phone number.
- **GPS location** of each outlet's entrance. Open Google Maps, long-press the spot and copy the numbers.
- **Public IP address of each outlet's Wi-Fi.** Your IT person or internet provider can give this. Staff can clock in only on the outlet Wi-Fi.
- Opening hours for each day of the week, plus public-holiday closures.
- Number of treatment rooms or beds.

## 2. Staff: `02_staff.csv` (HQ / HR fills this)
- Staff code, full name, **mobile number** (used to log in), email, role, home outlet, position.
- Roles: HQ_ADMIN, HR_ADMIN, OUTLET_MANAGER, FRONT_DESK, STAFF, ACCOUNTS.
- Whether the person performs treatments; the managers who are also therapists = yes.
- Commission group (e.g. "Senior Beauticians"), team leader, and team-leader override %.
- Which treatments each beautician is **qualified** to do, as service codes separated by `;`.

## 3. Salary and HR: `03_staff_hr_private.csv` (**Owner only. Do not email.**)
- Basic salary, fixed allowance, effective date, EPF / SOCSO / tax numbers, bank and last 4 digits of the account.
- Monthly sales target per beautician.
- Leave entitlement days per year (AL, MC, HL, …).
- **Extra-hours setting** per employee: `TIME_OFF_ONLY` or `TIME_OFF_OR_PAY`, plus the hourly rate if paid.
- Send this file through a secure link or hand it over in person. Rudra Tech deletes it after import.

## 4. Services, packages and products: `04_services.csv`, `05_packages.csv`, `06_products.csv`
For every item:
- Code (SKU), name, category.
- **Minimum price, normal price and maximum price.** Beauticians can charge anything inside this range. Below the minimum needs management approval.
- Which outlets offer it (`ALL` or `JB;KL`).

Services also need:
- Treatment duration and clean-up time (minutes).
- Service Points.
- Whether clients can book it in the app.
- Whether it is "one per client" (e.g. First Trial).
- Whether it needs a consent form.

Packages also need: the service, number of sessions, and validity (days).

Products also need: brand, barcode if any, whether it is sold online, and opening stock per outlet.

## 5. Commission rules: `07_commission_rules.csv`
- Standard rate for all staff, and any different rate for groups, individuals or specific items.
- The "target not achieved = 50%" rule and the leave proration are already built in.

## 6. Clients: `08_clients.csv`, `09_client_packages.csv`
- Export from Aoikumo (or your current system): client code, name, **mobile number**, email, home outlet, assigned consultant, tier, wallet balance, points.
- Every client's **remaining package sessions** and expiry date. This is the most important file to get right: clients will see these balances in the app.

## 7. Promotions: `10_promotions.csv`
- Campaign name, dates, outlets, item and promo price (e.g. DH Mask RM68).
- After import, HQ must press **Authorise** on each campaign. Until then, the promo price cannot be charged.

## 8. Accounts and branding (not spreadsheets)
- **Payment gateway** merchant account: iPay88, Razer, Billplz or Stripe. We need the merchant ID and API keys.
- **SMS provider** for login codes and reminders. We can recommend one.
- **Domain names** you want, e.g. `app.seduisant.com`, `admin.seduisant.com`.
- Logo files (SVG or high-resolution PNG), treatment photos, and the wording for terms & conditions, privacy policy and consent forms.
- A tablet for each outlet to show the clock-in QR code.
- Who approves what: who holds the daily PIN at HQ, and who can approve below-minimum prices, refunds and leave.
