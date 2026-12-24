#!/usr/bin/env python3
"""Host-agnostic live production probe.

Stdlib-only smoke test against any deployment URL. It asserts:

* the apex serves HTTP 200;
* ``/hplc/`` serves HTTP 200;
* the DB-backed ``/hplc/api/levels/`` endpoint returns HTTP 200 JSON with a
  usable active level id. The request carries an ``Origin`` header so the
  deployment sees a browser-shaped request; the body must not contain any
  internal exception detail;
* the calculator forms round-trip as real browser-shaped POSTs: the reaction
  balancer happy path (H2 + O2 -> H2O) returns HTTP 200 with the rendered
  result card, an impossible reaction still returns the explicit
  "Calculation Failed" card, and a valid equilibria system returns HTTP 200
  with a solved pH. The CSRF token is harvested from the form page's hidden
  input and the ``csrftoken`` cookie from that GET rides along in a shared
  cookie jar, with an ``Origin`` header so browser-shaped CSRF checks pass.

Set ``CHEMICALLY_PROBE_BASE_URL`` to point the probe at any deployment; it
defaults to ``https://chemic-ally.xyz``. Each target prints one PASS/FAIL
line; the process exits non-zero if any check fails.

The live Result token tamper check (R013/R014) mints a real token from
``POST /hplc/api/simulate/`` using a level id harvested from the DB-backed
``GET /hplc/api/levels/``, submits it through ``POST /hplc/api/scores/``
(Run recording), then submits a single-character-tampered copy that must be
refused with the uniform non-disclosing 400. A 201 means the Run was
recorded. Under the retained production signed-cookie sessions the valid
Result token reaches model validation and is refused with HTTP 400
``{"errors": {"session_key": ...}}`` without persisting a Run; the probe
reports that outcome explicitly rather than claiming the Run was recorded.
"""

import http.cookiejar
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

BASE_URL = os.environ.get(
    "CHEMICALLY_PROBE_BASE_URL", "https://chemic-ally.xyz"
).rstrip("/")
ORIGIN = BASE_URL
TIMEOUT_SECONDS = 15
LEAK_MARKERS = ("Traceback", "OperationalError", "InterfaceError", "secret")
CSRF_TOKEN_RE = re.compile(r'name="csrfmiddlewaretoken" value="([^"]+)"')

_COOKIES = http.cookiejar.CookieJar()
_OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_COOKIES))

BALANCED_REACTION = {
    "reactant": "H2 O2",
    "product": "H2O",
    "reversible": "on",
}
IMPOSSIBLE_REACTION = {
    "reactant": "notAFormula",
    "product": "H2O",
    "reversible": "on",
}
VALID_EQUILIBRIUM = {
    "reactions": json.dumps(
        [
            {
                "reactants": "HCO3-",
                "products": "H+ + CO3-2",
                "k_mode": "pKa",
                "k_value": "10.3",
            },
            {
                "reactants": "H2CO3",
                "products": "H+ + HCO3-",
                "k_mode": "pKa",
                "k_value": "6.3",
            },
            {
                "reactants": "H2O",
                "products": "H+ + OH-",
                "k_mode": "pKa",
                "k_value": "14.0",
            },
        ]
    ),
    "concentrations": json.dumps({"HCO3-": {"value": 0.01, "unit": "mol/L"}}),
    "solvent": "H2O",
    "solvent_concentration": "55.4",
}


def _send(request):
    """Send a prepared request and return ``(status, body_text)``.

    HTTP error responses are returned rather than raised so their status and
    body can be asserted. Transport failures propagate to the caller.
    """
    try:
        with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def _request(path, origin=None):
    """Perform a GET; the shared cookie jar keeps any CSRF cookie."""
    request = urllib.request.Request(BASE_URL + path)
    if origin is not None:
        request.add_header("Origin", origin)
    return _send(request)


def _post(path, data, origin=ORIGIN):
    """Submit a real urlencoded form POST through the CSRF flow.

    ChemicAlly's calculator views render the result directly on a valid POST
    (no redirect), so a successful POST is asserted as HTTP 200. The
    CSRF token is read from the form page's hidden input and the matching
    ``csrftoken`` cookie from that GET is replayed by the shared cookie jar.
    The ``Origin`` header matches the base URL so any deployment origin check
    sees a browser-shaped request.
    """
    page_status, page = _request(path, origin=origin)
    match = CSRF_TOKEN_RE.search(page)
    if match is None:
        raise RuntimeError(
            "no csrfmiddlewaretoken on {} (GET status={})".format(path, page_status)
        )
    fields = dict(data)
    fields["csrfmiddlewaretoken"] = match.group(1)
    body = urllib.parse.urlencode(fields).encode("utf-8")
    request = urllib.request.Request(BASE_URL + path, data=body)
    request.add_header("Content-Type", "application/x-www-form-urlencoded")
    request.add_header("Origin", origin)
    return _send(request)


@dataclass(frozen=True)
class ValidationResult:
    """Common outcome returned by probe response validators."""

    ok: bool
    detail: str



@dataclass(frozen=True)
class LevelsValidation(ValidationResult):
    """Validated levels response with the extracted usable level mappings."""

    usable_levels: list[dict[str, Any]] = field(default_factory=list)


def _run(label, fn, validate):
    """Run one probe, print a PASS/FAIL line, and return its verdict."""
    try:
        status, body = fn()
    except Exception as exc:  # noqa: BLE001 - probe reports, never raises
        print("FAIL: {} (transport error: {!r})".format(label, exc))
        return False
    verdict = validate(status, body)
    print(
        "{}: {} ({})".format(
            "PASS" if verdict.ok else "FAIL", label, verdict.detail
        )
    )
    return verdict.ok


def _status_is(expected):
    def validate(status, body):
        return ValidationResult(
            status == expected, "status={}".format(status)
        )

    return validate


def _level_objects(payload):
    """Return the list of level mappings from a levels payload, or None."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        results = payload.get("results")
        if isinstance(results, list):
            return results
    return None


def _is_usable_level_id(value):
    """Return whether *value* is a positive integer level id."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _usable_levels(payload):
    """Return usable level mappings in *payload*, or None if malformed.

    An empty list means the payload is a valid level list but carries no
    usable active level id.
    """
    levels = _level_objects(payload)
    if levels is None:
        return None
    return [
        level
        for level in levels
        if isinstance(level, dict) and _is_usable_level_id(level.get("id"))
    ]


def _json_or_none(text):
    """Parse JSON text, returning None on malformed input."""
    try:
        return json.loads(text)
    except ValueError:
        return None


def _leak_problems(body):
    """Return leak-marker failure messages for *body*."""
    leaked = [marker for marker in LEAK_MARKERS if marker in body]
    if leaked:
        return ["leaked marker(s): " + ", ".join(leaked)]
    return []


def _validate_levels_response(status, body) -> LevelsValidation:
    """Validate a levels response and carry usable level mappings."""
    problems = []
    if status != 200:
        problems.append("status={} (want 200)".format(status))
    payload = _json_or_none(body)
    if payload is None:
        problems.append("body is not JSON")
    usable_levels = []
    if payload is not None:
        levels = _usable_levels(payload)
        if levels is None:
            problems.append("JSON body is not a level list")
        elif not levels:
            problems.append("no usable active level id in JSON body")
        else:
            usable_levels = levels
    problems.extend(_leak_problems(body))
    detail = "status={}".format(status)
    if usable_levels:
        detail += ", usable level id={}".format(usable_levels[0]["id"])
    if problems:
        detail += "; " + "; ".join(problems)
    return LevelsValidation(not problems, detail, usable_levels)


def _validate_balanced(status, body):
    problems = []
    if status != 200:
        problems.append("status={} (want 200)".format(status))
    if "ce{" not in body:
        problems.append("result card LaTeX ('ce{') missing")
    if "Calculation Failed" in body:
        problems.append("'Calculation Failed' shown for a valid reaction")
    return ValidationResult(
        not problems, "; ".join(problems) or "status=200, result card present"
    )


def _validate_calculation_failed(status, body):
    problems = []
    if status != 200:
        problems.append("status={} (want 200)".format(status))
    if "Calculation Failed" not in body:
        problems.append("'Calculation Failed' card missing")
    problems.extend(_leak_problems(body))
    return ValidationResult(
        not problems, "; ".join(problems) or "status=200, error card present"
    )


def _validate_equilibria(status, body):
    problems = []
    if status != 200:
        problems.append("status={} (want 200)".format(status))
    if "pH =" not in body:
        problems.append("solved pH result missing")
    if "Calculation Failed" in body:
        problems.append("'Calculation Failed' shown for a valid system")
    return ValidationResult(
        not problems, "; ".join(problems) or "status=200, pH solved"
    )


# ---------------------------------------------------------------------------
# Live Result token tamper check (R013/R014, S05-T06)
# ---------------------------------------------------------------------------

# The browser client's simulate shape mirrors the ``valid_simulate_payload``
# fixture in tests/hplc_simulator/conftest.py: level_id plus mobile_phase,
# column, and operation configs.
SIMULATE_MOBILE_PHASE = {
    "start_b": 5,
    "end_b": 95,
    "ramp_time": 20,
    "ph": 3.0,
    "buffer_concentration_mm": 25,
    "is_gradient": True,
}
SIMULATE_COLUMN = {
    "chemistry": "C18",
    "length_mm": 150,
    "id_mm": 4.6,
    "particle_size_um": 5.0,
}
SIMULATE_OPERATION = {
    "flow_rate_ml_min": 1.0,
    "temperature_c": 30,
    "injection_volume_ul": 10,
    "dwell_time_min": 1.0,
}

# The single uniform, non-disclosing rejection body
# (hplc_simulator.views.SCORE_REJECTION_ERROR).
UNIFORM_TOKEN_REJECTION = "Invalid or expired result token"

def _csrf_token():
    """Return the csrftoken cookie value from the shared jar, if any.

    This is exactly the harvest ``_post`` performs for the calculator form
    pages, applied to the DRF surface: whatever the server put in the shared
    cookie jar is what gets injected. For /hplc/api/ nothing is ever set
    (DRF APIViews are csrf_exempt), and the probe says so instead of
    assuming the CSRF contract.
    """
    for cookie in _COOKIES:
        if cookie.name == "csrftoken":
            return cookie.value
    return None


def _post_json(path, payload, csrf_token=None):
    """POST a JSON body with an Origin header.

    DRF APIViews are csrf_exempt, so no CSRF header is required; the token is
    sent only when the server actually set the cookie, and the observation
    is recorded in the check's output line.
    """
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(BASE_URL + path, data=data)
    request.add_header("Content-Type", "application/json")
    request.add_header("Origin", ORIGIN)
    if csrf_token:
        request.add_header("X-CSRFToken", csrf_token)
    return _send(request)


def _tamper_token(token):
    """Flip one character inside the token (index computed, not pasted)."""
    index = len(token) // 2
    replacement = "A" if token[index] != "A" else "B"
    return token[:index] + replacement + token[index + 1:]


def _validate_valid_recording(status, body):
    """Assert the valid Result token reached Run recording.

    A deployment with DB-backed sessions records the Run and answers 201
    ("Run recorded"). The production settings keep signed-cookie sessions: a
    fresh or persisted signed cookie cannot supply a storable 40-character
    session key, so Run recording accepts the Result token and reaches model
    validation, answering 400 with only ``session_key`` errors and no Run
    persisted. Accept that known validation shape while reporting it
    truthfully; never accept the uniform token rejection or a 5xx.
    """
    if status == 201:
        payload = _json_or_none(body)
        if (
            isinstance(payload, dict)
            and payload.get("status") == "score recorded"
            and isinstance(payload.get("score_id"), int)
            and not isinstance(payload.get("score_id"), bool)
            and payload["score_id"] > 0
        ):
            return ValidationResult(True, "Run recorded (201)")
        return ValidationResult(
            False,
            "status=201 body={!r} (want score recorded response)".format(
                body[:200]
            ),
        )
    if status == 400:
        payload = _json_or_none(body)
        if (
            isinstance(payload, dict)
            and set(payload) == {"errors"}
            and isinstance(payload["errors"], dict)
            and set(payload["errors"]) == {"session_key"}
        ):
            return ValidationResult(
                True,
                "Result token accepted; Run not persisted under "
                "signed-cookie sessions (400 session_key validation)",
            )
    return ValidationResult(
        False, "status={} body={!r}".format(status, body[:200])
    )


def _validate_token_rejection(status, body, token):
    """Assert the tampered POST got the uniform non-disclosing 400."""
    problems = []
    if status != 400:
        problems.append("status={} (want 400)".format(status))
    payload = _json_or_none(body)
    if payload is None:
        problems.append("body is not JSON")
    else:
        if set(payload) != {"error"}:
            problems.append(
                "body keys={} (want exactly ['error'])".format(sorted(payload))
            )
        elif payload["error"] != UNIFORM_TOKEN_REJECTION:
            problems.append(
                "body error={!r} (want {!r})".format(
                    payload["error"], UNIFORM_TOKEN_REJECTION
                )
            )
    if token and token in body:
        problems.append("rejection body echoes the submitted token")
    problems.extend(_leak_problems(body))
    return ValidationResult(
        not problems, "; ".join(problems) or "uniform non-disclosing 400"
    )


def _live_result_token_tamper_check():
    """Live proof of the Result token flow and forgery refusal.

    Returns True (PASS) or False (FAIL). There is no skip path: a deployment
    whose DB-backed ``/hplc/api/levels/`` endpoint is not a usable 200 fails.
    A valid Result token must reach Run recording: HTTP 201 records the Run;
    the known signed-cookie HTTP 400 with only ``session_key`` errors means
    the Result token was accepted but the Run was not persisted.
    """
    try:
        # 1. A level id from the real, DB-backed levels endpoint. Never
        #    invent a level id, and treat a non-200 or unusable payload as a
        #    failure rather than skipping.
        levels_status, levels_body = _request(
            "/hplc/api/levels/", origin=ORIGIN
        )
        levels = _validate_levels_response(levels_status, levels_body)
        if not levels.ok:
            print(
                "FAIL: live Result token tamper check (levels endpoint "
                "returned {})".format(levels.detail)
            )
            return False
        level_id = levels.usable_levels[0]["id"]

        # 2. Mint a real token from the live simulate endpoint, using the
        #    browser client's payload shape and the shared-jar CSRF harvest.
        simulate_payload = {
            "level_id": level_id,
            "mobile_phase": SIMULATE_MOBILE_PHASE,
            "column": SIMULATE_COLUMN,
            "operation": SIMULATE_OPERATION,
        }
        _request("/hplc/api/simulate/", origin=ORIGIN)
        csrf = _csrf_token()
        sim_status, sim_body = _post_json(
            "/hplc/api/simulate/", simulate_payload, csrf_token=csrf
        )
        sim = _json_or_none(sim_body)
        if not isinstance(sim, dict):
            sim = {}
        token = sim.get("result_token")
        if sim_status != 200 or not isinstance(token, str) or not token:
            print(
                "FAIL: live Result token tamper check (simulate endpoint "
                "returned status={} body={!r})".format(
                    sim_status, sim_body[:200]
                )
            )
            return False

        # 3. The legitimate Run recording request: submit the server-signed
        #    Result token through Run recording.
        metrics = sim.get("metrics") or {}
        recording_request = {
            "result_token": token,
            "level_id": level_id,
            "total_run_time": metrics.get("total_run_time"),
            "min_resolution": metrics.get("min_resolution"),
            "max_pressure_bar": metrics.get("max_pressure_bar"),
            "mobile_phase": SIMULATE_MOBILE_PHASE,
            "column_config": SIMULATE_COLUMN,
            "operation_config": SIMULATE_OPERATION,
        }
        _request("/hplc/api/scores/", origin=ORIGIN)
        csrf = _csrf_token()
        valid_status, valid_body = _post_json(
            "/hplc/api/scores/", recording_request, csrf_token=csrf
        )
        valid = _validate_valid_recording(valid_status, valid_body)
        if not valid.ok:
            print(
                "FAIL: live Result token tamper check (valid Result token "
                "POST returned {})".format(valid.detail)
            )
            return False
        valid_note = valid.detail

        # 4. The tamper: one flipped character must be refused with the
        #    uniform non-disclosing 400.
        tampered = _tamper_token(token)
        recording_request["result_token"] = tampered
        tampered_status, tampered_body = _post_json(
            "/hplc/api/scores/", recording_request, csrf_token=csrf
        )
        rejection = _validate_token_rejection(
            tampered_status, tampered_body, tampered
        )
        ok = rejection.ok
        rejection_detail = rejection.detail
        if csrf:
            csrf_note = (
                "csrftoken cookie set by /hplc/api/; sent as X-CSRFToken"
            )
        else:
            csrf_note = (
                "no csrftoken cookie set by /hplc/api/; no CSRF header sent "
                "-- CSRF not required, observed empirically"
            )
        detail = (
            "valid Result token POST -> {} ({}); tampered Result token POST "
            "-> {} ({}); [{}]".format(
                valid_status, valid_note, tampered_status, rejection_detail,
                csrf_note,
            )
        )
        print(
            "{}: live Result token tamper check ({})".format(
                "PASS" if ok else "FAIL", detail
            )
        )
        return ok
    except Exception as exc:  # noqa: BLE001 - probe reports, never raises
        print(
            "FAIL: live Result token tamper check (transport error: {!r})".format(
                exc
            )
        )
        return False


def main():
    checks = (
        (
            "GET / -> HTTP 200",
            lambda: _request("/"),
            _status_is(200),
        ),
        (
            "GET /hplc/ -> HTTP 200",
            lambda: _request("/hplc/"),
            _status_is(200),
        ),
        (
            "GET /hplc/api/levels/ (Origin) -> 200 usable active level JSON",
            lambda: _request("/hplc/api/levels/", origin=ORIGIN),
            _validate_levels_response,
        ),
        (
            "POST /calculate/reaction_balancer (H2 O2 -> H2O) -> 200 balanced",
            lambda: _post("/calculate/reaction_balancer", BALANCED_REACTION),
            _validate_balanced,
        ),
        (
            "POST /calculate/reaction_balancer (notAFormula) -> 200 error card",
            lambda: _post("/calculate/reaction_balancer", IMPOSSIBLE_REACTION),
            _validate_calculation_failed,
        ),
        (
            "POST /calculate/equilibria (valid system) -> 200 pH solved",
            lambda: _post("/calculate/equilibria", VALID_EQUILIBRIUM),
            _validate_equilibria,
        ),
    )

    all_ok = True
    for label, fn, validate in checks:
        all_ok = _run(label, fn, validate) and all_ok

    # The tamper check runs outside ``_run`` because it owns its multi-step
    # flow and prints a single PASS/FAIL line like the other targets.
    if not _live_result_token_tamper_check():
        all_ok = False

    print("---")
    if all_ok:
        print("RESULT: ALL PASS")
    else:
        print("RESULT: FAILURES PRESENT")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
