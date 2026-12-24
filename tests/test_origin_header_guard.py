"""Origin header guard middleware behavior.

The Lambda/CloudFront deployment artifacts that configured the guard are
removed in ticket #122; the runtime middleware, its settings, and its
refusal behavior remain in place until the runtime-cleanup ticket.

These tests prove the behavior through the real request path (the Django
test client runs the full middleware stack) and pin the middleware
registration and the default empty secret. The secret used here is a test
fixture set through ``override_settings`` -- no secret is ever required in
the repository.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from chemically.middleware import DEFAULT_ORIGIN_HEADER_NAME, REFUSAL_BODY

REPO_ROOT = Path(__file__).resolve().parents[1]

# Test-only fixture value. Never a real secret: the deployed value lives in
# the environment and is never committed to the repository.
TEST_SECRET = "test-only-origin-secret"


class OriginHeaderGuardRefusalTests(SimpleTestCase):
    """With the guard enabled, a request without the origin header dies."""

    @override_settings(
        ORIGIN_HEADER_SECRET=TEST_SECRET,
        ORIGIN_HEADER_NAME=DEFAULT_ORIGIN_HEADER_NAME,
    )
    def test_request_without_origin_header_is_refused(self):
        response = self.client.get("/")
        self.assertEqual(
            response.status_code,
            403,
            "a request that did not come through CloudFront must be refused "
            "with 403 (R029 / THROT-04).",
        )

    @override_settings(
        ORIGIN_HEADER_SECRET=TEST_SECRET,
        ORIGIN_HEADER_NAME=DEFAULT_ORIGIN_HEADER_NAME,
    )
    def test_request_with_wrong_origin_secret_is_refused(self):
        response = self.client.get(
            "/", headers={DEFAULT_ORIGIN_HEADER_NAME: "not-the-secret"}
        )
        self.assertEqual(
            response.status_code,
            403,
            "a request carrying the right header name but the wrong value "
            "must be refused (R029 / THROT-04).",
        )

    @override_settings(
        ORIGIN_HEADER_SECRET=TEST_SECRET,
        ORIGIN_HEADER_NAME=DEFAULT_ORIGIN_HEADER_NAME,
    )
    def test_request_with_truncated_origin_secret_is_refused(self):
        """A prefix of the secret is not the secret."""
        response = self.client.get(
            "/", headers={DEFAULT_ORIGIN_HEADER_NAME: TEST_SECRET[:-1]}
        )
        self.assertEqual(
            response.status_code,
            403,
            "a truncated secret must not pass the origin header guard.",
        )

    @override_settings(
        ORIGIN_HEADER_SECRET=TEST_SECRET,
        ORIGIN_HEADER_NAME=DEFAULT_ORIGIN_HEADER_NAME,
    )
    def test_request_with_a_non_ascii_origin_header_is_refused_not_raised(self):
        """A hostile header value must be refused, never raise a 500.

        The guard compares bytes with ``hmac.compare_digest`` precisely so a
        non-ASCII value cannot blow up inside the middleware.
        """
        response = self.client.get(
            "/", headers={DEFAULT_ORIGIN_HEADER_NAME: "\xe9\xff\xfe"}
        )
        self.assertEqual(
            response.status_code,
            403,
            "a non-ASCII header value must be refused with 403, not raise.",
        )

    @override_settings(
        ORIGIN_HEADER_SECRET=TEST_SECRET,
        ORIGIN_HEADER_NAME=DEFAULT_ORIGIN_HEADER_NAME,
    )
    def test_request_with_an_empty_origin_header_is_refused(self):
        """An empty header value is not the secret."""
        response = self.client.get(
            "/", headers={DEFAULT_ORIGIN_HEADER_NAME: ""}
        )
        self.assertEqual(
            response.status_code,
            403,
            "an empty origin header value must be refused.",
        )

    @override_settings(
        ORIGIN_HEADER_SECRET=TEST_SECRET,
        ORIGIN_HEADER_NAME=DEFAULT_ORIGIN_HEADER_NAME,
    )
    def test_refusal_precedes_csrf_and_view_work(self):
        """The guard refuses before CSRF or view work happens.

        A POST without a CSRF token and without the origin header is refused
        BY THE GUARD (its own body), not by the CSRF middleware, and a
        request to a path that does not exist is refused with 403 instead of
        404 -- proof that the guard runs before URL resolution.
        """
        response = self.client.post("/", data={})
        self.assertEqual(response.status_code, 403)
        self.assertIn(
            REFUSAL_BODY,
            response.content.decode(),
            "the refusal body must be the guard's own, not Django's CSRF "
            "failure page.",
        )

        missing = self.client.get("/hplc/does-not-exist/")
        self.assertEqual(
            missing.status_code,
            403,
            "the guard must refuse before URL resolution (a missing path "
            "must not produce a 404).",
        )

    @override_settings(
        ORIGIN_HEADER_SECRET=TEST_SECRET,
        ORIGIN_HEADER_NAME=DEFAULT_ORIGIN_HEADER_NAME,
    )
    def test_request_with_a_differently_spelled_header_is_refused(self):
        """A near-miss header name is a different header, not the guard one.

        Django normalizes header names with ``str.title()``, so
        ``X-Chemicalally-Origin`` (three l's) is NOT the guard's
        ``X-ChemicAlly-Origin`` -- a request that carries only the near-miss
        header must still be refused.
        """
        response = self.client.get(
            "/", headers={"X-Chemicalally-Origin": TEST_SECRET}
        )
        self.assertEqual(
            response.status_code,
            403,
            "only the exact configured header name may carry the secret.",
        )


class OriginHeaderGuardAcceptanceTests(SimpleTestCase):
    """With the guard enabled, a CloudFront-flavoured request gets through."""

    @override_settings(
        ORIGIN_HEADER_SECRET=TEST_SECRET,
        ORIGIN_HEADER_NAME=DEFAULT_ORIGIN_HEADER_NAME,
    )
    def test_request_with_correct_origin_header_is_accepted(self):
        response = self.client.get(
            "/", headers={DEFAULT_ORIGIN_HEADER_NAME: TEST_SECRET}
        )
        self.assertEqual(
            response.status_code,
            200,
            "a request carrying the correct origin header must be served "
            "normally (R029 / THROT-04).",
        )

    @override_settings(
        ORIGIN_HEADER_SECRET=TEST_SECRET,
        ORIGIN_HEADER_NAME=DEFAULT_ORIGIN_HEADER_NAME,
    )
    def test_origin_header_name_is_case_insensitive(self):
        """HTTP header names are case-insensitive; the guard must be too."""
        response = self.client.get(
            "/", headers={"x-chemically-origin": TEST_SECRET}
        )
        self.assertEqual(
            response.status_code,
            200,
            "the origin header must be matched case-insensitively, like "
            "every other HTTP header.",
        )


class OriginHeaderGuardDisabledTests(SimpleTestCase):
    """Without a configured secret the guard is inert (dev / test default).

    The deployed environment always sets ``ORIGIN_HEADER_SECRET``. Everywhere
    else (local ``runserver``, the test suite, CI) the middleware must pass
    every request through untouched, so the guard never blocks development.
    """

    @override_settings(
        ORIGIN_HEADER_SECRET="",
        ORIGIN_HEADER_NAME=DEFAULT_ORIGIN_HEADER_NAME,
    )
    def test_request_without_origin_header_is_served(self):
        response = self.client.get("/")
        self.assertEqual(
            response.status_code,
            200,
            "with no configured secret the guard must be inert and the "
            "application must serve the request normally.",
        )
        self.assertNotIn(
            REFUSAL_BODY,
            response.content.decode(),
            "an inert guard must not emit the refusal body.",
        )

    @override_settings(
        ORIGIN_HEADER_SECRET="",
        ORIGIN_HEADER_NAME=DEFAULT_ORIGIN_HEADER_NAME,
    )
    def test_guard_is_inert_even_when_a_header_is_present(self):
        """An inert guard ignores whatever the client sends."""
        response = self.client.get(
            "/", headers={DEFAULT_ORIGIN_HEADER_NAME: "anything-at-all"}
        )
        self.assertEqual(
            response.status_code,
            200,
            "with no configured secret the guard must ignore any header "
            "value and let the request through.",
        )

    @override_settings(
        ORIGIN_HEADER_SECRET=None,
        ORIGIN_HEADER_NAME=DEFAULT_ORIGIN_HEADER_NAME,
    )
    def test_guard_is_inert_when_the_secret_setting_is_none(self):
        """A missing/None setting must not raise -- it disables the guard."""
        response = self.client.get("/")
        self.assertEqual(
            response.status_code,
            200,
            "a None secret means 'guard off', not 'error'.",
        )

    def test_settings_default_carries_no_secret(self):
        """No secret is required in the repository to run the suite.

        Asserted against the committed source, not the live settings value:
        a developer who exports ORIGIN_HEADER_SECRET in their own shell must
        not make this test fail.
        """
        source = (
            REPO_ROOT / "config" / "settings" / "base.py"
        ).read_text(encoding="utf-8")
        match = re.search(
            r"^ORIGIN_HEADER_SECRET[ \t]*=[ \t]*(.+)$", source, re.MULTILINE
        )
        self.assertIsNotNone(
            match,
            "config/settings/base.py must define ORIGIN_HEADER_SECRET.",
        )
        assert match is not None
        self.assertIn(
            '""',
            match.group(1),
            "the committed default of ORIGIN_HEADER_SECRET must be empty so "
            "the guard is off outside a deployed environment and no secret "
            "is ever needed in the repository (R029 / THROT-04).",
        )


class OriginHeaderGuardMiddlewareRegistrationTests(SimpleTestCase):
    """The guard must stay registered first in the middleware stack."""

    def test_middleware_is_registered_first(self):
        """The guard must run before session, CSRF, and view work."""
        self.assertIn(
            "chemically.middleware.OriginHeaderGuardMiddleware",
            settings.MIDDLEWARE,
            "the origin header guard must be part of the middleware stack.",
        )
        self.assertEqual(
            settings.MIDDLEWARE[0],
            "chemically.middleware.OriginHeaderGuardMiddleware",
            "the origin header guard must run first so a bypass attempt is "
            "refused before any other work happens.",
        )
