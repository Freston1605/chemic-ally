"""Shared TestCase setups for the HPLC simulator endpoint suites.

Keeping the client, level, payload, and result-token factories in one place
means simulate and score endpoint tests exercise the same request shapes
without repeating near-identical ``setUp`` methods.
"""

from __future__ import annotations

from typing import Any

from django.test import TestCase
from rest_framework.test import APIClient

from tests.hplc_simulator.factories import (
    create_level,
    create_simulate_level,
    result_token_factory,
    score_payload,
    simulate_payload,
)


class SimulateEndpointTestCase(TestCase):
    """Shared client, level with analytes, and payload for simulate tests."""

    def setUp(self):
        self.client = APIClient()
        self.api_level_with_analytes = create_simulate_level()
        self.valid_simulate_payload: Any = simulate_payload(
            self.api_level_with_analytes.id
        )


class SimulatePayloadTestCase(TestCase):
    """Shared client and payload for simulate tests that never resolve a level."""

    def setUp(self):
        self.client = APIClient()
        self.valid_simulate_payload: Any = simulate_payload(1)


class SimulateLevelLookupTestCase(SimulateEndpointTestCase):
    """Simulate setup plus an inactive level for lookup/404 tests."""

    def setUp(self):
        super().setUp()
        self.api_inactive_level = create_level(
            name='API Inactive Level',
            slug='api-inactive-level',
            description='Inactive level used by API endpoint tests',
            is_active=False,
        )


class ScoreEndpointTestCase(TestCase):
    """Shared client, level, score payload, and token factory for score tests."""

    def setUp(self):
        self.client = APIClient()
        self.api_level = create_level()
        self.valid_score_payload: Any = score_payload(self.api_level.id)
        self.fresh_result_token = result_token_factory(self.api_level.id)
