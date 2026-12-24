"""Production-like static serving through WhiteNoise.

The production settings collect static assets into ``STATIC_ROOT`` and serve
them from the application process through WhiteNoise's compressed manifest
storage. This test runs under ``DEBUG=False`` with the production storage and
middleware stack, collects the real project assets into a temporary static
root, and requests a versioned asset through the full Django handler.
"""

import importlib.util
import os
import tempfile
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from django.contrib.staticfiles import finders
from django.contrib.staticfiles.storage import staticfiles_storage
from django.core.management import call_command
from django.test import Client, SimpleTestCase

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_SETTINGS_PATH = PROJECT_ROOT / "config" / "settings" / "production.py"

_PRODUCTION_ENV = {
    "SECRET_KEY": "test-secret-key-for-production-static-serving",
    "DATABASE_URL": "postgres://static:static@db.invalid:5432/static",
}


def _load_production_settings():
    with patch.dict(os.environ, _PRODUCTION_ENV):
        spec = importlib.util.spec_from_file_location(
            "config.settings.production_static_under_test",
            PRODUCTION_SETTINGS_PATH,
        )
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class ProductionStaticServingTests(SimpleTestCase):
    """A collected static asset is served with DEBUG=False and manifest URLs."""

    def test_collected_manifest_asset_is_served_through_middleware_stack(self):
        production = _load_production_settings()
        with tempfile.TemporaryDirectory() as static_root:
            with self.settings(
                DEBUG=False,
                ALLOWED_HOSTS=["testserver"],
                STATIC_URL="/static/",
                STATIC_ROOT=Path(static_root),
                STORAGES=production.STORAGES,
                MIDDLEWARE=production.MIDDLEWARE,
            ):
                call_command(
                    "collectstatic",
                    interactive=False,
                    verbosity=0,
                    clear=True,
                )
                static_url = staticfiles_storage.url("css/style.css")
                self.assertNotEqual(
                    static_url,
                    "/static/css/style.css",
                    "the manifest storage must give the asset a versioned URL",
                )
                response = Client().get(static_url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            response.streaming,
            "WhiteNoise serves static files as a streaming response",
        )
        body = b"".join(
            cast(Any, response).streaming_content
        ).decode("utf-8")
        expected = (PROJECT_ROOT / "static" / "css" / "style.css").read_text(
            encoding="utf-8"
        )
        self.assertEqual(body, expected)

    def test_collected_asset_is_found_by_django_finders_source(self):
        # Guard against an empty collection silently passing the serving test.
        self.assertIsNotNone(finders.find("css/style.css"))

    def test_loading_production_settings_does_not_mutate_base_allowed_hosts(self):
        from config.settings import base as base_settings

        before = list(base_settings.ALLOWED_HOSTS)
        _load_production_settings()
        self.assertEqual(base_settings.ALLOWED_HOSTS, before)
