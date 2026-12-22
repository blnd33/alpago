# Alpago

Website, court booking, admin panel and point of sale for **Alpago**, a padel venue in Duhok.
Built on Flask. Developed by Coda Agency.

| Area | URL | Who |
|---|---|---|
| Public website | `/` | Guests (currently an "opening soon" page; the full site is the next phase) |
| Admin panel | `/admin` | Super admin, admin, staff (by permission) |
| Point of sale | `/pos` | Anyone with the *Use the POS* permission |
| Sign in | `/auth/login` | Staff accounts |

---

## Run it locally (Windows)

Needs Python 3.10 or newer.

```powershell
py -3.10 -m venv .venv
```
```powershell
.venv\Scripts\pip install -r requirements.txt
```
```powershell
Copy-Item .env.example .env
```

Open `.env` and set:

- `SECRET_KEY`: generate one with `py -c "import secrets; print(secrets.token_hex(32))"`
- `SEED_ADMIN_USERNAME` / `SEED_ADMIN_PASSWORD`: the first super admin. If you leave the password empty, a random one is printed once in the terminal on first start.

Then start the app:

```powershell
.venv\Scripts\python run.py
```

On first start, `run.py` creates `instance/alpago.db`, applies the migrations and seeds:

- default settings (all optional modules off except Training);
- the super admin;
- three demo courts, six lounge tables and a placeholder coach.

Open http://127.0.0.1:5000/admin and sign in.

To run the seed again (it's idempotent): `.venv\Scripts\flask --app run seed`.

---

## What's inside

**Public website**
- Home, The club (`/about`), Visit us (`/contact`, hours and FAQ), Membership (`/membership`) and the court booking page (`/booking/`), in English, Arabic and Kurdish, built for phones first and RTL-aware.
- Quiet, editorial look in the Alpago palette and fonts (`static/css/site.css`, `static/js/site.js`, layout `templates/public/base.html`). Text lives in `app/translations_site.py`.
- Online booking in five steps: court, day, free start times (with quiet-hour discounts), length and contact details. It uses each court's own price, is rate limited, and the confirmation page needs the booking code in the link.
- Photos: add them in **Website → Photos & video** in the admin (`/admin/website?tab=photos`): hero, courts, academy, lounge, club, visit, tournaments, membership and store, plus the home video. Until a photo is added the site shows a line drawing in the brand colours. Court cards use the photo set on each court.
- The shop and gaming pages show a "coming soon" page in the new style.

**Admin panel**
- Dashboard: today's stats, a per-court timeline, what needs attention, and live activity.
- Bookings: pending approvals, cancellation requests, the full booking list and booking detail.
- Courts (photos, type, features, order, visibility), coaches, lounge tables.
- Products, categories and barcode labels.
- Invoices with returns and exchanges, receipt archive, reports, expenses and manual debts.
- Users and permissions (super admin only), and site settings.

**POS**
- Court and table sessions with a live play timer.
- Quick sale, barcode scanning, discounts.
- Cash, card or debt payment.
- 80 mm thermal receipts.

**Bookings**
- Every booking gets a code such as `ALP-7K2M9Q`.
- Approving or rejecting a booking pushes a notification to the guest if they subscribed. Otherwise the admin is offered a prefilled WhatsApp message.
- Bookings after midnight belong to the previous venue day: with closing set to 01:00, a 00:00 slot counts as tonight.

**Venue operations**
- *Court closures* (Venue → Court closures): close one court or all courts for a time range. Closed hours are unavailable in the booking API, shown in grey on the dashboard timeline and on the POS floor, and recurring bookings skip them. Bookings already inside a closure are listed so staff can move them.
- *Waitlist* (Bookings → Waitlist, public page `/waitlist`): guests wait for a taken slot. When a booking is cancelled, rejected or deleted, or a court reopens, everyone waiting for those hours is told at once by web push (if they allowed it) and admins get a prefilled WhatsApp link. A guest who then books is taken off the list automatically. JSON endpoint for the booking page: `POST /api/waitlist`.
- *Recurring bookings* (Bookings → Recurring): "every Tuesday 20:00 on Court 2 for 8 weeks" in one action. Check the dates first; taken or closed weeks are skipped and listed. Series can be extended or cancelled from a date.
- *Tournaments* (module, on by default; public pages `/tournaments`): Americano (rotating partners), round robin and knockout. Website sign-ups, automatic draw, score entry, live standings or bracket, and the event's courts are closed to online booking.
- *Split payment* (POS → Close and pay → Split): divide a bill between players, each paying cash or card. Receipts and invoices list the parts; reports count each part under its own method.
- *Coach lessons* (Training module; Bookings → Coach lessons, public page `/coaches`): guests pick a coach, a day and a free time and send a request; staff confirm it, take payment (cash or card) and send a prefilled WhatsApp confirmation. Each coach has a price per hour (court included) and a weekly teaching-hours grid (Venue → Coaches → *Lessons & hours*). A time is offered only when the coach is free and a court is free; the lesson then holds that court, so it disappears from online booking, the timeline and the POS until the lesson is cancelled. Staff can also book lessons outside the coach's usual hours. Every coach gets a private schedule link (`/coach/<token>`, no login, can be replaced from the coach page) to keep on their phone. Paid lessons count as revenue on the Reports page.
- *Monthly report* (Settings → Monthly report): a 2-page PDF for the owner with revenue by source and payment method, expenses and net profit, revenue per day, court use and busiest hours, best-selling items, coach lessons and membership cards, compared with the month before. It is emailed automatically from 08:00 on the 1st of each month (once, even with several workers; a failed send is retried every hour) and can be opened for any month from the Reports page. Email needs the `SMTP_*` settings in `.env`.
- *Owner live* (Finance → Owner live, `/admin/owner`, needs the Reports permission): a phone-first page for the owner. Today's money as it comes in (by source and payment method, against the same weekday last week at the same time), money hour by hour, the latest payments, which courts are playing, booked, in a lesson or free right now, a heat map of the busiest hours over the last 4 weeks, the top sellers of the last 7 days (drinks tab first when a category is named like drinks) and this week against last week. It refreshes itself every 30 seconds while open and can be added to the home screen as its own app, "Alpago Owner". Money follows the same rules as the Reports page.
- *Low-stock alerts*: venue default in Settings, per-product override on the Products page. A sale that takes a product down to its level notifies admins once; the cashier sees a warning, and the dashboard, Products badge and POS floor list low items.

**Phones, tablets and installable apps (PWA)**
- Every screen fits from a 360 px phone to a wide desktop, in English and in right-to-left Arabic/Kurdish.
- On phones the POS keeps the running total and a *Pay* button pinned to the bottom of the screen.
- Three installable apps, each with its own icon and start page: *Alpago* (public site, `/`), *Alpago Admin* (`/admin/`) and *Alpago POS* (`/pos/`). An *Install app* button appears where the browser supports it (Chrome, Edge, Android); on iPhone/iPad it explains *Share → Add to Home Screen*.
- The service worker (`/sw.js`) caches fonts, styles and icons, always loads pages fresh, and shows a branded offline page (`/offline`) when there is no connection. Bump `VERSION` in `sw.js` when you change what it precaches.

**Optional modules** (Admin → Settings → Modules):

| Module | Default | Notes |
|---|---|---|
| Store | Off | Online shop and orders |
| Google Sheets | Off | Copies confirmed bookings to a sheet. Also needs `GOOGLE_SHEETS_WEBHOOK_URL` |
| Training | On | Coaches, online session booking and coach schedule links |
| Tournaments | On | Tournaments and Americano nights, with public sign-up and results pages |

When a module is off, its menu items are hidden and its pages return 404.

**Roles**

| Role | Access |
|---|---|
| Super admin | Everything, including users. Cannot be locked out by permissions. |
| Admin | Per-permission: dashboard, bookings, courts, products, orders, reports, settings, POS |
| Staff | Usually only *Use the POS*. Signs in straight to the POS floor. |

**Languages.** English (default), Arabic and Kurdish (Badini) are available, with right-to-left layouts for Arabic and Kurdish. The Kurdish strings need a review by a native speaker:
- `app/translations_admin.py` (and `translations_ops.py`, `translations_members.py`, `translations_lessons.py`)
- the `KU` table in `app/translations_legacy.py`

Until that table is filled, inherited POS and finance screens fall back to Arabic for Kurdish users.

**Security**
- CSRF protection on every form and API call.
- Sign-in is rate limited.
- Permission checks on every admin and POS route.
- Secure headers.
- Destructive actions are POST only and ask for confirmation.

---

## Design system

**Logo:** `app/static/img/brand/alpago-logo.svg` is a vector trace of the client's logo (`alpago-logo-original.jpg` beside it). Templates show it through `templates/partials/wordmark.html`, drawn in the surrounding text colour, so it works on light and dark backgrounds; card art and the PDF report use `app/utils/brand.py`.

The "quiet luxury" tokens, fonts and components live in `app/static/css`:

| File | Purpose |
|---|---|
| `tokens.css` | Colours, type, spacing, motion (respects reduced motion) |
| `fonts.css` | Self-hosted Jost, Cormorant Garamond, IBM Plex Sans Arabic, Noto Naskh Arabic |
| `alpago.css` | Buttons, fields, cards, pills, tables, loaders, splash, toasts, dialogs |
| `bs-theme.css` | Re-skins Bootstrap (kept for grid and JS only) |
| `admin.css` / `pos.css` | Admin shell and POS screens |
| `icons.css` | Generated Lucide icon subset |

`app/static/js/alp.js` provides:
- the progress bar and skeleton loaders;
- toasts and `Alp.confirm()`;
- `data-alp-confirm` for forms and links;
- CSRF handling for `fetch`/XHR/forms.

After adding icons to templates, regenerate the subset:

```powershell
.venv\Scripts\python tools/build_icons.py
```

App icons and the favicon come from `tools/make_icons.py`. Replace them when the final logo arrives.

---

## Tests

```powershell
.venv\Scripts\python tests/smoke_admin.py
```

The test runs on a throwaway copy of the database. It:
- renders every admin and POS page in English, Arabic and Kurdish;
- checks that staff and anonymous users are kept out;
- exercises the main POST flows.

---

## Deploy to a Linux VPS (Ubuntu)

One-time server setup, as root:

```bash
adduser --disabled-password deployer && usermod -aG www-data deployer
apt install -y python3-venv python3-pip nginx git certbot python3-certbot-nginx
mkdir -p /srv/alpago && chown deployer:www-data /srv/alpago
# let the deploy script restart the service without a password
echo 'deployer ALL=NOPASSWD: /usr/bin/systemctl restart alpago, /usr/bin/journalctl -u alpago *' > /etc/sudoers.d/alpago
```

As `deployer`:

```bash
git clone <repo-url> /srv/alpago && cd /srv/alpago
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env   # set FLASK_ENV_NAME=production, SECRET_KEY, SEED_ADMIN_*, SESSION_COOKIE_SECURE=true
FLASK_ENV_NAME=production .venv/bin/flask --app wsgi db upgrade
FLASK_ENV_NAME=production .venv/bin/flask --app wsgi seed
```

Back as root, install the service and the site:

```bash
cp /srv/alpago/deploy/alpago.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now alpago
cp /srv/alpago/deploy/nginx-alpago.conf /etc/nginx/sites-available/alpago
ln -s /etc/nginx/sites-available/alpago /etc/nginx/sites-enabled/ && nginx -t && systemctl reload nginx
certbot --nginx -d alpago.coda-agency.net
```

Gunicorn runs a single worker with 8 threads, so the booking-reminder scheduler only runs once.
SQLite (`instance/alpago.db`) is fine for one venue. For MySQL:
- set `DATABASE_URL`;
- uncomment `mysqlclient` in `requirements.txt`.

**Automatic deploys.** `.github/workflows/deploy.yml` runs on every push to `main`:
1. Runs the smoke test on a fresh database.
2. SSHes into the server and runs `deploy/deploy.sh`: pull, install, migrate, seed, restart.

It needs three repository secrets:
- `VPS_HOST`
- `VPS_USER` (`deployer`)
- `VPS_SSH_KEY` (a private key whose public half is in `~deployer/.ssh/authorized_keys`)

**Backups** (Admin → Backups, super admin only).
- Every night from 04:00 the app copies the database with SQLite's backup API, checks it and keeps it gzipped in `instance/backups/` (or `BACKUP_DIR`): the last 14 nights plus one copy a month for 6 months. Photos are archived once a week (last 4 kept).
- `deploy.sh` makes a copy before every migration (`flask --app wsgi backup --kind deploy`). Set `SKIP_DEPLOY_BACKUP=1` to skip it.
- A copy on the same disk does not survive a disk failure: every 7 days (Website → Extras) the latest copy is emailed to the monthly report addresses, if `SMTP_*` is set. Any copy can also be downloaded from the Backups page.
- A failed backup shows on the Backups page and the dashboard, and admins get a notification.

To restore, as root on the server (the Backups page shows these lines with the right paths):

```bash
systemctl stop alpago
cp /srv/alpago/instance/alpago.db /root/alpago-before-restore-$(date +%F-%H%M).db
gunzip -c /srv/alpago/instance/backups/alpago-db-YYYY-MM-DD-HHMM-daily.db.gz > /srv/alpago/instance/alpago.db
chown deployer:deployer /srv/alpago/instance/alpago.db
systemctl start alpago
```

---

## Project layout

```
app/
  __init__.py            app factory, modules, language, CSRF, errors
  config.py              development / production / testing settings
  models/                SQLAlchemy models (bookings, courts, POS, products, users, settings…)
  routes/                main, auth, admin, pos, booking, store, public blueprints
  services/              web push, reminders, Google Sheets
  utils/                 venue hours, formatting, permissions, rate limiting
  translations*.py       en / ar / ku strings
  templates/             admin/, pos/, auth/, main/, partials/, errors/
  static/                css, js, fonts, icons, sw.js, manifests, uploads/
migrations/              Alembic history (fresh for Alpago)
deploy/                  deploy.sh, systemd unit, nginx site
tests/smoke_admin.py     smoke test
tools/                   icon and template build scripts
run.py / wsgi.py / seed.py
```
