"""Production settings behavior under the provider-neutral environment contract.

Each case boots ``config.settings.production`` in a real subprocess with an
explicitly built environment (same pattern as ``tests/test_settings_matrix.py``)
so ambient shell variables or a developer's ``.env`` can never turn a probe
into a false pass. The checks stay on the public settings interface:
``DATABASES`` parsing, environment knobs, preserved security posture, and the
absence of the removed S3/AWS settings.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from django.test import SimpleTestCase

REPO_ROOT = Path(__file__).resolve().parent.parent
PRODUCTION_SETTINGS_PATH = REPO_ROOT / "config" / "settings" / "production.py"

DUMMY_SECRET_KEY = (
    "probe-only-insecure-key-0123456789-abcdefghij-ABCDEFGHIJ-xyz"
)
DUMMY_DATABASE_URL = (
    "postgres://ally:secret@db.example.com:6543/chemically"
    "?sslmode=require&connect_timeout=5"
)
OPTIONAL_ENV_KEYS = (
    "SECRET_KEY",
    "DATABASE_URL",
    "ALLOWED_HOSTS",
    "CSRF_TRUSTED_ORIGINS",
    "THROTTLE_RATE_SIMULATE",
    "THROTTLE_RATE_SCORES",
)

SETTINGS_SNIPPET = """
import json
import django

django.setup()
from django.conf import settings

aws_names = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_STORAGE_BUCKET_NAME",
    "AWS_S3_REGION_NAME",
    "AWS_S3_CUSTOM_DOMAIN",
    "AWS_S3_ENDPOINT_URL",
    "AWS_S3_USE_SSL",
    "AWS_S3_VERIFY",
    "AWS_S3_SIGNATURE_VERSION",
    "AWS_S3_ADDRESSING_STYLE",
    "AWS_LOCATION",
    "AWS_QUERYSTRING_AUTH",
)
print(json.dumps({
    "debug": settings.DEBUG,
    "allowed_hosts": settings.ALLOWED_HOSTS,
    "csrf_trusted_origins": settings.CSRF_TRUSTED_ORIGINS,
    "databases": settings.DATABASES,
    "installed_apps": settings.INSTALLED_APPS,
    "middleware": settings.MIDDLEWARE,
    "storages": settings.STORAGES,
    "static_root": str(settings.STATIC_ROOT),
    "base_dir": str(settings.BASE_DIR),
    "session_engine": settings.SESSION_ENGINE,
    "secure_ssl_redirect": settings.SECURE_SSL_REDIRECT,
    "secure_proxy_ssl_header": settings.SECURE_PROXY_SSL_HEADER,
    "session_cookie_secure": settings.SESSION_COOKIE_SECURE,
    "csrf_cookie_secure": settings.CSRF_COOKIE_SECURE,
    "hsts_seconds": settings.SECURE_HSTS_SECONDS,
    "hsts_include_subdomains": settings.SECURE_HSTS_INCLUDE_SUBDOMAINS,
    "hsts_preload": settings.SECURE_HSTS_PRELOAD,
    "content_type_nosniff": settings.SECURE_CONTENT_TYPE_NOSNIFF,
    "x_frame_options": settings.X_FRAME_OPTIONS,
    "rest_framework": settings.REST_FRAMEWORK,
    "aws_settings": [name for name in aws_names if hasattr(settings, name)],
    "origin_settings": [
        name
        for name in ("ORIGIN_HEADER_NAME", "ORIGIN_HEADER_SECRET")
        if hasattr(settings, name)
    ],
}))
"""


def _child_env(settings_module, extra_env=None):
    """Build a hermetic environment for one settings probe."""
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in OPTIONAL_ENV_KEYS
    }
    env["DJANGO_SETTINGS_MODULE"] = settings_module
    env["PATH"] = os.environ.get("PATH", "")
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["DOTENV_PATH"] = ""
    for noisy in ("PYTEST_CURRENT_TEST", "PYTEST_VERSION"):
        env.pop(noisy, None)
    if extra_env:
        env.update(extra_env)
    return env


def _settings_probe(extra_env=None, settings_module="config.settings.production"):
    env = _child_env(settings_module, extra_env)
    return subprocess.run(
        [sys.executable, "-c", SETTINGS_SNIPPET],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def _booted_settings(extra_env=None, settings_module="config.settings.production"):
    result = _settings_probe(extra_env, settings_module)
    if result.returncode != 0:
        raise AssertionError(
            f"{settings_module} could not boot; output:\n"
            + (result.stdout or "")
            + (result.stderr or "")
        )
    return json.loads(result.stdout)


def _production_env(**overrides):
    env = {"SECRET_KEY": DUMMY_SECRET_KEY, "DATABASE_URL": DUMMY_DATABASE_URL}
    env.update(overrides)
    return env


class ProductionDatabaseConfigTests(SimpleTestCase):
    """DATABASE_URL is required and parsed into Django's PostgreSQL config."""

    def test_database_url_parses_postgres_configuration_with_options(self):
        data = _booted_settings(_production_env())
        database = data["databases"]["default"]
        self.assertEqual(
            database["ENGINE"], "django.db.backends.postgresql"
        )
        self.assertEqual(database["NAME"], "chemically")
        self.assertEqual(database["USER"], "ally")
        self.assertEqual(database["PASSWORD"], "secret")
        self.assertEqual(database["HOST"], "db.example.com")
        self.assertEqual(str(database["PORT"]), "6543")
        self.assertEqual(database["CONN_MAX_AGE"], 0)
        options = database.get("OPTIONS", {})
        self.assertEqual(options.get("sslmode"), "require")
        self.assertEqual(str(options.get("connect_timeout")), "5")

    def test_url_query_cannot_override_conn_max_age_zero(self):
        env = _production_env(
            DATABASE_URL=DUMMY_DATABASE_URL + "&conn_max_age=600"
        )
        database = _booted_settings(env)["databases"]["default"]
        self.assertEqual(database["CONN_MAX_AGE"], 0)

    def test_missing_database_url_fails_fast(self):
        result = _settings_probe({"SECRET_KEY": DUMMY_SECRET_KEY})
        self.assertNotEqual(result.returncode, 0)
        combined = (result.stdout or "") + (result.stderr or "")
        self.assertIn("ImproperlyConfigured", combined)
        self.assertIn("DATABASE_URL", combined)


class ProductionEnvironmentTests(SimpleTestCase):
    """Provider-neutral env knobs configure hosts, origins, and security."""

    def test_defaults_and_security_posture_are_preserved(self):
        data = _booted_settings(_production_env())
        self.assertFalse(data["debug"])
        self.assertIn(".chemic-ally.xyz", data["allowed_hosts"])
        self.assertEqual(
            data["csrf_trusted_origins"],
            [
                "https://chemic-ally.xyz",
                "https://www.chemic-ally.xyz",
            ],
        )
        self.assertEqual(
            data["session_engine"],
            "django.contrib.sessions.backends.signed_cookies",
        )
        self.assertTrue(data["secure_ssl_redirect"])
        self.assertEqual(
            data["secure_proxy_ssl_header"],
            ["HTTP_X_FORWARDED_PROTO", "https"],
        )
        self.assertTrue(data["session_cookie_secure"])
        self.assertTrue(data["csrf_cookie_secure"])
        self.assertEqual(data["hsts_seconds"], 31536000)
        self.assertTrue(data["hsts_include_subdomains"])
        self.assertTrue(data["hsts_preload"])
        self.assertTrue(data["content_type_nosniff"])
        self.assertEqual(data["x_frame_options"], "DENY")
        rates = data["rest_framework"]["DEFAULT_THROTTLE_RATES"]
        self.assertEqual(rates["simulate"], "60/min")
        self.assertEqual(rates["scores"], "30/min")

    def test_allowed_hosts_and_csrf_origins_are_environment_configurable(self):
        data = _booted_settings(
            _production_env(
                ALLOWED_HOSTS="example.com .example.org",
                CSRF_TRUSTED_ORIGINS=(
                    "https://example.com https://app.example.com"
                ),
                THROTTLE_RATE_SIMULATE="120/min",
                THROTTLE_RATE_SCORES="5/min",
            )
        )
        self.assertIn("example.com", data["allowed_hosts"])
        self.assertIn(".example.org", data["allowed_hosts"])
        self.assertEqual(
            data["csrf_trusted_origins"],
            ["https://example.com", "https://app.example.com"],
        )
        rates = data["rest_framework"]["DEFAULT_THROTTLE_RATES"]
        self.assertEqual(rates["simulate"], "120/min")
        self.assertEqual(rates["scores"], "5/min")

    def test_whitenoise_middleware_storage_and_static_root_are_configured(self):
        data = _booted_settings(_production_env())
        middleware = data["middleware"]
        whitenoise = "whitenoise.middleware.WhiteNoiseMiddleware"
        security = "django.middleware.security.SecurityMiddleware"
        self.assertIn(whitenoise, middleware)
        self.assertEqual(
            middleware.index(whitenoise),
            middleware.index(security) + 1,
            "WhiteNoiseMiddleware must run directly after SecurityMiddleware",
        )
        self.assertEqual(
            data["storages"]["staticfiles"]["BACKEND"],
            "whitenoise.storage.CompressedManifestStaticFilesStorage",
        )
        self.assertNotIn(
            "config.storage_backends",
            json.dumps(data["storages"]),
            "production must not configure S3 storage backends",
        )
        self.assertEqual(
            data["static_root"],
            str(Path(data["base_dir"]) / "staticfiles"),
        )

    def test_s3_and_aws_settings_are_absent(self):
        data = _booted_settings(_production_env())
        self.assertEqual(data["aws_settings"], [])
        self.assertNotIn("storages", data["installed_apps"])
        source = PRODUCTION_SETTINGS_PATH.read_text(encoding="utf-8")
        for removed in (
            "RDS_",
            "AWS_STORAGE_BUCKET_NAME",
            "AWS_ACCESS_KEY_ID",
            "storage_backends",
            "S3Boto3Storage",
            "storages",
        ):
            self.assertNotIn(
                removed,
                source,
                f"production.py must not configure removed cloud setting "
                f"{removed!r}",
            )

    def test_origin_guard_middleware_and_settings_are_absent(self):
        data = _booted_settings(_production_env())
        self.assertNotIn(
            "chemically.middleware.OriginHeaderGuardMiddleware",
            data["middleware"],
        )
        self.assertEqual(data["origin_settings"], [])
        base_source = (REPO_ROOT / "config" / "settings" / "base.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("OriginHeaderGuardMiddleware", base_source)
        self.assertNotIn("ORIGIN_HEADER_", base_source)
        self.assertNotIn("'storages'", base_source)


class CiSettingsDatabaseTests(SimpleTestCase):
    """CI settings boot with placeholder DATABASE_URL and the dummy backend."""

    def test_ci_settings_boot_without_database_env_and_use_dummy_backend(self):
        data = _booted_settings(settings_module="config.settings.ci")
        self.assertEqual(
            data["databases"]["default"]["ENGINE"],
            "django.db.backends.dummy",
        )
