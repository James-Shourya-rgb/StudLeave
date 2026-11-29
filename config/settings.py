"""
StudLeave — LNMIIT PhD Scholar Leave Management Portal.

Settings are environment-driven so the same code runs locally on SQLite and
in a deployment on PostgreSQL. Every value has a safe local-development
default; production deployments must set the environment variables listed in
README.md.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


SECRET_KEY = os.environ.get(
    "STUDLEAVE_SECRET_KEY",
    "dev-only-insecure-key-change-me-0c1f5d0e9b6a4f0b8a2d7c3e1f9a6b4d",
)
DEBUG = env_bool("STUDLEAVE_DEBUG", True)
ALLOWED_HOSTS = [h.strip() for h in os.environ.get(
    "STUDLEAVE_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1],testserver").split(",") if h.strip()]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "core",
    "accounts",
    "leaves",
    "ta",
    "notifications",
    "audit",
    "adminpanel",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.ActiveUserMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.portal",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# --- Database --------------------------------------------------------------
# SQLite by default. Set STUDLEAVE_DB_ENGINE=postgresql plus the STUDLEAVE_DB_*
# variables to use PostgreSQL (requires `pip install psycopg`).
if os.environ.get("STUDLEAVE_DB_ENGINE", "sqlite").lower().startswith("postgres"):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.environ.get("STUDLEAVE_DB_NAME", "studleave"),
            "USER": os.environ.get("STUDLEAVE_DB_USER", "studleave"),
            "PASSWORD": os.environ.get("STUDLEAVE_DB_PASSWORD", ""),
            "HOST": os.environ.get("STUDLEAVE_DB_HOST", "localhost"),
            "PORT": os.environ.get("STUDLEAVE_DB_PORT", "5432"),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Authentication ----------------------------------------------------------
# AllowAllUsersModelBackend lets the login form tell a deactivated user that
# their account is inactive instead of showing a generic error. Inactive
# users are still refused a session by AuthenticationForm.confirm_login_allowed
# and by core.middleware.ActiveUserMiddleware.
AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.AllowAllUsersModelBackend"]
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "core:home"
LOGOUT_REDIRECT_URL = "accounts:login"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Failed-login throttling (per username + IP).
# Show a "demo accounts" helper on the sign-in page (development/demo only).
SHOW_DEMO_LOGINS = env_bool("STUDLEAVE_SHOW_DEMO_LOGINS", DEBUG)

LOGIN_MAX_FAILURES = 5
LOGIN_LOCKOUT_SECONDS = 300

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

# --- Security headers ------------------------------------------------------
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 60 * 60 * 8
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
if not DEBUG:
    SESSION_COOKIE_SECURE = env_bool("STUDLEAVE_SECURE_COOKIES", True)
    CSRF_COOKIE_SECURE = env_bool("STUDLEAVE_SECURE_COOKIES", True)

# --- Internationalisation ----------------------------------------------------
LANGUAGE_CODE = "en-in"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True
DATE_FORMAT = "d M Y"
DATETIME_FORMAT = "d M Y, H:i"

# --- Static and uploaded files -------------------------------------------------
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# Supporting documents are stored OUTSIDE any publicly served directory and are
# only streamed through an authorised view (leaves:document_download).
PRIVATE_MEDIA_ROOT = Path(os.environ.get("STUDLEAVE_PRIVATE_MEDIA", BASE_DIR / "private_media"))
FILE_UPLOAD_MAX_MEMORY_SIZE = 2_621_440
DATA_UPLOAD_MAX_MEMORY_SIZE = 12 * 1024 * 1024

# --- Email -------------------------------------------------------------------
# The portal works without email. When email notifications are switched on in
# Admin > System settings, messages go through this backend (console by default).
EMAIL_BACKEND = os.environ.get("STUDLEAVE_EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
DEFAULT_FROM_EMAIL = os.environ.get("STUDLEAVE_FROM_EMAIL", "studleave-noreply@example.com")
EMAIL_HOST = os.environ.get("STUDLEAVE_EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.environ.get("STUDLEAVE_EMAIL_PORT", "25"))

MESSAGE_TAGS = {40: "error"}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"studleave": {"handlers": ["console"], "level": "INFO"}},
}

# Faster password hashing while running the automated test suite only.
import sys  # noqa: E402
if len(sys.argv) > 1 and sys.argv[1] == "test":
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    PRIVATE_MEDIA_ROOT = BASE_DIR / ".test_private_media"
