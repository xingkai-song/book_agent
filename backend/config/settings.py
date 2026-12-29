"""公网进程只读部署环境，绝不加载单机 .env。"""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parents[2]
SECRET_KEY = os.getenv("SHUBAN_SECRET")
if not SECRET_KEY:
    raise ImproperlyConfigured("请先设置 SHUBAN_SECRET，参见 docs/deployment.md。")
KEYRING = os.environ.get("SHUBAN_KEYRING", "")
ALLOWED_HOSTS = os.getenv("SHUBAN_HOSTS", "localhost,127.0.0.1").split(",")
TLS = os.getenv("SHUBAN_LOCAL") != "1"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = TLS
SECURE_HSTS_SECONDS = 86400 if TLS else 0
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_FAILURE_VIEW = "backend.config.http.csrf_failure"
LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
ROOT_URLCONF = "backend.config.urls"
WSGI_APPLICATION = "backend.config.wsgi.application"
INSTALLED_APPS = ["django.contrib." + name for name in (
    "admin", "auth", "contenttypes", "sessions", "messages", "staticfiles",
)] + ["backend.apps.BackendConfig"]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "backend.config.http.private_api",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [dict(BACKEND="django.template.backends.django.DjangoTemplates", APP_DIRS=True,
                  OPTIONS={"context_processors": [
                      "django.template.context_processors.request",
                      "django.contrib.auth.context_processors.auth",
                      "django.contrib.messages.context_processors.messages",
                  ]})]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation." + name}
    for name in ("UserAttributeSimilarityValidator", "MinimumLengthValidator",
                 "CommonPasswordValidator", "NumericPasswordValidator")
]
DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql",
    "NAME": os.getenv("PGDATABASE", "shuban"), "USER": os.getenv("PGUSER", "postgres"),
    "HOST": os.getenv("PGHOST", "127.0.0.1"), "PORT": os.getenv("PGPORT", "5432"),
    "PASSWORD": os.getenv("PGPASSWORD", ""), "CONN_MAX_AGE": 0,
}}
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "data/admin-static"
MEDIA_ROOT = Path(os.getenv("SHUBAN_FILES", BASE_DIR / "data/private"))
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage", "OPTIONS": {
        "file_permissions_mode": 0o600, "directory_permissions_mode": 0o700,
    }},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
if bucket := os.getenv("SHUBAN_BUCKET"):
    STORAGES = {
        "default": {"BACKEND": "storages.backends.s3.S3Storage", "OPTIONS": {
            "bucket_name": bucket, "endpoint_url": os.getenv("SHUBAN_S3_ENDPOINT"),
            "file_overwrite": False, "default_acl": None,
        }},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
MAX_UPLOAD = 64 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 65536
BGE_URL = os.getenv("SHUBAN_BGE_URL", "http://127.0.0.1:8091")
BGE_TOKEN = os.getenv("SHUBAN_BGE_TOKEN", "")
INDEX_BATCH = int(os.getenv("SHUBAN_BATCH", "16"))
LEASE_SECONDS = 120
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"backend": {"handlers": ["console"], "level": os.getenv("SHUBAN_LOG_LEVEL", "INFO"),
                           "propagate": False}},
}

# 版本同时固定提示词和编排规则。Worker 仍可接管注册表内的其他兼容版本。
READING_STRATEGY = ("base", 1)
