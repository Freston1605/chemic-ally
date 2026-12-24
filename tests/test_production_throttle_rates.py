"""Production throttle-rate knob: valid override applies, malformed fails fast.

M006/S02 made the DRF scoped-throttle budgets overridable in the deployed
environment (``THROTTLE_RATE_SIMULATE`` / ``THROTTLE_RATE_SCORES`` in
``config/settings/production.py``). A malformed value must be rejected when
the settings module is imported -- DRF parses the rate lazily, at request
time, so a typo would otherwise surface as a 500 on the first throttled
request instead of a failed deploy.

Each case boots the real production settings module in a subprocess with an
explicitly built, hermetic environment (same pattern as
``tests/test_settings_matrix.py``): the parent's environment minus
``SECRET_KEY``, plus the ``DATABASE_URL`` variable production requires, and
``DOTENV_PATH=""`` so a stray ``.env`` cannot supply a value.

``SimpleTestCase`` is used deliberately: these checks never touch the
database.
"""

import json

from django.test import SimpleTestCase

from tests.settings_probe import (
    DUMMY_PRODUCTION_ENV,
    run_settings_probe,
)

# Prints the effective throttle rates of the booted production module.
RATE_SNIPPET = (
    "import django; django.setup(); "
    "from django.conf import settings; "
    "import json; "
    "print(json.dumps(settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']))"
)

def _rate_probe(extra_env=None):
    """Boot production settings in a subprocess and print the throttle rates."""
    env = dict(DUMMY_PRODUCTION_ENV)
    if extra_env:
        env.update(extra_env)
    return run_settings_probe(
        RATE_SNIPPET, "config.settings.production", env
    )


class ProductionThrottleRateTests(SimpleTestCase):
    """The rate knob is honoured when valid and rejected when malformed."""

    def test_default_rates_are_the_base_defaults(self):
        result = _rate_probe()
        self.assertEqual(
            result.returncode,
            0,
            "production settings could not boot with the documented "
            "environment; output:\n" + (result.stderr or ""),
        )
        rates = json.loads(result.stdout.strip())
        self.assertEqual(rates["simulate"], "60/min")
        self.assertEqual(rates["scores"], "30/min")

    def test_valid_overrides_are_applied(self):
        result = _rate_probe({
            "THROTTLE_RATE_SIMULATE": "120/min",
            "THROTTLE_RATE_SCORES": "5/min",
        })
        self.assertEqual(
            result.returncode,
            0,
            "a valid throttle-rate override broke the production boot; "
            "output:\n" + (result.stderr or ""),
        )
        rates = json.loads(result.stdout.strip())
        self.assertEqual(rates["simulate"], "120/min")
        self.assertEqual(rates["scores"], "5/min")

    def test_malformed_simulate_rate_fails_the_boot(self):
        result = _rate_probe({"THROTTLE_RATE_SIMULATE": "fast"})
        self.assertNotEqual(
            result.returncode,
            0,
            "a malformed THROTTLE_RATE_SIMULATE booted production; DRF "
            "parses rates lazily, so the failure would surface as a 500 on "
            "the first throttled request instead of a failed deploy.",
        )
        combined = (result.stdout or "") + (result.stderr or "")
        self.assertIn("ImproperlyConfigured", combined)
        self.assertIn("THROTTLE_RATE_SIMULATE", combined)

    def test_malformed_scores_rate_fails_the_boot(self):
        result = _rate_probe({"THROTTLE_RATE_SCORES": "30/xyz"})
        self.assertNotEqual(
            result.returncode,
            0,
            "a malformed THROTTLE_RATE_SCORES booted production; the rate "
            "must be rejected at import time.",
        )
        combined = (result.stdout or "") + (result.stderr or "")
        self.assertIn("ImproperlyConfigured", combined)
        self.assertIn("THROTTLE_RATE_SCORES", combined)

    def test_empty_rate_fails_the_boot(self):
        """An empty override is a misconfiguration, not a free pass."""
        result = _rate_probe({"THROTTLE_RATE_SCORES": ""})
        self.assertNotEqual(
            result.returncode,
            0,
            "an empty THROTTLE_RATE_SCORES booted production.",
        )
        combined = (result.stdout or "") + (result.stderr or "")
        self.assertIn("THROTTLE_RATE_SCORES", combined)
