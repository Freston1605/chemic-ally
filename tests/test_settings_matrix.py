"""Settings matrix: every module a human or pipeline can boot, proven by subprocess.

S05-T01 removed the hard-coded ``SECRET_KEY`` fallback from ``base.py``. The
fail-fast half of R016 is proven by ``tests/test_secret_key_failfast.py``;
this module proves the OTHER half -- that removing the fallback broke no real
boot path. Each case spawns a real Python subprocess that boots Django and
prints ``settings.SECRET_KEY``, so a module that cannot boot is a genuine
failure rather than an importlib cache artifact:

* ``config.settings.development`` with SECRET_KEY scrubbed -> exit 0 (the
  module seeds its own local-only placeholder before importing base).
* ``config.settings.testing`` -> exit 0 (pytest-only escape hatch; it seeds
  the key before importing development/base, exactly like ci.py).
* ``config.settings.ci`` with SECRET_KEY scrubbed -> exit 0 (ci.py seeds its
  own key before importing production -- the case a naive base.py change
  breaks, because the production import happens inside the same module load).
* ``config.settings.production`` with SECRET_KEY scrubbed -> non-zero exit,
  with SECRET_KEY named in the output.
* ``config.settings.production`` with SECRET_KEY but no DATABASE_URL ->
  non-zero exit, with DATABASE_URL named in the output.
* ``config.settings.production`` with a long dummy key plus DATABASE_URL set
  -> exit 0 (a correctly configured production environment still boots; the
  strict base must not have made the module unbootable for real
  deployments).
* ``config.settings.base`` with SECRET_KEY scrubbed -> non-zero exit naming
  ImproperlyConfigured (the settings-level fail-fast proof for R016,
  complementing the manage.py-level test from S05-T01).

The child environment is built explicitly with the shared hermetic harness in
``tests/settings_probe.py``: inherited settings/database/debug variables are
scrubbed, ``PYTHONPATH``/``PATH`` are set, and ``DOTENV_PATH=""`` disables
base.py's ``load_dotenv`` so a stray ``.env`` cannot supply values and make a
case pass for the wrong reason.

``SimpleTestCase`` is used deliberately: none of these checks touch the
database.
"""

from django.test import SimpleTestCase

from tests.settings_probe import (
    DUMMY_DATABASE_URL,
    DUMMY_PRODUCTION_ENV,
    DUMMY_PRODUCTION_SECRET_KEY,
    boot_probe as _boot_probe,
)


class DevelopmentBootTests(SimpleTestCase):
    """Local dev must boot with no ambient SECRET_KEY (S05-T01 risk case)."""

    def test_development_boots_with_secret_key_scrubbed(self):
        result = _boot_probe("config.settings.development")
        self.assertEqual(
            result.returncode,
            0,
            "config.settings.development could not boot without an ambient "
            "SECRET_KEY; it must seed a local placeholder before importing "
            "base. Output:\n" + (result.stderr or ""),
        )
        self.assertEqual(
            result.stdout.strip(),
            "OK",
            "development settings loaded but SECRET_KEY is falsy.",
        )


class TestingBootTests(SimpleTestCase):
    """The pytest-only settings module must stand alone with no ambient key."""

    def test_testing_settings_boot(self):
        result = _boot_probe("config.settings.testing")
        self.assertEqual(
            result.returncode,
            0,
            "config.settings.testing could not boot without an ambient "
            "SECRET_KEY. Output:\n" + (result.stderr or ""),
        )
        self.assertEqual(
            result.stdout.strip(),
            "OK",
            "testing settings loaded but SECRET_KEY is falsy.",
        )


class CiBootTests(SimpleTestCase):
    """The CI gate module must boot with SECRET_KEY scrubbed from the env.

    ci.py seeds its own key via os.environ.setdefault BEFORE importing
    production; deleting that seed (or reordering it below the import) is
    exactly the regression this case exists to catch, because the production
    import happens during the same module load.
    """

    def test_ci_boots_with_secret_key_scrubbed(self):
        result = _boot_probe("config.settings.ci")
        self.assertEqual(
            result.returncode,
            0,
            "config.settings.ci could not boot without an ambient SECRET_KEY; "
            "it must seed its own key before importing production. Output:\n"
            + (result.stderr or ""),
        )
        self.assertEqual(
            result.stdout.strip(),
            "OK",
            "ci settings loaded but SECRET_KEY is falsy.",
        )


class ProductionBootTests(SimpleTestCase):
    """Production refuses to boot unkeyed and boots when properly keyed."""

    def test_production_refuses_to_boot_with_secret_key_scrubbed(self):
        result = _boot_probe(
            "config.settings.production",
            {"DATABASE_URL": DUMMY_DATABASE_URL},
        )
        self.assertNotEqual(
            result.returncode,
            0,
            "config.settings.production booted without SECRET_KEY -- the "
            "fail-fast guard in base.py is not in effect for the deployed "
            "module (R016).",
        )
        combined = (result.stdout or "") + (result.stderr or "")
        self.assertIn(
            "SECRET_KEY",
            combined,
            "the production boot failure must name SECRET_KEY; got:\n"
            + combined,
        )

    def test_production_refuses_to_boot_without_database_url(self):
        result = _boot_probe(
            "config.settings.production",
            {"SECRET_KEY": DUMMY_PRODUCTION_SECRET_KEY},
        )
        self.assertNotEqual(
            result.returncode,
            0,
            "config.settings.production booted without DATABASE_URL -- the "
            "generic database configuration must fail fast when it is unset.",
        )
        combined = (result.stdout or "") + (result.stderr or "")
        self.assertIn(
            "ImproperlyConfigured",
            combined,
            "expected ImproperlyConfigured in the failure output; got:\n"
            + combined,
        )
        self.assertIn(
            "DATABASE_URL",
            combined,
            "the production boot failure must name DATABASE_URL; got:\n"
            + combined,
        )

    def test_production_refuses_to_boot_with_blank_database_url(self):
        result = _boot_probe(
            "config.settings.production",
            {
                "SECRET_KEY": DUMMY_PRODUCTION_SECRET_KEY,
                "DATABASE_URL": "   ",
            },
        )
        self.assertNotEqual(
            result.returncode,
            0,
            "config.settings.production booted with a blank DATABASE_URL.",
        )
        combined = (result.stdout or "") + (result.stderr or "")
        self.assertIn("ImproperlyConfigured", combined)
        self.assertIn("DATABASE_URL", combined)

    def test_production_boots_with_key_and_required_env(self):
        result = _boot_probe(
            "config.settings.production",
            dict(DUMMY_PRODUCTION_ENV, SECRET_KEY=DUMMY_PRODUCTION_SECRET_KEY),
        )
        self.assertEqual(
            result.returncode,
            0,
            "a correctly configured production environment (SECRET_KEY plus "
            "DATABASE_URL) could not boot; the stricter settings must not "
            "have made the deployed module unbootable. Output:\n"
            + (result.stderr or ""),
        )
        self.assertEqual(
            result.stdout.strip(),
            "OK",
            "production settings loaded but SECRET_KEY is falsy.",
        )


class BaseFailFastTests(SimpleTestCase):
    """base.py itself must refuse to import with SECRET_KEY unset (R016)."""

    def test_base_refuses_to_boot_with_secret_key_scrubbed(self):
        result = _boot_probe("config.settings.base")
        self.assertNotEqual(
            result.returncode,
            0,
            "config.settings.base imported successfully without SECRET_KEY; "
            "it must raise ImproperlyConfigured (R016 fail-fast proof at the "
            "settings level).",
        )
        combined = (result.stdout or "") + (result.stderr or "")
        self.assertIn(
            "ImproperlyConfigured",
            combined,
            "expected ImproperlyConfigured in the boot failure output; "
            "got:\n" + combined,
        )
