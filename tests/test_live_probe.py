"""Tests for the host-agnostic live production probe (scripts/live_probe.py).

The probe is stdlib-only and validates any deployment by base URL. These
tests pin the adapted validator expectations:

* ``GET /hplc/api/levels/`` must be HTTP 200 JSON with a usable active level
  id; the old D006 503/skip path is gone;
* a valid server-signed Result token is mined from simulate and submitted to
  Run recording: HTTP 201 passes ("Run recorded"), while HTTP 400 with only
  ``session_key`` validation errors passes truthfully as "Result token
  accepted; Run not persisted under signed-cookie sessions"; a tampered token
  is refused with the uniform non-disclosing 400;
* the script stays stdlib-only, base-URL configurable, and free of
  CloudFront/Function-URL assumptions.
"""

import ast
import importlib.util
import io
import json
import sys
from contextlib import redirect_stdout
from unittest import mock

from django.test import SimpleTestCase

from tests.settings_probe import REPO_ROOT

MODULE_PATH = REPO_ROOT / "scripts" / "live_probe.py"

def _load_probe_module(module_name="live_probe", env=None):
    """Load a fresh probe module, optionally with extra environment values."""

    def _exec_module():
        spec = importlib.util.spec_from_file_location(module_name, MODULE_PATH)
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        return module

    if env is None:
        return _exec_module()
    with mock.patch.dict("os.environ", env, clear=False):
        return _exec_module()


live_probe = _load_probe_module()

UNIFORM_REJECTION_BODY = json.dumps(
    {"error": "Invalid or expired result token"}
)
LEGACY_SESSION_KEY_NULL_BODY = json.dumps(
    {"errors": {"session_key": ["This field cannot be null."]}}
)
LEGACY_SESSION_KEY_LONG_BODY = json.dumps(
    {
        "errors": {
            "session_key": [
                "Ensure this value has at most 40 characters (it has 106)."
            ]
        }
    }
)


def _simulate_body(token="server-signed-token"):
    return json.dumps(
        {
            "result_token": token,
            "metrics": {
                "total_run_time": 24.5,
                "min_resolution": 1.8,
                "max_pressure_bar": 120.0,
            },
        }
    )


class LiveProbeLevelsValidationTests(SimpleTestCase):
    """The DB-backed levels endpoint must return a usable 200 JSON payload."""

    def test_200_list_with_usable_level_id_passes(self):
        ok, detail, _usable = live_probe._validate_db_api(
            200,
            json.dumps(
                [
                    {
                        "id": 7,
                        "name": "Caffeine Mix",
                        "slug": "caffeine-mix",
                    }
                ]
            ),
        )
        self.assertTrue(ok, detail)
        self.assertIn("status=200", detail)

    def test_200_results_mapping_with_usable_level_id_passes(self):
        ok, detail, _usable = live_probe._validate_db_api(
            200, json.dumps({"results": [{"id": 3}]})
        )
        self.assertTrue(ok, detail)

    def test_503_is_no_longer_success_or_skip(self):
        ok, detail, _usable = live_probe._validate_db_api(
            503, json.dumps({"error": "Database unavailable"})
        )
        self.assertFalse(ok)
        self.assertIn("want 200", detail)

    def test_200_non_json_fails(self):
        ok, detail, _usable = live_probe._validate_db_api(200, "<html>not json</html>")
        self.assertFalse(ok)
        self.assertIn("not JSON", detail)

    def test_200_empty_level_list_fails(self):
        ok, detail, _usable = live_probe._validate_db_api(200, "[]")
        self.assertFalse(ok)
        self.assertIn("no usable active level id", detail)

    def test_200_level_without_usable_id_fails(self):
        for payload in (
            [{"name": "missing id"}],
            [{"id": None}],
            [{"id": "1"}],
            [{"id": 0}],
            [{"id": True}],
        ):
            with self.subTest(payload=payload):
                ok, detail, _usable = live_probe._validate_db_api(
                    200, json.dumps(payload)
                )
                self.assertFalse(ok)
                self.assertIn("no usable active level id", detail)

    def test_200_body_with_leak_marker_fails(self):
        ok, detail, _usable = live_probe._validate_db_api(
            200,
            json.dumps([{"id": 1, "description": "secret internals"}]),
        )
        self.assertFalse(ok)
        self.assertIn("leaked marker", detail)

    def test_usable_levels_returns_only_usable_level_mappings(self):
        payload = [{"id": None}, {"id": 0}, {"id": 12}, {"id": 13}]
        self.assertEqual(
            [level["id"] for level in live_probe._usable_levels(payload)],
            [12, 13],
        )
        self.assertEqual(live_probe._usable_levels([]), [])
        self.assertIsNone(live_probe._usable_levels({"not": "levels"}))
        self.assertIsNone(live_probe._usable_levels("not json"))

    def test_levels_response_helper_shares_validation_across_checks(self):
        ok, detail, usable = live_probe._validate_db_api(
            200, json.dumps([{"id": 7}])
        )
        self.assertTrue(ok, detail)
        self.assertEqual([level["id"] for level in usable], [7])

        ok, _detail, usable = live_probe._validate_db_api(
            503, json.dumps({"error": "Database unavailable"})
        )
        self.assertFalse(ok)
        self.assertEqual(usable, [])


class LiveProbeRecordingValidationTests(SimpleTestCase):
    """Valid Result token acceptance and uniform tampered-token rejection."""

    def test_valid_recording_201_passes_with_run_recorded(self):
        ok, detail = live_probe._validate_valid_recording(
            201, json.dumps({"status": "score recorded", "score_id": 1})
        )
        self.assertTrue(ok, detail)
        self.assertIn("Run recorded", detail)
        self.assertIn("201", detail)

    def test_valid_recording_signed_cookie_validation_reports_no_persistence(
        self,
    ):
        for body in (
            LEGACY_SESSION_KEY_NULL_BODY,
            LEGACY_SESSION_KEY_LONG_BODY,
        ):
            with self.subTest(body=body):
                ok, detail = live_probe._validate_valid_recording(400, body)
                self.assertTrue(ok, detail)
                self.assertIn("Result token accepted", detail)
                self.assertIn("Run not persisted", detail)
                self.assertIn("session_key", detail)

    def test_valid_recording_uniform_token_rejection_fails(self):
        ok, detail = live_probe._validate_valid_recording(
            400, UNIFORM_REJECTION_BODY
        )
        self.assertFalse(ok, detail)

    def test_valid_recording_503_fails(self):
        ok, detail = live_probe._validate_valid_recording(
            503, json.dumps({"error": "Database unavailable"})
        )
        self.assertFalse(ok)
        self.assertIn("503", detail)

    def test_valid_recording_non_session_validation_error_fails(self):
        body = json.dumps({"errors": {"total_run_time": ["Invalid value"]}})
        ok, _detail = live_probe._validate_valid_recording(400, body)
        self.assertFalse(ok)

    def test_tampered_token_uniform_400_passes(self):
        ok, detail = live_probe._validate_token_rejection(
            400, UNIFORM_REJECTION_BODY, "tampered-token"
        )
        self.assertTrue(ok, detail)

    def test_tampered_token_503_is_not_accepted(self):
        ok, detail = live_probe._validate_token_rejection(
            503,
            json.dumps({"error": "Invalid or expired result token"}),
            "tampered-token",
        )
        self.assertFalse(ok)
        self.assertIn("want 400", detail)

    def test_tampered_token_additional_body_keys_fail(self):
        body = json.dumps(
            {"error": "Invalid or expired result token", "detail": "leak"}
        )
        ok, detail = live_probe._validate_token_rejection(
            400, body, "tampered-token"
        )
        self.assertFalse(ok)
        self.assertIn("body keys", detail)

    def test_tampered_token_echoed_in_body_fails(self):
        body = json.dumps({"error": "tampered-token"})
        ok, detail = live_probe._validate_token_rejection(
            400, body, "tampered-token"
        )
        self.assertFalse(ok)
        self.assertIn("echoes", detail)


class LiveProbeFlowTests(SimpleTestCase):
    """The tamper flow runs end to end without D006 503/skip behavior."""

    def _run_flow(self, responses):
        """Drive the check with patched request helpers, capturing stdout."""
        request_responses = {
            "/hplc/api/levels/": responses["levels"],
            "/hplc/api/simulate/": (405, ""),
            "/hplc/api/scores/": (405, ""),
        }
        post_responses = [
            responses["simulate"],
            responses["valid"],
            responses["tampered"],
        ]
        output = io.StringIO()
        with (
            mock.patch.object(
                live_probe,
                "_request",
                side_effect=lambda path, origin=None: request_responses[path],
            ) as request_mock,
            mock.patch.object(
                live_probe,
                "_post_json",
                side_effect=post_responses,
            ) as post_mock,
            mock.patch.object(live_probe, "_csrf_token", return_value="csrf"),
            redirect_stdout(output),
        ):
            outcome = live_probe._live_result_token_tamper_check()
        return outcome, output.getvalue(), request_mock, post_mock

    def test_full_flow_passes_when_run_recorded_201(self):
        token = "server-signed-token"
        outcome, output, _request_mock, post_mock = self._run_flow(
            {
                "levels": (200, json.dumps([{"id": 9}])),
                "simulate": (200, _simulate_body(token)),
                "valid": (
                    201,
                    json.dumps({"status": "score recorded", "score_id": 1}),
                ),
                "tampered": (400, UNIFORM_REJECTION_BODY),
            }
        )
        self.assertTrue(outcome)
        self.assertIn("PASS: live Result token tamper check", output)
        self.assertIn("Run recorded", output)
        self.assertNotIn("SKIP", output)
        self.assertNotIn("D006", output)
        self.assertEqual(post_mock.call_count, 3)

    def test_full_flow_passes_and_reports_signed_cookie_non_persistence(
        self,
    ):
        token = "server-signed-token"
        outcome, output, _request_mock, _post_mock = self._run_flow(
            {
                "levels": (200, json.dumps([{"id": 9}])),
                "simulate": (200, _simulate_body(token)),
                "valid": (400, LEGACY_SESSION_KEY_LONG_BODY),
                "tampered": (400, UNIFORM_REJECTION_BODY),
            }
        )
        self.assertTrue(outcome)
        self.assertIn("PASS: live Result token tamper check", output)
        self.assertIn("Result token accepted", output)
        self.assertIn("Run not persisted", output)
        self.assertIn("session_key", output)

    def test_levels_503_fails_instead_of_skipping(self):
        outcome, output, _request_mock, post_mock = self._run_flow(
            {
                "levels": (503, json.dumps({"error": "Database unavailable"})),
                "simulate": (200, _simulate_body()),
                "valid": (201, "{}"),
                "tampered": (400, UNIFORM_REJECTION_BODY),
            }
        )
        self.assertFalse(outcome)
        self.assertIn("FAIL: live Result token tamper check", output)
        self.assertNotIn("SKIP", output)
        self.assertEqual(post_mock.call_count, 0)

    def test_valid_token_uniform_rejection_fails_flow(self):
        token = "server-signed-token"
        outcome, output, _request_mock, _post_mock = self._run_flow(
            {
                "levels": (200, json.dumps([{"id": 9}])),
                "simulate": (200, _simulate_body(token)),
                "valid": (400, UNIFORM_REJECTION_BODY),
                "tampered": (400, UNIFORM_REJECTION_BODY),
            }
        )
        self.assertFalse(outcome)
        self.assertIn("FAIL: live Result token tamper check", output)

    def test_tampered_token_503_fails_flow(self):
        token = "server-signed-token"
        outcome, output, _request_mock, _post_mock = self._run_flow(
            {
                "levels": (200, json.dumps([{"id": 9}])),
                "simulate": (200, _simulate_body(token)),
                "valid": (201, json.dumps({"status": "score recorded"})),
                "tampered": (503, json.dumps({"error": "Database unavailable"})),
            }
        )
        self.assertFalse(outcome)
        self.assertIn("FAIL: live Result token tamper check", output)


class LiveProbeContractTests(SimpleTestCase):
    """The probe stays stdlib-only, configurable, and host-agnostic."""

    def test_base_url_is_configurable_and_trailing_slash_is_stripped(self):
        module = _load_probe_module(
            "live_probe_env_under_test",
            env={"CHEMICALLY_PROBE_BASE_URL": "http://127.0.0.1:8000/"},
        )
        self.assertEqual(module.BASE_URL, "http://127.0.0.1:8000")
        self.assertEqual(module.ORIGIN, "http://127.0.0.1:8000")

    def test_probe_imports_only_stdlib_modules(self):
        tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        third_party = sorted(imported - sys.stdlib_module_names)
        self.assertEqual(third_party, [])

    def test_no_cloudfront_function_url_or_d006_assumptions_remain(self):
        source = MODULE_PATH.read_text(encoding="utf-8")
        for obsolete in (
            "CloudFront",
            "Function URL",
            "D006",
            "SKIP",
        ):
            with self.subTest(obsolete=obsolete):
                self.assertNotIn(obsolete, source)

    def test_probe_uses_result_token_and_run_vocabulary(self):
        source = MODULE_PATH.read_text(encoding="utf-8")
        for obsolete in (
            "score token",
            "score-token",
            "_live_score_token",
            "submission",
        ):
            with self.subTest(obsolete=obsolete):
                self.assertNotIn(obsolete, source)


class LiveProbeTruthfulnessTests(SimpleTestCase):
    """The probe reports accepted-but-unpersisted signed-cookie sessions."""

    def test_signed_cookie_detail_does_not_claim_run_was_recorded(self):
        ok, detail = live_probe._validate_valid_recording(
            400, LEGACY_SESSION_KEY_LONG_BODY
        )
        self.assertTrue(ok)
        self.assertNotIn("Run recorded", detail)
        self.assertIn("Run not persisted", detail)
        self.assertIn("Result token accepted", detail)
