"""HTTP contract tests for score-submission session write semantics.

Run recording resolves or creates the writing session before the recording
module runs, while an invalid Result token is still refused before any
database access.
"""

from django.contrib.sessions.models import Session
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from hplc_simulator.models import Level, UserScore
from hplc_simulator.run_recording import Recorded, record_run
from hplc_simulator.tokens import sign_result_token


def _scores_url():
    return reverse('hplc_simulator:api-scores')


def _create_level():
    return Level.objects.create(
        name='Session Level',
        slug='session-level',
        description='Level used by session recording tests',
        difficulty='beginner',
        available_columns=['C18'],
        max_pressure_bar=400.0,
        base_points=10000.0,
        is_active=True,
    )


def _token(level):
    return sign_result_token({
        'level_id': level.id,
        'total_run_time': 24.5,
        'max_pressure_bar': 120.0,
        'min_resolution': 1.8,
        'critical_pair': ['Caffeine', 'Acetaminophen'],
        'overpressure': False,
    })


def _body(level, token):
    return {
        'level_id': level.id,
        'result_token': token,
        'score': 8500.0,
        'total_run_time': 24.5,
        'min_resolution': 1.8,
        'max_pressure_bar': 120.0,
        'is_successful': True,
        'overpressure': False,
        'mobile_phase': {
            'start_b': 5,
            'end_b': 95,
            'ramp_time': 20,
            'ph': 3.0,
            'is_gradient': True,
        },
        'column_config': {
            'chemistry': 'C18',
            'length_mm': 150,
            'id_mm': 4.6,
            'particle_size_um': 5.0,
        },
        'operation_config': {
            'flow_rate_ml_min': 1.0,
            'temperature_c': 30,
            'injection_volume_ul': 10,
        },
    }


class TestFirstTimeSessionWrites(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.level = _create_level()

    def test_accepted_run_creates_a_public_session_usable_by_reads(self):
        client = APIClient()
        token = _token(self.level)

        response = client.post(
            _scores_url(), _body(self.level, token), format='json'
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Session.objects.count(), 1)
        session_key = Session.objects.get().session_key
        self.assertEqual(
            UserScore.objects.get().session_key, session_key
        )
        history = client.get(
            reverse('hplc_simulator:api-scores-history')
        )
        self.assertEqual(history.status_code, 200)
        self.assertEqual(len(history.json()), 1)

    def test_replay_rejection_creates_the_session_row(self):
        token = _token(self.level)
        body = _body(self.level, token)
        recorded = record_run(body, 'another-session')
        self.assertIsInstance(recorded, Recorded)
        self.assertEqual(Session.objects.count(), 0)

        client = APIClient()
        response = client.post(_scores_url(), body, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {
            'error': 'Invalid or expired result token',
        })
        self.assertEqual(Session.objects.count(), 1)

    def test_model_validation_rejection_creates_the_session_row(self):
        token = _token(self.level)
        body = _body(self.level, token)
        body['column_config'] = {
            'chemistry': 'HILIC',
            'length_mm': 150,
            'id_mm': 4.6,
            'particle_size_um': 5.0,
        }
        client = APIClient()

        response = client.post(_scores_url(), body, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('errors', response.json())
        self.assertEqual(Session.objects.count(), 1)


class TestInvalidTokenStaysDatabaseFreeAtHttpSeam(SimpleTestCase):
    def test_invalid_token_is_rejected_without_database_access(self):
        client = APIClient()

        response = client.post(
            _scores_url(),
            {'level_id': 1, 'result_token': 'garbage'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {
            'error': 'Invalid or expired result token',
        })
