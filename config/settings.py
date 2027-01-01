"""SkulGen backend settings.

Everything environment-specific comes from environment variables (or a local
.env file, which is never committed). See .env.example.
"""

import sys
from datetime import timedelta
from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured  # noqa: F401

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(DEBUG=(bool, False), ALLOWED_HOSTS=(list, []))
environ.Env.read_env(BASE_DIR / ".env")

DEBUG = env("DEBUG")

SECRET_KEY = env("SECRET_KEY", default="") or (
    "insecure-dev-key-do-not-use-in-production-0123456789" if DEBUG else None
)
if not SECRET_KEY:
    raise RuntimeError("SECRET_KEY must be set when DEBUG is off.")

ALLOWED_HOSTS = env("ALLOWED_HOSTS") or (
    ["localhost", "127.0.0.1", "10.0.2.2", "testserver"] if DEBUG else []
)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "apps.core",
    "apps.accounts",
    "apps.credentials",
    "apps.organizations",
    "apps.billing",
    "apps.console",
    "apps.schools",
    "apps.students",
    "apps.academics",
    "apps.timetable",
    "apps.lesson_attendance",
    "apps.lesson_delivery",
    "apps.weekly_learning",
    "apps.assignments",
    "apps.assessments",
    "apps.report_cards",
    "apps.class_teachers",
    "apps.class_register",
    "apps.cbt",
    "apps.domains",
    "apps.notifications",
    "apps.announcements",
    "apps.leads",
    "apps.promotions",
    "apps.access",
    "apps.sync",
    "apps.owner",
    "apps.structure",
    "apps.designs",
    "apps.printing",
    "apps.papers",
    "apps.payroll",
    "apps.concessions",
    "apps.financeledger",
    "apps.schoolstore",
    "apps.cashbook",
    "apps.dashboards",
    "apps.schoollife",
    "apps.administration",
    "apps.transport",
    "apps.bankconnect",
    "apps.receivables",
    "apps.smartcollect",
    "apps.mandates",
    "apps.media",
    "apps.staff",
    "apps.invitations",
    "apps.alumni",
    "apps.transferverify",
    "apps.unions",
    "apps.terminals",
    "apps.fingerprints",
    "apps.releases",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.core.web_app.WebAppAccessMiddleware",
    # After the web app's access headers, so a browser can read the "update required" answer.
    "apps.releases.middleware.UpdateRequiredMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "apps.domains.middleware.SchoolHostMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": env.db("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}")
}

# With no REDIS_URL, Django's default local-memory cache is used: fine for one process (local
# development, a single-worker deployment), but the DRF rate-limit throttles below share it, so
# with N gunicorn workers each has its own copy and the real ceiling is N times looser than
# configured. Set REDIS_URL in production to share it across every worker.
_redis_url = env("REDIS_URL", default="")
if _redis_url:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": _redis_url,
        }
    }

AUTH_USER_MODEL = "accounts.User"

if "test" in sys.argv:
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-gb"
TIME_ZONE = "Africa/Lagos"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "apps.accounts.jwt.SchoolOSJWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_THROTTLE_CLASSES": (
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
    ),
    "DEFAULT_THROTTLE_RATES": {
        "anon": "30/min", "user": "600/min",
        "invite_preview": "20/min" if "test" not in sys.argv else "10000/min",
        "invite_accept": "5/min" if "test" not in sys.argv else "10000/min",
        "bank_webhook": "300/min" if "test" not in sys.argv else "10000/min",
    },
    "DEFAULT_RENDERER_CLASSES": ("rest_framework.renderers.JSONRenderer",),
    "DEFAULT_PARSER_CLASSES": ("rest_framework.parsers.JSONParser",),
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    # A refresh token already spent by a rotation cannot be replayed (by whoever
    # stole an old one once it has been rotated past). Logout (auth/logout/)
    # blacklists it directly instead of waiting for that rotation.
    "BLACKLIST_AFTER_ROTATION": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

SYNC_ALLOW_UNLISTED_ENTITY_TYPES = env.bool(
    "SYNC_ALLOW_UNLISTED_ENTITY_TYPES", default=DEBUG
)
SYNC_MAX_PAYLOAD_BYTES = 256 * 1024

#: Explicit, default-off rollout control for the Phase C freemium premium-feature checks
#: (apps.billing.premium_access). The foundation and its call sites are wired in regardless;
#: this flag alone decides whether an unpaid school is actually refused. Default False means
#: installing this code changes nothing for any real school until this is deliberately
#: switched on, per "do not activate premium restrictions without final approval".
PREMIUM_ENFORCEMENT_ENABLED = env.bool("PREMIUM_ENFORCEMENT_ENABLED", default=False)

ACCESS_BLOCK_GRACE_HOURS = env.int("ACCESS_BLOCK_GRACE_HOURS", default=48)

INVITATION_TTL_DAYS = env.int("INVITATION_TTL_DAYS", default=14)
INVITATION_LINK_SCHEME = "http" if DEBUG else "https"

# The proprietors' unions' own web address (e.g. https://union.skulgen.com), when the
# deployment gives them one. Empty means the union pages are only reached under the
# console's address. Only used to show staff the right link to hand to a union.
UNION_SITE_URL = env("UNION_SITE_URL", default="").rstrip("/")
# The addresses the SkulGen web app is served from (https://app.skulgen.com), comma-separated.
# A browser on one of these may call the API; see apps.core.web_app. Empty: none may.
WEB_APP_ORIGINS = [o.strip().rstrip("/") for o in env("WEB_APP_ORIGINS", default="").split(",") if o.strip()]
INVITATION_FALLBACK_HOST = env("INVITATION_FALLBACK_HOST", default="")
# When set (e.g. api.skulgen.com), every emailed invitation link uses this host,
# whatever web address the school has. For as long as schools' own addresses
# (<name>.skulgen.com) are not served by this server, a link on them would lead
# nowhere; this host serves the invitation pages (/invite/...) itself.
INVITATION_LINK_HOST = env("INVITATION_LINK_HOST", default="")

# Where a printed document's QR code sends whoever scans it (apps/designs/web.py), and how many checks one internet
# address may make an hour.
DOCUMENT_CHECK_URL = env("DOCUMENT_CHECK_URL", default="https://api.skulgen.com/verify")
DOCUMENT_CHECKS_PER_HOUR = env.int("DOCUMENT_CHECKS_PER_HOUR", default=120)
# The part of a print order paid before it is printed (apps/printing/pricing.py). A placeholder until the team decides
# (docs/features/print.md 13, item 1).
PRINT_DEPOSIT_PERCENT = env.int("PRINT_DEPOSIT_PERCENT", default=50)
# Paying for print orders (apps/printing/payments.py). Online payment uses SkulGen's own Paystack account
# (PAYSTACK_SECRET_KEY, the same as subscriptions); Paystack sends the payer back here afterwards (empty: to the
# callback set on SkulGen's Paystack dashboard). A bank transfer is offered only once all three account details are set.
PRINT_PAYSTACK_CALLBACK_URL = env("PRINT_PAYSTACK_CALLBACK_URL", default="")
PRINT_TRANSFER_BANK = env("PRINT_TRANSFER_BANK", default="")
PRINT_TRANSFER_ACCOUNT_NAME = env("PRINT_TRANSFER_ACCOUNT_NAME", default="")
PRINT_TRANSFER_ACCOUNT_NUMBER = env("PRINT_TRANSFER_ACCOUNT_NUMBER", default="")
# Where partner printers sign in (apps/console/printer_views.py), for the email telling them of a new job.
PRINTER_PORTAL_URL = env("PRINTER_PORTAL_URL", default="https://console.skulgen.com/printer/")
# Where the welcome email tells a new staff member to sign in (apps.invitations.welcome):
# the web app, and the page the Android app is downloaded from.
SIGN_IN_WEB_URL = env("SIGN_IN_WEB_URL", default="https://app.skulgen.com").rstrip("/")
APP_DOWNLOAD_URL = env("APP_DOWNLOAD_URL", default="https://skulgen.com/download/")
# The console's own address, for links in emails to SkulGen staff (apps.leads): the path (/console/...) is added to it.
CONSOLE_PUBLIC_URL = env("CONSOLE_PUBLIC_URL", default="https://console.skulgen.com").rstrip("/")
# The public website (skulgen.com): its "Request a demo" form posts to /demo-request/ here and comes back to /thanks/ there.
# Comma-separated; the first is where people are sent back to. A page on one of these may also send the form from script.
MARKETING_SITE_URLS = [u.strip().rstrip("/") for u in env("MARKETING_SITE_URLS", default="https://skulgen.com,https://www.skulgen.com").split(",") if u.strip()]
# How many demo requests one internet address may send in an hour before the form says to wait.
DEMO_REQUESTS_PER_HOUR = env.int("DEMO_REQUESTS_PER_HOUR", default=8)
# Where an app installed from Google Play is sent to update (apps.releases).
PLAY_STORE_URL = env("PLAY_STORE_URL", default="https://play.google.com/store/apps/details?id=com.skulgen.app")

# How email leaves the server: EMAIL_URL (any SMTP relay, e.g. Brevo's with an SMTP key),
# or BREVO_API_KEY (Brevo's web API). With neither, production refuses to send rather
# than dropping mail silently.
BREVO_API_KEY = env("BREVO_API_KEY", default="")
_email_url = env("EMAIL_URL", default="" if BREVO_API_KEY or not DEBUG else "consolemail://")
if _email_url:
    vars().update(env.email_url_config(_email_url))
elif BREVO_API_KEY:
    EMAIL_BACKEND = "apps.core.brevo_mail.BrevoAPIBackend"
else:
    EMAIL_BACKEND = "apps.invitations.mail.NotConfiguredBackend"
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="SkulGen <no-reply@skulgen.com>")
# Who hears about trouble on the server itself, e.g. a nightly backup that failed (send_ops_alert).
OPS_ALERT_EMAIL = env("OPS_ALERT_EMAIL", default="hello@skulgen.com")

# Campaigns (apps.announcements): the address this server is reached on from the
# internet, for links and pictures in campaign emails (https://api.skulgen.com).
PUBLIC_BASE_URL = env("PUBLIC_BASE_URL", default="https://api.skulgen.com").rstrip("/")
# The API's own public address, for the payment-notification (webhook) addresses a school pastes into its Paystack or Monnify
# dashboard (apps.bankconnect, apps.mandates). Without it a school was shown only the tail of the address.
SCHOOLOS_PUBLIC_API_URL = env("SCHOOLOS_PUBLIC_API_URL", default=f"{PUBLIC_BASE_URL}/api/v1").rstrip("/")
CAMPAIGN_FROM_EMAIL = env("CAMPAIGN_FROM_EMAIL", default="") or DEFAULT_FROM_EMAIL
# Campaign texts go through Termii (apps.announcements.termii). The base URL is the
# account's own, from the Termii dashboard; the sender ID must be approved by Termii.
# With no key, campaigns cannot be sent by SMS and the console says so.
TERMII_API_KEY = env("TERMII_API_KEY", default="")
TERMII_BASE_URL = env("TERMII_BASE_URL", default="").rstrip("/")
TERMII_SENDER_ID = env("TERMII_SENDER_ID", default="SkulGen")
TERMII_CHANNEL = env("TERMII_CHANNEL", default="generic")

# SkulGen SaaS payment collection. Secret keys are server-only; native/web
# clients receive only provider checkout URLs/access codes created by this API.
PAYSTACK_SECRET_KEY = env("PAYSTACK_SECRET_KEY", default="")
PAYSTACK_API_BASE_URL = env("PAYSTACK_API_BASE_URL", default="https://api.paystack.co")
PAYSTACK_CALLBACK_URL = env("PAYSTACK_CALLBACK_URL", default="")
# A conservative default, not a value taken from Paystack's own documented session
# lifetime: how long an unresolved checkout attempt (apps.billing.payments) stays eligible
# to be handed back to a second checkout request for the same invoice, rather than treated
# as abandoned and superseded by a fresh one. Confirm against Paystack's actual hosted
# checkout session lifetime before relying on this in production.
PAYMENT_ATTEMPT_REUSE_WINDOW_MINUTES = env.int("PAYMENT_ATTEMPT_REUSE_WINDOW_MINUTES", default=30)

# Bank / collection-provider connections (apps.bankconnect). Provider credentials are sealed
# with these keys before they reach the database: newest key first, older keys stay listed
# until every record has been re-sealed. With no key the app refuses to store a credential.
BANKCONNECT_SECRET_KEYS = env.list("BANKCONNECT_SECRET_KEYS", default=[])
# The sandbox connector produces synthetic transactions: never on unless asked for.
BANKCONNECT_ENABLE_SANDBOX = env.bool("BANKCONNECT_ENABLE_SANDBOX", default=DEBUG)
# Smart Money Collection talks to the school's own provider account (Paystack, Monnify) over HTTPS only.
COLLECTION_ALLOW_HTTP = env.bool("COLLECTION_ALLOW_HTTP", default=False)
# Smart Money Collection makes provider calls from a durable job queue, never inside a database transaction. A worker
# (`manage.py run_collection_jobs --loop`) drains it. Where no worker runs (a small school on one server, local development) the server
# drains a bounded slice itself when a batch is started and while its progress is being watched.
SMART_COLLECTION_INLINE_JOBS = env.bool("SMART_COLLECTION_INLINE_JOBS", default=True)
SMART_COLLECTION_INLINE_SECONDS = env.int("SMART_COLLECTION_INLINE_SECONDS", default=8)

# Mandates & Direct Debit (apps.mandates) is a separate payment path: Remita and Lendsqr, connected with the school's own credentials.
# The sandbox mandate provider is synthetic and never on unless asked for.
MANDATES_ENABLE_SANDBOX = env.bool("MANDATES_ENABLE_SANDBOX", default=DEBUG)
# Lendsqr's Developer APIs say a live account needs the organisation to be licensed as a lender (or otherwise legally entitled) and to have
# passed Lendsqr's KYC. SkulGen never claims a school is eligible: a LIVE Lendsqr connection is refused until an operator has confirmed
# the provider, commercial and compliance position and switched this on. Test mode is unaffected.
MANDATES_LENDSQR_LIVE_ENABLED = env.bool("MANDATES_LENDSQR_LIVE_ENABLED", default=False)
# Lendsqr publishes how long a payer has to activate a mandate (currently 168 hours) and how long NIBSS takes to make it debit-ready
# (currently "up to 2 hours"). These are Lendsqr's rules, kept here (not in SkulGen's business code) so a change at Lendsqr is a setting.
# The provider's own answer is used whenever it gives one.
MANDATES_LENDSQR_ACTIVATION_WINDOW_HOURS = env.int("MANDATES_LENDSQR_ACTIVATION_WINDOW_HOURS", default=168)
MANDATES_LENDSQR_DEBIT_SETUP_MINUTES = env.int("MANDATES_LENDSQR_DEBIT_SETUP_MINUTES", default=120)
# Remita publishes only its demo host for Direct Debit. The live host is not in that documentation, so it is never assumed: an operator
# sets it here (and Remita requires a UAT before go-live), and a live Remita connection is refused until then.
MANDATES_REMITA_LIVE_BASE_URL = env("MANDATES_REMITA_LIVE_BASE_URL", default="")
# Where the payer prints Remita's mandate form (its own documented address on the demo host): unset for live, the form link is then not offered.
MANDATES_REMITA_LIVE_FORM_BASE_URL = env("MANDATES_REMITA_LIVE_FORM_BASE_URL", default="")
# Debit instructions are sent from a durable job queue, never inside a database transaction. A worker (`manage.py run_mandate_jobs --loop`)
# drains it; where none runs, the server drains a bounded slice itself after a batch is started and while its progress is watched.
MANDATES_INLINE_JOBS = env.bool("MANDATES_INLINE_JOBS", default=True)
MANDATES_INLINE_SECONDS = env.int("MANDATES_INLINE_SECONDS", default=8)

# SkulGen Media & Files (apps.media): the one canonical file/attachment service every feature reuses (student
# and staff documents, profile photos, the school logo, Gallery, Community, excursion and incident evidence,
# generated receipts, future messaging attachments). "local" writes to MEDIA_LOCAL_ROOT and is for development
# and tests only; "s3" talks to any S3-compatible object store (Wasabi included) through MEDIA_S3_ENDPOINT_URL,
# never a host hard-coded to one provider. Credentials are never returned to a client: only short-lived presigned
# upload/download URLs (S3) or an authenticated stream through this server (local).
MEDIA_STORAGE_BACKEND = env("MEDIA_STORAGE_BACKEND", default="local")
MEDIA_LOCAL_ROOT = env("MEDIA_LOCAL_ROOT", default=str(BASE_DIR / "media_storage"))
MEDIA_S3_BUCKET = env("MEDIA_S3_BUCKET", default="")
MEDIA_S3_REGION = env("MEDIA_S3_REGION", default="")
MEDIA_S3_ENDPOINT_URL = env("MEDIA_S3_ENDPOINT_URL", default="")
MEDIA_S3_ACCESS_KEY = env("MEDIA_S3_ACCESS_KEY", default="")
MEDIA_S3_SECRET_KEY = env("MEDIA_S3_SECRET_KEY", default="")
# How long a presigned/streamed download address is good for once issued.
MEDIA_DOWNLOAD_URL_TTL_SECONDS = env.int("MEDIA_DOWNLOAD_URL_TTL_SECONDS", default=300)
# Verifying an upload and building its thumbnail run from a durable job queue, never inside a database
# transaction. A worker (`manage.py run_media_jobs --loop`) drains it; where none runs, the server drains a
# bounded slice itself right after a request that just enqueued something.
MEDIA_INLINE_JOBS = env.bool("MEDIA_INLINE_JOBS", default=True)
MEDIA_INLINE_SECONDS = env.int("MEDIA_INLINE_SECONDS", default=8)

PLATFORM_DOMAIN = env("PLATFORM_DOMAIN", default="")
ANDROID_APP_PACKAGE = env("ANDROID_APP_PACKAGE", default="")
ANDROID_CERT_SHA256 = env.list("ANDROID_CERT_SHA256", default=[])

if not DEBUG:
    SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=True)
    # Attendance terminals call /iclock/ themselves, and most of them can only speak plain HTTP.
    SECURE_REDIRECT_EXEMPT = [r"^iclock/"]
    # A real deployment terminates TLS at a reverse proxy or load balancer in front of this
    # process, so Django itself only ever sees plain HTTP; without this, SECURE_SSL_REDIRECT
    # treats every request as insecure and redirects it right back to itself. Only safe when
    # that proxy is trusted to set (or strip any client-supplied) X-Forwarded-Proto itself,
    # which every standard one (nginx, Caddy, ALB, Cloudflare) does. Set
    # TRUST_PROXY_SSL_HEADER=False if this process ever receives TLS directly instead.
    if env.bool("TRUST_PROXY_SSL_HEADER", default=True):
        SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=31536000)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = "same-origin"
    X_FRAME_OPTIONS = "DENY"
