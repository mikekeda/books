"""
Django settings for the books project.
"""

import os

import requests
from django.core.exceptions import ImproperlyConfigured

SITE_ENV_PREFIX = "BOOKS"


def get_env_var(name: str, default: str = "") -> str:
    """Get a setting from the environment or, on the server, from Oracle Cloud instance metadata."""
    name = f"{SITE_ENV_PREFIX}_{name}"

    env_var = os.environ.get(name)
    if env_var is not None:
        return env_var

    # Local runs set BOOKS_DEBUG, so don't wait for a metadata service that isn't there.
    if os.environ.get(f"{SITE_ENV_PREFIX}_DEBUG"):
        return default

    try:
        res = requests.get(
            f"http://169.254.169.254/opc/v2/instance/metadata/{name}",
            headers={"Authorization": "Bearer Oracle"},
            timeout=2,
        )
        if res.status_code == 200:
            return res.text.strip()
    except requests.exceptions.RequestException:
        pass

    return default


# Build paths inside the project like this: os.path.join(BASE_DIR, ...)
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Off unless switched on explicitly. "False" and "0" really do mean off here.
DEBUG = get_env_var("DEBUG").lower() in ("1", "true", "yes")

SECRET_KEY = get_env_var("SECRET_KEY", "local-development-only" if DEBUG else "")
if not SECRET_KEY:
    raise ImproperlyConfigured("Set BOOKS_SECRET_KEY, or BOOKS_DEBUG=1 for a local run.")

ALLOWED_HOSTS = get_env_var("ALLOWED_HOSTS", "localhost,127.0.0.1" if DEBUG else "books.mkeda.me").split(",")

# Optional: without a key Google Books is skipped, because its shared anonymous quota is always used up.
GOOGLE_BOOKS_API_KEY = get_env_var("GOOGLE_BOOKS_API_KEY")


# Application definition

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.postgres",
    "django.contrib.staticfiles",
    "accounts",
    "catalog",
]

if DEBUG:
    # The Jenkins job runs `manage.py jenkins`, which writes the reports that the admin dashboard reads.
    INSTALLED_APPS += ["django_jenkins"]

JENKINS_TASKS = (
    "django_jenkins.tasks.run_pylint",
    "django_jenkins.tasks.run_pep8",
    "django_jenkins.tasks.run_pyflakes",
)

PROJECT_APPS = ["accounts", "catalog"]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "accounts.middleware.LoginRequired",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "books.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [os.path.join(BASE_DIR, "templates")],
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

WSGI_APPLICATION = "books.wsgi.application"


# Database

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": get_env_var("DB_NAME", "books"),
        "USER": get_env_var("DB_USER", "books_admin"),
        "PASSWORD": get_env_var("DB_PASSWORD"),
        "HOST": get_env_var("DB_HOST", "127.0.0.1"),
    }
}


# Accounts

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LOGIN_URL = "login"

LOGIN_REDIRECT_URL = "library"

LOGOUT_REDIRECT_URL = "login"

# Stay logged in on the phone for half a year after the last login.
SESSION_COOKIE_AGE = 60 * 60 * 24 * 180

# Sends the links for new accounts and forgotten passwords, from the domain that Athletes uses too.
EMAIL_BACKEND = f"django.core.mail.backends.{'console' if DEBUG else 'smtp'}.EmailBackend"
EMAIL_HOST = "smtp.mailgun.org"
EMAIL_PORT = 2525
EMAIL_USE_TLS = True
EMAIL_TIMEOUT = 10
EMAIL_HOST_USER = get_env_var("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = get_env_var("EMAIL_HOST_PASSWORD")
DEFAULT_FROM_EMAIL = "Books <books@info.mkeda.me>"

TIME_ZONE = "UTC"


# Static files (CSS, JavaScript, Images)

STATICFILES_DIRS = [os.path.join(BASE_DIR, "static")]

STATIC_URL = "/static/"

# Filled by collectstatic for nginx. Needed for the admin's own styles too.
STATIC_ROOT = "/home/debian/sites/cdn/books"


# Covers

MEDIA_ROOT = get_env_var("MEDIA_ROOT", os.path.join(BASE_DIR, "media"))

MEDIA_URL = "/media/"


# Errors go to stderr, which supervisor writes to error.log. Django's default would only email them.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
}


if not DEBUG:
    # Adds a fingerprint to file names, so that phones never run an old script after an update.
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"},
    }

    CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_SSL_REDIRECT = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
