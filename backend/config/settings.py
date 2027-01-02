"""Séduisant platform settings. All deployment-specific values come from environment variables."""
import os
from datetime import timedelta
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=None):
    return os.environ.get(name, default)


def env_bool(name, default=False):
    return str(os.environ.get(name, default)).lower() in ("1", "true", "yes", "on")


SECRET_KEY = env("SECRET_KEY", "dev-insecure-key-change-me")
DEBUG = env_bool("DEBUG", False)
ALLOWED_HOSTS = [h for h in env("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h]
if env("RENDER_EXTERNAL_HOSTNAME"):
    ALLOWED_HOSTS.append(env("RENDER_EXTERNAL_HOSTNAME"))

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "django_filters",
    "corsheaders",
    "core",
    "catalog",
    "people",
    "bookings",
    "sales",
    "workforce",
    "compensation",
]

MIDDLEWARE = [
    "core.middleware.HealthCheckMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.gzip.GZipMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.RequestContextMiddleware",
    "core.middleware.AuditTrailMiddleware",
]

ROOT_URLCONF = "config.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": [
            "django.template.context_processors.request",
            "django.contrib.auth.context_processors.auth",
            "django.contrib.messages.context_processors.messages",
        ]},
    }
]
WSGI_APPLICATION = "config.wsgi.application"

# --- Database: PostgreSQL with psycopg3 connection pooling (one small pool per worker process) ---
DATABASES = {
    "default": dj_database_url.parse(
        env("DATABASE_URL", "postgres://postgres:postgres@localhost:5432/seduisant"), conn_max_age=0
    )
}
DATABASES["default"].setdefault("OPTIONS", {})
if env_bool("DB_POOL", True):
    DATABASES["default"]["OPTIONS"]["pool"] = {
        "min_size": int(env("DB_POOL_MIN", 1)),
        "max_size": int(env("DB_POOL_MAX", 8)),
        "timeout": 10,
        "max_idle": 300,   # Django already health-checks each pooled connection before use
    }
DATABASES["default"]["OPTIONS"]["options"] = "-c statement_timeout=15000"

# --- Cache: Redis when available ---
if env("REDIS_URL"):
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": env("REDIS_URL"),
            "OPTIONS": {"CLIENT_CLASS": "django_redis.client.DefaultClient", "IGNORE_EXCEPTIONS": True},
            "TIMEOUT": 300,
        }
    }
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

AUTH_USER_MODEL = "core.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

LANGUAGE_CODE = "en"
TIME_ZONE = "Asia/Kuala_Lumpur"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    # Files go in the database unless an S3 bucket is configured: never on the server's disk, which Render wipes
    # on every deploy. (Tests and local development use the same database storage.)
    "default": {"BACKEND": "core.storage.DatabaseStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
# Uploaded files (selfies, MC documents). Render disks are not shared between instances, so production
# uses S3-compatible object storage (AWS S3, Cloudflare R2, DigitalOcean Spaces …) when a bucket is set.
if env("AWS_STORAGE_BUCKET_NAME"):
    STORAGES["default"] = {"BACKEND": "storages.backends.s3.S3Storage"}
    AWS_S3_ENDPOINT_URL = env("AWS_S3_ENDPOINT_URL")  # needed for R2 / Spaces
    AWS_S3_REGION_NAME = env("AWS_S3_REGION_NAME", "ap-southeast-1")
    AWS_DEFAULT_ACL = None
    AWS_QUERYSTRING_AUTH = True        # private files, signed short-lived links
    AWS_QUERYSTRING_EXPIRE = 600
MEDIA_URL = "media/"
MEDIA_ROOT = Path(env("MEDIA_ROOT", BASE_DIR / "media"))
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["core.sessions.Auth"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["core.renderers.ORJSONRenderer"],
    "DEFAULT_FILTER_BACKENDS": ["django_filters.rest_framework.DjangoFilterBackend"],
    "DEFAULT_PAGINATION_CLASS": "core.pagination.Pagination",
    "PAGE_SIZE": 50,
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.AnonRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"anon": "60/min", "otp": "5/min"},
    "EXCEPTION_HANDLER": "core.errors.exception_handler",
}
if DEBUG:
    REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"].append("rest_framework.renderers.BrowsableAPIRenderer")

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=int(env("JWT_ACCESS_MINUTES", 30))),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=int(env("JWT_REFRESH_DAYS", 14))),
    "ROTATE_REFRESH_TOKENS": True,
    "UPDATE_LAST_LOGIN": False,
}

def _origin(o):
    """Tolerate the usual typos: spaces, a trailing slash or path, a missing https://."""
    o = o.strip()
    if not o:
        return ""
    if "://" not in o:
        o = "https://" + o
    scheme, rest = o.split("://", 1)
    return f"{scheme}://{rest.split('/')[0]}"


CORS_ALLOWED_ORIGINS = [x for x in (_origin(o) for o in env(
    "CORS_ALLOWED_ORIGINS", "http://localhost:5173,http://localhost:5174").split(",")) if x]
# The Blueprint's own admin and client sites on Render are always allowed, even with a random suffix.
CORS_ALLOWED_ORIGIN_REGEXES = [r"^https://seduisant-(admin|app)(-[a-z0-9]+)*\.onrender\.com$"]
from corsheaders.defaults import default_headers  # noqa: E402

# The apps identify the device on every request (clock-in device check, audit trail).
CORS_ALLOW_HEADERS = (*default_headers, "x-device-id", "x-clock-display")
CORS_PREFLIGHT_MAX_AGE = 86400

# --- Celery (background worker + scheduler) ---
CELERY_BROKER_URL = env("REDIS_URL", "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = None
CELERY_TASK_ALWAYS_EAGER = env_bool("CELERY_EAGER", False)
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_PUBLISH_RETRY = False
CELERY_BROKER_CONNECTION_TIMEOUT = 2

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", True)
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_CONTENT_TYPE_NOSNIFF = True

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
}

# --- Business settings (all overridable per deployment; most are also editable in the Settings table) ---
SEDUISANT = {
    "CURRENCY": os.environ.get("CURRENCY", "MYR"),
    # Supplier details for LHDN e-Invoices (filled in by HQ under e-Invoice → Company details).
    "EINVOICE": {"name": "", "tin": "", "brn": "", "sst": "", "ttx": "", "msic": "96020",
                 "activity": "Hairdressing and other beauty treatment", "phone": "", "email": "",
                 "address": {"line1": "", "line2": "", "line3": "", "city": "", "postcode": "", "state": "",
                             "country": "MYS"},
                 "tax_type": "06", "tax_reason": ""},
    "STAFF_REMINDER_MINUTES": 60,
    "SLOT_MINUTES": 15,
    "CLIENT_PAYMENT_HOLD_MINUTES": 15,          # client checkout hold before a slot is released
    "STAFF_BOOKING_REMINDER_DAYS": 3,           # reminder for staff-made unpaid bookings
    "STAFF_BOOKING_RELEASE_DAYS": 2,            # release if still unpaid
    "FREE_CHANGE_HOURS": 48,
    "CLIENT_CONFIRM_HOURS": 48,                 # dual confirmation window before flagging
    "TARGET_NOT_ACHIEVED_FACTOR": "0.5",        # commission & service point factor when target is missed
    "EXTRA_HOURS_MIN_MINUTES": 30,
    "EXTRA_HOURS_BUFFER_MINUTES": 15,           # clean-up time allowed after an over-running appointment
    "PIN_MAX_ATTEMPTS": 3,
    "PIN_LOCK_MINUTES": 15,
    "KIOSK_QR_WINDOW_SECONDS": 30,              # the front-desk clock-in QR changes every 30 seconds
    "KIOSK_QR_GRACE_SECONDS": 3,                # a scan sent just as the code changed still counts
    "STAFF_QR_SECONDS": 30,                     # a staff member's own clock-in QR works for 30 seconds, once
    # Late / leaving early: compared with her rostered shift (or these times when she has no shift that day)
    "CLOCK_DISPLAY_PASSWORD": "",              # hashed; set in Settings. "" = the public clock-in display is off
    "CLOCK_DISPLAY_VERSION": 1,                 # bumped when the password changes: every tablet enters it again
    "SP_BELOW_TARGET_PERCENT": "2.5",          # service points when the monthly target isn't reached (no plan)
    "ROSTER_AUTO_WEEKS": 4,                    # keep the roster filled this many weeks ahead from working hours (0 = off)
    "DUTY_LOCK": True,                         # outlet staff / managers only use clients, bookings, sales while clocked in
    "PIN_SAME_DAY_BOOKING": False,             # outlet staff need the daily PIN to book for today
    "PIN_CHANGE_BEAUTICIAN": False,            # ... to change the beautician / assign a stand-in
    "PIN_CANCEL_OR_MOVE": True,                # ... to cancel or move a booking
    "TRIAL_CREDIT_DAYS": 30,                    # a paid first trial can be taken off a package within this many days (0 = any time)
    "REFERRAL_GIFT_SERVICE": "",                # treatment (id) a referred client gets free; "" = no gift
    "REFERRAL_GIFT_DAYS": 90,                   # days she has to use it
    "ATTENDANCE_LATE_GRACE_MIN": 5,             # clocking in more than this after the start counts as late
    "ATTENDANCE_EARLY_GRACE_MIN": 0,            # clocking out more than this before the end counts as leaving early
    "ATTENDANCE_DEFAULT_START": "10:00",
    "ATTENDANCE_DEFAULT_END": "19:00",
    "ATTENDANCE_PENALTY_MODE": "NONE",          # NONE / DEDUCT / FIXED / ALLOWANCE (workforce/penalty.py)
    "ATTENDANCE_PENALTY_COUNT_EARLY": True,     # leaving early counts like being late
    "ATTENDANCE_PENALTY_HOURS_PER_DAY": 8,
    "ATTENDANCE_PENALTY_FIXED": 0,
    "ATTENDANCE_ALLOWANCE_AMOUNT": 0,
    "ATTENDANCE_ALLOWANCE_MAX_LATES": 3,        # allowance paid only with fewer lates than this
    "CLOCK_SELFIE_REQUIRED": False,             # staff scanning the front-desk QR must also take a selfie
    "OTP_DEV_ECHO": env_bool("OTP_DEV_ECHO", DEBUG),
    # Staff console second factor: "required" (authenticator app for every staff login), "optional" or "off".
    "STAFF_MFA": env("STAFF_MFA", "required"),
    # Set once an SMS gateway is connected in core.tasks.send_sms ("" = none yet).
    "SMS_PROVIDER": env("SMS_PROVIDER", ""),
    "CLIENT_OTP": env_bool("CLIENT_OTP", False),   # members use mobile + password; SMS codes for clients are off
    # Clients only book treatments staff sold them (sessions in My packages); they can't see services / packages.
    "CLIENT_BOOK_OWNED_ONLY": True,
    # Which clients staff without outlet / HQ client access see: OWN (assigned, tagged or served), OUTLET, ALL, NONE.
    "STAFF_CLIENT_ACCESS": "OWN",
    # Staff sell at the maximum price and may give up to this % off (0 = no discount) on an invoice (per kind; per item overrides).
    "PRICING_RULE": "DISCOUNT",            # DISCOUNT | RANGE (old: anywhere between minimum and maximum)
    "MAX_DISCOUNT_SERVICE": "0",
    "MAX_DISCOUNT_PACKAGE": "0",
    "MAX_DISCOUNT_PRODUCT": "0",
    "PAYMENT_PROVIDER": env("PAYMENT_PROVIDER", "mock"),       # mock | stripe
    # Clients pay at the outlet (card terminal, cash, DuitNow QR…); staff mark invoices paid. True = also pay in the app.
    "ONLINE_PAYMENTS": env_bool("ONLINE_PAYMENTS", False),
    "APP_PRODUCT_PRICES": env_bool("APP_PRODUCT_PRICES", False),
    "CLIENT_SEARCH_ALL_OUTLETS": env_bool("CLIENT_SEARCH_ALL_OUTLETS", True),   # staff find clients of every outlet   # client app: show product prices and let her buy
    # Where Stripe sends the client back after paying (the client app).
    "CLIENT_APP_URL": env("CLIENT_APP_URL", "https://seduisant-app.onrender.com"),
    "FACE_MATCH_PROVIDER": env("FACE_MATCH_PROVIDER", "review"),
}
FIELD_ENCRYPTION_KEY = env("FIELD_ENCRYPTION_KEY", "")

# ---------------------------------------------------------------- error monitoring (Sentry)
# Set SENTRY_DSN on the API, worker and beat services to turn it on. No personal data is sent: no user names, emails,
# IPs, cookies, request bodies or query strings — only the error, the page and the user's internal id and role.
SENTRY_DSN = env("SENTRY_DSN", "")
if SENTRY_DSN:
    import sentry_sdk

    def _scrub(event, hint):
        req = event.get("request") or {}
        for k in ("data", "cookies", "query_string", "env"):
            req.pop(k, None)
        hdrs = req.get("headers") or {}
        req["headers"] = {k: v for k, v in hdrs.items() if k.lower() in ("user-agent", "content-type", "referer", "host")}
        user = event.get("user") or {}
        event["user"] = {k: v for k, v in user.items() if k in ("id", "role")}
        return event

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        environment=env("SENTRY_ENVIRONMENT", "production"),
        release=env("RENDER_GIT_COMMIT", "") or None,
        send_default_pii=False,
        traces_sample_rate=float(env("SENTRY_TRACES_RATE", "0") or 0),
        before_send=_scrub,
        max_request_body_size="never",
    )
